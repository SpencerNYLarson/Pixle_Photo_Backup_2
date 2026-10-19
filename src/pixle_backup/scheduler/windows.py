"""Windows Task Scheduler adapter via schtasks.

Only imported on Windows; the argv/XML builders are pure functions so they
are tested on any platform. The scheduled task runs in the current user's
context and fires only while the user is logged in; the task time is rounded
up to the next whole minute so it can never fire before ``ready_at``.

The task is registered from an XML definition (not ``/SC ONCE``) so it can
wake the PC and run missed schedules: ``WakeToRun`` wakes a sleeping machine
at ``ready_at``, and ``StartWhenAvailable`` runs the task on wake when sleep
lasted past the trigger. Battery-saver blocks are disabled so laptops on
battery still resume.
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from xml.sax.saxutils import escape as _xml_escape

from pixle_backup.core.errors import PreflightError

TASK_NAME = "PixleBackup_AutoResume"


def build_resume_exec() -> tuple[str, str]:
    """Split the resume invocation into (program, arguments) for Task XML."""
    if getattr(sys, "frozen", False):
        return sys.executable, "resume"
    return sys.executable, "-m pixle_backup resume"


def scheduled_moment(at: datetime) -> datetime:
    return (at + timedelta(seconds=59)).replace(second=0, microsecond=0)


def create_task_xml_args(xml_path: str | Path) -> list[str]:
    return ["schtasks", "/Create", "/F", "/TN", TASK_NAME, "/XML", str(xml_path)]


def build_task_xml(at: datetime, command: str, arguments: str = "") -> str:
    """Task Scheduler XML for the auto-resume trigger.

    Pure function (Linux-testable). ``at`` is rounded up to the next whole
    minute so the task can never fire before ``ready_at``.
    """
    moment = scheduled_moment(at)
    start = moment.strftime("%Y-%m-%dT%H:%M:%S")
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>Pixle Backup automatic resume (wake-capable; safe to re-run)</Description>
  </RegistrationInfo>
  <Triggers>
    <TimeTrigger>
      <StartBoundary>{start}</StartBoundary>
      <Enabled>true</Enabled>
    </TimeTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <WakeToRun>true</WakeToRun>
    <ExecutionTimeLimit>PT72H</ExecutionTimeLimit>
    <Priority>7</Priority>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{_xml_escape(command)}</Command>
      <Arguments>{_xml_escape(arguments)}</Arguments>
    </Exec>
  </Actions>
</Task>
"""


def delete_task_args() -> list[str]:
    return ["schtasks", "/Delete", "/TN", TASK_NAME, "/F"]


def query_task_args() -> list[str]:
    return ["schtasks", "/Query", "/TN", TASK_NAME]


class WindowsScheduler:
    def schedule_resume(self, at: datetime) -> None:
        command, arguments = build_resume_exec()
        xml = build_task_xml(scheduled_moment(at), command, arguments)
        tmp: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                suffix=".xml",
                prefix="pixle_resume_",
                delete=False,
                encoding="utf-16",
            ) as handle:
                handle.write(xml)
                tmp = Path(handle.name)
            self._run(create_task_xml_args(tmp), "arm resume task")
        finally:
            if tmp is not None:
                try:
                    tmp.unlink()
                except OSError:
                    pass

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
