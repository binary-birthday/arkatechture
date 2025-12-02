# ETL Pipeline Docker Image
# Optimized for running on AWS Batch with EC2 Spot instances

FROM python:3.11-slim as base

# Set environment variables
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# Install system dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    git \
    && rm -rf /var/lib/apt/lists/*

# Create app user
RUN useradd --create-home --shell /bin/bash etl

WORKDIR /app

# Install Python dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy application code
COPY . .

# Install the package
RUN pip install -e .

# Switch to non-root user
USER etl

# Default command
ENTRYPOINT ["python", "-m", "etl_pipeline.cli"]
CMD ["--help"]

# -------------------------------------------------------------------
# Build stages for different use cases
# -------------------------------------------------------------------

# Stage for Spark workloads
FROM base as spark

USER root

# Install Java and Spark
RUN apt-get update && apt-get install -y --no-install-recommends \
    openjdk-17-jre-headless \
    && rm -rf /var/lib/apt/lists/*

ENV JAVA_HOME=/usr/lib/jvm/java-17-openjdk-amd64
ENV SPARK_VERSION=3.5.0
ENV SPARK_HOME=/opt/spark
ENV PATH=$PATH:$SPARK_HOME/bin

RUN curl -fsSL https://archive.apache.org/dist/spark/spark-${SPARK_VERSION}/spark-${SPARK_VERSION}-bin-hadoop3.tgz \
    | tar -xz -C /opt/ \
    && mv /opt/spark-${SPARK_VERSION}-bin-hadoop3 ${SPARK_HOME}

# Install PySpark
RUN pip install pyspark==${SPARK_VERSION}

USER etl

# -------------------------------------------------------------------
# Stage for GPU/ML workloads
# -------------------------------------------------------------------

FROM nvidia/cuda:12.1.0-runtime-ubuntu22.04 as gpu

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

RUN apt-get update && apt-get install -y --no-install-recommends \
    python3.11 \
    python3-pip \
    python3.11-venv \
    curl \
    git \
    && rm -rf /var/lib/apt/lists/*

# Create symlinks for python
RUN ln -sf /usr/bin/python3.11 /usr/bin/python \
    && ln -sf /usr/bin/pip3 /usr/bin/pip

# Create app user
RUN useradd --create-home --shell /bin/bash etl

WORKDIR /app

# Install Python dependencies including GPU libraries
COPY requirements.txt requirements-gpu.txt* ./
RUN pip install --no-cache-dir -r requirements.txt \
    && if [ -f requirements-gpu.txt ]; then pip install --no-cache-dir -r requirements-gpu.txt; fi

# Copy application code
COPY . .
RUN pip install -e .

USER etl

ENTRYPOINT ["python", "-m", "etl_pipeline.cli"]
