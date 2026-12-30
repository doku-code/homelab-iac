#!/usr/bin/env python3
"""Deployment preflight (#1089): an approved Make target runs only from the reviewed, gated revision.

The Makefile runs this at its parse, before any recipe, when a variable named *_APPROVED is `yes` (command line or
environment; the exemptions are listed there) and the checkout holds the gate's records ($(CURDIR)/.local/merge-gate).
It prints one word on standard output, PASS (with the checked commit and the Make process that checked it, for the
sub-make marker) or REFUSED, and every message on standard error; the Makefile stops with $(error ...) unless it
reads PASS. Local reads only: Git, the gate's stamps and its record of integrations. No network, no credential.

Default (deploying main):
  1. no tracked file modified or staged; no untracked, non-ignored file in a top-level directory Git tracks (an
     untracked top-level entry Git knows nothing of is named in a note);
  2. HEAD is the tip of local main and equals refs/remotes/origin/main;
  3. .local/merge-gate/<HEAD>.ok (beside the Git common directory, as .githooks/pre-push finds it) exists and its
     tree= is HEAD's tree;
  4. no integration holds .local/merge-gate/.integrate.lock (read from the kernel's list, never by taking it), and
     the most recent integration in .local/merge-gate/worktrees.tsv (format: scripts/lead-worktrees.sh) ended
     `integrated` (a run that died before it was recorded leaves no line: only DEPLOY_EXPECT sees it);
  5. each DEPLOY_EXPECT word resolves to an ancestor of HEAD or, when it does not resolve, is the ref= or source= of
     HEAD's stamp.
A pinned revision (DEPLOY_REVISION=<at least 12 hex digits>, HEAD exactly that commit, point 1 holds): gated and in
origin/main (points 2 and 4 are not asked), or else only with DEPLOY_REVIEWED_IN=<work package>, never gated.

Anything it cannot establish is a refusal; nothing turns it off. It guards against mistakes, not against the lead.
Every decision appends one line to .local/deploy/preflight.log beside the stamps' .local (a refusal before that is
known: the checkout's own .local/deploy); a sub-make's pass by the marker is no new decision and is not logged.
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import time
from pathlib import Path

GIT_TIMEOUT = 30
MAX_READ = 4 << 20  # a stamp: far below this
MAX_LINE = 8192  # a record line: lead-worktrees.sh writes them below 3800 bytes
REVISION = re.compile(r"[0-9a-fA-F]{12,40}")
WORK_PACKAGE = re.compile(r"[1-9][0-9]{0,6}")
TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/+-]{0,199}")
MAKES = ("make", "gmake")
FIX_INTEGRATION = ("deploy only what main holds: wait for or rerun the integration and read its result line; to deploy "
                   "the current main on purpose, pin it: DEPLOY_REVISION=$(git rev-parse HEAD)")


class Refused(Exception):
    """A refusal: `message` for the person, `log` for the record (the same unless the message carries other text)."""

    def __init__(self, message: str, log: str | None = None):
        super().__init__(message)
        self.message = message
        self.log = log or message


class Parser(argparse.ArgumentParser):
    def error(self, message):  # a malformed call is a refusal too, recorded like the others
        raise Refused(f"the preflight was called wrongly ({message}): run it through the Makefile")


def clean_text(text: str, limit: int = 200) -> str:
    text = "".join(c if c.isprintable() and c != "\t" else "?" for c in text)
    return text[:limit] or "-"


def git_env() -> dict:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_OPTIONAL_LOCKS="0", LC_ALL="C", GIT_TERMINAL_PROMPT="0")
    return env


def git(repo: Path, *args: str, ok=(0,)) -> subprocess.CompletedProcess:
    try:
        done = subprocess.run(["git", "-C", str(repo), "-c", "core.fsmonitor=false", *args], capture_output=True, env=git_env(), timeout=GIT_TIMEOUT,
                              stdin=subprocess.DEVNULL)
    except FileNotFoundError:
        raise Refused("git is not on PATH: nothing can be established") from None
    except subprocess.TimeoutExpired:
        raise Refused(f"git {args[0]} did not answer within {GIT_TIMEOUT} s: nothing can be established") from None
    if done.returncode not in ok:
        err = done.stderr.decode("utf-8", "replace").strip().splitlines()
        raise Refused(f"git {args[0]} failed ({clean_text(err[-1] if err else f'exit {done.returncode}')}): "
                      "nothing can be established")
    return done


def out(repo: Path, *args: str) -> str:
    return git(repo, *args).stdout.decode("utf-8", "strict").strip()


def commit_of(repo: Path, name: str) -> str | None:
    done = git(repo, "rev-parse", "--verify", "-q", f"{name}^{{commit}}", ok=(0, 1, 128))
    return done.stdout.decode().strip() if done.returncode == 0 and done.stdout.strip() else None


def is_ancestor(repo: Path, older: str, newer: str) -> bool:
    return git(repo, "merge-base", "--is-ancestor", older, newer, ok=(0, 1)).returncode == 0


def read_small(path: Path, what: str) -> str:
    if path.is_symlink():
        raise Refused(f"{what} {path} is a symbolic link: it is not read")
    try:
        with open(path, "rb") as handle:
            data = handle.read(MAX_READ + 1)
    except OSError as error:
        raise Refused(f"{what} {path} cannot be read ({error.strerror or type(error).__name__})") from None
    if len(data) > MAX_READ:
        raise Refused(f"{what} {path} is larger than {MAX_READ} bytes: not read")
    try:
        return data.decode("utf-8", "strict")
    except UnicodeDecodeError:
        raise Refused(f"{what} {path} is not UTF-8 text: it cannot be read") from None


# 1. The working tree
def check_clean(repo: Path, notes: list[str]) -> None:
    raw = git(repo, "status", "--porcelain=v2", "-z", "--untracked-files=normal", "--ignore-submodules=none").stdout
    tracked_dirs = set(out(repo, "ls-tree", "-d", "--name-only", "-z", "HEAD").split("\0")) - {""}
    entries = raw.split(b"\0")
    changed, inside, foreign = [], [], []
    i = 0
    while i < len(entries):
        entry = entries[i].decode("utf-8", "replace")
        i += 1
        if not entry:
            continue
        kind = entry[0]
        if kind in "12u":
            parts = entry.split(" ", {"1": 8, "2": 9, "u": 10}[kind])
            changed.append(parts[-1])
            if kind == "2":
                i += 1  # the original path of a rename
        elif kind == "?":  # a top-level entry (file or collapsed directory) Git knows nothing of, or one inside a tracked one
            path = entry[2:]
            nested = "/" in path.rstrip("/")
            (inside if nested and path.split("/", 1)[0] in tracked_dirs else foreign).append(path)
        elif kind == "#":
            continue
        else:
            raise Refused(f"git status gave an entry it does not know ({clean_text(entry[:40])}): nothing established")
    hidden = []  # assume-unchanged (a lowercase tag) or skip-worktree (S): invisible to git status
    for line in git(repo, "ls-files", "-v", "-z").stdout.split(b"\0"):
        if line and (line[:1].islower() or line[:1] == b"S"):
            hidden.append(line[2:].decode("utf-8", "replace"))
    if hidden:
        raise Refused(f"{len(hidden)} tracked file(s) marked assume-unchanged or skip-worktree "
                      f"({', '.join(map(clean_text, hidden[:5]))}{', …' if len(hidden) > 5 else ''}): git status does "
                      "not show what they hold; git update-index --no-assume-unchanged --no-skip-worktree <file>",
                      "tracked files marked assume-unchanged or skip-worktree")
    if changed:
        raise Refused(f"{len(changed)} tracked file(s) modified or staged ({', '.join(map(clean_text, changed[:5]))}"
                      f"{', …' if len(changed) > 5 else ''}): a deployment runs from a clean checkout; commit them "
                      "through review, or `git stash`/`git restore` them", "tracked files modified or staged")
    if inside:
        raise Refused(f"{len(inside)} untracked file(s) in directories Git tracks ({', '.join(map(clean_text, inside[:5]))}"
                      f"{', …' if len(inside) > 5 else ''}): they would be deployed with it; remove them, move them out "
                      "or ignore them", "untracked files in tracked directories")
    if foreign:
        notes.append(f"untracked top-level entries Git knows nothing of, not deployed: "
                     f"{', '.join(map(clean_text, foreign[:5]))}{', …' if len(foreign) > 5 else ''}")


# 3. The stamp
def read_stamp(stamps: Path, head: str, tree: str) -> tuple[dict | None, str]:
    """(fields, why not valid): (None, reason) when it is missing or for another tree; unreadable is a refusal."""
    path = stamps / f"{head}.ok"
    if not os.path.lexists(path):
        return None, f"{head[:12]} has no merge-gate stamp ({path})"
    if not path.is_file() or path.is_symlink():
        raise Refused(f"the stamp {path} is not a regular file: it cannot be trusted")
    fields: dict[str, list[str]] = {}
    for line in read_small(path, "the stamp").splitlines():
        key, sep, value = line.partition("=")
        if sep:
            fields.setdefault(key, []).append(value)
    trees = set(fields.get("tree", []))
    if trees != {tree}:
        return None, (f"the stamp {path} is for another tree than {head[:12]}'s" if trees
                      else f"the stamp {path} holds no tree= line")
    if fields.get("sha", [head]) != [head]:
        return None, f"the stamp {path} names another commit (sha=)"
    return {k: v[0] for k, v in fields.items()}, ""


# 4. The integration lock and the record of integrations
def lock_lines(proc: Path = Path("/proc")) -> list[str]:
    """The kernel's list of held locks; without /proc/locks (a sandbox that shows processes only), the same lines from
    the open files of the processes this account can read (the lead's integration is its own). Unreadable: refused."""
    try:
        return (proc / "locks").read_text().splitlines()
    except FileNotFoundError:
        pass
    except OSError as error:
        raise Refused(f"the kernel's list of locks cannot be read ({error.strerror}): whether an integration is "
                      "running cannot be established") from None
    try:
        (proc / "self/fdinfo").stat()
        lines = []
        for info in proc.glob("[0-9]*/fdinfo/*"):
            try:
                lines += [l.removeprefix("lock:") for l in info.read_text().splitlines() if l.startswith("lock:")]
            except OSError:  # another account's, or closed meanwhile
                continue
        return lines
    except OSError:
        raise Refused("neither /proc/locks nor this process's own fdinfo can be read: whether an integration is "
                      "running cannot be established") from None


def flock_holder(path: Path, proc: Path = Path("/proc")) -> int | None:
    """The process holding a flock on `path`, read from the kernel's list, never by taking the lock: a look never
    makes a starting integration fail."""
    try:
        inode = os.stat(path).st_ino  # through a link, too
    except FileNotFoundError:
        return None
    except OSError as error:
        raise Refused(f"the integration lock {path} cannot be examined ({error.strerror})") from None
    for line in lock_lines(proc):
        fields = line.split()
        if len(fields) < 6 or fields[1] != "FLOCK":  # "->" marks a waiter, not a holder
            continue
        try:
            # by inode alone: the device numbers /proc/locks shows differ from stat's on btrfs and other file
            # systems; a lock on another file with the same inode can only refuse
            if int(fields[5].rsplit(":", 1)[1]) == inode:
                return int(fields[4])
        except (IndexError, ValueError):
            continue
    return None


def check_lock(lock: Path) -> None:
    holder = flock_holder(lock)
    if holder is not None:
        raise Refused(f"an integration is running: process {holder} holds {lock}; main does not hold its candidate "
                      "yet. Wait for lead-integrate.sh's result line, then deploy")


def process_alive(pid: str, since: int, proc: Path = Path("/proc")) -> bool | None:
    """Is the recorded process still the one that wrote the line? None when it cannot be told: no pid, or a /proc
    that shows processes only (no /proc/stat with the boot time, as in the merge gate's sandbox), so a process that
    exists cannot be told from another one that reused its pid."""
    if not pid.isdigit():
        return None
    try:
        stat = (proc / pid / "stat").read_text()
    except (FileNotFoundError, ProcessLookupError):
        return False
    except OSError:
        return None
    try:
        btime = next(int(line.split()[1]) for line in (proc / "stat").read_text().splitlines()
                     if line.startswith("btime "))
    except (OSError, StopIteration, ValueError, IndexError):
        return None
    try:
        started = btime + int(stat.rsplit(")", 1)[1].split()[19]) / os.sysconf("SC_CLK_TCK")
    except (IndexError, ValueError):
        return None
    return started <= since + 5  # a process started after the line is another one with a reused pid


def record_lines(records: Path):
    """The record's lines, read one at a time (no cap on the file); a line longer than MAX_LINE, or the last one
    without its newline, is given as b"" (malformed)."""
    if records.is_symlink():
        raise Refused(f"the record of integrations {records} is a symbolic link: it is not read")
    try:
        handle = open(records, "rb")
    except OSError as error:
        raise Refused(f"the record of integrations {records} cannot be read ({error.strerror})") from None
    with handle:
        while True:
            try:
                line = handle.readline(MAX_LINE + 1)
            except OSError as error:
                raise Refused(f"the record of integrations {records} cannot be read ({error.strerror})") from None
            if not line:
                return
            if not line.endswith(b"\n"):
                while len(line) > MAX_LINE and not line.endswith(b"\n"):  # the rest of an overlong line
                    line = handle.readline(MAX_LINE + 1)
                    if not line:
                        break
                yield b""
                continue
            yield line[:-1]


def check_integration(records: Path) -> str:
    """The latest integration's ref, when it ended integrated; anything else is a refusal."""
    if not os.path.lexists(records):
        raise Refused(f"no record of integrations ({records}): the outcome of the latest integration cannot be "
                      "established; " + FIX_INTEGRATION)
    rows: list[list[str] | None] = []
    for raw in record_lines(records):
        try:
            f = raw.decode("utf-8", "strict").split("\t")
        except UnicodeDecodeError:  # a malformed line like any other: superseded when an integration follows it
            rows.append(None)
            continue
        rows.append(f if len(f) == 9 and f[0].isdigit() and f[1].startswith("/") else None)
    latest = max((i for i, f in enumerate(rows) if f and f[2] == "running" and f[3] == "candidate"), default=None)
    if latest is None:
        raise Refused(f"the record {records} holds no integration: its outcome cannot be established; "
                      + FIX_INTEGRATION)
    bad = [i + 1 for i, f in enumerate(rows) if f is None and i > latest]
    if bad:
        raise Refused(f"the record {records} has a malformed line after the latest integration (line {bad[0]}): it "
                      "cannot be told what it says; " + FIX_INTEGRATION)
    when, path, _, _, ref, _, _, wp, pid = rows[latest]
    shown = clean_text(ref) + (f" (#{clean_text(wp)})" if wp != "-" else "")
    outcome = None
    for f in rows[latest + 1:]:
        if f[1] != path:
            continue
        if f[2] in ("running", "prepared"):
            break
        if f[2] == "integrated" or f[2] == "interrupted" or f[2].startswith("failed:"):
            outcome = f[2]
            break
    if outcome == "integrated":
        return ref
    if outcome is not None:
        raise Refused(f"the latest integration, of {shown}, ended {clean_text(outcome)}: main does not hold {shown}; "
                      + FIX_INTEGRATION)
    alive = process_alive(pid, int(when))
    if alive:
        raise Refused(f"an integration of {shown} is still running (pid {clean_text(pid)}): main does not hold it yet; "
                      "wait for its result line, then deploy")
    if alive is None:
        raise Refused(f"the latest integration, of {shown}, is recorded running, and whether its process "
                      f"{clean_text(pid)} still runs cannot be established (no pid, or no start time to tell it from "
                      "a reused pid): main does not hold it; " + FIX_INTEGRATION)
    raise Refused(f"the latest integration, of {shown}, ended without a result (its process {clean_text(pid)} is "
                  f"gone): main does not hold {shown}; " + FIX_INTEGRATION)


# 5. What the deployment is expected to contain
def check_expect(repo: Path, head: str, stamp: dict | None, words: list[str]) -> None:
    for word in words:
        if not TOKEN.fullmatch(word):
            raise Refused(f"DEPLOY_EXPECT word {clean_text(word, 60)!r} is not a ref or a commit (letters, digits, "
                          "._/+-, not starting with -)", "DEPLOY_EXPECT holds a word that is not a ref or a commit")
        commit = commit_of(repo, word)
        if commit and is_ancestor(repo, commit, head):
            continue
        if commit is None and stamp:  # only a name this clone no longer resolves (a branch deleted after its merge)
            ref, source = stamp.get("ref", ""), stamp.get("source", "")
            names = {ref, ref.removeprefix("refs/heads/")} - {""}
            if word in names or word.removeprefix("refs/heads/") in names:
                continue
            if re.fullmatch(r"[0-9a-fA-F]{7,40}", word) and source.lower().startswith(word.lower()):
                continue
        why = ("does not resolve" if commit is None else f"resolves to {commit[:12]}, which HEAD does not contain "
               "(a ref of that name moved on after it was integrated, for instance)")
        raise Refused(f"DEPLOY_EXPECT {word} {why}, and it is not the ref or source of HEAD's stamp: {head[:12]} is "
                      "not the revision that holds it; check out the integrated main, or correct DEPLOY_EXPECT",
                      f"a DEPLOY_EXPECT word is not in {head[:12]}")


# The sub-make marker: "<commit> <pid> <start>" of the Make process that checked
def make_ancestors() -> list[tuple[str, str]]:
    found, pid = [], os.getppid()
    for _ in range(64):
        try:
            stat = Path(f"/proc/{pid}/stat").read_text()
        except OSError:
            break
        head, _, rest = stat.rpartition(")")
        comm, fields = head.split("(", 1)[1], rest.split()
        if comm in MAKES:
            found.append((str(pid), fields[19]))
        pid = int(fields[1])
        if pid <= 1:
            break
    return found


def decide(a, info: dict, notes: list[str]) -> str:
    repo = Path(a.repo)
    if a.revision and not REVISION.fullmatch(a.revision):
        raise Refused("DEPLOY_REVISION is a commit of at least 12 hex digits (git rev-parse HEAD)",
                      "DEPLOY_REVISION is not a commit of at least 12 hex digits")
    if a.reviewed_in and not a.revision:
        raise Refused("DEPLOY_REVIEWED_IN is used only with DEPLOY_REVISION, the reviewed commit it names")
    if a.reviewed_in and not WORK_PACKAGE.fullmatch(a.reviewed_in):
        raise Refused("DEPLOY_REVIEWED_IN is the number of the work package that reviewed the revision",
                      "DEPLOY_REVIEWED_IN is not a work package number")
    top = Path(out(repo, "rev-parse", "--show-toplevel"))
    common = Path(out(repo, "rev-parse", "--path-format=absolute", "--git-common-dir"))
    stamps = common.parent / ".local" / "merge-gate"
    info["log"] = common.parent / ".local" / "deploy" / "preflight.log"
    head = commit_of(top, "HEAD")
    if head is None:
        raise Refused("HEAD is no commit: nothing to deploy")
    info["commit"] = head
    tree = out(top, "rev-parse", f"{head}^{{tree}}")
    check_clean(top, notes)
    origin = commit_of(top, "refs/remotes/origin/main")
    if origin is None:
        raise Refused("refs/remotes/origin/main does not exist here: what was pushed cannot be established; "
                      "git fetch origin")
    stamp, invalid = read_stamp(stamps, head, tree)
    if a.revision:
        if not head.startswith(a.revision.lower()):
            raise Refused(f"HEAD is {head[:12]}, not DEPLOY_REVISION {a.revision[:12]}: check out the pinned commit "
                          "(git switch --detach <commit>) or correct the pin")
        if stamp and (head == origin or is_ancestor(top, head, origin)):
            info["mode"] = "pinned"
        else:
            why = invalid or f"{head[:12]} is not in origin/main"
            if not a.reviewed_in:
                raise Refused(f"DEPLOY_REVISION {head[:12]}: {why}; a reviewed candidate before its merge deploys only "
                              "with DEPLOY_REVIEWED_IN=<work package>")
            info["mode"] = f"reviewed-candidate #{a.reviewed_in}"
            notes.append(f"{head[:12]} did NOT pass the merge gate ({why}): deployed as the candidate reviewed in "
                         f"#{a.reviewed_in}")
            stamp = None
    else:
        info["mode"] = "main"
        branch = git(top, "symbolic-ref", "-q", "HEAD", ok=(0, 1)).stdout.decode().strip()
        if branch != "refs/heads/main":
            raise Refused(f"HEAD is {'detached' if not branch else clean_text(branch)}, not main: deploy main "
                          "(git switch main), or pin a revision on purpose with DEPLOY_REVISION=<commit>")
        if head != origin:
            relation = ("not pushed yet" if is_ancestor(top, origin, head)
                        else "behind it" if is_ancestor(top, head, origin) else "diverged from it")
            raise Refused(f"main {head[:12]} is not origin/main {origin[:12]} ({relation}): deploy what is merged and "
                          "pushed (git fetch, then git merge --ff-only origin/main), or pin it with DEPLOY_REVISION")
        if not stamp:
            raise Refused(f"{invalid}: main passed no merge gate here; integrate it with scripts/lead-integrate.sh")
        check_lock(stamps / ".integrate.lock")
        check_integration(stamps / "worktrees.tsv")
    check_expect(top, head, stamp, a.expect.split())
    info["stamp"] = stamp
    return head


def record(log: Path | None, info: dict, goals: str, outcome: str) -> bool:
    if log is None:
        return False
    line = "\t".join([time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), f"goals={clean_text(goals)}",
                      f"commit={info.get('commit', '-')}", f"mode={info.get('mode', '-')}",
                      f"expect={info.get('expect', '-')}", clean_text(outcome, 400)])
    try:
        log.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if log.is_symlink() or log.parent.is_symlink():
            raise OSError("a symbolic link")
        fd = os.open(log, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "a") as handle:
            handle.write(line + "\n")
        return True
    except OSError as error:
        print(f"deploy-preflight: NOTE {log} could not be written ({error})", file=sys.stderr)
        return False


def fallback_log(argv: list[str]) -> Path | None:
    """Before the stamps' .local is known (not a checkout, no git, a wrong call): the checkout's own .local/deploy."""
    repo = next((a.split("=", 1)[1] for a in argv if a.startswith("--repo=")), "")
    local = Path(repo) / ".local" if repo.startswith("/") else None
    return local / "deploy" / "preflight.log" if local and local.is_dir() and not local.is_symlink() else None


def main(argv: list[str]) -> int:
    parser = Parser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--repo", required=True)
    parser.add_argument("--goals", default="")
    parser.add_argument("--revision", default="")
    parser.add_argument("--reviewed-in", default="")
    parser.add_argument("--expect", default="")
    parser.add_argument("--checked", default="")
    info: dict = {}
    notes: list[str] = []
    goals = "-"
    try:
        a = parser.parse_args(argv)
        goals = a.goals or "-"
        a.revision, a.reviewed_in = a.revision.strip(), a.reviewed_in.strip()
        words = a.expect.split()
        info["expect"] = " ".join(words) if all(TOKEN.fullmatch(w) for w in words) else "(not a ref)"
        info["expect"] = info["expect"] or "-"
        makes = make_ancestors()
        if a.checked:  # a sub-make of a run that was checked, valid for that commit only
            parts = a.checked.split()
            head = commit_of(Path(a.repo), "HEAD")
            if len(parts) == 3 and head and parts[0] == head and tuple(parts[1:]) in makes[1:]:
                print(f"PASS {' '.join(parts)}")
                return 0
        head = decide(a, info, notes)
    except Exception as error:  # anything it did not foresee is a refusal too, never a pass
        refusal = error if isinstance(error, Refused) else Refused(
            f"unexpected {type(error).__name__} ({clean_text(str(error), 120)}): nothing can be established",
            f"unexpected {type(error).__name__}")
        for note in notes:
            print(f"deploy-preflight: NOTE {note}", file=sys.stderr)
        print(f"deploy-preflight: REFUSED: {refusal.message}", file=sys.stderr)
        record(info.get("log") or fallback_log(argv), info, goals, f"refused: {refusal.log}")
        print("REFUSED")
        return 1
    for note in notes:
        print(f"deploy-preflight: NOTE {note}", file=sys.stderr)
    if not record(info.get("log"), info, goals, "allowed"):
        print("deploy-preflight: REFUSED: the decision could not be recorded (see the note above)", file=sys.stderr)
        print("REFUSED")
        return 1
    stamp = info.get("stamp")
    gated = (f"gated {stamp.get('date', '?')}, merged {clean_text(stamp.get('ref', '?'))}" if stamp
             else "NOT gated")
    unseen = ("; an integration that died before it was recorded is seen only by DEPLOY_EXPECT"
              if info["mode"] == "main" and info.get("expect", "-") == "-" else "")
    print(f"deploy-preflight: ok {head[:12]} ({info['mode']}; {gated}){unseen}", file=sys.stderr)
    print(f"PASS {head} {' '.join(makes[0]) if makes else ''}".rstrip())
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
