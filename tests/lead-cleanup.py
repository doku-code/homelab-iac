#!/usr/bin/env python3
"""Offline: scripts/lead-cleanup.sh, the lead's cleanup of its by-products (TASK-121).

Everything happens in temporary repositories and a fake workers' area under the run's scratch directory: the work
area, the worker's home, the gate root and the integration lock are overridable roots; `sudo` (it only runs the
program after `--`, as this account, and logs what it was asked), `systemctl` and `agent-worker.sh list` are stubs.
No real sudo, nothing under /srv, no unit is listed for real. A lock is held for real (flock) on a file of the run.

Not covered: the other-filesystem guard (the device comparison and `find -xdev`, `du -x`, `rm --one-file-system`),
which needs a mount; and what the stub sudo hides: here the removals run as the test's own account, so the worker's
permissions bounding the damage, and real sudo's secure_path and environment reset, are not exercised.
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

TMP = Path(scratch.install(Path(__file__).stem))
SCRIPT = ROOT / "scripts/lead-cleanup.sh"
WORKER = "claude-worker"

SUDO = """#!/bin/bash
# a stub: checks the shape the script must use and runs the program as this account
printf '%s\\0' "$@" >> "$FAKE_SUDO_LOG"; printf '\\0' >> "$FAKE_SUDO_LOG"
[[ $1 == -n && $2 == -u && $3 == "$FAKE_WORKER" && $4 == -- ]] || { echo "fake sudo: unexpected $*" >&2; exit 97; }
[[ $PWD == / ]] || { echo "fake sudo: started in $PWD, not /" >&2; exit 96; }
shift 4
case $1 in find|du|rm|head|readlink) ;; *) echo "fake sudo: program $1 not allowed" >&2; exit 98 ;; esac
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
[[ $1 == list && -f $FAKE_SESSIONS ]] || exit 2
cat -- "$FAKE_SESSIONS"
"""


class World:
    """A lead's repository, a workers' area, a worker's home and the stubs, all under one directory."""

    def __init__(self, name: str):
        self.base = TMP / name
        self.base.mkdir()
        self.repo = self.base / "repo"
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
        self.sudo_log = self.base / "sudo.log"
        self.env = {
            "PATH": f"{self.bin}:{os.environ['PATH']}",
            "HOME": str(self.base),
            "TMPDIR": os.environ["TMPDIR"],
            "LANG": "C",
            "FAKE_SUDO_LOG": str(self.sudo_log),
            "FAKE_WORKER": WORKER,
            "FAKE_UNITS": str(self.units),
            "FAKE_SESSIONS": str(self.sessions),
            "LEAD_CLEANUP_SYSTEMCTL": str(self.bin / "systemctl"),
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

    def worktree(self, name: str, commit: bool = False, at: str = "main") -> Path:
        path = self.repo / ".local/integrate" / name
        self.git("worktree", "add", "-q", "--detach", str(path), at)
        if commit:
            self.git("commit", "-q", "--allow-empty", "-m", f"work in {name}", cwd=path)
        return path

    def run(self, *args, check_rc=None) -> subprocess.CompletedProcess:
        done = subprocess.run(["bash", str(SCRIPT), *args], cwd=self.repo, env=self.env, text=True, capture_output=True)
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


def test_worktrees_and_branches():
    w = World("part1")
    merged = w.worktree("merged")
    unmerged = w.worktree("unmerged", commit=True)
    named = w.worktree("named", commit=True)
    dirty = w.worktree("dirty")
    (dirty / "notes.txt").write_text("not committed")
    locked = w.worktree("locked")
    w.git("worktree", "lock", str(locked))
    gone = w.worktree("gone")
    shutil.rmtree(gone)
    # a worktree outside .local/integrate whose directory is gone too: not the cleanup's, its registration stays
    gone_elsewhere = w.base / "gone-elsewhere"
    w.git("worktree", "add", "-q", "--detach", str(gone_elsewhere), "main")
    shutil.rmtree(gone_elsewhere)
    target = w.base / "venv-target"
    target.mkdir()
    (target / "keep.txt").write_text("the link's target stays")
    venv = w.worktree("venv")
    (venv / ".venv").symlink_to(target)
    odd = w.worktree("-dash\nnewline")
    # an ignored entry is dirty: `git worktree remove` without --force would delete ignored files
    (w.repo / ".git/info/exclude").write_text("build/\n")
    ignored = w.worktree("ignored")
    (ignored / "build").mkdir()
    (ignored / "build/out").write_text("an ignored build product")
    # worktrees on branches outside the candidate prefixes: the branch goes with -d when merged, never otherwise
    w.git("branch", "task/merged-here")
    on_merged = w.repo / ".local/integrate/on-merged"
    w.git("worktree", "add", "-q", str(on_merged), "task/merged-here")
    w.git("branch", "task/open-here")
    on_open = w.repo / ".local/integrate/on-open"
    w.git("worktree", "add", "-q", str(on_open), "task/open-here")
    w.git("commit", "-q", "--allow-empty", "-m", "not merged", cwd=on_open)
    # a HEAD git cannot read: the commit's object is gone ("Not a valid commit name")
    lost = w.worktree("lost", commit=True)
    sha = w.git("rev-parse", "HEAD", cwd=lost)
    os.remove(w.repo / ".git/objects" / sha[:2] / sha[2:])
    # branches: merged and free, merged but checked out elsewhere, not merged
    w.git("branch", "cand/done")
    w.git("branch", "cand/held")
    w.git("worktree", "add", "-q", str(w.base / "elsewhere"), "cand/held")
    w.git("branch", "cand/open", w.git("rev-parse", "HEAD", cwd=unmerged))
    w.git("branch", "task/other")  # not a candidate prefix: never listed
    # a tag of the same name makes a branch name ambiguous (git's short form is then heads/cand/...)
    w.git("branch", "cand/amb")
    w.git("tag", "cand/amb")
    w.git("tag", "cand/held")

    before = w.listing()
    refs = w.git("for-each-ref")
    dry = w.run("--name", "named", "--name", "on-open", check_rc=0)
    assert w.listing() == before, "the dry run changed files"
    assert w.git("for-each-ref") == refs, "the dry run changed refs"
    out = dry.stdout
    assert "would remove" in line_of(out, "/integrate/merged ")
    assert "kept: not contained in main" in line_of(out, "/integrate/unmerged ")
    assert "would remove" in line_of(out, "/integrate/named ")
    assert "kept: dirty (1)" in line_of(out, "/integrate/dirty ")
    assert "kept: locked" in line_of(out, "/integrate/locked ")
    assert "would be pruned" in line_of(out, "/integrate/gone ")
    assert "would remove" in line_of(out, "/integrate/venv ")
    assert "would remove" in line_of(out, "/integrate/-dash?newline ")
    assert "kept: dirty (1)" in line_of(out, "/integrate/ignored ")
    assert "would delete (-d)" in line_of(out, "branch task/merged-here ")
    assert "kept: not contained in main" in line_of(out, "branch task/open-here ")
    lost_row = line_of(out, "/integrate/lost ")
    assert "merged=unknown" in lost_row and "kept" in lost_row, lost_row
    assert "would delete (-d)" in line_of(out, "branch cand/done ")
    assert "would delete (-d)" in line_of(out, "branch cand/amb ")
    assert "kept: checked out in" in line_of(out, "branch cand/held ")
    assert "kept: not contained in main" in line_of(out, "branch cand/open ")
    assert "branch task/other" not in out
    assert "dry run: nothing changed" in out
    assert re.search(r"free space on \S+: before [0-9.]+[KMGTP]?B, after [0-9.]+[KMGTP]?B", out), out

    applied = w.run("--apply", "--name", "named", "--name", "on-open", check_rc=0)
    out = applied.stdout
    for gone_path in (merged, named, venv, odd, on_merged, on_open):
        assert not gone_path.exists(), f"{gone_path} still there\n{out}"
    for kept in (unmerged, dirty, locked, lost, ignored):
        assert kept.exists(), f"{kept} removed\n{out}"
    assert (ignored / "build/out").exists()
    assert (dirty / "notes.txt").exists()
    assert (target / "keep.txt").read_text() == "the link's target stays"
    listed = w.git("worktree", "list", "--porcelain")
    assert "/integrate/gone" not in listed, "the gone directory was not pruned"
    assert str(gone_elsewhere) in listed, "a missing worktree outside .local/integrate was pruned"
    branches = w.git("branch", "--format=%(refname:lstrip=2)").split("\n")
    assert "cand/done" not in branches and "cand/held" in branches and "cand/open" in branches, branches
    assert "cand/amb" not in branches and "cand/amb" in w.git("tag"), branches
    assert "task/other" in branches and "main" in branches
    assert "task/merged-here" not in branches and "task/open-here" in branches, branches
    assert not w.sudo_log.exists(), "part 1 used sudo"

    # a named worktree that is dirty, or not found: refused, the rest goes on, exit 1
    refused = w.run("--apply", "--name", "dirty", "--name", "nothing-of-that-name", check_rc=1)
    assert "REFUSED (named): dirty" in line_of(refused.stdout, "/integrate/dirty ")
    assert "REFUSED" in line_of(refused.stdout, "nothing-of-that-name")
    assert dirty.exists()
    # a named branch that is not merged: -d only, refused
    w.run("--name", "cand/open", check_rc=1)
    w.run("--apply", "--name", "cand/open", check_rc=1)
    assert "cand/open" in w.git("branch", "--format=%(refname:lstrip=2)")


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
    w.run("--apply", check_rc=0)
    assert not merged.exists()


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
    assert "would remove" in line_of(out, ".verify.abcd1234 ")
    assert "younger than a day" in line_of(out, ".verify.efgh5678 ")
    assert "would remove" in line_of(out, "aaaaaaaa/tmp ")
    assert "session blocked" in line_of(out, "bbbbbbbb/tmp ")
    assert "not a job directory" in line_of(out, "/jobs/not-a-job ")
    assert ".git/sub" not in out and ".relay" not in out

    w.run("workers", "--apply", "--keep", "clone-keep", check_rc=0)
    for gone in (venv_a, tofu_a, tofu_wt, old_verify, done_tmp):
        assert not gone.exists(), f"{gone} still there"
    assert (target / "file").exists(), "clone-c's kept tofu-check link points at clone-b's .venv: it stays"
    assert not (wt / ".venv").is_symlink(), "the link stays"
    for kept in (deep, live, keep, dash, newline, new_verify, relay, live_tmp, odd_job, a / "clone-a/.git/sub/.venv"):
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
