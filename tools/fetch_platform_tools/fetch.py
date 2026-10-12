"""Download Android platform-tools (Windows build target) into ./platform-tools.

The binaries are not committed; packaging bundles whatever this fetches.
"""

from __future__ import annotations

import io
import sys
import urllib.request
import zipfile
from pathlib import Path

URL = "https://dl.google.com/android/repository/platform-tools-latest-windows.zip"


def main() -> int:
    repo_root = Path(__file__).resolve().parents[2]
    target = repo_root / "platform-tools"
    print(f"downloading {URL}")
    with urllib.request.urlopen(URL, timeout=120) as response:
        payload = response.read()
    with zipfile.ZipFile(io.BytesIO(payload)) as bundle:
        for name in bundle.namelist():
            if name.startswith("platform-tools/"):
                bundle.extract(name, repo_root)
    print(f"platform-tools ready at {target}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
