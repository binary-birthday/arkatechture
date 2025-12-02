"""
ETL Pipeline Runner

A framework for running ETL pipelines on AWS Batch with EC2 Spot instances.
Supports YAML configuration, parallel task execution, and dependency graphs.
"""

__version__ = "0.1.0"
__author__ = "ETL Pipeline Team"

from etl_pipeline.core.pipeline import Pipeline
from etl_pipeline.core.task import Task
from etl_pipeline.core.dag import DAG
from etl_pipeline.core.runner import PipelineRunner

__all__ = ["Pipeline", "Task", "DAG", "PipelineRunner"]
