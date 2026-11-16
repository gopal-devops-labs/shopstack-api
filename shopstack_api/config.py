"""Settings for the API tier.

Every setting comes from an environment variable, so the same code runs on a
laptop, in a container, on a VM (systemd unit) or in Kubernetes without changes.

Secrets (DATABASE_URL, ADMIN_API_KEY) can also be read from a file: set
NAME_FILE to a path instead of NAME. Docker secrets, Kubernetes Secret volumes,
the Secrets Store CSI driver, Vault Agent and Ansible-templated files all hand
secrets to an application this way, so the app never needs a cloud SDK to get them.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass

from . import SERVICE_NAME, __version__

LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")
LOG_FORMATS = ("json", "text")


class ConfigError(ValueError):
    """A setting is missing or invalid. The service refuses to start."""


def read_setting(env: Mapping[str, str], name: str, default: str | None = None) -> str | None:
    """Return NAME, or the contents of the file named by NAME_FILE (which wins)."""
    file_path = env.get(f"{name}_FILE")
    if file_path:
        try:
            with open(file_path, encoding="utf-8") as handle:
                return handle.read().strip()
        except OSError as exc:
            raise ConfigError(f"{name}_FILE is set but {file_path} cannot be read ({exc.strerror})") from exc
    value = env.get(name)
    if value is None or value.strip() == "":
        return default
    return value.strip()


def _bool(env: Mapping[str, str], name: str, default: bool) -> bool:
    value = read_setting(env, name)
    if value is None:
        return default
    if value.lower() in ("1", "true", "yes", "on"):
        return True
    if value.lower() in ("0", "false", "no", "off"):
        return False
    raise ConfigError(f"{name} must be true or false, got {value!r}")


def _int(env: Mapping[str, str], name: str, default: int, minimum: int, maximum: int) -> int:
    value = read_setting(env, name)
    if value is None:
        return default
    try:
        number = int(value)
    except ValueError as exc:
        raise ConfigError(f"{name} must be a whole number, got {value!r}") from exc
    if not minimum <= number <= maximum:
        raise ConfigError(f"{name} must be between {minimum} and {maximum}, got {number}")
    return number


def _float(env: Mapping[str, str], name: str, default: float, minimum: float, maximum: float) -> float:
    value = read_setting(env, name)
    if value is None:
        return default
    try:
        number = float(value)
    except ValueError as exc:
        raise ConfigError(f"{name} must be a number, got {value!r}") from exc
    if not minimum <= number <= maximum:
        raise ConfigError(f"{name} must be between {minimum} and {maximum}, got {number}")
    return number


def _choice(env: Mapping[str, str], name: str, default: str, choices: tuple[str, ...], upper: bool = False) -> str:
    value = read_setting(env, name, default) or default
    value = value.upper() if upper else value.lower()
    if value not in choices:
        raise ConfigError(f"{name} must be one of {', '.join(choices)}, got {value!r}")
    return value


@dataclass(frozen=True)
class Settings:
    database_url: str = "sqlite:///./data/shopstack.db"
    admin_api_key: str | None = None
    environment: str = "local"
    app_version: str = __version__
    git_sha: str = "unknown"
    build_time: str = "unknown"
    log_level: str = "INFO"
    log_format: str = "json"
    docs_enabled: bool = True
    db_pool_size: int = 5
    db_statement_timeout_ms: int = 5000
    readiness_timeout_seconds: float = 2.0
    chaos_latency_ms: int = 0
    chaos_error_rate: float = 0.0
    otel_enabled: bool = False
    otel_service_name: str = SERVICE_NAME


def load_settings(env: Mapping[str, str] | None = None) -> Settings:
    env = os.environ if env is None else env
    database_url = read_setting(env, "DATABASE_URL", Settings.database_url) or Settings.database_url
    if not database_url.startswith(("sqlite:", "postgresql:", "postgresql+psycopg:", "postgres:")):
        raise ConfigError("DATABASE_URL must start with sqlite:/// or postgresql://")
    return Settings(
        database_url=database_url,
        admin_api_key=read_setting(env, "ADMIN_API_KEY"),
        environment=read_setting(env, "APP_ENV", Settings.environment) or Settings.environment,
        app_version=read_setting(env, "APP_VERSION", __version__) or __version__,
        git_sha=read_setting(env, "GIT_SHA", Settings.git_sha) or Settings.git_sha,
        build_time=read_setting(env, "BUILD_TIME", Settings.build_time) or Settings.build_time,
        log_level=_choice(env, "LOG_LEVEL", Settings.log_level, LOG_LEVELS, upper=True),
        log_format=_choice(env, "LOG_FORMAT", Settings.log_format, LOG_FORMATS),
        docs_enabled=_bool(env, "DOCS_ENABLED", Settings.docs_enabled),
        db_pool_size=_int(env, "DB_POOL_SIZE", Settings.db_pool_size, 1, 50),
        db_statement_timeout_ms=_int(env, "DB_STATEMENT_TIMEOUT_MS", Settings.db_statement_timeout_ms, 0, 600_000),
        readiness_timeout_seconds=_float(env, "READINESS_TIMEOUT_SECONDS", Settings.readiness_timeout_seconds, 0.1, 30),
        chaos_latency_ms=_int(env, "CHAOS_LATENCY_MS", 0, 0, 30_000),
        chaos_error_rate=_float(env, "CHAOS_ERROR_RATE", 0.0, 0.0, 1.0),
        otel_enabled=_bool(env, "OTEL_ENABLED", Settings.otel_enabled),
        otel_service_name=read_setting(env, "OTEL_SERVICE_NAME", SERVICE_NAME) or SERVICE_NAME,
    )
