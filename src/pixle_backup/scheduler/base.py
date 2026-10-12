"""Scheduler port: schedule an automatic resume, or cancel it."""

from __future__ import annotations

from datetime import datetime
from typing import Protocol


class Scheduler(Protocol):
    def schedule_resume(self, at: datetime) -> None: ...

    def cancel(self) -> None: ...

    def is_armed(self) -> bool: ...
