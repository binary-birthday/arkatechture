#!/usr/bin/env python3
"""
ETL Pipeline CLI

Command-line interface for running and managing ETL pipelines.
"""

import argparse
import sys
import os
from pathlib import Path
from typing import Optional
import json
import logging

from etl_pipeline.config.loader import ConfigLoader, load_pipeline_config
from etl_pipeline.core.runner import PipelineRunner, AsyncPipelineRunner
from etl_pipeline.utils.logging import setup_logging

logger = logging.getLogger(__name__)


def main():
    """Main entry point for the CLI."""
    parser = argparse.ArgumentParser(
        description="ETL Pipeline Runner - Execute data pipelines on AWS Batch",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Run a pipeline locally
  etl-pipeline run pipeline.yaml

  # Run on AWS Batch
  etl-pipeline run pipeline.yaml --executor batch

  # Validate a pipeline configuration
  etl-pipeline validate pipeline.yaml

  # Show pipeline structure
  etl-pipeline show pipeline.yaml

  # List tasks in execution order
  etl-pipeline list-tasks pipeline.yaml
        """
    )

    parser.add_argument(
        "--version", action="version", version="ETL Pipeline 0.1.0"
    )

    subparsers = parser.add_subparsers(dest="command", help="Available commands")

    # Run command
    run_parser = subparsers.add_parser("run", help="Run a pipeline")
    run_parser.add_argument("config", help="Path to pipeline YAML configuration")
    run_parser.add_argument(
        "--executor", "-e",
        choices=["local", "batch", "async"],
        default="local",
        help="Executor type (default: local)"
    )
    run_parser.add_argument(
        "--params", "-p",
        nargs="*",
        help="Additional parameters as KEY=VALUE pairs"
    )
    run_parser.add_argument(
        "--run-id",
        help="Optional run identifier"
    )
    run_parser.add_argument(
        "--max-parallel", "-j",
        type=int,
        default=10,
        help="Maximum parallel tasks (default: 10)"
    )
    run_parser.add_argument(
        "--batch-queue",
        help="AWS Batch job queue (for batch executor)"
    )
    run_parser.add_argument(
        "--batch-region",
        default="us-east-1",
        help="AWS region for Batch (default: us-east-1)"
    )

    # Validate command
    validate_parser = subparsers.add_parser(
        "validate", help="Validate pipeline configuration"
    )
    validate_parser.add_argument("config", help="Path to pipeline YAML configuration")

    # Show command
    show_parser = subparsers.add_parser(
        "show", help="Show pipeline structure and dependencies"
    )
    show_parser.add_argument("config", help="Path to pipeline YAML configuration")
    show_parser.add_argument(
        "--format", "-f",
        choices=["text", "json", "dot"],
        default="text",
        help="Output format (default: text)"
    )

    # List tasks command
    list_parser = subparsers.add_parser(
        "list-tasks", help="List tasks in execution order"
    )
    list_parser.add_argument("config", help="Path to pipeline YAML configuration")

    # Common arguments
    for p in [run_parser, validate_parser, show_parser, list_parser]:
        p.add_argument(
            "--log-level", "-l",
            choices=["DEBUG", "INFO", "WARNING", "ERROR"],
            default="INFO",
            help="Log level (default: INFO)"
        )
        p.add_argument(
            "--json-logs",
            action="store_true",
            help="Output logs in JSON format"
        )

    args = parser.parse_args()

    if not args.command:
        parser.print_help()
        sys.exit(1)

    # Setup logging
    setup_logging(
        level=args.log_level,
        json_format=getattr(args, "json_logs", False)
    )

    # Execute command
    try:
        if args.command == "run":
            return cmd_run(args)
        elif args.command == "validate":
            return cmd_validate(args)
        elif args.command == "show":
            return cmd_show(args)
        elif args.command == "list-tasks":
            return cmd_list_tasks(args)
    except Exception as e:
        logger.exception(f"Command failed: {e}")
        sys.exit(1)


def cmd_run(args) -> int:
    """Run a pipeline."""
    logger.info(f"Loading pipeline from {args.config}")
    pipeline = load_pipeline_config(args.config)

    # Parse additional parameters
    params = {}
    if args.params:
        for param in args.params:
            if "=" in param:
                key, value = param.split("=", 1)
                params[key] = value

    # Select executor
    if args.executor == "local":
        runner = PipelineRunner(max_workers=args.max_parallel)
        run = runner.run(pipeline, params=params, run_id=args.run_id)

    elif args.executor == "async":
        import asyncio
        runner = AsyncPipelineRunner(max_concurrent=args.max_parallel)
        run = asyncio.run(
            runner.run(pipeline, params=params, run_id=args.run_id)
        )

    elif args.executor == "batch":
        from etl_pipeline.aws.batch_runner import BatchPipelineRunner
        from etl_pipeline.aws.batch_executor import BatchConfig

        batch_config = BatchConfig(
            job_queue=args.batch_queue or pipeline.config.tags.get("job_queue", "default-queue"),
            region=args.batch_region
        )
        runner = BatchPipelineRunner(batch_config)
        run = runner.run(pipeline, params=params, run_id=args.run_id)

    # Print summary
    summary = pipeline.get_run_summary(run)
    print("\n" + "=" * 50)
    print("Pipeline Run Summary")
    print("=" * 50)
    print(f"Run ID: {summary['run_id']}")
    print(f"Status: {summary['status']}")
    print(f"Duration: {summary.get('duration_seconds', 'N/A')}s")
    print(f"Tasks: {summary['completed_tasks']}/{summary['total_tasks']} completed")
    if summary['failed_tasks'] > 0:
        print(f"Failed: {summary['failed_tasks']}")

    return 0 if summary['status'] == 'success' else 1


def cmd_validate(args) -> int:
    """Validate pipeline configuration."""
    logger.info(f"Validating pipeline configuration: {args.config}")

    try:
        pipeline = load_pipeline_config(args.config)
        is_valid, errors = pipeline.validate()

        if is_valid:
            print(f"✓ Pipeline '{pipeline.name}' is valid")
            print(f"  - {len(pipeline.dag)} tasks defined")
            print(f"  - {len(pipeline.dag.get_parallel_batches())} execution levels")
            return 0
        else:
            print(f"✗ Pipeline validation failed:")
            for error in errors:
                print(f"  - {error}")
            return 1

    except Exception as e:
        print(f"✗ Configuration error: {e}")
        return 1


def cmd_show(args) -> int:
    """Show pipeline structure."""
    pipeline = load_pipeline_config(args.config)

    if args.format == "text":
        print(f"\nPipeline: {pipeline.name}")
        print(f"Description: {pipeline.description}")
        print(f"Version: {pipeline.config.version}")
        print(f"\nExecution Graph:")
        print(pipeline.dag.visualize())

    elif args.format == "json":
        print(json.dumps(pipeline.to_dict(), indent=2))

    elif args.format == "dot":
        # Generate Graphviz DOT format
        print("digraph pipeline {")
        print("  rankdir=TB;")
        print(f'  label="{pipeline.name}";')
        print("  node [shape=box];")

        for task in pipeline.dag:
            print(f'  "{task.task_id}" [label="{task.name}"];')
            for dep in task.dependencies:
                print(f'  "{dep}" -> "{task.task_id}";')

        print("}")

    return 0


def cmd_list_tasks(args) -> int:
    """List tasks in execution order."""
    pipeline = load_pipeline_config(args.config)
    batches = pipeline.dag.get_parallel_batches()

    print(f"\nPipeline: {pipeline.name}")
    print(f"Total Tasks: {len(pipeline.dag)}")
    print(f"Execution Levels: {len(batches)}")
    print("\n" + "-" * 50)

    for i, batch in enumerate(batches):
        print(f"\nLevel {i + 1} (parallel):")
        for task_id in batch:
            task = pipeline.dag.get_task(task_id)
            deps = ", ".join(task.dependencies) if task.dependencies else "none"
            print(f"  • {task.name} ({task_id})")
            print(f"    Type: {task.task_type}, Deps: {deps}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
