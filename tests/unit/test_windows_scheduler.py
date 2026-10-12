from datetime import UTC, datetime

from pixle_backup.scheduler.manual import ManualScheduler
from pixle_backup.scheduler.windows import (
    TASK_NAME,
    build_resume_command,
    create_task_args,
    delete_task_args,
    query_task_args,
)


def test_create_task_args_never_schedules_early() -> None:
    exact = datetime(2026, 5, 1, 12, 10, 0, tzinfo=UTC)
    args = create_task_args(exact, "cmd")
    assert args[args.index("/ST") + 1] == "12:10"
    assert args[args.index("/SD") + 1] == "05/01/2026"
    one_second_late = datetime(2026, 5, 1, 12, 10, 1, tzinfo=UTC)
    args = create_task_args(one_second_late, "cmd")
    assert args[args.index("/ST") + 1] == "12:11"


def test_create_task_args_rolls_over_midnight() -> None:
    near_midnight = datetime(2026, 5, 1, 23, 59, 30, tzinfo=UTC)
    args = create_task_args(near_midnight, "cmd")
    assert args[args.index("/ST") + 1] == "00:00"
    assert args[args.index("/SD") + 1] == "05/02/2026"


def test_create_task_args_structure() -> None:
    args = create_task_args(datetime(2026, 5, 1, 12, 0, 0, tzinfo=UTC), "the command")
    assert args[:2] == ["schtasks", "/Create"]
    assert "/F" in args
    assert args[args.index("/SC") + 1] == "ONCE"
    assert args[args.index("/TN") + 1] == TASK_NAME
    assert args[args.index("/TR") + 1] == "the command"


def test_delete_and_query_args() -> None:
    assert delete_task_args() == ["schtasks", "/Delete", "/TN", TASK_NAME, "/F"]
    assert query_task_args() == ["schtasks", "/Query", "/TN", TASK_NAME]


def test_build_resume_command_runs_resume() -> None:
    command = build_resume_command()
    assert command.startswith('"')
    assert "resume" in command


def test_manual_scheduler_arms_and_cancels() -> None:
    scheduler = ManualScheduler()
    assert not scheduler.is_armed()
    moment = datetime(2026, 5, 1, 12, 0, 0, tzinfo=UTC)
    scheduler.schedule_resume(moment)
    assert scheduler.is_armed()
    assert scheduler.scheduled_for == moment
    scheduler.cancel()
    assert not scheduler.is_armed()
