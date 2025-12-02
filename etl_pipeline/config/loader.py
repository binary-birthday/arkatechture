"""
YAML Configuration Loader for ETL Pipelines.
"""

import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Union
import logging

import yaml

from etl_pipeline.core.pipeline import Pipeline, PipelineConfig
from etl_pipeline.core.task import Task
from etl_pipeline.config.schema import validate_config

logger = logging.getLogger(__name__)


class ConfigError(Exception):
    """Configuration loading or parsing error."""
    pass


class EnvironmentResolver:
    """Resolves environment variables and expressions in config values."""

    ENV_PATTERN = re.compile(r'\$\{([^}:]+)(?::([^}]*))?\}')

    @classmethod
    def resolve(cls, value: Any) -> Any:
        """Recursively resolve environment variables in a value."""
        if isinstance(value, str):
            return cls._resolve_string(value)
        elif isinstance(value, dict):
            return {k: cls.resolve(v) for k, v in value.items()}
        elif isinstance(value, list):
            return [cls.resolve(item) for item in value]
        return value

    @classmethod
    def _resolve_string(cls, value: str) -> str:
        """Resolve environment variables in a string."""
        def replacer(match):
            var_name = match.group(1)
            default = match.group(2)
            env_value = os.environ.get(var_name)
            if env_value is None:
                if default is not None:
                    return default
                raise ConfigError(
                    f"Environment variable '{var_name}' not set and no default provided"
                )
            return env_value

        return cls.ENV_PATTERN.sub(replacer, value)


class ConfigLoader:
    """
    Loads ETL pipeline configurations from YAML files.

    Supports:
    - Environment variable interpolation: ${VAR_NAME} or ${VAR_NAME:default}
    - Include directives for modular configs
    - Task inheritance/templates
    - Multiple configuration files
    """

    def __init__(
        self,
        config_dir: Optional[Path] = None,
        resolve_env: bool = True
    ):
        self.config_dir = Path(config_dir) if config_dir else Path.cwd()
        self.resolve_env = resolve_env
        self._loaded_files: set = set()
        self._task_templates: Dict[str, Dict] = {}

    def load(self, config_path: Union[str, Path]) -> Pipeline:
        """
        Load a pipeline from a YAML configuration file.

        Args:
            config_path: Path to the YAML configuration file

        Returns:
            Configured Pipeline instance
        """
        config_path = Path(config_path)
        if not config_path.is_absolute():
            config_path = self.config_dir / config_path

        if not config_path.exists():
            raise ConfigError(f"Configuration file not found: {config_path}")

        logger.info(f"Loading pipeline configuration from {config_path}")
        config_data = self._load_yaml(config_path)

        # Validate configuration
        errors = validate_config(config_data)
        if errors:
            raise ConfigError(f"Configuration validation failed:\n" + "\n".join(errors))

        # Resolve environment variables
        if self.resolve_env:
            config_data = EnvironmentResolver.resolve(config_data)

        # Process includes
        if "includes" in config_data:
            config_data = self._process_includes(config_data, config_path.parent)

        # Load task templates
        if "task_templates" in config_data:
            self._task_templates.update(config_data["task_templates"])

        return self._build_pipeline(config_data)

    def _load_yaml(self, path: Path) -> Dict:
        """Load and parse a YAML file."""
        if path in self._loaded_files:
            raise ConfigError(f"Circular include detected: {path}")
        self._loaded_files.add(path)

        try:
            with open(path, 'r') as f:
                return yaml.safe_load(f) or {}
        except yaml.YAMLError as e:
            raise ConfigError(f"YAML parsing error in {path}: {e}")

    def _process_includes(self, config: Dict, base_dir: Path) -> Dict:
        """Process include directives to merge configurations."""
        includes = config.pop("includes", [])
        merged = {}

        for include_path in includes:
            include_file = base_dir / include_path
            if not include_file.exists():
                raise ConfigError(f"Include file not found: {include_file}")

            included_config = self._load_yaml(include_file)
            if self.resolve_env:
                included_config = EnvironmentResolver.resolve(included_config)
            merged = self._deep_merge(merged, included_config)

        # Current config takes precedence
        return self._deep_merge(merged, config)

    def _deep_merge(self, base: Dict, override: Dict) -> Dict:
        """Deep merge two dictionaries."""
        result = base.copy()
        for key, value in override.items():
            if key in result and isinstance(result[key], dict) and isinstance(value, dict):
                result[key] = self._deep_merge(result[key], value)
            else:
                result[key] = value
        return result

    def _build_pipeline(self, config: Dict) -> Pipeline:
        """Build a Pipeline instance from configuration data."""
        # Create pipeline config
        pipeline_config = PipelineConfig(
            name=config["name"],
            description=config.get("description", ""),
            version=config.get("version", "1.0.0"),
            max_parallel_tasks=config.get("max_parallel_tasks", 10),
            fail_fast=config.get("fail_fast", True),
            retry_failed_tasks=config.get("retry_failed_tasks", True),
            tags=config.get("tags", {}),
            schedule=config.get("schedule"),
            notification_config=config.get("notifications", {})
        )

        # Create pipeline
        pipeline = Pipeline(
            name=config["name"],
            description=config.get("description", ""),
            config=pipeline_config
        )

        # Set global parameters
        if "params" in config:
            pipeline.set_global_params(config["params"])

        # Add tasks
        for task_config in config.get("tasks", []):
            task = self._build_task(task_config)
            pipeline.dag.add_task(task)

        logger.info(
            f"Loaded pipeline '{pipeline.name}' with {len(pipeline.dag)} tasks"
        )
        return pipeline

    def _build_task(self, task_config: Dict) -> Task:
        """Build a Task instance from configuration data."""
        # Apply template if specified
        if "template" in task_config:
            template_name = task_config.pop("template")
            if template_name not in self._task_templates:
                raise ConfigError(f"Unknown task template: {template_name}")
            template = self._task_templates[template_name].copy()
            task_config = self._deep_merge(template, task_config)

        # Build resources configuration
        resources = task_config.get("resources", {})
        resources.setdefault("vcpus", 1)
        resources.setdefault("memory", 2048)
        resources.setdefault("gpu", 0)

        return Task(
            task_id=task_config["id"],
            name=task_config.get("name", task_config["id"]),
            task_type=task_config.get("type", "shell"),
            command=task_config.get("command", ""),
            dependencies=task_config.get("depends_on", []),
            params=task_config.get("params", {}),
            retries=task_config.get("retries", 0),
            retry_delay=task_config.get("retry_delay", 30),
            timeout=task_config.get("timeout", 3600),
            resources=resources,
            env_vars=task_config.get("env", {})
        )


def load_pipeline_config(
    config_path: Union[str, Path],
    config_dir: Optional[Path] = None
) -> Pipeline:
    """
    Convenience function to load a pipeline from a YAML config file.

    Args:
        config_path: Path to the YAML configuration file
        config_dir: Base directory for resolving relative paths

    Returns:
        Configured Pipeline instance
    """
    loader = ConfigLoader(config_dir=config_dir)
    return loader.load(config_path)
