# ETL Pipeline Runner

A Python framework for running ETL pipelines on AWS Batch with EC2 Spot Instances. Supports YAML configuration, parallel task execution, and dependency graphs.

## Features

- **YAML Configuration**: Define pipelines declaratively with YAML
- **Dependency Graph**: Automatic task ordering based on dependencies
- **Parallel Execution**: Run independent tasks concurrently
- **AWS Batch Integration**: Execute tasks on EC2 Spot Instances for cost optimization
- **Retry Logic**: Configurable retries with exponential backoff
- **Multiple Executors**: Local, async, and AWS Batch execution modes
- **Task Templates**: Reusable task configurations
- **Environment Variables**: Dynamic configuration with variable substitution

## Installation

```bash
pip install -e .
```

For AWS Batch execution:
```bash
pip install -e ".[aws]"
```

## Quick Start

### 1. Define a Pipeline (pipeline.yaml)

```yaml
name: my_etl_pipeline
description: Example ETL pipeline
max_parallel_tasks: 5

params:
  data_date: ${DATA_DATE:2024-01-01}

tasks:
  - id: extract
    name: Extract Data
    type: shell
    command: python extract.py --date ${data_date}
    timeout: 1800

  - id: transform
    name: Transform Data
    type: shell
    command: python transform.py
    depends_on:
      - extract

  - id: load
    name: Load Data
    type: shell
    command: python load.py
    depends_on:
      - transform
```

### 2. Run the Pipeline

```bash
# Run locally
etl-pipeline run pipeline.yaml

# Run with parameters
etl-pipeline run pipeline.yaml -p DATA_DATE=2024-03-01

# Run on AWS Batch
etl-pipeline run pipeline.yaml --executor batch --batch-queue my-queue
```

### 3. Validate Configuration

```bash
etl-pipeline validate pipeline.yaml
```

### 4. View Pipeline Structure

```bash
etl-pipeline show pipeline.yaml
```

## Pipeline Configuration

### Basic Structure

```yaml
name: pipeline_name
description: Pipeline description
version: "1.0.0"

max_parallel_tasks: 10
fail_fast: true
retry_failed_tasks: true

params:
  key: value

tasks:
  - id: task_id
    name: Task Name
    type: shell|python|spark
    command: command to run
    depends_on: [dependency_ids]
    timeout: 3600
    retries: 2
    resources:
      vcpus: 2
      memory: 4096
```

### Task Types

- **shell**: Execute shell commands
- **python**: Execute Python functions (module:function format)
- **spark**: Execute Spark jobs

### AWS Batch Configuration

```yaml
aws_batch:
  job_queue: my-job-queue
  job_definition: my-job-def
  use_spot: true
  spot_bid_percentage: 80
  region: us-east-1
```

### Task Templates

```yaml
task_templates:
  spark_job:
    type: shell
    resources:
      vcpus: 4
      memory: 16384
    retries: 2

tasks:
  - id: my_spark_task
    template: spark_job
    command: spark-submit job.py
```

## Python API

```python
from etl_pipeline import Pipeline, PipelineRunner
from etl_pipeline.config import load_pipeline_config

# Load from YAML
pipeline = load_pipeline_config("pipeline.yaml")

# Or build programmatically
pipeline = Pipeline(name="my_pipeline")
pipeline.add_task(
    task_id="extract",
    name="Extract Data",
    command="python extract.py"
)
pipeline.add_task(
    task_id="transform",
    name="Transform Data",
    command="python transform.py",
    dependencies=["extract"]
)

# Run the pipeline
runner = PipelineRunner(max_workers=5)
run = runner.run(pipeline, params={"date": "2024-01-01"})

print(f"Status: {run.status}")
```

## AWS Batch Setup

### 1. Create Infrastructure

```python
from etl_pipeline.aws import BatchInfrastructure

infra = BatchInfrastructure(region="us-east-1")
resources = infra.setup_complete_environment(
    prefix="my-etl",
    subnets=["subnet-xxx"],
    security_groups=["sg-xxx"],
    container_image="my-ecr-repo/etl:latest",
    use_spot=True
)
```

### 2. Build and Push Docker Image

```bash
# Build
docker build -t etl-pipeline -f etl_pipeline/Dockerfile .

# Tag and push to ECR
aws ecr get-login-password | docker login --username AWS --password-stdin $ECR_REPO
docker tag etl-pipeline:latest $ECR_REPO/etl-pipeline:latest
docker push $ECR_REPO/etl-pipeline:latest
```

### 3. Run on Batch

```bash
etl-pipeline run pipeline.yaml \
  --executor batch \
  --batch-queue my-etl-job-queue \
  --batch-region us-east-1
```

## Project Structure

```
etl_pipeline/
├── __init__.py
├── cli.py                 # Command-line interface
├── core/
│   ├── task.py           # Task definition and executors
│   ├── dag.py            # Dependency graph management
│   ├── pipeline.py       # Pipeline orchestration
│   └── runner.py         # Pipeline execution engine
├── config/
│   ├── loader.py         # YAML configuration loading
│   └── schema.py         # Configuration validation
├── aws/
│   ├── batch_executor.py # AWS Batch task executor
│   ├── batch_runner.py   # Batch pipeline runner
│   └── infrastructure.py # AWS resource management
├── utils/
│   ├── logging.py        # Logging configuration
│   └── retry.py          # Retry utilities
└── examples/
    ├── simple_pipeline.yaml
    ├── aws_batch_pipeline.yaml
    └── ml_training_pipeline.yaml
```

## Environment Variables

- `ENVIRONMENT`: Deployment environment (development, staging, production)
- `AWS_REGION`: AWS region for Batch execution
- `LOG_LEVEL`: Logging level (DEBUG, INFO, WARNING, ERROR)

## License

MIT License
