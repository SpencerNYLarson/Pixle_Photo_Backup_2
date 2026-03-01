import json
import os
from typing import Any, Dict, List
from datetime import datetime
from pathlib import Path

from .app_paths import state_dir
from .metadata import extract_metadata, build_secondary_key

# Default manifest and index paths now use app_paths (exe dir in frozen mode)
DEFAULT_MANIFEST = str(state_dir() / "batches.json")
DEFAULT_INDEX = str(state_dir() / "index.json")


def load_manifest(path: str = DEFAULT_MANIFEST) -> Dict[str, Any]:
    if not os.path.exists(path):
        return {
            "batches": [],
            "current_batch": None,
            "statistics": {
                "total_files_backed_up": 0,
                "total_bytes_backed_up": 0,
                "total_batches_completed": 0,
                "total_files_deduplicated": 0,
                "total_bytes_saved_by_dedup": 0
            }
        }
    with open(path, 'r', encoding='utf-8') as f:
        manifest = json.load(f)
        # Ensure statistics exist for older manifests
        if "statistics" not in manifest:
            manifest["statistics"] = {
                "total_files_backed_up": 0,
                "total_bytes_backed_up": 0,
                "total_batches_completed": 0,
                "total_files_deduplicated": 0,
                "total_bytes_saved_by_dedup": 0
            }
        return manifest


def save_manifest(m: Dict[str, Any], path: str = DEFAULT_MANIFEST) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(m, f, indent=2)


def create_batch(batch_id: str, files: List[Path], source: str) -> Dict[str, Any]:
    """Create a new batch record with file entries."""
    return {
        "batch_id": batch_id,
        "created_at": datetime.now().isoformat(),
        "source": source,
        "push_completed_at": None,
        "calculated_wait_hours": None,
        "files": [
            {
                "path": str(f.relative_to(source)).replace("\\", "/"),
                "size": f.stat().st_size,
                "status": "queued",
                "metadata": (extract_metadata(f) if True else {}),
                "secondaryKey": build_secondary_key(extract_metadata(f))
            }
            for f in files
        ]
    }


def get_current_batch(manifest: Dict[str, Any]) -> Dict[str, Any] | None:
    """Get the current incomplete batch, if any."""
    batch_id = manifest.get("current_batch")
    if not batch_id:
        return None
    for batch in manifest.get("batches", []):
        if batch["batch_id"] == batch_id:
            return batch
    return None


def update_file_status(manifest: Dict[str, Any], batch_id: str, file_path: str, status: str, error: str | None = None) -> None:
    """Update status of a specific file in a batch, optionally recording an error."""
    for batch in manifest.get("batches", []):
        if batch["batch_id"] == batch_id:
            for f in batch.get("files", []):
                if f["path"] == file_path:
                    f["status"] = status
                    f["updated_at"] = datetime.now().isoformat()
                    if error:
                        f["error"] = error
                    return


def add_files_to_batch(manifest: Dict[str, Any], batch_id: str, files: List[Path], source: str) -> None:
    """Add new files to an existing batch."""
    for batch in manifest.get("batches", []):
        if batch["batch_id"] == batch_id:
            new_files = [
                {
                    "path": str(f.relative_to(source)).replace("\\", "/"),
                    "size": f.stat().st_size,
                    "status": "queued"
                }
                for f in files
            ]
            batch["files"].extend(new_files)
            return


def mark_push_complete(manifest: Dict[str, Any], batch_id: str) -> None:
    """Mark the push phase as complete with a timestamp for wait period tracking."""
    for batch in manifest.get("batches", []):
        if batch["batch_id"] == batch_id:
            batch["push_completed_at"] = datetime.now().isoformat()
            return


def set_batch_wait_hours(manifest: Dict[str, Any], batch_id: str, wait_hours: float) -> None:
    """Store the dynamically calculated wait hours for this batch."""
    for batch in manifest.get("batches", []):
        if batch["batch_id"] == batch_id:
            batch["calculated_wait_hours"] = wait_hours
            return


def mark_batch_complete(manifest: Dict[str, Any], batch_id: str) -> None:
    """Mark a batch as complete and clear current_batch."""
    for batch in manifest.get("batches", []):
        if batch["batch_id"] == batch_id:
            batch["completed_at"] = datetime.now().isoformat()
            
            # Update statistics
            stats = manifest.setdefault("statistics", {})
            verified_files = [f for f in batch.get("files", []) if f.get("status") in ("verified_on_backup", "cleaned_up")]
            stats["total_files_backed_up"] = stats.get("total_files_backed_up", 0) + len(verified_files)
            stats["total_bytes_backed_up"] = stats.get("total_bytes_backed_up", 0) + sum(f.get("size", 0) for f in verified_files)
            stats["total_batches_completed"] = stats.get("total_batches_completed", 0) + 1
            
    if manifest.get("current_batch") == batch_id:
        manifest["current_batch"] = None


def mark_files_waited(manifest: Dict[str, Any], batch_id: str, file_paths: List[str]) -> None:
    """Mark a list of files as waited (after wait period)."""
    for batch in manifest.get("batches", []):
        if batch["batch_id"] == batch_id:
            for f in batch.get("files", []):
                if f["path"] in file_paths:
                    f["status"] = "waited"
                    f["updated_at"] = datetime.now().isoformat()


def record_cleanup_results(manifest: Dict[str, Any], batch_id: str, cleanup_results: List[Dict[str, Any]]) -> None:
    """Record cleanup results for a batch's files.
    
    cleanup_results should be a list of dicts with keys:
      - path: original local path
      - remote_deleted: bool
      - local_deleted: bool
      - error: error message or None
    
    Marks files as 'cleaned_up' if both deletes succeeded, otherwise updates error.
    """
    for batch in manifest.get("batches", []):
        if batch["batch_id"] == batch_id:
            for f in batch.get("files", []):
                # Find the corresponding cleanup result
                for result in cleanup_results:
                    # Match by filename to handle path variations
                    if Path(result["path"]).name == Path(f["path"]).name:
                        # Both deletes must succeed to mark as cleaned_up
                        if result.get("remote_deleted") and result.get("local_deleted"):
                            f["status"] = "cleaned_up"
                        elif result.get("error"):
                            f["error"] = result["error"]
                        f["updated_at"] = datetime.now().isoformat()
                        break



def update_dedup_stats(manifest: Dict[str, Any], deduped_count: int, deduped_bytes: int) -> None:
    """Update deduplication statistics."""
    stats = manifest.setdefault("statistics", {})
    stats["total_files_deduplicated"] = stats.get("total_files_deduplicated", 0) + deduped_count
    stats["total_bytes_saved_by_dedup"] = stats.get("total_bytes_saved_by_dedup", 0) + deduped_bytes


def load_index(path: str = DEFAULT_INDEX) -> Dict[str, Any]:
    if not os.path.exists(path):
        return {"by_sha256": {}, "by_secondary": {}}
    with open(path, 'r', encoding='utf-8') as f:
        return json.load(f)


def save_index(idx: Dict[str, Any], path: str = DEFAULT_INDEX) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(idx, f, indent=2)
