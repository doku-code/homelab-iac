#!/usr/bin/env python3
"""Offline: scripts/lead-cleanup.sh, the lead's cleanup of its by-products (TASK-121; whole clones: #585).

Everything happens in temporary repositories and a fake workers' area under the run's scratch directory: the work
area, the worker's home, the gate root, the integration lock and the lead's repos directory are overridable roots;
`sudo` (it checks the scope prefix into the workers' slice, without running systemd-run, then runs the program
after `-u <worker> --` as this account with stdin from /dev/null, and logs what it was asked), `systemctl` and
`agent-worker.sh list|remove` are stubs. No real sudo, no scope, nothing under /srv, no unit is listed for real. A lock is held
for real (flock) on a file of the run.

The worktrees part (work package 590) works on synthetic repositories only: worktrees under .local/integrate and
outside it, records written as lead-integrate.sh writes them, real processes (sleep) holding a cwd or a file, a git
first on PATH whose `worktree remove` fails while a file exists. Not covered there: a process of the account that
cannot be read (a non-dumpable one: the check then keeps everything), which an unprivileged test cannot make; the
scan's own handling of a refused read, another error and a process that ends while it is read (#1088) is tested by
running its embedded Python with those faults injected for one real child (test_scan_process_ends_during_read).

Not covered: the other-filesystem guard (the device comparison and `find -xdev`, `du -x`, `rm --one-file-system`),
which needs a mount; and what the stub sudo hides: here the removals run as the test's own account, so the worker's
permissions bounding the damage, and real sudo's secure_path and environment reset, are not exercised. For the same
reason the ownership checks of the clones part (the clone's top directory and the .source record of the lead's, the
source repository's owner) always see one account: a record or directory planted by another account is not tested;
and agent-worker.sh remove's own refusal of a busy session is tested in tests/agent-worker.py, not here.
"""
from __future__ import annotations

import fcntl
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.append(str(ROOT / "tests/fixtures"))  # last: nothing there shadows another module
import scratch  # noqa: E402 - one temporary directory for the run, removed when it ends (TASK-112)

TMP = Path(os.path.realpath(scratch.install(Path(__file__).stem)))  # git records real paths
SCRIPT = ROOT / "scripts/lead-cleanup.sh"
WORKER = "claude-worker"

SUDO = """#!/bin/bash
# a stub: checks the shape the script must use and runs the program as this account. Outer call: agent-worker.sh's
# prefix into the workers' slice (systemd-run is not run, the stub only checks it); inner call, accepted only from
# there: -u <worker> -- <program>, the one logged
if [[ $2 == systemd-run ]]; then
  [[ $1 == -n && $3 == --quiet && $4 == --scope && $5 == --expand-environment=no && $6 == "--slice=$FAKE_SLICE" \\
     && $7 == -- && $8 == sudo ]] || { echo "fake sudo: unexpected scope $*" >&2; exit 94; }
  shift 7; FAKE_IN_SCOPE=1 exec "$@"
fi
[[ -n ${FAKE_IN_SCOPE:-} ]] || { echo "fake sudo: -u outside the workers' slice" >&2; exit 93; }
unset FAKE_IN_SCOPE
printf '%s\\0' "$@" >> "$FAKE_SUDO_LOG"; printf '\\0' >> "$FAKE_SUDO_LOG"
[[ $1 == -n && $2 == -u && $3 == "$FAKE_WORKER" && $4 == -- ]] || { echo "fake sudo: unexpected $*" >&2; exit 97; }
[[ -t 0 ]] && { echo "fake sudo: stdin is a terminal" >&2; exit 92; }
[[ $(readlink /proc/self/fd/0) == /dev/null ]] || { echo "fake sudo: stdin is not /dev/null" >&2; exit 92; }
[[ $PWD == / ]] || { echo "fake sudo: started in $PWD, not /" >&2; exit 96; }
shift 4
case $1 in find|du|rm|head|readlink) ;; env) [[ $2 == -i ]] || exit 95 ;; *) echo "fake sudo: program $1 not allowed" >&2; exit 98 ;; esac
exec "$@"
"""
SYSTEMCTL = """#!/bin/bash
# FAKE_LOCK_PROBE: called while the cleanup runs, the integration lock must be held (else an active unit refuses)
if [[ -n ${FAKE_LOCK_PROBE:-} ]] && flock -n "$FAKE_LOCK_PROBE" true; then
  echo "merge-gate-probe.service loaded active running the lock was free"; exit 0
fi
[[ -f $FAKE_UNITS ]] || exit 1
cat -- "$FAKE_UNITS"
"""
AGENT_WORKER = """#!/bin/bash
[[ -e /proc/self/fd/9 || -e /proc/self/fd/8 ]] && { echo "a lock descriptor reached the worker's side" >&2; exit 2; }
[[ $PWD == / ]] || { echo "agent-worker.sh: started in $PWD, not /" >&2; exit 2; }
if [[ -n ${FAKE_LOCK_PROBE:-} ]] && flock -n "$FAKE_LOCK_PROBE" true; then exit 2; fi
if [[ $1 == remove ]]; then  # the real one: the worker empties the clone, the lead removes the top directory
  [[ $# == 2 && $2 =~ ^[a-z0-9][a-z0-9._-]{0,62}$ ]] || exit 2
  printf '%s\\n' "$2" >> "$FAKE_REMOVE_LOG"
  [[ -z ${FAKE_REMOVE_FAIL:-} ]] || exit 1
  rm -rf -- "$AGENT_WORKER_ROOT/$2"; exit 0
fi
[[ $1 == list && -f $FAKE_SESSIONS ]] || exit 2
[[ $# == 1 && ! -t 0 && $(readlink /proc/self/fd/0) == /dev/null ]] || { echo "agent-worker.sh: stdin not /dev/null" >&2; exit 2; }
# FAKE_SESSIONS_THEN: from the second list on, another list (a session that starts between judgement and removal)
if [[ -n ${FAKE_SESSIONS_THEN:-} ]]; then
  echo x >> "$FAKE_SESSIONS_THEN.calls"
  (( $(wc -l < "$FAKE_SESSIONS_THEN.calls") > 1 )) && exec cat -- "$FAKE_SESSIONS_THEN"
fi
cat -- "$FAKE_SESSIONS"
"""


class World:
    """A lead's repository, a workers' area, a worker's home and the stubs, all under one directory."""

    def __init__(self, name: str, repo: str = "repo"):
        self.base = TMP / name
        self.base.mkdir()
        self.repo = self.base / repo   # under <base>/repos/ for the layout's integration directory (HOME is <base>)
        self.bin = self.base / "bin"
        self.bin.mkdir()
        for tool, text in (("sudo", SUDO), ("systemctl", SYSTEMCTL), ("agent-worker.sh", AGENT_WORKER)):
            (self.bin / tool).write_text(text)
            (self.bin / tool).chmod(0o755)
        self.area = self.base / "area"
        self.home = self.base / "home"
        self.gate = self.base / "gate"
        for d in (self.area, self.home / ".claude/jobs", self.gate):
            d.mkdir(parents=True)
        self.units = self.base / "units"
        self.units.write_text("")
        self.sessions = self.base / "sessions.json"
        self.sessions.write_text("[]")
        (self.base / "mountinfo.visible").write_text(MOUNTINFO_VISIBLE)
        self.sudo_log = self.base / "sudo.log"
        self.env = {
            "PATH": f"{self.bin}:{os.environ['PATH']}",
            "HOME": str(self.base),
            "TMPDIR": os.environ["TMPDIR"],
            "LANG": "C",
            "FAKE_SUDO_LOG": str(self.sudo_log),
            "FAKE_WORKER": WORKER,
            "FAKE_SLICE": "test-workers.slice",
            "AGENT_WORKER_SLICE": "test-workers.slice",
            "FAKE_UNITS": str(self.units),
            "FAKE_SESSIONS": str(self.sessions),
            "LEAD_CLEANUP_SYSTEMCTL": str(self.bin / "systemctl"),
            # a /proc that shows every process, wherever the tests run (#831: the gate's unit hides them);
            # test_process_scan_fails_closed reads the real one too
            "LEAD_WORKTREES_MOUNTINFO": str(self.base / "mountinfo.visible"),
            "LEAD_WORKTREES_PIDNS": INITIAL_PIDNS,
            "LEAD_CLEANUP_AGENT_WORKER": str(self.bin / "agent-worker.sh"),
            "LEAD_CLEANUP_WORKER_HOME": str(self.home),
            "AGENT_WORKER_ROOT": str(self.area),
            "AGENT_WORKER_USER": WORKER,
            "MERGE_GATE_ROOT": str(self.gate),
            "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
            "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid",
        }
        self.git("init", "-q", "-b", "main", str(self.repo), cwd=self.base)
        self.git("commit", "-q", "--allow-empty", "-m", "base")
        (self.repo / ".local/integrate").mkdir(parents=True)
        (self.repo / ".local/merge-gate").mkdir(parents=True)
        (self.repo / ".local/merge-gate/.integrate.lock").touch()  # lead-integrate.sh's (the cleanup opens it)

    def git(self, *args, cwd=None) -> str:
        return subprocess.run(["git", *args], cwd=cwd or self.repo, env=self.env, check=True, text=True,
                              capture_output=True).stdout.strip()

    def worktree(self, name: str, commit: bool = False, at: str = "main", own: str | None = "candidate") -> Path:
        path = self.repo / ".local/integrate" / name
        self.git("worktree", "add", "-q", "--detach", str(path), at)
        if commit:
            self.git("commit", "-q", "--allow-empty", "-m", f"work in {name}", cwd=path)
        if own:
            self.own(path, own)
        return path

    def own(self, path: Path, purpose: str = "candidate"):
        """Record a worktree as lead-integrate.sh does: a gate candidate whose run passed, or a prepared review one."""
        if purpose == "candidate":
            record(self, path, "running", pid=999999999)
            record(self, path, "integrated", purpose="-")
        else:
            record(self, path, "prepared", purpose="review")

    def run(self, *args, check_rc=None, env=None) -> subprocess.CompletedProcess:
        done = subprocess.run(["bash", str(SCRIPT), *args], cwd=self.repo, env=dict(self.env, **(env or {})), text=True,
                              capture_output=True)
        if check_rc is not None:
            assert done.returncode == check_rc, f"rc {done.returncode} != {check_rc}\n{done.stdout}\n{done.stderr}"
        return done

    def listing(self) -> list:
        """Every path under the world with its type and, for files, content: what a dry run must not change."""
        out = []
        for top, dirs, files in os.walk(self.base, followlinks=False):
            for n in sorted(dirs + files):
                p = Path(top) / n
                if p == self.sudo_log:
                    continue
                kind = "l" if p.is_symlink() else "d" if p.is_dir() else "f"
                out.append((str(p.relative_to(self.base)), kind, p.read_bytes() if kind == "f" else b""))
        return sorted(out)


def line_of(out: str, needle: str) -> str:
    rows = [line for line in out.splitlines() if needle in line]
    assert rows, f"no row with {needle!r} in\n{out}"
    return rows[0]


def records(w) -> list[list[str]]:
    """The worktrees' record, one list of fields per line."""
    path = w.repo / ".local/merge-gate/worktrees.tsv"
    return [line.split("\t") for line in path.read_text().splitlines()] if path.exists() else []


def record(w, path: Path, state: str, purpose="candidate", ref="-", base="-", commit="-", wp="-", pid="-", when=None):
    """A line as lead-integrate.sh writes it (time, path, state, purpose, ref, base, commit, work package, pid)."""
    when = int(time.time()) if when is None else when
    with open(w.repo / ".local/merge-gate/worktrees.tsv", "a") as handle:
        handle.write("\t".join(map(str, (when, path, state, purpose, ref, base, commit, wp, pid))) + "\n")


def age(w, path: Path, days: float):
    """Make a worktree's Git activity (its admin directory's index, HEAD, reflog) days old."""
    gitdir = Path(w.git("rev-parse", "--absolute-git-dir", cwd=path))
    then = time.time() - days * 86400
    for name in ("index", "HEAD", "logs/HEAD"):
        if (gitdir / name).exists():
            os.utime(gitdir / name, (then, then))


def row_of(out: str, path) -> str:
    """The table's row of one worktree (--verbose)."""
    return line_of(out, f"{path} ")


# The worktree scan's embedded Python, run as lead-worktrees.sh runs it, against a real child process: the harness binds
# `open` in the scan's globals (and patches os.readlink) so that, for that child only, the race happens on purpose. The
# child is this harness's own: it can be killed and reaped between the open and the read of its status, which is the
# real ESRCH (#1088), not an imitation of it. The ancestor modes show the child as root (its status rewritten: Uid 0,
# PPid an ancestor) with links that cannot be read, so the scan asks from_lead() about that ancestor: a second real
# child that ends while its status is read, one that ended before the scan, init (1) or the kernel (0, which has no
# /proc entry: it must end the walk before its status is read).
SCAN_HARNESS = r"""
import io, os, subprocess, sys
script, mode, path = sys.argv[1:4]
text = open(script).read()
marker = "python3 -I -c '\n# lead-worktrees process scan"
assert text.count(marker) == 1, "the scan's start"
start = text.index(marker) + len("python3 -I -c '")
end = text.index("\n' \"${lw_unreadable_ok[@]}\"", start)
code = text[start:end].replace("'\"'\"'", "'")
child = subprocess.Popen(["sleep", "60"], cwd=path if mode == "fd-ended" else None)
status = f"/proc/{child.pid}/status".encode()
cwd = f"/proc/{child.pid}/cwd".encode()
fds = f"/proc/{child.pid}/fd/".encode()
real_open, real_readlink = open, os.readlink
ancestor = None
if mode in ("ancestor-ended-during-read", "ancestor-gone"):
    ancestor = subprocess.Popen(["sleep", "60"])
    if mode == "ancestor-gone":
        ancestor.kill()
        ancestor.wait()
parent = {"root-from-init": b"1", "root-from-kernel": b"0"}.get(mode) or (str(ancestor.pid).encode() if ancestor else None)
seen = {"child status": 0, "fd": 0, "ancestor killed": False}

def as_root(handle):  # the child's status as a root process's, with the chosen parent
    lines = []
    for line in handle.read().splitlines(keepends=True):
        if line.startswith(b"Uid:"):
            line = b"Uid:\t0\t0\t0\t0\n"
        elif line.startswith(b"PPid:"):
            line = b"PPid:\t" + parent + b"\n"
        lines.append(line)
    handle.close()
    return io.BytesIO(b"".join(lines))

def fake_open(name, *args, **kwargs):
    if name == status and parent is not None:
        seen["child status"] += 1
        return as_root(real_open(name, *args, **kwargs))
    if ancestor and mode == "ancestor-ended-during-read" and name == f"/proc/{ancestor.pid}/status".encode() \
            and seen["child status"] and not seen["ancestor killed"]:
        handle = real_open(name, *args, **kwargs)
        ancestor.kill()
        ancestor.wait()  # reaped while from_lead() reads it: ESRCH
        seen["ancestor killed"] = True
        return handle
    if name == status and mode == "ended-during-read":
        handle = real_open(name, *args, **kwargs)
        child.kill()
        child.wait()  # reaped: the open file now reads ESRCH
        return handle
    if name == status and mode == "status-denied":
        raise PermissionError(13, "Permission denied", name)
    if name == status and mode == "status-error":
        raise OSError(5, "Input/output error", name)
    return real_open(name, *args, **kwargs)

def fake_readlink(name, *args, **kwargs):
    if name == cwd and mode == "links-ended":
        raise ProcessLookupError(3, "No such process", name)
    if name == cwd and (mode == "links-denied" or parent is not None):
        raise PermissionError(13, "Permission denied", name)
    if name.startswith(fds) and mode == "fd-denied":  # every time: the scan asks a refused process again
        seen["fd"] += 1
        raise PermissionError(13, "Permission denied", name)
    if name.startswith(fds) and mode == "fd-ended" and not seen["fd"]:  # the first fd link only
        seen["fd"] += 1
        raise ProcessLookupError(3, "No such process", name)
    return real_readlink(name, *args, **kwargs)

os.readlink = fake_readlink
# The account as /proc shows it: under fakeroot getuid() says 0 while the child's status holds the real uid (as root in
# CI both are 0), and the scan compares the two.
real_uid = int(next(l for l in real_open("/proc/self/status") if l.startswith("Uid:")).split()[1])
os.getuid = lambda: real_uid
sys.stdin = io.TextIOWrapper(io.BytesIO(path.encode() + b"\0"))
sys.argv = ["-c", "ssh-agent", "fusermount3"]
print("child", child.pid, real_uid, flush=True)
try:
    exec(compile(code, "lead-worktrees process scan", "exec"), {"__name__": "__main__", "open": fake_open})
finally:
    for started in (child, ancestor):
        if started and started.poll() is None:
            started.kill()
            started.wait()
assert mode != "ancestor-ended-during-read" or seen["ancestor killed"], "the ancestor ended while it was read"
assert mode not in ("fd-denied", "fd-ended") or seen["fd"], "a fault on an fd link"
"""


def scan_with(mode: str) -> tuple[int, list[str]]:
    """The scan's lines for a path of this run's own (no other account reaches it), with the child in `mode`."""
    global SCAN_UID
    path = TMP / "scan-target"
    path.mkdir(mode=0o700, exist_ok=True)
    done = subprocess.run([sys.executable, "-I", "-c", SCAN_HARNESS, str(ROOT / "scripts/lead-worktrees.sh"), mode, str(path)],
                          capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, (mode, done.stdout, done.stderr)
    lines = done.stdout.splitlines()
    assert lines[0].startswith("child "), lines
    SCAN_UID = int(lines[0].split()[2])
    return int(lines[0].split()[1]), lines[1:]


SCAN_UID = -1  # the account the last scan ran as, as /proc shows it


def test_scan_process_ends_during_read():
    """#1088: a process that ends between the open and the read of its /proc/<pid>/status (ESRCH, ProcessLookupError)
    has ended, as one whose entry is gone; a refused read or any other error still makes the check incomplete; an
    ancestor that ends while it is read leaves the question open, never "not the lead's"."""
    def about(child, lines):
        return [line for line in lines if line.split()[2:3] == [str(child)]]

    child, lines = scan_with("none")
    assert lines[-1] == "complete" and not about(child, lines), lines  # the control: a readable sleep, nothing said
    child, lines = scan_with("ended-during-read")
    assert lines[-1] == "complete" and not about(child, lines), ("ended during the read: not incomplete", lines)
    assert not Path(f"/proc/{child}").exists(), "the child really ended between the open and the read"
    child, lines = scan_with("status-denied")
    assert about(child, lines) == [f"incomplete all {child} PermissionError"], lines
    child, lines = scan_with("status-error")
    assert about(child, lines) == [f"incomplete all {child} OSError"], lines
    child, lines = scan_with("links-ended")
    assert lines[-1] == "complete" and not about(child, lines), ("ESRCH on its links: ended", lines)
    child, lines = scan_with("links-denied")
    assert about(child, lines) == [f"incomplete all {child} sleep"], ("a refused link read: incomplete", lines)
    # on one fd link (comment 4268): a refused read still makes it incomplete; ESRCH keeps the links already read
    child, lines = scan_with("fd-denied")
    assert about(child, lines) == [f"incomplete all {child} sleep"], ("a refused fd link: incomplete", lines)
    child, lines = scan_with("fd-ended")
    assert about(child, lines) == [f"busy 0 {child} cwd"], ("ESRCH on an fd link: the cwd read before it stays", lines)
    # a root process that cannot be read, whose ancestor ends while from_lead() reads it, or had ended already: it may
    # come from the lead's account, so the check is incomplete; one whose parent is init is not the lead's (as root, in
    # CI, every root process is the lead's own account: incomplete too); nor is one whose parent is the kernel
    for mode in ("ancestor-ended-during-read", "ancestor-gone"):
        child, lines = scan_with(mode)
        assert about(child, lines) == [f"incomplete all {child} sleep"], (mode, lines)
    for mode in ("root-from-init", "root-from-kernel"):
        child, lines = scan_with(mode)
        assert about(child, lines) == ([f"incomplete all {child} sleep"] if SCAN_UID == 0 else []), (mode, lines)


def test_worktrees_and_branches():
    w = World("part1")
    merged = w.worktree("merged")
    unmerged = w.worktree("unmerged", commit=True, own="review")
    named = w.worktree("named", commit=True)
    dirty = w.worktree("dirty")
    (dirty / "notes.txt").write_text("not committed")
    locked = w.worktree("locked")
    w.git("worktree", "lock", str(locked))
    gone = w.worktree("gone")
    shutil.rmtree(gone)
    # a worktree outside .local/integrate whose directory is gone too: reported, its registration stays
    gone_elsewhere = w.base / "gone-elsewhere"
    w.git("worktree", "add", "-q", "--detach", str(gone_elsewhere), "main")
    shutil.rmtree(gone_elsewhere)
    target = w.base / "venv-target"
    target.mkdir()
    (target / "keep.txt").write_text("the link's target stays")
    venv = w.worktree("venv")
    (venv / ".venv").symlink_to(target)
    odd = w.worktree("-dash\nnewline", own=None)  # a path the record refuses: never owned, so never removed alone
    # an ignored entry outside the caches keeps it: `git worktree remove` without --force would delete ignored files
    (w.repo / ".git/info/exclude").write_text("build/\n__pycache__/\n")
    ignored = w.worktree("ignored")
    (ignored / "build").mkdir()
    (ignored / "build/out").write_text("an ignored build product")
    # worktrees on branches outside the candidate prefixes: the branch goes with -d when merged, never otherwise
    w.git("branch", "task/merged-here")
    on_merged = w.repo / ".local/integrate/on-merged"
    w.git("worktree", "add", "-q", str(on_merged), "task/merged-here")
    w.own(on_merged)
    w.git("branch", "task/open-here")
    on_open = w.repo / ".local/integrate/on-open"
    w.git("worktree", "add", "-q", str(on_open), "task/open-here")
    w.own(on_open, "review")
    w.git("commit", "-q", "--allow-empty", "-m", "not merged", cwd=on_open)
    # a HEAD git cannot read: the commit's object is gone ("Not a valid commit name")
    lost = w.worktree("lost", commit=True)
    sha = w.git("rev-parse", "HEAD", cwd=lost)
    os.remove(w.repo / ".git/objects" / sha[:2] / sha[2:])
    # branches: merged and free, merged but checked out elsewhere, not merged
    w.git("branch", "cand/done")
    w.git("branch", "cand/held")
    w.git("worktree", "add", "-q", str(w.base / "elsewhere"), "cand/held")
    (w.base / "elsewhere/draft.txt").write_text("the lead's draft: keeps it, and so its branch")
    w.git("branch", "cand/open", w.git("rev-parse", "HEAD", cwd=unmerged))
    w.git("branch", "task/other")  # not a candidate prefix: never listed
    # a tag of the same name makes a branch name ambiguous (git's short form is then heads/cand/...)
    w.git("branch", "cand/amb")
    w.git("tag", "cand/amb")
    w.git("tag", "cand/held")

    before = w.listing()
    refs = w.git("for-each-ref")
    dry = w.run("--verbose", "--name", "on-open", check_rc=0)
    assert w.listing() == before, "the dry run changed files"
    assert w.git("for-each-ref") == refs, "the dry run changed refs"
    out = dry.stdout
    assert "would remove" in row_of(out, merged)
    # its commit is on cand/open: preserved by that ref, and kept for the retention delay
    assert "retention" in row_of(out, unmerged) and "kept-by-ref refs/heads/cand/open" in row_of(out, unmerged), row_of(out, unmerged)
    assert "untracked entries (1)" in row_of(out, dirty)
    assert "locked" in row_of(out, locked)
    assert "would remove the registration" in row_of(out, gone)
    assert "reported (only in the integration directory" in row_of(out, gone_elsewhere)
    assert "would remove" in row_of(out, venv)
    assert "unclassified" in line_of(out, "/integrate/-dash?newline ") and "no record" in line_of(out, "/integrate/-dash?newline ")
    assert "ignored entries outside the caches (1: build/)" in row_of(out, ignored)
    assert "would remove" in row_of(out, on_merged)
    # its commit is on its branch: kept-by-ref, the retention delay waived by --name
    assert "kept-by-ref refs/heads/task/open-here" in row_of(out, on_open) and "would remove" in row_of(out, on_open)
    assert "HEAD unreadable" in row_of(out, lost) or "status unreadable" in row_of(out, lost), row_of(out, lost)
    assert "branch task/merged-here" not in out and "branch task/open-here" not in out, "not a candidate prefix, not named"
    assert "deletable (-d): --delete-branches --name cand/done" in line_of(out, "branch cand/done ")
    assert "deletable (-d)" in line_of(out, "branch cand/amb ")
    assert "kept: checked out in" in line_of(out, "branch cand/held ")
    assert "kept: not contained in main" in line_of(out, "branch cand/open ")
    assert "branch task/other" not in out
    assert "dry run: nothing changed" in out
    assert re.search(r"free space on \S+: before [0-9.]+[KMGTP]?B, after [0-9.]+[KMGTP]?B", out), out
    # the default output: the summary, no per-worktree rows
    plain = w.run(check_rc=0).stdout
    assert str(merged) not in plain and re.search(r"releasable +3 ", plain), plain  # merged, venv, on-merged
    assert re.search(r"unclassified +1 ", plain) and "none deleted by this run; deletable 2" in plain, plain
    assert "not examined by design: .local/pbs .local/recovery" in plain and "*.tfstate*" in plain, plain
    assert re.search(r"kept .*retention 2", plain), plain  # on-open and unmerged wait out the delay without --name

    applied = w.run("--apply", "--verbose", "--name", "on-open", check_rc=0)
    out = applied.stdout
    for gone_path in (merged, venv, on_merged, on_open):
        assert not gone_path.exists(), f"{gone_path} still there\n{out}"
    for kept in (unmerged, named, dirty, locked, lost, ignored, odd):
        assert kept.exists(), f"{kept} removed\n{out}"
    assert (ignored / "build/out").exists()
    assert (dirty / "notes.txt").exists()
    assert (target / "keep.txt").read_text() == "the link's target stays"
    listed = w.git("worktree", "list", "--porcelain")
    assert "/integrate/gone" not in listed, "the gone directory's registration was not reconciled"
    assert str(gone_elsewhere) in listed, "a missing worktree outside .local/integrate lost its registration"
    branches = w.git("branch", "--format=%(refname:lstrip=2)").split("\n")
    for b in ("cand/done", "cand/amb", "cand/held", "cand/open", "task/other", "main", "task/merged-here", "task/open-here"):
        assert b in branches, f"{b}: the worktrees' run deleted a branch\n{branches}"
    assert not w.sudo_log.exists(), "part 1 used sudo"
    # each removal recorded; the odd name (a newline) cannot be: said, not recorded
    states = {(r[1], r[2]) for r in records(w)}
    assert (str(merged), "released") in states and (str(gone), "gone") in states, states
    assert not any("newline" in r[1] for r in records(w))

    # a named worktree that is dirty, or not merged and kept by no ref, or not found: refused, exit 1. --name waives the
    # retention delay only, never a check.
    refused = w.run("--apply", "--verbose", "--name", "dirty", "--name", "named", "--name", "nothing-of-that-name",
                    "--name", str(w.base), check_rc=1)
    assert "REFUSED (named): untracked entries (1)" in row_of(refused.stdout, dirty), row_of(refused.stdout, dirty)
    assert "REFUSED (named): not integrated" in row_of(refused.stdout, named), row_of(refused.stdout, named)
    assert "REFUSED" in line_of(refused.stdout, "nothing-of-that-name")
    assert any(line.startswith(f"{w.base} ") and "REFUSED" in line for line in refused.stdout.splitlines()), refused.stdout
    assert dirty.exists() and named.exists()
    # a named branch that is not merged: -d only, refused
    w.run("--name", "cand/open", check_rc=1)
    w.run("--apply", "--name", "cand/open", check_rc=1)
    assert "cand/open" in w.git("branch", "--format=%(refname:lstrip=2)")

    # Branches are deleted only by a --delete-branches run, only the named ones, -d, merged, checked out nowhere; that run
    # removes no worktree and writes no record. A branch named in an ordinary run is refused.
    w.git("branch", "cand/later")
    refused = w.run("--apply", "--name", "cand/later", check_rc=1).stdout
    assert "a branch is deleted only by a --delete-branches run" in refused and "cand/later" in w.git("branch"), refused
    assert w.run("--delete-branches").returncode == 2 and w.run("--delete-branches", "--count").returncode == 2
    keep_me = w.worktree("merged-again")  # releasable, but this run is about branches
    lines = records(w)
    dry = w.run("--delete-branches", "--name", "cand/done", "--name", "task/merged-here", "--verbose", check_rc=0).stdout
    assert "would delete (-d)" in line_of(dry, "branch cand/done ") and "would delete (-d)" in line_of(dry, "branch task/merged-here ")
    assert "deletable (-d)" in line_of(dry, "branch cand/amb "), "not named: not deleted"
    done = w.run("--apply", "--delete-branches", "--name", "cand/done", "--name", "cand/amb", "--name", "task/merged-here",
                 "--verbose", check_rc=0).stdout
    branches = w.git("branch", "--format=%(refname:lstrip=2)").split("\n")
    assert "cand/done" not in branches and "cand/amb" not in branches and "task/merged-here" not in branches, done
    assert "cand/amb" in w.git("tag") and "cand/later" in branches and "cand/held" in branches, branches
    assert keep_me.exists() and records(w) == lines, "a --delete-branches run removed or recorded a worktree"
    for name, why in (("cand/open", "not contained in main"), ("cand/held", "checked out in"), ("main", "main"),
                      ("merged-again", "takes branch names, not worktrees")):
        out = w.run("--apply", "--delete-branches", "--name", name, "--verbose", check_rc=1).stdout
        assert "REFUSED (named)" in out and why in out, out
    assert "cand/open" in w.git("branch") and keep_me.exists()


def test_caches_only():
    """The clones part's allowlist: ignored __pycache__ and .pytest_cache go with the worktree; an ignored .local/ by-
    product, a .terraform (backend state can live there) or an untracked cache keep it, named as the reason."""
    w = World("caches")
    (w.repo / ".git/info/exclude").write_text("__pycache__/\n.pytest_cache/\n.local/\n.terraform/\n")
    pyc = w.worktree("pyc")
    for d in ("scripts/__pycache__", "tests/__pycache__", ".pytest_cache"):
        (pyc / d).mkdir(parents=True)
        (pyc / d / "x").write_text("cache")
    local = w.worktree("local")
    (local / ".local/inventory").mkdir(parents=True)
    (local / ".local/inventory/hosts.yml").write_text("generated")
    terraform = w.worktree("terraform")
    (terraform / "stack/.terraform").mkdir(parents=True)
    (terraform / "stack/.terraform/terraform.tfstate").write_text("{}")
    out = w.run("--verbose", check_rc=0).stdout
    assert "would remove" in row_of(out, pyc) and "merged" in row_of(out, pyc), row_of(out, pyc)
    assert "ignored entries outside the caches (1: .local/)" in row_of(out, local)
    assert "ignored entries outside the caches (1: stack/" in row_of(out, terraform), row_of(out, terraform)
    w.run("--apply", check_rc=0)
    assert not pyc.exists() and local.exists() and (terraform / "stack/.terraform/terraform.tfstate").exists()


def test_integrated_otherwise():
    """Integrated or preserved without ancestry: a squash merge, a cherry-pick, a gate merge of commits in main (git's own
    merge reproduces it), and each commit kept by a ref; an evil merge (content no merge of its parents has) is not."""
    w = World("rules")

    def commit_file(cwd, name, text, message):
        (Path(cwd) / name).write_text(text)
        w.git("add", name, cwd=cwd)
        w.git("commit", "-q", "-m", message, cwd=cwd)
        return w.git("rev-parse", "HEAD", cwd=cwd)

    # squash: two commits in the worktree, one squashed commit with both changes on main
    squash = w.worktree("squash")
    commit_file(squash, "a.txt", "a\n", "a")
    commit_file(squash, "b.txt", "b\n", "b")
    w.git("merge", "-q", "--squash", w.git("rev-parse", "HEAD", cwd=squash))
    w.git("commit", "-q", "-m", "squashed a and b")
    # cherry-pick: the worktree's commit picked onto main
    picked = w.worktree("picked", at="main~1")  # on the base: the pick lands on another parent
    sha = commit_file(picked, "c.txt", "c\n", "c")
    w.git("cherry-pick", sha)
    # a gate merge of a worker commit now in main, on the old base
    w.git("branch", "worker/x", "main~2")
    w.git("checkout", "-q", "worker/x")
    commit_file(w.repo, "x.txt", "x\n", "x")
    w.git("checkout", "-q", "main")
    w.git("merge", "-q", "--no-ff", "-m", "merge x", "worker/x")
    gate = w.worktree("gate", at="main~3")
    w.git("merge", "-q", "--no-ff", "--no-edit", "-m", "merge: worker/x", "worker/x", cwd=gate)
    w.git("branch", "-D", "worker/x")
    # an evil merge: the same parents, one more file
    evil = w.worktree("evil", at="main~3")
    w.git("merge", "-q", "--no-ff", "--no-commit", w.git("rev-parse", "main^2"), cwd=evil)
    (evil / "evil.txt").write_text("only here\n")
    w.git("add", "evil.txt", cwd=evil)
    w.git("commit", "-q", "--no-edit", cwd=evil)
    # unmerged detached HEADs: one whose commit a branch keeps, one no ref keeps
    kept = w.worktree("kept", commit=True, own="review")
    w.git("branch", "review/kept", w.git("rev-parse", "HEAD", cwd=kept))
    orphan = w.worktree("orphan", commit=True)
    # a commit only a remote-tracking ref keeps: not preserved (the next fetch --prune ends it)
    remote = w.worktree("remote", commit=True, own="review")
    w.git("update-ref", "refs/remotes/origin/remote", w.git("rev-parse", "HEAD", cwd=remote))
    # whitespace counts: two commits in the worktree, one commit on main with the same change but one space less
    spaces = w.worktree("spaces", at="main")
    commit_file(spaces, "s1.txt", "x  y\n", "s1")
    commit_file(spaces, "s2.txt", "z\n", "s2")
    (w.repo / "s1.txt").write_text("x y\n")
    (w.repo / "s2.txt").write_text("z\n")
    w.git("add", "s1.txt", "s2.txt")
    w.git("commit", "-q", "-m", "s1 and s2, one space less")
    single = w.worktree("single", at="main~1")
    commit_file(single, "s3.txt", "p  q\n", "s3")
    (w.repo / "s3.txt").write_text("p q\n")
    w.git("add", "s3.txt")
    w.git("commit", "-q", "-m", "s3, one space less")
    objects = sorted(str(f) for f in (w.repo / ".git/objects").rglob("*"))
    out = w.run("--verbose", check_rc=0).stdout
    assert sorted(str(f) for f in (w.repo / ".git/objects").rglob("*")) == objects, "the dry run wrote objects"
    assert "not integrated: 1 commit(s)" in row_of(out, remote), row_of(out, remote)
    assert "not integrated: 2 commit(s)" in row_of(out, spaces), row_of(out, spaces)
    assert "not integrated: 1 commit(s)" in row_of(out, single), row_of(out, single)
    # #831: commits that are only patch-equivalent to main's are not main's own: kept until the lead names the worktree
    assert "patch-equivalent: 2 commit(s) not in main would become unreachable (their patches are in main): --name opts it in" \
        in row_of(out, squash) and "would remove" not in row_of(out, squash), row_of(out, squash)
    assert "patch-equivalent: 1 commit(s) not in main would become unreachable" in row_of(out, picked) \
        and "would remove" not in row_of(out, picked), out
    assert "gate-merge" in row_of(out, gate) and "would remove" in row_of(out, gate)
    assert "not integrated: 1 commit(s)" in row_of(out, evil), row_of(out, evil)
    assert "retention" in row_of(out, kept) and "kept-by-ref refs/heads/review/kept" in row_of(out, kept), row_of(out, kept)
    assert "not integrated: 1 commit(s)" in row_of(out, orphan), row_of(out, orphan)
    # a plain --apply (--days 0: no delay) keeps them; the others it may remove go
    plain = w.run("--apply", "--verbose", "--days", "0", check_rc=0)
    assert squash.exists() and picked.exists() and not gate.exists() and not kept.exists(), plain.stdout
    # named, the plan says how many commits become unreachable; --name orphan: refused, a name never waives a check
    planned = w.run("--verbose", "--name", "squash", "--name", "picked", check_rc=0).stdout
    assert "patch-equivalent (named: 2 commit(s) become unreachable)" in row_of(planned, squash) \
        and "would remove" in row_of(planned, squash), row_of(planned, squash)
    assert "patch-equivalent (named: 1 commit(s) become unreachable)" in row_of(planned, picked), row_of(planned, picked)
    done = w.run("--apply", "--verbose", "--days", "0", "--name", "orphan", "--name", "squash", "--name", "picked", check_rc=1)
    assert "REFUSED (named): not integrated" in row_of(done.stdout, orphan), row_of(done.stdout, orphan)
    for p in (squash, picked, gate, kept):
        assert not p.exists(), f"{p} kept\n{done.stdout}"
    assert evil.exists() and orphan.exists()
    assert w.git("rev-parse", "review/kept"), "the branch that kept the commit stays"


def test_superseded_candidates():
    """A gate candidate whose source only a ref keeps: released once a later candidate of the same work package, by the
    record, is in main; kept as superseded otherwise; unclassified without a record."""
    w = World("superseded")
    base = w.git("rev-parse", "main")
    w.git("checkout", "-q", "-b", "worker/wp-77", "main")
    w.git("commit", "-q", "--allow-empty", "-m", "first revision")
    w.git("checkout", "-q", "main")
    cand = w.worktree("cand-wp-77-1", own=None)
    w.git("merge", "-q", "--no-ff", "--no-edit", "-m", "merge: worker/wp-77", "worker/wp-77", cwd=cand)
    merge = w.git("rev-parse", "HEAD", cwd=cand)
    unrecorded = w.worktree("cand-old", own=None)
    w.git("merge", "-q", "--no-ff", "--no-edit", "-m", "merge: worker/wp-77", "worker/wp-77", cwd=unrecorded)
    old = int(time.time()) - 10 * 86400
    record(w, cand, "running", ref="worker/wp-77", base=base, wp=77, pid=1, when=old)
    record(w, cand, "failed: the main merge gate failed", purpose="-", commit=merge, when=old)
    age(w, cand, 10)
    out = w.run("--verbose", check_rc=0).stdout
    assert "superseded, preserved by refs/heads/worker/wp-77" in row_of(out, cand), row_of(out, cand)
    assert "unclassified" in row_of(out, unrecorded) and "no record" in row_of(out, unrecorded)
    # a second revision, integrated by a later gate run of the same work package
    w.git("checkout", "-q", "-b", "worker/wp-77-r2", base)
    w.git("commit", "-q", "--allow-empty", "-m", "second revision")
    w.git("checkout", "-q", "main")
    w.git("merge", "-q", "--no-ff", "-m", "merge: worker/wp-77-r2", "worker/wp-77-r2")
    later = w.repo / ".local/integrate/cand-wp-77-2"
    record(w, later, "running", ref="worker/wp-77-r2", base=base, wp=77, pid=2, when=old + 60)
    record(w, later, "integrated", purpose="-", commit=w.git("rev-parse", "main"), when=old + 120)
    record(w, later, "released", purpose="-", when=old + 121)
    out = w.run("--verbose", check_rc=0).stdout
    assert "kept-by-ref refs/heads/worker/wp-77" in row_of(out, cand) and "would remove" in row_of(out, cand), out
    assert "unclassified" in row_of(out, unrecorded)
    assert re.search(r"unclassified +1 ", w.run(check_rc=0).stdout)
    w.run("--apply", check_rc=0)
    assert not cand.exists() and unrecorded.exists()
    assert w.git("rev-parse", "worker/wp-77"), "the ref that keeps the first revision stays"


def test_in_use_and_operations():
    """A process with its cwd or an open file in a worktree, a merge or rebase in progress, a tracked modification:
    kept, each with its reason; nothing of them is touched."""
    w = World("busy")
    (w.repo / "f.txt").write_text("base\n")
    w.git("add", "f.txt")
    w.git("commit", "-q", "-m", "f")
    cwd_in = w.worktree("cwd-in")
    file_in = w.worktree("file-in")
    (w.repo / ".git/info/exclude").write_text("*.log\n")
    merging = w.worktree("merging")
    w.git("checkout", "-q", "-b", "side")
    (w.repo / "f.txt").write_text("side\n")
    w.git("commit", "-q", "-am", "side")
    w.git("checkout", "-q", "main")
    (merging / "f.txt").write_text("other\n")
    w.git("commit", "-q", "-am", "other", cwd=merging)
    w.git("branch", "-f", "keep-merging", "HEAD", cwd=merging)
    subprocess.run(["git", "merge", "-q", "side"], cwd=merging, env=w.env, capture_output=True)
    assert (Path(w.git("rev-parse", "--absolute-git-dir", cwd=merging)) / "MERGE_HEAD").exists()
    rebasing = w.worktree("rebasing")
    (Path(w.git("rev-parse", "--absolute-git-dir", cwd=rebasing)) / "rebase-merge").mkdir()
    modified = w.worktree("modified")
    (modified / "f.txt").write_text("changed\n")
    sleeper = subprocess.Popen(["sleep", "60"], cwd=cwd_in, start_new_session=True)
    holder = subprocess.Popen(["bash", "-c", f"exec 3<'{file_in}/f.txt'; exec sleep 60"], start_new_session=True)
    try:
        time.sleep(0.3)
        out = w.run("--apply", "--verbose", "--days", "0", check_rc=0).stdout
        assert "active" in row_of(out, cwd_in) and f"pid {sleeper.pid} (cwd)" in row_of(out, cwd_in), out
        assert "active" in row_of(out, file_in) and "(open file)" in row_of(out, file_in), out
        assert "operation in progress (MERGE_HEAD)" in row_of(out, merging)
        assert "operation in progress (rebase-merge)" in row_of(out, rebasing)
        assert "tracked modification (1)" in row_of(out, modified)
        for p in (cwd_in, file_in, merging, rebasing, modified):
            assert p.exists()
        assert re.search(r"active +2 ", out), out
    finally:
        for proc in (sleeper, holder):
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
    w.run("--apply", check_rc=0)
    assert not cwd_in.exists() and not file_in.exists(), "released once no process uses them"


def test_scope_and_paths():
    """Every registered worktree of the repository is examined, outside .local/integrate too, but only one below it with
    a record of lead-integrate.sh goes on its own: the others (by hand, Claude Code's .claude/worktrees, outside the
    checkout) are unclassified until the lead names them (a full path; a bare name only below .local/integrate). A path
    through a symbolic link, one in a protected area, and a name that is no registered worktree are never acted on."""
    w = World("scope")
    scratch = w.base / "scratch"
    scratch.mkdir()
    outside = scratch / "review-1"
    w.git("worktree", "add", "-q", "--detach", str(outside), "main")
    # a worktree whose registered path now runs through a symbolic link (its parent moved and linked back)
    moved = w.base / "moved"
    moved.mkdir()
    linked_parent = w.base / "linked"
    linked_parent.mkdir()
    via_link = linked_parent / "wt"
    w.git("worktree", "add", "-q", "--detach", str(via_link), "main")
    os.rename(via_link, moved / "wt")
    os.rmdir(linked_parent)
    linked_parent.symlink_to(moved)
    protected = w.repo / ".local/recovery/wt"
    w.git("worktree", "add", "-q", "--detach", str(protected), "main")
    claude = w.repo / ".claude/worktrees/session"
    w.git("worktree", "add", "-q", "--detach", str(claude), "main")
    by_hand = w.worktree("review-12", own=None)
    released = w.worktree("again")  # recorded, released, then made again by hand at the same path
    record(w, released, "released")
    out = w.run("--verbose", check_rc=0).stdout
    assert f"outside {scratch}" in row_of(out, outside) and "unclassified" in row_of(out, outside), row_of(out, outside)
    assert "--name <path> opts it in" in row_of(out, outside)
    assert "checkout" in row_of(out, claude) and "unclassified" in row_of(out, claude), row_of(out, claude)
    assert "no record of lead-integrate.sh (merged)" in row_of(out, by_hand) and "unclassified" in row_of(out, released)
    assert "path through a symbolic link" in row_of(out, via_link)
    assert "protected" in row_of(out, protected) and "not examined by design" in row_of(out, protected)
    w.run("--apply", check_rc=0)
    for p in (outside, claude, by_hand, released, moved / "wt", protected):
        assert p.exists(), f"{p} removed without a record or a name"
    # a bare name opts in below .local/integrate only: "review-1" names nothing there, and never the outside one
    w.run("--apply", "--name", "review-1", check_rc=1)
    assert outside.exists()
    done = w.run("--apply", "--verbose", "--name", str(outside), "--name", str(claude), "--name", "review-12", check_rc=0)
    assert not outside.exists() and not claude.exists() and not by_hand.exists(), done.stdout
    assert released.exists() and protected.exists()
    assert w.run("--apply", "--name", str(moved / "wt"), check_rc=1).returncode == 1, "a path git does not report"


def test_layout_integration_directory():
    """#831 (with #595): where the layout sets LEAD_WORKTREES_ROOT, the integration directory is
    $LEAD_WORKTREES_ROOT/<the checkout's path under ~/repos> (lw_integrate_root, the derivation lead-integrate.sh uses):
    a recorded worktree there goes on its own; one under the checkout's .local/integrate is then like any other, kept
    until named. A checkout outside ~/repos is refused while the variable is set."""
    w = World("layout", repo="repos/homelab-iac")
    root = w.base / "worktrees"
    w.env["LEAD_WORKTREES_ROOT"] = str(root)
    integrate = root / "homelab-iac"
    integrate.mkdir(parents=True)
    there = integrate / "cand-1"
    w.git("worktree", "add", "-q", "--detach", str(there), "main")
    w.own(there)
    old = w.worktree("cand-old")   # recorded too, but under .local/integrate: not the integration directory now
    out = w.run("--verbose", check_rc=0).stdout
    assert "integrate" in row_of(out, there) and "unclassified" in row_of(out, old), out
    w.run("--apply", check_rc=0)
    assert not there.exists() and old.exists(), "only the recorded worktree in the integration directory goes on its own"
    assert w.run("--apply", "--name", str(old), check_rc=0) and not old.exists(), "named, the old one goes too"
    elsewhere = World("layout-outside")
    elsewhere.env["LEAD_WORKTREES_ROOT"] = str(root)
    done = elsewhere.run()
    assert done.returncode != 0 and "LEAD_WORKTREES_ROOT is set but" in done.stdout + done.stderr, done


def test_record_trust():
    """#831: only a gate run's generation (opened by `running candidate`) has its commits trusted as the gate's own: a
    merge commit no merge of its parents reproduces counts as a gate merge only through such a record. A prepare's
    generation (an old failed prepare named its commit), a line that opens no generation (forged or stray), and
    malformed lines (counted) are not trusted. A forged pair of `running candidate` and `integrated` lines is not
    detectable: the record is the lead's file (0700 .local)."""
    w = World("trust")
    w.git("checkout", "-q", "-b", "side")
    (w.repo / "side.txt").write_text("side\n")
    w.git("add", "side.txt")
    w.git("commit", "-q", "-m", "side")
    w.git("checkout", "-q", "main")
    w.git("merge", "-q", "--no-ff", "-m", "merge side", "side")   # both parents of the merges below are in main
    w.git("branch", "-D", "side")

    def evil(name):
        """A worktree whose HEAD is a merge of main~1 and side with one more file: no merge of its parents makes it."""
        path = w.worktree(name, at="main~1", own=None)
        w.git("merge", "-q", "--no-ff", "--no-commit", "main^2", cwd=path)
        (path / f"{name}.txt").write_text("only here\n")
        w.git("add", f"{name}.txt", cwd=path)
        w.git("commit", "-q", "--no-edit", cwd=path)
        return path, w.git("rev-parse", "HEAD", cwd=path)

    gate, gate_sha = evil("gate")
    record(w, gate, "running", pid=999999999)
    record(w, gate, "integrated", purpose="-", commit=gate_sha)
    prepared, prepared_sha = evil("prepared")
    record(w, prepared, "prepared", purpose="candidate", commit=prepared_sha)
    record(w, prepared, "failed: prepare: interrupted", purpose="candidate", commit=prepared_sha)
    forged, forged_sha = evil("forged")
    record(w, forged, "integrated", purpose="-", commit=forged_sha)
    with open(w.repo / ".local/merge-gate/worktrees.tsv", "a") as handle:
        now = int(time.time())
        handle.write(f"{now}\t{forged}\tintegrated\t-\t-\t-\t{forged_sha}\t-\t-\textra\n")   # a tenth field
        handle.write(f"{now}\t{forged}\tmerged\tcandidate\t-\t-\t{forged_sha}\t-\t-\n")      # no such state
        handle.write(f"{now}\t{forged}\tintegrated\t-\t-\t-\tnot-a-commit\t-\t-\n")          # no commit
    # #831 round 3: a HEAD whose only orphan is such a merge, its content in main as one commit (a squash): rescued
    # by the squash rule, so its merge becomes unreachable: kept unless named, counted
    squashed, _ = evil("squashed")
    (w.repo / "squashed.txt").write_text("only here\n")
    w.git("add", "squashed.txt")
    w.git("commit", "-q", "-m", "squashed")
    out = w.run("--verbose", "--days", "0", check_rc=0).stdout
    assert "gate-merge" in row_of(out, gate) and "would remove" in row_of(out, gate), row_of(out, gate)
    assert "patch-equivalent: 1 commit(s) not in main would become unreachable" in row_of(out, squashed) \
        and "would remove" not in row_of(out, squashed), row_of(out, squashed)
    named = w.run("--verbose", "--days", "0", "--name", "squashed", check_rc=0).stdout
    assert "(named: 1 commit(s) become unreachable)" in row_of(named, squashed) and "would remove" in row_of(named, squashed), named
    assert "not integrated: 1 commit(s)" in row_of(out, prepared), row_of(out, prepared)
    assert "not integrated: 1 commit(s)" in row_of(out, forged), row_of(out, forged)
    assert "malformed lines 3" in out, out


def test_reflog_patch_equivalent():
    """#831: a worktree whose HEAD is in main but whose reflog alone keeps a commit patch-equivalent to one of main's
    is kept by a plain --apply and removed only when named."""
    w = World("reflog-equivalent")
    path = w.worktree("picked")
    (path / "r.txt").write_text("r\n")
    w.git("add", "r.txt", cwd=path)
    w.git("commit", "-q", "-m", "r", cwd=path)
    (w.repo / "u.txt").write_text("u\n")   # main moves first: the pick lands on another parent, a commit of its own
    w.git("add", "u.txt")
    w.git("commit", "-q", "-m", "u")
    w.git("cherry-pick", w.git("rev-parse", "HEAD", cwd=path))
    w.git("reset", "-q", "--hard", "main~2", cwd=path)   # main before both: HEAD in main, the commit in its reflog only
    out = w.run("--verbose", "--days", "0", check_rc=0).stdout
    assert "patch-equivalent: 1 commit(s) not in main would become unreachable" in row_of(out, path), row_of(out, path)
    w.run("--apply", "--days", "0", check_rc=0)
    assert path.exists(), "a plain --apply keeps it"
    done = w.run("--apply", "--verbose", "--days", "0", "--name", "picked", check_rc=0).stdout
    assert "merged (named: 1 commit(s) become unreachable)" in row_of(done, path) and not path.exists(), done
    # the same reflog in a registration whose directory is gone: kept unless named
    gone = w.worktree("gone", at="main~2")
    w.git("cherry-pick", w.git("rev-parse", "main"), cwd=gone)
    w.git("reset", "-q", "--hard", "main~2", cwd=gone)
    shutil.rmtree(gone)
    out = w.run("--verbose", "--days", "0", check_rc=0).stdout
    assert "registration without directory; patch-equivalent: 1 commit(s)" in row_of(out, gone), row_of(out, gone)
    w.run("--apply", "--days", "0", check_rc=0)
    assert str(gone) in w.git("worktree", "list"), "a plain --apply keeps its registration"
    done = w.run("--apply", "--verbose", "--days", "0", "--name", "gone", check_rc=0).stdout
    assert str(gone) not in w.git("worktree", "list"), done
    # such a commit made between the assessment and the removal (by a du that makes it): kept, recorded
    late = w.worktree("late", at="main~2")
    (w.bin / "du").write_text(f"""#!/bin/bash
for a in "$@"; do
  if [[ $a == {late} ]]; then git -C "$a" cherry-pick {w.git("rev-parse", "main")} >/dev/null; git -C "$a" reset -q --hard HEAD~1; fi
done
exec /usr/bin/du "$@"
""")
    (w.bin / "du").chmod(0o755)
    done = w.run("--apply", "--verbose", "--days", "0", check_rc=1).stdout
    (w.bin / "du").unlink()
    assert "reflog: 1 patch-equivalent commit(s), not named" in row_of(done, late) and late.exists(), done


def test_count_bound():
    """#831: the cycle's count stops once LEAD_CLEANUP_COUNT_SECONDS have passed, says so and exits 0 (no summary
    line); an unusable value is the default."""
    w = World("bound")
    w.worktree("one")
    w.worktree("two")
    w.env["LEAD_CLEANUP_COUNT_SECONDS"] = "0"
    out = w.run("--count", check_rc=0).stdout
    assert out.strip() == ("lead-cleanup: worktrees: not counted: over 0 s after 0 of 2 worktrees (make lead-cleanup "
                           "judges them all; nothing applied)"), out
    for value in ("x", "-1", "999999"):
        w.env["LEAD_CLEANUP_COUNT_SECONDS"] = value
        out = w.run("--count", check_rc=0).stdout
        assert out.startswith("lead-cleanup: worktrees: releasable 2,"), (value, out)


class GitRemoveFails:
    """A git first on PATH whose `worktree remove` fails while the file exists; every other call is the real git."""

    def __init__(self, w):
        real = shutil.which("git")
        self.flag = w.base / "remove-fails"
        (w.bin / "git").write_text(f"""#!/bin/bash
if [[ -e {self.flag} && " $* " == *" worktree remove "* ]]; then echo "fatal: simulated failure" >&2; exit 128; fi
exec {real} "$@"
""")
        (w.bin / "git").chmod(0o755)
        self.flag.touch()

    def stop(self):
        self.flag.unlink()


def test_records_failures_and_idempotence():
    """A running record of an interrupted run is reconciled; a record whose worktree is gone is closed; a removal that
    fails is recorded and reported at every run until one succeeds; a second run changes nothing."""
    w = World("records")
    a = w.worktree("a")
    b = w.worktree("b")
    stale = w.repo / ".local/integrate/stale"
    record(w, stale, "running", pid=999999999)
    record(w, a, "running", pid=999999999, when=int(time.time()) - 10 * 86400)
    age(w, a, 10)
    failing = GitRemoveFails(w)
    done = w.run("--apply", "--verbose", check_rc=1)
    assert "FAILED: git worktree remove: fatal: simulated failure" in row_of(done.stdout, b), done.stdout
    assert "failed removals 2" in done.stdout, done.stdout
    states = [(r[1], r[2]) for r in records(w)]
    assert (str(a), "interrupted") in states and (str(stale), "gone") in states, states
    assert any(p == str(b) and s.startswith("release-failed: git worktree remove") for p, s in states), states
    # reported again, also by a dry run and by the count
    again = w.run(check_rc=0).stdout
    assert "failed removals 2" in again and f"{b}: git worktree remove: fatal: simulated failure (recorded" in again, again
    assert "failed removals 2" in w.run("--count", check_rc=0).stdout
    failing.stop()
    w.run("--apply", check_rc=0)
    assert not a.exists() and not b.exists()
    clean = w.run(check_rc=0).stdout
    assert "failed removals 0" in clean and "would remove 0 worktree(s)" in clean, clean
    lines = records(w)
    second = w.run("--apply", check_rc=0).stdout
    assert "removed 0 worktree(s)" in second and records(w) == lines, "a second run changed something"


def test_two_cleanups_at_once():
    """The integration lock is held for the whole run: a second cleanup started meanwhile is refused, the first
    finishes alone."""
    w = World("twice")
    wt = w.worktree("one")
    (w.bin / "du").write_text("#!/bin/bash\nsleep 3\nexec /usr/bin/du \"$@\"\n")
    (w.bin / "du").chmod(0o755)
    first = subprocess.Popen(["bash", str(SCRIPT), "--apply"], cwd=w.repo, env=w.env, text=True,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    lock = w.repo / ".local/merge-gate/.integrate.lock"
    for _ in range(100):  # until the first run holds the lock
        with open(lock) as probe:
            try:
                fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
                fcntl.flock(probe, fcntl.LOCK_UN)
            except BlockingIOError:
                break
        time.sleep(0.05)
    second = w.run("--apply", check_rc=3)
    assert "is running" in second.stderr, second.stderr
    out, err = first.communicate(timeout=60)
    assert first.returncode == 0 and not wt.exists(), (out, err)


def test_count_and_json():
    """--count: one line, no lock taken, nothing written; a live integration's record: "not counted". --json: the
    dry run's plan alone on stdout."""
    w = World("count")
    merged = w.worktree("merged")
    w.worktree("unmerged", commit=True)
    with HeldLock(w.repo / ".local/merge-gate/.integrate.lock"):
        done = w.run("--count", check_rc=0)
    assert done.stdout.strip() == ("lead-cleanup: worktrees: releasable 1, kept with reason 1, unclassified 0, failed "
                                   "removals 0; active 0 (make lead-cleanup: the plan; nothing applied)"), done.stdout
    gate = subprocess.Popen(["bash", "-c", "exec -a lead-integrate.sh sleep 60"], start_new_session=True)
    try:
        record(w, w.repo / ".local/integrate/cand-x", "running", pid=gate.pid)
        time.sleep(0.2)
        assert w.run("--count", check_rc=0).stdout.strip() == "lead-cleanup: worktrees: integration running, not counted"
    finally:
        os.killpg(gate.pid, signal.SIGKILL)
        gate.wait()
    before = w.listing()
    plan = json.loads(w.run("--json", check_rc=0).stdout)
    assert w.listing() == before
    item = next(i for i in plan["worktrees"] if i["resource"] == str(merged))
    assert item["class"] == "releasable" and item["rule"] == "merged" and item["proposed_action"] == "would remove"
    assert {"registered", "path", "not-locked", "no-process", "clean", "merged", "retention"} <= set(item["checks_passed"])
    assert isinstance(item["size"], int) and plan["mode"] == "dry-run"
    # the cycle prints the count after its own report, keeping its exit status
    recipe = (ROOT / "Makefile").read_text().split("\nopenproject-cycle:\n", 1)[1].split("\n\n", 1)[0]
    assert "scripts/lead-cleanup.sh --count" in recipe and "exit $$rc" in recipe, recipe


def python_stub(w, action: str):
    """A python3 first on PATH that does ACTION (shell) for the worktrees' process scan, the real one otherwise."""
    real = shutil.which("python3")
    (w.bin / "python3").write_text(f"""#!/bin/bash
if [[ "$*" == *"lead-worktrees process scan"* ]]; then {action}; fi
exec {real} "$@"
""")
    (w.bin / "python3").chmod(0o755)


def test_process_scan_fails_closed():
    """A scanner that dies, is killed or prints no final line: nothing is free. A /proc that may hide processes (mounted
    with hidepid, as in the gate's unit, or another PID namespace): nothing is free, the reason named (#831). A process of
    the account that cannot be read (made non-dumpable, prctl): every worktree kept, named; one of the daemons that work
    from / (ssh-agent): not. That last case where the real /proc shows every process; where it hides them, the worktree
    is kept for that reason instead."""
    w = World("scan")
    wt = w.worktree("merged")
    hidden_info = w.base / "mountinfo.hidden"
    for options, shown in (("rw,hidepid=invisible,subset=pid", "hidepid=invisible"), ("rw,hidepid=2", "hidepid=2"),
                           ("rw,hidepid=ptraceable", "hidepid=ptraceable"), ("rw,hidepid=noaccess", "hidepid=noaccess")):
        hidden_info.write_text(MOUNTINFO_VISIBLE + MOUNTINFO_VISIBLE.replace(" - proc proc rw", f" - proc proc {options}"))
        done = w.run("--apply", "--verbose", check_rc=0, env={"LEAD_WORKTREES_MOUNTINFO": str(hidden_info)})
        assert f"process check incomplete: processes may be hidden: /proc is mounted with {shown}" in row_of(done.stdout, wt), done.stdout
        assert wt.exists() and "NOTE process visibility from LEAD_WORKTREES_MOUNTINFO" in done.stderr, done.stderr
    for text, reason in ((MOUNTINFO_VISIBLE.replace(" /proc ", " /mnt/proc "), "no proc file system on /proc"),
                         (MOUNTINFO_VISIBLE.replace(" - proc proc ", " - tmpfs tmpfs "), "no proc file system on /proc")):
        hidden_info.write_text(text)
        out = w.run("--apply", "--verbose", check_rc=0, env={"LEAD_WORKTREES_MOUNTINFO": str(hidden_info)}).stdout
        assert f"processes may be hidden: {reason}" in row_of(out, wt) and wt.exists(), out
    out = w.run("--apply", "--verbose", check_rc=0, env={"LEAD_WORKTREES_MOUNTINFO": str(w.base / "absent")}).stdout
    assert "processes may be hidden: the mount table is unreadable" in row_of(out, wt) and wt.exists(), out
    out = w.run("--apply", "--verbose", check_rc=0, env={"LEAD_WORKTREES_PIDNS": "pid:[4026532999]"}).stdout
    assert "processes may be hidden: not in the initial PID namespace (pid:[4026532999])" in row_of(out, wt), out
    assert wt.exists()
    hidden_info.write_text(MOUNTINFO_VISIBLE.replace(" - proc proc rw", " - proc proc rw,hidepid=off"))
    out = w.run("--verbose", check_rc=0, env={"LEAD_WORKTREES_MOUNTINFO": str(hidden_info)}).stdout
    assert "would remove" in row_of(out, wt), "hidepid=off shows every process"
    for action in ("exit 1", "kill -9 $$", "echo busy 9 1 cwd; exit 0"):
        python_stub(w, action)
        out = w.run("--apply", "--verbose", check_rc=0).stdout
        assert "process check incomplete: the process scan did not complete" in row_of(out, wt), (action, out)
        assert wt.exists()
    (w.bin / "python3").unlink()
    hidden = subprocess.Popen([sys.executable, "-c", NON_DUMPABLE, "worktree-editor"], cwd=wt, start_new_session=True,
                              stdout=subprocess.PIPE)
    agent = subprocess.Popen([sys.executable, "-c", NON_DUMPABLE, "ssh-agent"], cwd="/", start_new_session=True,
                             stdout=subprocess.PIPE)
    try:
        assert hidden.stdout.readline() and agent.stdout.readline(), "the helpers did not start"
        # the real /proc, as the check reads it (no override): what it finds decides which outcome is right
        real = {k: v for k, v in w.env.items() if k not in ("LEAD_WORKTREES_MOUNTINFO", "LEAD_WORKTREES_PIDNS")}
        done = subprocess.run(["bash", str(SCRIPT), "--apply", "--verbose"], cwd=w.repo, env=real, text=True,
                              capture_output=True)
        assert done.returncode == 0, done.stdout + done.stderr
        out = done.stdout
        if "processes may be hidden: " in row_of(out, wt):  # the gate's unit: the editor has no /proc entry at all
            assert "process check incomplete: processes may be hidden: " in row_of(out, wt), out
        else:
            assert f"process {hidden.pid} (worktree-editor) could not be read" in row_of(out, wt), out
        assert f"process {agent.pid}" not in out, out
        assert wt.exists()
    finally:
        for proc in (hidden, agent):
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
    w.run("--apply", check_rc=0)
    assert not wt.exists(), "released once the unreadable process is gone"


MOUNTINFO_VISIBLE = "22 1 0:21 / /proc rw,nosuid,nodev,noexec,relatime shared:12 - proc proc rw\n"
INITIAL_PIDNS = "pid:[4026531836]"


# A process that names itself (PR_SET_NAME) and makes itself non-dumpable (PR_SET_DUMPABLE 0): its /proc links are then
# unreadable to its own account, as an ssh-agent's are; it prints a line once it is so, then waits.
NON_DUMPABLE = """
import ctypes, sys, time
libc = ctypes.CDLL(None, use_errno=True)
libc.prctl(15, sys.argv[1].encode(), 0, 0, 0)
assert libc.prctl(4, 0, 0, 0, 0) == 0
print("ready", flush=True)
time.sleep(60)
"""


def test_head_and_reflog():
    """A commit made between the assessment and the removal (by a du that commits) keeps the worktree, recorded; a commit
    only the worktree's reflog or one of its own refs (refs/worktree) holds keeps it, named as the reason."""
    w = World("reflog")
    moving = w.worktree("moving")
    (w.bin / "du").write_text(f"""#!/bin/bash
for a in "$@"; do
  if [[ $a == {moving} ]]; then git -C "$a" commit -q --allow-empty -m "made meanwhile"; fi
done
exec /usr/bin/du "$@"
""")
    (w.bin / "du").chmod(0o755)
    done = w.run("--apply", "--verbose", check_rc=1).stdout
    assert "FAILED: HEAD moved since the assessment" in row_of(done, moving), done
    assert moving.exists() and "made meanwhile" in w.git("log", "-1", "--format=%s", cwd=moving)
    assert records(w)[-1][1:3] == [str(moving), "release-failed: HEAD moved since the assessment"], records(w)[-1]
    (w.bin / "du").unlink()
    # a fix committed in a detached review worktree, then another checkout: only the reflog has it
    switched = w.worktree("switched")
    w.git("commit", "-q", "--allow-empty", "-m", "a fix", cwd=switched)
    w.git("checkout", "-q", "--detach", "main", cwd=switched)
    marked = w.worktree("marked")
    w.git("commit", "-q", "--allow-empty", "-m", "kept by a per-worktree ref", cwd=marked)
    w.git("update-ref", "refs/worktree/keep", "HEAD", cwd=marked)
    w.git("checkout", "-q", "--detach", "main", cwd=marked)
    # the ref alone holds it now: only this worktree's HEAD reflog expired. Not `--single-worktree --all`: git 2.39 (the
    # CI container's) expires every worktree's HEAD reflog with it, switched's too, which left "a fix" held by
    # nothing and the worktree rightly releasable (#831, remote run 1396).
    w.git("reflog", "expire", "--expire=now", "HEAD", cwd=marked)
    assert "kept by a per-worktree ref" not in w.git("log", "-g", "--format=%s", "HEAD", cwd=marked)
    # the set-up's premise, whatever git runs it: the fix is still in switched's reflog, and nowhere else
    assert "a fix" in w.git("log", "-g", "--format=%s", "HEAD", cwd=switched), "set-up: switched's reflog lost the fix"
    assert w.git("branch", "--contains", "HEAD@{1}", cwd=switched) == "", "set-up: a branch holds the fix"
    out = w.run("--apply", "--verbose", check_rc=0).stdout
    assert "reflog-only commits (1)" in row_of(out, switched), row_of(out, switched)
    assert "reflog-only commits (1)" in row_of(out, marked), row_of(out, marked)
    assert switched.exists() and marked.exists()
    # once a branch keeps the fix, it may go (the branch stays)
    w.git("branch", "review/fix", "HEAD@{1}", cwd=switched)
    w.run("--apply", "--days", "0", check_rc=0)
    assert not switched.exists() and w.git("rev-parse", "review/fix")


def test_release_keeps_the_others_scan():
    """One release's own process scan does not replace what the run knows about the next worktrees: a busy worktree
    after a released one stays active, with no failed removal recorded for it."""
    w = World("order")
    first = w.worktree("a-first")
    busy = w.worktree("b-busy")
    sleeper = subprocess.Popen(["sleep", "60"], cwd=busy, start_new_session=True)
    try:
        time.sleep(0.3)
        out = w.run("--apply", "--verbose", check_rc=0).stdout
        assert not first.exists() and "active" in row_of(out, busy) and busy.exists(), out
        assert not any(r[1] == str(busy) and r[2].startswith("release-failed") for r in records(w)), records(w)
    finally:
        os.killpg(sleeper.pid, signal.SIGKILL)
        sleeper.wait()


class HeldLock:
    """flock(1) holding LOCK in a process group of its own, released (the group killed) on exit."""

    def __init__(self, lock: Path):
        lock.touch()
        self.lock = lock
        self.proc = subprocess.Popen(["flock", str(lock), "sleep", "60"], start_new_session=True)

    def __enter__(self):
        # Until a non-blocking attempt of our own is refused: not /proc/locks, which the gate's units do not have
        # (ProcSubset=pid; the first gated run of this test failed on it, 2026-12-07).
        for _ in range(200):
            with open(self.lock) as probe:
                try:
                    fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    return self
                fcntl.flock(probe, fcntl.LOCK_UN)
            time.sleep(0.05)
        raise AssertionError(f"{self.lock} was not locked")

    def __exit__(self, *exc):
        os.killpg(self.proc.pid, signal.SIGKILL)
        self.proc.wait()


def test_gate_running_refuses():
    w = World("gate")
    merged = w.worktree("cand-op5-20261207120000")
    w.git("branch", "cand/op5")
    with HeldLock(w.repo / ".local/merge-gate/.integrate.lock"):
        done = w.run("--apply", check_rc=3)
        assert "an integration is running" in done.stderr, done.stderr
        workers = w.run("workers", "--apply", check_rc=3)
        assert "an integration is running" in workers.stderr
    assert merged.exists() and "cand/op5" in w.git("branch")
    # the gate root's lock counts as well
    with HeldLock(w.gate / ".integrate.lock"):
        w.run("--apply", check_rc=3)
    assert merged.exists()
    # an active gate unit
    w.units.write_text("merge-gate-0123456789ab-lead-checks-1-1.service loaded active running gate\n")
    done = w.run("--apply", check_rc=3)
    assert "a gate unit is active" in done.stderr, done.stderr
    assert merged.exists()
    # a failed unit is only a note
    w.units.write_text("merge-gate-0123456789ab-lead-checks-1-1.service loaded failed failed gate\n")
    done = w.run(check_rc=0)
    assert "NOTE a failed gate unit" in done.stdout
    # neither the locks nor the units readable: refused
    # the integration lock cannot be opened (a regular file where its directory should be: for root as well)
    w.units.unlink()
    shutil.rmtree(w.repo / ".local/merge-gate")
    (w.repo / ".local/merge-gate").write_text("")
    done = w.run("--apply", check_rc=3)
    assert "cannot be opened" in done.stderr, done.stderr
    (w.repo / ".local/merge-gate").unlink()
    (w.repo / ".local/merge-gate").mkdir()
    w.own(merged)  # its record went with the directory: without one it would be unclassified
    # the gate root's lock exists but cannot be opened (a dangling link): refused
    (w.gate / ".integrate.lock").unlink()
    (w.gate / ".integrate.lock").symlink_to(w.gate / "nothing")
    done = w.run("--apply", check_rc=3)
    assert "exists and cannot be opened" in done.stderr, done.stderr
    (w.gate / ".integrate.lock").unlink()
    assert merged.exists()
    # the review's fail-open combination: the gate root's lock absent and no unit list. The checkout's lock is held for
    # the whole run, which an integration starting meanwhile sees (FAKE_LOCK_PROBE: the stubs try it during the run)
    w.env["FAKE_LOCK_PROBE"] = str(w.repo / ".local/merge-gate/.integrate.lock")
    w.run(check_rc=0)  # systemctl probes it: held
    w.run("workers", check_rc=0)  # so does agent-worker.sh list, which gets no lock descriptor
    with HeldLock(w.repo / ".local/merge-gate/.integrate.lock"):
        assert "an integration is running" in w.run("--apply", check_rc=3).stderr
    del w.env["FAKE_LOCK_PROBE"]
    assert merged.exists()
    # units unreadable but the locks readable and free: it runs
    final = w.run("--apply", "--verbose", check_rc=0)
    assert not merged.exists(), final.stdout


def make_dir(path: Path, content: str = "x" * 4096) -> Path:
    path.mkdir(parents=True)
    (path / "file").write_text(content)
    return path


def make_job(jobs: Path, name: str, state: str | None, session: str | None = None, raw: str | None = None) -> Path:
    """jobs/<name>/{tmp,state.json,timeline.jsonl} as on the workstation: state.json holds sessionId, state, name, cwd."""
    tmp = make_dir(jobs / name / "tmp")
    if raw is not None:
        (jobs / name / "state.json").write_text(raw)
    elif state is not None:
        sid = session or f"{name}-9db2-4c3e-8f00-0123456789ab"
        (jobs / name / "state.json").write_text(json.dumps({"sessionId": sid, "state": state, "name": name, "cwd": "/"}))
    (jobs / name / "timeline.jsonl").write_text("")
    return tmp


def test_workers_area():
    w = World("part2")
    a = w.area
    venv_a = make_dir(a / "clone-a/.venv")
    tofu_a = make_dir(a / "clone-a/.local/tofu-check")
    wt = a / "clone-a/.claude/worktrees/w1"
    target = make_dir(a / "clone-b/.venv")  # another clone's .venv, reached through a link
    (wt / ".local").mkdir(parents=True)
    (wt / ".venv").symlink_to(target)
    tofu_wt = make_dir(wt / ".local/tofu-check")
    (a / "clone-a/.git").mkdir()
    make_dir(a / "clone-a/.git/sub/.venv")  # inside .git: never looked at
    deep = make_dir(a / "clone-a/sub/.venv")  # not a cache shape
    live = make_dir(a / "clone-live/.venv")
    keep = make_dir(a / "clone-keep/.venv")
    dash = make_dir(a / "-dash/.venv")
    newline = make_dir(a / "nl\nx/.venv")
    tofu_link = a / "clone-c/.local/tofu-check"
    tofu_link.parent.mkdir(parents=True)
    tofu_link.symlink_to(target)
    old_verify = make_dir(a / ".verify.abcd1234")
    os.utime(old_verify, (time.time() - 2 * 86400, time.time() - 2 * 86400))
    new_verify = make_dir(a / ".verify.efgh5678")
    relay = make_dir(a / ".relay/x/.venv")  # a dot directory of the area: not a clone
    jobs = w.home / ".claude/jobs"
    done_tmp = make_job(jobs, "aaaaaaaa", "done")
    live_tmp = make_job(jobs, "bbbbbbbb", "working")
    odd_job = make_dir(jobs / "not-a-job/tmp")
    w.sessions.write_text(json.dumps([
        {"id": "bbbbbbbb", "sessionId": "bbbbbbbb-1111-2222-3333-444455556666", "kind": "background",
         "cwd": str(a / "clone-live/.claude/worktrees/x"), "state": "blocked", "name": "clone-live"},
        {"id": "aaaaaaaa", "kind": "background", "cwd": str(a / "clone-a"), "state": "done", "name": "clone-a"},
        {"id": "cccccccc", "kind": "background", "cwd": str(a / "clone-b"), "state": "done", "name": "clone-b"},
    ]))

    before = w.listing()
    dry = w.run("workers", "--keep", "clone-keep", check_rc=0)
    assert w.listing() == before, "the dry run changed files"
    out = dry.stdout
    assert "would remove" in line_of(out, "clone-a/.venv ")
    assert "a link (its target stays)" in line_of(out, "w1/.venv ")
    assert "session blocked" in line_of(out, "clone-live/.venv ")
    assert "clone named in --keep" in line_of(out, "clone-keep/.venv ")
    assert "not a cache shape" in line_of(out, "clone-a/sub/.venv ")
    assert "not a cache shape" in line_of(out, "/-dash/.venv ")
    assert "not a cache shape" in line_of(out, "/nl?x/.venv ")
    assert "not the cache shape" in line_of(out, "clone-c/.local/tofu-check ")
    assert "older than a day" in line_of(out, ".verify.abcd1234 ") and "kept (reported)" in line_of(out, ".verify.abcd1234 ")
    assert "younger than a day" in line_of(out, ".verify.efgh5678 ")
    assert "would remove" in line_of(out, "aaaaaaaa/tmp ")
    assert "session blocked" in line_of(out, "bbbbbbbb/tmp ")
    assert "not a job directory" in line_of(out, "/jobs/not-a-job ")
    assert ".git/sub" not in out and ".relay" not in out

    w.run("workers", "--apply", "--keep", "clone-keep", check_rc=0)
    for gone in (venv_a, tofu_a, tofu_wt, done_tmp):
        assert not gone.exists(), f"{gone} still there"
    assert (target / "file").exists(), "clone-c's kept tofu-check link points at clone-b's .venv: it stays"
    assert not (wt / ".venv").is_symlink(), "the link stays"
    for kept in (deep, live, keep, dash, newline, old_verify, new_verify, relay, live_tmp, odd_job, a / "clone-a/.git/sub/.venv"):
        assert kept.exists(), f"{kept} removed"
    assert tofu_link.is_symlink()
    assert (jobs / "aaaaaaaa/state.json").exists() and (jobs / "aaaaaaaa/timeline.jsonl").exists()
    assert (a / "clone-a/.claude/worktrees/w1/.local").is_dir() and (a / "clone-a/.git").is_dir()

    # every sudo call: the worker, a fixed program, paths after --
    calls = [c.split("\0") for c in w.sudo_log.read_text().split("\0\0") if c]  # one call: its arguments, then an empty one
    assert calls
    for c in calls:
        assert c[:4] == ["-n", "-u", WORKER, "--"] and c[4] in ("find", "du", "rm", "head", "readlink"), c
        if c[4] == "rm":
            assert c[5:7] in (["-rf", "--one-file-system"], ["-f", "--"]), c
            assert "--" in c[5:8], c


def test_workers_link_target_stays():
    """A .venv link into another clone: the link goes, the target (a clone with a live session) stays."""
    w = World("link")
    target = make_dir(w.area / "clone-live/.venv")
    link = w.area / "clone-a/.venv"
    link.parent.mkdir()
    link.symlink_to(target)
    w.sessions.write_text(json.dumps([{"id": "dddddddd", "cwd": str(w.area / "clone-live"), "state": "idle"}]))
    make_job(w.home / ".claude/jobs", "dddddddd", "idle")
    w.run("workers", "--apply", check_rc=0)
    assert not link.is_symlink() and (target / "file").exists()


def test_workers_linked_venv_stays():
    """A live clone's .venv links to the .venv of a clone with no session: that directory stays, the live clone needs
    it; a link that is itself removed protects nothing."""
    w = World("linked")
    shared = make_dir(w.area / "clone-idle/.venv")
    inner = make_dir(w.area / "clone-other/.venv")
    (w.area / "clone-live").mkdir()
    (w.area / "clone-live/.venv").symlink_to(shared)
    (w.area / "clone-gone").mkdir()
    (w.area / "clone-gone/.venv").symlink_to(inner / "file")  # into a directory, from a clone with no session
    w.sessions.write_text(json.dumps([{"id": "dddddddd", "cwd": str(w.area / "clone-live"), "state": "working"}]))
    make_job(w.home / ".claude/jobs", "dddddddd", "working")
    out = w.run("workers", "--apply", check_rc=0).stdout
    assert (shared / "file").exists(), out
    assert "a kept link points here" in line_of(out, "clone-idle/.venv ")
    assert (w.area / "clone-live/.venv").is_symlink()
    assert not inner.exists() and not (w.area / "clone-gone/.venv").is_symlink(), out


def test_workers_session_list_unreadable():
    w = World("nolist")
    venv = make_dir(w.area / "clone-a/.venv")
    tmp = make_job(w.home / ".claude/jobs", "aaaaaaaa", "done")
    w.sessions.unlink()
    done = w.run("workers", "--apply", check_rc=3)
    assert "session list" in done.stderr, done.stderr
    w.sessions.write_text("{not json")
    done = w.run("workers", "--apply", check_rc=3)
    assert "could not be parsed" in done.stderr, done.stderr
    w.sessions.write_text('{"a": 1}')
    w.run("workers", "--apply", check_rc=3)
    # a session row with no state at all counts as live
    w.sessions.write_text(json.dumps([{"id": "aaaaaaaa", "cwd": str(w.area / "clone-a")}]))
    w.run("workers", "--apply", check_rc=0)
    assert venv.exists() and tmp.exists()


def test_jobs_fail_closed():
    """A job's tmp goes only when its own state.json is finished, names the same session, and the list agrees."""
    w = World("jobs")
    jobs = w.home / ".claude/jobs"
    gone = make_job(jobs, "33333333", "done")
    working = make_job(jobs, "dddddddd", "working")  # absent from the list (or listed done): its own state decides
    other = make_job(jobs, "eeeeeeee", "done", session="ffffffff-0000-0000-0000-000000000000")
    broken = make_job(jobs, "11111111", None, raw="{not json")
    missing = make_job(jobs, "22222222", None)
    nostate = make_job(jobs, "44444444", None, raw=json.dumps({"sessionId": "44444444-0000"}))
    w.sessions.write_text(json.dumps([
        {"id": "dddddddd", "sessionId": "dddddddd-0000", "kind": "background", "state": "done", "cwd": "/x"},
        {"id": "12345678", "sessionId": "12345678-0000", "kind": "interactive", "state": "idle", "cwd": "/x"},
    ]))
    out = w.run("workers", "--apply", check_rc=0).stdout
    assert not gone.exists(), out
    for kept in (working, other, broken, missing, nostate):
        assert kept.exists(), f"{kept} removed\n{out}"
    assert "job state working" in line_of(out, "dddddddd/tmp ")
    assert "names another session" in line_of(out, "eeeeeeee/tmp ")
    assert "unreadable" in line_of(out, "11111111/tmp ") and "unreadable" in line_of(out, "22222222/tmp ")
    assert "has no state" in line_of(out, "44444444/tmp ")
    assert (jobs / "33333333/state.json").exists() and (jobs / "33333333/timeline.jsonl").exists()

    # a background session that is not finished and has no job directory: the mapping is wrong, the jobs part refused
    again = make_job(jobs, "55555555", "done")
    w.sessions.write_text(json.dumps([
        {"id": "99999999", "sessionId": "99999999-0000", "kind": "background", "state": "working", "cwd": "/x"}]))
    done = w.run("workers", "--apply", check_rc=1)
    assert again.exists(), done.stdout
    assert "jobs part refused" in line_of(done.stdout, "55555555/tmp ")
    assert "REFUSED the jobs part" in done.stdout and "(99999999) has no job directory" in done.stdout
    # the same with a session id that is not an id at all
    w.sessions.write_text(json.dumps([{"id": "zz", "state": "working", "cwd": "/x"}]))
    w.run("workers", "--apply", check_rc=1)
    assert again.exists()


DAY = 86400


class CloneWorld(World):
    """A World whose lead checkout holds a structure file, with clones prepared as agent-worker.sh prepare does: cloned
    from a lead repository, on task/<slug>, no origin, a .source record beside it. Everything dated five days back."""

    def __init__(self, name: str):
        super().__init__(name)
        old = int(time.time()) - 10 * DAY
        self.env.update({"GIT_AUTHOR_DATE": f"@{old} +0000", "GIT_COMMITTER_DATE": f"@{old} +0000",
                         "LEAD_CLEANUP_PYTHON": sys.executable, "LEAD_CLEANUP_REPOS_ROOT": str(self.base / "repos"),
                         "FAKE_REMOVE_LOG": str(self.base / "removed")})
        (self.repo / "services/openproject").mkdir(parents=True)
        self.structure = self.repo / "services/openproject/structure.yaml"
        self.structure.write_text("format: x\nindependent_projects:\n  trame: {workspaces: [trame]}\n")
        (self.repo / ".gitignore").write_text(".local/\n__pycache__/\n.claude/worktrees/\n.venv\n")
        (self.repo / "README").write_text("tracked\n")
        self.git("add", ".gitignore", "README", "services")
        self.git("commit", "-q", "-m", "an old main")
        self.rows: list = []
        self.shared = self.base / "repos/org/shared"
        self.git("init", "-q", "-b", "main", str(self.shared), cwd=self.base)
        self.git("commit", "-q", "--allow-empty", "-m", "shared", cwd=self.shared)

    def clone(self, slug: str, src: Path | None = None, record: str | None = "default", ended: int | None = 5 * DAY,
              state: str = "done") -> Path:
        src = src or self.repo
        path = self.area / slug
        self.git("clone", "-q", "--no-hardlinks", str(src), str(path), cwd=self.base)
        self.git("checkout", "-q", "-b", f"task/{slug}", cwd=path)
        self.git("remote", "remove", "origin", cwd=path)
        if record:
            (self.area / f".source.{slug}.Ab12Cd").write_text(f"source {src if record == 'default' else record}\nbase x\n")
        if ended is not None or state != "done":
            job = f"{len(self.rows) + 1:08x}"
            sid = f"{job}-1111-2222-3333-444455556666"
            self.rows.append({"id": job, "sessionId": sid, "kind": "background", "cwd": str(path), "state": state,
                              "name": slug})
            jobdir = self.home / ".claude/jobs" / job
            jobdir.mkdir(parents=True)
            doc = {"sessionId": sid, "state": state, "name": slug, "cwd": str(path)}
            if ended is not None:
                stamp = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(time.time() - ended))
                doc.update({"updatedAt": stamp, "lastTerminalAt": stamp})
            (jobdir / "state.json").write_text(json.dumps(doc))
        return path

    def age(self, path: Path, seconds: int = 5 * DAY):
        """The clone's Git activity (index, HEAD reflog, of the clone and its worktrees) dated back."""
        when = time.time() - seconds
        for p in [path / ".git/index", path / ".git/logs/HEAD", *path.glob(".git/worktrees/*/index"),
                  *path.glob(".git/worktrees/*/logs/HEAD")]:
            if p.exists():
                os.utime(p, (when, when))

    def save_sessions(self):
        self.sessions.write_text(json.dumps(self.rows))

    def sudo_calls(self) -> list:
        return [c.split("\0") for c in self.sudo_log.read_text().split("\0\0") if c] if self.sudo_log.exists() else []


def test_clones():
    """Whole clones: each condition of #585 refuses on its own, the dry run changes nothing, removal goes through
    agent-worker.sh remove, and the report gives each removal's size and the total."""
    w = CloneWorld("clones")
    a = w.area
    gone = {}
    # integrated and clean, with every regenerable cache: removed
    done = w.clone("done")
    make_dir(done / ".venv")
    make_dir(done / "tests/__pycache__")
    make_dir(done / ".local/tofu-check")
    gone["done"] = done
    # a commit the lead has pushed (origin/*): removed
    pushed = w.clone("pushed")
    w.git("commit", "-q", "--allow-empty", "-m", "pushed work", cwd=pushed)
    w.git("fetch", "-q", str(pushed), f"task/pushed:refs/remotes/origin/wp/1-pushed")
    gone["pushed"] = pushed
    # from a shared repository (<repos>/<org>/<repo>), integrated there: removed
    gone["shared"] = w.clone("shared", src=w.shared)
    # a worktree of the clone in .claude/worktrees, integrated and clean: removed
    wt = w.clone("wt")
    w.git("worktree", "add", "-q", "-b", "worktree-w1", str(wt / ".claude/worktrees/w1"), cwd=wt)
    gone["wt"] = wt
    # kept, each for one reason
    kept = {}
    kept["live"] = (w.clone("live", ended=None, state="working"), "session working")
    kept["recent"] = (w.clone("recent", ended=1 * DAY), "last activity 1d ago: not more than 3d")
    kept["keepme"] = (w.clone("keepme"), "clone named in --keep")
    unmerged = w.clone("unmerged")
    w.git("commit", "-q", "--allow-empty", "-m", "not integrated", cwd=unmerged)
    kept["unmerged"] = (unmerged, "not integrated: a commit")  # a commit the lead's repository does not have
    copied = w.clone("copied")  # the lead's own copy of the worker branch (fetch) is no integration
    w.git("commit", "-q", "--allow-empty", "-m", "fetched, not merged", cwd=copied)
    w.git("fetch", "-q", str(copied), "task/copied:refs/remotes/worker/copied")
    kept["copied"] = (copied, "not integrated: 1 commit(s)")
    stash = w.clone("stash")  # clean tree, the work in refs/stash
    (stash / "README").write_text("changed\n")
    w.git("stash", "-q", cwd=stash)
    kept["stash"] = (stash, "not integrated: a commit")
    dirty = w.clone("dirty")
    (dirty / "README").write_text("modified\n")
    kept["dirty"] = (dirty, "dirty: 1 entry in")
    untracked = w.clone("untracked")
    (untracked / "notes.txt").write_text("new\n")
    kept["untracked"] = (untracked, "dirty: 1 entry in")
    drafts = w.clone("drafts")  # an ignored directory holding a draft next to the cache
    make_dir(drafts / ".local/tofu-check")
    (drafts / ".local/draft.md").write_text("keep me\n")
    kept["drafts"] = (drafts, "dirty: 1 entry in")
    wtdirty = w.clone("wtdirty")
    w.git("worktree", "add", "-q", "-b", "worktree-w2", str(wtdirty / ".claude/worktrees/w2"), cwd=wtdirty)
    (wtdirty / ".claude/worktrees/w2/new.txt").write_text("uncommitted\n")
    kept["wtdirty"] = (wtdirty, "/.claude/worktrees/w2")
    stray = w.clone("stray")  # something in .claude/worktrees that is no worktree
    (stray / ".claude/worktrees").mkdir(parents=True)
    (stray / ".claude/worktrees/leftover.txt").write_text("x\n")
    kept["stray"] = (stray, "dirty: 1 entry in")
    locked = w.clone("locked")
    w.git("worktree", "add", "-q", "-b", "worktree-w3", str(locked / ".claude/worktrees/w3"), cwd=locked)
    w.git("worktree", "lock", str(locked / ".claude/worktrees/w3"), cwd=locked)
    kept["locked"] = (locked, "is locked")
    nosource = w.clone("nosource", record=None)
    os.remove(nosource / ".git/logs/HEAD")
    kept["nosource"] = (nosource, "source not established (reflog: none)")
    elsewhere = w.base / "elsewhere"
    w.git("init", "-q", "-b", "main", str(elsewhere), cwd=w.base)
    kept["badsource"] = (w.clone("badsource", record=str(elsewhere)), "source not established (record:")
    noend = w.clone("noend")
    os.remove(w.home / ".claude/jobs" / w.rows[-1]["id"] / "state.json")
    kept["noend"] = (noend, "its end is unknown")
    reflog = w.clone("reflog", record=None)  # made before the record existed: its own reflog names the checkout
    gone["reflog"] = reflog
    # #585 review: work outside branch tips, and what status does not show
    detached = w.clone("detached")  # an unintegrated commit only on a detached HEAD
    w.git("checkout", "-q", "--detach", cwd=detached)
    w.git("commit", "-q", "--allow-empty", "-m", "detached work", cwd=detached)
    kept["detached"] = (detached, "not integrated: a commit")
    tagonly = w.clone("tagonly")  # an unintegrated commit only under a tag
    w.git("commit", "-q", "--allow-empty", "-m", "tagged work", cwd=tagonly)
    w.git("tag", "keep-this", cwd=tagonly)
    w.git("reset", "-q", "--hard", "HEAD~1", cwd=tagonly)
    kept["tagonly"] = (tagonly, "not integrated: a commit")
    for slug, ref in (("wtref", "refs/worktree/keep"), ("bisect", "refs/bisect/bad")):
        c = w.clone(slug)  # an unintegrated commit only in a linked worktree's own ref; its HEAD is integrated
        lw = c / ".claude/worktrees/w"
        w.git("worktree", "add", "-q", "--detach", str(lw), cwd=c)
        w.git("commit", "-q", "--allow-empty", "-m", "per-worktree work", cwd=lw)
        w.git("update-ref", ref, "HEAD", cwd=lw)
        w.git("checkout", "-q", "--detach", "HEAD~1", cwd=lw)
        kept[slug] = (c, "not integrated: a commit")
    modules = w.clone("modules")
    make_dir(modules / ".git/modules/sub")
    kept["modules"] = (modules, "it has submodules (.git/modules)")
    for slug, flag in (("assumed", "--assume-unchanged"), ("skipped", "--skip-worktree")):
        c = w.clone(slug)  # a change status hides
        w.git("update-index", flag, "README", cwd=c)
        (c / "README").write_text("hidden change\n")
        kept[slug] = (c, "has assume-unchanged or skip-worktree entries")
    elsewhere_wt = w.clone("toplevel")  # git takes another directory as this worktree
    (elsewhere_wt / "sub").mkdir()
    w.git("config", "core.worktree", str(elsewhere_wt / "sub"), cwd=elsewhere_wt)
    kept["toplevel"] = (elsewhere_wt, "has another toplevel")
    gitfile = w.clone("gitfile")
    shutil.move(gitfile / ".git", w.base / "gitfile.git")
    (gitfile / ".git").write_text(f"gitdir: {w.base / 'gitfile.git'}\n")
    kept["gitfile"] = (gitfile, "no .git directory (f)")
    (a / "linked").symlink_to(w.clone("linktarget", record=None, ended=None, state="working"))
    kept["linktarget"] = (a / "linktarget", "session working")
    # the operator's own project: never looked into, whatever its state
    trame = w.clone("trame-upstream", record=None, ended=None)
    (trame / "README").write_text("theirs\n")
    (a / "schema.json").write_text("{}")
    for p in [*gone.values(), *(k[0] for k in kept.values())]:
        w.age(p)
    w.age(kept["recent"][0], 1 * DAY)
    w.save_sessions()

    before = w.listing()
    dry = w.run("clones", "--keep", "keepme", check_rc=0)
    assert w.listing() == before, "the dry run changed files"
    assert not (w.base / "removed").exists(), "the dry run called agent-worker.sh remove"
    out = dry.stdout
    for slug in gone:
        row = line_of(out, f"/area/{slug} ")
        assert "would remove" in row and "integrated, clean" in row, row
        assert re.search(r"\s[0-9.]+[KMG]?B\s+would remove$", row), row
    for slug, (path, reason) in kept.items():
        row = line_of(out, f"/area/{slug} ")
        assert reason in row and "kept" in row and "would remove" not in row, (slug, row)
    assert "independent project: not ours to judge" in line_of(out, "/area/trame-upstream ")
    assert "kept (reported)" in line_of(out, "/area/schema.json ")
    assert "type l, not a clone directory" in line_of(out, "/area/linked ")  # a link is never followed or removed
    assert re.search(rf"would remove {len(gone)} item\(s\), [0-9.]+[KMG]?B \(dry run", out), out
    # the independent project is listed, never looked into: no command names it
    assert not [c for c in w.sudo_calls() if any("trame" in arg for arg in c)], "trame-upstream was inspected"
    for c in w.sudo_calls():
        assert c[:4] == ["-n", "-u", WORKER, "--"] and c[4] in ("find", "du", "head", "env"), c
        if c[4] == "env":
            assert c[5] == "-i" and "git" in c and "core.fsmonitor=false" in c and "core.hooksPath=/dev/null" in c, c

    # --days 0: a clone that ended a day ago is old enough
    assert "would remove" in line_of(w.run("clones", "--days", "0", "--keep", "keepme", check_rc=0).stdout, "/area/recent ")

    applied = w.run("clones", "--apply", "--keep", "keepme", check_rc=0)
    out = applied.stdout
    for slug, path in gone.items():
        assert not path.exists(), f"{slug} still there\n{out}"
        assert "removed" in line_of(out, f"/area/{slug} ")
    for slug, (path, _) in kept.items():
        assert path.exists(), f"{slug} removed\n{out}"
    assert trame.exists() and (trame / "README").read_text() == "theirs\n"
    assert (a / "linked").is_symlink()
    assert (drafts / ".local/draft.md").exists() and (stash / ".git/refs/stash").exists()
    assert sorted((w.base / "removed").read_text().split()) == sorted(gone), "removal not through agent-worker.sh remove"
    assert re.search(rf"removed {len(gone)} item\(s\), [0-9.]+[KMG]?B\n", out), out
    assert not [c for c in w.sudo_calls() if c[4] == "rm"], "a clone was removed by rm, not by agent-worker.sh remove"

    # a failed removal is reported and exits 1
    w.env["FAKE_REMOVE_FAIL"] = "1"
    failing = w.run("clones", "--apply", "--days", "0", "--keep", "keepme", check_rc=1)
    assert "FAILED: agent-worker.sh remove" in line_of(failing.stdout, "/area/recent ")
    assert kept["recent"][0].exists()


def test_clones_neighbours_and_late_sessions():
    """Neighbouring slugs are judged apart; a session that appears between the judgement and the removal keeps the
    clone; an unfinished session that maps to no clone refuses the whole part (#585 review)."""
    w = CloneWorld("neighbours")
    a = w.area
    near = w.clone("a.b")  # finished, integrated, old: goes even though "a" beside it runs
    w.clone("a", ended=None, state="working")
    trame2 = w.clone("trame2", record=None, ended=None)  # a slug that starts with the prefix: kept, never inspected
    for p in (near, a / "a"):
        w.age(p)
    w.save_sessions()
    (a / "odd\u009b\x1b[31mname").mkdir()  # a worker-chosen name with C1 and C0 controls: printed without them
    reflogged = w.clone("reflogged", record=None)  # and a reflog that names no source, with controls in it
    (reflogged / ".git/logs/HEAD").write_text("0 1 t <t> 0 +0000\tclone: from /nowhere\u009b\x1b]0;x\x07\n")
    w.age(reflogged)
    out = w.run("clones", check_rc=0).stdout
    assert "\u009b" not in out and "\x1b" not in out and "\x07" not in out, repr(out)
    assert "source not established (reflog: /nowhere" in line_of(out, "/area/reflogged "), out
    assert "would remove" in line_of(out, "/area/a.b "), out
    assert "session working" in line_of(out, "/area/a "), out
    assert "independent project: not ours to judge" in line_of(out, "/area/trame2 "), out
    assert not [c for c in w.sudo_calls() if any("trame2" in arg for arg in c)], "trame2 was inspected"

    # the session list read again before the removal shows a.b working, or an unmapped unfinished session: kept
    for late in ({"id": "0000aaaa", "sessionId": "0000aaaa-1", "kind": "background", "cwd": str(near / "sub"),
                  "state": "working", "name": "x y"},
                 {"id": "0000bbbb", "sessionId": "0000bbbb-1", "kind": "background", "cwd": "/elsewhere",
                  "state": "blocked", "name": "Not A Slug"}):
        then = TMP / f"neighbours-then-{late['id']}.json"  # outside the listed world
        then.write_text(json.dumps([*w.rows, late]))
        w.env["FAKE_SESSIONS_THEN"] = str(then)
        before = w.listing()
        out = w.run("clones", "--apply", check_rc=0).stdout
        assert "kept: the session list, read again" in line_of(out, "/area/a.b "), out
        assert near.is_dir() and w.listing() == before and not (w.base / "removed").exists(), out
    del w.env["FAKE_SESSIONS_THEN"]

    # an unfinished session with no cwd in the area and no slug name: nothing is judged, nothing touched
    for odd in ({"id": "0000cccc", "kind": "background", "cwd": "/home/x/repos/y", "state": "working", "name": "Lead"},
                {"id": "0000dddd", "kind": "background", "state": "blocked"},
                {"id": "0000eeee", "kind": "background", "cwd": str(a) + "-other/z", "state": "working"}):
        w.sessions.write_text(json.dumps([*w.rows, odd]))
        before = w.listing()
        result = w.run("clones", "--apply", check_rc=3)
        assert "maps to no clone" in result.stderr + result.stdout and "/area/a.b" not in result.stdout, result
        assert w.listing() == before and not (w.base / "removed").exists()
    # a repository worker's live session in <area>/<organization>/<repository> (#643) is accounted for: the part runs,
    # the task-named clones are judged as before, the organization directory is not removed
    org = a / "Homelab"
    (org / "homelab-iac").mkdir(parents=True)
    repo_row = {"id": "0000abcd", "sessionId": "0000abcd-1", "kind": "background", "state": "working", "pid": 7,
                "cwd": str(org / "homelab-iac/.claude/worktrees/wp-1"), "name": "Worker - homelab-iac"}
    w.sessions.write_text(json.dumps([*w.rows, repo_row]))
    out = w.run("clones", check_rc=0).stdout
    assert "would remove" in line_of(out, "/area/a.b ") and "not a clone name" in line_of(out, "/area/Homelab "), out
    # a lowercase organization is a valid slug (review 1 of #643): with a live worker below it, it is kept for that
    # session; without one, it is judged as a clone and kept (no .git); never removed, its clones never touched
    low = a / "doku-automation"
    (low / "doku-tofu-modules/.git").mkdir(parents=True)
    (low / "doku-tofu-modules/work.txt").write_text("uncommitted\n")
    tofu_row = {**repo_row, "id": "0000abce", "sessionId": "0000abce-1", "name": "Worker - doku-tofu-modules",
                "cwd": str(low / "doku-tofu-modules")}
    for rows, why in (([*w.rows, repo_row, tofu_row], "session working"), ([*w.rows], "no .git directory")):
        w.sessions.write_text(json.dumps(rows))
        before = w.listing()
        out = w.run("clones", "--days", "0", check_rc=0).stdout
        assert why in line_of(out, "/area/doku-automation ") and "kept" in line_of(out, "/area/doku-automation "), (why, out)
        assert (low / "doku-tofu-modules/work.txt").is_file() and w.listing() == before, out
    w.sessions.write_text(json.dumps([*w.rows, repo_row]))
    out = w.run("clones", check_rc=0).stdout
    # the same session finished is history, not a reason
    w.sessions.write_text(json.dumps([*w.rows, {"id": "0000ffff", "kind": "background", "state": "done"}]))
    assert "would remove" in line_of(w.run("clones", check_rc=0).stdout, "/area/a.b ")


def test_clones_refused_whole():
    """Unreadable session list, structure file or Python: the whole part refused, nothing touched."""
    w = CloneWorld("clones-refused")
    done = w.clone("done")
    w.age(done)
    w.save_sessions()
    w.sessions.unlink()
    assert "session list" in w.run("clones", "--apply", check_rc=3).stderr
    w.sessions.write_text("{not json")
    assert "could not be read or parsed" in w.run("clones", "--apply", check_rc=3).stderr
    w.save_sessions()
    w.structure.write_text("format: x\n")
    assert "independent projects" in w.run("clones", "--apply", check_rc=3).stderr
    w.structure.write_text("independent_projects:\n  trame: {workspaces: ['../x']}\n")
    w.run("clones", "--apply", check_rc=3)
    w.structure.write_text("independent_projects: {trame: {workspaces: [trame]}}\n")
    w.env["LEAD_CLEANUP_PYTHON"] = str(w.base / "no-python")
    assert "no Python" in w.run("clones", "--apply", check_rc=3).stderr
    w.env["LEAD_CLEANUP_PYTHON"] = sys.executable
    assert done.exists() and not (w.base / "removed").exists()
    # usage
    assert w.run("clones", "--days", "x").returncode == 2
    assert w.run("workers", "--days", "1").returncode == 2
    assert w.run("clones", "--name", "x").returncode == 2
    # and with everything readable, it runs
    w.run("clones", "--apply", check_rc=0)
    assert not done.exists()


def function_text(path: Path, name: str) -> str:
    text = path.read_text()
    match = re.search(rf"^{name}\(\) \{{[^\n]*\}}\n", text, re.M) or re.search(rf"^{name}\(\) \{{.*?^\}}\n", text, re.S | re.M)
    assert match, f"no function {name} in {path}"
    return match.group(0)


def test_drivers_neutralized():
    """git status runs on candidate content as the lead: no filter, textconv or merge driver of any scope runs."""
    w = World("drivers")
    marker = w.base / "filter-ran"
    evil = w.bin / "evil-filter"
    evil.write_text(f"#!/bin/sh\ntouch '{marker}'\nexec cat\n")
    evil.chmod(0o755)
    (w.base / ".gitconfig").write_text(f"[filter \"evil\"]\n\tclean = {evil}\n\tsmudge = {evil}\n")
    wt = w.worktree("candidate")
    (wt / ".gitattributes").write_text("*.txt filter=evil\n")
    (wt / "a.txt").write_text("content\n")
    w.git("-c", "filter.evil.clean=cat", "-c", "filter.evil.smudge=cat", "add", ".", cwd=wt)
    w.git("-c", "filter.evil.clean=cat", "-c", "filter.evil.smudge=cat", "commit", "-q", "-m", "candidate", cwd=wt)
    later = time.time() + 5
    os.utime(wt / "a.txt", (later, later))  # stat differs from the index: status has to read the content
    assert not marker.exists()
    w.run(check_rc=0)
    assert not marker.exists(), "a filter driver of the lead's config ran on candidate content"
    # the overrides are lead-integrate.sh's, copied: they cannot drift apart
    for name in ("neutralize", "clean"):
        assert function_text(ROOT / "scripts/lead-cleanup.sh", name) == function_text(
            ROOT / "scripts/lead-integrate.sh", name), f"{name}() differs from lead-integrate.sh's: copy it again"


def test_make_arguments_are_not_shell_text():
    """LEAD_CLEANUP_ARGS reaches the script as words; a command substitution in it (a branch name can hold one) never
    runs. --help comes first, so the script prints its usage and touches nothing."""
    marker = TMP / "make-marker"
    for target in ("lead-cleanup", "lead-cleanup-apply"):
        done = subprocess.run(["make", "-s", "-C", str(ROOT), target, "LEAD_CLEANUP_APPROVED=yes",
                               f"LEAD_CLEANUP_ARGS=--help $(touch {marker}) `touch {marker}`;touch {marker} ';touch {marker};'"],
                              text=True, capture_output=True, env={**os.environ, "MAKEFLAGS": ""})
        assert done.returncode == 0 and "Remove the lead's finished by-products" in done.stdout, (done.stdout, done.stderr)
        assert not marker.exists(), f"{target}: the arguments ran as shell text"


def test_usage():
    w = World("usage")
    assert w.run("--keep", "x").returncode == 2
    assert w.run("workers", "--name", "x").returncode == 2
    assert w.run("workers", "--keep", "../x").returncode == 2
    assert w.run("workers", "--keep", "a\nb").returncode == 2, "a newline in --keep dropped the slug after it"
    assert w.run("workers", "--keep", "a,b\n").returncode == 2
    assert w.run("--bogus").returncode == 2
    assert w.run("--count", "--apply").returncode == 2 and w.run("--json", "--apply").returncode == 2
    assert w.run("workers", "--count").returncode == 2 and w.run("workers", "--json").returncode == 2
    # not from a worktree of the lead's checkout
    wt = w.worktree("elsewhere")
    done = subprocess.run(["bash", str(SCRIPT)], cwd=wt, env=w.env, text=True, capture_output=True)
    assert done.returncode == 3 and "not in a worktree" in done.stderr, done.stderr


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    wanted = sys.argv[1:]
    for test in tests:
        if wanted and test.__name__ not in wanted:
            continue
        test()
        print(f"ok {test.__name__}")
    print("PASS")
