"""
Directed Acyclic Graph (DAG) for task dependency management.
"""

from collections import defaultdict, deque
from typing import Dict, List, Set, Optional, Tuple
from dataclasses import dataclass, field
import logging

from etl_pipeline.core.task import Task, TaskStatus

logger = logging.getLogger(__name__)


class CycleDetectedError(Exception):
    """Raised when a cycle is detected in the DAG."""
    pass


class DAG:
    """
    Directed Acyclic Graph for managing task dependencies.

    Provides topological sorting, parallel execution ordering,
    and cycle detection for ETL pipeline tasks.
    """

    def __init__(self):
        self._tasks: Dict[str, Task] = {}
        self._graph: Dict[str, Set[str]] = defaultdict(set)  # task -> dependencies
        self._reverse_graph: Dict[str, Set[str]] = defaultdict(set)  # task -> dependents

    def add_task(self, task: Task) -> None:
        """Add a task to the DAG."""
        if task.task_id in self._tasks:
            raise ValueError(f"Task {task.task_id} already exists in DAG")

        self._tasks[task.task_id] = task

        # Add edges for dependencies
        for dep in task.dependencies:
            self._graph[task.task_id].add(dep)
            self._reverse_graph[dep].add(task.task_id)

        # Validate no cycles introduced
        if self._has_cycle():
            # Rollback
            del self._tasks[task.task_id]
            for dep in task.dependencies:
                self._graph[task.task_id].discard(dep)
                self._reverse_graph[dep].discard(task.task_id)
            raise CycleDetectedError(f"Adding task {task.task_id} would create a cycle")

    def remove_task(self, task_id: str) -> Optional[Task]:
        """Remove a task from the DAG."""
        if task_id not in self._tasks:
            return None

        task = self._tasks.pop(task_id)

        # Remove from graph
        for dep in list(self._graph[task_id]):
            self._reverse_graph[dep].discard(task_id)
        del self._graph[task_id]

        # Remove from reverse graph
        for dependent in list(self._reverse_graph[task_id]):
            self._graph[dependent].discard(task_id)
        del self._reverse_graph[task_id]

        return task

    def get_task(self, task_id: str) -> Optional[Task]:
        """Get a task by ID."""
        return self._tasks.get(task_id)

    def get_all_tasks(self) -> List[Task]:
        """Get all tasks in the DAG."""
        return list(self._tasks.values())

    def get_dependencies(self, task_id: str) -> Set[str]:
        """Get all direct dependencies of a task."""
        return self._graph.get(task_id, set()).copy()

    def get_dependents(self, task_id: str) -> Set[str]:
        """Get all tasks that depend on this task."""
        return self._reverse_graph.get(task_id, set()).copy()

    def get_all_upstream(self, task_id: str) -> Set[str]:
        """Get all upstream tasks (transitive dependencies)."""
        visited = set()
        queue = deque(self._graph.get(task_id, []))

        while queue:
            current = queue.popleft()
            if current not in visited:
                visited.add(current)
                queue.extend(self._graph.get(current, []))

        return visited

    def get_all_downstream(self, task_id: str) -> Set[str]:
        """Get all downstream tasks (transitive dependents)."""
        visited = set()
        queue = deque(self._reverse_graph.get(task_id, []))

        while queue:
            current = queue.popleft()
            if current not in visited:
                visited.add(current)
                queue.extend(self._reverse_graph.get(current, []))

        return visited

    def _has_cycle(self) -> bool:
        """Check if the graph contains a cycle using DFS."""
        WHITE, GRAY, BLACK = 0, 1, 2
        color = {task_id: WHITE for task_id in self._tasks}

        def dfs(node: str) -> bool:
            color[node] = GRAY
            for neighbor in self._reverse_graph.get(node, []):
                if neighbor not in color:
                    continue
                if color[neighbor] == GRAY:
                    return True  # Cycle found
                if color[neighbor] == WHITE and dfs(neighbor):
                    return True
            color[node] = BLACK
            return False

        for task_id in self._tasks:
            if color[task_id] == WHITE:
                if dfs(task_id):
                    return True
        return False

    def topological_sort(self) -> List[str]:
        """
        Return tasks in topological order (dependencies first).

        Uses Kahn's algorithm for stable ordering.
        """
        # Calculate in-degrees
        in_degree = {task_id: len(deps) for task_id, deps in self._graph.items()}
        for task_id in self._tasks:
            if task_id not in in_degree:
                in_degree[task_id] = 0

        # Find all tasks with no dependencies
        queue = deque([
            task_id for task_id, degree in in_degree.items()
            if degree == 0 and task_id in self._tasks
        ])

        result = []

        while queue:
            current = queue.popleft()
            if current in self._tasks:
                result.append(current)

            # Reduce in-degree of dependents
            for dependent in self._reverse_graph.get(current, []):
                in_degree[dependent] -= 1
                if in_degree[dependent] == 0:
                    queue.append(dependent)

        if len(result) != len(self._tasks):
            raise CycleDetectedError("Cycle detected during topological sort")

        return result

    def get_parallel_batches(self) -> List[List[str]]:
        """
        Group tasks into batches that can be executed in parallel.

        Returns a list of batches, where each batch contains task IDs
        that can be run concurrently (their dependencies are in previous batches).
        """
        if not self._tasks:
            return []

        remaining = set(self._tasks.keys())
        completed = set()
        batches = []

        while remaining:
            # Find all tasks whose dependencies are complete
            batch = [
                task_id for task_id in remaining
                if self._graph[task_id].issubset(completed)
            ]

            if not batch:
                raise CycleDetectedError("Unable to schedule remaining tasks - cycle detected")

            batches.append(batch)
            completed.update(batch)
            remaining -= set(batch)

        return batches

    def get_ready_tasks(self, completed: Set[str], running: Set[str] = None) -> List[Task]:
        """
        Get tasks that are ready to run.

        Args:
            completed: Set of completed task IDs
            running: Set of currently running task IDs (optional)

        Returns:
            List of tasks that can be executed now
        """
        running = running or set()
        ready = []

        for task_id, task in self._tasks.items():
            if task_id in completed or task_id in running:
                continue
            if task.status in (TaskStatus.SUCCESS, TaskStatus.RUNNING, TaskStatus.SKIPPED):
                continue
            if self._graph[task_id].issubset(completed):
                ready.append(task)

        return ready

    def validate(self) -> Tuple[bool, List[str]]:
        """
        Validate the DAG structure.

        Returns:
            Tuple of (is_valid, list of error messages)
        """
        errors = []

        # Check for missing dependencies
        for task_id, deps in self._graph.items():
            for dep in deps:
                if dep not in self._tasks:
                    errors.append(
                        f"Task '{task_id}' has missing dependency '{dep}'"
                    )

        # Check for cycles
        try:
            self.topological_sort()
        except CycleDetectedError as e:
            errors.append(str(e))

        return len(errors) == 0, errors

    def to_dict(self) -> Dict:
        """Serialize DAG to dictionary."""
        return {
            "tasks": [task.to_dict() for task in self._tasks.values()],
            "graph": {k: list(v) for k, v in self._graph.items()}
        }

    @classmethod
    def from_dict(cls, data: Dict) -> "DAG":
        """Deserialize DAG from dictionary."""
        dag = cls()
        for task_data in data.get("tasks", []):
            task = Task.from_dict(task_data)
            dag.add_task(task)
        return dag

    def visualize(self) -> str:
        """Generate a simple ASCII visualization of the DAG."""
        lines = ["DAG Visualization:", "=" * 40]

        batches = self.get_parallel_batches()
        for i, batch in enumerate(batches):
            lines.append(f"\nLevel {i}:")
            for task_id in batch:
                task = self._tasks[task_id]
                deps = self._graph.get(task_id, set())
                dep_str = f" <- [{', '.join(deps)}]" if deps else ""
                status = task.status.value if hasattr(task, 'status') else 'pending'
                lines.append(f"  [{status:^10}] {task_id}{dep_str}")

        return "\n".join(lines)

    def __len__(self) -> int:
        return len(self._tasks)

    def __contains__(self, task_id: str) -> bool:
        return task_id in self._tasks

    def __iter__(self):
        return iter(self._tasks.values())
