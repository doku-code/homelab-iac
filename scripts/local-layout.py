#!/usr/bin/env python3
"""What is out of place in .local/, and the logs past their limit. Read-only.

The layout is the table of docs/guides/local-folder.md: the one place that names what may be at the top of .local/.
"""
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GUIDE = ROOT / "docs/guides/local-folder.md"
LOG_DAYS = 60


def layout(text: str) -> set[str]:
    return set(re.findall(r"^\| `([^`]+)` \|", text, re.M))


def misplaced(folder: Path, allowed: set[str]) -> list[str]:
    names = (entry.name + "/" * entry.is_dir() for entry in folder.iterdir())
    return sorted(name for name in names if name not in allowed)


def old_logs(folder: Path, now: float) -> list[str]:
    logs = (folder / "logs").rglob("*")
    return sorted(str(p.relative_to(folder)) for p in logs if p.is_file() and now - p.stat().st_mtime > LOG_DAYS * 86400)


def main() -> int:
    folder = ROOT / ".local"
    if not folder.is_dir():
        print("no .local/ here")
        return 0
    stray, old = misplaced(folder, layout(GUIDE.read_text())), old_logs(folder, time.time())
    for name in stray:
        print(f"out of place: .local/{name}")
    for name in old:
        print(f"older than {LOG_DAYS} days: .local/{name}")
    print(f".local/: {len(stray)} out of place, {len(old)} old logs (docs/guides/local-folder.md)")
    return 1 if stray or old else 0


if __name__ == "__main__":
    sys.exit(main())
