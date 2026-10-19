from pathlib import Path

import pytest

from pixle_backup.core.errors import StateError
from pixle_backup.core.review import (
    REVIEW_FILENAME,
    ReviewEntry,
    append_review_entries,
    load_review,
)


def test_review_file_roundtrip_and_dedup(tmp_path: Path) -> None:
    path = tmp_path / REVIEW_FILENAME
    assert load_review(path) == []
    added = append_review_entries(
        path,
        [ReviewEntry("a.jpg", "unsupported type"), ReviewEntry("b.mp4", "too big")],
    )
    assert added == 2
    assert load_review(path) == [
        ReviewEntry("a.jpg", "unsupported type"),
        ReviewEntry("b.mp4", "too big"),
    ]
    # Re-runs never duplicate entries.
    added = append_review_entries(path, [ReviewEntry("a.jpg", "unsupported type")])
    assert added == 0
    assert len(load_review(path)) == 2


def test_review_file_rejects_garbage(tmp_path: Path) -> None:
    path = tmp_path / REVIEW_FILENAME
    path.write_text('{"reviews": "nope"}', encoding="utf-8")
    with pytest.raises(StateError):
        load_review(path)
