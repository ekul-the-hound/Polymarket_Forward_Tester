"""
Centralized configuration loader.

Reads `.env` (via python-dotenv) and `config.yaml`, with environment
variables taking precedence over YAML values. No secrets are hard-coded
anywhere in the source tree.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

# Load .env once at import time. `override=False` ensures real OS env vars
# (e.g. those set in CI or by the user's shell) take precedence over the
# file, which is the standard, safe behaviour.
_ENV_LOADED = load_dotenv(override=False)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Helpers for parsing env values
# ---------------------------------------------------------------------------


def env_str(key: str, default: str) -> str:
    val = os.getenv(key)
    return val if val is not None and val != "" else default


def env_bool(key: str, default: bool) -> bool:
    val = os.getenv(key)
    if val is None or val == "":
        return default
    return val.strip().lower() in {"1", "true", "yes", "on", "y"}


def env_float(key: str, default: float) -> float:
    val = os.getenv(key)
    if val is None or val == "":
        return default
    try:
        return float(val)
    except ValueError:
        logger.warning("Invalid float for env %s=%r — using default %s", key, val, default)
        return default


def env_int(key: str, default: int) -> int:
    val = os.getenv(key)
    if val is None or val == "":
        return default
    try:
        return int(val)
    except ValueError:
        logger.warning("Invalid int for env %s=%r — using default %s", key, val, default)
        return default


# ---------------------------------------------------------------------------
# Config dataclasses
# ---------------------------------------------------------------------------


@dataclass
class APIConfig:
    clob_url: str = "https://clob.polymarket.com"
    gamma_url: str = "https://gamma-api.polymarket.com"
    api_key: str = ""
    timeout_s: int = 10
    use_mock_data: bool = False


@dataclass
class AppConfig:
    title: str = "Polymarket Forward Tester"
    poll_interval_s: float = 1.0
    max_unique_markets: int = 50
    max_markets_per_key: int = 5
    initial_balance: float = 1000.0
    max_position_size: float = 100.0
    max_history_points: int = 3600
    max_error_log_entries: int = 100


@dataclass
class Settings:
    app: AppConfig = field(default_factory=AppConfig)
    api: APIConfig = field(default_factory=APIConfig)
    strategies: list[dict[str, Any]] = field(default_factory=list)
    log_level: str = "WARNING"


# ---------------------------------------------------------------------------
# Public loader
# ---------------------------------------------------------------------------


def _load_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        logger.info("Config file %s not found — using defaults", path)
        return {}
    try:
        with path.open("r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
            if not isinstance(data, dict):
                logger.warning("Config file %s did not yield a dict — ignoring", path)
                return {}
            return data
    except yaml.YAMLError as exc:
        logger.error("YAML parse error in %s: %s", path, exc)
        return {}


def load_settings(config_path: str | Path = "config.yaml") -> Settings:
    """
    Build a Settings object from `config.yaml` overlaid with environment
    variable overrides. Always returns a usable Settings instance.
    """
    yaml_data = _load_yaml(Path(config_path))

    app_yaml = yaml_data.get("app", {}) or {}
    api_yaml = yaml_data.get("api", {}) or {}

    app = AppConfig(
        title=app_yaml.get("title", AppConfig.title),
        poll_interval_s=env_float("POLL_INTERVAL_S", float(app_yaml.get("poll_interval_s", AppConfig.poll_interval_s))),
        max_unique_markets=env_int("MAX_UNIQUE_MARKETS", int(app_yaml.get("max_unique_markets", AppConfig.max_unique_markets))),
        max_markets_per_key=env_int("MAX_MARKETS_PER_KEY", int(app_yaml.get("max_markets_per_key", AppConfig.max_markets_per_key))),
        initial_balance=env_float("INITIAL_BALANCE", float(app_yaml.get("initial_balance", AppConfig.initial_balance))),
        max_position_size=env_float("MAX_POSITION_SIZE", float(app_yaml.get("max_position_size", AppConfig.max_position_size))),
        max_history_points=env_int("MAX_HISTORY_POINTS", int(app_yaml.get("max_history_points", AppConfig.max_history_points))),
        max_error_log_entries=int(app_yaml.get("max_error_log_entries", AppConfig.max_error_log_entries)),
    )

    api = APIConfig(
        clob_url=env_str("POLYMARKET_CLOB_URL", api_yaml.get("clob_url", APIConfig.clob_url)),
        gamma_url=env_str("POLYMARKET_GAMMA_URL", api_yaml.get("gamma_url", APIConfig.gamma_url)),
        api_key=env_str("POLYMARKET_API_KEY", ""),
        timeout_s=env_int("API_TIMEOUT_S", int(api_yaml.get("timeout_s", APIConfig.timeout_s))),
        use_mock_data=env_bool("USE_MOCK_DATA", bool(api_yaml.get("use_mock_data", APIConfig.use_mock_data))),
    )

    strategies = yaml_data.get("strategies") or []
    if not isinstance(strategies, list):
        logger.warning("`strategies` in config.yaml is not a list — ignoring")
        strategies = []

    log_level = env_str("LOG_LEVEL", "WARNING").upper()
    if log_level not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
        log_level = "WARNING"

    return Settings(app=app, api=api, strategies=strategies, log_level=log_level)


def configure_logging(level: str = "WARNING") -> None:
    """Set up root logger. Idempotent — safe to call multiple times."""
    logging.basicConfig(
        level=getattr(logging, level, logging.WARNING),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        force=False,
    )
