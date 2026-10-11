"""Command-line interface. All user interaction lives here."""

from __future__ import annotations

import argparse
import sys

from pixle_backup import __version__


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pixle-backup",
        description="Back up photos via a Pixel phone's Google Photos upload.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    parser.parse_args(argv)
    return 0


if __name__ == "__main__":
    sys.exit(main())
