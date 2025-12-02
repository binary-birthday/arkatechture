"""Setup configuration for ETL Pipeline."""

from setuptools import setup, find_packages

with open("README.md", "r", encoding="utf-8") as f:
    long_description = f.read()

with open("requirements.txt", "r", encoding="utf-8") as f:
    requirements = [
        line.strip()
        for line in f
        if line.strip() and not line.startswith("#")
    ]

setup(
    name="etl-pipeline",
    version="0.1.0",
    author="ETL Pipeline Team",
    author_email="data-engineering@company.com",
    description="ETL Pipeline Runner for AWS Batch with EC2 Spot Instances",
    long_description=long_description,
    long_description_content_type="text/markdown",
    url="https://github.com/company/etl-pipeline",
    packages=find_packages(exclude=["tests", "tests.*"]),
    classifiers=[
        "Development Status :: 4 - Beta",
        "Intended Audience :: Developers",
        "License :: OSI Approved :: MIT License",
        "Operating System :: OS Independent",
        "Programming Language :: Python :: 3",
        "Programming Language :: Python :: 3.9",
        "Programming Language :: Python :: 3.10",
        "Programming Language :: Python :: 3.11",
        "Topic :: Software Development :: Libraries :: Python Modules",
        "Topic :: System :: Distributed Computing",
    ],
    python_requires=">=3.9",
    install_requires=requirements,
    extras_require={
        "dev": [
            "pytest>=7.0.0",
            "pytest-asyncio>=0.21.0",
            "pytest-cov>=4.0.0",
            "moto>=4.0.0",
            "mypy>=1.4.0",
            "black>=23.0.0",
            "isort>=5.12.0",
            "flake8>=6.0.0",
        ],
        "spark": [
            "pyspark>=3.4.0",
        ],
        "ml": [
            "torch>=2.0.0",
            "tensorflow>=2.13.0",
            "mlflow>=2.5.0",
        ],
    },
    entry_points={
        "console_scripts": [
            "etl-pipeline=etl_pipeline.cli:main",
        ],
    },
    include_package_data=True,
    package_data={
        "etl_pipeline": [
            "examples/*.yaml",
        ],
    },
)
