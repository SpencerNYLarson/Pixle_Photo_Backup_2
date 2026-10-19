import ast
import os
from pathlib import Path

import pytest

from pixle_backup import ui

FORBIDDEN_PREFIXES = (
    "pixle_backup.device",
    "pixle_backup.pipeline",
    "pixle_backup.scheduler",
)


def test_ui_does_not_import_device_pipeline_or_subprocess() -> None:
    tree = ast.parse(Path(ui.__file__).read_text(encoding="utf-8"))
    modules: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.append(node.module)
    offenders = [
        module
        for module in modules
        if module == "subprocess" or module.startswith(FORBIDDEN_PREFIXES)
    ]
    assert offenders == [], f"UI must go through CLI handlers, found: {offenders}"


@pytest.fixture(scope="module")
def qt_app():
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    pytest.importorskip("PyQt6")
    from PyQt6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    yield app


def test_offscreen_window_constructs_with_all_commands(qt_app) -> None:
    from PyQt6.QtWidgets import QCheckBox, QPushButton

    window = ui.MainWindow()
    assert window.windowTitle().startswith("Pixle Photo Backup")
    labels = [button.text() for button in window.findChildren(QPushButton)]
    assert labels == ["Preflight", "Push", "Resume", "Status", "Stats"]
    boxes = [box.text() for box in window.findChildren(QCheckBox)]
    assert boxes == ["Skip wait (resume)", "Cloud copy confirmed (resume deletes)"]
    window.close()


def test_resume_checkboxes_flow_into_command_args(qt_app) -> None:
    from pixle_backup.cli import cmd_preflight, cmd_resume

    window = ui.MainWindow()
    plain = window.args_for(cmd_resume)
    assert plain.skip_wait is False
    assert plain.confirm_cloud is False
    window.skip_wait.setChecked(True)
    window.confirm_cloud.setChecked(True)
    checked = window.args_for(cmd_resume)
    assert checked.skip_wait is True
    assert checked.confirm_cloud is True
    # Other commands are unaffected by the resume checkboxes.
    assert not hasattr(window.args_for(cmd_preflight), "confirm_cloud")
    window.close()
