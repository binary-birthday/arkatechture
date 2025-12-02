"""
AWS Batch Pipeline Runner - Executes pipelines on AWS Batch with EC2 Spot Instances.
"""

import asyncio
import uuid
from typing import Any, Dict, List, Optional, Set
from datetime import datetime
import logging

try:
    import boto3
    from botocore.exceptions import ClientError
    HAS_BOTO3 = True
except ImportError:
    HAS_BOTO3 = False

from etl_pipeline.core.pipeline import Pipeline, PipelineRun
from etl_pipeline.core.task import Task, TaskStatus, TaskResult
from etl_pipeline.aws.batch_executor import BatchConfig, BatchJobBuilder

logger = logging.getLogger(__name__)


class BatchPipelineRunner:
    """
    Runs ETL pipelines on AWS Batch using EC2 Spot Instances.

    Features:
    - Parallel job submission respecting dependencies
    - Automatic handling of spot instance interruptions
    - Job status polling and result aggregation
    - CloudWatch logging integration
    - Support for job dependencies via AWS Batch native dependencies
    """

    def __init__(self, config: BatchConfig):
        if not HAS_BOTO3:
            raise ImportError("boto3 is required for AWS Batch execution")

        self.config = config
        self.batch_client = boto3.client("batch", region_name=config.region)
        self.builder = BatchJobBuilder(config)

        # Job tracking
        self._job_map: Dict[str, str] = {}  # task_id -> job_id
        self._task_map: Dict[str, str] = {}  # job_id -> task_id

    def run(
        self,
        pipeline: Pipeline,
        params: Optional[Dict[str, Any]] = None,
        run_id: Optional[str] = None,
        use_batch_dependencies: bool = True
    ) -> PipelineRun:
        """
        Execute a pipeline on AWS Batch.

        Args:
            pipeline: The pipeline to execute
            params: Additional parameters
            run_id: Optional run identifier
            use_batch_dependencies: Use AWS Batch native job dependencies

        Returns:
            PipelineRun with execution results
        """
        # Validate pipeline
        is_valid, errors = pipeline.validate()
        if not is_valid:
            raise ValueError(f"Pipeline validation failed: {errors}")

        if params:
            pipeline.set_global_params(params)

        run_id = run_id or str(uuid.uuid4())
        run = pipeline.start_run(run_id)

        logger.info(f"Starting pipeline '{pipeline.name}' on AWS Batch (run: {run_id})")

        try:
            if use_batch_dependencies:
                self._run_with_batch_dependencies(pipeline, run_id)
            else:
                self._run_with_polling(pipeline, run_id)

            # Determine final status
            failed_tasks = [t for t in pipeline.dag if t.status == TaskStatus.FAILED]
            if failed_tasks:
                pipeline.complete_run("failed", f"{len(failed_tasks)} task(s) failed")
            else:
                pipeline.complete_run("success")

        except Exception as e:
            logger.exception("Pipeline execution failed")
            pipeline.complete_run("failed", str(e))
            raise

        return run

    def _run_with_batch_dependencies(self, pipeline: Pipeline, run_id: str) -> None:
        """
        Submit all jobs using AWS Batch native dependencies.

        This approach submits all jobs at once, letting AWS Batch handle
        the dependency ordering.
        """
        dag = pipeline.dag

        # Build dependency map (task_id -> list of dependent job_ids)
        # First pass: submit all jobs without dependencies
        for task in dag.topological_sort():
            task_obj = dag.get_task(task)
            self._submit_task_with_dependencies(task_obj, run_id, dag)

        # Wait for all jobs to complete
        self._wait_for_all_jobs(pipeline)

    def _submit_task_with_dependencies(
        self,
        task: Task,
        run_id: str,
        dag
    ) -> str:
        """Submit a task with its dependencies as a Batch job."""
        job_params = self.builder.build_job_params(task, run_id)

        # Add dependencies if any
        if task.dependencies:
            depends_on = []
            for dep_task_id in task.dependencies:
                if dep_task_id in self._job_map:
                    depends_on.append({
                        "jobId": self._job_map[dep_task_id],
                        "type": "SEQUENTIAL"  # Only start after dependency succeeds
                    })
            if depends_on:
                job_params["dependsOn"] = depends_on

        # Submit the job
        response = self.batch_client.submit_job(**job_params)
        job_id = response["jobId"]

        self._job_map[task.task_id] = job_id
        self._task_map[job_id] = task.task_id

        logger.info(f"Submitted job {job_id} for task '{task.task_id}'")
        task.status = TaskStatus.QUEUED

        return job_id

    def _run_with_polling(self, pipeline: Pipeline, run_id: str) -> None:
        """
        Run pipeline with manual dependency tracking and polling.

        This approach submits tasks in batches as dependencies complete.
        """
        dag = pipeline.dag
        completed: Set[str] = set()
        failed: Set[str] = set()

        while True:
            # Get ready tasks
            ready_tasks = dag.get_ready_tasks(completed, set(self._job_map.keys()))
            ready_tasks = [t for t in ready_tasks if t.task_id not in failed]

            # Submit ready tasks
            for task in ready_tasks:
                if task.task_id not in self._job_map:
                    job_params = self.builder.build_job_params(task, run_id)
                    response = self.batch_client.submit_job(**job_params)
                    job_id = response["jobId"]

                    self._job_map[task.task_id] = job_id
                    self._task_map[job_id] = task.task_id
                    task.status = TaskStatus.RUNNING

                    logger.info(f"Submitted job {job_id} for task '{task.task_id}'")

            # Poll for completed jobs
            if self._job_map:
                job_ids = list(self._task_map.keys())
                response = self.batch_client.describe_jobs(jobs=job_ids[:100])

                for job in response.get("jobs", []):
                    job_id = job["jobId"]
                    task_id = self._task_map.get(job_id)
                    if not task_id:
                        continue

                    status = job["status"]
                    task = dag.get_task(task_id)

                    if status == "SUCCEEDED":
                        task.status = TaskStatus.SUCCESS
                        task.result = TaskResult(
                            status=TaskStatus.SUCCESS,
                            metadata={"job_id": job_id}
                        )
                        completed.add(task_id)
                        logger.info(f"Task '{task_id}' completed successfully")

                    elif status == "FAILED":
                        reason = job.get("statusReason", "Unknown")
                        task.status = TaskStatus.FAILED
                        task.result = TaskResult(
                            status=TaskStatus.FAILED,
                            error=reason,
                            metadata={"job_id": job_id}
                        )
                        failed.add(task_id)
                        logger.error(f"Task '{task_id}' failed: {reason}")

                        if pipeline.config.fail_fast:
                            self._cancel_pending_jobs()
                            raise RuntimeError(f"Task '{task_id}' failed: {reason}")

                    elif status == "RUNNING":
                        task.status = TaskStatus.RUNNING

            # Check if done
            all_task_ids = {t.task_id for t in dag}
            if completed.union(failed) >= all_task_ids:
                break

            # Wait before next poll
            asyncio.get_event_loop().run_until_complete(
                asyncio.sleep(self.config.poll_interval)
            )

    def _wait_for_all_jobs(self, pipeline: Pipeline) -> None:
        """Wait for all submitted jobs to complete."""
        dag = pipeline.dag
        completed: Set[str] = set()
        failed: Set[str] = set()
        all_task_ids = {t.task_id for t in dag}

        while completed.union(failed) < all_task_ids:
            # Get status of all jobs in batches of 100
            job_ids = [jid for tid, jid in self._job_map.items()
                      if tid not in completed and tid not in failed]

            if not job_ids:
                break

            for i in range(0, len(job_ids), 100):
                batch = job_ids[i:i+100]
                response = self.batch_client.describe_jobs(jobs=batch)

                for job in response.get("jobs", []):
                    job_id = job["jobId"]
                    task_id = self._task_map.get(job_id)
                    if not task_id:
                        continue

                    status = job["status"]
                    task = dag.get_task(task_id)

                    if status == "SUCCEEDED":
                        task.status = TaskStatus.SUCCESS
                        task.result = TaskResult(
                            status=TaskStatus.SUCCESS,
                            metadata={"job_id": job_id}
                        )
                        completed.add(task_id)
                        logger.info(f"Task '{task_id}' completed successfully")

                    elif status == "FAILED":
                        reason = job.get("statusReason", "Unknown")
                        task.status = TaskStatus.FAILED
                        task.result = TaskResult(
                            status=TaskStatus.FAILED,
                            error=reason,
                            metadata={"job_id": job_id}
                        )
                        failed.add(task_id)
                        logger.error(f"Task '{task_id}' failed: {reason}")

            # Wait before next poll
            asyncio.get_event_loop().run_until_complete(
                asyncio.sleep(self.config.poll_interval)
            )

    def _cancel_pending_jobs(self) -> None:
        """Cancel all pending and runnable jobs."""
        for task_id, job_id in self._job_map.items():
            try:
                self.batch_client.cancel_job(
                    jobId=job_id,
                    reason="Pipeline cancelled due to task failure"
                )
                logger.warning(f"Cancelled job {job_id} for task '{task_id}'")
            except ClientError as e:
                # Job may already be completed
                logger.debug(f"Could not cancel job {job_id}: {e}")


def create_spot_compute_environment(
    name: str,
    subnets: List[str],
    security_groups: List[str],
    instance_role: str,
    service_role: str,
    max_vcpus: int = 256,
    instance_types: Optional[List[str]] = None,
    spot_bid_percentage: int = 80,
    region: str = "us-east-1"
) -> Dict[str, Any]:
    """
    Create an AWS Batch compute environment configured for Spot instances.

    Args:
        name: Name for the compute environment
        subnets: List of VPC subnet IDs
        security_groups: List of security group IDs
        instance_role: IAM instance profile ARN
        service_role: IAM service role ARN for Batch
        max_vcpus: Maximum vCPUs in the environment
        instance_types: List of instance types (default: optimal)
        spot_bid_percentage: Max percentage of on-demand price
        region: AWS region

    Returns:
        Response from create_compute_environment API
    """
    if not HAS_BOTO3:
        raise ImportError("boto3 is required")

    client = boto3.client("batch", region_name=region)

    compute_resources = {
        "type": "SPOT",
        "allocationStrategy": "SPOT_CAPACITY_OPTIMIZED",
        "minvCpus": 0,
        "maxvCpus": max_vcpus,
        "instanceTypes": instance_types or ["optimal"],
        "subnets": subnets,
        "securityGroupIds": security_groups,
        "instanceRole": instance_role,
        "bidPercentage": spot_bid_percentage,
        "spotIamFleetRole": f"arn:aws:iam::{boto3.client('sts').get_caller_identity()['Account']}:role/aws-ec2-spot-fleet-role"
    }

    response = client.create_compute_environment(
        computeEnvironmentName=name,
        type="MANAGED",
        state="ENABLED",
        computeResources=compute_resources,
        serviceRole=service_role
    )

    return response


def create_job_queue(
    name: str,
    compute_environment: str,
    priority: int = 1,
    region: str = "us-east-1"
) -> Dict[str, Any]:
    """
    Create an AWS Batch job queue.

    Args:
        name: Name for the job queue
        compute_environment: Name of the compute environment
        priority: Queue priority
        region: AWS region

    Returns:
        Response from create_job_queue API
    """
    if not HAS_BOTO3:
        raise ImportError("boto3 is required")

    client = boto3.client("batch", region_name=region)

    response = client.create_job_queue(
        jobQueueName=name,
        state="ENABLED",
        priority=priority,
        computeEnvironmentOrder=[
            {
                "order": 1,
                "computeEnvironment": compute_environment
            }
        ]
    )

    return response
