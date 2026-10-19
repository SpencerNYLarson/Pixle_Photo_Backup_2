"""Keep the PC awake during transfers.

Wraps ``SetThreadExecutionState`` on Windows so a long ``push``/``resume``
is not interrupted by display/system sleep. No-op on other platforms and
never raises: if the Win32 call is unavailable the transfer still runs.
"""

from __future__ import annotations

import contextlib
import os
from collections.abc import Iterator


@contextlib.contextmanager
def keep_awake() -> Iterator[None]:
    """Prevent system sleep for the duration of the block (Windows only)."""
    if os.name != "nt":
        yield
        return
    try:
        import ctypes

        ES_CONTINUOUS = 0x80000000
        ES_SYSTEM_REQUIRED = 0x00000001
        ctypes.windll.kernel32.SetThreadExecutionState(  # type: ignore[attr-defined]
            ES_CONTINUOUS | ES_SYSTEM_REQUIRED
        )
    except Exception:
        yield
        return
    try:
        yield
    finally:
        try:
            import ctypes

            ES_CONTINUOUS = 0x80000000
            ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS)  # type: ignore[attr-defined]
        except Exception:
            pass
