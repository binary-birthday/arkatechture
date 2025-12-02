"""
Configuration Schema and Validation for ETL Pipelines.
"""

from typing import Any, Dict, List, Optional
from dataclasses import dataclass, field

# Schema definition for pipeline configuration
PIPELINE_SCHEMA = {
    "name": {"type": "string", "required": True},
    "description": {"type": "string", "required": False},
    "version": {"type": "string", "required": False},
    "max_parallel_tasks": {"type": "integer", "required": False, "min": 1, "max": 100},
    "fail_fast": {"type": "boolean", "required": False},
    "retry_failed_tasks": {"type": "boolean", "required": False},
    "schedule": {"type": "string", "required": False},
    "tags": {"type": "object", "required": False},
    "params": {"type": "object", "required": False},
    "notifications": {"type": "object", "required": False},
    "aws_batch": {"type": "object", "required": False},
    "tasks": {"type": "array", "required": True, "items": "task"},
}

TASK_SCHEMA = {
    "id": {"type": "string", "required": True},
    "name": {"type": "string", "required": False},
    "type": {"type": "string", "required": False, "enum": ["shell", "python", "spark", "sql", "aws_batch"]},
    "command": {"type": "string", "required": False},
    "depends_on": {"type": "array", "required": False, "items": "string"},
    "params": {"type": "object", "required": False},
    "retries": {"type": "integer", "required": False, "min": 0, "max": 10},
    "retry_delay": {"type": "integer", "required": False, "min": 0},
    "timeout": {"type": "integer", "required": False, "min": 0},
    "resources": {"type": "object", "required": False},
    "env": {"type": "object", "required": False},
    "template": {"type": "string", "required": False},
}

AWS_BATCH_SCHEMA = {
    "job_queue": {"type": "string", "required": True},
    "job_definition": {"type": "string", "required": False},
    "compute_environment": {"type": "string", "required": False},
    "use_spot": {"type": "boolean", "required": False},
    "spot_bid_percentage": {"type": "integer", "required": False, "min": 1, "max": 100},
    "region": {"type": "string", "required": False},
}


@dataclass
class PipelineSchema:
    """Schema definition for pipeline configuration validation."""

    name: str
    tasks: List[Dict[str, Any]]
    description: str = ""
    version: str = "1.0.0"
    max_parallel_tasks: int = 10
    fail_fast: bool = True
    retry_failed_tasks: bool = True
    schedule: Optional[str] = None
    tags: Dict[str, str] = field(default_factory=dict)
    params: Dict[str, Any] = field(default_factory=dict)
    notifications: Dict[str, Any] = field(default_factory=dict)
    aws_batch: Dict[str, Any] = field(default_factory=dict)
    includes: List[str] = field(default_factory=list)
    task_templates: Dict[str, Dict] = field(default_factory=dict)


class ConfigValidator:
    """Validates pipeline configuration against schema."""

    def __init__(self):
        self.errors: List[str] = []

    def validate(self, config: Dict[str, Any]) -> List[str]:
        """Validate configuration and return list of errors."""
        self.errors = []

        # Validate top-level fields
        self._validate_required(config, PIPELINE_SCHEMA)
        self._validate_types(config, PIPELINE_SCHEMA)

        # Validate tasks
        if "tasks" in config:
            self._validate_tasks(config["tasks"])

        # Validate AWS Batch config if present
        if "aws_batch" in config:
            self._validate_aws_batch(config["aws_batch"])

        # Validate dependency graph
        if "tasks" in config:
            self._validate_dependencies(config["tasks"])

        return self.errors

    def _validate_required(self, config: Dict, schema: Dict) -> None:
        """Check required fields are present."""
        for field_name, field_schema in schema.items():
            if field_schema.get("required", False) and field_name not in config:
                self.errors.append(f"Missing required field: '{field_name}'")

    def _validate_types(self, config: Dict, schema: Dict, prefix: str = "") -> None:
        """Validate field types."""
        for field_name, value in config.items():
            if field_name not in schema:
                continue

            field_schema = schema[field_name]
            expected_type = field_schema.get("type")
            full_name = f"{prefix}.{field_name}" if prefix else field_name

            if expected_type == "string" and not isinstance(value, str):
                self.errors.append(f"Field '{full_name}' must be a string")
            elif expected_type == "integer" and not isinstance(value, int):
                self.errors.append(f"Field '{full_name}' must be an integer")
            elif expected_type == "boolean" and not isinstance(value, bool):
                self.errors.append(f"Field '{full_name}' must be a boolean")
            elif expected_type == "array" and not isinstance(value, list):
                self.errors.append(f"Field '{full_name}' must be an array")
            elif expected_type == "object" and not isinstance(value, dict):
                self.errors.append(f"Field '{full_name}' must be an object")

            # Validate enum values
            if "enum" in field_schema and value not in field_schema["enum"]:
                self.errors.append(
                    f"Field '{full_name}' must be one of: {field_schema['enum']}"
                )

            # Validate min/max
            if "min" in field_schema and isinstance(value, (int, float)):
                if value < field_schema["min"]:
                    self.errors.append(
                        f"Field '{full_name}' must be >= {field_schema['min']}"
                    )
            if "max" in field_schema and isinstance(value, (int, float)):
                if value > field_schema["max"]:
                    self.errors.append(
                        f"Field '{full_name}' must be <= {field_schema['max']}"
                    )

    def _validate_tasks(self, tasks: List[Dict]) -> None:
        """Validate task configurations."""
        task_ids = set()

        for i, task in enumerate(tasks):
            prefix = f"tasks[{i}]"

            # Check required task fields
            if "id" not in task:
                self.errors.append(f"{prefix}: Missing required field 'id'")
                continue

            task_id = task["id"]

            # Check for duplicate task IDs
            if task_id in task_ids:
                self.errors.append(f"Duplicate task id: '{task_id}'")
            task_ids.add(task_id)

            # Validate task schema
            self._validate_types(task, TASK_SCHEMA, prefix)

            # Validate resources if present
            if "resources" in task:
                self._validate_resources(task["resources"], f"{prefix}.resources")

    def _validate_resources(self, resources: Dict, prefix: str) -> None:
        """Validate resource configuration."""
        valid_keys = {"vcpus", "memory", "gpu", "disk"}

        for key in resources:
            if key not in valid_keys:
                self.errors.append(f"{prefix}: Unknown resource key '{key}'")

        if "vcpus" in resources:
            vcpus = resources["vcpus"]
            if not isinstance(vcpus, int) or vcpus < 1:
                self.errors.append(f"{prefix}.vcpus must be a positive integer")

        if "memory" in resources:
            memory = resources["memory"]
            if not isinstance(memory, int) or memory < 512:
                self.errors.append(f"{prefix}.memory must be at least 512 MB")

    def _validate_aws_batch(self, aws_batch: Dict) -> None:
        """Validate AWS Batch configuration."""
        self._validate_required(aws_batch, AWS_BATCH_SCHEMA)
        self._validate_types(aws_batch, AWS_BATCH_SCHEMA, "aws_batch")

    def _validate_dependencies(self, tasks: List[Dict]) -> None:
        """Validate task dependencies form a valid DAG."""
        task_ids = {t["id"] for t in tasks if "id" in t}

        for task in tasks:
            if "id" not in task:
                continue

            dependencies = task.get("depends_on", [])
            for dep in dependencies:
                if dep not in task_ids:
                    self.errors.append(
                        f"Task '{task['id']}' depends on unknown task '{dep}'"
                    )
                if dep == task["id"]:
                    self.errors.append(
                        f"Task '{task['id']}' cannot depend on itself"
                    )

        # Check for cycles (simple check)
        if not self._check_dag_acyclic(tasks):
            self.errors.append("Task dependencies contain a cycle")

    def _check_dag_acyclic(self, tasks: List[Dict]) -> bool:
        """Check if task graph is acyclic using DFS."""
        graph = {}
        for task in tasks:
            if "id" in task:
                graph[task["id"]] = task.get("depends_on", [])

        WHITE, GRAY, BLACK = 0, 1, 2
        color = {node: WHITE for node in graph}

        def dfs(node: str) -> bool:
            if node not in color:
                return True
            color[node] = GRAY
            for neighbor in graph.get(node, []):
                if neighbor not in color:
                    continue
                if color[neighbor] == GRAY:
                    return False
                if color[neighbor] == WHITE and not dfs(neighbor):
                    return False
            color[node] = BLACK
            return True

        for node in graph:
            if color[node] == WHITE:
                if not dfs(node):
                    return False
        return True


def validate_config(config: Dict[str, Any]) -> List[str]:
    """
    Validate a pipeline configuration.

    Args:
        config: Pipeline configuration dictionary

    Returns:
        List of validation error messages (empty if valid)
    """
    validator = ConfigValidator()
    return validator.validate(config)


# Example YAML config structure for documentation
EXAMPLE_CONFIG = """
# Pipeline Configuration Example
name: my_etl_pipeline
description: Example ETL pipeline
version: "1.0.0"

# Execution settings
max_parallel_tasks: 5
fail_fast: true
retry_failed_tasks: true

# Global parameters available to all tasks
params:
  environment: ${ENVIRONMENT:production}
  date: ${RUN_DATE}
  bucket: s3://my-data-bucket

# AWS Batch configuration for spot instances
aws_batch:
  job_queue: my-job-queue
  use_spot: true
  spot_bid_percentage: 80
  region: us-east-1

# Task templates for reuse
task_templates:
  spark_job:
    type: spark
    resources:
      vcpus: 4
      memory: 8192
    retries: 2

# Pipeline tasks
tasks:
  - id: extract_data
    name: Extract Raw Data
    type: shell
    command: python extract.py --date ${date}
    timeout: 1800
    resources:
      vcpus: 2
      memory: 4096

  - id: transform_data
    name: Transform Data
    type: python
    command: etl.transforms:run_transform
    depends_on:
      - extract_data
    params:
      input_path: /data/raw
      output_path: /data/transformed

  - id: load_data
    name: Load to Data Warehouse
    template: spark_job
    command: spark-submit load.py
    depends_on:
      - transform_data
"""
