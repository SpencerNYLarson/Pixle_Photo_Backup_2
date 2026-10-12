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
    from PyQt6.QtWidgets import QPushButton

    window = ui.MainWindow()
    assert window.windowTitle().startswith("Pixle Photo Backup")
    labels = [button.text() for button in window.findChildren(QPushButton)]
    assert labels == ["Preflight", "Push", "Resume", "Status", "Stats"]
    window.close()
