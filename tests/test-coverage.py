#!/usr/bin/env python3
"""Every test runs in the validation (TASK-134): each tests/*.py is run by a step of the workflows the merge gate runs
(.forgejo/workflows/validate.yml and harness-docs-validate.yml), directly or through a Make target such a step runs,
or is listed in EXCEPTIONS with the reason it cannot run there and where it does run. On 2026-12-08 a stale value that
tests/homepage-k3s.py asserts reached main because no step ran it.

Static: the workflows and the Makefile are read, nothing is run. What counts as running a test:
- an interpreter invocation at the start of a shell command: `.venv/bin/python`, `python`, `python3`,
  `"$MERGE_GATE_CONTROLLER_PYTHON"` (in a step), `$(VENV)/bin/python` or another `$(..._VENV)/bin/python`
  (in a recipe), then `tests/<name>.py`;
  `echo ... tests/x.py`, a name in a comment (whole-line or inline) or in a variable does not;
- not when its failure is ignored: `... || <anything>` after it, a recipe line starting with `-`;
- `make <target>` in a step, or `$(MAKE) <target>` in a recipe, followed through the target's prerequisites and
  recipe; not with `-n`, `--dry-run`, `--just-print`, `--recon`, `-q` or `--question`, nor `|| ...` after it; in a
  recipe, nothing after an approval check (`<NAME>_APPROVED`), which stops the recipe where no approval is given;
- never in a step with `if:` or `continue-on-error:` (CI may skip it or ignore its failure): such a step naming a
  test is reported.
Fails on a test that nothing runs and that is not listed, on an exception for a test that does run (stale), and on
an exception whose file is gone (dead).
"""
import re
import shlex
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = (".forgejo/workflows/validate.yml", ".forgejo/workflows/harness-docs-validate.yml")
MAKEFILES = ("Makefile", "services/windmill/targets.mk")
EXCEPTIONS = {
    "chart_render.py": "a helper the chart tests import (helm template with the SKIPPED convention), not a test; it "
                       "runs inside each test that imports it",
}
STEP_PYTHON = re.compile(r'^(?:\.venv/bin/python3?|python3?|"\$MERGE_GATE_CONTROLLER_PYTHON"|\$MERGE_GATE_CONTROLLER_PYTHON)$')
RECIPE_PYTHON = re.compile(r"^(?:\$MAKEVAR_[A-Z_]*VENV/bin/python3?|python3?)$")  # $(VENV), $(PLANE_CONTRACT_VENV)
RECIPE_MAKE = re.compile(r"^\$MAKEVAR_MAKE$")
TEST_ARG = re.compile(r"^tests/([\w.-]+\.py)$")
DRY = {"-n", "--dry-run", "--just-print", "--recon", "-q", "--question"}
MAKE_ARG_OPTIONS = {"-C", "-f", "-I", "-j", "-l", "-o", "-W", "--directory", "--file", "--makefile"}
APPROVAL = re.compile(r"\b[A-Z][A-Z0-9_]*_APPROVED\b")
SEPARATORS = {";", "&&", "||", "|", "&", "(", ")", "{", "}", "then", "do", "else", "elif", "!"}


def strip_comment(line: str) -> str:
    """The line without its comment: a `#` at the start of a word, outside quotes."""
    quote, out = None, []
    for i, char in enumerate(line):
        if quote:
            quote = None if char == quote else quote
        elif char in "'\"":
            quote = char
        elif char == "#" and (i == 0 or line[i - 1].isspace()):
            break
        out.append(char)
    return "".join(out)


def logical_lines(script: str):
    """The script's lines, continuations joined, comments removed."""
    joined = re.sub(r"\\\n", " ", script)
    for line in joined.splitlines():
        line = strip_comment(line).strip()
        if line:
            yield line


def commands(line: str):
    """(words, ignored) for each simple command of a line; `ignored` when `||` follows it."""
    lexer = shlex.shlex(line, posix=False, punctuation_chars=";&|(){}!")
    lexer.whitespace_split = True
    try:
        tokens = list(lexer)
    except ValueError:  # a quoted string that goes on past this line: words and separators by whitespace
        tokens = re.sub(r"(\|\||&&|[;|&(){}])", r" \1 ", line).split()
    current: list[str] = []
    for token in tokens + [";"]:
        if token in SEPARATORS or set(token) <= set(";&|(){}!"):
            if current:
                yield current, token == "||"
            current = []
        else:
            current.append(token)


def invocation(words: list[str], python: re.Pattern) -> str | None:
    """The test file a command runs with the interpreter, or None. Leading VAR=value assignments are allowed."""
    while words and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", words[0]):
        words = words[1:]
    if len(words) < 2 or not python.match(words[0]):
        return None
    rest = words[1:]
    while rest and re.fullmatch(r"-[A-Za-z]+", rest[0]):  # interpreter flags (-I, -B, -u)
        rest = rest[1:]
    match = TEST_ARG.match(rest[0]) if rest else None
    return match.group(1) if match else None


def make_targets(words: list[str], make_word: re.Pattern) -> list[str] | None:
    """The targets a make command runs, or None when it is not one, or a dry run."""
    if not words or not make_word.match(words[0]):
        return None
    targets, skip = [], False
    for word in words[1:]:
        if skip:
            skip = False
        elif word in DRY or (re.fullmatch(r"-[A-Za-z]+", word) and set(word[1:]) & {"n", "q"}):
            return None
        elif word in MAKE_ARG_OPTIONS:
            skip = True
        elif word.startswith("-") or "=" in word:
            continue
        else:
            targets.append(word)
    return targets


def make_rules(text: str) -> dict[str, tuple[list[str], list[str]]]:
    """target -> (prerequisites, recipe lines). Variable assignments are not rules."""
    rules: dict[str, tuple[list[str], list[str]]] = {}
    current: list[str] = []
    for line in text.splitlines():
        if line.startswith("\t"):
            for target in current:
                rules[target][1].append(line[1:])
            continue
        if re.match(r"^\S+\s*(?::|::|\?|\+|!)?=", line):
            current = []
            continue
        match = re.match(r"^([A-Za-z0-9_.%/-]+(?:[ \t]+[A-Za-z0-9_.%/-]+)*)[ \t]*:(?!=)(.*)$", line)
        if match:
            current = [t for t in match.group(1).split() if not t.startswith(".")]
            for target in current:
                rules.setdefault(target, ([], []))[0].extend(match.group(2).split("#")[0].split(";")[0].split("|")[0].split())
        elif line.strip() and not line.startswith("#"):
            current = []
    return rules


class Make:
    def __init__(self, text: str):
        self.rules = make_rules(text)
        self.memo: dict[str, tuple[set[str], bool]] = {}

    def resolve(self, target: str, stack=()) -> tuple[set[str], bool]:
        """(the tests the target runs, whether it stops at an approval check)."""
        if target in self.memo:
            return self.memo[target]
        if target in stack or target not in self.rules:
            return set(), False
        prerequisites, recipe = self.rules[target]
        found: set[str] = set()
        for prerequisite in prerequisites:
            tests, gated = self.resolve(prerequisite, stack + (target,))
            found |= tests
            if gated:  # make stops at the failing prerequisite: the recipe never runs
                self.memo[target] = (found, True)
                return found, True
        gated = False
        for raw in recipe:
            line = raw.lstrip("@+ ")
            if raw.lstrip("@+ ").startswith("-"):
                continue  # errors ignored
            if APPROVAL.search(line):
                gated = True
                break
            # $(NAME) as one word for the shell lexer, which splits on parentheses
            for words, ignored in commands(re.sub(r"\$\((\w+)\)", r"$MAKEVAR_\1", strip_comment(line))):
                if ignored:
                    continue
                name = invocation(words, RECIPE_PYTHON)
                if name:
                    found.add(name)
                for sub in make_targets(words, RECIPE_MAKE) or []:
                    tests, sub_gated = self.resolve(sub, stack + (target,))
                    found |= tests
                    gated = gated or sub_gated
            if gated:
                break
        self.memo[target] = (found, gated)
        return found, gated


def steps(workflow_text: str):
    data = yaml.safe_load(workflow_text) or {}
    for job in (data.get("jobs") or {}).values():
        for step in job.get("steps") or []:
            yield step


def covered(workflows: list[str], makefile: str) -> tuple[set[str], list[str]]:
    """The test files the workflows run, and the problems found on the way (a conditional step naming a test)."""
    make, names, problems = Make(makefile), set(), []
    for workflow in workflows:
        for step in steps(workflow):
            found: set[str] = set()
            for line in logical_lines(str(step.get("run") or "")):
                for words, ignored in commands(line):
                    if ignored:
                        continue
                    name = invocation(words, STEP_PYTHON)
                    if name:
                        found.add(name)
                    for target in make_targets(words, re.compile(r"^make$")) or []:
                        found |= make.resolve(target)[0]
            conditional = [key for key in ("if", "continue-on-error") if key in step]
            if conditional and found:
                problems.append(f"the step {step.get('name')!r} runs {', '.join(sorted(found))} but has "
                                f"{' and '.join(conditional)}: it does not count")
            elif not conditional:
                names |= found
    return names, problems


def problems(tests: list[str], workflows: list[str], makefile: str, exceptions: dict[str, str]) -> list[str]:
    run, found = covered(workflows, makefile)
    found += [f"tests/{name} is run by no step of the validation workflows nor by a Make target they run: add it to "
              "validate.yml or list it in EXCEPTIONS (tests/test-coverage.py) with the reason"
              for name in tests if name not in run and name not in exceptions]
    found += [f"tests/{name} is listed in EXCEPTIONS but the validation runs it: remove the entry"
              for name in exceptions if name in tests and name in run]
    found += [f"tests/{name} is listed in EXCEPTIONS but does not exist: remove the entry"
              for name in exceptions if name not in tests]
    return found


def self_check() -> None:
    """The guard's own cases: each `bad-*.py` must be reported as not run, each `ok-*.py` must count."""
    workflow = """
jobs:
  v:
    steps:
      - name: direct
        run: .venv/bin/python tests/ok-direct.py
      - name: block
        run: |
          set -euo pipefail
          # .venv/bin/python tests/bad-comment.py
          make outer  # .venv/bin/python tests/bad-inline.py
          echo .venv/bin/python tests/bad-echo.py
          .venv/bin/python tests/bad-ignored.py || true
          make -n dry
          make --dry-run dry2
          make -q dry3
          make broken || true
          "$MERGE_GATE_CONTROLLER_PYTHON" -I tests/ok-controller.py && python3 tests/ok-after-and.py
          VAR=1 python tests/ok-assigned.py
          make -C . NAME=1 other
      - name: conditional
        if: always()
        run: .venv/bin/python tests/bad-if.py
      - name: tolerated
        continue-on-error: true
        run: .venv/bin/python tests/bad-continue.py
"""
    makefile = """VAR := tests/bad-variable.py
outer: inner
\t$(MAKE) --no-print-directory deep
\t$(MAKE) -n deep-dry
inner:
\t$(VENV)/bin/python tests/ok-prerequisite.py
deep:
\t@$(VENV)/bin/python tests/ok-recursive.py
deep-dry:
\t$(VENV)/bin/python tests/bad-recursive-dry.py
dry:
\t$(VENV)/bin/python tests/bad-dry.py
dry2:
\t$(VENV)/bin/python tests/bad-dry2.py
dry3:
\t$(VENV)/bin/python tests/bad-dry3.py
broken:
\t$(VENV)/bin/python tests/bad-make-ignored.py
other: gated-prerequisite
\t$(VENV)/bin/python tests/bad-after-gated-prerequisite.py
gated-prerequisite:
\t$(VENV)/bin/python tests/ok-before-approval.py
\t@test "$(LIVE_APPROVED)" = yes || (echo "Approve with LIVE_APPROVED=yes" >&2; exit 1)
\t$(VENV)/bin/python tests/bad-after-approval.py
\t-$(VENV)/bin/python tests/bad-dash.py
never:
\t$(VENV)/bin/python tests/bad-never.py
"""
    names = set(re.findall(r"tests/((?:ok|bad)-[\w-]+\.py)", workflow + makefile))
    found = problems(sorted(names | {"listed.py"}), [workflow], makefile,
                     {"listed.py": "why", "ok-direct.py": "stale", "gone.py": "dead"})
    reported = {m for line in found for m in re.findall(r"tests/([\w.-]+\.py) is (?:run by no|listed)", line)}
    assert reported == {n for n in names if n.startswith("bad-")} | {"ok-direct.py", "gone.py"}, sorted(reported)
    assert sum("does not count" in line for line in found) == 2, found  # the if: and continue-on-error steps


def main() -> None:
    self_check()
    workflows = [(ROOT / path).read_text() for path in WORKFLOWS]
    makefile = "\n".join((ROOT / path).read_text() for path in MAKEFILES)
    tests = sorted(path.name for path in (ROOT / "tests").glob("*.py"))
    found = problems(tests, workflows, makefile, EXCEPTIONS)
    if found:
        sys.exit("FAIL: " + "\n      ".join(found))
    print(f"PASS: all {len(tests) - len(EXCEPTIONS)} other test files are run by the validation, directly or through "
          f"Make; {len(EXCEPTIONS)} listed with a reason ({', '.join(sorted(EXCEPTIONS))})")


if __name__ == "__main__":
    main()
