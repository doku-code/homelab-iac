#!/usr/bin/env python3
"""Offline checks of the disposable-VM workflow (TASK-058, package C): the plan policy guard against fixtures, the
up/down orchestration against a fake Proxmox, fake doku-netbox, fake tofu and fake SSH, ownership refusals, exit
codes, the lock, the JSON result, the Make guards, and that no secret reaches a command line or an output.
Nothing is contacted."""
import contextlib
import fcntl
import importlib.util
import io
import json
import os
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests/fixtures/disposable-vm"
SCRIPT = ROOT / "scripts/disposable-vm.py"
spec = importlib.util.spec_from_file_location("disposable_vm", SCRIPT)
dv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dv)

LEASE = json.loads((FIXTURES / "lease.json").read_text())
# Placeholder values standing in for what doku-secrets would inject; none may appear on a command line or an output.
PLACEHOLDERS = {"PROXMOX_VE_API_TOKEN": "tofu@pve!disp=PLACEHOLDER-VALUE-pve-0000", "NETBOX_TOKEN": "PLACEHOLDER-VALUE-netbox-1111",
                "NETBOX_READ_TOKEN": "PLACEHOLDER-VALUE-netbox-2222", "NETBOX_SYNC_TOKEN": "PLACEHOLDER-VALUE-netbox-3333"}


def fixture(name):
    return json.loads((FIXTURES / name).read_text())


# ── Plan guard ──────────────────────────────────────────────────────────────────────────────────────────────────


def test_plan_guard():
    assert dv.plan_violations(fixture("accept-create.json"), LEASE, "create") == []
    assert dv.plan_violations(fixture("accept-delete.json"), LEASE, "delete") == []
    assert dv.plan_violations(fixture("accept-create.json"), LEASE, "delete"), "a create is not a delete"
    assert dv.plan_violations(fixture("accept-delete.json"), LEASE, "create"), "a delete is not a create"
    expected = {"reject-update.json": "only", "reject-replace.json": "only", "reject-extra-resource.json": "other than the VM",
                "reject-wrong-node.json": "node_name", "reject-two-vms.json": "exactly one", "reject-wrong-vmid.json": "vm_id",
                "reject-wrong-address.json": "address", "reject-wrong-lease.json": "lease id", "reject-no-tag.json": "tag",
                "reject-empty.json": "exactly one", "reject-data-write.json": "data source"}
    assert set(expected) == {p.name for p in FIXTURES.glob("reject-*.json")}
    for name, reason in expected.items():
        for action in ("create", "delete"):
            problems = dv.plan_violations(fixture(name), LEASE, action)
            assert problems, f"{name} accepted for {action}"
            if action == "create":
                assert any(reason in p for p in problems), (name, problems)
    # The lease decides: the same plan for another lease is refused.
    other = {**LEASE, "name": "lab-disp-03", "vmid": 903, "address": "192.168.0.243"}
    assert dv.plan_violations(fixture("accept-create.json"), other, "create")
    # A bare address in the lease and a CIDR in the plan are the same host.
    assert dv.plan_violations(fixture("accept-create.json"), {**LEASE, "address": "192.168.0.242"}, "create") == []


def test_lease_validation():
    dv.check_lease(LEASE)
    for bad in ({**LEASE, "name": "lab-disp-05"}, {**LEASE, "vmid": 903}, {**LEASE, "address": "192.168.0.50/24"},
                {**LEASE, "lease_id": "x"}, {k: v for k, v in LEASE.items() if k != "lease_id"}, {**LEASE, "name": "k3s-server-01"}):
        try:
            dv.check_lease(bad)
        except dv.Failure as failure:
            assert failure.code == dv.EXIT_GUARD
        else:
            raise AssertionError(f"lease accepted: {bad}")
    assert dv.SLOTS == {"lab-disp-01": (901, "192.168.0.241"), "lab-disp-02": (902, "192.168.0.242"),
                        "lab-disp-03": (903, "192.168.0.243"), "lab-disp-04": (904, "192.168.0.244")}


# ── Fake world ──────────────────────────────────────────────────────────────────────────────────────────────────


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class FakeProxmox:
    def __init__(self):
        self.online = True
        self.free = 8 * 1024 ** 3
        self.images = ["local:import/debian-13-genericcloud-amd64-20261116-2664.qcow2", "local:import/haos_ova-18.4.qcow2"]
        self.vm = {}  # vmid -> {"node", "config", "status"}
        self.other_vmids = [100, 201]
        self.volumes = []

    def nodes(self):
        return [{"node": "pve-lab", "status": "online" if self.online else "offline"}, {"node": "pve-core", "status": "online"}]

    def node_status(self, node):
        return {"memory": {"free": self.free, "total": 32 * 1024 ** 3}}

    def vms(self):
        return [{"vmid": v, "node": "pve-core"} for v in self.other_vmids] + [{"vmid": k, "node": v["node"]} for k, v in self.vm.items()]

    def vm_config(self, node, vmid):
        return self.vm[vmid]["config"]

    def vm_status(self, node, vmid):
        return {"status": self.vm[vmid]["status"]}

    def agent_interfaces(self, node, vmid):
        return [{"name": "lo", "ip-addresses": [{"ip-address": "127.0.0.1"}]},
                {"name": "eth0", "ip-addresses": [{"ip-address": dv.SLOTS[self.vm[vmid]["config"]["name"]][1]}]}]

    def storages(self, node):
        return [{"storage": "local", "content": "import,iso", "active": 1}, {"storage": "local-lvm", "content": "images,rootdir", "active": 1}]

    def storage_content(self, node, storage, content=None):
        if storage == "local":
            return [{"volid": v} for v in self.images]
        return [{"volid": v} for v in self.volumes]


class FakeMetrics:
    def __init__(self):
        self.series = set()

    def query(self, expression):
        name = expression.split('instance="')[1].split('"')[0]
        return [{"metric": {"instance": name}, "value": [0, "0.1"]}] if name in self.series else []


class World:
    """doku-netbox, tofu, ssh and Ansible as one consistent fake; records every command line and its added environment."""

    def __init__(self, base):
        self.base = base
        self.proxmox = FakeProxmox()
        self.metrics = FakeMetrics()
        self.clock = Clock()
        self.calls = []
        self.leases = {}  # name -> lease held in NetBox
        self.acquire_code = 0
        self.lease = dict(LEASE)
        self.up_plan = fixture("accept-create.json")
        self.down_plan = fixture("accept-delete.json")
        self.allocation_hook = None
        self.metrics_appear = True
        self.state = []
        self.ansible_code = 0
        self.key = base / "id_ed25519.pub"
        self.key.write_text("ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIFixtureFixtureFixtureFixtureFixtureFixture fixture@offline\n")

    def deps(self):
        return dv.Deps(self, self.proxmox, self.metrics, self.base / "state", self.base / "known_hosts", doku_netbox="doku-netbox",
                       tofu="tofu", ansible="ansible-playbook", sleep=self.clock.sleep, clock=self.clock)

    def commands(self, program):
        return [argv for argv, _ in self.calls if argv[0] == program]

    def run(self, argv, env=None, capture=False):
        argv = [str(a) for a in argv]
        self.calls.append((argv, dict(env or {})))
        program = argv[0]
        if program == "doku-netbox":
            return self.netbox(argv[1:])
        if program == "tofu":
            return self.tofu(argv[2:], env)
        if program == "bash" and argv[1].endswith("pin-guest-hostkey.sh"):
            return 0, ""
        if program == "ansible-playbook":
            if self.ansible_code == 0 and self.metrics_appear:
                self.metrics.series.add(self.lease["name"])
            return self.ansible_code, ""
        if program == "ssh":
            command = argv[-1]
            if command == "hostname":
                return 0, self.lease["name"] + "\n"
            if "cloud-init" in command:
                return 0, "status: done\n"
            if command.startswith("systemctl is-active"):
                return 0, "active\n" * len(dv.SERVICES)
        if program == "ssh-keygen":
            return 0, ""
        raise AssertionError(f"unexpected command {argv}")

    def netbox(self, args):
        if args[:2] == ["lease", "acquire"]:
            if self.acquire_code:
                return self.acquire_code, ""
            self.leases[self.lease["name"]] = {**self.lease, "status": "active"}
            return 0, json.dumps(self.lease)
        if args[:2] == ["lease", "release"]:
            name, lease_id = args[2], args[args.index("--lease-id") + 1]
            assert self.leases.get(name, {}).get("lease_id") == lease_id
            del self.leases[name]
            return 0, ""
        if args[:2] == ["lease", "list"]:
            return 0, json.dumps(list(self.leases.values()))
        if args[0] == "allocation-check":
            assert args[1] == "--plan-json" and Path(args[2]).is_file()
            if self.allocation_hook:
                self.allocation_hook()
            return 0, ""
        raise AssertionError(args)

    def tofu(self, args, env):
        assert env["TF_DATA_DIR"].startswith(str(self.base / "state" / self.lease["name"]))
        verb = args[0]
        if verb == "init":
            assert args[-1] == f"-backend-config=path={self.base / 'state' / self.lease['name'] / 'terraform.tfstate'}"
            return 0, ""
        if verb == "plan":
            out = Path(next(a for a in args if a.startswith("-out="))[5:])
            out.write_text(("destroy" if "-destroy" in args else "create") + " plan bytes")
            return 0, ""
        if verb == "show":
            return 0, json.dumps(self.down_plan if args[-1].endswith("down.tfplan") else self.up_plan)
        if verb == "apply":
            vmid = self.lease["vmid"]
            if args[-1].endswith("up.tfplan"):
                after = self.up_plan["resource_changes"][0]["change"]["after"]
                self.proxmox.vm[vmid] = {"node": "pve-lab", "status": "running", "config": {
                    "name": self.lease["name"], "tags": "disposable;terraform", "description": after["description"]}}
                self.proxmox.volumes.append(f"local-lvm:vm-{vmid}-disk-0")
                self.state = ["module.vm.proxmox_virtual_environment_vm.this"]
            else:
                self.proxmox.vm.pop(vmid, None)
                self.proxmox.volumes = [v for v in self.proxmox.volumes if f"vm-{vmid}-" not in v]
                self.metrics.series.discard(self.lease["name"])
                self.state = []
            return 0, ""
        if verb == "output":
            ip = dv.host(self.lease["address"])
            return 0, json.dumps({"all": {"children": {"disposable": {"hosts": {self.lease["name"]: {
                "ansible_host": ip, "ansible_user": "debian", "proxmox_node": "pve-lab", "vm_id": self.lease["vmid"]}}}}}})
        if verb == "state":
            return 0, "\n".join(self.state) + ("\n" if self.state else "")
        raise AssertionError(args)


@contextlib.contextmanager
def world():
    with tempfile.TemporaryDirectory() as tmp:
        yield World(Path(tmp))


def run(w, *argv):
    """main() against the fake world with placeholder secrets in the environment; returns (exit code, JSON result)."""
    out, err = io.StringIO(), io.StringIO()
    args = ["--state-dir", str(w.base / "state"), "--known-hosts", str(w.base / "known_hosts"), "--lock-timeout", "0", *argv]
    if argv[0] == "up":
        args += ["--ssh-public-key-file", str(w.key)]
    saved = {k: os.environ.get(k) for k in PLACEHOLDERS}
    os.environ.update(PLACEHOLDERS)
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = dv.main(args, deps=w.deps())
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    for value in PLACEHOLDERS.values():
        assert value not in out.getvalue() and value not in err.getvalue(), "a secret reached an output"
    result = json.loads(out.getvalue())  # stdout is exactly one JSON document
    assert result["exit_code"] == code and result["status"] == ("ok" if code == 0 else "failed")
    return code, result


def assert_no_secret_on_command_lines(w):
    assert w.calls
    for argv, env in w.calls:
        text = " ".join(argv) + " " + " ".join(f"{k}={v}" for k, v in env.items())
        assert "PLACEHOLDER-VALUE" not in text, f"a secret on the command line of {argv[0]}"


def lease_dir(w, name="lab-disp-02"):
    return w.base / "state" / name


# ── Up and down ─────────────────────────────────────────────────────────────────────────────────────────────────


def test_up_and_down():
    with world() as w:
        code, result = run(w, "up", "--owner", "fixture-owner", "--size", "small", "--ttl", "24h")
        assert code == 0, result
        assert {"name", "vmid", "node", "address", "lease", "owner", "expires", "plan_sha256", "checks", "status", "exit_code"} <= set(result)
        assert (result["name"], result["vmid"], result["node"], result["lease"]) == ("lab-disp-02", 902, "pve-lab", LEASE["lease_id"])
        assert len(result["plan_sha256"]) == 64
        assert set(result["checks"]["verification"]) == {"vm_running", "guest_agent_address", "ssh_hostname", "cloud_init_done",
                                                         "services_active", "metrics_node_load1", "netbox_active"}
        assert all(result["checks"]["verification"].values())
        d = lease_dir(w)
        assert stat.S_IMODE(d.stat().st_mode) == 0o700
        for f in ("lease.json", "disposable.tfvars.json", "up.plan.json", "up.sha256", "inventory.json"):
            assert stat.S_IMODE((d / f).stat().st_mode) == 0o600, f
        assert (d / "up.sha256").read_text().split()[0] == result["plan_sha256"]
        tfvars = json.loads((d / "disposable.tfvars.json").read_text())
        assert set(tfvars) == {"name", "vmid", "address", "node", "size", "lease_id", "image_id", "ssh_public_key"}
        assert tfvars["node"] == "pve-lab" and tfvars["image_id"].startswith("local:import/debian-13-genericcloud-amd64")
        tofu = w.commands("tofu")
        assert [a[2] for a in tofu] == ["init", "plan", "show", "apply", "output"]
        assert tofu[3][3:] == ["-input=false", str(d / "up.tfplan")], "apply exactly the guarded plan file"
        order = [" ".join(a[:2]) for a, _ in w.calls]
        assert order.index("doku-netbox lease") < order.index(f"tofu -chdir={dv.STACK}") < order.index("doku-netbox allocation-check")
        assert order.index("doku-netbox allocation-check") < [i for i, (a, _) in enumerate(w.calls) if a[:1] == ["tofu"] and a[2] == "apply"][0]
        ansible = w.commands("ansible-playbook")[0]
        assert ansible[ansible.index("-i") + 1] == str(d / "inventory.json") and ansible[3].endswith("configure-disposable-vm.yml")
        assert next(e for a, e in w.calls if a[0] == "ansible-playbook")["ANSIBLE_HOST_KEY_CHECKING"] == "True"
        assert w.commands("bash")[0][2:] == ["192.168.0.16", "902", "192.168.0.242"]
        ssh = w.commands("ssh")[0]
        assert "StrictHostKeyChecking=yes" in ssh and ssh[-2] == "debian@192.168.0.242"
        assert w.leases["lab-disp-02"]["status"] == "active"

        code, listing = run(w, "list")
        assert code == 0 and listing["leases"][0]["name"] == "lab-disp-02" and listing["local"][0]["lease_id"] == LEASE["lease_id"]

        code, result = run(w, "down", "--name", "lab-disp-02", "--owner", "fixture-owner")
        assert code == 0, result
        assert {"name", "vmid", "node", "lease", "plan_sha256", "checks", "archived", "status", "exit_code"} <= set(result)
        assert set(result["checks"]) == {"known_hosts_cleaned", "state_empty", "vmid_absent", "volumes_absent", "slot_reserved", "series_stale"}
        assert all(result["checks"].values())
        down = [a for a in w.commands("tofu") if a[2] in ("plan", "apply")][-2:]
        assert "-destroy" in down[0] and down[1][-1].endswith("down.tfplan")
        assert w.commands("ssh-keygen")[0][:3] == ["ssh-keygen", "-R", "192.168.0.242"]
        assert "lab-disp-02" not in w.leases and 902 not in w.proxmox.vm
        assert not d.exists() and (Path(result["archived"]) / "lease.json").is_file()
        assert w.clock.now >= 1000 + 2 * dv.SCRAPE_INTERVAL, "two scrape intervals before the staleness check"
        assert_no_secret_on_command_lines(w)


def test_up_refusals_and_failures():
    # Preflight refusals: nothing claimed, nothing planned.
    for setup, code in ((lambda w: setattr(w.proxmox, "online", False), 2), (lambda w: setattr(w.proxmox, "free", 1024 ** 3), 2),
                        (lambda w: setattr(w.proxmox, "images", []), 2),
                        (lambda w: w.proxmox.other_vmids.extend([901, 902, 903, 904]), 3)):
        with world() as w:
            setup(w)
            got, result = run(w, "up", "--owner", "fixture-owner")
            assert got == code, result
            assert not w.commands("doku-netbox") and not w.commands("tofu")

    # Input refusals.
    with world() as w:
        for args in (["--owner", "bad owner"], ["--owner", "x", "--ttl", "forever"], ["--owner", "x", "--image-id", "local:import/other.qcow2"]):
            assert run(w, "up", *args)[0] == 2
        w.key.write_text("not a key\n")
        assert run(w, "up", "--owner", "x")[0] == 2
        assert not w.calls

    # Lease conflict from doku-netbox: exit 3, nothing planned.
    with world() as w:
        w.acquire_code = 3
        assert run(w, "up", "--owner", "fixture-owner")[0] == 3 and not w.commands("tofu")

    # The slot's VMID appeared between preflight and lease: conflict, the lease goes back.
    with world() as w:
        real = w.netbox

        def racing(args):
            if args[:2] == ["lease", "acquire"]:
                w.proxmox.other_vmids.append(902)
            return real(args)
        w.netbox = racing
        code, result = run(w, "up", "--owner", "fixture-owner")
        assert code == 3 and "lab-disp-02" not in w.leases and result["teardown"]["released"] and not w.commands("tofu")

    # A lease that does not match its slot: guard, released.
    with world() as w:
        w.lease = {**LEASE, "vmid": 950}
        assert run(w, "up", "--owner", "fixture-owner")[0] == 2 and not w.leases and not w.commands("tofu")

    # An unarchived directory of the same slot: conflict, the new lease goes back, the old directory stays.
    with world() as w:
        lease_dir(w).mkdir(parents=True)
        (lease_dir(w) / "lease.json").write_text(json.dumps({**LEASE, "lease_id": "older-lease-0000"}))
        assert run(w, "up", "--owner", "fixture-owner")[0] == 3 and not w.leases and (lease_dir(w) / "lease.json").is_file()

    # Every reject fixture stops the run before apply, releases the lease and archives the lease directory.
    for name in sorted(p.name for p in FIXTURES.glob("reject-*.json")):
        with world() as w:
            w.up_plan = fixture(name)
            code, result = run(w, "up", "--owner", "fixture-owner")
            assert code == 2 and "plan refused" in result["error"], (name, result)
            assert "apply" not in [a[2] for a in w.commands("tofu")], name
            assert not any(a[1] == "allocation-check" for a in w.commands("doku-netbox")), name
            assert not w.leases and not lease_dir(w).exists() and result["teardown"]["status"] == "ok"

    # The plan file changes after the guard: not applied.
    with world() as w:
        w.allocation_hook = lambda: (lease_dir(w) / "up.tfplan").write_text("swapped")
        code, result = run(w, "up", "--owner", "fixture-owner")
        assert code == 2 and "changed after the guard" in result["error"]
        assert "apply" not in [a[2] for a in w.commands("tofu")] and not w.leases

    # Verification fails (no metrics within 3 minutes): exit 4, torn down through the guarded destroy.
    with world() as w:
        w.metrics_appear = False
        code, result = run(w, "up", "--owner", "fixture-owner")
        assert code == 4 and "metrics_node_load1" in result["error"], result
        assert result["teardown"]["status"] == "ok" and 902 not in w.proxmox.vm and not w.leases
        assert [a[-1].rsplit("/", 1)[-1] for a in w.commands("tofu") if a[2] == "apply"] == ["up.tfplan", "down.tfplan"]
        assert w.clock.now - 1000 >= dv.METRICS_WAIT

    # --keep-on-failure keeps the VM, the lease and the directory.
    with world() as w:
        w.metrics_appear = False
        code, result = run(w, "up", "--owner", "fixture-owner", "--keep-on-failure")
        assert code == 4 and result["teardown"]["status"] == "kept"
        assert 902 in w.proxmox.vm and "lab-disp-02" in w.leases and lease_dir(w).is_dir()
        assert [a[2] for a in w.commands("tofu")].count("apply") == 1

    # Configuration fails: exit 1, torn down.
    with world() as w:
        w.ansible_code = 2
        code, result = run(w, "up", "--owner", "fixture-owner")
        assert code == 1 and result["teardown"]["status"] == "ok" and 902 not in w.proxmox.vm
        assert_no_secret_on_command_lines(w)


# ── Down: ownership guards ──────────────────────────────────────────────────────────────────────────────────────


@contextlib.contextmanager
def provisioned():
    with world() as w:
        assert run(w, "up", "--owner", "fixture-owner")[0] == 0
        w.calls.clear()
        yield w


def refused(w, *args):
    code, result = run(w, "down", *(args or ("--name", "lab-disp-02")))
    assert code == 2, result
    assert not [a for a in w.commands("tofu") if a[2] in ("plan", "apply")], "refused before any plan"
    assert not [a for a in w.commands("doku-netbox") if a[1] == "release"], "refused before any release"
    return result


def test_down_refusals():
    with world() as w:
        for name in ("lab-disp-05", "lab-disp-1", "k3s-server-01", "../lab-disp-02", ""):
            refused(w, "--name", name)
        refused(w)  # no lease file
        assert not lease_dir(w).exists(), "a refusal creates nothing"

    cases = {
        "description without the lease id": lambda w: w.proxmox.vm[902]["config"].update(description="someone else's VM"),
        "no disposable tag": lambda w: w.proxmox.vm[902]["config"].update(tags="terraform"),
        "other node": lambda w: w.proxmox.vm[902].update(node="pve-core"),
        "other name": lambda w: w.proxmox.vm[902]["config"].update(name="lab-disp-03"),
        "lease file with a foreign VMID": lambda w: (lease_dir(w) / "lease.json").write_text(json.dumps({**LEASE, "vmid": 120})),
        "lease file of another slot": lambda w: (lease_dir(w) / "lease.json").write_text(
            json.dumps({**LEASE, "name": "lab-disp-03", "vmid": 903, "address": "192.168.0.243"})),
    }
    for label, damage in cases.items():
        with provisioned() as w:
            damage(w)
            refused(w)
            assert 902 in w.proxmox.vm and "lab-disp-02" in w.leases, label

    with provisioned() as w:
        refused(w, "--name", "lab-disp-02", "--owner", "someone-else")
        # The destroy plan must delete exactly that VM.
        for name in ("reject-two-vms.json", "accept-create.json", "reject-extra-resource.json", "reject-replace.json"):
            w.down_plan = fixture(name)
            w.calls.clear()
            code, result = run(w, "down", "--name", "lab-disp-02")
            assert code == 2 and "plan refused" in result["error"], (name, result)
            assert "apply" not in [a[2] for a in w.commands("tofu")] and 902 in w.proxmox.vm and "lab-disp-02" in w.leases
        w.down_plan = fixture("accept-delete.json")
        # VM gone while the state still holds it: refused, resolved by hand.
        saved = w.proxmox.vm.pop(902)
        assert run(w, "down", "--name", "lab-disp-02")[0] == 2 and "lab-disp-02" in w.leases
        w.proxmox.vm[902] = saved
        # A volume left behind fails the teardown verification (exit 4); the lease directory is kept.
        real = w.tofu

        def leaky(args, env):
            code, out = real(args, env)
            if args[0] == "apply":
                w.proxmox.volumes.append("local-lvm:vm-902-cloudinit")
            return code, out
        w.tofu = leaky
        code, result = run(w, "down", "--name", "lab-disp-02")
        assert code == 4 and "volumes_absent" in result["error"] and lease_dir(w).is_dir()


# ── Lock ────────────────────────────────────────────────────────────────────────────────────────────────────────


def test_lock():
    with world() as w:
        (w.base / "state").mkdir()
        with open(w.base / "state/.lock", "a") as held:
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
            code, result = run(w, "up", "--owner", "fixture-owner")
            assert code == 3 and "locked" in result["error"] and not w.commands("doku-netbox")
        assert run(w, "up", "--owner", "fixture-owner")[0] == 0
        with open(lease_dir(w) / ".lock", "a") as held:
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
            w.calls.clear()
            assert run(w, "down", "--name", "lab-disp-02")[0] == 3 and not w.commands("tofu")
        assert run(w, "down", "--name", "lab-disp-02")[0] == 0
    # Another process holding the lock blocks the claim too: an flock, not an in-process convention.
    with world() as w:
        (w.base / "state").mkdir()
        holder = subprocess.Popen([sys.executable, "-c", "import fcntl, sys, time; f = open(sys.argv[1], 'a'); "
                                   "fcntl.flock(f, fcntl.LOCK_EX); print('held', flush=True); time.sleep(30)",
                                   str(w.base / "state/.lock")], stdout=subprocess.PIPE, text=True)
        try:
            assert holder.stdout.readline().strip() == "held"
            assert run(w, "up", "--owner", "fixture-owner")[0] == 3 and not w.commands("doku-netbox")
        finally:
            holder.kill()
            holder.wait()


# ── Real clients: token handling, read-only ─────────────────────────────────────────────────────────────────────


def test_proxmox_client():
    saved = os.environ.pop("PROXMOX_VE_API_TOKEN", None)
    try:
        try:
            dv.Proxmox("https://192.0.2.1:8006/")
        except dv.Failure as failure:
            assert failure.code == 2 and "doku-secrets" in str(failure)
        else:
            raise AssertionError("Proxmox client without a token")
        os.environ["PROXMOX_VE_API_TOKEN"] = PLACEHOLDERS["PROXMOX_VE_API_TOKEN"]
        client = dv.Proxmox("https://192.0.2.1:8006/")
        assert client.context.verify_mode.name == "CERT_REQUIRED" and client.context.check_hostname
    finally:
        os.environ.pop("PROXMOX_VE_API_TOKEN", None)
        if saved is not None:
            os.environ["PROXMOX_VE_API_TOKEN"] = saved
    source = SCRIPT.read_text()
    assert source.count("urllib.request.Request(") == 1 and 'method="GET"' in source, "the Proxmox client only reads"
    assert "secrets.py" not in source, "never call scripts/secrets.py"
    assert "print(os.environ" not in source and "--token" not in source
    # Without deps, a missing token is a guard refusal with JSON, before anything runs.
    out = subprocess.run([sys.executable, str(SCRIPT), "--state-dir", "/nonexistent", "list"], capture_output=True, text=True,
                         env={"PATH": "/usr/bin:/bin"})
    assert out.returncode == 2 and json.loads(out.stdout)["exit_code"] == 2


# ── Make guards, playbook, CI ───────────────────────────────────────────────────────────────────────────────────


def test_make_guards():
    with tempfile.TemporaryDirectory() as tmp:
        log = Path(tmp) / "calls.log"
        fake = Path(tmp) / "doku-secrets"
        fake.write_text(f'#!/bin/sh\necho "$*" >> "{log}"\n')
        fake.chmod(0o755)

        def make(*args):
            result = subprocess.run(["make", "--no-print-directory", "-s", *args, f"DOKU_SECRETS={fake}"], cwd=ROOT,
                                    capture_output=True, text=True, env={"PATH": "/usr/bin:/bin", "HOME": tmp})
            calls = log.read_text() if log.exists() else ""
            log.unlink(missing_ok=True)
            return result, calls.strip()

        script = ".venv/bin/python scripts/disposable-vm.py"
        result, calls = make("disposable-vm-up", "DISPOSABLE_OWNER=alice")
        assert result.returncode != 0 and "DISPOSABLE_VM_APPROVED=yes" in result.stderr and not calls
        result, calls = make("disposable-vm-up", "DISPOSABLE_VM_APPROVED=yes")
        assert result.returncode != 0 and "DISPOSABLE_OWNER" in result.stderr and not calls
        for bad in ("DISPOSABLE_OWNER=a b", "DISPOSABLE_OWNER=-x", "DISPOSABLE_SIZE=huge", "DISPOSABLE_TTL=1y"):
            result, calls = make("disposable-vm-up", "DISPOSABLE_VM_APPROVED=yes", "DISPOSABLE_OWNER=alice", bad)
            assert result.returncode != 0 and not calls, bad
        result, calls = make("disposable-vm-up", "DISPOSABLE_VM_APPROVED=yes", "DISPOSABLE_OWNER=alice")
        assert result.returncode == 0, result.stderr
        assert calls == f"run /pve-management /netbox -- {script} up --owner alice --size small --ttl 24h"
        _, calls = make("disposable-vm-up", "DISPOSABLE_VM_APPROVED=yes", "DISPOSABLE_OWNER=alice", "DISPOSABLE_SIZE=medium",
                        "DISPOSABLE_TTL=3d", "DISPOSABLE_KEEP_ON_FAILURE=yes")
        assert calls.endswith("up --owner alice --size medium --ttl 3d --keep-on-failure")

        result, calls = make("disposable-vm-down", "DISPOSABLE_NAME=lab-disp-01")
        assert result.returncode != 0 and "DISPOSABLE_VM_APPROVED=yes" in result.stderr and not calls
        for bad in ("DISPOSABLE_NAME=", "DISPOSABLE_NAME=lab-disp-05", "DISPOSABLE_NAME=k3s-server-01"):
            result, calls = make("disposable-vm-down", "DISPOSABLE_VM_APPROVED=yes", bad)
            assert result.returncode != 0 and "DISPOSABLE_NAME" in result.stderr and not calls, bad
        result, calls = make("disposable-vm-down", "DISPOSABLE_VM_APPROVED=yes", "DISPOSABLE_NAME=lab-disp-03")
        assert result.returncode == 0 and calls == f"run /pve-management /netbox -- {script} down --name lab-disp-03"
        _, calls = make("disposable-vm-down", "DISPOSABLE_VM_APPROVED=yes", "DISPOSABLE_NAME=lab-disp-03", "DISPOSABLE_OWNER=alice")
        assert calls.endswith("down --name lab-disp-03 --owner alice")

        result, calls = make("disposable-vm-list")
        assert result.returncode == 0 and calls == f"run /netbox -- {script} list"

    section = (ROOT / "Makefile").read_text().split("# Disposable Linux VM on pve-lab (TASK-058)")[1].split("\n# ─────")[1]
    assert "secrets.py" not in section and "$(TOFU)" not in section, "credentials through doku-secrets; OpenTofu only in the script"


def test_playbook_and_ci():
    (play,) = yaml.safe_load((ROOT / "ansible/playbooks/configure-disposable-vm.yml").read_text())
    assert play["hosts"] == "disposable" and play["roles"] == ["headless_baseline", "alloy_agent"]
    assert play["vars"]["alloy_agent_external_labels"] == {"lifecycle": "disposable"}
    assert play["vars"]["stage_a_hostname"] == "{{ inventory_hostname }}"
    assert "lab-disp-0[1-4]" in play["pre_tasks"][0]["ansible.builtin.assert"]["that"][0]
    assert "run: .venv/bin/python tests/disposable-vm.py" in (ROOT / ".forgejo/workflows/validate.yml").read_text()
    assert (ROOT / "terraform/stacks/disposable-vm/README.md").is_file()


def main():
    for test in (test_plan_guard, test_lease_validation, test_up_and_down, test_up_refusals_and_failures, test_down_refusals,
                 test_lock, test_proxmox_client, test_make_guards, test_playbook_and_ci):
        test()
        print(f"ok {test.__name__}")
    print("disposable-vm: all checks passed")


if __name__ == "__main__":
    main()
