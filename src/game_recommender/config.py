"""Load local project settings without importing Spark or API dependencies."""

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class Settings:
    """Shared settings for data access and Spark startup."""

    data_root: str = "data"
    spark_master: str = "local[2]"


def load_settings(config_path: Path | None = None) -> Settings:
    """Read optional TOML settings and apply environment overrides.

    Paths and URIs are preserved as strings. Relative paths are interpreted by
    the caller, typically from the project root.
    """
    values = {}
    if config_path is not None:
        with config_path.open("rb") as config_file:
            values = tomllib.load(config_file)

    defaults = Settings()
    resolved = {
        name: os.environ.get(f"GAME_RECOMMENDER_{name.upper()}", values.get(name, fallback))
        for name, fallback in (
            ("data_root", defaults.data_root),
            ("spark_master", defaults.spark_master),
        )
    }
    for name, value in resolved.items():
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{name} must be a non-empty string")

    return Settings(**resolved)
