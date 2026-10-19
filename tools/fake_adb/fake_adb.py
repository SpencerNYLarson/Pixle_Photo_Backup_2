#!/usr/bin/env python3
"""Scripted fake adb for tests. Controlled entirely by a JSON state file.

The state file path comes from FAKE_ADB_STATE. Real files back the fake
device, so push/extract/remove genuinely move bytes. Supported invocations
and the state schema are documented in docs/testing.md.
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import sys
import tarfile
import time
from pathlib import Path

SUPPORTED_SHELL = {
    "mkdir": "mkdir",
    "df": "df",
    "rm": "rm",
    "rmdir": "rmdir",
    "command": "capability",
    "true": "noop",
    "test": "test",
    "am": "scan",
    "dumpsys": "battery",
}


def load_state(state_path: Path) -> dict:
    with state_path.open(encoding="utf-8") as handle:
        return json.load(handle)


def save_state(state_path: Path, state: dict) -> None:
    state_path.write_text(json.dumps(state), encoding="utf-8")


def record_call(state_path: Path, state: dict, key: str, argv: list[str]) -> None:
    state.setdefault("calls", []).append({"key": key, "argv": list(argv)})
    save_state(state_path, state)


def take_fail(state_path: Path, state: dict, key: str) -> bool:
    pending = state.setdefault("fail_next", {}).get(key, 0)
    if pending > 0:
        state["fail_next"][key] = pending - 1
        save_state(state_path, state)
        return True
    return False


def shell_key(command: str) -> str:
    try:
        tokens = shlex.split(command)
    except ValueError:
        return "unknown"
    if not tokens:
        return "unknown"
    if tokens[0] == "cd":
        return "tar" if "tar" in tokens else "unknown"
    if tokens[0] == "find":
        if "-type" in tokens:
            index = tokens.index("-type")
            if index + 1 < len(tokens) and tokens[index + 1] == "f":
                return "find"
        return "prune"
    return SUPPORTED_SHELL.get(tokens[0], "unknown")


def device_local(state: dict, device_path: str) -> Path:
    segments = device_path.strip("/").split("/")
    if not device_path.startswith("/") or any(s in ("", ".", "..") for s in segments):
        raise ValueError(f"unsafe device path: {device_path!r}")
    return Path(state["device_root"]).joinpath(*segments)


def fail(message: str) -> int:
    print(f"fake_adb: {message}", file=sys.stderr)
    return 1


def handle_devices(state: dict) -> int:
    print("List of devices attached")
    if state.get("attached", True):
        print(f"{state['serial']}\t{state.get('state', 'device')}")
    print()
    return 0


def handle_state(state: dict) -> int:
    print(state.get("state", "device"))
    return 0


def handle_wait(state: dict) -> int:
    current = state.get("state", "device")
    if current == "device":
        return 0
    if current == "unauthorized":
        return fail("device unauthorized. This adb server's $ADB_VENDOR_KEYS is not set")
    return fail("device offline")


def handle_push(state: dict, args: list[str]) -> int:
    if len(args) < 3:
        return fail("usage: adb push LOCAL REMOTE")
    source = Path(args[1])
    if not source.is_file():
        return fail(f"error: cannot stat '{source}': No such file or directory")
    destination_dir = device_local(state, args[2])
    if not destination_dir.is_dir():
        return fail(
            f"error: failed to copy '{source}' to '{args[2]}/{source.name}': "
            "remote path does not exist"
        )
    shutil.copyfile(source, destination_dir / source.name)
    print(f"{source}: 1 file pushed, 0 skipped.")
    return 0


def handle_shell(state: dict, command: str) -> int:
    try:
        tokens = shlex.split(command)
    except ValueError:
        return fail(f"cannot parse shell command: {command!r}")
    key = shell_key(command)
    if key == "noop":
        return 0
    if key == "tar":
        return _shell_tar(state, tokens)
    if key == "mkdir":
        return _shell_mkdir(state, tokens)
    if key == "df":
        return _shell_df(state, tokens)
    if key == "find":
        return _shell_find(state, tokens)
    if key == "prune":
        return _shell_prune(state, tokens)
    if key == "rm":
        return _shell_rm(state, tokens)
    if key == "rmdir":
        return _shell_rmdir(state, tokens)
    if key == "capability":
        return _shell_capability(state, tokens)
    if key == "test":
        return _shell_test(state, tokens)
    if key == "scan":
        return _shell_scan(state, tokens)
    if key == "battery":
        return _shell_battery(state, tokens)
    return fail(f"unsupported shell command: {command!r}")


def _shell_tar(state: dict, tokens: list[str]) -> int:
    directory = device_local(state, tokens[1])
    archive = tokens[5]
    archive_path = directory / archive
    if not archive_path.is_file():
        return fail(f"tar: {archive}: No such file or directory")
    with tarfile.open(archive_path) as bundle:
        bundle.extractall(directory, filter="data")
    return 0


def _shell_mkdir(state: dict, tokens: list[str]) -> int:
    device_local(state, tokens[2]).mkdir(parents=True, exist_ok=True)
    return 0


def _shell_df(state: dict, tokens: list[str]) -> int:
    path = tokens[2]
    free = int(state.get("free_bytes", 100 * 1024**3))
    blocks = free // 1024
    print("Filesystem     1K-blocks    Used Available Use% Mounted on")
    print(f"/dev/fuse      33554432   100 {blocks}   1% {path}")
    return 0


def _shell_find(state: dict, tokens: list[str]) -> int:
    directory = tokens[1]
    base = device_local(state, directory)
    if not base.is_dir():
        return fail(f"find: {directory}: No such file or directory")
    prefix = directory.rstrip("/")
    for path in sorted(base.rglob("*")):
        if path.is_file():
            print(f"{prefix}/{path.relative_to(base).as_posix()}")
    return 0


def _shell_prune(state: dict, tokens: list[str]) -> int:
    directory = tokens[1]
    base = device_local(state, directory)
    if not base.is_dir():
        return fail(f"find: {directory}: No such file or directory")
    prefix = directory.rstrip("/")
    for path in sorted(base.rglob("*")):
        if path.is_dir():
            print(f"{prefix}/{path.relative_to(base).as_posix()}")
    return 0


def _shell_rmdir(state: dict, tokens: list[str]) -> int:
    target = device_local(state, tokens[1])
    try:
        target.rmdir()
    except OSError as exc:
        return fail(f"rmdir: {tokens[1]}: {exc.strerror or 'failed'}")
    return 0


def _shell_rm(state: dict, tokens: list[str]) -> int:
    target = device_local(state, tokens[2])
    if not target.exists():
        return 0
    if target.is_dir():
        return fail(f"rm: {tokens[2]}: Is a directory")
    target.unlink()
    return 0


def _shell_capability(state: dict, tokens: list[str]) -> int:
    command = tokens[2]
    capabilities = state.get("capabilities", {})
    if capabilities.get(command, False):
        print(f"/system/bin/{command}")
        return 0
    print(f"command: {command}: not found", file=sys.stderr)
    return 1


def _shell_test(state: dict, tokens: list[str]) -> int:
    if len(tokens) == 3 and tokens[1] == "-d":
        return 0 if device_local(state, tokens[2]).is_dir() else 1
    return 2


def _shell_scan(state: dict, tokens: list[str]) -> int:
    print("Broadcast completed: result=0")
    return 0


def _shell_battery(state: dict, tokens: list[str]) -> int:
    temp_c = float(state.get("battery_temp_c", 30.0))
    print("Current Battery Service state:")
    print(f"  temperature: {int(temp_c * 10)}")
    return 0


def main() -> int:
    state_env = os.environ.get("FAKE_ADB_STATE")
    if not state_env:
        print("fake_adb: FAKE_ADB_STATE is not set", file=sys.stderr)
        return 2
    state_path = Path(state_env)
    if not state_path.is_file():
        print(f"fake_adb: state file not found: {state_path}", file=sys.stderr)
        return 2
    state = load_state(state_path)

    argv = sys.argv[1:]
    serial: str | None = None
    args = argv
    if len(argv) >= 2 and argv[0] == "-s":
        serial = argv[1]
        args = argv[2:]

    if args and args[0] == "devices":
        key = "devices"
    elif args and args[0] == "get-state":
        key = "state"
    elif args and args[0] == "wait-for-device":
        key = "wait"
    elif args and args[0] == "push":
        key = "push"
    elif args and args[0] == "pull":
        record_call(state_path, state, "pull", argv)
        print("fake_adb: pull is not part of the v2 device contract", file=sys.stderr)
        return 1
    elif args and args[0] == "shell":
        key = shell_key(args[1] if len(args) > 1 else "")
    else:
        print(f"fake_adb: unsupported invocation: {argv!r}", file=sys.stderr)
        return 2

    record_call(state_path, state, key, argv)

    delay_ms = state.get("delay_ms", {}).get(key)
    if delay_ms:
        time.sleep(delay_ms / 1000.0)

    if key != "devices":
        if not state.get("attached", True):
            return fail(f"error: device '{serial}' not found")
        if serial is not None and serial != state.get("serial"):
            return fail(f"error: device '{serial}' not found")

    if key not in ("devices", "state", "wait"):
        if take_fail(state_path, state, key):
            return fail(f"simulated failure for {key}")
        current = state.get("state", "device")
        if current == "unauthorized":
            return fail("device unauthorized. This adb server's $ADB_VENDOR_KEYS is not set")
        if current == "offline":
            return fail("device offline")

    if key == "devices":
        return handle_devices(state)
    if key == "state":
        return handle_state(state)
    if key == "wait":
        return handle_wait(state)
    if key == "push":
        return handle_push(state, args)
    return handle_shell(state, args[1] if len(args) > 1 else "")


if __name__ == "__main__":
    sys.exit(main())
