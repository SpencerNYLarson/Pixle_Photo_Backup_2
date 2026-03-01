import os
import shutil
import tempfile
from pathlib import Path
from typing import List, Dict, Any, Tuple
from tqdm import tqdm

from .hashing import sha256_file
from .cancellation import CancelledError, should_cancel


def print_safe(msg: str) -> None:
    """Print text safely even when stdout encoding can't emit Unicode."""
    try:
        print(msg)
    except UnicodeEncodeError:
        print(msg.encode('ascii', 'ignore').decode('ascii'))


def check_windows_space(path: str, required_bytes: int, reserve_percent: float, reserve_abs: int, strict: bool = True) -> Tuple[bool, str, int]:
    """Check Windows path has sufficient space after reserve.
    
    Args:
        path: Directory path to check
        required_bytes: Required space in bytes (0 for just checking availability)
        reserve_percent: Reserve as fraction (e.g., 0.15 for 15%)
        reserve_abs: Reserve as absolute bytes
        strict: If True, raise error; if False, return warning
    
    Returns:
        Tuple of (is_ok, message, effective_capacity_bytes)
    """
    try:
        # Import here to use shared utility
        from .batching import compute_effective_capacity
        
        usage = shutil.disk_usage(path)
        avail = usage.free
        effective = compute_effective_capacity(avail, reserve_percent, reserve_abs)
        
        if required_bytes > effective:
            msg = (
                f"Insufficient Windows space at {path}: "
                f"need {required_bytes/(1024**3):.2f} GB, "
                f"have {effective/(1024**3):.2f} GB after reserve"
            )
            if strict:
                return False, msg, effective
            else:
                return False, f"Warning: {msg}", effective
        
        return True, "", effective
        
    except Exception as e:
        msg = f"Failed to check Windows disk space at {path}: {e}"
        if strict:
            return False, msg, 0
        else:
            return False, f"Warning: {msg}", 0


def test_windows_read(path: str) -> Tuple[bool, str]:
    """Test read permissions on Windows path.
    
    Returns:
        Tuple of (success, error_message)
    """
    try:
        p = Path(path)
        if not p.exists():
            return False, f"Path does not exist: {path}"
        
        if not p.is_dir():
            return False, f"Path is not a directory: {path}"
        
        # Try to list directory
        list(p.iterdir())
        
        return True, ""
    except PermissionError as e:
        return False, f"Permission denied: {e}"
    except Exception as e:
        return False, f"Read test failed: {e}"


def test_windows_write(path: str) -> Tuple[bool, str]:
    """Test write permissions on Windows path.
    
    Returns:
        Tuple of (success, error_message)
    """
    try:
        p = Path(path)
        
        # Create directory if it doesn't exist
        if not p.exists():
            p.mkdir(parents=True, exist_ok=True)
        
        if not p.is_dir():
            return False, f"Path is not a directory: {path}"
        
        # Try to create and delete a test file
        test_file = p / ".pixle_write_test"
        test_file.write_text("test")
        test_file.unlink()
        
        return True, ""
    except PermissionError as e:
        return False, f"Permission denied: {e}"
    except Exception as e:
        return False, f"Write test failed: {e}"


def copy_and_verify(files: List[Path], source_root: str, dest_root: str, cancel_event=None) -> List[Dict[str, Any]]:
    results: List[Dict[str, Any]] = []
    
    # Calculate total size for progress tracking
    total_size = sum(p.stat().st_size for p in files)
    
    with tqdm(total=total_size, unit='B', unit_scale=True, desc="Copying & verifying files") as pbar:
        for p in files:
            if should_cancel(cancel_event):
                raise CancelledError("Cancelled during copy/verify")
            rel = os.path.relpath(p, start=source_root)
            dest_path = Path(dest_root) / rel
            dest_path.parent.mkdir(parents=True, exist_ok=True)
            
            # Copy file
            shutil.copy2(p, dest_path)
            
            # Verify hashes
            src_hash = sha256_file(p)
            dest_hash = sha256_file(dest_path)
            
            results.append({
                "source": str(p),
                "destination": str(dest_path),
                "size": p.stat().st_size,
                "src_sha256": src_hash,
                "dest_sha256": dest_hash,
                "verified": src_hash == dest_hash,
            })
            
            pbar.update(p.stat().st_size)

            if should_cancel(cancel_event):
                raise CancelledError("Cancelled after file copy/verify")
    
    return results
