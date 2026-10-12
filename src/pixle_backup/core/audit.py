"""Append-only audit log for destructive actions.

One JSONL line per delete attempt: batch, path, remote/local scope, result.
Refusals write no lines, so "zero delete lines" is a testable property. Audit
failures never break cleanup (best-effort, like logging).
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

AUDIT_FILENAME = "audit.jsonl"


def append_audit(
    log_dir: Path,
    *,
    when: datetime,
    batch: str,
    path: str,
    scope: str,
    result: str,
) -> None:
    """Append one audit line; never raises."""
    try:
        log_dir = Path(log_dir)
        log_dir.mkdir(parents=True, exist_ok=True)
        line = json.dumps(
            {
                "time": when.isoformat(),
                "batch": batch,
                "path": path,
                "scope": scope,
                "result": result,
            },
            ensure_ascii=False,
        )
        with open(log_dir / AUDIT_FILENAME, "a", encoding="utf-8") as handle:
            handle.write(line + "\n")
    except OSError:
        pass
