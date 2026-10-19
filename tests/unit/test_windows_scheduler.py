from datetime import UTC, datetime

from pixle_backup.scheduler.manual import ManualScheduler
from pixle_backup.scheduler.power import keep_awake
from pixle_backup.scheduler.windows import (
    TASK_NAME,
    build_resume_exec,
    build_task_xml,
    create_task_xml_args,
    delete_task_args,
    query_task_args,
)


def test_delete_and_query_args() -> None:
    assert delete_task_args() == ["schtasks", "/Delete", "/TN", TASK_NAME, "/F"]
    assert query_task_args() == ["schtasks", "/Query", "/TN", TASK_NAME]


def test_build_resume_exec_runs_resume() -> None:
    program, arguments = build_resume_exec()
    assert arguments == "resume" or "resume" in arguments


def test_task_xml_wakes_and_runs_missed() -> None:
    moment = datetime(2026, 5, 1, 12, 10, 1, tzinfo=UTC)
    xml = build_task_xml(moment, "py.exe", "-m pixle_backup resume")
    assert "<WakeToRun>true</WakeToRun>" in xml
    assert "<StartWhenAvailable>true</StartWhenAvailable>" in xml
    assert "<DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>" in xml
    assert "<StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>" in xml
    assert "<StartBoundary>2026-05-01T12:11:00</StartBoundary>" in xml
    assert "<Command>py.exe</Command>" in xml


def test_task_xml_args_use_xml_file(tmp_path) -> None:
    args = create_task_xml_args(tmp_path / "task.xml")
    assert args[:2] == ["schtasks", "/Create"]
    assert "/XML" in args
    assert "/SC" not in args


def test_keep_awake_is_noop_off_windows() -> None:
    with keep_awake():
        pass


def test_manual_scheduler_arms_and_cancels() -> None:
    scheduler = ManualScheduler()
    assert not scheduler.is_armed()
    moment = datetime(2026, 5, 1, 12, 0, 0, tzinfo=UTC)
    scheduler.schedule_resume(moment)
    assert scheduler.is_armed()
    assert scheduler.scheduled_for == moment
    scheduler.cancel()
    assert not scheduler.is_armed()
