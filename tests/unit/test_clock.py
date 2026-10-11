from datetime import UTC, datetime, timedelta

from pixle_backup.clock import FrozenClock, SystemClock


def test_system_clock_returns_aware_time() -> None:
    moment = SystemClock().now()
    assert moment.tzinfo is not None


def test_frozen_clock_holds_and_advances() -> None:
    frozen = FrozenClock(datetime(2026, 5, 1, 12, 0, 0, tzinfo=UTC))
    assert frozen.now() == datetime(2026, 5, 1, 12, 0, 0, tzinfo=UTC)
    frozen.advance(timedelta(minutes=5))
    assert frozen.now() == datetime(2026, 5, 1, 12, 5, 0, tzinfo=UTC)
