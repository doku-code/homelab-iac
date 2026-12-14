#!/usr/bin/env python3
"""Checks a work package description for the operator against the operator template
(docs/guides/openproject-structure.md, "Work-package templates"; the operator's feedback of 2026-12-13).

  scripts/operator_ask.py FILE...            a draft: a final "## Questions for the lead" block is allowed
  scripts/operator_ask.py --final FILE...    what goes into OpenProject: that block is refused

Offline and read-only: it prints one line per problem and exits 1 when a file has any. It checks the form (the
"Needs you" line, the headings exactly and in order, each section filled, numbered steps from 1, no e-mail address),
not whether a statement is true: the lead verifies the prerequisites before assigning.
"""
import re
import sys
from pathlib import Path

NEEDS_YOU = "> **Needs you:**"
HEADINGS = (
    "Question / Decision",
    "Why it matters",
    "What has been implemented",
    "Before you start",
    "Steps",
    "What to keep",
    "If something goes wrong",
    "What is going to happen",
    "Recommendation",
    "How to answer",
)
QUESTIONS = "Questions for the lead"
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")


def sections(text: str) -> list[tuple[str, str]]:
    """(heading, body) for each level-two heading outside fenced code blocks, in order."""
    found, fence, current, body = [], None, None, []
    for line in text.splitlines():
        marker = re.match(r" {0,3}(`{3,}|~{3,})", line)
        if marker and (fence is None or (marker.group(1)[0] == fence[0] and len(marker.group(1)) >= len(fence))):
            fence = None if fence else marker.group(1)
        elif fence is None and line.startswith("## "):
            if current is not None:
                found.append((current, "\n".join(body)))
            current, body = line[3:].strip(), []
            continue
        if current is not None:
            body.append(line)
    if current is not None:
        found.append((current, "\n".join(body)))
    return found


def errors(text: str, final: bool = False) -> list[str]:
    """Every way the text departs from the operator template; empty when it matches."""
    problems = []
    first = next((line for line in text.splitlines() if line.strip()), "")
    if not first.startswith(NEEDS_YOU) or not first[len(NEEDS_YOU):].strip():
        problems.append(f'the first line is not "{NEEDS_YOU} <what to do and where>"')
    found = sections(text)
    names = [name for name, _ in found]
    expected = list(HEADINGS) + ([QUESTIONS] if not final and names[-1:] == [QUESTIONS] else [])
    if final and QUESTIONS in names:
        problems.append(f'"## {QUESTIONS}" is a draft block: answer it and remove it before the text goes to OpenProject')
    missing = [h for h in HEADINGS if h not in names]
    if missing:
        problems.append("missing sections: " + ", ".join(f'"## {h}"' for h in missing))
    elif names != expected and not (final and names == list(HEADINGS) + [QUESTIONS]):
        problems.append("sections out of order or unexpected: " + ", ".join(names)
                        + " (expected: " + ", ".join(expected) + ")")
    for name, body in found:
        if name in HEADINGS and not body.strip():
            problems.append(f'"## {name}" is empty')
    if "Steps" in names:
        numbers = [int(n) for n in re.findall(r"^(\d+)\. ", dict(found)["Steps"], re.M)]
        if not numbers or numbers != list(range(1, len(numbers) + 1)):
            problems.append('"## Steps" needs numbered steps starting at "1. ", one after another')
    if EMAIL.search(text):
        problems.append("holds an e-mail address: name the account, never the address")
    return problems


def main(argv: list[str]) -> int:
    final = "--final" in argv
    files = [a for a in argv if a != "--final"]
    if not files:
        print("usage: scripts/operator_ask.py [--final] FILE...", file=sys.stderr)
        return 2
    bad = 0
    for name in files:
        problems = errors(Path(name).read_text(), final=final)
        for problem in problems:
            print(f"{name}: {problem}")
        bad += bool(problems)
    print(f"{len(files) - bad} of {len(files)} match the operator template")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
