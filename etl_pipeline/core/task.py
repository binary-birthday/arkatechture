"""Task definition and execution logic."""

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, List, Optional
import time
import logging

logger = logging.getLogger(__name__)


class TaskStatus(Enum):
    """Status of a task in the pipeline."""
    PENDING = "pending"
    QUEUED = "queued"
    RUNNING = "running"
    SUCCESS = "success"
    FAILED = "failed"
    SKIPPED = "skipped"
    CANCELLED = "cancelled"


@dataclass
class TaskResult:
    """Result of a task execution."""
    status: TaskStatus
    output: Any = None
    error: Optional[str] = None
    duration_seconds: float = 0.0
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class Task:
    """
    Represents a single task in the ETL pipeline.

    Attributes:
        task_id: Unique identifier for the task
        name: Human-readable name
        task_type: Type of task (e.g., 'python', 'sql', 'shell', 'spark')
        command: Command or script to execute
        dependencies: List of task IDs this task depends on
        params: Parameters to pass to the task
        retries: Number of retry attempts on failure
        retry_delay: Delay between retries in seconds
        timeout: Maximum execution time in seconds
        resources: Resource requirements (cpu, memory, etc.)
    """
    task_id: str
    name: str
    task_type: str = "python"
    command: str = ""
    dependencies: List[str] = field(default_factory=list)
    params: Dict[str, Any] = field(default_factory=dict)
    retries: int = 0
    retry_delay: int = 30
    timeout: int = 3600
    resources: Dict[str, Any] = field(default_factory=dict)
    env_vars: Dict[str, str] = field(default_factory=dict)

    # Runtime state
    status: TaskStatus = TaskStatus.PENDING
    result: Optional[TaskResult] = None
    attempt: int = 0

    def __post_init__(self):
        """Set default resources if not provided."""
        if not self.resources:
            self.resources = {
                "vcpus": 1,
                "memory": 2048,  # MB
                "gpu": 0
            }

    def can_run(self, completed_tasks: set) -> bool:
        """Check if all dependencies are satisfied."""
        return all(dep in completed_tasks for dep in self.dependencies)

    def reset(self):
        """Reset task state for re-execution."""
        self.status = TaskStatus.PENDING
        self.result = None
        self.attempt = 0

    def to_dict(self) -> Dict[str, Any]:
        """Convert task to dictionary for serialization."""
        return {
            "task_id": self.task_id,
            "name": self.name,
            "task_type": self.task_type,
            "command": self.command,
            "dependencies": self.dependencies,
            "params": self.params,
            "retries": self.retries,
            "retry_delay": self.retry_delay,
            "timeout": self.timeout,
            "resources": self.resources,
            "env_vars": self.env_vars,
            "status": self.status.value
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Task":
        """Create a Task from a dictionary."""
        status = data.pop("status", "pending")
        task = cls(**data)
        task.status = TaskStatus(status)
        return task


class TaskExecutor:
    """Base class for task executors."""

    def __init__(self, task: Task):
        self.task = task

    def execute(self) -> TaskResult:
        """Execute the task and return the result."""
        raise NotImplementedError

    def validate(self) -> bool:
        """Validate task configuration before execution."""
        return True


class PythonTaskExecutor(TaskExecutor):
    """Executor for Python tasks."""

    def execute(self) -> TaskResult:
        """Execute a Python function or script."""
        start_time = time.time()

        try:
            # If command is a module path, import and execute
            if ":" in self.task.command:
                module_path, func_name = self.task.command.rsplit(":", 1)
                import importlib
                module = importlib.import_module(module_path)
                func = getattr(module, func_name)
                output = func(**self.task.params)
            else:
                # Execute as inline code
                local_vars = {"params": self.task.params, "result": None}
                exec(self.task.command, {}, local_vars)
                output = local_vars.get("result")

            duration = time.time() - start_time
            return TaskResult(
                status=TaskStatus.SUCCESS,
                output=output,
                duration_seconds=duration
            )
        except Exception as e:
            logger.exception(f"Task {self.task.task_id} failed")
            duration = time.time() - start_time
            return TaskResult(
                status=TaskStatus.FAILED,
                error=str(e),
                duration_seconds=duration
            )


class ShellTaskExecutor(TaskExecutor):
    """Executor for shell commands."""

    def execute(self) -> TaskResult:
        """Execute a shell command."""
        import subprocess
        import os

        start_time = time.time()

        # Merge environment variables
        env = os.environ.copy()
        env.update(self.task.env_vars)

        # Substitute parameters in command
        command = self.task.command
        for key, value in self.task.params.items():
            command = command.replace(f"${{{key}}}", str(value))

        try:
            result = subprocess.run(
                command,
                shell=True,
                capture_output=True,
                text=True,
                timeout=self.task.timeout,
                env=env
            )

            duration = time.time() - start_time

            if result.returncode == 0:
                return TaskResult(
                    status=TaskStatus.SUCCESS,
                    output=result.stdout,
                    duration_seconds=duration,
                    metadata={"stderr": result.stderr}
                )
            else:
                return TaskResult(
                    status=TaskStatus.FAILED,
                    error=result.stderr or f"Exit code: {result.returncode}",
                    duration_seconds=duration
                )
        except subprocess.TimeoutExpired:
            duration = time.time() - start_time
            return TaskResult(
                status=TaskStatus.FAILED,
                error=f"Task timed out after {self.task.timeout} seconds",
                duration_seconds=duration
            )
        except Exception as e:
            duration = time.time() - start_time
            return TaskResult(
                status=TaskStatus.FAILED,
                error=str(e),
                duration_seconds=duration
            )


def get_executor(task: Task) -> TaskExecutor:
    """Get the appropriate executor for a task type."""
    executors = {
        "python": PythonTaskExecutor,
        "shell": ShellTaskExecutor,
        "bash": ShellTaskExecutor,
    }

    executor_class = executors.get(task.task_type, ShellTaskExecutor)
    return executor_class(task)
