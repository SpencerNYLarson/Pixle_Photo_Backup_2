from pathlib import Path

import pytest

from pixle_backup.core.errors import PreflightError
from pixle_backup.device.adb import (
    parse_battery_temp,
    parse_devices_output,
    parse_df_output,
    parse_find_output,
    resolve_adb_path,
)
from pixle_backup.device.base import DeviceError, DeviceInfo, DeviceState


def test_parse_devices_normal_output() -> None:
    output = "List of devices attached\nABC123\tdevice\nDEF456\toffline\n\n"
    assert parse_devices_output(output) == [
        DeviceInfo(serial="ABC123", state=DeviceState.DEVICE),
        DeviceInfo(serial="DEF456", state=DeviceState.OFFLINE),
    ]


def test_parse_devices_skips_daemon_noise() -> None:
    output = (
        "* daemon not running; starting now at tcp:5037\n"
        "* daemon started successfully\n"
        "List of devices attached\n"
        "XYZ\tunauthorized\n"
        "\n"
    )
    assert parse_devices_output(output) == [
        DeviceInfo(serial="XYZ", state=DeviceState.UNAUTHORIZED)
    ]


def test_parse_devices_empty_and_unknown_states() -> None:
    assert parse_devices_output("List of devices attached\n\n") == []
    assert parse_devices_output("List of devices attached\nS1\tbootloader\n") == [
        DeviceInfo(serial="S1", state=DeviceState.UNKNOWN)
    ]


def test_parse_df_takes_last_parseable_row() -> None:
    output = (
        "Filesystem     1K-blocks     Used Available Use% Mounted on\n"
        "/dev/block/dm-4  115348736 1234567 114114169   2% /data\n"
        "/dev/fuse        115348736 1234567 114000000   2% /sdcard\n"
    )
    assert parse_df_output(output) == 114000000 * 1024


def test_parse_df_rejects_garbage() -> None:
    with pytest.raises(DeviceError):
        parse_df_output("Filesystem 1K-blocks Used Available Use% Mounted on\n")
    with pytest.raises(DeviceError):
        parse_df_output("not df output at all\n")


def test_parse_find_strips_prefix_sorts_and_skips_stray_lines() -> None:
    output = (
        "/sdcard/DCIM/PixleBackup/top.txt\n"
        "\n"
        "/sdcard/DCIM/PixleBackup/2024/IMG_1.jpg\n"
        "unexpected line\n"
        "/sdcard/DCIM/PixleBackup\n"
    )
    assert parse_find_output(output, "/sdcard/DCIM/PixleBackup") == [
        "2024/IMG_1.jpg",
        "top.txt",
    ]


def test_parse_find_empty_output() -> None:
    assert parse_find_output("", "/sdcard/DCIM/PixleBackup") == []


def test_parse_battery_temp_reads_tenths_of_a_degree() -> None:
    output = "Current Battery Service state:\n  temperature: 320\n"
    assert parse_battery_temp(output) == 32.0


def test_parse_battery_temp_returns_none_when_missing_or_garbage() -> None:
    assert parse_battery_temp("no temperature here\n") is None
    assert parse_battery_temp("temperature: hot\n") is None


def test_resolve_adb_prefers_config_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    configured = tmp_path / "adb-custom"
    configured.write_text("#!/bin/sh\n")
    monkeypatch.setenv("PIXLE_ADB", str(tmp_path / "adb-env"))
    (tmp_path / "adb-env").write_text("#!/bin/sh\n")
    assert resolve_adb_path(str(configured)) == str(configured)


def test_resolve_adb_uses_env_then_bundled_then_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env_adb = tmp_path / "adb-env"
    env_adb.write_text("#!/bin/sh\n")
    monkeypatch.setenv("PIXLE_ADB", str(env_adb))
    assert resolve_adb_path(None) == str(env_adb)

    monkeypatch.delenv("PIXLE_ADB")
    root = tmp_path / "app"
    platform_tools = root / "platform-tools"
    platform_tools.mkdir(parents=True)
    bundled = platform_tools / "adb"
    bundled.write_text("#!/bin/sh\n")
    monkeypatch.setattr("pixle_backup.device.adb.app_root", lambda: root)
    assert resolve_adb_path(None) == str(bundled)

    bundled.unlink()
    monkeypatch.setattr("pixle_backup.device.adb.app_root", lambda: tmp_path / "empty")
    monkeypatch.setattr("pixle_backup.device.adb.shutil.which", lambda name: "/usr/bin/adb")
    assert resolve_adb_path(None) == "/usr/bin/adb"


def test_resolve_adb_missing_raises_preflight_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("PIXLE_ADB", raising=False)
    monkeypatch.setattr("pixle_backup.device.adb.app_root", lambda: tmp_path / "empty")
    monkeypatch.setattr("pixle_backup.device.adb.shutil.which", lambda name: None)
    with pytest.raises(PreflightError):
        resolve_adb_path(None)
