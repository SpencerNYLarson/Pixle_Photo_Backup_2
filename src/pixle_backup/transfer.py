import os
import tarfile
import tempfile
from pathlib import Path
from typing import List, Dict, Any

from .config import load_config
from .adb import mkdir_p, ensure_nomedia, push_file, sha256sum, df_sdcard, shell, calculate_extraction_timeout
from .manifest import load_manifest, save_manifest, update_file_status
from .batching import get_reserve_policy, compute_reserve, compute_effective_capacity
from .cancellation import CancelledError, should_cancel


def create_tar_archive(files: List[Path], source_root: str, cancel_event=None) -> str:
    """Create a tar.gz archive of files preserving relative paths. Returns archive path."""
    temp_dir = tempfile.gettempdir()
    archive_path = os.path.join(temp_dir, "pixle_batch.tar.gz")
    
    with tarfile.open(archive_path, "w:gz") as tar:
        for p in files:
            if should_cancel(cancel_event):
                raise CancelledError("Cancelled during archive creation")
            rel_path = p.relative_to(source_root)
            # Add file to archive with relative path (no leading /)
            tar.add(str(p), arcname=str(rel_path).replace("\\", "/"))
    
    return archive_path


def push_batch(files: List[Path], serial: str | None, remote_dir: str, cfg: Dict[str, Any], batch_id: str = None, source_root: str = None, cancel_event=None) -> List[Dict[str, Any]]:
    """Push batch as tar.gz archive, extract on device, preserving directory structure."""
    results: List[Dict[str, Any]] = []
    
    # Ensure remote base directory exists
    mkdir_p(serial, remote_dir, cfg["timeouts"]["mkdir"]["hardSeconds"]) 
    ensure_nomedia(serial, remote_dir, cfg["timeouts"]["mkdir"]["hardSeconds"]) 

    manifest = load_manifest() if batch_id else None
    
    if not files:
        return results
    
    # Create tar archive with progress
    from tqdm import tqdm
    total_size = sum(f.stat().st_size for f in files)
    print(f"Creating archive of {len(files)} files ({total_size / (1024**3):.2f} GB)...")
    archive_path = create_tar_archive(files, source_root, cancel_event=cancel_event)
    archive_size_bytes = os.path.getsize(archive_path)
    archive_size_mb = archive_size_bytes / (1024 * 1024)
    print(f"Archive size: {archive_size_mb:.2f} MB")

    # Pre-push capacity check
    # Rule: extracted payload must fit in effective (post-reserve) space; archive may consume the reserve.
    # Require both: (a) total_size <= effective, and (b) total_size + archive_size <= avail.
    try:
        _, avail = df_sdcard(serial, cfg["timeouts"].get("df", {}).get("hardSeconds", 10))
    except Exception as e:
        print(f"Warning: Could not perform pre-push space check: {e}")
    else:
        reserve_percent, reserve_abs = get_reserve_policy(cfg, "android")
        effective = compute_effective_capacity(avail, reserve_percent, reserve_abs)
        required_total = total_size + archive_size_bytes
        if total_size > effective:
            try:
                os.remove(archive_path)
            except Exception:
                pass
            raise RuntimeError(
                f"Insufficient space after reserve for extracted files: need {(total_size)/(1024**3):.2f} GB, have {(effective)/(1024**3):.2f} GB. "
                f"Free up space or reduce batch size."
            )
        if required_total > avail:
            try:
                os.remove(archive_path)
            except Exception:
                pass
            raise RuntimeError(
                f"Insufficient total device space for archive + extract: need {(required_total)/(1024**3):.2f} GB, have {(avail)/(1024**3):.2f} GB. "
                f"Free up space or reduce batch size."
            )
    
    if should_cancel(cancel_event):
        try:
            os.remove(archive_path)
        except Exception:
            pass
        raise CancelledError("Cancelled before push")

    # Push archive to device
    print("Pushing archive to device...")
    push_file(serial, archive_path, remote_dir, cfg["timeouts"]["push"], cfg.get("retryPolicy"))
    
    # Pre-extract capacity check (tar is now on device; ensure enough space to unpack)
    try:
        _, avail2 = df_sdcard(serial, cfg["timeouts"].get("df", {}).get("hardSeconds", 10))
        # At this point archive is on-device consuming space; ensure remaining free space can hold extracted payload.
        if total_size > avail2:
            try:
                shell(serial, f"rm -f {remote_dir.rstrip('/')}/pixle_batch.tar.gz", cfg["timeouts"]["rm"]["hardSeconds"])
            except Exception:
                pass
            try:
                os.remove(archive_path)
            except Exception:
                pass
            raise RuntimeError(
                f"Insufficient device space to extract: need {(total_size)/(1024**3):.2f} GB free after pushing archive, have {(avail2)/(1024**3):.2f} GB. "
                f"Archive removed from device; free up space or reduce batch size."
            )
    except Exception as e:
        print(f"Warning: Could not perform pre-extract space check: {e}")

    # Extract on device
    print("Extracting archive on device...")
    # The pushed archive is named 'pixle_batch.tar.gz'; extract and remove it
    extract_cmd = f"cd {remote_dir} && tar -xzf pixle_batch.tar.gz && rm pixle_batch.tar.gz"
    archive_size_mb = int(os.path.getsize(archive_path) / (1024 * 1024))
    extract_timeout = calculate_extraction_timeout(archive_size_mb)
    shell(serial, extract_cmd, extract_timeout)
    
    if should_cancel(cancel_event):
        raise CancelledError("Cancelled after push")

    # Mark all files as pushed in manifest
    if manifest and batch_id:
        for p in files:
            try:
                rel_path = str(p.relative_to(source_root)).replace("\\", "/")
                update_file_status(manifest, batch_id, rel_path, "pushed")
            except Exception as e:
                print(f"Warning: Failed to update status for {p}: {e}")
        save_manifest(manifest)
    
    # Build results list (compute remote paths for each file)
    for p in files:
        if source_root:
            rel_path = str(p.relative_to(source_root)).replace("\\", "/")
        else:
            rel_path = p.name
        remote_path = remote_dir.rstrip('/') + '/' + rel_path
        
        results.append({
            "path": str(p),
            "filename": p.name,
            "size": p.stat().st_size,
            "remote_path": remote_path,
            "on_device_sha256": None,  # Skip per-file checksums for speed
            "device_avail_after": None,
        })
    
    # Cleanup temp archive
    try:
        os.remove(archive_path)
    except Exception:
        pass
    
    print(f"Pushed and extracted {len(files)} files to device.")
    return results
