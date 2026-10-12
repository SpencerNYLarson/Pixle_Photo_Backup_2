"""Start/stop the headless emulator container for the emulator test tier."""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from pathlib import Path

SDK_ROOT = Path(os.environ.get("ANDROID_SDK_ROOT", "/ssd/spencer/android-sdk"))
AVD_HOME = SDK_ROOT / "avd"
AVD_NAME = os.environ.get("PIXLE_EMULATOR_AVD", "pixle")
IMAGE = os.environ.get("PIXLE_EMULATOR_IMAGE", "pixle-emulator")
CONTAINER = "pixle-emulator-test"
HOST_ADB = SDK_ROOT / "platform-tools" / "adb"
BOOT_TIMEOUT_SECONDS = 600.0


def _run(args: list[str], timeout: float = 120.0) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args, capture_output=True, text=True, encoding="utf-8", timeout=timeout
    )


def start_emulator() -> dict:
    repo_root = Path(__file__).resolve().parents[2]
    if not HOST_ADB.is_file():
        raise RuntimeError(f"adb not found at {HOST_ADB}; run tools/emulator/setup_sdk.sh first")
    dockerfile_dir = str(repo_root / "tools" / "emulator")
    build = _run(["docker", "build", "-t", IMAGE, dockerfile_dir], timeout=600)
    if build.returncode != 0:
        raise RuntimeError(f"docker build failed:\n{build.stderr}")
    _run(["docker", "rm", "-f", CONTAINER])
    avd_dir = AVD_HOME / f"{AVD_NAME}.avd"
    for lock in avd_dir.glob("*.lock"):
        lock.unlink(missing_ok=True)
    shutil.rmtree(AVD_HOME / "running", ignore_errors=True)
    kvm_gid = os.stat("/dev/kvm").st_gid
    started = _run(
        [
            "docker",
            "run",
            "-d",
            "--name",
            CONTAINER,
            "--user",
            f"{os.getuid()}:{os.getgid()}",
            "--group-add",
            str(kvm_gid),
            "-e",
            "HOME=/tmp",
            "--device",
            "/dev/kvm",
            "-p",
            "5555:6555",
            "-v",
            f"{SDK_ROOT}:/opt/android-sdk",
            "-v",
            f"{AVD_HOME}:/tmp/.android/avd",
            "-e",
            "ANDROID_AVD_HOME=/tmp/.android/avd",
            IMAGE,
            "/usr/local/bin/emulator-entrypoint",
            "-avd",
            AVD_NAME,
            "-no-window",
            "-no-audio",
            "-no-boot-anim",
            "-gpu",
            "swiftshader_indirect",
            "-no-snapshot",
        ]
    )
    if started.returncode != 0:
        raise RuntimeError(f"docker run failed:\n{started.stderr}")
    serial = "localhost:5555"
    _run([str(HOST_ADB), "start-server"])
    deadline = time.monotonic() + BOOT_TIMEOUT_SECONDS
    connected = False
    while time.monotonic() < deadline:
        if not connected:
            connect = _run([str(HOST_ADB), "connect", serial])
            connected = "connected" in connect.stdout
            if not connected:
                time.sleep(2.0)
                continue
        probe = _run([str(HOST_ADB), "-s", serial, "shell", "getprop", "sys.boot_completed"])
        if probe.returncode == 0 and probe.stdout.strip() == "1":
            return {"serial": serial, "adb_path": HOST_ADB, "container": CONTAINER}
        time.sleep(3.0)
    logs = _run(["docker", "logs", "--tail", "80", CONTAINER])
    raise RuntimeError(
        f"emulator did not boot within {BOOT_TIMEOUT_SECONDS}s\n{logs.stdout}\n{logs.stderr}"
    )


def stop_emulator(info: dict) -> None:
    _run([str(info["adb_path"]), "disconnect", info["serial"]])
    _run(["docker", "rm", "-f", info["container"]])
