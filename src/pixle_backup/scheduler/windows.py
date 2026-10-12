"""Windows Task Scheduler adapter via schtasks.

Only imported on Windows; the argv builders are pure functions so they are
tested on any platform. The scheduled task runs in the current user's context
and fires only while the user is logged in; the task time is rounded up to the
next whole minute so it can never fire before ``ready_at``.
"""

from __future__ import annotations

import subprocess
import sys
from datetime import datetime, timedelta

from pixle_backup.core.errors import PreflightError

TASK_NAME = "PixleBackup_AutoResume"


def build_resume_command() -> str:
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" resume'
    return f'"{sys.executable}" -m pixle_backup resume'


def scheduled_moment(at: datetime) -> datetime:
    return (at + timedelta(seconds=59)).replace(second=0, microsecond=0)


def create_task_args(at: datetime, command: str) -> list[str]:
    moment = scheduled_moment(at)
    return [
        "schtasks",
        "/Create",
        "/F",
        "/SC",
        "ONCE",
        "/TN",
        TASK_NAME,
        "/TR",
        command,
        "/SD",
        moment.strftime("%m/%d/%Y"),
        "/ST",
        moment.strftime("%H:%M"),
    ]


def delete_task_args() -> list[str]:
    return ["schtasks", "/Delete", "/TN", TASK_NAME, "/F"]


def query_task_args() -> list[str]:
    return ["schtasks", "/Query", "/TN", TASK_NAME]


class WindowsScheduler:
    def schedule_resume(self, at: datetime) -> None:
        self._run(create_task_args(at, build_resume_command()), "arm resume task")

    def cancel(self) -> None:
        self._run(delete_task_args(), "cancel resume task", tolerate_missing=True)

    def is_armed(self) -> bool:
        result = self._run(query_task_args(), "query resume task", tolerate_missing=True)
        return result.returncode == 0

    def _run(
        self, args: list[str], what: str, tolerate_missing: bool = False
    ) -> subprocess.CompletedProcess[str]:
        try:
            result = subprocess.run(
                args, capture_output=True, text=True, encoding="utf-8", timeout=30
            )
        except OSError as exc:
            raise PreflightError(f"{what}: cannot run schtasks: {exc}") from exc
        if result.returncode != 0 and not (
            tolerate_missing and "cannot find" in result.stderr.lower()
        ):
            detail = result.stderr.strip() or result.stdout.strip()
            raise PreflightError(f"{what} failed: {detail}")
        return result
