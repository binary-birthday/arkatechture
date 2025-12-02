"""
AWS Batch Task Executor for running tasks on EC2 Spot Instances.
"""

import time
import json
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional
import logging

try:
    import boto3
    from botocore.exceptions import ClientError
    HAS_BOTO3 = True
except ImportError:
    HAS_BOTO3 = False

from etl_pipeline.core.task import Task, TaskResult, TaskStatus, TaskExecutor

logger = logging.getLogger(__name__)


@dataclass
class BatchConfig:
    """
    Configuration for AWS Batch job execution.

    Attributes:
        job_queue: Name of the AWS Batch job queue
        job_definition: Name or ARN of the job definition
        use_spot: Whether to use spot instances
        spot_bid_percentage: Max percentage of on-demand price for spot
        region: AWS region
        role_arn: IAM role ARN for job execution
        log_group: CloudWatch log group for job logs
        subnets: List of subnet IDs for networking
        security_groups: List of security group IDs
        assign_public_ip: Whether to assign public IP to tasks
    """
    job_queue: str
    job_definition: Optional[str] = None
    use_spot: bool = True
    spot_bid_percentage: int = 80
    region: str = "us-east-1"
    role_arn: Optional[str] = None
    log_group: str = "/aws/batch/job"
    subnets: List[str] = field(default_factory=list)
    security_groups: List[str] = field(default_factory=list)
    assign_public_ip: bool = False
    container_image: str = "python:3.11-slim"
    max_retry_attempts: int = 3
    poll_interval: int = 10  # seconds

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "BatchConfig":
        """Create config from dictionary."""
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})


class BatchJobBuilder:
    """Builds AWS Batch job submission parameters."""

    def __init__(self, config: BatchConfig):
        self.config = config

    def build_job_params(self, task: Task, run_id: str) -> Dict[str, Any]:
        """Build parameters for submit_job API call."""
        job_name = self._sanitize_job_name(f"{run_id}-{task.task_id}")

        # Build container overrides
        container_overrides = {
            "command": self._build_command(task),
            "environment": self._build_environment(task),
            "resourceRequirements": self._build_resources(task)
        }

        params = {
            "jobName": job_name,
            "jobQueue": self.config.job_queue,
            "containerOverrides": container_overrides,
            "timeout": {
                "attemptDurationSeconds": task.timeout
            },
            "retryStrategy": {
                "attempts": task.retries + 1
            },
            "tags": {
                "pipeline_task_id": task.task_id,
                "pipeline_run_id": run_id
            }
        }

        if self.config.job_definition:
            params["jobDefinition"] = self.config.job_definition

        return params

    def _sanitize_job_name(self, name: str) -> str:
        """Sanitize job name to meet AWS requirements."""
        # AWS Batch job names: up to 128 letters, numbers, hyphens, underscores
        sanitized = "".join(c if c.isalnum() or c in "-_" else "-" for c in name)
        return sanitized[:128]

    def _build_command(self, task: Task) -> List[str]:
        """Build the command array for the container."""
        if task.task_type == "shell":
            return ["sh", "-c", task.command]
        elif task.task_type == "python":
            if ":" in task.command:
                # Module:function format
                module, func = task.command.rsplit(":", 1)
                return ["python", "-c", f"from {module} import {func}; {func}()"]
            else:
                return ["python", "-c", task.command]
        else:
            return ["sh", "-c", task.command]

    def _build_environment(self, task: Task) -> List[Dict[str, str]]:
        """Build environment variables for the container."""
        env_vars = [
            {"name": "ETL_TASK_ID", "value": task.task_id},
            {"name": "ETL_TASK_TYPE", "value": task.task_type}
        ]

        # Add task parameters as environment variables
        for key, value in task.params.items():
            env_vars.append({
                "name": f"ETL_PARAM_{key.upper()}",
                "value": str(value)
            })

        # Add custom environment variables
        for key, value in task.env_vars.items():
            env_vars.append({"name": key, "value": value})

        return env_vars

    def _build_resources(self, task: Task) -> List[Dict[str, Any]]:
        """Build resource requirements for the container."""
        resources = []

        vcpus = task.resources.get("vcpus", 1)
        resources.append({
            "type": "VCPU",
            "value": str(vcpus)
        })

        memory = task.resources.get("memory", 2048)
        resources.append({
            "type": "MEMORY",
            "value": str(memory)
        })

        gpus = task.resources.get("gpu", 0)
        if gpus > 0:
            resources.append({
                "type": "GPU",
                "value": str(gpus)
            })

        return resources


class BatchExecutor(TaskExecutor):
    """
    Executes tasks as AWS Batch jobs on EC2 Spot Instances.

    Features:
    - Submits tasks as Batch jobs
    - Polls for job completion
    - Retrieves logs from CloudWatch
    - Handles spot instance interruptions
    """

    def __init__(self, task: Task, config: BatchConfig, run_id: str = "default"):
        if not HAS_BOTO3:
            raise ImportError("boto3 is required for AWS Batch execution")

        super().__init__(task)
        self.config = config
        self.run_id = run_id
        self.builder = BatchJobBuilder(config)

        # Initialize AWS clients
        self.batch_client = boto3.client("batch", region_name=config.region)
        self.logs_client = boto3.client("logs", region_name=config.region)

    def execute(self) -> TaskResult:
        """Submit task as Batch job and wait for completion."""
        start_time = time.time()

        try:
            # Submit the job
            job_params = self.builder.build_job_params(self.task, self.run_id)
            logger.info(f"Submitting Batch job for task '{self.task.task_id}'")

            response = self.batch_client.submit_job(**job_params)
            job_id = response["jobId"]
            logger.info(f"Submitted job {job_id} for task '{self.task.task_id}'")

            # Wait for completion
            result = self._wait_for_job(job_id)

            duration = time.time() - start_time
            result.duration_seconds = duration

            # Fetch logs
            if result.status == TaskStatus.FAILED:
                result.metadata["logs"] = self._get_job_logs(job_id)

            return result

        except ClientError as e:
            duration = time.time() - start_time
            logger.exception(f"AWS Batch error for task '{self.task.task_id}'")
            return TaskResult(
                status=TaskStatus.FAILED,
                error=str(e),
                duration_seconds=duration
            )
        except Exception as e:
            duration = time.time() - start_time
            logger.exception(f"Unexpected error for task '{self.task.task_id}'")
            return TaskResult(
                status=TaskStatus.FAILED,
                error=str(e),
                duration_seconds=duration
            )

    def _wait_for_job(self, job_id: str) -> TaskResult:
        """Poll for job completion."""
        terminal_states = {"SUCCEEDED", "FAILED"}

        while True:
            response = self.batch_client.describe_jobs(jobs=[job_id])
            if not response["jobs"]:
                return TaskResult(
                    status=TaskStatus.FAILED,
                    error=f"Job {job_id} not found"
                )

            job = response["jobs"][0]
            status = job["status"]

            logger.debug(f"Job {job_id} status: {status}")

            if status in terminal_states:
                if status == "SUCCEEDED":
                    return TaskResult(
                        status=TaskStatus.SUCCESS,
                        metadata={
                            "job_id": job_id,
                            "attempts": len(job.get("attempts", []))
                        }
                    )
                else:
                    reason = job.get("statusReason", "Unknown failure")
                    return TaskResult(
                        status=TaskStatus.FAILED,
                        error=reason,
                        metadata={
                            "job_id": job_id,
                            "attempts": len(job.get("attempts", []))
                        }
                    )

            time.sleep(self.config.poll_interval)

    def _get_job_logs(self, job_id: str, limit: int = 100) -> str:
        """Retrieve logs from CloudWatch for a job."""
        try:
            log_stream_name = f"{self.config.job_queue}/{job_id}"

            response = self.logs_client.get_log_events(
                logGroupName=self.config.log_group,
                logStreamName=log_stream_name,
                limit=limit,
                startFromHead=False
            )

            messages = [event["message"] for event in response.get("events", [])]
            return "\n".join(messages)

        except ClientError as e:
            logger.warning(f"Could not retrieve logs for job {job_id}: {e}")
            return ""


class AsyncBatchExecutor:
    """
    Asynchronous batch executor for submitting multiple jobs.

    Useful for submitting all ready tasks at once without waiting.
    """

    def __init__(self, config: BatchConfig, run_id: str = "default"):
        if not HAS_BOTO3:
            raise ImportError("boto3 is required for AWS Batch execution")

        self.config = config
        self.run_id = run_id
        self.builder = BatchJobBuilder(config)
        self.batch_client = boto3.client("batch", region_name=config.region)
        self._submitted_jobs: Dict[str, str] = {}  # task_id -> job_id

    def submit(self, task: Task) -> str:
        """Submit a task and return the job ID."""
        job_params = self.builder.build_job_params(task, self.run_id)
        response = self.batch_client.submit_job(**job_params)
        job_id = response["jobId"]
        self._submitted_jobs[task.task_id] = job_id
        return job_id

    def submit_many(self, tasks: List[Task]) -> Dict[str, str]:
        """Submit multiple tasks and return mapping of task_id to job_id."""
        results = {}
        for task in tasks:
            results[task.task_id] = self.submit(task)
        return results

    def poll_status(self, task_ids: Optional[List[str]] = None) -> Dict[str, str]:
        """Poll status of submitted jobs."""
        task_ids = task_ids or list(self._submitted_jobs.keys())
        job_ids = [self._submitted_jobs[tid] for tid in task_ids if tid in self._submitted_jobs]

        if not job_ids:
            return {}

        response = self.batch_client.describe_jobs(jobs=job_ids)

        status_map = {}
        for job in response.get("jobs", []):
            # Find task_id from job tags or name
            task_id = job.get("tags", {}).get("pipeline_task_id")
            if task_id:
                status_map[task_id] = job["status"]

        return status_map

    def wait_for_completion(
        self,
        task_ids: Optional[List[str]] = None,
        poll_interval: int = 10
    ) -> Dict[str, TaskResult]:
        """Wait for all specified jobs to complete."""
        task_ids = task_ids or list(self._submitted_jobs.keys())
        results = {}
        pending = set(task_ids)

        while pending:
            status_map = self.poll_status(list(pending))

            for task_id in list(pending):
                status = status_map.get(task_id)
                if status == "SUCCEEDED":
                    results[task_id] = TaskResult(
                        status=TaskStatus.SUCCESS,
                        metadata={"job_id": self._submitted_jobs[task_id]}
                    )
                    pending.discard(task_id)
                elif status == "FAILED":
                    results[task_id] = TaskResult(
                        status=TaskStatus.FAILED,
                        metadata={"job_id": self._submitted_jobs[task_id]}
                    )
                    pending.discard(task_id)

            if pending:
                time.sleep(poll_interval)

        return results
