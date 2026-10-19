"""Configuration: schema, load, save, validation.

JSON keys keep the v1 camelCase names so existing config files load; dead v1
keys are ignored and dropped on the next save. Relative source/destination
paths resolve against the config file's directory.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pixle_backup.core.errors import ConfigError
from pixle_backup.core.jsonio import atomic_write_json
from pixle_backup.core.pathguard import roots_disjoint, validate_device_path
from pixle_backup.core.wait import WaitPolicy
from pixle_backup.paths import config_dir

CONFIG_FILENAME = "pixle.config.json"
DEFAULT_ANDROID_PATH = "/sdcard/DCIM/PixleBackup"
DEFAULT_RESERVE_ABSOLUTE_BYTES = 2 * 1024**3
DEFAULT_BATCH_MAX_FILES = 200
DEFAULT_BATCH_MAX_BYTES = 500 * 1024**2


@dataclass(frozen=True)
class BatchPolicy:
    max_files: int = DEFAULT_BATCH_MAX_FILES
    max_bytes: int = DEFAULT_BATCH_MAX_BYTES


@dataclass(frozen=True)
class ThermalPolicy:
    block_start_c: float = 41.0
    pause_c: float = 43.0
    resume_c: float = 40.0


@dataclass(frozen=True)
class ReservePolicy:
    percent_free: float = 0.15
    absolute_bytes: int = DEFAULT_RESERVE_ABSOLUTE_BYTES

    def reserve_for(self, free_bytes: int) -> int:
        """Bytes to keep free: max(free x percentFree, absoluteBytes)."""
        return max(int(free_bytes * self.percent_free), self.absolute_bytes)


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int = 3
    backoff_seconds: tuple[float, ...] = (1.0, 3.0, 7.0, 15.0, 30.0)


@dataclass(frozen=True)
class Config:
    source_path: Path
    destination_path: Path
    android_path: str = DEFAULT_ANDROID_PATH
    adb_path: str | None = None
    adb_serial: str = ""
    reserve_android: ReservePolicy = field(
        default_factory=lambda: ReservePolicy(percent_free=0.60)
    )
    reserve_windows: ReservePolicy = field(default_factory=ReservePolicy)
    wait: WaitPolicy = field(default_factory=WaitPolicy)
    retry: RetryPolicy = field(default_factory=RetryPolicy)
    timeouts: dict[str, dict[str, float]] = field(default_factory=dict)
    batch: BatchPolicy = field(default_factory=BatchPolicy)
    thermal: ThermalPolicy = field(default_factory=ThermalPolicy)


def load_config(path: Path | None = None) -> Config:
    path = Path(path) if path is not None else config_dir() / CONFIG_FILENAME
    if not path.exists():
        raise ConfigError(f"config file not found: {path}")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ConfigError(f"cannot read config {path}: {exc}") from exc
    return config_from_dict(raw, base_dir=path.parent)


def save_config(config: Config, path: Path | None = None) -> None:
    path = Path(path) if path is not None else config_dir() / CONFIG_FILENAME
    atomic_write_json(path, config_to_dict(config))


def config_from_dict(raw: Any, base_dir: Path) -> Config:
    if not isinstance(raw, dict):
        raise ConfigError("config must be a JSON object")
    base_dir = Path(base_dir).resolve()

    source = _required_dir(raw, "sourcePath", base_dir)
    destination = _required_dir(raw, "destinationPath", base_dir)
    if not roots_disjoint(source, destination):
        raise ConfigError(
            f"sourcePath and destinationPath must not overlap: {source} vs {destination}"
        )

    try:
        android_path = validate_device_path(_string(raw, "androidPath", DEFAULT_ANDROID_PATH))
    except ValueError as exc:
        raise ConfigError(f"androidPath invalid: {exc}") from exc

    return Config(
        source_path=source,
        destination_path=destination,
        android_path=android_path,
        adb_path=_optional_string(raw, "adbPath"),
        adb_serial=_string(raw, "adbSerial", ""),
        reserve_android=_reserve_policy(raw, "android", ReservePolicy(percent_free=0.60)),
        reserve_windows=_reserve_policy(raw, "windows", ReservePolicy()),
        wait=_wait_policy(raw),
        retry=_retry_policy(raw),
        timeouts=_timeouts(raw),
        batch=_batch_policy(raw),
        thermal=_thermal_policy(raw),
    )


def config_to_dict(config: Config) -> dict[str, Any]:
    return {
        "sourcePath": str(config.source_path),
        "destinationPath": str(config.destination_path),
        "androidPath": config.android_path,
        "adbPath": config.adb_path,
        "adbSerial": config.adb_serial,
        "reservePolicy": {
            "android": _reserve_to_dict(config.reserve_android),
            "windows": _reserve_to_dict(config.reserve_windows),
        },
        "waitTimePolicy": {
            "minWaitMinutes": config.wait.min_wait_minutes,
            "minutesPerGB": config.wait.minutes_per_gb,
        },
        "retryPolicy": {
            "maxAttempts": config.retry.max_attempts,
            "backoffSeconds": list(config.retry.backoff_seconds),
        },
        "timeouts": {op: dict(params) for op, params in config.timeouts.items()},
        "batchPolicy": {
            "maxFiles": config.batch.max_files,
            "maxBytes": config.batch.max_bytes,
        },
        "thermalPolicy": {
            "blockStartC": config.thermal.block_start_c,
            "pauseC": config.thermal.pause_c,
            "resumeC": config.thermal.resume_c,
        },
    }


def _reserve_to_dict(policy: ReservePolicy) -> dict[str, Any]:
    return {"percentFree": policy.percent_free, "absoluteBytes": policy.absolute_bytes}


def _required_dir(raw: dict[str, Any], key: str, base_dir: Path) -> Path:
    value = raw.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{key} must be a non-empty path string")
    path = Path(value)
    if not path.is_absolute():
        path = base_dir / path
    return path.resolve()


def _string(raw: dict[str, Any], key: str, default: str) -> str:
    value = raw.get(key, default)
    if value is None:
        return default
    if not isinstance(value, str):
        raise ConfigError(f"{key} must be a string")
    return value


def _optional_string(raw: dict[str, Any], key: str) -> str | None:
    value = raw.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise ConfigError(f"{key} must be a string or null")
    return value


def _number(raw: dict[str, Any], key: str, default: float) -> float:
    value = raw.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"{key} must be a number")
    return float(value)


def _integer(raw: dict[str, Any], key: str, default: int) -> int:
    value = raw.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"{key} must be an integer")
    return value


def _reserve_policy(raw: dict[str, Any], target: str, default: ReservePolicy) -> ReservePolicy:
    block = raw.get("reservePolicy")
    if block is None:
        return default
    if not isinstance(block, dict):
        raise ConfigError("reservePolicy must be an object")
    section = block.get(target)
    if section is None:
        return default
    if not isinstance(section, dict):
        raise ConfigError(f"reservePolicy.{target} must be an object")
    percent = _number(section, "percentFree", default.percent_free)
    absolute = _integer(section, "absoluteBytes", default.absolute_bytes)
    if not 0.0 <= percent < 1.0:
        raise ConfigError(f"reservePolicy.{target}.percentFree must be in [0, 1)")
    if absolute < 0:
        raise ConfigError(f"reservePolicy.{target}.absoluteBytes must be >= 0")
    return ReservePolicy(percent_free=percent, absolute_bytes=absolute)


def _wait_policy(raw: dict[str, Any]) -> WaitPolicy:
    block = raw.get("waitTimePolicy")
    if block is None:
        return WaitPolicy()
    if not isinstance(block, dict):
        raise ConfigError("waitTimePolicy must be an object")
    min_wait = _number(block, "minWaitMinutes", 10.0)
    per_gb = _number(block, "minutesPerGB", 20.0)
    if min_wait < 0:
        raise ConfigError("waitTimePolicy.minWaitMinutes must be >= 0")
    if per_gb < 0:
        raise ConfigError("waitTimePolicy.minutesPerGB must be >= 0")
    return WaitPolicy(min_wait_minutes=min_wait, minutes_per_gb=per_gb)


def _retry_policy(raw: dict[str, Any]) -> RetryPolicy:
    block = raw.get("retryPolicy")
    if block is None:
        return RetryPolicy()
    if not isinstance(block, dict):
        raise ConfigError("retryPolicy must be an object")
    max_attempts = _integer(block, "maxAttempts", 3)
    if max_attempts < 1:
        raise ConfigError("retryPolicy.maxAttempts must be >= 1")
    backoff = block.get("backoffSeconds", [1, 3, 7, 15, 30])
    if not isinstance(backoff, list) or not backoff:
        raise ConfigError("retryPolicy.backoffSeconds must be a non-empty list")
    for item in backoff:
        if isinstance(item, bool) or not isinstance(item, (int, float)) or item <= 0:
            raise ConfigError("retryPolicy.backoffSeconds entries must be positive numbers")
    return RetryPolicy(max_attempts=max_attempts, backoff_seconds=tuple(float(b) for b in backoff))


def _batch_policy(raw: dict[str, Any]) -> BatchPolicy:
    block = raw.get("batchPolicy")
    if block is None:
        return BatchPolicy()
    if not isinstance(block, dict):
        raise ConfigError("batchPolicy must be an object")
    max_files = _integer(block, "maxFiles", DEFAULT_BATCH_MAX_FILES)
    max_bytes = _integer(block, "maxBytes", DEFAULT_BATCH_MAX_BYTES)
    if max_files < 1:
        raise ConfigError("batchPolicy.maxFiles must be >= 1")
    if max_bytes < 1:
        raise ConfigError("batchPolicy.maxBytes must be >= 1")
    return BatchPolicy(max_files=max_files, max_bytes=max_bytes)


def _thermal_policy(raw: dict[str, Any]) -> ThermalPolicy:
    block = raw.get("thermalPolicy")
    if block is None:
        return ThermalPolicy()
    if not isinstance(block, dict):
        raise ConfigError("thermalPolicy must be an object")
    block_start = _number(block, "blockStartC", 41.0)
    pause = _number(block, "pauseC", 43.0)
    resume = _number(block, "resumeC", 40.0)
    for name, value in (("blockStartC", block_start), ("pauseC", pause), ("resumeC", resume)):
        if not 0.0 <= value <= 100.0:
            raise ConfigError(f"thermalPolicy.{name} must be in [0, 100]")
    if resume > pause:
        raise ConfigError("thermalPolicy.resumeC must not exceed pauseC")
    return ThermalPolicy(block_start_c=block_start, pause_c=pause, resume_c=resume)


def _timeouts(raw: dict[str, Any]) -> dict[str, dict[str, float]]:
    block = raw.get("timeouts")
    if block is None:
        return {}
    if not isinstance(block, dict):
        raise ConfigError("timeouts must be an object of per-operation settings")
    result: dict[str, dict[str, float]] = {}
    for op, params in block.items():
        if not isinstance(params, dict):
            raise ConfigError(f"timeouts.{op} must be an object")
        if op == "push" and "hardSeconds" in params:
            raise ConfigError(
                "timeouts.push.hardSeconds is not supported "
                "(push uses baseSeconds/minSeconds/maxSeconds/throughputMBps)"
            )
        cleaned: dict[str, float] = {}
        for name, value in params.items():
            if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
                raise ConfigError(f"timeouts.{op}.{name} must be a positive number")
            cleaned[str(name)] = float(value)
        result[str(op)] = cleaned
    return result
