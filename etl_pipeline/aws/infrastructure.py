"""
AWS Infrastructure setup for ETL Pipeline.

Provides utilities for creating and managing AWS Batch resources
for running ETL pipelines on EC2 Spot Instances.
"""

import json
from typing import Any, Dict, List, Optional
import logging

try:
    import boto3
    from botocore.exceptions import ClientError
    HAS_BOTO3 = True
except ImportError:
    HAS_BOTO3 = False

logger = logging.getLogger(__name__)


class BatchInfrastructure:
    """
    Manages AWS Batch infrastructure for ETL pipelines.

    Provides methods to create and configure:
    - Compute environments (Spot and On-Demand)
    - Job queues
    - Job definitions
    - Required IAM roles
    """

    def __init__(self, region: str = "us-east-1"):
        if not HAS_BOTO3:
            raise ImportError("boto3 is required")

        self.region = region
        self.batch = boto3.client("batch", region_name=region)
        self.iam = boto3.client("iam", region_name=region)
        self.sts = boto3.client("sts", region_name=region)
        self.account_id = self.sts.get_caller_identity()["Account"]

    def create_spot_compute_environment(
        self,
        name: str,
        subnets: List[str],
        security_groups: List[str],
        instance_role: str,
        service_role: Optional[str] = None,
        max_vcpus: int = 256,
        min_vcpus: int = 0,
        desired_vcpus: int = 0,
        instance_types: Optional[List[str]] = None,
        spot_bid_percentage: int = 80,
        allocation_strategy: str = "SPOT_CAPACITY_OPTIMIZED",
        tags: Optional[Dict[str, str]] = None
    ) -> Dict[str, Any]:
        """
        Create a Spot-based compute environment.

        Args:
            name: Compute environment name
            subnets: VPC subnet IDs
            security_groups: Security group IDs
            instance_role: EC2 instance profile ARN
            service_role: Batch service role ARN (optional, uses default)
            max_vcpus: Maximum vCPUs
            min_vcpus: Minimum vCPUs
            desired_vcpus: Desired vCPUs at start
            instance_types: Instance types (default: optimal)
            spot_bid_percentage: Max % of on-demand price
            allocation_strategy: SPOT_CAPACITY_OPTIMIZED or SPOT_PRICE_CAPACITY_OPTIMIZED
            tags: Resource tags

        Returns:
            API response
        """
        compute_resources = {
            "type": "SPOT",
            "allocationStrategy": allocation_strategy,
            "minvCpus": min_vcpus,
            "maxvCpus": max_vcpus,
            "desiredvCpus": desired_vcpus,
            "instanceTypes": instance_types or ["optimal"],
            "subnets": subnets,
            "securityGroupIds": security_groups,
            "instanceRole": instance_role,
            "bidPercentage": spot_bid_percentage,
            "tags": tags or {}
        }

        params = {
            "computeEnvironmentName": name,
            "type": "MANAGED",
            "state": "ENABLED",
            "computeResources": compute_resources
        }

        if service_role:
            params["serviceRole"] = service_role

        logger.info(f"Creating Spot compute environment: {name}")
        response = self.batch.create_compute_environment(**params)
        return response

    def create_fargate_compute_environment(
        self,
        name: str,
        subnets: List[str],
        security_groups: List[str],
        max_vcpus: int = 256,
        use_spot: bool = True
    ) -> Dict[str, Any]:
        """
        Create a Fargate-based compute environment.

        Fargate Spot provides even more cost savings for interruptible workloads.
        """
        resource_type = "FARGATE_SPOT" if use_spot else "FARGATE"

        compute_resources = {
            "type": resource_type,
            "maxvCpus": max_vcpus,
            "subnets": subnets,
            "securityGroupIds": security_groups
        }

        logger.info(f"Creating Fargate compute environment: {name}")
        response = self.batch.create_compute_environment(
            computeEnvironmentName=name,
            type="MANAGED",
            state="ENABLED",
            computeResources=compute_resources
        )
        return response

    def create_job_queue(
        self,
        name: str,
        compute_environments: List[Dict[str, Any]],
        priority: int = 1,
        scheduling_policy_arn: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Create a job queue.

        Args:
            name: Queue name
            compute_environments: List of {order, computeEnvironment} dicts
            priority: Queue priority (higher = more important)
            scheduling_policy_arn: Optional scheduling policy

        Returns:
            API response
        """
        params = {
            "jobQueueName": name,
            "state": "ENABLED",
            "priority": priority,
            "computeEnvironmentOrder": compute_environments
        }

        if scheduling_policy_arn:
            params["schedulingPolicyArn"] = scheduling_policy_arn

        logger.info(f"Creating job queue: {name}")
        response = self.batch.create_job_queue(**params)
        return response

    def create_job_definition(
        self,
        name: str,
        container_image: str,
        command: Optional[List[str]] = None,
        vcpus: int = 1,
        memory: int = 2048,
        job_role_arn: Optional[str] = None,
        execution_role_arn: Optional[str] = None,
        environment: Optional[List[Dict[str, str]]] = None,
        mount_points: Optional[List[Dict]] = None,
        volumes: Optional[List[Dict]] = None,
        platform: str = "EC2",
        retry_attempts: int = 1,
        timeout_seconds: int = 3600,
        tags: Optional[Dict[str, str]] = None
    ) -> Dict[str, Any]:
        """
        Create a job definition for ETL tasks.

        Args:
            name: Job definition name
            container_image: Docker image URI
            command: Default command
            vcpus: Default vCPUs
            memory: Default memory in MB
            job_role_arn: IAM role for the job
            execution_role_arn: ECS execution role (for Fargate)
            environment: Environment variables
            mount_points: Container mount points
            volumes: Volumes to mount
            platform: EC2 or FARGATE
            retry_attempts: Default retry attempts
            timeout_seconds: Default timeout
            tags: Resource tags

        Returns:
            API response
        """
        container_properties = {
            "image": container_image,
            "resourceRequirements": [
                {"type": "VCPU", "value": str(vcpus)},
                {"type": "MEMORY", "value": str(memory)}
            ],
            "environment": environment or [],
            "mountPoints": mount_points or [],
            "volumes": volumes or []
        }

        if command:
            container_properties["command"] = command

        if job_role_arn:
            container_properties["jobRoleArn"] = job_role_arn

        if execution_role_arn:
            container_properties["executionRoleArn"] = execution_role_arn

        params = {
            "jobDefinitionName": name,
            "type": "container",
            "containerProperties": container_properties,
            "retryStrategy": {"attempts": retry_attempts},
            "timeout": {"attemptDurationSeconds": timeout_seconds},
            "platformCapabilities": [platform],
            "tags": tags or {}
        }

        logger.info(f"Creating job definition: {name}")
        response = self.batch.register_job_definition(**params)
        return response

    def create_etl_execution_role(
        self,
        role_name: str,
        s3_buckets: Optional[List[str]] = None,
        additional_policies: Optional[List[str]] = None
    ) -> str:
        """
        Create an IAM role for ETL job execution.

        Args:
            role_name: Name for the IAM role
            s3_buckets: S3 bucket ARNs to grant access to
            additional_policies: Additional managed policy ARNs to attach

        Returns:
            Role ARN
        """
        trust_policy = {
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Effect": "Allow",
                    "Principal": {
                        "Service": ["ecs-tasks.amazonaws.com", "batch.amazonaws.com"]
                    },
                    "Action": "sts:AssumeRole"
                }
            ]
        }

        try:
            response = self.iam.create_role(
                RoleName=role_name,
                AssumeRolePolicyDocument=json.dumps(trust_policy),
                Description="IAM role for ETL pipeline job execution"
            )
            role_arn = response["Role"]["Arn"]
            logger.info(f"Created IAM role: {role_arn}")
        except ClientError as e:
            if e.response["Error"]["Code"] == "EntityAlreadyExists":
                role_arn = f"arn:aws:iam::{self.account_id}:role/{role_name}"
                logger.info(f"Role already exists: {role_arn}")
            else:
                raise

        # Attach basic policies
        basic_policies = [
            "arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy",
            "arn:aws:iam::aws:policy/CloudWatchLogsFullAccess"
        ]

        for policy_arn in basic_policies + (additional_policies or []):
            try:
                self.iam.attach_role_policy(
                    RoleName=role_name,
                    PolicyArn=policy_arn
                )
            except ClientError:
                pass  # Policy may already be attached

        # Create S3 access policy if buckets specified
        if s3_buckets:
            s3_policy = {
                "Version": "2012-10-17",
                "Statement": [
                    {
                        "Effect": "Allow",
                        "Action": [
                            "s3:GetObject",
                            "s3:PutObject",
                            "s3:DeleteObject",
                            "s3:ListBucket"
                        ],
                        "Resource": [
                            *s3_buckets,
                            *[f"{b}/*" for b in s3_buckets]
                        ]
                    }
                ]
            }

            try:
                self.iam.put_role_policy(
                    RoleName=role_name,
                    PolicyName="ETLPipelineS3Access",
                    PolicyDocument=json.dumps(s3_policy)
                )
            except ClientError as e:
                logger.warning(f"Could not attach S3 policy: {e}")

        return role_arn

    def setup_complete_environment(
        self,
        prefix: str,
        subnets: List[str],
        security_groups: List[str],
        container_image: str,
        s3_buckets: Optional[List[str]] = None,
        max_vcpus: int = 256,
        use_spot: bool = True
    ) -> Dict[str, str]:
        """
        Set up a complete AWS Batch environment for ETL pipelines.

        Creates:
        - IAM roles
        - Compute environment
        - Job queue
        - Job definition

        Args:
            prefix: Prefix for resource names
            subnets: VPC subnet IDs
            security_groups: Security group IDs
            container_image: Docker image for jobs
            s3_buckets: S3 buckets to grant access to
            max_vcpus: Maximum vCPUs
            use_spot: Use Spot instances

        Returns:
            Dictionary with created resource ARNs/names
        """
        resources = {}

        # Create IAM roles
        job_role = self.create_etl_execution_role(
            f"{prefix}-job-role",
            s3_buckets=s3_buckets
        )
        resources["job_role"] = job_role

        instance_role = self.create_etl_execution_role(
            f"{prefix}-instance-role",
            s3_buckets=s3_buckets
        )
        resources["instance_role"] = instance_role

        # Create compute environment
        if use_spot:
            ce_response = self.create_spot_compute_environment(
                name=f"{prefix}-spot-ce",
                subnets=subnets,
                security_groups=security_groups,
                instance_role=instance_role,
                max_vcpus=max_vcpus
            )
        else:
            ce_response = self.create_fargate_compute_environment(
                name=f"{prefix}-fargate-ce",
                subnets=subnets,
                security_groups=security_groups,
                max_vcpus=max_vcpus,
                use_spot=False
            )
        resources["compute_environment"] = ce_response["computeEnvironmentArn"]

        # Wait for compute environment to be valid
        self._wait_for_compute_environment(ce_response["computeEnvironmentName"])

        # Create job queue
        jq_response = self.create_job_queue(
            name=f"{prefix}-job-queue",
            compute_environments=[{
                "order": 1,
                "computeEnvironment": ce_response["computeEnvironmentName"]
            }]
        )
        resources["job_queue"] = jq_response["jobQueueArn"]

        # Create job definition
        jd_response = self.create_job_definition(
            name=f"{prefix}-job-def",
            container_image=container_image,
            job_role_arn=job_role
        )
        resources["job_definition"] = jd_response["jobDefinitionArn"]

        logger.info(f"Complete environment setup finished: {prefix}")
        return resources

    def _wait_for_compute_environment(
        self,
        name: str,
        max_wait: int = 300
    ) -> None:
        """Wait for compute environment to be valid."""
        import time

        start = time.time()
        while time.time() - start < max_wait:
            response = self.batch.describe_compute_environments(
                computeEnvironments=[name]
            )

            if response["computeEnvironments"]:
                status = response["computeEnvironments"][0]["status"]
                if status == "VALID":
                    return
                elif status == "INVALID":
                    raise RuntimeError(f"Compute environment {name} is INVALID")

            time.sleep(10)

        raise TimeoutError(f"Compute environment {name} did not become valid")

    def cleanup_environment(self, prefix: str) -> None:
        """
        Clean up all resources created with the given prefix.

        Warning: This is destructive and will delete resources.
        """
        logger.warning(f"Cleaning up resources with prefix: {prefix}")

        # Disable and delete job queue
        try:
            self.batch.update_job_queue(
                jobQueue=f"{prefix}-job-queue",
                state="DISABLED"
            )
            import time
            time.sleep(10)
            self.batch.delete_job_queue(jobQueue=f"{prefix}-job-queue")
        except ClientError as e:
            logger.warning(f"Could not delete job queue: {e}")

        # Disable and delete compute environment
        try:
            self.batch.update_compute_environment(
                computeEnvironment=f"{prefix}-spot-ce",
                state="DISABLED"
            )
            import time
            time.sleep(30)
            self.batch.delete_compute_environment(
                computeEnvironment=f"{prefix}-spot-ce"
            )
        except ClientError as e:
            logger.warning(f"Could not delete compute environment: {e}")

        logger.info("Cleanup complete")
