"""Wait policy: pure math over an injected clock. No sleeping here."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from pixle_backup.core.errors import StateError

GIB = 1024**3


@dataclass(frozen=True)
class WaitPolicy:
    min_wait_minutes: float = 10.0
    minutes_per_gb: float = 20.0

    def wait_for(self, size_bytes: int) -> timedelta:
        gib = size_bytes / GIB
        return timedelta(minutes=max(self.min_wait_minutes, gib * self.minutes_per_gb))


def ready_at(push_completed_at: datetime, size_bytes: int, policy: WaitPolicy) -> datetime:
    """Store-time calculation: when the batch may be finalized."""
    _require_aware(push_completed_at)
    return push_completed_at + policy.wait_for(size_bytes)


def can_finalize(now: datetime, batch_ready_at: datetime | None) -> bool:
    """Boundary is inclusive: now >= ready_at allows finalize.

    A batch without wait metadata is a hard stop, never a silent pass.
    """
    _require_aware(now)
    if batch_ready_at is None:
        raise StateError("batch has no ready_at (missing wait metadata); refusing to finalize")
    _require_aware(batch_ready_at)
    return now >= batch_ready_at


def _require_aware(moment: datetime) -> None:
    if moment.tzinfo is None or moment.tzinfo.utcoffset(moment) is None:
        raise ValueError(f"timezone-aware datetime required, got naive: {moment!r}")
