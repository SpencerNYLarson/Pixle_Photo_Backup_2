"""Standalone entry point for PyInstaller."""
import sys
import os

# Add the bundled package directory to path
if getattr(sys, 'frozen', False):
    # Running as compiled exe - add _MEIPASS to path
    bundle_dir = sys._MEIPASS
    sys.path.insert(0, bundle_dir)
else:
    # Running as script
    bundle_dir = os.path.dirname(os.path.abspath(__file__))
    sys.path.insert(0, os.path.join(bundle_dir, 'src'))

from pixle_backup.cli import main

if __name__ == "__main__":
    main()
