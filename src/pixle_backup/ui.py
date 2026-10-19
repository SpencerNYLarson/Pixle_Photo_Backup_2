"""PyQt6 UI: a thin shell that runs the CLI command handlers.

No pipeline, device, or subprocess access here — every action goes through
``cli.cmd_*`` and its printed output is captured into the log pane. Long
commands run on a worker thread so the window stays responsive.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import sys

from PyQt6.QtCore import QThread, pyqtSignal
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QHBoxLayout,
    QMainWindow,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from pixle_backup import __version__
from pixle_backup.cli import (
    cmd_preflight,
    cmd_push,
    cmd_resume,
    cmd_stats,
    cmd_status,
    default_args,
)
from pixle_backup.core.errors import PixleError
from pixle_backup.core.lock import RunLock
from pixle_backup.paths import state_dir


class CommandWorker(QThread):
    output = pyqtSignal(str)
    finished_with_code = pyqtSignal(int)

    def __init__(self, handler, args: argparse.Namespace) -> None:
        super().__init__()
        self._handler = handler
        self._args = args

    def run(self) -> None:
        buffer = io.StringIO()
        try:
            with contextlib.redirect_stdout(buffer):
                if self._handler in (cmd_push, cmd_resume):
                    with RunLock(state_dir()):
                        code = self._handler(self._args)
                else:
                    code = self._handler(self._args)
        except PixleError as exc:
            buffer.write(f"error: {exc}\n")
            code = int(exc.exit_code)
        except Exception as exc:  # noqa: BLE001 - surface anything to the log pane
            buffer.write(f"unexpected error: {exc}\n")
            code = 1
        self.output.emit(buffer.getvalue())
        self.finished_with_code.emit(int(code))


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(f"Pixle Photo Backup {__version__}")
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        buttons = QHBoxLayout()
        for label, handler in (
            ("Preflight", cmd_preflight),
            ("Push", cmd_push),
            ("Resume", cmd_resume),
            ("Status", cmd_status),
            ("Stats", cmd_stats),
        ):
            button = QPushButton(label)
            button.clicked.connect(lambda _checked=False, h=handler: self.run_command(h))
            buttons.addWidget(button)
        options = QHBoxLayout()
        self.skip_wait = QCheckBox("Skip wait (resume)")
        self.confirm_cloud = QCheckBox("Cloud copy confirmed (resume deletes)")
        options.addWidget(self.skip_wait)
        options.addWidget(self.confirm_cloud)
        layout = QVBoxLayout()
        layout.addLayout(buttons)
        layout.addLayout(options)
        layout.addWidget(self.log)
        container = QWidget()
        container.setLayout(layout)
        self.setCentralWidget(container)
        self._worker: CommandWorker | None = None

    def args_for(self, handler) -> argparse.Namespace:
        args = default_args(handler)
        if handler is cmd_resume:
            args.skip_wait = self.skip_wait.isChecked()
            args.confirm_cloud = self.confirm_cloud.isChecked()
        return args

    def run_command(self, handler) -> None:
        if self._worker is not None and self._worker.isRunning():
            self.append("a command is already running")
            return
        args = self.args_for(handler)
        self.append(f"$ {handler.__name__}")
        worker = CommandWorker(handler, args)
        worker.output.connect(self.append)
        worker.finished_with_code.connect(lambda code: self.append(f"exit code: {code}"))
        worker.finished.connect(worker.deleteLater)
        self._worker = worker
        worker.start()

    def append(self, text: str) -> None:
        self.log.appendPlainText(text.rstrip())


def main(argv: list[str] | None = None) -> int:
    app = QApplication(argv if argv is not None else sys.argv)
    window = MainWindow()
    window.resize(760, 480)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
