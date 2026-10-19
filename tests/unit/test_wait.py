from datetime import UTC, datetime, timedelta

import pytest

from pixle_backup.core.errors import StateError
from pixle_backup.core.wait import GIB, WaitPolicy, can_finalize, ready_at

T0 = datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)


def test_min_wait_floor_applies_to_small_batches() -> None:
    policy = WaitPolicy()
    assert policy.wait_for(0) == timedelta(minutes=10)
    assert policy.wait_for(GIB // 2) == timedelta(minutes=10)


def test_wait_scales_with_size() -> None:
    policy = WaitPolicy()
    assert policy.wait_for(GIB) == timedelta(minutes=20)
    assert policy.wait_for(2 * GIB) == timedelta(minutes=40)


def test_custom_policy_values() -> None:
    policy = WaitPolicy(min_wait_minutes=1, minutes_per_gb=3)
    assert policy.wait_for(GIB) == timedelta(minutes=3)
    assert policy.wait_for(GIB // 10) == timedelta(minutes=1)


def test_ready_at_is_push_time_plus_wait() -> None:
    assert ready_at(T0, GIB, WaitPolicy()) == T0 + timedelta(minutes=20)


def test_ready_at_requires_aware_push_time() -> None:
    with pytest.raises(StateError):
        ready_at(datetime(2026, 1, 1, 12, 0, 0), GIB, WaitPolicy())


def test_boundary_is_inclusive() -> None:
    ready = T0 + timedelta(minutes=10)
    assert not can_finalize(ready - timedelta(seconds=1), ready)
    assert can_finalize(ready, ready)
    assert can_finalize(ready + timedelta(seconds=1), ready)


def test_missing_ready_at_is_a_hard_stop() -> None:
    with pytest.raises(StateError):
        can_finalize(T0, None)


def test_can_finalize_requires_aware_now() -> None:
    with pytest.raises(StateError):
        can_finalize(datetime(2026, 1, 1, 12, 0, 0), T0)
