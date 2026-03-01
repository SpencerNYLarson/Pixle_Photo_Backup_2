import os
import shlex
from pathlib import Path
from typing import List, Dict, Any

from .adb import rm_file, get_state, shell
from tqdm import tqdm


def cleanup(files: List[Path], serial: str | None, remote_dir: str, source_root: str, timeout_rm: int, manifest: Dict[str, Any] = None) -> List[Dict[str, Any]]:
    """Clean up files from device and source.
    
    If a file is marked as a duplicate in the manifest, move it to a 'duplicates' 
    folder in the parent directory of source_root instead of deleting it.
    """
    # Check device is still connected before cleanup
    state = get_state(serial, 5)
    if state != "device":
        raise RuntimeError(f"Device not available (state: {state}). Cleanup aborted—source files preserved. Please reconnect device and try resume again.")
    
    results: List[Dict[str, Any]] = []
    source_path = Path(source_root)
    
    # Create duplicates folder in parent directory
    duplicates_folder = source_path.parent / "duplicates"
    duplicates_folder.mkdir(exist_ok=True)
    
    with tqdm(total=len(files), desc="Cleaning up files", unit="file") as pbar:
        for p in files:
            # Delete using the same relative path preserved during push
            try:
                rel_path = str(Path(p).relative_to(source_root)).replace("\\", "/")
            except Exception:
                rel_path = Path(p).name
            remote_path = remote_dir.rstrip('/') + '/' + rel_path
            local_deleted = False
            remote_deleted = False
            error_msg = None
            
            # Check if file is a duplicate
            is_duplicate = False
            if manifest:
                current_batch_id = manifest.get("current_batch")
                batches = manifest.get("batches", [])
                for batch in batches:
                    if batch.get("batch_id") == current_batch_id:
                        for file_entry in batch.get("files", []):
                            # file_entry paths are stored relative to source_root
                            if file_entry.get("path") == rel_path and file_entry.get("is_duplicate"):
                                is_duplicate = True
                                break
                        if is_duplicate:
                            break
            
            # Delete from Android device
            try:
                rm_file(serial, remote_path, timeout_rm)
                remote_deleted = True
            except Exception as e:
                error_msg = f"remote delete failed: {str(e)}"
            
            # Handle Windows side: move duplicates, delete others
            if remote_deleted:
                try:
                    local_path = Path(p)
                    if local_path.exists():
                        if is_duplicate:
                            # Move duplicate to duplicates folder
                            dest_path = duplicates_folder / local_path.name
                            # Handle filename collisions
                            counter = 1
                            base_name = local_path.stem
                            suffix = local_path.suffix
                            while dest_path.exists():
                                dest_path = duplicates_folder / f"{base_name}_{counter}{suffix}"
                                counter += 1
                            local_path.rename(dest_path)
                            local_deleted = True
                        else:
                            # Delete non-duplicate
                            os.remove(str(local_path))
                            local_deleted = True
                    else:
                        # File doesn't exist locally - treat as success
                        local_deleted = True
                except FileNotFoundError:
                    # File already deleted or moved - treat as success
                    local_deleted = True
                except PermissionError as e:
                    error_msg = f"Permission denied handling {str(p)}: {e}"
                except Exception as e:
                    error_msg = f"Failed to handle {str(p)}: {e}"
            else:
                error_msg = "skipped local cleanup (remote delete failed)"
            
            results.append({
                "path": str(p),
                "remote_path": remote_path,
                "remote_deleted": remote_deleted,
                "local_deleted": local_deleted,
                "is_duplicate": is_duplicate,
                "error": error_msg,
            })
            pbar.update(1)
    
    # Prune empty directories on device but keep the root staging folder
    try:
        quoted = shlex.quote(remote_dir)
        shell(serial, f"find {quoted} -mindepth 1 -type d -empty -delete", max(timeout_rm, 10))
    except Exception:
        # Non-fatal: directory pruning may fail on some devices
        pass
    
    # Prune empty directories from Windows source (bottom-up to handle nested empties)
    try:
        source_path = Path(source_root)
        for dirpath, dirnames, filenames in os.walk(source_root, topdown=False):
            dir_path = Path(dirpath)
            # Only remove if it's a subdirectory, not the root source folder
            if dir_path != source_path:
                try:
                    # Check if directory is empty and remove it
                    if not any(dir_path.iterdir()):
                        dir_path.rmdir()
                except (FileNotFoundError, OSError):
                    # Directory already removed or not empty - skip
                    pass
    except Exception:
        # Non-fatal: directory pruning is optional cleanup
        pass
    
    return results
