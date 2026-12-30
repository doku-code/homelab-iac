#!/usr/bin/env python3
"""Offline: scripts/deploy-preflight.py and its Makefile hook (#1089).

Everything happens in temporary repositories under the run's scratch directory: a main branch, a stand-in
refs/remotes/origin/main (no remote, no network), the gate's stamps and record of integrations written as
scripts/lead-integrate.sh and scripts/lead-worktrees.sh write them, real processes (sleep) for a running integration.
The Makefile hook runs through `make` in a copy of the Makefile committed into such a repository, with probe targets
appended to the copy; nothing is deployed and no recipe of the real Makefile runs.

Not covered: a checkout whose /proc hides its own ancestors (the sub-make marker is then not found and the sub-make
checks again, which is the safe side).

The merge gate's sandbox shows processes only in /proc (no /proc/stat, no /proc/locks): the cases that need a live
process's start time expect what that /proc allows, and the same decisions are tested on synthetic /proc trees, so
they run the same inside the gate and outside it.
"""
from __future__ import annotations

import fcntl
import importlib.util
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.append(str(ROOT / "tests/fixtures"))  # last: nothing there shadows another module
import scratch  # noqa: E402 - one temporary directory for the run, removed when it ends (TASK-112)
import reaper  # noqa: E402 - every process the run starts ends with it (TASK-122)

TMP = Path(os.path.realpath(scratch.install(Path(__file__).stem)))
SCRIPT = ROOT / "scripts/deploy-preflight.py"
ENV = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "MAKE", "MFLAGS")) and not k.endswith("_APPROVED")
       and not k.startswith("DEPLOY_")}
ENV.update(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid", GIT_COMMITTER_NAME="t",
           GIT_COMMITTER_EMAIL="t@example.invalid", GIT_CONFIG_NOSYSTEM="1", HOME=str(TMP), LC_ALL="C")
SLEEPERS: list[subprocess.Popen] = []
_spec = importlib.util.spec_from_file_location("deploy_preflight", SCRIPT)
preflight = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(preflight)  # its functions, for the cases a test cannot make with a real /proc
try:  # a full /proc: the boot time a process's start time is counted from
    START_TIMES = any(line.startswith("btime ") for line in Path("/proc/stat").read_text().splitlines())
except OSError:
    START_TIMES = False
UNKNOWN = "cannot be established (no pid, or no start time to tell it from a reused pid)"


class Repo:
    """A checkout with main, origin/main, a stamp for HEAD and an integrated record."""

    count = 0

    def __init__(self, files: dict[str, str] | None = None):
        Repo.count += 1
        self.work = TMP / f"repo{Repo.count}"
        self.work.mkdir()
        self.git("init", "-q", "-b", "main")
        base = {".gitignore": ".local/\nignored/\n*.log\n", "docs/guide.md": "one\n", "scripts/run.sh": "echo\n"}
        for name, text in {**base, **(files or {})}.items():
            self.write(name, text)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "one")
        self.first = self.head()
        self.gate = self.work / ".local/merge-gate"
        self.gate.mkdir(parents=True)
        self.publish("wp/1-first")

    def git(self, *args: str, check=True) -> str:
        done = subprocess.run(["git", "-C", str(self.work), *args], capture_output=True, text=True, env=ENV)
        assert not check or done.returncode == 0, (args, done.stderr)
        return done.stdout.strip()

    def write(self, name: str, text: str) -> Path:
        path = self.work / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def head(self) -> str:
        return self.git("rev-parse", "HEAD")

    def commit(self, name="docs/guide.md", text=None, message="change") -> str:
        self.write(name, text or f"{time.time_ns()}\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)
        return self.head()

    def stamp(self, commit=None, **fields) -> Path:
        sha = commit or self.head()
        values = {"sha": sha, "tree": self.git("rev-parse", f"{sha}^{{tree}}"), "ref": "wp/1-first",
                  "source": sha, "base": "-", "date": "2026-12-30T10:00:00Z", "checks": "4", "summary": "ok"}
        values.update(fields)
        path = self.gate / f"{sha}.ok"
        path.write_text("".join(f"{k}={v}\n" for k, v in values.items() if v is not None))
        return path

    def record(self, *rows: tuple) -> None:
        with open(self.gate / "worktrees.tsv", "a") as handle:
            for row in rows:
                handle.write("\t".join(str(f) for f in row) + "\n")

    def integration(self, ref: str, outcome: str | None = "integrated", pid="999999", when=None, path=None) -> str:
        path = path or f"{self.work}/.local/integrate/{ref.replace('/', '-')}-{time.time_ns()}"
        when = when or int(time.time())
        self.record((when, path, "running", "candidate", ref, self.head(), "-", "1", pid))
        if outcome:
            self.record((when + 1, path, outcome, "-", "-", "-", self.head(), "-", "-"))
        return path

    def publish(self, ref: str) -> str:
        """main merged, gated, recorded integrated and pushed: the state a deployment is meant to start from."""
        sha = self.head()
        self.stamp(sha, ref=ref)
        self.integration(ref)
        self.git("update-ref", "refs/remotes/origin/main", sha)
        return sha

    def run(self, revision="", reviewed="", expect="", checked="", goals="observability-configure", where=None,
            env=None, extra=()):
        args = [sys.executable, "-I", str(SCRIPT), f"--repo={where or self.work}", f"--goals={goals}",
                f"--revision={revision}", f"--reviewed-in={reviewed}", f"--expect={expect}", f"--checked={checked}",
                *extra]
        return subprocess.run(args, capture_output=True, text=True, env=env or ENV, timeout=120)

    def log(self) -> list[str]:
        path = self.work / ".local/deploy/preflight.log"
        return path.read_text().splitlines() if path.exists() else []


def allowed(done, sha: str, *words: str) -> str:
    assert done.returncode == 0, (done.returncode, done.stdout, done.stderr)
    lines = done.stdout.splitlines()
    assert len(lines) == 1 and lines[0].split()[:2] == ["PASS", sha], done.stdout
    for word in words:
        assert word in done.stderr, (word, done.stderr)
    assert "REFUSED" not in done.stderr, done.stderr
    return done.stderr


def refused(done, *words: str) -> str:
    assert done.returncode == 1, (done.returncode, done.stdout, done.stderr)
    assert done.stdout == "REFUSED\n", done.stdout
    assert "deploy-preflight: REFUSED: " in done.stderr, done.stderr
    for word in words:
        assert word in done.stderr, (word, done.stderr)
    return done.stderr


def sleeper() -> subprocess.Popen:
    proc = subprocess.Popen(["sleep", "300"])
    SLEEPERS.append(proc)
    return proc


def test_default_main():
    r = Repo()
    sha = r.head()
    err = allowed(r.run(), sha, f"ok {sha[:12]} (main; gated 2026-12-30T10:00:00Z, merged wp/1-first); an integration "
                  "that died before it was recorded is seen only by DEPLOY_EXPECT")
    assert err.count("\n") == 1, err  # one line
    assert "seen only by DEPLOY_EXPECT" not in r.run(expect=r.first[:12]).stderr
    line = r.log()[0]  # the first decision; the second (with DEPLOY_EXPECT) follows it
    fields = line.split("\t")
    assert fields[1:] == ["goals=observability-configure", f"commit={sha}", "mode=main", "expect=-", "allowed"], fields


def test_rule1_clean_checkout():
    r = Repo()
    sha = r.head()
    r.write("docs/guide.md", "changed\n")
    refused(r.run(), "1 tracked file(s) modified or staged (docs/guide.md)")
    r.git("checkout", "--", "docs/guide.md")
    r.write("docs/new.md", "new\n")
    r.git("add", "docs/new.md")
    refused(r.run(), "modified or staged (docs/new.md)")
    r.git("rm", "-q", "--cached", "docs/new.md")
    refused(r.run(), "1 untracked file(s) in directories Git tracks (docs/new.md)")
    (r.work / "docs/new.md").unlink()
    r.write("scripts/sub/deep.sh", "x\n")  # a new directory inside a tracked one
    refused(r.run(), "untracked file(s) in directories Git tracks (scripts/sub/)")
    shutil.rmtree(r.work / "scripts/sub")
    r.write("docs/debug.log", "ignored\n")  # ignored: not deployed by Git's rules, not refused
    r.write("ignored/x", "ignored\n")
    allowed(r.run(), sha)
    r.write("shots/one.png", "x")  # an untracked top-level directory Git knows nothing of: a note
    r.write("notes.txt", "x")
    err = allowed(r.run(), sha, "NOTE untracked top-level entries Git knows nothing of, not deployed: ")
    assert "shots/" in err and "notes.txt" in err, err
    r.write("docs/guide.md", "changed\n")  # the note does not hide a refusal
    refused(r.run(), "modified or staged")
    r.git("checkout", "--", "docs/guide.md")
    # a file git status does not show: assume-unchanged or skip-worktree, changed or not
    for flag in ("--assume-unchanged", "--skip-worktree"):
        r.git("update-index", flag, "docs/guide.md")
        refused(r.run(), "1 tracked file(s) marked assume-unchanged or skip-worktree (docs/guide.md)")
        r.write("docs/guide.md", "hidden change\n")
        assert "guide.md" not in r.git("status", "--porcelain"), "git status shows nothing"
        refused(r.run(), "marked assume-unchanged or skip-worktree")
        r.git("update-index", flag.replace("--", "--no-"), "docs/guide.md")
        r.git("checkout", "--", "docs/guide.md")
    allowed(r.run(), sha)
    # a configured fsmonitor hook is never asked (it could report nothing changed): core.fsmonitor=false
    canary = TMP / f"fsmonitor-{time.time_ns()}"
    hook = r.write(".git/fsmonitor-hook", f"#!/bin/sh\ntouch {canary}\nexit 1\n")
    hook.chmod(0o755)
    r.git("config", "core.fsmonitor", str(hook))
    allowed(r.run(), sha)
    assert not canary.exists(), "the fsmonitor hook ran"
    r.git("config", "--unset", "core.fsmonitor")


def test_rule2_main_merged_and_pushed():
    r = Repo()
    sha = r.head()
    r.git("switch", "-q", "-c", "other")
    refused(r.run(), "HEAD is refs/heads/other, not main")
    r.git("switch", "-q", "--detach", "main")
    refused(r.run(), "HEAD is detached, not main", "DEPLOY_REVISION")
    r.git("switch", "-q", "main")
    ahead = r.commit()
    r.stamp(ahead)
    r.integration("wp/2-ahead")
    refused(r.run(), f"main {ahead[:12]} is not origin/main {sha[:12]} (not pushed yet)")
    r.git("update-ref", "refs/remotes/origin/main", ahead)
    allowed(r.run(), ahead)
    r.git("reset", "-q", "--hard", sha)
    refused(r.run(), "(behind it)")
    r.git("update-ref", "-d", "refs/remotes/origin/main")
    refused(r.run(), "refs/remotes/origin/main does not exist here")


def test_rule3_stamp():
    r = Repo()
    sha = r.head()
    stamp = r.gate / f"{sha}.ok"
    stamp.unlink()
    refused(r.run(), f"{sha[:12]} has no merge-gate stamp", "scripts/lead-integrate.sh")
    r.stamp(sha, tree="0" * 40)
    refused(r.run(), "is for another tree than")
    r.stamp(sha, tree=None)
    refused(r.run(), "holds no tree= line")
    r.stamp(sha)
    stamp.write_text(stamp.read_text() + f"tree={'1' * 40}\n")  # a second tree= line: not HEAD's alone
    refused(r.run(), "is for another tree than")
    r.stamp(sha, **{"sha": "f" * 40})
    refused(r.run(), "names another commit (sha=)")
    stamp.write_bytes(b"sha=" + sha.encode() + b"\ntree=\xff\n")
    refused(r.run(), "is not UTF-8 text")
    stamp.unlink()
    stamp.mkdir()
    refused(r.run(), "is not a regular file")
    stamp.rmdir()
    good = r.stamp(sha)
    real = good.rename(r.gate / "elsewhere")
    stamp.symlink_to(real)
    refused(r.run(), "is not a regular file")
    stamp.unlink()
    r.stamp(sha)
    allowed(r.run(), sha)
    # found beside the common directory, as .githooks/pre-push finds it: from a worktree of the checkout
    wt = TMP / f"wt-{time.time_ns()}"
    r.git("worktree", "add", "-q", "--detach", str(wt), sha)
    allowed(r.run(revision=sha, where=wt), sha, "(pinned; gated")
    assert not (wt / ".local").exists(), "nothing written in the worktree"


def test_rule4_latest_integration():
    r = Repo()
    sha = r.head()
    records = r.gate / "worktrees.tsv"
    r.integration("wp/7-broken", "failed: unit tests")
    err = refused(r.run(), "the latest integration, of wp/7-broken (#1), ended failed: unit tests",
                  "main does not hold wp/7-broken (#1)", "DEPLOY_REVISION")
    r.integration("wp/7-broken", "interrupted")
    refused(r.run(), "ended interrupted")
    live = sleeper()
    r.integration("wp/8-now", None, pid=live.pid)
    refused(r.run(), *(("an integration of wp/8-now (#1) is still running", "wait for its result line") if START_TIMES
                       else (f"of wp/8-now (#1), is recorded running, and whether its process {live.pid} still runs",
                             UNKNOWN)))
    r.integration("wp/8-reused", None, pid=live.pid, when=int(time.time()) - 3600)  # its pid, started after the line
    refused(r.run(), *(("of wp/8-reused (#1), ended without a result (its process", "is gone") if START_TIMES
                       else ("of wp/8-reused (#1), is recorded running", UNKNOWN)))
    gone = subprocess.Popen(["true"])
    gone.wait()
    r.integration("wp/9-gone", None, pid=gone.pid)
    refused(r.run(), "of wp/9-gone (#1), ended without a result")
    r.integration("wp/9-nopid", None, pid="-")
    refused(r.run(), UNKNOWN)
    # an integrated one later: allowed; released and gone after it change nothing
    path = r.integration("wp/10-good")
    r.record((int(time.time()), path, "released", "-", "-", "-", sha, "-", "-"),
             (int(time.time()), path, "gone", "-", "-", "-", "-", "-", "-"))
    allowed(r.run(), sha)
    # other paths' lines after it (a review worktree prepared, failing) are not integrations
    other = f"{r.work}/.local/integrate/review"
    r.record((int(time.time()), other, "prepared", "review", "wp/11", "-", "-", "11", "1"),
             (int(time.time()), other, "failed: prepare: interrupted", "review", "wp/11", "-", "-", "11", "1"))
    allowed(r.run(), sha)
    # a malformed line before the latest integration is superseded by it; after it, it is a refusal
    r.record(("garbage",))
    refused(r.run(), "has a malformed line after the latest integration")
    r.integration("wp/12-good")
    allowed(r.run(), sha)
    records.write_text(records.read_text() + "123\t/x\trunning")  # a partial last line
    refused(r.run(), "malformed line after the latest integration")
    # a later integration of the same path after a prepare: the prepare starts a new generation
    records.write_text("")
    refused(r.run(), "holds no integration")
    path = r.integration("wp/13", None, pid=gone.pid)
    r.record((int(time.time()), path, "prepared", "review", "-", "-", "-", "-", "1"),
             (int(time.time()), path, "integrated", "-", "-", "-", sha, "-", "-"))
    refused(r.run(), "of wp/13 (#1), ended without a result")
    records.unlink()
    refused(r.run(), "no record of integrations")
    real = TMP / f"records-{time.time_ns()}"
    real.write_text("")
    records.symlink_to(real)
    refused(r.run(), "is a symbolic link")
    # undecodable lines are malformed lines: superseded by a later integration, refused after the latest
    records.unlink()
    records.write_bytes(b"\xff\n")
    refused(r.run(), "holds no integration")
    r.integration("wp/16")
    allowed(r.run(), sha)
    with open(records, "ab") as handle:
        handle.write(b"1\t/x\t\xffrunning\tcandidate\t-\t-\t-\t-\t1\n")
    refused(r.run(), "has a malformed line after the latest integration")
    r.integration("wp/17")
    allowed(r.run(), sha)
    with open(records, "ab") as handle:  # an overlong line, then the end
        handle.write(b"9" * 20000 + b"\n")
    refused(r.run(), "has a malformed line after the latest integration")
    # an overlong line whose tail reads like a result: the whole line is malformed, its tail is no outcome
    path = r.integration("wp/17b", None, pid=gone.pid)
    with open(records, "ab") as handle:
        handle.write(b"1" * 8193 + "\t".join(["1", path, "integrated", "-", "-", "-", sha, "-", "-"]).encode() + b"\n")
    refused(r.run(), "has a malformed line after the latest integration")
    # no cap on the file: 6 MiB of old lines, then the latest integration
    old = "\t".join(["1", "/old", "released", "-", "-", "-", "-", "-", "-"]) + "\n"
    records.write_text(old * (6 * 1024 * 1024 // len(old)))
    path = r.integration("wp/18")
    allowed(r.run(), sha)
    # the real order after a pass whose release failed: integrated, then release-failed
    r.record((int(time.time()), path, "release-failed: worktree remove failed", "-", "-", "-", sha, "-", "-"))
    allowed(r.run(), sha)
    del err


def test_rule4_process_on_a_reduced_proc():
    """A recorded running integration, judged on synthetic /proc trees: a full one, and one with process directories
    only (the merge gate's sandbox, ProcSubset=pid), where a live process is neither gone nor running but unknown."""
    fake = TMP / f"proc-{time.time_ns()}"
    (fake / "4242").mkdir(parents=True)
    boot, ticks = 1_800_000_000, os.sysconf("SC_CLK_TCK")
    def started(after_boot: int) -> None:  # /proc/<pid>/stat: field 22 is the start time in clock ticks
        rest = ["S", "1"] + ["0"] * 17 + [str(after_boot * ticks)] + ["0"] * 10
        (fake / "4242/stat").write_text(f"4242 (bash) {' '.join(rest)}\n")
    started(100)
    (fake / "stat").write_text(f"cpu  1 2 3\nbtime {boot}\nprocesses 9\n")
    alive = preflight.process_alive
    assert alive("4242", boot + 200, fake) is True  # started before its line: the one that wrote it
    assert alive("4242", boot + 50, fake) is False  # started after its line: a reused pid
    assert alive("4243", boot + 200, fake) is False  # no such process: gone
    assert alive("-", boot + 200, fake) is None
    (fake / "stat").write_text("cpu  1 2 3\n")  # no btime line
    assert alive("4242", boot + 200, fake) is None
    (fake / "stat").unlink()  # processes only
    assert alive("4242", boot + 200, fake) is None
    assert alive("4242", boot + 50, fake) is None
    assert alive("4243", boot + 200, fake) is False  # gone is still gone
    (fake / "4242/stat").unlink()
    (fake / "4242/stat").mkdir()  # unreadable: not gone
    assert alive("4242", boot + 200, fake) is None
    # the decision on such a /proc: refused as unknown, never taken for running or gone
    r = Repo()
    r.integration("wp/20-live", None, pid=4242, when=boot + 200)
    original = preflight.process_alive
    try:
        preflight.process_alive = lambda pid, since: original(pid, since, fake)
        try:
            preflight.check_integration(r.gate / "worktrees.tsv")
        except preflight.Refused as refusal:
            assert "of wp/20-live (#1), is recorded running, and whether its process 4242 still runs" in refusal.message
            assert UNKNOWN in refusal.message and "main does not hold it" in refusal.message, refusal.message
        else:
            raise AssertionError("a process of unknown start time passed")
    finally:
        preflight.process_alive = original


def test_rule4_integration_lock():
    r = Repo()
    sha = r.head()
    lock = r.gate / ".integrate.lock"
    lock.touch()
    allowed(r.run(), sha)  # the file alone: no integration
    holder = subprocess.Popen([sys.executable, "-c", "import fcntl, sys, time; f = open(sys.argv[1], 'a'); "
                               "fcntl.flock(f, fcntl.LOCK_EX); print('held', flush=True); time.sleep(300)", str(lock)],
                              stdout=subprocess.PIPE, text=True)
    SLEEPERS.append(holder)
    assert holder.stdout.readline() == "held\n"
    refused(r.run(), f"an integration is running: process {holder.pid} holds", "Wait for lead-integrate.sh's result line")
    fd = os.open(lock, os.O_RDONLY)  # the check only reads: the lock stays free for the integration once it is let go
    try:
        holder.kill()
        holder.wait()
        allowed(r.run(), sha)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)  # takes it: nothing of the check holds it
    finally:
        os.close(fd)
    allowed(r.run(revision=sha), sha)  # the pin does not ask point 4
    # the kernel's list, and the fallback without /proc/locks (the gate's sandbox), with synthetic /proc trees
    info = os.lstat(lock)
    key = f"{os.major(info.st_dev):02x}:{os.minor(info.st_dev):02x}:{info.st_ino}"
    fake = TMP / f"proc-{time.time_ns()}"
    (fake / "self/fdinfo").mkdir(parents=True)
    (fake / "locks").write_text(f"1: FLOCK  ADVISORY  WRITE 4242 {key} 0 EOF\n1: -> FLOCK  ADVISORY  WRITE 99 {key} 0 EOF\n")
    assert preflight.flock_holder(lock, fake) == 4242
    # by inode alone: another device number (btrfs shows another one than stat), and through a link to the lock
    (fake / "locks").write_text(f"1: FLOCK  ADVISORY  WRITE 4343 00:2f:{info.st_ino} 0 EOF\n")
    assert preflight.flock_holder(lock, fake) == 4343
    link = TMP / f"lock-link-{time.time_ns()}"
    link.symlink_to(lock)
    assert preflight.flock_holder(link, fake) == 4343
    (fake / "locks").write_text(f"1: FLOCK  ADVISORY  WRITE 4343 {key}0 0 EOF\n")  # another inode
    assert preflight.flock_holder(lock, fake) is None
    (fake / "locks").write_text(f"1: -> FLOCK  ADVISORY  WRITE 99 {key} 0 EOF\n")  # a waiter only
    assert preflight.flock_holder(lock, fake) is None
    (fake / "locks").write_text(f"1: POSIX  ADVISORY  WRITE 4242 {key} 0 EOF\n2: FLOCK  ADVISORY  WRITE 7 00:00:1 0 EOF\n")
    assert preflight.flock_holder(lock, fake) is None
    (fake / "locks").unlink()
    (fake / "77/fdinfo").mkdir(parents=True)
    (fake / "77/fdinfo/9").write_text(f"pos:\t0\nflags:\t02\nlock:\t1: FLOCK  ADVISORY  WRITE 77 {key} 0 EOF\n")
    assert preflight.flock_holder(lock, fake) == 77
    (fake / "77/fdinfo/9").write_text("pos:\t0\n")
    assert preflight.flock_holder(lock, fake) is None
    shutil.rmtree(fake / "self")
    for case in ("no own fdinfo", "locks unreadable"):
        if case == "locks unreadable":
            (fake / "locks").mkdir()
        try:
            preflight.flock_holder(lock, fake)
        except preflight.Refused as refusal:
            assert "whether an integration is running cannot be established" in refusal.message, refusal.message
        else:
            raise AssertionError(f"{case}: no refusal")


def test_rule5_expect():
    r = Repo()
    first = r.head()
    r.git("switch", "-q", "-c", "wp/2-feature")
    feature = r.commit(message="feature")
    r.git("switch", "-q", "main")
    r.git("merge", "-q", "--no-ff", "-m", "merge", "wp/2-feature")
    sha = r.head()
    r.stamp(sha, ref="wp/2-feature", source=feature)
    r.integration("wp/2-feature")
    r.git("update-ref", "refs/remotes/origin/main", sha)
    allowed(r.run(expect="wp/2-feature"), sha)
    allowed(r.run(expect=f"{first[:12]} {feature}"), sha)
    r.git("branch", "-q", "-D", "wp/2-feature")  # gone after the merge: the stamp's ref still names it
    allowed(r.run(expect="wp/2-feature"), sha)
    allowed(r.run(expect="refs/heads/wp/2-feature"), sha)
    allowed(r.run(expect=feature[:9]), sha)
    # a name that resolves is judged by its commit alone: wp/2-feature moved on after its integration (#1089 review)
    r.git("branch", "-q", "wp/2-feature", feature)
    later = r.commit(message="later on the same branch")
    r.git("branch", "-q", "-f", "wp/2-feature", later)
    r.git("reset", "-q", "--hard", sha)
    refused(r.run(expect="wp/2-feature"), f"resolves to {later[:12]}, which HEAD does not contain")
    refused(r.run(expect=later[:12]), "which HEAD does not contain")
    r.git("branch", "-q", "-D", "wp/2-feature")
    r.stamp(sha, ref="wp/2-feature", source="abcdef" * 6 + "abcd")  # a source= this clone does not hold: the stamp alone
    allowed(r.run(expect="ABCDEFabcd"), sha)
    refused(r.run(expect="abcdef0"), "DEPLOY_EXPECT abcdef0 does not resolve")
    r.stamp(sha, ref="wp/2-feature", source=feature)
    refused(r.run(expect="wp/3-other"), "DEPLOY_EXPECT wp/3-other does not resolve", "not the revision that holds it")
    r.git("switch", "-q", "-c", "wp/4-side", first)
    side = r.commit(message="side")
    r.git("switch", "-q", "main")
    refused(r.run(expect=f"wp/2-feature wp/4-side"), f"resolves to {side[:12]}, which HEAD does not contain")
    refused(r.run(expect=side[:12]), "which HEAD does not contain")
    refused(r.run(expect="-x"), "DEPLOY_EXPECT word '-x' is not a ref or a commit")
    refused(r.run(expect="main~1"), "is not a ref or a commit")
    lines = r.log()
    assert [line.split("\t")[4] for line in lines[-2:]] == ["expect=(not a ref)"] * 2, lines[-2:]
    assert lines[-4].split("\t")[4] == "expect=wp/2-feature wp/4-side", lines[-4]
    assert all(len(line.split("\t")) == 6 for line in lines), lines


def test_pinned_revision():
    r = Repo()
    old = r.head()
    new = r.commit()
    r.publish("wp/5-new")
    refused(r.run(revision=old[:11]), "at least 12 hex digits")
    refused(r.run(revision="g" * 12), "at least 12 hex digits")
    refused(r.run(revision=old[:12]), f"HEAD is {new[:12]}, not DEPLOY_REVISION {old[:12]}")
    allowed(r.run(revision=new), new, "(pinned; gated")  # the current main, pinned: allowed too
    # a way back: an earlier main, gated, detached; the latest integration may have failed
    r.integration("wp/6-broken", "failed: gate")
    r.git("switch", "-q", "--detach", old)
    allowed(r.run(revision=old[:12]), old, f"ok {old[:12]} (pinned; gated")
    refused(r.run(revision=old[:12], expect="wp/5-new"), "DEPLOY_EXPECT wp/5-new")
    r.write("docs/guide.md", "dirty\n")
    refused(r.run(revision=old[:12]), "modified or staged")
    r.git("checkout", "--", "docs/guide.md")
    # a reviewed candidate before its merge (#988): never gated; only with the work package that reviewed it
    r.git("switch", "-q", "-c", "wp/7-candidate", new)
    cand = r.commit()
    refused(r.run(revision=cand), f"DEPLOY_REVISION {cand[:12]}: {cand[:12]} has no merge-gate stamp",
            "DEPLOY_REVIEWED_IN=<work package>")
    err = allowed(r.run(revision=cand, reviewed="988"), cand, f"did NOT pass the merge gate", "reviewed in #988",
                  "(reviewed-candidate #988; NOT gated)")
    r.stamp(cand)  # gated (a candidate's own gate) but not in origin/main: still a candidate
    refused(r.run(revision=cand), f"{cand[:12]} is not in origin/main")
    allowed(r.run(revision=cand, reviewed="988", expect=new[:12]), cand, "NOT gated")
    refused(r.run(revision=cand, reviewed="988", expect="wp/6-broken"), "DEPLOY_EXPECT wp/6-broken")
    refused(r.run(reviewed="988"), "DEPLOY_REVIEWED_IN is used only with DEPLOY_REVISION")
    refused(r.run(revision=cand, reviewed="#988"), "the number of the work package")
    modes = [line.split("\t")[3] for line in r.log()]
    assert "mode=pinned" in modes and "mode=reviewed-candidate #988" in modes, modes
    del err


def test_incident():
    """2026-12-29: a candidate's gate failed; the clean, gated, pushed earlier main was deployed anyway."""
    r = Repo()
    earlier = r.head()
    r.integration("wp/503-gate", "failed: merge gate")
    refused(r.run(goals="observability-configure"), "the latest integration, of wp/503-gate (#1), ended failed: "
            "merge gate: main does not hold wp/503-gate (#1)")
    refused(r.run(expect="wp/503-gate"), "of wp/503-gate")
    allowed(r.run(revision=earlier), earlier, f"ok {earlier[:12]} (pinned; gated")
    outcomes = [line.split("\t")[5] for line in r.log()]
    assert outcomes[0].startswith("refused: the latest integration, of wp/503-gate") and outcomes[-1] == "allowed", \
        outcomes


def test_fail_safe():
    r = Repo()
    sha = r.head()
    no_git = TMP / f"empty-{time.time_ns()}"
    no_git.mkdir()
    refused(r.run(env={**ENV, "PATH": str(no_git)}), "git is not on PATH")
    plain = TMP / f"plain-{time.time_ns()}"
    (plain / ".local").mkdir(parents=True)
    refused(r.run(where=plain), "git rev-parse failed")
    logged = (plain / ".local/deploy/preflight.log").read_text()  # before the stamps are found: the checkout's own
    assert logged.count("\n") == 1 and "refused: git rev-parse failed" in logged, logged
    refused(r.run(where=plain, extra=["--unknown"]), "called wrongly")
    assert (plain / ".local/deploy/preflight.log").read_text().count("\n") == 2
    refused(r.run(extra=["--unknown"]), "the preflight was called wrongly")
    assert r.run(env={**ENV, "GIT_DIR": str(plain)}).returncode == 0, "the caller's GIT_* variables are not used"
    # a pass that cannot be recorded is a refusal
    (r.work / ".local/deploy").mkdir(parents=True, exist_ok=True)
    log = r.work / ".local/deploy/preflight.log"
    log.unlink(missing_ok=True)  # the refusals above were recorded
    log.symlink_to(TMP / "elsewhere.log")
    refused(r.run(), "the decision could not be recorded")
    assert not (TMP / "elsewhere.log").exists()
    log.unlink()
    allowed(r.run(), sha)
    # a marker that is not of an enclosing Make process is no pass: this test is not make
    r.integration("wp/14", "failed: x")
    refused(r.run(checked=f"{sha} {os.getpid()} 1"), "ended failed: x")
    refused(r.run(checked=f"{sha} 1 1"), "ended failed: x")


# The Makefile hook, through make, in a committed copy of the Makefile with probe targets appended.
PROBES = """
# probes of tests/deploy-preflight.py
preflight-probe:
\t@echo ran >> "$$PROBE_OUT"
preflight-outer:
\t@$(MAKE) --no-print-directory preflight-probe
preflight-move-then-inner:
\t@git commit -q --allow-empty -m moved && $(MAKE) --no-print-directory preflight-probe
"""


def make_repo(script: str | None = None) -> Repo:
    files = {"Makefile": (ROOT / "Makefile").read_text() + PROBES,
             "scripts/deploy-preflight.py": SCRIPT.read_text() if script is None else script,
             "services/windmill/targets.mk": (ROOT / "services/windmill/targets.mk").read_text()}
    return Repo(files)


def make(r: Repo, *args: str, env=None):
    out = TMP / f"probe-{time.time_ns()}"
    done = reaper.run(["make", "--no-print-directory", "-C", str(r.work), *args], capture_output=True, text=True,
                      env={**ENV, "PROBE_OUT": str(out), **(env or {})}, timeout=300)
    return done, (out.read_text().count("ran") if out.exists() else 0)


def test_makefile_hook():
    r = make_repo()
    sha = r.head()
    r.integration("wp/503-gate", "failed: merge gate")
    done, ran = make(r, "preflight-probe", "OBSERVABILITY_CONFIGURE_APPROVED=yes")
    assert done.returncode != 0 and ran == 0, (done.stdout, done.stderr)
    assert "deploy-preflight: REFUSED: the latest integration, of wp/503-gate" in done.stderr, done.stderr
    assert "refused before any recipe (OBSERVABILITY_CONFIGURE_APPROVED)" in done.stderr, done.stderr
    done, ran = make(r, "preflight-probe", env={"OBSERVABILITY_CONFIGURE_APPROVED": "yes"})  # from the environment
    assert done.returncode != 0 and ran == 0, done.stderr
    done, ran = make(r, "X_APPROVED=yes")  # the default goal is checked as well
    assert done.returncode != 0 and "REFUSED" in done.stderr, done.stderr
    assert r.log()[-1].split("\t")[1] == "goals=help", r.log()[-1]
    # inert: no approval, an approval that is not yes, the exemption alone
    for args in ((), ("X_APPROVED=no",), ("X_APPROVED=",), ("LEAD_CLEANUP_APPROVED=yes",)):
        before = len(r.log())
        done, ran = make(r, "preflight-probe", *args)
        assert done.returncode == 0 and ran == 1 and len(r.log()) == before, (args, done.stderr)
    done, ran = make(r, "preflight-probe", "LEAD_CLEANUP_APPROVED=yes", "X_APPROVED=yes")
    assert done.returncode != 0 and ran == 0, done.stderr
    # a marker given by hand at the top level is not of an enclosing make: checked anyway
    done, ran = make(r, "preflight-probe", "X_APPROVED=yes", env={"DEPLOY_PREFLIGHT_CHECKED": f"{sha} 1 1"})
    assert done.returncode != 0 and ran == 0, done.stderr
    # a value Make would expand is passed as it is, never run
    canary = TMP / f"canary-{time.time_ns()}"
    done, ran = make(r, "preflight-probe", "X_APPROVED=yes", f"DEPLOY_EXPECT=$(shell touch {canary})")
    assert done.returncode != 0 and ran == 0 and not canary.exists(), done.stderr
    # inert without the gate's records (CI, the merge gate's sandbox, a copy, a plain worktree)
    shutil.move(r.gate, TMP / f"gate-{time.time_ns()}")
    deploy_log = r.work / ".local/deploy/preflight.log"
    kept = deploy_log.read_text()
    done, ran = make(r, "preflight-probe", "X_APPROVED=yes")
    assert done.returncode == 0 and ran == 1 and deploy_log.read_text() == kept, done.stderr
    # the pin, through make
    r.gate.mkdir()
    r.stamp(sha)
    r.integration("wp/503-gate", "failed: merge gate")
    done, ran = make(r, "preflight-probe", "X_APPROVED=yes", f"DEPLOY_REVISION={sha}")
    assert done.returncode == 0 and ran == 1, done.stderr
    assert f"deploy-preflight: ok {sha[:12]} (pinned; gated" in done.stderr, done.stderr
    # a sub-make of a checked run is not checked again; one after HEAD moved is
    r.integration("wp/15")
    before = len(r.log())
    done, ran = make(r, "preflight-outer", "X_APPROVED=yes")
    assert done.returncode == 0 and ran == 1 and len(r.log()) == before + 1, (done.stderr, r.log()[before:])
    done, ran = make(r, "preflight-move-then-inner", "X_APPROVED=yes")
    assert done.returncode != 0 and ran == 0, done.stderr
    assert "is not origin/main" in done.stderr and len(r.log()) == before + 3, (done.stderr, r.log()[before:])


def refused_by_make(done, ran, *words):
    assert done.returncode != 0 and ran == 0, (done.returncode, ran, done.stdout, done.stderr)
    assert "refused before any recipe" in done.stderr, done.stderr
    for word in words:
        assert word in done.stderr, (word, done.stderr)


def test_makefile_hook_cannot_be_switched_off():
    """Review 1 of #1089: nothing given to make turns the check off; plans and `make -n` are checked as well."""
    r = make_repo()
    r.integration("wp/503-gate", "failed: merge gate")
    approve = "X_APPROVED=yes"
    for args in (("-n", approve), ("deploy_preflight_approved=", approve), ("DEPLOY_PREFLIGHT_EXEMPT=X_APPROVED", approve),
                 ("DEPLOY_PREFLIGHT_EXEMPT=%_APPROVED", approve), ("deploy_preflight_out=PASS", approve),
                 ("deploy_preflight_q=PASS", approve), ("X_APPROVED=$(Y)", "Y=yes"), ("X_APPROVED=$(if 1,yes)",)):
        refused_by_make(*make(r, "preflight-probe", *args), "deploy-preflight: REFUSED: the latest integration")
    for given in (("--eval", "X_APPROVED = yes"), ("--eval", "override X_APPROVED := yes"), ("--eval=X_APPROVED=$(Y)", "Y=yes")):
        refused_by_make(*make(r, *given, "preflight-probe"), "deploy-preflight: REFUSED: the latest integration")
    extra = TMP / f"extra-{time.time_ns()}.mk"
    extra.write_text("X_APPROVED := yes\n")
    refused_by_make(*make(r, "-f", str(extra), "-f", "Makefile", "preflight-probe"), "deploy-preflight: REFUSED")
    # the known limit: from a directory without .local/merge-gate, -f <checkout>/Makefile is not checked
    elsewhere = TMP / f"elsewhere-{time.time_ns()}"
    (elsewhere / "services/windmill").mkdir(parents=True)  # the Makefile includes it relative to where Make runs
    shutil.copy(r.work / "services/windmill/targets.mk", elsewhere / "services/windmill/targets.mk")
    out = TMP / f"probe-{time.time_ns()}"
    done = reaper.run(["make", "--no-print-directory", "-f", str(r.work / "Makefile"), "preflight-probe", approve],
                      cwd=elsewhere, capture_output=True, text=True, env={**ENV, "PROBE_OUT": str(out)}, timeout=300)
    assert done.returncode == 0 and out.exists(), done.stderr
    done, ran = make(r, "-e", "preflight-probe", approve, env={"deploy_preflight_approved": "", "DEPLOY_PREFLIGHT_EXEMPT": "%"})
    refused_by_make(done, ran, "deploy-preflight: REFUSED")
    for curdir in (str(TMP), str(r.work)):  # set from outside: refused, even when it names the checkout itself
        refused_by_make(*make(r, "preflight-probe", approve, f"CURDIR={curdir}"), "CURDIR was set from outside (command line)")
    done, ran = make(r, "preflight-probe", f"CURDIR={TMP}")  # without an approval nothing is asked
    assert done.returncode == 0 and ran == 1, done.stderr


def test_makefile_hook_on_bad_output():
    """Only a first word PASS on standard output passes: no python3, the script missing, a crash, garbled output."""
    bins = TMP / f"bin-{time.time_ns()}"
    bins.mkdir()
    for tool in ("git", "grep", "tr", "sort", "bash", "sh", "cat", "sed"):
        found = shutil.which(tool)
        if found:
            (bins / tool).symlink_to(found)
    r = make_repo()
    sha = r.head()
    allowed_run, ran = make(r, "preflight-probe", "X_APPROVED=yes")
    assert allowed_run.returncode == 0 and ran == 1, allowed_run.stderr  # the state passes
    done = reaper.run([shutil.which("make"), "--no-print-directory", "-C", str(r.work), "preflight-probe", "X_APPROVED=yes"],
                      capture_output=True, text=True, env={**ENV, "PATH": str(bins), "PROBE_OUT": str(TMP / "never")},
                      timeout=300)
    refused_by_make(done, 0)
    assert not (TMP / "never").exists(), "the recipe did not run"
    del sha
    scripts = {"missing": None, "crash": "raise RuntimeError('boom')\n", "garbled": "print('garbage PASS')\n",
               "on stderr": "import sys\nprint('PASS x', file=sys.stderr)\n", "empty": "", "lowercase": "print('pass x')\n"}
    for case, text in scripts.items():
        r = make_repo(script=text or "")
        if text is None:
            r.git("rm", "-q", "scripts/deploy-preflight.py")
            r.git("commit", "-q", "-m", "no script")
            r.publish("wp/19-no-script")
        refused_by_make(*make(r, "preflight-probe", "X_APPROVED=yes"))


def test_makefile_hook_in_a_plain_copy():
    """The real Makefile in this checkout: inert unless .local/merge-gate exists here (it does not in CI or the gate)."""
    if (ROOT / ".local/merge-gate").exists():
        print("  (this checkout holds .local/merge-gate: the plain-copy check runs in the copies above only)")
        return
    done = reaper.run(["make", "-n", "--no-print-directory", "-C", str(ROOT), "help", "X_APPROVED=yes"],
                      capture_output=True, text=True, env=ENV, timeout=120)
    assert done.returncode == 0 and "deploy-preflight" not in done.stdout + done.stderr, done.stderr


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    wanted = sys.argv[1:]
    try:
        for test in tests:
            if wanted and test.__name__ not in wanted:
                continue
            test()
            print(f"ok {test.__name__}")
    finally:
        for proc in SLEEPERS:
            proc.kill()
            proc.wait()
    print("PASS")
