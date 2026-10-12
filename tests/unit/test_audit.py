import json
from datetime import UTC, datetime
from pathlib import Path

from pixle_backup.core.audit import AUDIT_FILENAME, append_audit

WHEN = datetime(2026, 5, 1, 12, 0, 0, tzinfo=UTC)


def test_append_audit_writes_one_jsonl_line_per_event(tmp_path: Path) -> None:
    append_audit(
        tmp_path, when=WHEN, batch="b1", path="caf\u00e9.jpg", scope="remote", result="deleted"
    )
    append_audit(
        tmp_path, when=WHEN, batch="b1", path="caf\u00e9.jpg", scope="local", result="deleted"
    )
    lines = (tmp_path / AUDIT_FILENAME).read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    assert json.loads(lines[0]) == {
        "time": WHEN.isoformat(),
        "batch": "b1",
        "path": "caf\u00e9.jpg",
        "scope": "remote",
        "result": "deleted",
    }
    assert json.loads(lines[1])["scope"] == "local"


def test_append_audit_never_raises_on_unwritable_target(tmp_path: Path) -> None:
    blocker = tmp_path / "blocked"
    blocker.write_bytes(b"not a directory")
    append_audit(
        blocker / "logs", when=WHEN, batch="b", path="p", scope="local", result="deleted"
    )
