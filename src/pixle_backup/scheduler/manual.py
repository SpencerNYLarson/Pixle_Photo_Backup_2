"""Manual scheduler: dev and non-Windows; records the resume time only."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass
class ManualScheduler:
    scheduled_for: datetime | None = None

    def schedule_resume(self, at: datetime) -> None:
        self.scheduled_for = at

    def cancel(self) -> None:
        self.scheduled_for = None

    def is_armed(self) -> bool:
        return self.scheduled_for is not None
