#!/usr/bin/env python3
"""Print the docs/CHANGELOG.md section of one version: the notes of its GitHub release."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CHANGELOG = ROOT / "docs" / "CHANGELOG.md"


def section(text: str, version: str) -> str:
    """The lines between "## [<version>]" and the next "## [" heading, without the trailing separator."""
    lines, out, inside = text.splitlines(), [], False
    for line in lines:
        if line.startswith("## ["):
            if inside:
                break
            inside = line.startswith(f"## [{version}]")
            continue
        if inside:
            out.append(line)
    while out and out[-1].strip() in ("", "---"):
        out.pop()
    return "\n".join(out).strip()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("version", help="version without the leading v, e.g. 0.9.8-beta")
    parser.add_argument("changelog", nargs="?", type=Path, default=DEFAULT_CHANGELOG)
    args = parser.parse_args(argv)
    notes = section(args.changelog.read_text(encoding="utf-8"), args.version.removeprefix("v"))
    if not notes:
        print(f"{args.changelog}: no section for {args.version}", file=sys.stderr)
        return 1
    print(notes)
    return 0


if __name__ == "__main__":
    sys.exit(main())
