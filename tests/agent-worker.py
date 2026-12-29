"""Offline: the agent worker identity cannot reach the lead's credentials by construction (TASK-048).

Checks the agent_worker role, its playbooks and the lead-side helper without touching any host.

validate.yml runs it as root in its CI container, where file modes do not bind: a worktree or a cgroup file made mode
000 stays readable, and the cases that need them unreadable would pass or fail for the wrong reason (#977, as #798).
As root, main() first becomes nobody (tests/fixtures/unprivileged.py), so every case runs as it does at the merge gate
(claude-gate) and on the workstation; nothing is skipped. The launcher itself reads a clone only as the worker
(`sudo -u`), which the sudo stub here replaces by the running account.
"""
import datetime
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.append(str(ROOT / "tests/fixtures"))  # last: nothing there shadows another module
import unprivileged  # noqa: E402 - as root, the cases run as nobody (#977, #798)

ROLE = ROOT / "ansible/roles/agent_worker"


def tasks_by_module(tasks, module):
    return [t for t in tasks if module in t]


SUDO_STUB = """\
#!/usr/bin/env bash
# Stub sudo: records its arguments, drops its options, runs the rest as the current user; with $SUDO_JUNK present,
# a bundle the "worker" writes is junk.
echo "$*" >> "$SUDO_LOG"
while [ $# -gt 0 ]; do case "$1" in -u|-g) shift 2 ;; --) shift; break ;; -*) shift ;; *) break ;; esac; done
if [ -e "$SUDO_JUNK" ] && [[ " $* " == *" bundle create "* ]]; then echo "# v2 git bundle"; echo junk; exit 0; fi
# The helper starts the worker's login shell. Here the "worker" is the current user, whose login profile is the
# host's (Debian's /etc/profile resets PATH, which would hide the stubs): same command, no login profile.
if [ "${1:-}" = bash ] && [ "${2:-}" = -lc ]; then shift 2; exec bash -c "$@"; fi
exec "$@"
"""


# Stub systemctl: the workers' slice is installed (LoadState loaded) unless $SLICE_MISSING exists (TASK-118).
SYSTEMCTL_STUB = """\
#!/usr/bin/env bash
[ "$*" = "show -p LoadState --value -- ${AGENT_WORKER_SLICE:-dokulab-workers.slice}" ] || { echo "systemctl stub: $*" >&2; exit 64; }
if [ -e "${SLICE_MISSING:-/nonexistent}" ]; then echo not-found; else echo loaded; fi
"""
# Stub systemd-run --scope: records its arguments in the sudo log, then runs what follows `--` in place.
SYSTEMD_RUN_STUB = """\
#!/usr/bin/env bash
echo "systemd-run $*" >> "$SUDO_LOG"
while [ $# -gt 0 ] && [ "$1" != -- ]; do shift; done
shift
exec "$@"
"""


def install_stubs(stubs: Path):
    for name, text in (("sudo", SUDO_STUB), ("systemctl", SYSTEMCTL_STUB), ("systemd-run", SYSTEMD_RUN_STUB)):
        (stubs / name).write_text(text)
        (stubs / name).chmod(0o755)


def transcript(home: Path, conversation: str, directory: str = "-area-clone") -> Path:
    """#687: the conversation's transcript where Claude Code keeps it (~/.claude/projects/<directory>/<id>.jsonl);
    send resumes only a conversation that has one."""
    path = Path(home) / ".claude/projects" / directory / f"{conversation}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"type": "user"}\n')
    return path


def launch_env(tmp: Path) -> dict:
    """#643: the launch lock in the test's directory (never the account's own), the shortest wait for a session the
    stub does not list (the floor), and the limits' defaults (nothing inherited from the account running the test)."""
    env = {key: "" for key in ("AGENT_WORKER_MAX_LIVE", "AGENT_WORKER_IDLE_GRACE_MINUTES", "AGENT_WORKER_MODEL",
                               "AGENT_WORKER_EFFORT")}
    return {**env, "AGENT_WORKER_LOCK": str(tmp / "lead-home/launch.lock"), "AGENT_WORKER_LAUNCH_WAIT": "5"}


def check_slice():
    """TASK-118: every command that acts as the worker runs in a scope of the workers' slice, through the lead's sudo,
    then sudo -u to the worker; without the slice installed it refuses with one line naming the role and runs nothing
    as the worker. prepare and configs need no worker command and run either way."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        stubs, area = tmp / "stubs", tmp / "area"
        stubs.mkdir()
        area.mkdir()
        install_stubs(stubs)
        (stubs / "claude").write_text('#!/usr/bin/env bash\n[ "$1" = agents ] && echo "[]"\nexit 0\n')
        (stubs / "claude").chmod(0o755)
        log = tmp / "sudo.log"
        env = {**os.environ, "HOME": str(tmp), "AGENT_WORKER_ROOT": str(area), "AGENT_WORKER_REEXEC": "1",
               "PATH": f"{stubs}:{os.environ['PATH']}", "SUDO_LOG": str(log), "SLICE_MISSING": str(tmp / "missing"),
               **launch_env(tmp)}
        helper = lambda *a, **e: subprocess.run([str(ROOT / "scripts/agent-worker.sh"), *a], env={**env, **e},  # noqa: E731
                                                capture_output=True, text=True)
        result = helper("list")
        assert result.returncode == 0 and result.stdout.strip() == "[]", result
        assert log.read_text().splitlines() == [
            "-n systemd-run --quiet --scope --expand-environment=no --slice=dokulab-workers.slice -p OOMPolicy=continue -p MemoryMax=5G -- sudo -n -u claude-worker -H bash -lc claude agents --json --all",
            "systemd-run --quiet --scope --expand-environment=no --slice=dokulab-workers.slice -p OOMPolicy=continue -p MemoryMax=5G -- sudo -n -u claude-worker -H bash -lc claude agents --json --all",
            "-n -u claude-worker -H bash -lc claude agents --json --all"], log.read_text()
        (tmp / "missing").touch()
        log.write_text("")
        for args in (("list",), ("wait", "one", "1"), ("logs", "one"), ("start", "one", "brief"), ("send", "one", "m"),
                     ("fetch", "one"), ("stop", "one"), ("remove", "one"), ("probe",)):
            result = helper(*args)
            assert result.returncode == 2 and result.stdout == "", (args, result)
            assert result.stderr == ("agent-worker: the workers' slice dokulab-workers.slice is not installed (LoadState "
                                     "'not-found'): apply the agent_worker role (make agent-worker-configure); no worker "
                                     "command runs outside the budget\n"), (args, result.stderr)
        assert log.read_text() == "", "nothing ran as the worker"
        assert helper("configs").returncode == 0, "configs acts as no worker"
        # Another slice by name (as the role's agent_worker_slice): its own cgroup path; a malformed name is refused.
        result = helper("list", AGENT_WORKER_SLICE="ci-agents.slice", SLICE_MISSING="")
        assert result.returncode == 0 and "--slice=ci-agents.slice" in log.read_text(), result
        result = helper("list", AGENT_WORKER_SLICE="../x.slice")
        assert result.returncode == 2 and "invalid slice name" in result.stderr, result
    helper = (ROOT / "scripts/agent-worker.sh").read_text()
    # The slice's cgroup as systemd nests it (a dash is a level), and the probe's check against it.
    assert 'SLICE_CGROUP+="/$_part.slice"' in helper
    probe = helper[helper.index("  probe)"):helper.index("  configs)")]
    assert 'if in_workers_slice "$cgroup"; then' in probe and "a worker command runs outside $SLICE" in probe
    assert "check_sessions || fails=$((fails + 1))" in probe
    assert helper.count('"${in_slice[@]}" sudo -n -u "$WORKER" -H') == 3, "as_worker, as_worker_t and worker_git, nothing else"
    # #1066: a kill in a worker's scope (a browser first: dokulab-browser raises its processes' scores) leaves the
    # scope and its session running; the scope's hard limit lies above the slice's MemoryHigh on agent-compute-01.
    playbook = (ROOT / "ansible/playbooks/configure-agent-compute.yml").read_text()
    high = re.search(r"^    agent_worker_slice_memory_high: (\d+)G$", playbook, re.M)
    scope_max = re.search(r"^SCOPE_MEMORY_MAX=(\d+)G$", helper, re.M)
    assert high and scope_max and int(scope_max.group(1)) > int(high.group(1)), (high, scope_max)
    assert '-p OOMPolicy=continue -p MemoryMax="$SCOPE_MEMORY_MAX" --)' in helper
    assert len(re.findall(r"(?<![\w-])sudo -n -u \"\$WORKER\"", helper)) == 3, "no other way to act as the worker"


def slice_functions(*names: str) -> str:
    """The slice's cgroup computation and the named functions, as agent-worker.sh has them (run here, not read)."""
    text = (ROOT / "scripts/agent-worker.sh").read_text()
    parts = [text[text.index("SLICE=${AGENT_WORKER_SLICE"):text.index("unset _part _word")]]
    for name in names:
        start = text.index(f"\n{name}() {{\n") + 1
        parts.append(text[start:text.index("\n}\n", start) + 3])
    return "\n".join(parts)


def check_probe_cgroups():
    """TASK-118 review, minor 7 and nit 9: the probe's checks run, not read. in_workers_slice: a scope directly in the
    slice's cgroup as systemd nests it (a dash is a level; the dots are text, not a pattern). check_sessions: every
    running process of the worker read from /proc (the test's own processes stand in for its sessions); one outside
    the slice fails, none running is said so."""
    functions = slice_functions("in_workers_slice")
    def inside(cgroup, slice_name="dokulab-workers.slice"):
        return subprocess.run(["bash", "-c", functions + '\nin_workers_slice "$1"', "x", cgroup],
                              env={**os.environ, "AGENT_WORKER_SLICE": slice_name}).returncode == 0
    assert inside("/dokulab.slice/dokulab-workers.slice/run-r0123.scope")
    assert inside("/ci.slice/ci-agents.slice/run-r1.scope", "ci-agents.slice")
    assert inside("/a.slice/a-b.slice/a-b-c.slice/run-r1.scope", "a-b-c.slice")
    for outside in ("/dokulab-workers.slice/run-r1.scope",                      # not nested as systemd nests it
                    "/dokulab.slice/run-r1.scope",                              # the parent slice
                    "/dokulabXslice/dokulab-workersXslice/run-r1.scope",        # dots are no wildcard
                    "/dokulab.slice/dokulab-workers.slice/sub/run-r1.scope",    # deeper
                    "/dokulab.slice/dokulab-workers.slice/run-r1.service",      # not a scope
                    "/dokulab.slice/dokulab-workers.slice/",
                    "/dokulab.slice/dokulab-workers.slice-x/run-r1.scope",
                    "/user.slice/user-1001.slice/session-3.scope", ""):
        assert not inside(outside), outside
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        (tmp / "pgrep").write_text('#!/usr/bin/env bash\n[ "$1 $2" = "-u claude-worker" ] || exit 64\ncat "$PIDS"\n'
                                   'exit "${PGREP_RC:-0}"\n')
        (tmp / "pgrep").chmod(0o755)
        sessions = slice_functions("in_workers_slice", "check_sessions")
        def check(slice_name, pids, proc=None, pgrep_rc=None):
            (tmp / "pids").write_text("".join(f"{p}\n" for p in pids))
            # proc: a fake /proc tree in place of the real one (the function's /proc paths moved there, nothing else).
            text = sessions if proc is None else sessions.replace('"/proc/', f'"{proc}/').replace(" /proc/", f" {proc}/")
            assert proc is None or "/proc/" not in text.replace(str(proc), ""), "every /proc path moved"
            return subprocess.run(["bash", "-c", "WORKER=claude-worker\n" + text + "\ncheck_sessions"],
                                  env={**os.environ, "PATH": f"{tmp}:{os.environ['PATH']}", "PIDS": str(tmp / "pids"),
                                       "AGENT_WORKER_SLICE": slice_name, **({"PGREP_RC": str(pgrep_rc)} if pgrep_rc else {})},
                                  capture_output=True, text=True)
        # Fail closed (review round 2, minor 2 and nit 3): pgrep's error is no "no process"; a /proc that hides other
        # accounts' processes, or a running process whose cgroup cannot be read, fails; a cgroup name is printed
        # without control characters.
        result = check("dokulab-workers.slice", [], pgrep_rc=1)
        assert result.returncode == 0 and "ok   no running process" in result.stdout, result
        for rc in (2, 3):
            result = check("dokulab-workers.slice", [], pgrep_rc=rc)
            assert result.returncode == 1 and result.stdout == f"FAIL could not list the processes of claude-worker (pgrep exit {rc})\n", result
        proc = tmp / "proc"
        workers = "/dokulab.slice/dokulab-workers.slice"
        for pid, cgroup in ((1, "/init.scope"), (4100, f"{workers}/run-r1.scope"), (4101, "/user.slice/x\x1b[2J\x07.scope")):
            (proc / str(pid)).mkdir(parents=True)
            (proc / str(pid) / "cgroup").write_text(f"0::{cgroup}\n")
        result = check("dokulab-workers.slice", [4100], proc)
        assert result.returncode == 0 and "the 1 running processes of claude-worker" in result.stdout, result
        result = check("dokulab-workers.slice", [4100, 4101], proc)
        assert result.returncode == 1 and result.stdout == (
            "FAIL running processes of claude-worker outside dokulab-workers.slice: 4101 (/user.slice/x[2J.scope)\n"), result
        # never root here (main() drops it, #977): a mode-000 file is unreadable
        assert os.geteuid() != 0
        (proc / "4100/cgroup").chmod(0)
        result = check("dokulab-workers.slice", [4100], proc)
        assert result.returncode == 1 and result.stdout == "FAIL the cgroup of running processes of claude-worker is not readable: 4100\n", result
        (proc / "4100/cgroup").chmod(0o644)
        (proc / "1/cgroup").unlink()  # hidepid: PID 1 (root's) not shown
        result = check("dokulab-workers.slice", [4100], proc)
        assert result.returncode == 1 and "FAIL /proc does not show other accounts' processes" in result.stdout, result
        result = check("dokulab-workers.slice", [])
        assert result.returncode == 0 and result.stdout == "ok   no running process of claude-worker: no session to check\n", result
        result = check("dokulab-workers.slice", [2 ** 22 + 1, "junk"])  # ended (no such pid) and not a pid: skipped
        assert result.returncode == 0 and "no running process" in result.stdout, result
        session = subprocess.Popen(["sleep", "60"])
        try:
            own = Path(f"/proc/{session.pid}/cgroup").read_text().split("0::", 1)[1].strip()
            result = check("probe-test-nowhere.slice", [session.pid])
            assert result.returncode == 1 and result.stdout == (
                f"FAIL running processes of claude-worker outside probe-test-nowhere.slice: {session.pid} ({own})\n"), result
            # Where this test runs in a scope of a slice (as a worker's run does: dokulab-workers.slice), the same
            # process counts as inside that slice.
            match = re.fullmatch(r"(/[^/]+\.slice)*/([^/]+\.slice)/[^/]+\.scope", own)
            if match:
                result = check(match.group(2), [session.pid])
                if result.returncode == 0:
                    assert result.stdout == f"ok   the 1 running processes of claude-worker (its sessions) run in {match.group(2)}\n", result
                else:  # a slice whose name is not its path (systemd nests by the dashes): not this host's layout
                    assert "outside" in result.stdout, result
        finally:
            session.kill()
            session.wait()


def check_budget_proofs():
    """TASK-118 review, minor 7: the role's two proofs run here as far as an offline test can: each proof's shell
    command against a fake cgroup tree (its paths below /sys/fs/cgroup and /proc/self moved there, nothing else of it
    changed), and its failed_when judged by Ansible's own templating with the role's defaults. Right readings pass;
    a wrong quota, weight, nice value, memory limit, exit code or a scope outside the slice fails the play. What only
    the live play proves: that systemd applies the drop-in to a merge-gate-* unit and puts the scope in the slice."""
    # tests/secrets.py would shadow the standard library's secrets, which Ansible's templating imports.
    here = Path(__file__).resolve().parent
    saved = sys.path[:]
    sys.path[:] = [entry for entry in sys.path if Path(entry or ".").resolve() != here]
    try:
        from ansible.parsing.dataloader import DataLoader
        from ansible.template import Templar, trust_as_template
    finally:
        sys.path[:] = saved
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    proof = next(t for t in yaml.safe_load((ROLE / "tasks/budget.yml").read_text()) if t["name"] == "Prove the budget applies")
    probe, scope = proof["block"]

    def resolved(base):
        values = dict(base)
        templar = Templar(loader=DataLoader(), variables=values)
        for key, value in proof["vars"].items():
            values[key] = templar.template(trust_as_template(value))
            templar = Templar(loader=DataLoader(), variables=values)
        return values

    def failed(task, values, register, rc, stdout):
        variables = dict(values, **{register: {"rc": rc, "stdout_lines": stdout.splitlines()}})
        return Templar(loader=DataLoader(), variables=variables).evaluate_conditional(trust_as_template(task["failed_when"]))

    def run_proof(task, tmp, own_cgroup, files, stat_nice="10"):
        script = task["ansible.builtin.command"]["argv"][-1]
        assert script.count("/sys/fs/cgroup") >= 1 and "/proc/self/cgroup" in script
        root = tmp / "sys-fs-cgroup"
        shutil.rmtree(root, ignore_errors=True)
        for path, text in files.items():
            (root / path.strip("/")).parent.mkdir(parents=True, exist_ok=True)
            (root / path.strip("/")).write_text(text + "\n")
        (tmp / "self-cgroup").write_text(f"0::{own_cgroup}\n")
        fields = ["4242", "(sh)", "S"] + ["0"] * 15 + [stat_nice] + ["0"] * 30  # $19: the nice value
        (tmp / "self-stat").write_text(" ".join(fields) + "\n")
        script = (script.replace("/sys/fs/cgroup", str(root)).replace("/proc/self/cgroup", str(tmp / "self-cgroup"))
                  .replace("/proc/self/stat", str(tmp / "self-stat")))
        result = subprocess.run(["/bin/sh", "-c", script], capture_output=True, text=True)
        return result.returncode, result.stdout

    values = resolved(defaults)
    assert values["agent_budget_slice_cgroup"].strip() == "/dokulab.slice/dokulab-workers.slice", values
    assert values["agent_budget_gate_cpu_max"] == "500000 100000" and values["agent_budget_slice_cpu_max"] == "400000 100000"
    assert resolved(dict(defaults, agent_worker_slice="ci-agents.slice"))["agent_budget_slice_cgroup"].strip() == "/ci.slice/ci-agents.slice"
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        unit = "/system.slice/merge-gate-budget-probe.service"
        good = {f"{unit}/cpu.max": "500000 100000", f"{unit}/cpu.weight": "30"}
        rc, out = run_proof(probe, tmp, unit, good)
        assert (rc, out) == (0, "500000 100000\n30\n10\n"), (rc, out)
        assert not failed(probe, values, "agent_budget_gate_probe", rc, out)
        for files, nice in ((dict(good, **{f"{unit}/cpu.max": "max 100000"}), "10"),     # no quota: the drop-in missed
                            (dict(good, **{f"{unit}/cpu.max": "400000 100000"}), "10"),
                            (dict(good, **{f"{unit}/cpu.weight": "100"}), "10"),
                            (good, "0")):
            rc, out = run_proof(probe, tmp, unit, files, nice)
            assert failed(probe, values, "agent_budget_gate_probe", rc, out), (files, nice, out)
        assert failed(probe, values, "agent_budget_gate_probe", 1, "500000 100000\n30\n10\n"), "a failed unit"
        # The scope: its cgroup, then its slice's cpu.max, memory.high and memory.max (the parent directory's).
        workers = "/dokulab.slice/dokulab-workers.slice"
        good = {f"{workers}/cpu.max": "400000 100000", f"{workers}/memory.high": "6442450944", f"{workers}/memory.max": "max"}
        rc, out = run_proof(scope, tmp, f"{workers}/run-r0123.scope", good)
        assert (rc, out) == (0, f"{workers}/run-r0123.scope\n400000 100000\n6442450944\nmax\n"), (rc, out)
        assert not failed(scope, values, "agent_budget_slice_probe", rc, out)
        for own, files in ((f"{workers}/run-r0123.scope", dict(good, **{f"{workers}/memory.high": "max"})),
                           # a hard limit on the slice (by hand or another file): it could stop a session's scope
                           (f"{workers}/run-r0123.scope", dict(good, **{f"{workers}/memory.max": "6442450944"})),
                           (f"{workers}/run-r0123.scope", dict(good, **{f"{workers}/cpu.max": "max 100000"})),
                           ("/system.slice/run-r0123.scope", {"/system.slice/cpu.max": "400000 100000",
                                                              "/system.slice/memory.high": "6442450944"}),
                           ("/dokulabXslice/dokulab-workersXslice/run-r1.scope",
                            {"/dokulabXslice/dokulab-workersXslice/cpu.max": "400000 100000",
                             "/dokulabXslice/dokulab-workersXslice/memory.high": "6442450944"})):
            rc, out = run_proof(scope, tmp, own, files)
            assert failed(scope, values, "agent_budget_slice_probe", rc, out), (own, files, out)
        assert failed(scope, values, "agent_budget_slice_probe", 1, f"{workers}/run-r1.scope\n400000 100000\n6442450944\nmax\n")


def check_fetch():
    """fetch: the worker (sudo -u) bundles its branch into the lead's file; the lead fetches only from that file."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        home = tmp / "home"
        home.mkdir()
        (home / ".gitconfig").write_text("[user]\n\tname = T\n\temail = t@example.invalid\n[init]\n\tdefaultBranch = main\n")
        stubs = tmp / "stubs"
        stubs.mkdir()
        install_stubs(stubs)
        area = tmp / "area"
        area.mkdir()
        # A copy of the helper (Plane's relay left with Plane, TASK-126: prepare needs nothing outside the work area).
        script = tmp / "scripts/agent-worker.sh"
        script.parent.mkdir()
        original = (ROOT / "scripts/agent-worker.sh").read_text()
        assert not [w for w in ("plane-relay", "plane_event", "plane-task", ".plane/", "projects.yaml") if w in original]
        script.write_text(original)
        script.chmod(0o755)
        group = subprocess.run(["id", "-gn"], capture_output=True, text=True, check=True).stdout.strip()
        env = {**os.environ, "HOME": str(home), "GIT_CONFIG_NOSYSTEM": "1", "AGENT_WORKER_ROOT": str(area),
               "AGENT_WORKER_GROUP": group,
               "AGENT_WORKER_REEXEC": "1", "PATH": f"{stubs}:{os.environ['PATH']}", "SUDO_LOG": str(tmp / "sudo.log"),
               "SUDO_JUNK": str(tmp / "junk"), "TMPDIR": str(tmp), **launch_env(tmp)}
        git = lambda *a, cwd=tmp: subprocess.run(["git", *a], cwd=cwd, env=env, check=True,  # noqa: E731
                                                 capture_output=True, text=True).stdout.strip()
        lead = tmp / "lead"
        lead.mkdir()
        git("init", "-q", cwd=lead)
        (lead / "a.txt").write_text("a\n")
        git("add", "-A", cwd=lead)
        git("commit", "-q", "-m", "base", cwd=lead)
        helper = lambda *a: subprocess.run([str(script), *a], cwd=lead, env=env,  # noqa: E731
                                           capture_output=True, text=True)
        # prepare: whatever a worker put in the work area under the slug first never becomes the clone.
        (area / "raced").mkdir()
        (area / "linked").symlink_to(tmp / "elsewhere")
        (tmp / "elsewhere").mkdir()
        for slug in ("raced", "linked"):
            result = helper("prepare", slug, str(lead))
            assert result.returncode != 0 and "exists or cannot be created: refusing" in result.stderr, result
        assert list((area / "raced").iterdir()) == [] and list((tmp / "elsewhere").iterdir()) == []
        helper_text = (ROOT / "scripts/agent-worker.sh").read_text()
        prepare = helper_text[helper_text.index("  prepare)"):helper_text.index("  start)")]
        # The clone is shared last: contents while the top is 0700 (links never followed), then the top itself.
        assert "chmod -R" not in helper_text
        assert (prepare.index('mkdir -m 0700 -- "$dir"') < prepare.index("lead_git clone")
                < prepare.index('find "$dir" -mindepth 1 ! -type l -exec chmod g+rwX {} +') < prepare.index('chmod g+rwX -- "$dir"'))
        result = helper("prepare", "one", str(lead))
        assert result.returncode == 0, result
        clone = area / "one"
        assert not (clone / ".plane").exists() and git("status", "--porcelain", cwd=clone) == ""
        # The source record for lead-cleanup.sh clones (#585): a file of the lead's beside the clone, 0640, naming the
        # resolved source and the base commit; a second prepare of another slug that shares the prefix leaves it alone.
        records = list(area.glob(".source.one.??????"))
        assert len(records) == 1 and oct(records[0].stat().st_mode & 0o777) == "0o640", records
        assert records[0].read_text() == f"source {lead.resolve()}\nbase {git('rev-parse', 'HEAD', cwd=clone)}\n"
        assert helper("prepare", "one.b", str(lead)).returncode == 0
        assert list(area.glob(".source.one.??????")) == records and len(list(area.glob(".source.one.b.??????"))) == 1
        for args in (("start", "one", "brief", "--task", "TASK-1"), ("remove", "one", "--task=TASK-1")):
            result = helper(*args)
            assert result.returncode == 2 and "--task left with Plane" in result.stderr and clone.is_dir(), result
        assert git("remote", cwd=clone) == "" and git("config", "core.sharedRepository", cwd=clone) == "group"
        (clone / "b.txt").write_text("b\n")
        git("add", "-A", cwd=clone)
        git("commit", "-q", "-m", "feat: the worker's change", cwd=clone)
        worker_head = git("rev-parse", "HEAD", cwd=clone)
        result = helper("fetch", "one", str(lead))
        assert result.returncode == 0 and "feat: the worker's change" in result.stdout, result
        assert git("rev-parse", "refs/remotes/worker/one", cwd=lead) == worker_head
        sudo = (tmp / "sudo.log").read_text()
        assert f"-n -u claude-worker -H -- git -c core.fsmonitor=false -C {clone} bundle create --quiet - task/one --not " in sudo, sudo
        assert not list(tmp.glob("agent-worker.one.*")), "the bundle file is removed"
        # The lead's HEAD is a commit the clone does not know: the whole branch is bundled.
        (lead / "c.txt").write_text("c\n")
        git("add", "-A", cwd=lead)
        git("commit", "-q", "-m", "lead moved on", cwd=lead)
        result = helper("fetch", "one", str(lead))
        assert result.returncode == 0 and "bundling the whole branch" in result.stderr, result
        assert git("rev-parse", "refs/remotes/worker/one", cwd=lead) == worker_head
        # A bundle past the size cap is refused (cap 0 MiB here).
        (clone / "e.txt").write_text("e\n")
        git("add", "-A", cwd=clone)
        git("commit", "-q", "-m", "too big for the cap", cwd=clone)
        result = subprocess.run([str(script), "fetch", "one", str(lead)], cwd=lead,
                                env={**env, "AGENT_WORKER_BUNDLE_MAX_MIB": "0"}, capture_output=True, text=True)
        assert result.returncode != 0 and "larger than 0 MiB: refused" in result.stderr, result
        assert git("rev-parse", "refs/remotes/worker/one", cwd=lead) == worker_head
        # A malformed object in the worker's branch is refused on every git (the helper checks the pack itself).
        tree = git("rev-parse", "HEAD^{tree}", cwd=clone)
        bad = subprocess.run(["git", "hash-object", "-t", "commit", "-w", "--literally", "--stdin"], cwd=clone, env=env,
                             input=f"tree {tree}\nparent {git('rev-parse', 'HEAD', cwd=clone)}\nauthor bad <x> nodate\n"
                                   "committer bad <x> 0 +0000\n\nmalformed\n",
                             capture_output=True, text=True, check=True).stdout.strip()
        good_head = git("rev-parse", "HEAD", cwd=clone)
        git("update-ref", "refs/heads/task/one", bad, cwd=clone)
        result = helper("fetch", "one", str(lead))
        assert result.returncode != 0 and "fails the object check" in result.stderr, result
        # The filter on its own: C0 and C1 controls out (UTF-8 kept), the last 5 lines, each at most 300 bytes.
        function = re.search(r"^git_said\(\) \{\n.*?^\}\n", script.read_text(), re.M | re.S).group(0)
        said = subprocess.run(["bash", "-c", function + 'git_said "$1"', "x",
                               "\n".join(["one", "two", "three", "four \x1b[2J five", "c1 \u009b[2J é", "y" * 400])],
                              capture_output=True, text=True, check=True).stderr.splitlines()
        assert said[:4] == ["agent-worker:   git: two", "agent-worker:   git: three", "agent-worker:   git: four [2J five",
                            "agent-worker:   git: c1 [2J é"] and said[4] == "agent-worker:   git: " + "y" * 300, said
        # Nested C1 bytes (C2 C2 9B 9B) do not rebuild one: removed until nothing changes.
        nested = subprocess.run(["bash", "-c", function + 'git_said "$1"', "x", b"a\xc2\xc2\x9b\x9bb"],
                                capture_output=True, check=True, env=dict(os.environ, LC_ALL="C")).stderr
        assert nested == b"agent-worker:   git: ab\n", nested
        # git's own reason is kept for diagnosis (the malformed author line), prefixed and without control characters.
        assert re.search(r"^agent-worker:   git: .*(badDate|bad date|missingEmail|author)", result.stderr, re.M | re.I), result.stderr
        assert git("rev-parse", "refs/remotes/worker/one", cwd=lead) == worker_head
        present = subprocess.run(["git", "cat-file", "-e", bad], cwd=lead, env=env, capture_output=True)
        assert present.returncode != 0, "the malformed object is not in the lead's repository"
        git("update-ref", "refs/heads/task/one", good_head, cwd=clone)
        # What the worker wrote is not a valid bundle: refused, nothing fetched.
        (clone / "d.txt").write_text("d\n")
        git("add", "-A", cwd=clone)
        git("commit", "-q", "-m", "another", cwd=clone)
        (tmp / "junk").write_text("")
        result = helper("fetch", "one", str(lead))
        assert result.returncode != 0 and "does not verify" in result.stderr, result
        assert "agent-worker:   git: " in result.stderr, result.stderr
        assert git("rev-parse", "refs/remotes/worker/one", cwd=lead) == worker_head
        (tmp / "junk").unlink()
        check_lead_writes(script, env, area, lead, tmp)
        # Plane is decommissioned (TASK-126): prepare makes the clone and no Plane interface (no slug file, nothing
        # Plane's in the clone's exclude list).
        result = helper("prepare", "no-plane", str(lead))
        assert result.returncode == 0, result
        assert (area / "no-plane" / ".git").is_dir() and not (area / "no-plane" / ".plane").exists()
        assert ".plane" not in (area / "no-plane" / ".git/info/exclude").read_text()


def check_lead_writes(script, env, area, lead, tmp):
    """start and send write nothing into the work area (a name there may be a worker's link); remove has the worker
    delete the contents and the lead only rmdir the top; neither follows a link."""
    stubs = Path(env["PATH"].split(":")[0])
    calls, launched = tmp / "claude.calls", tmp / "launched"
    # a launched session is listed live once (the launcher's wait sees it), then it has ended
    (stubs / "claude").write_text(f"""#!/usr/bin/env bash
if [ "$1" = agents ]; then
  if [ -e {launched} ]; then rm -f {launched}; echo '[{{"name": "one", "sessionId": "s-1", "status": "busy", "pid": 7}}]'
  else echo '[{{"name": "one", "sessionId": "s-1", "status": "idle"}}]'; fi
  exit 0
fi
printf '%s\\0' "$@" >> {calls}
case " $* " in *" --bg "*) : > {launched} ;; esac
""")
    (stubs / "claude").chmod(0o755)
    run = lambda *a: subprocess.run([str(script), *a], cwd=lead, env=env, capture_output=True, text=True)  # noqa: E731
    transcript(env["HOME"], "s-1")
    victim = tmp / "terraform.tfstate"
    victim.write_text("the only state file\n")
    brief = tmp / "brief.md"
    brief.write_text("the brief: do the work\n")
    for planted in ("link", "file"):
        for name in (".one.brief.md", ".one.msg.md"):
            path = area / name
            path.unlink(missing_ok=True)
            if planted == "link":
                path.symlink_to(victim)
            else:
                path.write_text("the worker's own file\n")
        result = run("start", "one", str(brief))
        assert result.returncode == 0, result
        result = run("send", "one", "a follow-up message")
        assert result.returncode == 0, result
        assert victim.read_text() == "the only state file\n", "a planted link was written through"
        if planted == "file":
            assert (area / ".one.brief.md").read_text() == "the worker's own file\n"
            assert (area / ".one.msg.md").read_text() == "the worker's own file\n"
        args = calls.read_text().split("\0")
        assert "the brief: do the work" in args and "a follow-up message" in args, args
        calls.unlink()
    helper = script.read_text()
    assert "install -m 0660" not in helper and '> "$ROOT/' not in helper and '>> "$ROOT/' not in helper
    # remove refuses a session that is working or waiting for a permission, or whose status cannot be read (#585);
    # --force is the lead's explicit override, for remove only.
    def agents(text):
        (stubs / "claude").write_text(f"""#!/usr/bin/env bash
if [ "$1" = agents ]; then {text}; fi
printf '%s\\0' "$@" >> {calls}
""")
    for row, word in (('{"name": "one", "sessionId": "s-1", "status": "busy"}', "busy"),
                      ('{"name": "one", "sessionId": "s-1", "state": "blocked", "waitingFor": "permission"}', "waiting"),
                      (None, "could not be read")):
        agents(f"echo '[{row}]'; exit 0" if row else "exit 1")
        result = run("remove", "one")
        assert result.returncode == 2 and word in result.stderr and (area / "one/.git").is_dir(), result
        assert not calls.exists(), "a refused remove stopped the session"
    assert run("stop", "one", "--force").returncode == 2 and run("remove", "one", "--bogus").returncode == 2
    row = json.dumps({"name": "one", "id": "5c523fd6", "sessionId": "5c523fd6-732c-443e-a182-b25f8bac466f", "pid": 4242,
                      "status": "busy"})
    agents(f"echo '[{row}]'; exit 0")
    # remove: a link inside the clone to the lead's files is deleted as a link; its target stays.
    outside = tmp / "lead-files"
    outside.mkdir()
    (outside / "keep.txt").write_text("keep\n")
    clone = area / "one"
    (clone / "evil").symlink_to(outside)
    (clone / "deep/er").mkdir(parents=True)
    (clone / "deep/er/f").write_text("x")
    result = run("remove", "one", "--force")  # the session is busy: removed only because the lead says so
    assert result.returncode == 0, result
    # by its short id: 2.1.347 answers the full session id "No session matching" (#643)
    assert "stop\x005c523fd6\x00" in calls.read_text() and "rm\x005c523fd6\x00" in calls.read_text(), calls.read_text()
    assert not clone.exists() and (outside / "keep.txt").read_text() == "keep\n" and victim.exists()
    assert not (area / ".one.brief.md").exists() and not (area / ".one.msg.md").exists(), "the former files are unlinked"
    assert not list(area.glob(".source.one.??????")), "the clone's source record goes with it"
    assert list(area.glob(".source.one.b.??????")), "another slug's record stays"
    sudo = (tmp / "sudo.log").read_text()
    assert re.search(rf"bash -lc find '{re.escape(str(area))}/\.removing\.one\.\w{{6}}/clone' -mindepth 1 -delete", sudo), \
        "the worker deletes the contents, moved aside"
    assert not list(area.glob(".removing.*"))
    remove = helper[helper.index("  stop|remove)"):helper.index("  probe)")]
    assert "rm -rf" not in remove and 'rmdir -- "$hold/clone" "$hold"' in remove
    # review 2 of #643, C: claude rm has a time limit; the lock is released before the (long) delete, after the clone has
    # been moved out of its name
    assert "as_worker_t \"$CALL_LIMIT\" \"claude rm" in remove
    assert remove.index('mv -T -- "$dir" "$hold/clone"') < remove.index("exec 9>&-") < remove.index("-mindepth 1 -delete")
    assert 'sticky=$(mktemp "$ROOT/.sticky-probe.XXXXXX")' in helper


def check_project_agent():
    """#322: start from bootstrap information only (the agent's name, the project identifier, the contract as a file of
    the lead's that the worker reads), strict patterns, model and effort on start and every send, sync of the lead's ref
    as base/main, fetch of a wp/<id>-<words> branch."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        home, stubs, area, lead = tmp / "home", tmp / "stubs", tmp / "area", tmp / "lead"
        for d in (home, stubs, area, lead):
            d.mkdir()
        (home / ".gitconfig").write_text("[user]\n\tname = T\n\temail = t@example.invalid\n[init]\n\tdefaultBranch = main\n")
        install_stubs(stubs)
        calls = tmp / "claude.calls"
        # a launched session is listed live (a pid) until the test reads the call (started(): the session ended)
        (stubs / "claude").write_text(f"""#!/usr/bin/env bash
if [ "$1" = agents ]; then
  if [ -e {calls} ]; then echo '[{{"name": "pa", "sessionId": "s-1", "status": "busy", "pid": 7}}]'
  else echo '[{{"name": "pa", "sessionId": "s-1", "status": "idle"}}]'; fi
  exit 0
fi
printf '%s\\0' "$@" >> {calls}; printf '\\n' >> {calls}
""")
        (stubs / "claude").chmod(0o755)
        group = subprocess.run(["id", "-gn"], capture_output=True, text=True, check=True).stdout.strip()
        env = {**os.environ, "HOME": str(home), "GIT_CONFIG_NOSYSTEM": "1", "AGENT_WORKER_ROOT": str(area),
               "AGENT_WORKER_GROUP": group, "AGENT_WORKER_REEXEC": "1", "PATH": f"{stubs}:{os.environ['PATH']}",
               "SUDO_LOG": str(tmp / "sudo.log"), "SUDO_JUNK": str(tmp / "junk"), "TMPDIR": str(tmp), **launch_env(tmp)}
        for key in ("AGENT_WORKER_MODEL", "AGENT_WORKER_EFFORT", "AGENT_WORKER_CONTRACT_REF"):
            env.pop(key, None)
        git = lambda *a, cwd=lead: subprocess.run(["git", *a], cwd=cwd, env=env, check=True,  # noqa: E731
                                                  capture_output=True, text=True).stdout.strip()
        # The lead's repository holds the helper and, on main, the contract.
        git("init", "-q")
        (lead / "scripts").mkdir()
        (lead / "scripts/agent-worker.sh").write_text((ROOT / "scripts/agent-worker.sh").read_text())
        (lead / "scripts/agent-worker.sh").chmod(0o755)
        (lead / "docs/guides").mkdir(parents=True)
        (lead / "docs/guides/agent-worker-rules.md").write_text("the contract as main has it\n")
        git("add", "-A")
        git("commit", "-q", "-m", "base")
        (lead / "docs/guides/agent-worker-rules.md").write_text("an uncommitted edit\n")
        helper = lambda *a, **e: subprocess.run([str(lead / "scripts/agent-worker.sh"), *a], cwd=lead,  # noqa: E731
                                                env={**env, **e}, capture_output=True, text=True)

        def started():
            text = calls.read_text() if calls.exists() else ""
            calls.unlink(missing_ok=True)
            return [line.split("\0") for line in text.split("\0\n") if line] if text else []

        assert helper("prepare", "pa", str(lead)).returncode == 0
        clone = area / "pa"
        # Refusals: before anything runs as the worker.
        for args, why in ((("start", "pa"), "start needs --project"), (("start", "pa", "--project", "Bad;x"), "invalid project"),
                          (("start", "pa", "--project", "x y"), "invalid project"),
                          (("start", "pa", "--project", "homelab-iac", "--model", "gpt-4; id"), "invalid model"),
                          (("start", "pa", "--project", "homelab-iac", "--effort", "extreme"), "invalid effort"),
                          (("start", "pa", "--project"), "--project needs a value"),
                          (("start", "pa", "--projekt", "x"), "unknown option"),
                          (("send", "pa", "m", "--model", "$(id)"), "--model is refused"),
                          (("send", "pa", "m", "--effort", "low"), "--effort is refused"),
                          (("send", "pa", "m", "extra"), "unknown argument"),
                          (("fetch", "pa", str(lead), "--branch", "wp/12-Foo"), "invalid work package branch"),
                          (("fetch", "pa", str(lead), "--branch", "task/pa"), "invalid work package branch"),
                          (("fetch", "pa", str(lead), "--branch", "wp/12-a;b"), "invalid work package branch"),
                          (("sync", "pa", str(lead), "main..x"), "invalid ref"),
                          (("sync", "pa", str(lead), "-x"), "invalid ref"),
                          (("sync", "pa", str(clone)), "is in the work area"),
                          (("sync", "pa", str(lead), "nosuch"), "no ref nosuch")):
            result = helper(*args)
            assert result.returncode == 2 and why in result.stderr, (args, result)
        assert started() == []
        # Bootstrap: fixed text with the name, the identifier and the contract file; the defaults' model and effort.
        result = helper("start", "pa", "--project", "doku-tofu-modules")
        assert result.returncode == 0, result
        (argv,) = started()
        assert argv[:11] == ["--bg", "--name", "pa", "--remote-control", "pa", "--permission-mode", "auto", "--model",
                             "claude-sonnet-5-5", "--effort", "medium"], argv
        prompt = argv[11]
        contract = re.search(r"contract in (\S+) \(", prompt).group(1)
        assert prompt == (f"You are the project agent pa of the OpenProject project doku-tofu-modules. Read AGENTS.md and the "
                          f"project agent contract in {contract} (main's docs/guides/agent-worker-rules.md, given by the "
                          "lead). Connect to OpenProject (MCP server openproject), retrieve your actionable assignments in "
                          "the project doku-tofu-modules, proceed, and stop when none remains."), prompt
        contract = Path(contract)
        assert contract.parent == area and contract.name.startswith(".contract.pa.")
        assert contract.read_text() == "the contract as main has it\n", "main's committed text, not the working tree"
        assert contract.stat().st_mode & 0o777 == 0o640
        # A second start replaces the slug's contract file (the earlier one removed; never a planted name followed).
        (area / ".contract.pa.planted").symlink_to(tmp / "home/.gitconfig")
        assert helper("start", "pa", "--project", "doku-tofu-modules", "--model", "claude-opus-5-5", "--effort", "high").returncode == 0
        (argv,) = started()
        assert argv[7:11] == ["--model", "claude-opus-5-5", "--effort", "high"], argv
        assert not contract.exists() and (area / ".contract.pa.planted").is_symlink()
        assert "[user]" in (home / ".gitconfig").read_text()
        # send resumes the same conversation with neither model nor effort, whatever the environment says (#687: with
        # them, 2.1.347 starts a copy); a conversation without its transcript is refused, nothing started.
        transcript(home, "s-0")   # another conversation's transcript is not this one's
        result = helper("send", "pa", "go on", AGENT_WORKER_MODEL="claude-opus-5-5")
        assert result.returncode == 2 and "cannot be resumed (no transcript of it)" in result.stderr, result
        assert started() == []
        transcript(home, "s-1")
        assert helper("send", "pa", "go on", AGENT_WORKER_MODEL="claude-opus-5-5", AGENT_WORKER_EFFORT="high").returncode == 0
        (argv,) = started()
        assert argv == ["--bg", "--resume", "s-1", "go on"], argv   # no other option: any makes a copy (#687)
        # The brief-file form stays (until the bootstrap path is verified).
        brief = tmp / "brief.md"
        brief.write_text("a brief\n")
        assert helper("start", "pa", str(brief)).returncode == 0
        (argv,) = started()
        assert argv[-1] == "a brief" and argv[7:11] == ["--model", "claude-sonnet-5-5", "--effort", "medium"], argv
        # sync: the lead's main reaches the clone as base/main through a bundle; the worker's branch is not touched.
        (lead / "docs/guides/agent-worker-rules.md").write_text("the contract as main has it\n")
        (lead / "new.txt").write_text("new\n")
        git("add", "-A")
        git("commit", "-q", "-m", "main moved on")
        task_head = git("rev-parse", "task/pa", cwd=clone)
        result = helper("sync", "pa", str(lead))
        assert result.returncode == 0 and "base/main" in result.stdout, result
        assert git("rev-parse", "refs/remotes/base/main", cwd=clone) == git("rev-parse", "main")
        assert git("rev-parse", "task/pa", cwd=clone) == task_head
        assert not list(area.glob(".sync.pa.*")) and not list(tmp.glob("agent-worker.pa.sync.*")), "the bundles are removed"
        assert f"git -c core.fsmonitor=false -C {clone} fetch --quiet --no-tags {area}/.sync.pa." in (tmp / "sudo.log").read_text()
        # fetch --branch: a work package branch, into its own ref; the default still takes task/<slug>.
        git("checkout", "-q", "-b", "wp/262-serial-console", cwd=clone)
        (clone / "w.txt").write_text("w\n")
        git("add", "-A", cwd=clone)
        git("commit", "-q", "-m", "feat: work package 262", cwd=clone)
        result = helper("fetch", "pa", str(lead), "--branch", "wp/262-serial-console")
        assert result.returncode == 0 and "feat: work package 262" in result.stdout, result
        assert git("rev-parse", "refs/remotes/worker-wp/pa/262-serial-console") == git("rev-parse", "HEAD", cwd=clone)
        result = helper("fetch", "pa", str(lead), "--branch", "wp/263-missing")
        assert result.returncode == 2 and "no branch wp/263-missing" in result.stderr, result
        assert helper("fetch", "pa", str(lead)).returncode == 0
        assert git("rev-parse", "refs/remotes/worker/pa") == task_head


# A stateful stub of claude (#643): the session list in $FAKE_SESSIONS; `--bg` adds a live row (a pid, busy), after
# $FAKE_DELAY seconds from a detached child when that is set (the launcher must hold its lock until the row is listed;
# negative: never); with $FAKE_BUSY, that short id goes busy from the second listing on (a stop decided on the first
# list must look again);
# `stop <short id>` ends a live row (no pid) and fails for an id it does not know (2.1.347 answers a full session id
# "No session matching"); `rm <short id>` removes a stopped row ($FAKE_RM_FAIL: fails); $FAKE_COPY_CWD is the directory
# a copy comes up in; every call but the listing is recorded in $FAKE_CALLS, one NUL-separated line each.
FAKE_CLAUDE = r'''#!/usr/bin/env python3
import fcntl, json, os, sys, time, uuid
path, calls = os.environ["FAKE_SESSIONS"], os.environ["FAKE_CALLS"]
def update(change):
    with open(path + ".lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        rows = json.load(open(path)) if os.path.exists(path) else []
        result = change(rows)
        json.dump(rows, open(path + ".tmp", "w"))
        os.replace(path + ".tmp", path)
        return result
args = sys.argv[1:]
if args[:1] == ["agents"]:
    busy = os.environ.get("FAKE_BUSY")   # this short id goes busy once the list has been read (the lead's message)
    if busy:
        seen = path + ".seen"
        count = int(open(seen).read()) + 1 if os.path.exists(seen) else 1
        open(seen, "w").write(str(count))
        if count >= 2:
            update(lambda rows: [r.update(status="busy") for r in rows if r.get("id") == busy])
    print(open(path).read() if os.path.exists(path) else "[]")
    sys.exit(0)
with open(calls, "a") as f:
    f.write("\0".join(args) + "\0\n")
if args[:1] == ["stop"]:
    def stop(rows):
        hit = [r for r in rows if r.get("id") == args[1] and "pid" in r]
        for r in hit:
            r.pop("pid"), r.pop("status", None)
            r["state"] = "stopped"
        return hit
    sys.exit(0 if update(stop) else 1)
if args[:1] == ["rm"]:   # the record of a session that is not running; its conversation (transcript) stays
    if os.environ.get("FAKE_RM_FAIL"):
        sys.exit(1)
    def rm(rows):
        hit = [r for r in rows if r.get("id") == args[1] and "pid" not in r]
        rows[:] = [r for r in rows if r not in hit]
        return hit
    sys.exit(0 if update(rm) else 1)
if "--bg" in args:
    # --resume <id> continues that conversation under its id, keeping its saved name (2.1.347, with no option but --bg
    # and --resume); with any other option (--model, --effort, --name, --remote-control...), or with $FAKE_FORK, it
    # starts a copy under a new id (#687: the live check). Each conversation has its transcript.
    resumed = args[args.index("--resume") + 1] if "--resume" in args else None
    same = resumed and not [a for a in args[:-1] if a.startswith("-") and a not in ("--bg", "--resume")] \
        and not os.environ.get("FAKE_FORK")
    sid = resumed if same else str(uuid.uuid4())
    saved = [r.get("name") for r in json.load(open(path))
             if r.get("sessionId") == resumed] if resumed and os.path.exists(path) else []
    log = os.path.expanduser("~/.claude/projects/" + os.getcwd().replace("/", "-").replace(".", "-") + "/" + sid + ".jsonl")
    os.makedirs(os.path.dirname(log), exist_ok=True)
    open(log, "a").write("{}\n")
    row = {"id": sid[:8], "sessionId": sid, "name": args[args.index("--name") + 1] if "--name" in args else
           (saved or [None])[-1], "cwd": os.environ.get("FAKE_COPY_CWD") or os.getcwd(),
           "kind": "background", "pid": 40000 + len(sid), "status": "busy", "startedAt": int(time.time() * 1000)}
    if same:
        row = None
    delay = float(os.environ.get("FAKE_DELAY") or 0)
    if delay < 0:   # a session that is never listed
        sys.exit(0)
    if delay:
        if os.fork():
            sys.exit(0)
        os.setsid()
        null = os.open(os.devnull, os.O_RDWR)
        for fd in (0, 1, 2):
            os.dup2(null, fd)
        time.sleep(delay)
    def add(rows):
        if row:
            rows.append(row)
            return
        for r in rows:   # the same conversation, running again
            if r.get("sessionId") == sid:
                r.update(pid=40000 + len(sid), status="busy", startedAt=int(time.time() * 1000))
                r.pop("state", None)
    update(add)
'''


def check_repository_workers():
    """#643: a worker named by its repository (<organization>/<repository>: clone <root>/<organization>/<repository>
    below the role's directory, session "Worker - <repository>" with that Remote Control name); one live session per
    worker (by name or directory), a follow-up to a live one refused by send unless --resume stops an idle one first;
    at most AGENT_WORKER_MAX_LIVE live sessions, the race for the last slot decided under the lock; --make-room and reap
    stop idle sessions by their idle time; stop by the short id keeps the clone and the conversation."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        home, stubs, area, lead = tmp / "home", tmp / "stubs", tmp / "area", tmp / "lead"
        for d in (home, stubs, area, lead):
            d.mkdir()
        (home / ".gitconfig").write_text("[user]\n\tname = T\n\temail = t@example.invalid\n[init]\n\tdefaultBranch = main\n")
        install_stubs(stubs)
        (stubs / "claude").write_text(FAKE_CLAUDE)
        (stubs / "claude").chmod(0o755)
        sessions, calls = tmp / "sessions.json", tmp / "claude.calls"
        group = subprocess.run(["id", "-gn"], capture_output=True, text=True, check=True).stdout.strip()
        env = {**os.environ, "HOME": str(home), "GIT_CONFIG_NOSYSTEM": "1", "AGENT_WORKER_ROOT": str(area),
               "AGENT_WORKER_GROUP": group, "AGENT_WORKER_REEXEC": "1", "PATH": f"{stubs}:{os.environ['PATH']}",
               "SUDO_LOG": str(tmp / "sudo.log"), "TMPDIR": str(tmp), **launch_env(tmp), "AGENT_WORKER_LAUNCH_WAIT": "5",
               "FAKE_SESSIONS": str(sessions), "FAKE_CALLS": str(calls), "AGENT_WORKER_CONTRACT_REF": ""}
        git = lambda *a, cwd=lead: subprocess.run(["git", *a], cwd=cwd, env=env, check=True,  # noqa: E731
                                                  capture_output=True, text=True).stdout.strip()
        git("init", "-q")
        (lead / "scripts").mkdir()
        (lead / "scripts/agent-worker.sh").write_text((ROOT / "scripts/agent-worker.sh").read_text())
        (lead / "scripts/agent-worker.sh").chmod(0o755)
        (lead / "docs/guides").mkdir(parents=True)
        (lead / "docs/guides/agent-worker-rules.md").write_text("the contract\n")
        (lead / "services/openproject").mkdir(parents=True)
        (lead / "services/openproject/structure.yaml").write_text(
            "projects:\n  repositories:\n"
            "    homelab-iac: {identifier: homelab-iac, name: homelab-iac, forgejo: Homelab/homelab-iac}\n"
            "    doku-tofu-modules: {identifier: doku-tofu-modules, name: doku-tofu-modules, "
            "forgejo: doku-automation/doku-tofu-modules}\n"
            "independent_projects:\n  trame: {workspaces: [trame, side-]}\n"
            "dashboard:\n  forgejo: https://git.example.invalid/Homelab/homelab-iac\n")
        git("add", "-A")
        git("commit", "-q", "-m", "base")
        script = str(lead / "scripts/agent-worker.sh")
        helper = lambda *a, **e: subprocess.run([script, *a], cwd=lead, env={**env, **e},  # noqa: E731
                                                capture_output=True, text=True)

        def rows():
            return json.loads(sessions.read_text()) if sessions.exists() else []

        def live():
            return [r for r in rows() if "pid" in r]

        def edit(change):
            data = rows()
            change(data)
            sessions.write_text(json.dumps(data))

        def taken():  # the calls since the last look, each an argument list
            text = calls.read_text() if calls.exists() else ""
            calls.unlink(missing_ok=True)
            return [line.split("\0")[:-1] for line in text.split("\n") if line]

        def job(short, minutes_ago):  # the job's state.json as Claude Code writes it, its last change minutes ago
            when = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=minutes_ago)
            (home / ".claude/jobs" / short).mkdir(parents=True, exist_ok=True)
            (home / ".claude/jobs" / short / "state.json").write_text(json.dumps(
                {"sessionId": short, "state": "blocked", "updatedAt": when.strftime("%Y-%m-%dT%H:%M:%S.000Z")}))

        # The address: <organization>/<repository> or a slug, nothing else; the clone path and names derived from it.
        for bad in ("Homelab/../x", "a/b/c", "/x", "Homelab/", "Bad Name", "-x/y", "x/.y", "../x"):
            result = helper("prepare", bad, str(lead))
            assert result.returncode == 2 and "invalid worker" in result.stderr, (bad, result)
        worker, name = "Homelab/homelab-iac", "Worker - homelab-iac"
        # The organization directory is the role's: missing, a link, or writable by another account, prepare refuses.
        result = helper("prepare", worker, str(lead))
        assert result.returncode == 2 and "the organization directories are the agent_worker role's" in result.stderr, result
        (tmp / "elsewhere").mkdir()
        (area / "Linked").symlink_to(tmp / "elsewhere")
        result = helper("prepare", "Linked/x", str(lead))
        assert result.returncode == 2 and "does not exist" in result.stderr and not list((tmp / "elsewhere").iterdir())
        (area / "Homelab").mkdir()
        (area / "Homelab").chmod(0o770)
        result = helper("prepare", worker, str(lead))
        assert result.returncode == 2 and "is not the role's directory" in result.stderr, result
        for mode in (0o3770, 0o2752):   # the hand-made 3770, or writable by others
            (area / "Homelab").chmod(mode)
            result = helper("prepare", worker, str(lead))
            assert result.returncode == 2 and "is not the role's directory" in result.stderr, (oct(mode), result)
        for org in ("Homelab", "doku-automation"):
            (area / org).mkdir(exist_ok=True)
            (area / org).chmod(0o2750)
        result = helper("prepare", worker, str(lead))
        assert result.returncode == 0, result
        clone = area / "Homelab/homelab-iac"
        assert git("branch", "--show-current", cwd=clone) == "task/homelab-iac"
        assert len(list(area.glob(".source.Homelab+homelab-iac.??????"))) == 1
        assert helper("prepare", "doku-automation/doku-tofu-modules", str(lead)).returncode == 0
        assert helper("prepare", "pa", str(lead)).returncode == 0
        # one repository name, one worker: the same name in another organization is refused (review 1, item 10)
        result = helper("prepare", "doku-automation/homelab-iac", str(lead))
        assert result.returncode == 2 and "would name two workers" in result.stderr, result
        assert not (area / "doku-automation/homelab-iac").exists()
        # a directory of that name that is not in an organization's directory (one a worker could make: in a directory of
        # its own, or inside a task-named clone) does not block the repository's worker (review 2, B)
        (area / "x/homelab-iac").mkdir(parents=True)
        (area / "pa/homelab-iac").mkdir()
        (tmp / "brief.md").write_text("a brief\n")

        # start: the session's name and its Remote Control name; the agent named by its repository.
        result = helper("start", worker, "--project", "homelab-iac")
        assert result.returncode == 0, result
        (argv,) = taken()
        assert argv[:11] == ["--bg", "--name", name, "--remote-control", name, "--permission-mode", "auto", "--model",
                             "claude-sonnet-5-5", "--effort", "medium"], argv
        assert argv[11].startswith("You are the project agent homelab-iac of the OpenProject project homelab-iac. "), argv
        assert f" {area}/.contract.Homelab+homelab-iac." in argv[11], argv
        (first,) = live()
        assert first["cwd"] == str(clone) and Path(env["AGENT_WORKER_LOCK"]).is_file()
        # One live session per worker: a second start is refused, also when the live session is found by its directory
        # only (a session named otherwise, in a Claude worktree of the clone).
        for rename in (None, {"name": "homelab-iac", "cwd": str(clone / ".claude/worktrees/wp-1")}):
            if rename:
                edit(lambda data: data[0].update(rename))
            result = helper("start", worker, "--project", "homelab-iac")
            assert result.returncode == 2 and "has a live session" in result.stderr and taken() == [], result
        edit(lambda data: data[0].update(name=name, cwd=str(clone)))
        result = helper("status", worker)
        assert result.stdout == (f"{name}: live {first['id']} busy pid {first['pid']} ({clone})\n"
                                 f"{name}: state executing: live session {first['id']} busy, its job unchanged for "
                                 "unknown time (no readable state.json)\n"), result
        # A follow-up to a live worker is the lead's message: send refuses, and --resume refuses a busy session.
        for args, why in ((("--notify",), "has a live session"), (("--notify", "--resume"), "is busy: not stopped")):
            result = helper("send", worker, *args)
            assert result.returncode == 2 and why in result.stderr and taken() == [], (args, result)
        # --resume with an idle session: stopped by its short id, then its conversation resumed with the fixed notice.
        edit(lambda data: data[0].update(status="idle"))
        result = helper("send", worker, "--notify", "--resume")
        assert result.returncode == 0, result
        stop, argv = taken()
        assert stop == ["stop", first["id"]], stop
        assert argv == ["--bg", "--resume", first["sessionId"],
                        "Check your assigned work packages and execute the next actionable one."], argv
        (second,) = live()
        assert (second["sessionId"], second["id"]) == (first["sessionId"], first["id"]), "the same conversation (#687)"
        assert len(rows()) == 1, rows()
        # stop: the live session by its short id; no rm, the clone and the conversation stay; then nothing is live.
        result = helper("stop", worker)
        assert result.returncode == 0 and taken() == [["stop", second["id"]]] and (clone / ".git").is_dir(), result
        assert live() == [] and helper("stop", worker).stdout == f"{name}: no live session\n"
        assert helper("status", worker).stdout == (f"{name}: no live session (send resumes conversation {second['id']})\n"
                                                   f"{name}: state none: no live session (1 row(s) without a process); "
                                                   "work not read (--work)\n")
        # Without a live session, send resumes the newest conversation (no --resume needed).
        result = helper("send", worker, "go on")
        assert result.returncode == 0, result
        (argv,) = taken()
        assert argv == ["--bg", "--resume", second["sessionId"], "go on"], argv
        assert [r["name"] for r in rows()] == [name], "the session keeps its saved name"
        # A resume that comes up as a copy (another id) is stopped, its record removed (claude rm: every conversation
        # kept) and refused, never kept as a fresh conversation under the worker's name; the next send resumes the
        # original again (#687).
        def fork(**extra):
            assert helper("stop", worker).returncode == 0 and taken() == [["stop", second["id"]]]
            result = helper("send", worker, "go on", FAKE_FORK="1", **extra)
            assert result.returncode == 2 and f"conversation {second['id']} was not continued: claude started a copy" in result.stderr, result
            copy = [r for r in rows() if r["sessionId"] != second["sessionId"]]
            assert live() == [], "nothing live under the worker's name"
            return result, taken(), copy
        result, (argv, stop, rm), copy = fork()
        assert argv == ["--bg", "--resume", second["sessionId"], "go on"], argv
        assert copy == [] and rm[0] == "rm" and stop == ["stop", rm[1]] and len(rm) == 2, (stop, rm)
        assert f"the next send resumes {second['id']} again" in result.stderr, result
        assert helper("send", worker, "go on").returncode == 0 and taken() == [["--bg", "--resume", second["sessionId"], "go on"]]
        # claude rm fails: the record stays, said; the next send resumes the copy's conversation.
        result, (argv, stop, rm), (copy,) = fork(FAKE_RM_FAIL="1")
        assert stop == ["stop", copy["id"]] and rm == ["rm", copy["id"]], (stop, rm)
        assert f"claude rm {copy['id']} failed): the next send resumes the copy's conversation" in result.stderr, result
        assert helper("send", worker, "go on").returncode == 0 and taken()[0][:3] == ["--bg", "--resume", copy["sessionId"]]
        assert helper("stop", worker).returncode == 0 and taken() == [["stop", copy["id"]]]
        edit(lambda data: data.remove(next(r for r in data if r["sessionId"] == copy["sessionId"])))
        assert helper("send", worker, "go on").returncode == 0 and taken()[0][:3] == ["--bg", "--resume", second["sessionId"]]
        # A copy in a Claude worktree of the clone is never removed: rm would delete a worktree it may share.
        worktree = clone / ".claude/worktrees/w"
        worktree.mkdir(parents=True)
        result, (argv, stop), (copy,) = fork(FAKE_COPY_CWD=str(worktree))
        assert stop == ["stop", copy["id"]] and worktree.is_dir(), stop
        assert "it is not in the clone itself): the next send resumes the copy's conversation" in result.stderr, result
        assert helper("send", worker, "go on").returncode == 0 and taken()[0][:3] == ["--bg", "--resume", copy["sessionId"]]

        # The limit: AGENT_WORKER_MAX_LIVE live sessions in all (never more than four).
        result = helper("list", AGENT_WORKER_MAX_LIVE="5")
        assert result.returncode == 2 and "must be 1 to 4" in result.stderr, result
        assert helper("start", "doku-automation/doku-tofu-modules", "--project", "doku-tofu-modules",
                      AGENT_WORKER_MAX_LIVE="2").returncode == 0
        taken()
        # stop and remove act on a clone prepare made, never on an organization's directory, whose name is a valid slug
        # (review 1, item 1): nothing stopped, nothing removed, uncommitted work stays.
        tofu_clone = area / "doku-automation/doku-tofu-modules"
        (tofu_clone / "uncommitted.txt").write_text("work in progress\n")
        (area / "plain").mkdir()
        (area / "otherorg/repo/.git").mkdir(parents=True)   # an organization's directory structure.yaml does not name
        for args, why in ((("stop", "doku-automation"), "is an organization's directory"),
                          (("remove", "doku-automation", "--force"), "is an organization's directory"),
                          (("stop", "otherorg"), "holds clones and is none itself"),
                          (("remove", "otherorg", "--force"), "holds clones and is none itself"),
                          (("remove", "plain", "--force"), "is not a clone (no .git directory)")):
            result = helper(*args)
            assert result.returncode == 2 and why in result.stderr and taken() == [], (args, result)
        assert (tofu_clone / "uncommitted.txt").is_file() and len(live()) == 2 and (area / "otherorg/repo/.git").is_dir()
        # stop reaches a worker's live session when its clone has no record or is gone (review 2, A); remove deletes a
        # clone without a record (made before #585: lead-cleanup accepts it through its reflog)
        for gone in ("norecord", "removed-by-hand"):
            (area / gone / ".git").mkdir(parents=True)
            edit(lambda data, gone=gone: data.append({"id": f"{len(gone):08x}", "sessionId": f"{len(gone):08x}-1",
                                                     "name": gone, "cwd": str(area / gone), "pid": 9, "status": "busy"}))
        subprocess.run(["rm", "-rf", str(area / "removed-by-hand")], check=True)
        for gone in ("norecord", "removed-by-hand"):
            result = helper("stop", gone)
            assert result.returncode == 0 and f"{gone}: stopped {len(gone):08x}" in result.stdout, result
            assert taken() == [["stop", f"{len(gone):08x}"]]
        result = helper("remove", "norecord")
        assert result.returncode == 0 and not (area / "norecord").exists(), result
        assert not list(area.glob(".removing.*")), "the holding directory goes with the clone"
        taken()
        result = helper("start", "pa", str(tmp / "brief.md"), AGENT_WORKER_MAX_LIVE="2")
        assert result.returncode == 2 and "2 live worker session(s), the limit is 2" in result.stderr, result
        result = helper("start", "pa", str(tmp / "brief.md"), "--make-room", "--claimed", "none", AGENT_WORKER_MAX_LIVE="2")
        assert result.returncode == 2 and "none of another worker is idle" in result.stderr and taken() == [], result
        # --make-room stops the session idle the longest: homelab-iac's job changed two hours ago, the other's now.
        edit(lambda data: [r.update(status="idle") for r in data if "pid" in r])
        iac, tofu = (next(r for r in live() if r["name"] == n) for n in (name, "Worker - doku-tofu-modules"))
        job(iac["id"], 120)
        job(tofu["id"], 0)
        result = helper("start", "pa", str(tmp / "brief.md"), "--make-room", "--claimed", "none", AGENT_WORKER_MAX_LIVE="2")
        assert result.returncode == 0 and f"stopped {name}'s idle session {iac['id']}" in result.stderr, result
        stop, argv = taken()
        assert stop == ["stop", iac["id"]] and argv[2] == "pa", (stop, argv)
        assert sorted(r["name"] for r in live()) == ["Worker - doku-tofu-modules", "pa"]

        # reap: an idle session past the grace is stopped (idle since its job's last change, else its start); a newer
        # one and a busy one are kept.
        edit(lambda data: [r.update(status="idle") for r in data if r["name"] == "pa"])
        job(tofu["id"], 45)
        pa_id = next(r["id"] for r in live() if r["name"] == "pa")
        # #688 review: work not committed in the clone, or in any worktree of it, keeps the session, and so does a clone
        # or worktree that cannot be read; the message names where
        tofu_kept = f"kept    {tofu['id']} (Worker - doku-tofu-modules): idle 45 min, "
        result = helper("reap", "--claimed", "none")
        assert result.returncode == 0 and tofu_kept + "uncommitted work in doku-automation/doku-tofu-modules\n" \
            in result.stdout and taken() == [], result
        (tofu_clone / "uncommitted.txt").unlink()
        tree = tmp / "tofu-worktree"
        git("worktree", "add", "-q", "-b", "wp/688-tree", str(tree), cwd=tofu_clone)
        (tree / "new.txt").write_text("untracked, not committed\n")
        result = helper("reap", "--claimed", "none")
        assert tofu_kept + f"uncommitted work in {tree}\n" in result.stdout and taken() == [], result
        (tree / "new.txt").unlink()
        assert os.geteuid() != 0, "root reads a mode-000 worktree: main() drops root first (#977)"
        subprocess.run(["chmod", "000", str(tree)], check=True)
        try:
            result = helper("reap", "--claimed", "none")
            assert tofu_kept + f"{tree} could not be read\n" in result.stdout and taken() == [], result
        finally:
            subprocess.run(["chmod", "755", str(tree)], check=True)
        git("worktree", "remove", str(tree), cwd=tofu_clone)
        # a session outside the work area, or in an independent project's workspace (structure.yaml's prefixes), is
        # never stopped however long idle; neither is a live row without any status (unknown, not idle)
        (area / "trame-site/.git").mkdir(parents=True)
        (area / "side-tool/.git").mkdir(parents=True)
        (area / "broken/.git").mkdir(parents=True)   # a .git directory git cannot read: kept
        (tmp / "area2/pa").mkdir(parents=True)       # a sibling whose name begins with the work area's: outside
        extra = {"e1e1e1e1": ("interactive", str(tmp)), "e2e2e2e2": ("trame", str(area / "trame-site")),
                 "e3e3e3e3": ("side", str(area / "side-tool/sub")), "e4e4e4e4": ("plain", str(area / "plain")),
                 "e6e6e6e6": ("sibling", str(tmp / "area2/pa")), "e7e7e7e7": ("broken", str(area / "broken"))}
        edit(lambda data: data.extend({"id": s, "sessionId": f"{s}-x", "name": n, "cwd": c, "pid": 7, "status": "idle",
                                       "startedAt": 1} for s, (n, c) in extra.items()))
        edit(lambda data: data.append({"id": "e5e5e5e5", "sessionId": "e5e5e5e5-x", "name": "mute", "cwd": str(area / "pa"),
                                       "pid": 7, "startedAt": 1}))
        for short in [*extra, "e5e5e5e5"]:
            job(short, 600)
        result = helper("reap", "--claimed", "none")
        for short, why in (("e1e1e1e1", "outside"), ("e2e2e2e2", "independent"), ("e3e3e3e3", "independent"),
                           ("e4e4e4e4", "outside"), ("e6e6e6e6", "outside")):
            assert f"kept    {short} ({extra[short][0]}): idle 600 min, not a worker's clone of the work area ({why})" \
                in result.stdout, (short, result)
        assert "kept    e7e7e7e7 (broken): idle 600 min, its clone could not be read" in result.stdout, result
        assert "e5e5e5e5" not in result.stdout, result
        # by their ids: a random session id (pa's) may begin with "e" too (#977, 1 run in 16)
        edit(lambda data: data.__setitem__(slice(None), [r for r in data if r["id"] not in {*extra, "e5e5e5e5"}]))
        assert result.returncode == 0 and f"stopped {tofu['id']} (Worker - doku-tofu-modules): idle 45 min" in result.stdout, result
        assert f"kept    {pa_id} (pa): idle 0 min, the grace is 30 min" in result.stdout, result
        stops, names = taken(), [r["name"] for r in live()]
        assert stops == [["stop", tofu["id"]]] and names == ["pa"], (stops, names, result.stdout)
        edit(lambda data: [r.update(status="busy", startedAt=1) for r in data if r["name"] == "pa"])
        result = helper("reap", "--claimed", "none", "--grace", "0")
        assert result.returncode == 0 and "reap: 0 session(s) stopped" in result.stdout and taken() == [], result
        assert helper("reap", "--claimed", "none", "--grace", "x").returncode == 2
        # A session waiting for a permission is never reaped, however old its job (review 1, item 8).
        edit(lambda data: [r.update(status="waiting") for r in data if r["name"] == "pa"])
        job(pa_id, 600)
        result = helper("reap", "--claimed", "none")
        assert result.returncode == 0 and pa_id not in result.stdout and taken() == [], result
        # A session that went busy after the list was read (the lead's message takes no lock) is not stopped: the list
        # is read again right before the stop (review 1, item 3).
        edit(lambda data: [r.update(status="idle") for r in data if r["name"] == "pa"])
        result = helper("reap", "--claimed", "none", FAKE_BUSY=pa_id)
        assert result.returncode == 0 and f"kept    {pa_id} (pa): no longer idle" in result.stdout and taken() == [], result
        (Path(str(sessions) + ".seen")).unlink()
        # Idle since: no readable state.json is "now", never the start (a long session that just went idle is kept); a
        # state.json the worker put in the future counts from the start; a FIFO in its place does not block the reap
        # with the lock held (review 1, items 4 and 6).
        edit(lambda data: [r.update(status="idle", startedAt=int((time.time() - 7200) * 1000))
                           for r in data if r["name"] == "pa"])
        (home / ".claude/jobs" / pa_id / "state.json").unlink()
        result = helper("reap", "--claimed", "none")
        assert f"kept    {pa_id} (pa): idle 0 min" in result.stdout and taken() == [], result
        os.mkfifo(home / ".claude/jobs" / pa_id / "state.json")
        began = time.time()
        result = helper("reap", "--claimed", "none")
        assert f"kept    {pa_id} (pa): idle 0 min" in result.stdout and time.time() - began < 30, result
        (home / ".claude/jobs" / pa_id / "state.json").unlink()
        # without state.json the idle time counts from the lead's first look (a file of the lead's beside the lock), not
        # from "now" on every reap: a worker that deletes the file is still reaped (review 2, D)
        seen = tmp / "lead-home/idle-seen"
        (first_seen,) = [line.split() for line in seen.read_text().splitlines() if line.startswith(pa_id + " ")]
        assert abs(int(first_seen[1]) - time.time()) < 60, first_seen
        seen.write_text(f"{pa_id} {int(time.time()) - 3600}\nffffffff 1\n")
        result = helper("reap", "--claimed", "none")
        assert f"stopped {pa_id} (pa): idle 60 min" in result.stdout and taken() == [["stop", pa_id]], result
        assert "ffffffff" not in seen.read_text(), "the record keeps only the sessions idle now"
        assert helper("send", "pa", "go on").returncode == 0
        taken()
        (pa_again,) = [r for r in live() if r["name"] == "pa"]
        edit(lambda data: [r.update(status="idle", startedAt=int((time.time() - 7200) * 1000))
                           for r in data if r["name"] == "pa" and "pid" in r])
        job(pa_again["id"], -600)   # ten hours ahead
        result = helper("reap", "--claimed", "none")
        assert f"stopped {pa_again['id']} (pa): idle 120 min" in result.stdout and taken() == [["stop", pa_again["id"]]], result

        # --make-room: the idle session chosen from the first list went busy meanwhile: not stopped, nothing started.
        assert helper("send", "pa", "go on").returncode == 0
        (pa_live,) = [r for r in live() if r["name"] == "pa"]
        edit(lambda data: [r.update(status="idle") for r in data if r["name"] == "pa"])
        taken()
        result = helper("start", worker, "--project", "homelab-iac", "--make-room", "--claimed", "none", AGENT_WORKER_MAX_LIVE="1",
                        FAKE_BUSY=pa_live["id"])
        assert result.returncode == 2 and "is no longer idle: not stopped" in result.stderr, result
        assert "none of another worker is idle" in result.stderr and taken() == [], result
        (Path(str(sessions) + ".seen")).unlink()
        # A launch that is not listed within the wait fails (exit 3): the next start must not miss it (review 1, item 5).
        helper("stop", "pa")
        taken()
        result = helper("start", worker, "--project", "homelab-iac", FAKE_DELAY="-1")
        assert result.returncode == 3 and "is not listed live after 5s" in result.stderr, result
        taken()
        for value in ("0", "4", "601", "x"):
            result = helper("list", AGENT_WORKER_LAUNCH_WAIT=value)
            assert result.returncode == 2 and ("must be 5 to 600" in result.stderr or "not a number" in result.stderr), result
        # The lock only in a directory of the lead's own, mode 0700; never a link (review 1, item 7). Every mode is set
        # here explicitly: the merge gate runs with umask 077, where a directory made without a mode is 0700.
        (tmp / "open").mkdir()
        (tmp / "open").chmod(0o755)
        (tmp / "shared").mkdir()
        (tmp / "shared").chmod(0o3770)   # like the work area: the group may enter and write
        (tmp / "lead-home/link.lock").symlink_to(tmp / "elsewhere/x")
        for lock, why in ((tmp / "open/launch.lock", "is not the lead's own without access for group and others"),
                          (tmp / "shared/launch.lock", "is not the lead's own without access for group and others"),
                          (tmp / "lead-home/link.lock", "is not a regular file of the lead's")):
            result = helper("reap", "--claimed", "none", AGENT_WORKER_LOCK=str(lock))
            assert result.returncode == 2 and why in result.stderr, (lock, result)
        # below a setgid parent (the merge gate's run directory) the directory made 0700 reads 2700: still the lead's
        # alone, accepted; group access is refused there too
        (tmp / "setgid").mkdir()
        (tmp / "setgid").chmod(0o2755)
        result = helper("reap", "--claimed", "none", AGENT_WORKER_LOCK=str(tmp / "setgid/lock-dir/launch.lock"))
        assert result.returncode == 0, result
        assert (tmp / "setgid/lock-dir").stat().st_mode & 0o7777 == 0o2700, oct((tmp / "setgid/lock-dir").stat().st_mode)
        (tmp / "setgid/lock-dir").chmod(0o2750)
        result = helper("reap", "--claimed", "none", AGENT_WORKER_LOCK=str(tmp / "setgid/lock-dir/launch.lock"))
        assert result.returncode == 2 and "without access for group and others" in result.stderr, result

        # The race for the last slot: two starts at once with one slot free, each new session listed a second after
        # claude --bg returns (3 s). The lock is held until it is listed: exactly one starts.
        race = {**env, "AGENT_WORKER_MAX_LIVE": "1", "FAKE_DELAY": "3"}
        runs = [subprocess.Popen([script, "start", w, "--project", p], cwd=lead, env=race, stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, text=True)
                for w, p in ((worker, "homelab-iac"), ("doku-automation/doku-tofu-modules", "doku-tofu-modules"))]
        outcomes = sorted((run.wait(timeout=60), run.stderr.read()) for run in runs)
        assert [code for code, _ in outcomes] == [0, 2] and "the limit is 1" in outcomes[1][1], outcomes
        time.sleep(3.5)
        assert len(live()) == 1 and len([a for a in taken() if "--bg" in a]) == 1, live()

        # Worker states (#688): status classifies from the session, its job's last change and the work the lead read
        # (--work); stalled exits 4, crashed 5; nothing is restarted.
        def session(short, status, who=name, cwd=clone, pid=True):
            row = {"id": short, "sessionId": short + "-0000", "name": who, "cwd": str(cwd), "status": status,
                   "startedAt": int((time.time() - 7200) * 1000)}
            if pid:
                row["pid"] = 4242
            return row

        def state(*args, **extra):
            result = helper("status", worker, *args, **extra)
            lines = result.stdout.splitlines()
            assert lines and lines[-1].startswith(f"{name}: state "), result
            return result.returncode, lines[-1][len(f"{name}: state "):]

        sessions.write_text(json.dumps([session("aaaa0001", "busy")]))
        job("aaaa0001", 10)
        code, text = state("--work", "impl:688")
        assert code == 0 and text == "executing: live session aaaa0001 busy, its job unchanged for 10 min; #688 in Implementation", text
        job("aaaa0001", 90)
        code, text = state("--work", "impl:688")
        assert code == 4 and text.startswith("stalled: live session aaaa0001 busy, its job unchanged for 90 min (stall after 60 min)"), text
        code, text = state("--work", "impl:688", "--stall", "120")
        assert code == 0 and text.startswith("executing:"), text
        code, text = state("--work", "impl:688", AGENT_WORKER_STALL_MINUTES="30")
        assert code == 4, text
        sessions.write_text(json.dumps([session("aaaa0001", "waiting")]))
        code, text = state("--work", "none")
        assert code == 4 and "waiting for a permission" in text, text
        # an idle session while its repository has work in Implementation: between turns, then stalled; never "idle"
        sessions.write_text(json.dumps([session("aaaa0001", "idle")]))
        job("aaaa0001", 5)
        code, text = state("--work", "impl:688,689/review:700")
        assert code == 0 and text.startswith("executing: live session aaaa0001 idle between turns while #688, #689 in Implementation"), text
        job("aaaa0001", 61)
        code, text = state("--work", "impl:688")
        assert code == 4 and text.startswith("stalled: live session aaaa0001 idle while #688 in Implementation"), text
        # waiting states: the gate or CI first, then review, then the operator; then idle
        for work, expected in (("ci:701/review:700/operator:702", "waiting-ci: live session aaaa0001 idle, its job unchanged for 61 min; #701 waiting for the gate, CI or publication"),
                               ("review:700/operator:702", "waiting-review: live session aaaa0001 idle, its job unchanged for 61 min; #700 in Review"),
                               ("operator:702", "waiting-operator: live session aaaa0001 idle, its job unchanged for 61 min; #702 waiting for the operator (Waiting for Approval or Blocked)"),
                               ("ready:703", "idle: live session aaaa0001 idle, its job unchanged for 61 min; nothing in progress (#703 Ready, for the next launch)"),
                               ("none", "idle: live session aaaa0001 idle, its job unchanged for 61 min; nothing in progress, nothing assigned")):
            code, text = state("--work", work)
            assert (code, text) == (0, expected), (work, text)
        code, text = state()
        assert code == 0 and text.startswith("idle: ") and "work not read (--work): reap needs --claimed" in text, text
        # a live row with no status, state or waitingFor: unknown and kept, never idle (so never reaped) (#688 review)
        mute = session("aaaa0001", "idle")
        del mute["status"]
        sessions.write_text(json.dumps([mute]))
        code, text = state("--work", "none")
        assert code == 0 and text.startswith("unknown: live session aaaa0001 in state 'unknown'") and "kept, never reaped" in text, text
        # crashed: no live process (a row without a pid, or no row at all) while work is in Implementation
        sessions.write_text(json.dumps([session("aaaa0001", "idle", pid=False)]))
        code, text = state("--work", "impl:688")
        assert code == 5 and text == "crashed: 1 session row(s), none with a live process while #688 in Implementation; reported, not restarted", text
        sessions.write_text("[]")
        code, text = state("--work", "impl:688/review:700")
        assert code == 5 and text.startswith("crashed: no session row while #688 in Implementation"), text
        assert state("--work", "review:700") == (0, "waiting-review: no live session; #700 in Review")
        assert state("--work", "none") == (0, "idle: no live session; nothing in progress, nothing assigned")
        assert taken() == [], "status starts and stops nothing"
        for bad in ("impl", "impl:", "impl:x", "Implementation:1", "impl:1;rm", "impl:1/", "none/impl:1"):
            result = helper("status", worker, "--work", bad)
            assert result.returncode == 2 and "--work takes" in result.stderr, (bad, result)
        for bad in ("4", "1441", "x"):
            assert helper("status", worker, "--stall", bad).returncode == 2, bad

        # reap and --make-room only with the claims read on the lead's side; a claimed worker's session is never stopped
        # (by its name or by its directory), whatever its idle time; `all` stops nothing.
        result = helper("reap")
        assert result.returncode == 2 and "reap needs --claimed" in result.stderr and taken() == [], result
        # the claims come from --claimed only, never from the environment (#688 review)
        result = helper("reap", WORKER_CLAIMS="*", CLAIMS_GIVEN="1")
        assert result.returncode == 2 and "reap needs --claimed" in result.stderr and taken() == [], result
        for bad in ("", "a,,b", "a,", "../x", "Homelab/../x", "a b"):
            result = helper("reap", "--claimed", bad)
            assert result.returncode == 2 and taken() == [], (bad, result)
        tofu_name = "Worker - doku-tofu-modules"
        old = [session("bbbb0001", "idle"), session("bbbb0002", "idle", who="renamed", cwd=tofu_clone / ".claude/worktrees/x"),
               session("bbbb0003", "idle", who="pa", cwd=area / "pa")]
        for row in old:
            job(row["id"], 120)
        sessions.write_text(json.dumps(old))
        result = helper("reap", "--claimed", "all")
        assert result.returncode == 0 and "reap: 0 session(s) stopped" in result.stdout and taken() == [], result
        result = helper("reap", "--claimed", f"{worker},doku-automation/doku-tofu-modules")
        assert result.returncode == 0, result
        assert "kept    bbbb0001 (Worker - homelab-iac): idle 120 min, its repository has a work package in Implementation" in result.stdout, result
        assert "kept    bbbb0002 (renamed): idle 120 min, its repository has a work package in Implementation" in result.stdout, result
        assert "stopped bbbb0003 (pa): idle 120 min" in result.stdout and taken() == [["stop", "bbbb0003"]], result
        # --make-room passes over a claimed worker's session, even the one idle the longest, and stops the next
        job("bbbb0002", 30)
        sessions.write_text(json.dumps(old[:2]))
        result = helper("start", "pa", str(tmp / "brief.md"), "--make-room", AGENT_WORKER_MAX_LIVE="2")
        assert result.returncode == 2 and "--make-room needs --claimed" in result.stderr and taken() == [], result
        result = helper("start", "pa", str(tmp / "brief.md"), "--make-room", "--claimed", worker, AGENT_WORKER_MAX_LIVE="2")
        assert result.returncode == 0, result
        assert "Worker - homelab-iac's session bbbb0001 is idle but its repository has a work package in Implementation: not stopped" in result.stderr, result
        stop, argv = taken()
        assert stop == ["stop", "bbbb0002"] and argv[2] == "pa", (stop, argv)
        sessions.write_text(json.dumps(old[:1]))
        taken()
        result = helper("start", "doku-automation/doku-tofu-modules", "--project", "doku-tofu-modules", "--make-room",
                        "--claimed", worker, AGENT_WORKER_MAX_LIVE="1")
        assert result.returncode == 2 and "none of another worker is idle without work (in Implementation, or uncommitted " \
            "in its clone)" in result.stderr, result
        assert taken() == [] and [r["id"] for r in live()] == ["bbbb0001"]
        # --make-room passes over a session with work not committed in its clone, and one in an independent project's
        # workspace, and says so; once the clone is clean that session is the one stopped (#688 review)
        (area / "pa/draft.txt").write_text("not committed\n")
        rows = [session("bbbb0004", "idle", who="pa", cwd=area / "pa"),
                session("bbbb0005", "idle", who="trame", cwd=area / "trame-site")]
        for row in rows:
            job(row["id"], 120)
        sessions.write_text(json.dumps(rows))
        result = helper("start", worker, "--project", "homelab-iac", "--make-room", "--claimed", "none", AGENT_WORKER_MAX_LIVE="2")
        assert result.returncode == 2 and taken() == [], result
        assert "pa's session bbbb0004 is idle but uncommitted work in pa: not stopped" in result.stderr, result
        assert "trame's session bbbb0005 is idle but not a worker's clone of the work area (independent): not stopped" \
            in result.stderr, result
        (area / "pa/draft.txt").unlink()
        result = helper("start", worker, "--project", "homelab-iac", "--make-room", "--claimed", "none", AGENT_WORKER_MAX_LIVE="2")
        assert result.returncode == 0 and "stopped pa's idle session bbbb0004" in result.stderr, result
        assert taken()[0] == ["stop", "bbbb0004"], result
        sessions.write_text("[]")

        # configs reads the clones below an organization directory too.
        git("config", "core.pager", "sh", cwd=clone)
        result = helper("configs")
        assert result.returncode != 0 and f"{clone}/.git/config sets an executable option" in result.stdout, result
        git("config", "--unset", "core.pager", cwd=clone)
        assert helper("configs").returncode == 0
        # a .git in an organization's directory would hide the clones below it: a failure, and the clones still read
        (area / "doku-automation/.git").mkdir()
        git("config", "core.pager", "sh", cwd=clone)
        result = helper("configs")
        assert result.returncode != 0 and "doku-automation/.git: an organization's directory holds a .git" in result.stdout, result
        assert f"{clone}/.git/config sets an executable option" in result.stdout, result
        git("config", "--unset", "core.pager", cwd=clone)
        (area / "doku-automation/.git").rmdir()
        assert helper("configs").returncode == 0
        # fetch: a work package branch of the repository's clone into worker-wp/<repository>/<id>-<words>.
        git("checkout", "-q", "-b", "wp/643-launcher", cwd=clone)
        (clone / "w.txt").write_text("w\n")
        git("add", "-A", cwd=clone)
        git("commit", "-q", "-m", "feat: work package 643", cwd=clone)
        result = helper("fetch", worker, str(lead), "--branch", "wp/643-launcher")
        assert result.returncode == 0 and "feat: work package 643" in result.stdout, result
        assert git("rev-parse", "refs/remotes/worker-wp/homelab-iac/643-launcher") == git("rev-parse", "HEAD", cwd=clone)


def check_organization_directories():
    """#643: the role creates <root>/<organization> for each organization of structure.yaml's repositories (forgejo
    <organization>/<repository>), the lead's, the work group's, 2750; the list is derived (Ansible's own
    templating with the role's defaults), and a name that is not plain fails the play."""
    here = Path(__file__).resolve().parent
    saved = sys.path[:]
    sys.path[:] = [entry for entry in sys.path if Path(entry or ".").resolve() != here]
    try:
        from ansible.parsing.dataloader import DataLoader
        from ansible.plugins.loader import init_plugin_loader
        from ansible.template import Templar, trust_as_template
        init_plugin_loader()   # the file lookup of the defaults
    finally:
        sys.path[:] = saved
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    values = dict(defaults, playbook_dir=str(ROOT / "ansible/playbooks"))
    templar = Templar(loader=DataLoader(), variables=values)
    values["agent_worker_structure"] = templar.template(trust_as_template(defaults["agent_worker_structure"]))
    templar = Templar(loader=DataLoader(), variables=values)
    organizations = templar.template(trust_as_template(defaults["agent_worker_organizations"]))
    structure = yaml.safe_load((ROOT / "services/openproject/structure.yaml").read_text())
    expected = sorted({spec["forgejo"].split("/")[0] for spec in structure["projects"]["repositories"].values()})
    # (Jinja sorts without case: the order is the template's, the set and the uniqueness are checked)
    assert sorted(organizations) == expected and len(set(organizations)) == len(organizations), organizations
    assert {"Homelab", "doku-automation"} <= set(expected), expected
    tasks = {t["name"]: t for t in yaml.safe_load((ROLE / "tasks/main.yml").read_text())}
    names = list(tasks)
    create = tasks["Create the organization directories of the work area"]
    # the lead's, not group-writable (review 1 of #643): the worker cannot create a .git there
    assert create["ansible.builtin.file"] == {"path": "{{ agent_worker_root }}/{{ item }}", "state": "directory",
                                              "owner": "{{ agent_worker_lead }}", "group": "{{ agent_worker_group }}",
                                              "mode": "2750"}
    assert create["loop"] == "{{ agent_worker_organizations }}"
    assert (names.index("Create the shared work area") < names.index("Require plain organization names")
            < names.index("Create the organization directories of the work area"))
    that = tasks["Require plain organization names"]["ansible.builtin.assert"]["that"]
    for orgs, ok in ((expected, True), ([], False), (["Homelab", "../etc"], False), (["a b"], False), (["x/y"], False)):
        judged = Templar(loader=DataLoader(), variables={"agent_worker_organizations": orgs})
        assert all(judged.evaluate_conditional(trust_as_template(c)) for c in that) == ok, (orgs, ok)


def check_role_check_mode():
    """--check runs through: every read a later task depends on runs in check mode (check_mode: false, changed_when:
    false); every task that acts (starts a unit, installs) is skipped in check mode, and nothing consumes its result
    there; tasks reading what a first apply has not created yet are guarded."""
    def walk(tasks, guards=()):
        for task in tasks:
            own = guards + ((str(task["when"]),) if "when" in task else ())
            yield task, own
            for key in ("block", "always", "rescue"):
                if key in task:
                    yield from walk(task[key], own)
    acting = {"Install the worker's missing tools", "Start a sandboxed unit as the gate",
              "Write the steps unit's network for the proof", "Prove the gate's network rules are enforced",
              "Start a probe unit named like a gate unit", "Start a scope in the workers' slice"}
    seen = set()
    for name in ("main.yml", "merge_gate.yml", "merge_gate_tool.yml", "merge_gate_providers.yml", "budget.yml"):
        for task, guards in walk(yaml.safe_load((ROLE / "tasks" / name).read_text())):
            module = next((k for k in task if k in ("ansible.builtin.command", "ansible.builtin.shell", "ansible.builtin.script", "ansible.builtin.getent")), None)
            if module is None:
                continue
            seen.add(task["name"])
            if task["name"] in acting:
                assert any("not ansible_check_mode" in g for g in guards), f"{name}: {task['name']} must be skipped in check mode"
            else:
                assert task.get("check_mode") is False and task.get("changed_when") is False, \
                    f"{name}: the read {task['name']!r} must run in check mode with changed_when: false"
    assert acting <= seen and {"Read the worker's groups", "Read the worker's sudo rights", "Read the gate's groups",
                               "Read the gate's sudo rights"} <= seen
    tasks = {t["name"]: t for t in yaml.safe_load((ROLE / "tasks/main.yml").read_text())}
    assert "agent_worker_account_exists" in tasks["Require no privileged group and no sudo right"]["when"]
    assert "agent_worker_account_exists" in tasks["Find the worker's declared tools that are not installed yet"]["when"]
    # Plane's relay and broker units left with Plane (TASK-126): the role only removes them, one fixed path each, and
    # creates nothing of Plane's any more.
    removals = {"Remove the lead's Plane broker units (the timer was stopped by hand first)":
                [f"/home/{{{{ agent_worker_lead }}}}/.config/systemd/user/{{{{ item }}}}"],
                "Remove the Plane relay (spool, mirror, lead-uid)": ["/srv/plane-relay"],
                "Remove the former Plane spool and mirror from the work area": ["{{ agent_worker_root }}/{{ item }}"]}
    for name, (path,) in removals.items():
        assert tasks[name]["ansible.builtin.file"] == {"path": path, "state": "absent"}, name
    assert tasks["Remove the lead's Plane broker units (the timer was stopped by hand first)"]["loop"] == [
        "timers.target.wants/plane-broker.timer", "plane-broker.timer", "plane-broker.service"]
    assert "agent_worker_relay_root" not in (ROLE / "defaults/main.yml").read_text(), "the relay's path is a literal"
    plane_tasks = [n for n in tasks if "plane" in n.lower() or "relay" in n.lower()]
    assert sorted(plane_tasks) == sorted(removals), plane_tasks


def check_budget():
    """TASK-118: the role owns the execution budget, exactly two files of /etc/systemd, from its defaults (the values
    the lead installed by hand after the saturation of 2026-12-07); a change reloads the manager before the proofs,
    which read back what the kernel enforces and fail the play otherwise."""
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    assert (defaults["agent_gate_cpu_quota"], defaults["agent_gate_cpu_weight"], defaults["agent_gate_io_weight"],
            defaults["agent_gate_nice"]) == (500, 30, 30, 10), defaults
    assert defaults["agent_worker_slice"] == "dokulab-workers.slice"
    assert (defaults["agent_worker_slice_cpu_quota"], defaults["agent_worker_slice_cpu_weight"],
            defaults["agent_worker_slice_io_weight"], defaults["agent_worker_slice_memory_high"]) == (400, 50, 50, "6G")
    main_tasks = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
    assert main_tasks[-1].get("ansible.builtin.import_tasks") == "budget.yml", "after the gate's account (the probe runs as it)"
    tasks = yaml.safe_load((ROLE / "tasks/budget.yml").read_text())
    by_name = {t["name"]: t for t in tasks}
    # Only these paths of /etc/systemd, in the whole role: every file, copy, template or lineinfile target there.
    def targets(entries):
        for task in entries:
            for key in ("block", "always", "rescue"):
                yield from targets(task.get(key, []))
            for module, args in task.items():
                if module.startswith("ansible.builtin.") and isinstance(args, dict):
                    yield from (args[k] for k in ("path", "dest") if isinstance(args.get(k), str))
    paths = set()
    for name in ("main.yml", "merge_gate.yml", "merge_gate_tool.yml", "merge_gate_providers.yml", "budget.yml"):
        paths |= {t for t in targets(yaml.safe_load((ROLE / "tasks" / name).read_text())) if "/etc/systemd" in t}
    assert paths == {"/etc/systemd/system/merge-gate-.service.d", "/etc/systemd/system/merge-gate-.service.d/10-budget.conf",
                     "/etc/systemd/system/{{ agent_worker_slice }}"}, paths
    gate = by_name["Install the gate units' budget (CPU quota, weights, priority)"]["ansible.builtin.copy"]
    assert gate["dest"] == "/etc/systemd/system/merge-gate-.service.d/10-budget.conf" and gate["mode"] == "0644"
    assert gate["content"].splitlines()[1:] == ["[Service]", "CPUQuota={{ agent_gate_cpu_quota }}%",
                                                "CPUWeight={{ agent_gate_cpu_weight }}", "IOWeight={{ agent_gate_io_weight }}",
                                                "Nice={{ agent_gate_nice }}"], gate["content"]
    slice_unit = by_name["Install the workers' slice"]["ansible.builtin.copy"]
    assert slice_unit["dest"] == "/etc/systemd/system/{{ agent_worker_slice }}"
    for line in ("[Slice]", "CPUQuota={{ agent_worker_slice_cpu_quota }}%", "CPUWeight={{ agent_worker_slice_cpu_weight }}",
                 "IOWeight={{ agent_worker_slice_io_weight }}", "MemoryHigh={{ agent_worker_slice_memory_high }}",
                 "MemoryMax=infinity"):
        assert line in slice_unit["content"].splitlines(), line
    # The reload before the proofs, when either file changed (a task, not a handler: handlers run after the proofs).
    names = [t["name"] for t in tasks]
    reload = by_name["Reload the service manager when the budget changed"]
    assert reload["ansible.builtin.systemd_service"] == {"daemon_reload": True}
    assert "agent_budget_gate.changed" in reload["when"] and "agent_budget_slice.changed" in reload["when"]
    assert names.index("Reload the service manager when the budget changed") < names.index("Prove the budget applies")
    proof = by_name["Prove the budget applies"]
    assert proof["when"] == "not ansible_check_mode"
    probe, scope = proof["block"]
    argv = probe["ansible.builtin.command"]["argv"]
    # Named like a gate unit (the drop-in applies), never like one of lead-integrate.sh's (which it would stop).
    unit = next(a for a in argv if a.startswith("--unit="))[len("--unit="):]
    assert unit.startswith("merge-gate-") and not re.fullmatch(
        r"merge-gate-[0-9a-f]{12}-(trusted|main|candidate)-(checks|steps)-[0-9]+-[0-9]+", unit), unit
    integrate = (ROOT / "scripts/lead-integrate.sh").read_text()
    assert "^merge-gate-[0-9a-f]{12}-(trusted|main|candidate)-(checks|steps)-[0-9]+-[0-9]+\\.service$" in integrate
    assert "cpu.max" in argv[-1] and "cpu.weight" in argv[-1] and "$19" in argv[-1]
    for needle in ("agent_budget_gate_cpu_max", "agent_gate_cpu_weight", "agent_gate_nice", ".rc != 0"):
        assert needle in probe["failed_when"], needle
    argv = scope["ansible.builtin.command"]["argv"]
    assert argv[:5] == ["sudo", "-n", "systemd-run", "--scope", "--quiet"] and "--slice={{ agent_worker_slice }}" in argv
    # systemd-run expands ${...} in the command unless told not to: the scope's shell reads ${cg%/*} (first live apply,
    # 2026-12-07: the proof failed on an empty expansion); both proofs and agent-worker.sh pass the flag before `--`.
    assert "--expand-environment=no" in argv[:argv.index("--")] and "${cg%/*}" in argv[-1], argv
    assert "--expand-environment=no" in probe["ansible.builtin.command"]["argv"]
    assert "--expand-environment=no --slice=" in (ROOT / "scripts/agent-worker.sh").read_text()
    for needle in ("agent_budget_slice_cgroup", "agent_budget_slice_cpu_max", "human_to_bytes", ".rc != 0"):
        assert needle in scope["failed_when"], needle
    # The expected cpu.max of a quota in percent, and the slice's cgroup path, as the proof computes them.
    assert proof["vars"]["agent_budget_gate_cpu_max"] == "{{ agent_gate_cpu_quota * 1000 }} 100000"
    assert "split('-')" in proof["vars"]["agent_budget_slice_cgroup"]


def check_reexec_environment():
    """#824: a lead session without the work group re-runs the script through sudo -g <group>, which resets the
    environment: every AGENT_WORKER_* setting the script reads is passed on, with its value (a model chosen by
    AGENT_WORKER_MODEL was dropped), and the group is AGENT_WORKER_GROUP's. A session in the group is not re-run."""
    script = ROOT / "scripts/agent-worker.sh"
    read = set(re.findall(r"AGENT_WORKER_[A-Z_]+", script.read_text())) - {"AGENT_WORKER_REEXEC"}
    assert {"AGENT_WORKER_MODEL", "AGENT_WORKER_EFFORT", "AGENT_WORKER_GROUP", "AGENT_WORKER_SLICE",
            "AGENT_WORKER_CONTRACT_REF", "AGENT_WORKER_BUNDLE_MAX_MIB"} <= read, read
    with tempfile.TemporaryDirectory(prefix="agent-worker-reexec-") as directory:
        tmp = Path(directory)
        stubs = tmp / "bin"
        stubs.mkdir()
        log = tmp / "sudo.args"
        (stubs / "sudo").write_text(f'#!/usr/bin/env bash\nprintf "%s\\0" "$@" > "{log}"\n')
        (stubs / "sudo").chmod(0o755)
        values = {name: f"value-{name.lower()}" for name in read}
        values.update({"AGENT_WORKER_GROUP": "no-such-group-824", "AGENT_WORKER_SLICE": "reexec-824.slice",
                       "AGENT_WORKER_ROOT": str(tmp / "area"), "AGENT_WORKER_USER": "worker-824",
                       "AGENT_WORKER_MODEL": "claude-opus-5-5", "AGENT_WORKER_EFFORT": "high"})
        env = {k: v for k, v in os.environ.items() if not k.startswith("AGENT_WORKER_")}
        env.update(values, PATH=f"{stubs}:{os.environ['PATH']}", HOME=str(tmp))
        result = subprocess.run([str(script), "list"], env=env, capture_output=True, text=True, timeout=60)
        assert result.returncode == 0, result.stderr
        args = log.read_text().split("\0")[:-1]
        me = subprocess.run(["id", "-un"], capture_output=True, text=True, check=True).stdout.strip()
        assert args[:5] == ["-n", "-u", me, "-g", "no-such-group-824"], args
        split = args.index("--")
        assert args[split + 1:] == [str(script), "list"], args
        passed = dict(a.split("=", 1) for a in args[5:split])
        assert passed.pop("AGENT_WORKER_REEXEC") == "1" and passed == values, (sorted(set(values) ^ set(passed)), passed)
        # unset settings pass on empty, which every read treats as unset (${VAR:-default})
        env = {k: v for k, v in env.items() if k not in values or k in ("AGENT_WORKER_GROUP", "AGENT_WORKER_ROOT")}
        subprocess.run([str(script), "list"], env=env, capture_output=True, text=True, timeout=60, check=True)
        passed = dict(a.split("=", 1) for a in log.read_text().split("\0")[5:-1] if "=" in a)
        assert passed["AGENT_WORKER_MODEL"] == passed["AGENT_WORKER_EFFORT"] == "" and \
            passed["AGENT_WORKER_SLICE"] == "dokulab-workers.slice" and passed["AGENT_WORKER_USER"] == "claude-worker", passed
        assert all(re.search(rf"\${{{name}:-", script.read_text()) for name in read - {"AGENT_WORKER_USER"}), \
            "an empty value reads as unset"
        # a session already in the group is not re-run
        log.unlink()
        group = subprocess.run(["id", "-gn"], capture_output=True, text=True, check=True).stdout.strip()
        subprocess.run([str(script), "no-such-command"], env={**env, "AGENT_WORKER_GROUP": group}, capture_output=True,
                       text=True, timeout=60)
        assert not log.exists(), "re-run although the session has the group"


def main():
    unprivileged.drop()  # as root (CI), every case runs as nobody; as any other account nothing changes (#977)
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    tasks = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
    user = defaults["agent_worker_user"]
    assert user != defaults["agent_worker_lead"]
    for group in ("sudo", "adm", "docker", "lxd", "libvirt", "kvm", "disk", "shadow"):
        assert group in defaults["agent_worker_forbidden_groups"], group
    tools = defaults["agent_worker_mise_tools"]
    assert "claude" in tools
    assert not any("phase" in t or "infisical" in t for t in tools), "no secret-store CLI for the worker"

    users = [t["ansible.builtin.user"] for t in tasks_by_module(tasks, "ansible.builtin.user")]
    worker = next(u for u in users if u["name"] == "{{ agent_worker_user }}")
    assert worker["append"] is False and worker["groups"] == ["{{ agent_worker_group }}"]
    assert worker["password"] == "!" and worker["password_lock"] is True
    lead = next(u for u in users if u["name"] == "{{ agent_worker_lead }}")
    assert lead["append"] is True and lead["groups"] == ["{{ agent_worker_group }}"]

    files = {t["ansible.builtin.file"]["path"]: t["ansible.builtin.file"] for t in tasks_by_module(tasks, "ansible.builtin.file")
             if "path" in t["ansible.builtin.file"]}
    assert files["/home/{{ agent_worker_user }}"]["mode"] == "0700"
    area = files["{{ agent_worker_root }}"]
    assert area["mode"] == "3770" and area["owner"] == "root" and area["group"] == "{{ agent_worker_group }}"
    # The gate account (tasks/merge_gate.yml) is not the worker and not in its group; tests/merge-gate.py checks it.
    assert defaults["agent_gate_user"] != user and defaults["agent_gate_root"] != defaults["agent_worker_root"]

    # The lead's git never trusts a worker clone: no system-wide safe.directory; the worker trusts them for itself.
    gitconfig = next(t for t in tasks if t.get("name") == "Remove the system-wide safe.directory of the earlier design")
    assert gitconfig["ansible.builtin.blockinfile"]["state"] == "absent"
    assert not any("/etc/gitconfig" in str(t) and "directory =" in str(t) for t in tasks)
    worker_gitconfig = next(t["ansible.builtin.copy"] for t in tasks_by_module(tasks, "ansible.builtin.copy")
                            if t["ansible.builtin.copy"].get("dest", "").endswith("/.gitconfig"))
    assert "[safe]" in worker_gitconfig["content"] and "directory = {{ agent_worker_root }}/*" in worker_gitconfig["content"]
    assert worker_gitconfig["dest"] == "/home/{{ agent_worker_user }}/.gitconfig"

    asserts = " ".join(str(t["ansible.builtin.assert"]["that"]) for t in tasks_by_module(tasks, "ansible.builtin.assert"))
    for needle in ("roth", "xoth", "intersect(agent_worker_forbidden_groups)", "is not allowed to run sudo"):
        assert needle in asserts, needle
    text = (ROLE / "tasks/main.yml").read_text()
    assert "sudoers" not in text and "NOPASSWD" not in text, "the role never grants sudo"
    settings = next(t["ansible.builtin.copy"] for t in tasks_by_module(tasks, "ansible.builtin.copy")
                    if t["ansible.builtin.copy"].get("dest", "").endswith("/.claude/settings.json"))
    assert settings["mode"] == "0600" and settings["src"] == "{{ agent_worker_claude_settings }}"
    assert defaults["agent_worker_claude_settings"].endswith(".claude/worker-settings.json")

    # What that profile holds: credentials and live operations are denied, nothing is allowed; and the lead's own limits
    # (these assertions lived in the program board's test until it left with the board).
    worker = json.loads((ROOT / ".claude/worker-settings.json").read_text())
    deny = worker["permissions"]["deny"]
    assert "allow" not in worker["permissions"]
    # no shorter session retention without the operator's decision (#585 review): Claude Code's default applies
    assert "cleanupPeriodDays" not in worker
    # The lead's local state is denied at the checkout's canonical path (and at the one it had before 2026-12-13).
    assert "Read(//home/ubuntu/repos/homelab-iac/.local/**)" in deny
    for rule in ("Agent", "Workflow", "Read(~/.ssh/**)", "Read(~/.kube/**)", "Read(~/.phase/**)", "Read(~/.git-credentials)",
                 "Bash(*secrets.py*)", "Bash(git push*)", "Bash(make *-apply*)", "Bash(make *-configure*)",
                 "Bash(tofu apply*)", "Bash(ssh *)", "Bash(kubectl *)"):
        assert rule in deny, rule
    lead = json.loads((ROOT / ".claude/settings.json").read_text())
    assert lead["env"]["CLAUDE_CODE_MAX_CONCURRENT_SUBAGENTS"] == "4"
    assert lead["env"]["CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH"] == "1"
    assert lead["worktree"]["baseRef"] == "head"
    assert "bypassPermissions" not in json.dumps(lead) + json.dumps(worker)

    # Both playbooks apply the role; the full workstation run keeps it.
    own = yaml.safe_load((ROOT / "ansible/playbooks/configure-agent-worker.yml").read_text())
    assert own[0]["hosts"] == "mgmt_control" and own[0]["roles"] == ["agent_worker"]
    assert "name: agent_worker" in (ROOT / "ansible/playbooks/configure-mgmt-control.yml").read_text()

    # Helper: acts as the worker only through sudo -u, removes the clone's origin, probes the credential paths.
    helper = (ROOT / "scripts/agent-worker.sh").read_text()
    subprocess.run(["bash", "-n", str(ROOT / "scripts/agent-worker.sh")], check=True)
    # The workspace trust is recorded before every start and every send (a send to a clone was refused as "Workspace
    # not trusted" on 2026-12-08: another clone's session had written the account's file back without the entry). The
    # snippet keeps the other projects and the file's other keys, and leaves the file 0600.
    for name, following in (("start", "send"), ("send", "status")):
        branch = helper[helper.index(f"\n  {name})"):helper.index(f"\n  {following})")]
        assert "launch " in branch and "record_trust" not in branch and "claude --bg" not in branch, name
    launch = helper[helper.index("\nlaunch() {"):helper.index("\n}\n", helper.index("\nlaunch() {"))]
    # the trust under the lock too: two launches at once would race on the account file's one temporary name (#643)
    assert (launch.index("take_lock") < launch.index("record_trust \"$dir\"") < launch.index("gate ")
            < launch.index("claude --bg")), "the trust and the gate under the lock first"
    # a background session never inherits the lock (it would hold it for its whole life)
    assert launch.count("exec claude --bg") == 2 and launch.count("</dev/null\" 9>&-") == 2, launch
    # every call made as the worker while the lock is held has a time limit, and no worker process gets fd 9
    # (review 1, item 6); the re-exec forwards every launch variable (item 7)
    assert 'as_worker() { "${in_slice[@]}" sudo -n -u "$WORKER" -H bash -lc "$1" 9>&-; }' in helper
    assert 'as_worker_t() { timeout -k 5 "$1" "${in_slice[@]}" sudo -n -u "$WORKER" -H bash -lc "$2" 9>&-; }' in helper
    for function in ("record_trust() {", "agents_json() {", "stop_short() {", "last_change() {"):
        body = helper[helper.index(function):helper.index("\n}\n", helper.index(function))]
        assert "as_worker_t " in body and "as_worker " not in body.replace("as_worker_t ", ""), function
    assert launch.count("as_worker_t 120 ") == 2 and "as_worker " not in launch, launch
    assert "did not return within 120 s and was stopped" in launch, "a time limit that fires is said in one line"
    reexec = helper[helper.index("  exec sudo -n -u"):helper.index("\nfi\n", helper.index("  exec sudo -n -u"))]
    for variable in ("LOCK", "LOCK_WAIT", "LAUNCH_WAIT", "MAX_LIVE", "IDLE_GRACE_MINUTES", "STALL_MINUTES"):
        assert f'AGENT_WORKER_{variable}="${{AGENT_WORKER_{variable}:-}}"' in reexec, variable
    function = helper[helper.index("record_trust() {"):]
    snippet = function[function.index("<<'PY'\n") + 6:function.index("\nPY\"")]
    with tempfile.TemporaryDirectory() as home:
        account = Path(home) / ".claude.json"
        account.write_text(json.dumps({"kept": 1, "projects": {"/srv/other": {"hasTrustDialogAccepted": True, "x": 2},
                                                               "/srv/clone": {"hasTrustDialogAccepted": False, "y": 3}}}))
        for clone in ("/srv/clone", "/srv/new"):
            subprocess.run([sys.executable, "-I", "-", clone], input=snippet, text=True, check=True, env={"HOME": home})
        after = json.loads(account.read_text())
        assert after == {"kept": 1, "projects": {"/srv/other": {"hasTrustDialogAccepted": True, "x": 2},
                                                 "/srv/clone": {"hasTrustDialogAccepted": True, "y": 3},
                                                 "/srv/new": {"hasTrustDialogAccepted": True}}}, after
        assert account.stat().st_mode & 0o777 == 0o600 and not list(Path(home).glob("*.tmp"))
    assert 'sudo -n -u "$WORKER" -H bash -lc' in helper
    assert "remote remove origin" in helper and "--no-hardlinks" in helper
    for path in (".ssh/id_ed25519", ".git-credentials", ".kube/config", ".phase", ".infisical",
                 ".claude/.credentials.json", '"$REPO/$p"', "terraform.tfstate"):
        assert path in helper, path
    for check in ("docker.sock", "sudo -n true", "/proc/", "/run/user/", "BatchMode=yes"):
        assert check in helper, check
    assert "--dangerously-skip-permissions" not in helper and "bypassPermissions" not in helper

    # The lead's git in a worker clone: every call overrides what the clone's config could make it run, and `configs`
    # (also part of the probe) reports a clone whose config sets an executable option at all.
    lead_git = re.compile(r"(?:^|[\s(;|&$])git (?!config --no-includes --file)")
    for line in helper.splitlines():
        code = line.split("#", 1)[0]
        worker_side = code.lstrip().startswith(("if as_worker", "as_worker", "deny "))  # runs as the worker
        assert worker_side or not lead_git.search(code) or "lead_git()" in code or "worker_git()" in code, \
            f"a bare git call: {line.strip()}"
    # No lead-side git call names a clone after it is shared: fetch goes through the worker's bundle.
    fetch = helper[helper.index("  fetch)"):helper.index("  stop|remove)")]
    assert 'lead_git -c transfer.fsckObjects=true -C "$repo" fetch --quiet "$bundle"' in fetch and "lead_git -C \"$clone\"" not in fetch
    assert "lead_git -C \"$ROOT" not in helper and 'worker_git -C "$clone" bundle create --quiet - "$@"' in fetch
    assert 'bundle_from_worker "$branch" --not "$base_sha"' in fetch
    with tempfile.TemporaryDirectory() as tmp:
        env = {**os.environ, "AGENT_WORKER_ROOT": tmp, "AGENT_WORKER_REEXEC": "1", "GIT_CONFIG_NOSYSTEM": "1"}
        for name in ("clean", "hooked"):
            subprocess.run(["git", "init", "-q", f"{tmp}/{name}"], check=True, env=env)
        configs = lambda: subprocess.run([str(ROOT / "scripts/agent-worker.sh"), "configs"], env=env,  # noqa: E731
                                         capture_output=True, text=True)
        assert configs().returncode == 0
        for key, value in (("core.fsmonitor", "touch /tmp/owned"), ("core.hooksPath", "/tmp"), ("core.pager", "sh"),
                           ("filter.x.clean", "sh"), ("diff.x.command", "sh"), ("credential.helper", "!sh"),
                           # A name that does not exist: a shared /tmp/x would be read by git config itself.
                           ("include.path", f"{tmp}/no-such-include"), ("includeIf.gitdir:/.path", f"{tmp}/no-such-include"),
                           ("uploadpack.packObjectsHook", "sh"), ("core.sshCommand", "sh")):
            subprocess.run(["git", "-C", f"{tmp}/hooked", "config", key, value], check=True, env=env)
            result = configs()
            assert result.returncode != 0 and "hooked/.git/config sets an executable option" in result.stdout, (key, result)
            assert "clean/" not in result.stdout
            subprocess.run(["git", "-C", f"{tmp}/hooked", "config", "--unset", key], check=True, env=env)
        assert configs().returncode == 0
        # A config that does not parse, and a .git that is a file (it can point anywhere), fail the report too.
        (Path(tmp) / "hooked/.git/config").write_text((Path(tmp) / "hooked/.git/config").read_text() + "[broken\n")
        result = configs()
        assert result.returncode != 0 and "hooked/.git/config does not parse" in result.stdout, result
        subprocess.run(["rm", "-rf", f"{tmp}/hooked"], check=True)
        os.makedirs(f"{tmp}/gitfile")
        Path(f"{tmp}/gitfile/.git").write_text("gitdir: /home/someone/else/.git\n")
        result = configs()
        assert result.returncode != 0 and "gitfile/.git is not a directory" in result.stdout, result
        subprocess.run(["rm", "-rf", f"{tmp}/gitfile"], check=True)
        assert configs().returncode == 0

    check_reexec_environment()
    check_fetch()
    check_project_agent()
    check_repository_workers()
    check_organization_directories()
    check_role_check_mode()
    check_budget()
    check_budget_proofs()
    check_slice()
    check_probe_cgroups()

    # Make: configure is approval-gated; the probe is a separate target.
    make = (ROOT / "Makefile").read_text()
    assert 'test "$(AGENT_WORKER_CONFIGURE_APPROVED)" = yes' in make
    assert "agent-worker-probe:\n\tscripts/agent-worker.sh probe" in make
    print("agent-worker: ok")


if __name__ == "__main__":
    main()
