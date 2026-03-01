import io
import os
import sys
import time
import traceback
import threading
from pathlib import Path
from contextlib import redirect_stdout, redirect_stderr

from PyQt6 import QtCore, QtWidgets, QtGui

from .config import load_config, save_config
from .cli import cmd_run, cmd_resume
from .batching import list_source_files
from .app_paths import ensure_dirs, logs_dir, app_root
from .manifest import load_manifest, get_current_batch
from .adb import kill_server, start_server


def _log_debug(msg: str):
    try:
        log_path = logs_dir() / "ui_app.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(msg + "\n")
    except Exception:
        pass

from .cancellation import CancelledError, should_cancel

ANDROID_PATH = "/sdcard/DCIM/PixleBackup"


class EmittingStream(io.TextIOBase):
    """Stream that forwards writes to a Qt signal callback."""

    def __init__(self, callback):
        super().__init__()
        self.callback = callback

    def write(self, s):
        if s:
            self.callback(str(s))
        return len(s)

    def flush(self):
        return None


class BackupWorker(QtCore.QThread):
    log = QtCore.pyqtSignal(str)
    finished_success = QtCore.pyqtSignal()
    finished_cancelled = QtCore.pyqtSignal(str)
    finished_error = QtCore.pyqtSignal(str)

    def __init__(self, cfg: dict, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.cancel_event = threading.Event()
        self.session_stats = {"files": 0, "bytes": 0, "batches": 0, "dedup_files": 0, "dedup_bytes": 0}

    def request_cancel(self):
        self.cancel_event.set()

    def run(self):
        os.environ["PIXLE_AUTO_CLEANUP"] = "1"
        try:
            ensure_dirs()
            
            # Initialize ADB server (kill conflicts, start fresh)
            self.log.emit("Initializing ADB server...\n")
            kill_server()
            start_server()
            
            stream = EmittingStream(self.log.emit)
            with redirect_stdout(stream), redirect_stderr(stream):
                while True:
                    # Push phase (no scheduler, single batch)
                    cmd_run(self.cfg, cancel_event=self.cancel_event, schedule_resume=False, auto_continue=False, session_stats=self.session_stats)
                    if should_cancel(self.cancel_event):
                        raise CancelledError("Cancelled after push phase")

                    # Wait period with per-second cancel check (use calculated wait per batch)
                    manifest = load_manifest()
                    batch = get_current_batch(manifest)
                    if batch:
                        wait_hours = batch.get("calculated_wait_hours", 4.0)
                    else:
                        wait_hours = 4.0
                    wait_seconds = int(wait_hours * 3600)
                    if wait_seconds > 0:
                        self.log.emit(f"Waiting {wait_seconds} seconds before resume...\n")
                    end_time = time.time() + wait_seconds
                    while time.time() < end_time:
                        if should_cancel(self.cancel_event):
                            raise CancelledError("Cancelled during wait")
                        time.sleep(1)

                    # Resume/copy/cleanup for the just-pushed batch
                    cmd_resume(self.cfg, cancel_event=self.cancel_event, schedule_resume=False, auto_continue=False, session_stats=self.session_stats)
                    if should_cancel(self.cancel_event):
                        raise CancelledError("Cancelled after resume")

                    # Check if more files remain; if not, exit loop
                    source_root = self.cfg.get("sourcePath", "")
                    if not source_root or not Path(source_root).exists():
                        break
                    remaining = list_source_files(source_root)
                    if not remaining:
                        break
            self.finished_success.emit()
        except CancelledError as e:
            self.finished_cancelled.emit(str(e))
        except Exception:
            err = traceback.format_exc()
            self.finished_error.emit(err)


class MainWindow(QtWidgets.QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Pixle Backup")
        self.worker: BackupWorker | None = None
        self.cfg = load_config()
        self.cfg["androidPath"] = ANDROID_PATH
        save_config(self.cfg)
        self._build_ui()
        self._load_defaults()
        self._update_buttons(running=False)

    def _build_ui(self):
        central = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(central)

        # Help button at top left
        help_row = QtWidgets.QHBoxLayout()
        help_btn = QtWidgets.QPushButton("?")
        help_btn.setFixedSize(30, 30)
        help_btn.setToolTip("Show User Guide")
        help_btn.clicked.connect(self._show_help)
        help_row.addWidget(help_btn)
        help_row.addStretch()
        layout.addLayout(help_row)

        form = QtWidgets.QFormLayout()

        # Source path
        self.source_edit = QtWidgets.QLineEdit()
        src_btn = QtWidgets.QPushButton("Browse…")
        src_btn.clicked.connect(self._browse_source)
        src_row = QtWidgets.QHBoxLayout()
        src_row.addWidget(self.source_edit)
        src_row.addWidget(src_btn)
        form.addRow("Source (not backed up):", src_row)

        # Destination path
        self.dest_edit = QtWidgets.QLineEdit()
        dest_btn = QtWidgets.QPushButton("Browse…")
        dest_btn.clicked.connect(self._browse_dest)
        dest_row = QtWidgets.QHBoxLayout()
        dest_row.addWidget(self.dest_edit)
        dest_row.addWidget(dest_btn)
        form.addRow("Destination (backed up):", dest_row)

        # Android path (read-only)
        self.android_label = QtWidgets.QLabel(ANDROID_PATH)
        form.addRow("Android path:", self.android_label)

        # Wait time scaling (minutes per GB)
        self.wait_scale_spin = QtWidgets.QDoubleSpinBox()
        self.wait_scale_spin.setMinimum(1)
        self.wait_scale_spin.setMaximum(120)
        self.wait_scale_spin.setDecimals(1)
        self.wait_scale_spin.setSuffix(" min/GB")
        self.wait_scale_spin.setToolTip("Minutes per GB to wait for Google Photos sync (e.g., 20 = 20 minutes per GB)")
        form.addRow("Goolge Photo Sync Time:", self.wait_scale_spin)

        layout.addLayout(form)

        # Buttons
        btn_row = QtWidgets.QHBoxLayout()
        self.start_btn = QtWidgets.QPushButton("Start")
        self.stop_btn = QtWidgets.QPushButton("Stop")
        self.stop_btn.setEnabled(False)
        self.start_btn.clicked.connect(self._start)
        self.stop_btn.clicked.connect(self._stop)
        btn_row.addWidget(self.start_btn)
        btn_row.addWidget(self.stop_btn)
        layout.addLayout(btn_row)

        # Log panel
        self.log_view = QtWidgets.QPlainTextEdit()
        self.log_view.setReadOnly(True)
        layout.addWidget(self.log_view)

        self.status_label = QtWidgets.QLabel("Idle")
        layout.addWidget(self.status_label)

        self.setCentralWidget(central)

        # Wire change listeners to persist config
        self.source_edit.editingFinished.connect(self._persist_paths)
        self.dest_edit.editingFinished.connect(self._persist_paths)
        self.wait_scale_spin.valueChanged.connect(self._persist_wait_scale)

    def _load_defaults(self):
        self.source_edit.setText(self.cfg.get("sourcePath", ""))
        self.dest_edit.setText(self.cfg.get("destinationPath", ""))
        
        # Load wait time scaling from config
        wait_policy = self.cfg.get("waitTimePolicy", {})
        minutes_per_gb = wait_policy.get("minutesPerGB", 20)
        self.wait_scale_spin.setValue(minutes_per_gb)

    def _persist_paths(self):
        self.cfg["sourcePath"] = self.source_edit.text().strip()
        self.cfg["destinationPath"] = self.dest_edit.text().strip()
        save_config(self.cfg)

    def _persist_wait_scale(self):
        if "waitTimePolicy" not in self.cfg:
            self.cfg["waitTimePolicy"] = {}
        self.cfg["waitTimePolicy"]["minutesPerGB"] = self.wait_scale_spin.value()
        save_config(self.cfg)

    def _browse_source(self):
        directory = QtWidgets.QFileDialog.getExistingDirectory(self, "Select source folder")
        if directory:
            self.source_edit.setText(directory)
            self._persist_paths()

    def _browse_dest(self):
        directory = QtWidgets.QFileDialog.getExistingDirectory(self, "Select destination folder")
        if directory:
            self.dest_edit.setText(directory)
            self._persist_paths()

    def _show_help(self):
        """Display the user guide in a dialog."""
        dialog = QtWidgets.QDialog(self)
        dialog.setWindowTitle("Pixle Backup User Guide")
        dialog.resize(700, 600)
        
        layout = QtWidgets.QVBoxLayout(dialog)
        
        # Text browser for formatted display
        browser = QtWidgets.QTextBrowser()
        browser.setOpenExternalLinks(True)
        
        # Load user guide markdown and convert to HTML
        from .app_paths import docs_dir
        guide_path = docs_dir() / "user_guide.md"
        try:
            with open(guide_path, "r", encoding="utf-8") as f:
                markdown_text = f.read()
            # Simple markdown to HTML conversion
            html = self._markdown_to_html(markdown_text)
            browser.setHtml(html)
        except Exception as e:
            browser.setPlainText(f"Could not load user guide: {e}")
        
        layout.addWidget(browser)
        
        # Close button
        close_btn = QtWidgets.QPushButton("Close")
        close_btn.clicked.connect(dialog.accept)
        layout.addWidget(close_btn)
        
        dialog.exec()
    
    def _markdown_to_html(self, markdown: str) -> str:
        """Simple markdown to HTML converter for the user guide."""
        html = "<html><body style='font-family: Segoe UI, Arial, sans-serif; padding: 20px;'>"
        
        lines = markdown.split("\n")
        in_code_block = False
        
        for line in lines:
            # Code blocks
            if line.strip().startswith("```"):
                in_code_block = not in_code_block
                continue
            
            if in_code_block:
                html += f"<pre style='background: #f5f5f5; padding: 10px; border-radius: 4px;'>{line}</pre>"
                continue
            
            # Headers
            if line.startswith("# "):
                html += f"<h1 style='color: #2c5aa0;'>{line[2:]}</h1>"
            elif line.startswith("## "):
                html += f"<h2 style='color: #2c5aa0;'>{line[3:]}</h2>"
            elif line.startswith("### "):
                html += f"<h3 style='color: #2c5aa0;'>{line[4:]}</h3>"
            # Bullet lists
            elif line.strip().startswith("- "):
                html += f"<li>{line.strip()[2:]}</li>"
            # Numbered lists
            elif line.strip() and line.strip()[0].isdigit() and ". " in line:
                content = line.strip().split(". ", 1)[1]
                html += f"<li>{content}</li>"
            # Bold text **text**
            elif "**" in line:
                import re
                line = re.sub(r'\*\*(.+?)\*\*', r'<strong>\1</strong>', line)
                html += f"<p>{line}</p>"
            # Empty line
            elif not line.strip():
                html += "<br>"
            # Regular paragraph
            else:
                html += f"<p>{line}</p>"
        
        html += "</body></html>"
        return html

    def _start(self):
        if self.worker is not None and self.worker.isRunning():
            return
        self.log_view.clear()
        self.status_label.setText("Running...")
        self._update_buttons(running=True)
        self.worker = BackupWorker(self.cfg, self)
        self.worker.log.connect(self.log_view.appendPlainText)
        self.worker.finished_success.connect(self._on_success)
        self.worker.finished_cancelled.connect(self._on_cancelled)
        self.worker.finished_error.connect(self._on_error)
        self.worker.start()

    def _stop(self):
        if self.worker is not None:
            self.worker.request_cancel()
            self.status_label.setText("Stopping after current file...")

    def _on_success(self):
        self.status_label.setText("Complete!")
        self._update_buttons(running=False)
        self.worker = None

    def _on_cancelled(self, msg: str):
        self.log_view.appendPlainText(f"\n{msg}")
        self.status_label.setText("Stopped")
        self._update_buttons(running=False)
        self.worker = None

    def _on_error(self, err: str):
        self.log_view.appendPlainText(f"\n❌ Error:\n{err}")
        self.status_label.setText("Error")
        self._update_buttons(running=False)
        self.worker = None

    def _update_buttons(self, running: bool):
        self.start_btn.setEnabled(not running)
        self.stop_btn.setEnabled(running)


def main():
    app = QtWidgets.QApplication(sys.argv)
    window = MainWindow()
    window.resize(800, 600)
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
