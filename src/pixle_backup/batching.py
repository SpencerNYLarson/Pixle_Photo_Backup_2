import os
from pathlib import Path
from typing import List, Tuple, Set
from datetime import datetime

from .config import load_config
from .adb import df_sdcard
from .hashing import sha256_file
from .metadata import extract_metadata, build_secondary_key
from .manifest import load_manifest, save_manifest, create_batch, load_index, update_dedup_stats

EXCLUDE_NAMES = {"Thumbs.db", "desktop.ini"}
EXCLUDE_SUFFIXES = {".tmp", ".temp"}


def compute_reserve(avail_bytes: int, reserve_percent: float, reserve_abs: int) -> int:
    """Calculate reserve as max of percentage-based or absolute."""
    return max(int(avail_bytes * reserve_percent), int(reserve_abs))


def compute_effective_capacity(avail_bytes: int, reserve_percent: float, reserve_abs: int) -> int:
    """Calculate effective capacity after applying reserve."""
    reserve = compute_reserve(avail_bytes, reserve_percent, reserve_abs)
    return max(0, avail_bytes - reserve)


def get_reserve_policy(cfg: dict, target: str = "android") -> Tuple[float, int]:
    """Get reserve policy, supporting both old and new config formats.
    
    Args:
        cfg: Configuration dictionary
        target: 'android' or 'windows'
    
    Returns:
        Tuple of (reserve_percent, reserve_absolute_bytes)
    """
    # New nested format
    if "reservePolicy" in cfg and target in cfg["reservePolicy"]:
        policy = cfg["reservePolicy"][target]
        return (
            float(policy.get("percentFree", 0.15)),
            int(policy.get("absoluteBytes", 2147483648))
        )
    # Fallback to old flat format
    return (
        float(cfg.get("reservePercent", 0.15)),
        int(cfg.get("reserveAbsoluteBytes", 2147483648))
    )


def build_destination_index(dest_root: str) -> Set[str]:
    """Build a set of SHA-256 hashes of files already in destination."""
    hashes = set()
    dest_path = Path(dest_root)
    if not dest_path.exists():
        return hashes
    for p in dest_path.rglob('*'):
        if p.is_file():
            try:
                h = sha256_file(str(p))
                hashes.add(h)
            except Exception:
                pass
    return hashes


def list_source_files(root: str) -> List[Path]:
    paths: List[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        for fn in filenames:
            if fn in EXCLUDE_NAMES:
                continue
            if any(fn.lower().endswith(suf) for suf in EXCLUDE_SUFFIXES):
                continue
            p = Path(dirpath) / fn
            paths.append(p)
    # Deterministic order: by size then by path
    paths.sort(key=lambda p: (p.stat().st_size, str(p).lower()))
    return paths


def compute_capacity(serial: str | None, reserve_percent: float, reserve_abs: int) -> Tuple[int, int]:
    """Compute effective capacity on Android device after applying reserve.
    
    Returns:
        Tuple of (effective_capacity_bytes, available_bytes)
    """
    total, avail = df_sdcard(serial, 10)
    effective = compute_effective_capacity(avail, reserve_percent, reserve_abs)
    return effective, avail


def select_batch(serial: str | None, source_root: str, max_batch_gb: int, reserve_percent: float, reserve_abs: int, dest_root: str = None) -> Tuple[List[Path], str]:
    """Select batch and return (files, batch_id). Saves manifest with batch.

    Note: max_batch_gb is ignored; the batch uses all effective capacity after reserve.
    """
    files = list_source_files(source_root)
    
    # Build destination index to skip duplicates
    dest_hashes = set()
    idx = None
    seen_secondary: Set[str] = set()
    if dest_root:
        dest_hashes = build_destination_index(dest_root)
        try:
            idx = load_index()
        except Exception:
            idx = {"by_sha256": {}, "by_secondary": {}}
    
    effective, avail = compute_capacity(serial, reserve_percent, reserve_abs)
    # Use the full effective capacity for the extracted footprint; reserve can be used by the archive.
    limit_bytes = effective

    selected: List[Path] = []
    total = 0
    skipped_dedup = 0
    dedup_bytes = 0
    duplicates_folder = Path(source_root).parent / "duplicates"
    duplicates_folder.mkdir(exist_ok=True)
    
    for p in files:
        # Secondary-key dedup only within current batch selection to avoid intra-batch duplicates.
        # Do NOT skip based on destination secondary index to prevent false positives.
        try:
            meta = extract_metadata(p)
            skey = build_secondary_key(meta)
            if skey:
                if skey in seen_secondary:
                    # Already selected a file with identical secondary key in this batch; skip intra-batch duplicate
                    continue
        except Exception:
            skey = None
            pass
        # Check if already present in destination via definitive SHA-256 hash match
        try:
            file_hash = sha256_file(str(p))
            if file_hash in dest_hashes:
                skipped_dedup += 1
                dedup_bytes += p.stat().st_size
                rel = p.relative_to(source_root)
                dest_path = duplicates_folder / rel
                dest_path.parent.mkdir(parents=True, exist_ok=True)
                base = dest_path.stem
                suffix = dest_path.suffix
                counter = 1
                while dest_path.exists():
                    dest_path = dest_path.with_name(f"{base}_{counter}{suffix}")
                    counter += 1
                try:
                    p.rename(dest_path)
                except Exception:
                    pass
                continue
        except Exception:
            # If hashing fails, proceed without destination dedup to avoid false skips
            file_hash = None
            pass
        
        sz = p.stat().st_size
        single_cap = avail - max(reserve_abs, int(avail * reserve_percent))
        if sz <= single_cap:
            if total + sz <= limit_bytes:
                selected.append(p)
                if skey:
                    seen_secondary.add(skey)
                total += sz
            else:
                # if nothing yet selected, allow single-file batch if it fits free-reserve
                if not selected and sz <= single_cap:
                    selected.append(p)
                break
        else:
            # File too large for current free space after reserve
            continue
    
    if skipped_dedup > 0:
        print(f"Skipped {skipped_dedup} files already in destination (deduplicated).")
        print(f"Duplicates moved to: {duplicates_folder}")
    
    # Save batch to manifest
    batch_id = datetime.now().strftime("%Y%m%d_%H%M%S")
    manifest = load_manifest()
    batch = create_batch(batch_id, selected, source_root)
    manifest["batches"].append(batch)
    manifest["current_batch"] = batch_id
    if skipped_dedup > 0:
        update_dedup_stats(manifest, skipped_dedup, dedup_bytes)
    save_manifest(manifest)
    
    return selected, batch_id, skipped_dedup, dedup_bytes
