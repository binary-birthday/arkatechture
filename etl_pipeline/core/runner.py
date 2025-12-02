"""
Pipeline Runner - Orchestrates task execution with parallel processing.
"""

import asyncio
import concurrent.futures
from typing import Any, Callable, Dict, List, Optional, Set
from datetime import datetime
import threading
import logging
import signal

from etl_pipeline.core.dag import DAG
from etl_pipeline.core.pipeline import Pipeline, PipelineRun
from etl_pipeline.core.task import Task, TaskStatus, TaskResult, get_executor

logger = logging.getLogger(__name__)


class ExecutionContext:
    """Context shared across task executions."""

    def __init__(self, pipeline: Pipeline, run: PipelineRun):
        self.pipeline = pipeline
        self.run = run
        self.task_outputs: Dict[str, Any] = {}
        self.global_params: Dict[str, Any] = pipeline.global_params.copy()
        self._lock = threading.Lock()

    def get_output(self, task_id: str) -> Any:
        """Get the output of a completed task."""
        with self._lock:
            return self.task_outputs.get(task_id)

    def set_output(self, task_id: str, output: Any) -> None:
        """Store the output of a task."""
        with self._lock:
            self.task_outputs[task_id] = output

    def get_param(self, key: str, default: Any = None) -> Any:
        """Get a global parameter."""
        return self.global_params.get(key, default)


class PipelineRunner:
    """
    Orchestrates pipeline execution with support for:
    - Parallel task execution
    - Dependency resolution
    - Retry logic
    - Graceful shutdown
    """

    def __init__(
        self,
        max_workers: Optional[int] = None,
        executor_factory: Optional[Callable[[Task], Any]] = None
    ):
        self.max_workers = max_workers
        self.executor_factory = executor_factory or get_executor
        self._shutdown = False
        self._running_tasks: Dict[str, concurrent.futures.Future] = {}
        self._lock = threading.Lock()

        # Register signal handlers
        signal.signal(signal.SIGTERM, self._handle_shutdown)
        signal.signal(signal.SIGINT, self._handle_shutdown)

    def _handle_shutdown(self, signum, frame):
        """Handle shutdown signals gracefully."""
        logger.warning(f"Received signal {signum}, initiating graceful shutdown")
        self._shutdown = True

    def run(
        self,
        pipeline: Pipeline,
        params: Optional[Dict[str, Any]] = None,
        run_id: Optional[str] = None
    ) -> PipelineRun:
        """
        Execute a pipeline synchronously.

        Args:
            pipeline: The pipeline to execute
            params: Additional parameters to merge with global params
            run_id: Optional run ID (auto-generated if not provided)

        Returns:
            PipelineRun with execution results
        """
        # Validate pipeline
        is_valid, errors = pipeline.validate()
        if not is_valid:
            raise ValueError(f"Pipeline validation failed: {errors}")

        # Apply parameters
        if params:
            pipeline.set_global_params(params)

        # Start the run
        run = pipeline.start_run(run_id)
        context = ExecutionContext(pipeline, run)

        try:
            self._execute(pipeline, context)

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

    def _execute(self, pipeline: Pipeline, context: ExecutionContext) -> None:
        """Execute the pipeline tasks respecting dependencies."""
        dag = pipeline.dag
        max_parallel = min(
            self.max_workers or pipeline.config.max_parallel_tasks,
            pipeline.config.max_parallel_tasks
        )

        completed: Set[str] = set()
        running: Set[str] = set()
        failed: Set[str] = set()

        with concurrent.futures.ThreadPoolExecutor(max_workers=max_parallel) as executor:
            while not self._shutdown:
                # Check for completed futures
                done_futures = []
                for task_id, future in list(self._running_tasks.items()):
                    if future.done():
                        done_futures.append((task_id, future))

                # Process completed tasks
                for task_id, future in done_futures:
                    running.discard(task_id)
                    del self._running_tasks[task_id]

                    try:
                        result = future.result()
                        task = dag.get_task(task_id)
                        task.result = result
                        task.status = result.status

                        if result.status == TaskStatus.SUCCESS:
                            completed.add(task_id)
                            context.set_output(task_id, result.output)
                            logger.info(
                                f"Task '{task_id}' completed successfully "
                                f"in {result.duration_seconds:.2f}s"
                            )
                        else:
                            # Handle retry logic
                            if (task.attempt < task.retries and
                                    pipeline.config.retry_failed_tasks):
                                task.attempt += 1
                                task.status = TaskStatus.PENDING
                                logger.warning(
                                    f"Task '{task_id}' failed, scheduling retry "
                                    f"({task.attempt}/{task.retries})"
                                )
                            else:
                                failed.add(task_id)
                                logger.error(
                                    f"Task '{task_id}' failed: {result.error}"
                                )
                                if pipeline.config.fail_fast:
                                    self._cancel_running_tasks()
                                    raise RuntimeError(
                                        f"Task '{task_id}' failed: {result.error}"
                                    )
                    except Exception as e:
                        failed.add(task_id)
                        logger.exception(f"Task '{task_id}' raised exception")
                        if pipeline.config.fail_fast:
                            self._cancel_running_tasks()
                            raise

                # Check if we're done
                all_task_ids = {t.task_id for t in dag}
                if completed.union(failed) == all_task_ids:
                    break
                if failed and pipeline.config.fail_fast:
                    break

                # Get ready tasks
                ready_tasks = dag.get_ready_tasks(completed, running)

                # Filter out failed tasks and tasks already being processed
                ready_tasks = [
                    t for t in ready_tasks
                    if t.task_id not in failed
                    and t.task_id not in running
                    and t.status == TaskStatus.PENDING
                ]

                # Submit new tasks
                for task in ready_tasks:
                    if len(running) >= max_parallel:
                        break

                    task.status = TaskStatus.RUNNING
                    running.add(task.task_id)

                    # Merge task params with context
                    merged_params = {**context.global_params, **task.params}
                    task.params = merged_params

                    logger.info(f"Starting task '{task.task_id}'")
                    future = executor.submit(self._run_task, task)
                    self._running_tasks[task.task_id] = future

                # Brief sleep to prevent busy-waiting
                if not done_futures and not ready_tasks:
                    asyncio.get_event_loop().run_until_complete(asyncio.sleep(0.1))

    def _run_task(self, task: Task) -> TaskResult:
        """Execute a single task."""
        executor = self.executor_factory(task)
        return executor.execute()

    def _cancel_running_tasks(self) -> None:
        """Cancel all running task futures."""
        for task_id, future in self._running_tasks.items():
            if not future.done():
                future.cancel()
                logger.warning(f"Cancelled task '{task_id}'")


class AsyncPipelineRunner:
    """
    Asynchronous pipeline runner using asyncio.

    Better suited for I/O-bound tasks and AWS Batch job submissions.
    """

    def __init__(self, max_concurrent: int = 10):
        self.max_concurrent = max_concurrent
        self._shutdown = False
        self._semaphore: Optional[asyncio.Semaphore] = None

    async def run(
        self,
        pipeline: Pipeline,
        params: Optional[Dict[str, Any]] = None,
        run_id: Optional[str] = None
    ) -> PipelineRun:
        """Execute pipeline asynchronously."""
        is_valid, errors = pipeline.validate()
        if not is_valid:
            raise ValueError(f"Pipeline validation failed: {errors}")

        if params:
            pipeline.set_global_params(params)

        run = pipeline.start_run(run_id)
        context = ExecutionContext(pipeline, run)
        self._semaphore = asyncio.Semaphore(self.max_concurrent)

        try:
            await self._execute_async(pipeline, context)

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

    async def _execute_async(
        self,
        pipeline: Pipeline,
        context: ExecutionContext
    ) -> None:
        """Execute pipeline tasks asynchronously."""
        dag = pipeline.dag
        completed: Set[str] = set()
        failed: Set[str] = set()
        running: Dict[str, asyncio.Task] = {}

        while not self._shutdown:
            # Check completed async tasks
            done = [
                task_id for task_id, task in running.items()
                if task.done()
            ]

            for task_id in done:
                async_task = running.pop(task_id)
                try:
                    result = await async_task
                    task = dag.get_task(task_id)
                    task.result = result
                    task.status = result.status

                    if result.status == TaskStatus.SUCCESS:
                        completed.add(task_id)
                        context.set_output(task_id, result.output)
                    else:
                        failed.add(task_id)
                        if pipeline.config.fail_fast:
                            await self._cancel_all(running)
                            raise RuntimeError(f"Task '{task_id}' failed")
                except Exception:
                    failed.add(task_id)
                    if pipeline.config.fail_fast:
                        await self._cancel_all(running)
                        raise

            # Check completion
            all_ids = {t.task_id for t in dag}
            if completed.union(failed) == all_ids:
                break

            # Start ready tasks
            ready = dag.get_ready_tasks(completed, set(running.keys()))
            ready = [t for t in ready if t.task_id not in failed]

            for task in ready:
                task.status = TaskStatus.RUNNING
                merged_params = {**context.global_params, **task.params}
                task.params = merged_params

                async_task = asyncio.create_task(
                    self._run_task_async(task)
                )
                running[task.task_id] = async_task

            await asyncio.sleep(0.1)

    async def _run_task_async(self, task: Task) -> TaskResult:
        """Run a task with semaphore limiting."""
        async with self._semaphore:
            executor = get_executor(task)
            # Run in thread pool for blocking operations
            loop = asyncio.get_event_loop()
            return await loop.run_in_executor(None, executor.execute)

    async def _cancel_all(self, running: Dict[str, asyncio.Task]) -> None:
        """Cancel all running async tasks."""
        for task_id, task in running.items():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
