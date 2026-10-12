from pathlib import Path

import pytest

from pixle_backup.config import Config, ReservePolicy, RetryPolicy
from pixle_backup.core.wait import WaitPolicy
from pixle_backup.device.base import (
    DeviceError,
    DeviceInfo,
    DeviceNotFoundError,
    DeviceOfflineError,
    DeviceState,
)
from pixle_backup.pipeline.preflight import run_preflight, select_device


class _StubDevice:
    def __init__(self, infos: list[DeviceInfo], capabilities: dict[str, bool] | None = None):
        self._infos = infos
        self._capabilities = capabilities or {}

    def list_devices(self, timeout: float | None = None) -> list[DeviceInfo]:
        return list(self._infos)

    def capabilities(self, serial: str, timeout: float | None = None) -> dict[str, bool]:
        return dict(self._capabilities)


def _config(tmp_path: Path, **overrides: object) -> Config:
    values: dict[str, object] = {
        "source_path": tmp_path / "source",
        "destination_path": tmp_path / "destination",
        "reserve_android": ReservePolicy(0.0, 0),
        "reserve_windows": ReservePolicy(0.0, 0),
        "wait": WaitPolicy(),
        "retry": RetryPolicy(max_attempts=1),
    }
    values.update(overrides)
    return Config(**values)  # type: ignore[arg-type]


def test_no_device_is_not_found(tmp_path: Path) -> None:
    with pytest.raises(DeviceNotFoundError, match="no device connected"):
        select_device(_StubDevice([]), _config(tmp_path))


def test_configured_serial_missing_is_not_found(tmp_path: Path) -> None:
    device = _StubDevice([DeviceInfo("S1", DeviceState.DEVICE)])
    with pytest.raises(DeviceNotFoundError, match="configured device not connected"):
        select_device(device, _config(tmp_path, adb_serial="OTHER"))


def test_offline_device_is_offline_error(tmp_path: Path) -> None:
    device = _StubDevice([DeviceInfo("S1", DeviceState.OFFLINE)])
    with pytest.raises(DeviceOfflineError, match="not ready"):
        select_device(device, _config(tmp_path))


def test_multiple_devices_is_a_device_error(tmp_path: Path) -> None:
    device = _StubDevice(
        [DeviceInfo("S1", DeviceState.DEVICE), DeviceInfo("S2", DeviceState.DEVICE)]
    )
    with pytest.raises(DeviceError, match="multiple devices"):
        select_device(device, _config(tmp_path))


def test_single_ready_device_is_selected(tmp_path: Path) -> None:
    device = _StubDevice([DeviceInfo("S1", DeviceState.DEVICE)])
    assert select_device(device, _config(tmp_path)).serial == "S1"


def test_run_preflight_reports_device_error_for_typed_raise(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.mkdir()
    report = run_preflight(_config(tmp_path), _StubDevice([]))
    assert report.device_error is not None
    with pytest.raises(DeviceNotFoundError, match="no device connected"):
        report.raise_for_failures()


def test_run_preflight_flags_low_destination_space(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.mkdir()
    device = _StubDevice([DeviceInfo("S1", DeviceState.DEVICE)], {"tar": True})
    config = _config(tmp_path, reserve_windows=ReservePolicy(0.0, 10**18))
    report = run_preflight(config, device)
    assert report.device_error is None
    assert any("low on space" in message for message in report.failures)
