"""Pipeline definition and management."""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional
from datetime import datetime
import uuid
import logging

from etl_pipeline.core.dag import DAG
from etl_pipeline.core.task import Task, TaskStatus

logger = logging.getLogger(__name__)


@dataclass
class PipelineConfig:
    """Configuration for a pipeline."""
    name: str
    description: str = ""
    version: str = "1.0.0"
    max_parallel_tasks: int = 10
    fail_fast: bool = True
    retry_failed_tasks: bool = True
    notification_config: Dict[str, Any] = field(default_factory=dict)
    tags: Dict[str, str] = field(default_factory=dict)
    schedule: Optional[str] = None  # Cron expression


@dataclass
class PipelineRun:
    """Represents a single execution of a pipeline."""
    run_id: str
    pipeline_name: str
    status: str = "pending"
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    task_results: Dict[str, Any] = field(default_factory=dict)
    error: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self):
        if not self.run_id:
            self.run_id = str(uuid.uuid4())

    @property
    def duration_seconds(self) -> Optional[float]:
        if self.started_at and self.completed_at:
            return (self.completed_at - self.started_at).total_seconds()
        return None


class Pipeline:
    """
    ETL Pipeline that manages a collection of tasks with dependencies.

    A pipeline consists of:
    - A DAG of tasks with dependencies
    - Configuration for execution behavior
    - Global parameters passed to all tasks
    """

    def __init__(
        self,
        name: str,
        description: str = "",
        config: Optional[PipelineConfig] = None
    ):
        self.name = name
        self.description = description
        self.config = config or PipelineConfig(name=name, description=description)
        self.dag = DAG()
        self.global_params: Dict[str, Any] = {}
        self.runs: List[PipelineRun] = []
        self._current_run: Optional[PipelineRun] = None

    def add_task(
        self,
        task_id: str,
        name: str,
        task_type: str = "shell",
        command: str = "",
        dependencies: List[str] = None,
        **kwargs
    ) -> Task:
        """Add a task to the pipeline."""
        task = Task(
            task_id=task_id,
            name=name,
            task_type=task_type,
            command=command,
            dependencies=dependencies or [],
            **kwargs
        )
        self.dag.add_task(task)
        logger.info(f"Added task '{task_id}' to pipeline '{self.name}'")
        return task

    def remove_task(self, task_id: str) -> Optional[Task]:
        """Remove a task from the pipeline."""
        task = self.dag.remove_task(task_id)
        if task:
            logger.info(f"Removed task '{task_id}' from pipeline '{self.name}'")
        return task

    def get_task(self, task_id: str) -> Optional[Task]:
        """Get a task by ID."""
        return self.dag.get_task(task_id)

    def set_global_params(self, params: Dict[str, Any]) -> None:
        """Set global parameters available to all tasks."""
        self.global_params.update(params)

    def get_execution_order(self) -> List[str]:
        """Get the topological order of task execution."""
        return self.dag.topological_sort()

    def get_parallel_batches(self) -> List[List[str]]:
        """Get tasks grouped by parallel execution batches."""
        return self.dag.get_parallel_batches()

    def validate(self) -> tuple:
        """Validate the pipeline configuration."""
        errors = []

        # Validate DAG
        dag_valid, dag_errors = self.dag.validate()
        errors.extend(dag_errors)

        # Validate tasks
        for task in self.dag:
            if not task.command:
                errors.append(f"Task '{task.task_id}' has no command specified")

        # Validate config
        if self.config.max_parallel_tasks < 1:
            errors.append("max_parallel_tasks must be at least 1")

        return len(errors) == 0, errors

    def start_run(self, run_id: Optional[str] = None) -> PipelineRun:
        """Start a new pipeline run."""
        run = PipelineRun(
            run_id=run_id or str(uuid.uuid4()),
            pipeline_name=self.name,
            status="running",
            started_at=datetime.utcnow()
        )
        self._current_run = run
        self.runs.append(run)

        # Reset all tasks
        for task in self.dag:
            task.reset()

        logger.info(f"Started pipeline run {run.run_id}")
        return run

    def complete_run(self, status: str = "success", error: Optional[str] = None) -> None:
        """Complete the current pipeline run."""
        if self._current_run:
            self._current_run.status = status
            self._current_run.completed_at = datetime.utcnow()
            self._current_run.error = error
            logger.info(
                f"Completed pipeline run {self._current_run.run_id} "
                f"with status: {status}"
            )
            self._current_run = None

    def get_run_summary(self, run: Optional[PipelineRun] = None) -> Dict[str, Any]:
        """Get a summary of a pipeline run."""
        run = run or self._current_run or (self.runs[-1] if self.runs else None)
        if not run:
            return {}

        task_statuses = {}
        for task in self.dag:
            task_statuses[task.task_id] = task.status.value

        return {
            "run_id": run.run_id,
            "pipeline_name": run.pipeline_name,
            "status": run.status,
            "started_at": run.started_at.isoformat() if run.started_at else None,
            "completed_at": run.completed_at.isoformat() if run.completed_at else None,
            "duration_seconds": run.duration_seconds,
            "task_statuses": task_statuses,
            "total_tasks": len(self.dag),
            "completed_tasks": sum(
                1 for t in self.dag if t.status == TaskStatus.SUCCESS
            ),
            "failed_tasks": sum(
                1 for t in self.dag if t.status == TaskStatus.FAILED
            ),
        }

    def to_dict(self) -> Dict[str, Any]:
        """Serialize pipeline to dictionary."""
        return {
            "name": self.name,
            "description": self.description,
            "config": {
                "name": self.config.name,
                "description": self.config.description,
                "version": self.config.version,
                "max_parallel_tasks": self.config.max_parallel_tasks,
                "fail_fast": self.config.fail_fast,
                "retry_failed_tasks": self.config.retry_failed_tasks,
                "tags": self.config.tags,
                "schedule": self.config.schedule,
            },
            "global_params": self.global_params,
            "dag": self.dag.to_dict()
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Pipeline":
        """Deserialize pipeline from dictionary."""
        config_data = data.get("config", {})
        config = PipelineConfig(**config_data)

        pipeline = cls(
            name=data["name"],
            description=data.get("description", ""),
            config=config
        )
        pipeline.global_params = data.get("global_params", {})
        pipeline.dag = DAG.from_dict(data.get("dag", {}))

        return pipeline

    def __repr__(self) -> str:
        return f"Pipeline(name='{self.name}', tasks={len(self.dag)})"
