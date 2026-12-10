#!/usr/bin/env python3
"""Every test runs in the validation (TASK-134): each tests/*.py is run by a step of the workflows the merge gate runs
(.forgejo/workflows/validate.yml and harness-docs-validate.yml), directly or through a Make target such a step runs,
or is listed in EXCEPTIONS with the reason it cannot run there and where it does run. On 2026-12-08 a stale value that
tests/homepage-k3s.py asserts reached main because no step ran it.

Static: the workflows and the Makefile are read, nothing is run. What counts as running a test:
- an interpreter invocation at the start of a shell command: `.venv/bin/python`, `python`, `python3`,
  `"$MERGE_GATE_CONTROLLER_PYTHON"` (in a step), `$(VENV)/bin/python` or another `$(..._VENV)/bin/python`
  (in a recipe), then `tests/<name>.py`;
  `echo ... tests/x.py`, a name in a comment (whole-line or inline) or in a variable does not, nor a loop over names
  (`for t in ...; do python "tests/$t.py"`): each test is named on its own line;
- only when its failure fails the step or the recipe line. A step runs with `bash -e` (errexit, no pipefail), a
  recipe line with `bash -c` (neither); `set -e`/`set +e`/`set -o pipefail` before the command change that. Not
  counted: `! cmd`; `cmd &`; `cmd | ...` or `cmd |& ...` without pipefail; `cmd || ...` unless what follows is
  `exit`/`return` with no status, `$?` or a non-zero one, or a `{ ...; }` group ending with a literal non-zero
  `exit <n>`; `cmd && ...` unless that list is the last thing the step or line runs (errexit ignores a failure
  before the last `&&`); without errexit, anything not last; inside a `{ }` group, a subshell, `then ... fi`,
  `do ... done` or `case ... esac`, anything but the last command of the script, and anything in a group with `!`
  before it; a command inside `${...}` or `$(...)`; a recipe line starting with `-`;
- `make <target>` in a step, or `$(MAKE) <target>` in a recipe, by the same rules, followed through the target's
  prerequisites and recipe; not with `-n`, `--dry-run`, `--just-print`, `--recon`, `-q`, `--question`, `-i`,
  `--ignore-errors`, `-k` or `--keep-going`; in a recipe, nothing after an approval check (`<NAME>_APPROVED`),
  which stops the recipe where no approval is given;
- never in a step with `if:` or `continue-on-error:`, or in a job with `continue-on-error:` (CI may skip it or ignore
  its failure), nor where the shell or make is set outside the step (a workflow's or job's `defaults.run.shell`, an
  `env:` MAKEFLAGS of the workflow, job or step): such a step naming a test is reported. A job's `if:` is not
  counted: both workflows' jobs run on main.
Fails on a test that nothing runs and that is not listed, on an exception for a test that does run (stale), and on
an exception whose file is gone (dead).

Not detected (counted although nothing may run or its failure may be lost): a function defined and never called;
the body of a heredoc; the last command of a script inside an `if`/`case` branch that may not run; a rule inside
`ifeq`; an approval check not named `*_APPROVED` that `exit 0`s; `set -e`/`+e` inside a subshell, read as if it
changed the rest of the script; `|| return` in a recipe line (outside a function, bash reports an error and goes on);
`eval`, `source` or an alias. Not detected: a gate-file change is read by the lead.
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
    "vm_module.py": "a helper the guest root tests import (which doku-tofu-modules module a root's VM or container "
                    "comes from), not a test; it runs inside each test that imports it",
}
STEP_PYTHON = re.compile(r'^(?:\.venv/bin/python3?|python3?|"\$MERGE_GATE_CONTROLLER_PYTHON"|\$MERGE_GATE_CONTROLLER_PYTHON)$')
RECIPE_PYTHON = re.compile(r"^(?:\$MAKEVAR_[A-Z_]*VENV/bin/python3?|python3?)$")  # $(VENV), or another $(..._VENV)
RECIPE_MAKE = re.compile(r"^\$MAKEVAR_MAKE$")
TEST_ARG = re.compile(r"^tests/([\w.-]+\.py)$")
DRY = {"-n", "--dry-run", "--just-print", "--recon", "-q", "--question",
       "-i", "--ignore-errors", "-k", "--keep-going"}  # nothing runs, or a failure does not stop make
MAKE_ARG_OPTIONS = {"-C", "-f", "-I", "-j", "-l", "-o", "-W", "--directory", "--file", "--makefile"}
APPROVAL = re.compile(r"\b[A-Z][A-Z0-9_]*_APPROVED\b")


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


OPERATORS = {";", "&&", "||", "|", "&"}
OPENERS, CLOSERS = {"{", "(", "then", "do"}, {"}", ")", "fi", "done", "esac"}
BOUNDARIES = {"else", "elif", ";;"}  # end a list, open nothing
PUNCTUATION = set(";&|(){}!")


def expansions(line: str) -> str:
    """`${...}` and `$(...)` (nested ones too) as single words: nothing inside them is a command of the line, and their
    braces and parentheses are not groups."""
    out, i = [], 0
    while i < len(line):
        if line.startswith(("${", "$("), i):
            opening = line[i + 1]
            closing = "}" if opening == "{" else ")"
            depth, j = 0, i + 1
            while j < len(line):
                depth += line[j] == opening
                depth -= line[j] == closing
                if depth == 0:
                    break
                j += 1
            out.append("$EXPANSION" if opening == "{" else "$SUBSTITUTION")
            i = j + 1
        else:
            out.append(line[i])
            i += 1
    return "".join(out)


def tokens(line: str) -> list[str]:
    """The line's words and operators; `>&2`, `2>&1`, `&>` stay words (a redirection, not a background `&`); `|&` is a
    pipe; an expansion is one word."""
    line = expansions(line)
    line = re.sub(r"[<>]&|&>", lambda m: m.group(0).replace("&", "AMPERSAND"), line)
    lexer = shlex.shlex(line, posix=False, punctuation_chars=";&|(){}!")
    lexer.whitespace_split = True
    try:
        found = list(lexer)
    except ValueError:  # a quoted string that goes on past this line: words and operators by whitespace
        found = re.sub(r"(\|\||&&|[;|&(){}])", r" \1 ", line).split()
    return ["|" if token == "|&" else token.replace("AMPERSAND", "&") for token in found]


def script(lines) -> list[tuple]:
    """A shell script as ('cmd', words, negated) and ('op', operator) elements; each line ends with ';'. `fi`, `done`
    and `esac` at the start of a command close a group, `else`, `elif` and `;;` end a list; a `!` before a group is
    an ('op', '!') element."""
    out: list[tuple] = []
    for line in lines:
        current: list[str] = []
        negated = False
        for token in tokens(line) + [";"]:
            keyword = not current and token in CLOSERS | BOUNDARIES | {"then", "do"}
            if token == "!" and not current:
                negated = True
            elif keyword or token in OPERATORS | OPENERS | CLOSERS or (set(token) <= PUNCTUATION and token != "!"):
                if current:
                    out.append(("cmd", current, negated))
                elif negated and token in OPENERS:
                    out.append(("op", "!"))
                current, negated = [], False
                out.append(("op", token if token in OPERATORS | OPENERS | CLOSERS else ";"))
            else:
                current.append(token)
    return out


def set_options(words: list[str], errexit: bool, pipefail: bool) -> tuple[bool, bool]:
    """errexit and pipefail after a `set` command (`set -e`, `set +e`, `set -euo pipefail`, `set +o errexit`)."""
    if not words or words[0] != "set":
        return errexit, pipefail
    args = iter(words[1:])
    for arg in args:
        if not re.fullmatch(r"[-+][A-Za-z]+", arg):
            continue
        on = arg[0] == "-"
        if "e" in arg[1:]:
            errexit = on
        if "o" in arg[1:]:
            name = next(args, "")
            errexit = on if name == "errexit" else errexit
            pipefail = on if name == "pipefail" else pipefail
    return errexit, pipefail


def _after_unit(elements: list[tuple], i: int) -> int:
    """The index of the operator after the command or group that starts at i."""
    if elements[i][0] == "op" and elements[i][1] in ("{", "("):
        depth = 0
        for j in range(i, len(elements)):
            if elements[j][0] == "op" and elements[j][1] in ("{", "("):
                depth += 1
            elif elements[j][0] == "op" and elements[j][1] in CLOSERS:
                depth -= 1
                if depth == 0:
                    return j + 1
        return len(elements)
    return i + 1


def _exits(elements: list[tuple], i: int) -> bool:
    """The command or `{ ...; }` group at i ends the shell with a failure status: alone, `exit`/`return` without a
    status, with `$?` or with a non-zero number (the failed command's status); as a group's last command only a literal
    non-zero `exit <n>` (before it, the group ran other commands, whose status a bare `exit` or `$?` would give)."""
    if i >= len(elements):
        return False
    if elements[i][0] == "cmd":
        words = elements[i][1]
        return words[0] in ("exit", "return") and (
            len(words) == 1 or bool(re.fullmatch(r"[1-9][0-9]*|\$\?|\"\$\?\"", words[1])))
    if elements[i][1] != "{":
        return False
    end = _after_unit(elements, i) - 1  # the matching `}`
    inner = [e for e in elements[i + 1:end] if e[0] == "cmd"]
    return bool(inner) and inner[-1][1][0] == "exit" and len(inner[-1][1]) == 2 and \
        bool(re.fullmatch(r"[1-9][0-9]*", inner[-1][1][1]))


def counted(elements: list[tuple], errexit: bool) -> list[list[str]]:
    """The commands of a script whose failure fails the script (the step, or the recipe line). Masked: a command
    with `!` before it, before a `|` without pipefail, before `||` (unless what follows is `exit`/`return` with a
    failure status), in a list run with `&`, and one whose failing `&&` list or (without errexit) whose list is not the
    script's last: bash's errexit ignores a failure anywhere but in the last command of a `&&`/`||` list. Inside a
    group, subshell, `then`/`fi` or `do`/`done` (depth > 0) a command counts only when nothing but `;` and closers
    follow it to the end of the script, and no enclosing group has a `!` before it: what follows a closer could lose
    its failure."""
    states, depths, pipefail, stack, negate = [], [], False, [], False
    for element in elements:
        states.append((errexit, pipefail))
        depths.append((len(stack), any(negated for _, negated in stack)))
        if element[0] == "cmd":
            errexit, pipefail = set_options(element[1], errexit, pipefail)
            if element[1][0] == "case":  # its patterns' `)` close nothing; `esac` closes it
                stack.append(("case", element[2]))
        elif element[1] == "!":
            negate = True
        elif element[1] in OPENERS:
            stack.append((element[1], negate))
            negate = False
        elif element[1] == "esac":
            while stack and stack.pop()[0] != "case":
                pass
        elif element[1] in CLOSERS and stack and stack[-1][0] != "case":
            stack.pop()
    found = []
    for i, element in enumerate(elements):
        if element[0] != "cmd" or element[2]:
            continue
        depth, negated_group = depths[i]
        if depth:
            if not negated_group and all(e[0] == "op" and e[1] in {";"} | CLOSERS for e in elements[i + 1:]):
                found.append(element[1])
            continue
        errexit_here, pipefail_here = states[i]
        j = i + 1
        if elements[j][1] == "|":
            if not pipefail_here:
                continue
            while j < len(elements) and elements[j][1] == "|":
                j = _after_unit(elements, j + 1)
        last_of_list, fails = True, None
        while fails is None:
            operator = elements[j][1] if j < len(elements) else ";"
            if operator == "&&":  # the failure skips what follows, and the list fails
                last_of_list = False
                j = _after_unit(elements, j + 1)
                while j < len(elements) and elements[j][1] == "|":
                    j = _after_unit(elements, j + 1)
            elif operator == "||":
                fails = bool(_exits(elements, j + 1))
            elif operator == "&":
                fails = False
            elif errexit_here and last_of_list:
                fails = True
            else:  # the list's status is the script's only if nothing runs after it
                fails = all(e[0] == "op" and e[1] in {";"} | CLOSERS for e in elements[j:])
        if fails:
            found.append(element[1])
    return found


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
    """The targets a make command runs, or None when it is not one, a dry run or one that ignores failures."""
    if not words or not make_word.match(words[0]):
        return None
    targets, skip = [], False
    for word in words[1:]:
        if skip:
            skip = False
        elif word in DRY or (re.fullmatch(r"-[A-Za-z]+", word) and set(word[1:]) & {"n", "q", "i", "k"}):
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
    continued = False
    for line in text.splitlines():
        if continued or line.startswith("\t"):  # a recipe line; one ending in `\` goes on in the next
            for target in current:
                recipe = rules[target][1]
                if continued:
                    recipe[-1] = recipe[-1][:-1] + " " + line.removeprefix("\t")
                else:
                    recipe.append(line[1:])
            continued = bool(current) and line.endswith("\\")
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
            # $(NAME) as one word for the shell lexer, which splits on parentheses; make runs each line with
            # `bash -c`, without errexit
            rewritten = re.sub(r"\$\((\w+)\)", r"$MAKEVAR_\1", strip_comment(line))
            for words in counted(script([rewritten]), errexit=False):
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
    """(job, step, what the job's steps inherit that this guard does not model) for each step. A job's `if:` is not a
    condition here: both workflows' jobs run only on main."""
    data = yaml.safe_load(workflow_text) or {}
    inherited = []
    if ((data.get("defaults") or {}).get("run") or {}).get("shell"):
        inherited.append("the workflow's defaults.run.shell")
    if "MAKEFLAGS" in (data.get("env") or {}):
        inherited.append("the workflow's env MAKEFLAGS")
    for job in (data.get("jobs") or {}).values():
        reasons = list(inherited)
        if ((job.get("defaults") or {}).get("run") or {}).get("shell"):
            reasons.append("the job's defaults.run.shell")
        if "MAKEFLAGS" in (job.get("env") or {}):
            reasons.append("the job's env MAKEFLAGS")
        for step in job.get("steps") or []:
            yield job, step, reasons


def covered(workflows: list[str], makefile: str) -> tuple[set[str], list[str]]:
    """The test files the workflows run, and the problems found on the way (a conditional step naming a test)."""
    make, names, problems = Make(makefile), set(), []
    for workflow in workflows:
        for job, step, inherited in steps(workflow):
            found: set[str] = set()
            # the runner's default shell is `bash -e {0}`: errexit, no pipefail; another shell has neither
            errexit = "shell" not in step or "-e" in str(step["shell"]).split()
            for words in counted(script(logical_lines(str(step.get("run") or ""))), errexit):
                name = invocation(words, STEP_PYTHON)
                if name:
                    found.add(name)
                for target in make_targets(words, re.compile(r"^make$")) or []:
                    found |= make.resolve(target)[0]
            conditional = [key for key in ("if", "continue-on-error") if key in step]
            conditional += ["the job's continue-on-error"] * ("continue-on-error" in job)
            conditional += inherited + ["env MAKEFLAGS"] * ("MAKEFLAGS" in (step.get("env") or {}))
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
          .venv/bin/python tests/bad-or-exit-zero.py || exit 0
          .venv/bin/python tests/ok-or-exit.py || exit 1
          .venv/bin/python tests/ok-or-return.py || return
          .venv/bin/python tests/ok-or-group.py || { echo "failed" >&2; exit 1; }
          .venv/bin/python tests/ok-pipefail.py 2>&1 | tee log
          make -n dry
          make --dry-run dry2
          make -q dry3
          make -i ignoring
          make --ignore-errors ignoring2
          make -k keeping
          make broken || true
          "$MERGE_GATE_CONTROLLER_PYTHON" -I tests/bad-and-first.py && python3 tests/ok-after-and.py
          "$MERGE_GATE_CONTROLLER_PYTHON" -I tests/ok-controller.py >&2
          VAR=1 python tests/ok-assigned.py
          ! .venv/bin/python tests/bad-negated.py
          .venv/bin/python tests/bad-background.py &
          make -C . NAME=1 other
          { .venv/bin/python tests/bad-group-or-true.py; } || true
          ( .venv/bin/python tests/bad-subshell-background.py ) &
          ! ( .venv/bin/python tests/bad-negated-group.py )
          for x in 1; do .venv/bin/python tests/bad-loop-done.py; done || true
          if true; then .venv/bin/python tests/bad-if-fi.py; fi || true
          case x in x) .venv/bin/python tests/bad-case-esac.py;; esac || true
          .venv/bin/python tests/bad-parameter.py ${A} || true
          echo $(.venv/bin/python tests/bad-command-substitution.py)
          .venv/bin/python tests/bad-group-bare-exit.py || { echo failed >&2; exit; }
          .venv/bin/python tests/bad-group-exit-status.py || { echo failed >&2; exit $?; }
          python3 tests/ok-and-last.py && python3 tests/ok-and-second.py
      - name: no pipefail
        run: |
          .venv/bin/python tests/bad-piped.py | tee log
          .venv/bin/python tests/bad-pipe-ampersand.py |& tee log
          .venv/bin/python tests/bad-piped-early.py | tee log
          set -o pipefail
          .venv/bin/python tests/ok-piped-late.py | tee log
      - name: errexit off
        run: |
          set +e
          .venv/bin/python tests/bad-errexit-off.py
          set -e
          .venv/bin/python tests/ok-errexit-on.py
      - name: conditional
        if: always()
        run: .venv/bin/python tests/bad-if.py
      - name: tolerated
        continue-on-error: true
        run: .venv/bin/python tests/bad-continue.py
      - name: a group last
        run: |
          { .venv/bin/python tests/ok-group-last.py; }
  w:
    continue-on-error: true
    steps:
      - name: tolerated job
        run: .venv/bin/python tests/bad-job-continue.py
  x:
    defaults:
      run:
        shell: bash
    steps:
      - name: job shell
        run: .venv/bin/python tests/bad-job-shell.py
  y:
    env:
      MAKEFLAGS: -i
    steps:
      - name: job makeflags
        run: .venv/bin/python tests/bad-job-makeflags.py
"""
    workflow2 = """
defaults:
  run:
    shell: sh
jobs:
  z:
    steps:
      - name: workflow shell
        run: .venv/bin/python tests/bad-workflow-shell.py
"""
    makefile = """VAR := tests/bad-variable.py
outer: inner
\t$(MAKE) --no-print-directory deep
\t$(MAKE) -n deep-dry
inner:
\t$(VENV)/bin/python tests/ok-prerequisite.py
deep:
\t@$(VENV)/bin/python tests/ok-recursive.py
\t$(VENV)/bin/python tests/bad-recipe-semicolon.py; echo done
\t@set -euo pipefail; \\
\t  $(VENV)/bin/python tests/ok-recipe-errexit.py; echo done
deep-dry:
\t$(VENV)/bin/python tests/bad-recursive-dry.py
dry:
\t$(VENV)/bin/python tests/bad-dry.py
dry2:
\t$(VENV)/bin/python tests/bad-dry2.py
dry3:
\t$(VENV)/bin/python tests/bad-dry3.py
ignoring:
\t$(VENV)/bin/python tests/bad-make-i.py
ignoring2:
\t$(VENV)/bin/python tests/bad-make-ignore-errors.py
keeping:
\t$(VENV)/bin/python tests/bad-make-k.py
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
    names = set(re.findall(r"tests/((?:ok|bad)-[\w-]+\.py)", workflow + workflow2 + makefile))
    found = problems(sorted(names | {"listed.py"}), [workflow, workflow2], makefile,
                     {"listed.py": "why", "ok-direct.py": "stale", "gone.py": "dead"})
    reported = {m for line in found for m in re.findall(r"tests/([\w.-]+\.py) is (?:run by no|listed)", line)}
    assert reported == {n for n in names if n.startswith("bad-")} | {"ok-direct.py", "gone.py"}, sorted(reported)
    # the if: and continue-on-error steps, and the step of the job with continue-on-error
    # and the steps of the jobs with defaults.run.shell or env MAKEFLAGS, and of the workflow with defaults.run.shell
    assert sum("does not count" in line for line in found) == 6, found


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
