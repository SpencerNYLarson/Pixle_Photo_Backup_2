import hashlib
from pathlib import Path
from tqdm import tqdm

BUF_SIZE = 1024 * 1024


def sha256_file(path: str | Path, show_progress: bool = False) -> str:
    h = hashlib.sha256()
    file_size = Path(path).stat().st_size
    
    with open(path, 'rb') as f:
        if show_progress:
            with tqdm(total=file_size, unit='B', unit_scale=True, desc=f"Hashing {Path(path).name}", leave=False) as pbar:
                while True:
                    b = f.read(BUF_SIZE)
                    if not b:
                        break
                    h.update(b)
                    pbar.update(len(b))
        else:
            while True:
                b = f.read(BUF_SIZE)
                if not b:
                    break
                h.update(b)
    return h.hexdigest()
