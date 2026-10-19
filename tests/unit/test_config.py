from pathlib import Path

import pytest

from pixle_backup.config import (
    BatchPolicy,
    ReservePolicy,
    RetryPolicy,
    ThermalPolicy,
    config_from_dict,
    config_to_dict,
    load_config,
    save_config,
)
from pixle_backup.core.errors import ConfigError
from pixle_backup.core.wait import WaitPolicy


def base_dict(tmp_path: Path) -> dict[str, object]:
    return {
        "sourcePath": str(tmp_path / "src"),
        "destinationPath": str(tmp_path / "dst"),
    }


def test_minimal_config_gets_defaults(tmp_path: Path) -> None:
    config = config_from_dict(base_dict(tmp_path), base_dir=tmp_path)
    assert config.android_path == "/sdcard/DCIM/PixleBackup"
    assert config.adb_path is None
    assert config.adb_serial == ""
    assert config.wait == WaitPolicy()
    assert config.retry == RetryPolicy()
    assert config.reserve_android == ReservePolicy(percent_free=0.60)
    assert config.reserve_windows == ReservePolicy()
    assert config.timeouts == {}
    assert config.batch == BatchPolicy()
    assert config.thermal == ThermalPolicy()


def test_batch_and_thermal_policies_flow_through(tmp_path: Path) -> None:
    raw = base_dict(tmp_path)
    raw["batchPolicy"] = {"maxFiles": 50, "maxBytes": 10**6}
    raw["thermalPolicy"] = {"blockStartC": 40.0, "pauseC": 42.0, "resumeC": 39.0}
    config = config_from_dict(raw, base_dir=tmp_path)
    assert config.batch == BatchPolicy(max_files=50, max_bytes=10**6)
    assert config.thermal == ThermalPolicy(block_start_c=40.0, pause_c=42.0, resume_c=39.0)
    assert load_config_roundtrip_preserves(config, tmp_path)


def load_config_roundtrip_preserves(config, tmp_path: Path) -> bool:
    path = tmp_path / "config" / "pixle.config.json"
    save_config(config, path)
    return load_config(path) == config


@pytest.mark.parametrize(
    "overrides",
    [
        {"batchPolicy": {"maxFiles": 0, "maxBytes": 10}},
        {"batchPolicy": {"maxFiles": 10, "maxBytes": 0}},
        {"batchPolicy": "nope"},
        {"thermalPolicy": {"blockStartC": -1, "pauseC": 43, "resumeC": 40}},
        {"thermalPolicy": {"blockStartC": 41, "pauseC": 43, "resumeC": 44}},
        {"thermalPolicy": "nope"},
    ],
)
def test_bad_batch_and_thermal_policies_are_rejected(
    tmp_path: Path, overrides: dict[str, object]
) -> None:
    raw = base_dict(tmp_path)
    raw.update(overrides)
    with pytest.raises(ConfigError):
        config_from_dict(raw, base_dir=tmp_path)


def test_save_load_roundtrip(tmp_path: Path) -> None:
    config = config_from_dict(base_dict(tmp_path), base_dir=tmp_path)
    path = tmp_path / "config" / "pixle.config.json"
    save_config(config, path)
    assert load_config(path) == config


def test_relative_paths_resolve_against_config_dir(tmp_path: Path) -> None:
    data = {"sourcePath": "photos/in", "destinationPath": "photos/out"}
    config = config_from_dict(data, base_dir=tmp_path)
    assert config.source_path == (tmp_path / "photos/in").resolve()
    assert config.destination_path == (tmp_path / "photos/out").resolve()


@pytest.mark.parametrize(
    "src,dst",
    [("same", "same"), ("outer", "outer/inner"), ("outer/inner", "outer")],
)
def test_overlapping_roots_rejected(tmp_path: Path, src: str, dst: str) -> None:
    data = {"sourcePath": str(tmp_path / src), "destinationPath": str(tmp_path / dst)}
    with pytest.raises(ConfigError):
        config_from_dict(data, base_dir=tmp_path)


def expect_invalid(tmp_path: Path, overrides: dict[str, object]) -> None:
    data = base_dict(tmp_path)
    data.update(overrides)
    with pytest.raises(ConfigError):
        config_from_dict(data, base_dir=tmp_path)


@pytest.mark.parametrize(
    "overrides",
    [
        {"waitTimePolicy": {"minWaitMinutes": "ten"}},
        {"waitTimePolicy": {"minutesPerGB": -1}},
        {"reservePolicy": {"windows": {"percentFree": 1.5}}},
        {"reservePolicy": {"android": {"absoluteBytes": -5}}},
        {"reservePolicy": "wide open"},
        {"retryPolicy": {"maxAttempts": 0}},
        {"retryPolicy": {"backoffSeconds": []}},
        {"retryPolicy": {"backoffSeconds": [0]}},
        {"androidPath": "relative/path"},
        {"androidPath": "/sdcard/../DCIM"},
        {"timeouts": {"push": {"hardSeconds": "soon"}}},
        {"timeouts": {"push": "fast"}},
        {"sourcePath": 123},
        {"sourcePath": ""},
    ],
)
def test_invalid_configs_are_rejected(tmp_path: Path, overrides: dict[str, object]) -> None:
    expect_invalid(tmp_path, overrides)


def test_missing_destination_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ConfigError):
        config_from_dict({"sourcePath": str(tmp_path / "src")}, base_dir=tmp_path)


def test_v1_config_loads_and_dead_keys_drop(tmp_path: Path) -> None:
    data = base_dict(tmp_path)
    data.update(
        {
            "maxBatchSizeGb": 0.04,
            "waitHours": 4.0,
            "manifestPath": "state/batches.json",
            "indexPath": "state/index.json",
            "checksumAlgorithm": "SHA-256",
            "cleanupRetentionHours": 0,
            "_legacy_reservePercent": 0.1,
        }
    )
    config = config_from_dict(data, base_dir=tmp_path)
    out = config_to_dict(config)
    for dead in (
        "maxBatchSizeGb",
        "waitHours",
        "manifestPath",
        "indexPath",
        "checksumAlgorithm",
        "cleanupRetentionHours",
    ):
        assert dead not in out


def test_adb_path_string_and_null(tmp_path: Path) -> None:
    data = base_dict(tmp_path)
    data["adbPath"] = "/opt/platform-tools/adb"
    assert config_from_dict(data, base_dir=tmp_path).adb_path == "/opt/platform-tools/adb"
    data["adbPath"] = 5
    with pytest.raises(ConfigError):
        config_from_dict(data, base_dir=tmp_path)


def test_wait_policy_values_flow_through(tmp_path: Path) -> None:
    data = base_dict(tmp_path)
    data["waitTimePolicy"] = {"minWaitMinutes": 2.5, "minutesPerGB": 3}
    config = config_from_dict(data, base_dir=tmp_path)
    assert config.wait == WaitPolicy(min_wait_minutes=2.5, minutes_per_gb=3.0)


def test_timeouts_shape_is_validated(tmp_path: Path) -> None:
    data = base_dict(tmp_path)
    data["timeouts"] = {"push": {"baseSeconds": 30}, "df": {"hardSeconds": 10}}
    config = config_from_dict(data, base_dir=tmp_path)
    assert config.timeouts == {"push": {"baseSeconds": 30.0}, "df": {"hardSeconds": 10.0}}


def test_push_hard_seconds_is_rejected(tmp_path: Path) -> None:
    data = base_dict(tmp_path)
    data["timeouts"] = {"push": {"hardSeconds": 120}}
    with pytest.raises(ConfigError):
        config_from_dict(data, base_dir=tmp_path)


def test_load_config_errors(tmp_path: Path) -> None:
    with pytest.raises(ConfigError):
        load_config(tmp_path / "nope.json")
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(bad)
