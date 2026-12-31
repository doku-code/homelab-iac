#!/usr/bin/env python3
"""scripts/proxmox-install-validate.py offline (#1107 step 3): the live-discovery run against fakes of the disposable
workflow, the host, the guest and a simulated live system on the serial console (the package's tests/test_live.py).
Nothing is contacted; no credential."""
import contextlib
import hashlib
import importlib.util
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/doku_proxmox_bootstrap/tests"))
sys.path.append(str(ROOT / "tests/fixtures"))
import scratch  # noqa: E402

scratch.install()


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


pv = load("proxmox_install_validate", ROOT / "scripts/proxmox-install-validate.py")
fake_live = load("test_live", ROOT / "tools/doku_proxmox_bootstrap/tests/test_live.py")
dv = pv.dv
live = pv.live_route
SETTINGS = pv.bootstrap.load_settings(pv.SETTINGS)
PIN = SETTINGS["live"]["sha256"]
KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIFixtureFixtureFixtureFixtureFixtureFixture fixture@offline"
UP = {"name": "lab-disp-02", "vmid": 902, "address": "192.168.0.242", "lease": "5f0c1e2a-8d3b-4e7a-9c61-0000000000aa",
      "status": "ok"}


class Proxmox:
    def __init__(self):
        self.status = "running"

    def vm_status(self, node, vmid):
        assert (node, vmid) == ("pve-lab", 902)
        return {"status": self.status}


class Lock:
    def __init__(self, world):
        self.world = world

    def acquire(self, timeout):
        self.world.events.append("lock")
        return self

    def release(self):
        self.world.events.append("unlock")


class World:
    """The disposable workflow, the host and the guest as one fake, recording what each was asked."""

    def __init__(self, base, **system):
        self.base = base
        self.clock = fake_live.Clock()
        self.proxmox = Proxmox()
        self.d = dv.Deps(None, self.proxmox, None, base / "state", base / "known_hosts", sleep=self.clock.sleep, clock=self.clock)
        self.events, self.scripts, self.guest_calls = [], [], []
        self.up_code, self.down_code = 0, 0
        self.disk = ["a" * 64, "a" * 64]  # the old disk's SHA-256 before and after
        self.image_state, self.image_sha = "downloaded", PIN
        self.live_stops = True
        self.stick_differs = False
        self.system_args = system
        self.system = None
        self.prepared = {}

    # the disposable workflow
    def up(self, owner, size, ttl, image_id, key, keep, lock_timeout, machine):
        self.events.append(("up", owner, size, ttl, image_id, keep, machine))
        if self.up_code:
            return self.up_code, {"status": "failed", "error": "plan refused"}
        return 0, dict(UP)

    def down(self, name, owner, lock_timeout):
        self.events.append(("down", name, owner))
        return self.down_code, {"status": "ok" if not self.down_code else "failed", "checks": {"vmid_absent": True}}

    def slot_lock(self, name):
        assert name == "lab-disp-02"
        return Lock(self)

    def ownership(self, name, owner):
        self.events.append(("ownership", name, owner))

    # the host
    def script(self, name, *args, timeout=1800):
        assert name in pv.HOST_SCRIPTS
        self.scripts.append((name, *map(str, args)))
        if name == "sha256":
            assert self.proxmox.status == "stopped", "the old disk is read with the VM stopped"
            return self.disk[sum(1 for s in self.scripts if s[0] == "sha256") - 1] + "\n"
        if name == "image":
            return f"{self.image_state}\n{self.image_sha}\n"
        if name == "boot-image":
            assert self.proxmox.status == "stopped"
            self.proxmox.status = "running"
        return ""

    def console(self, vmid):
        assert vmid == 902 and self.proxmox.status == "running"
        self.system = fake_live.LiveSystem(self.clock, **self.system_args)
        world = self

        class Stream:
            def read(self, timeout):
                return world.system.read(timeout)

            def write(self, data):
                world.system.write(data)
                if world.system.stage == "off" and world.live_stops:
                    world.proxmox.status = "stopped"

            def close(self):
                world.events.append("console closed")
        return Stream()

    # the guest
    def root(self, ip, script, *args, data=b"", timeout=900):
        assert ip == "192.168.0.242"
        self.guest_calls.append((script, args))
        if script == live.OLD_DISK:
            self.prepared["old"] = args
            return 0, "old disk ready\n", ""
        if script == live.STICK:
            self.prepared["stick"] = (args, data)
            written = hashlib.sha256(data if not self.stick_differs else data + b"#").hexdigest()
            return 0, f"{written}  /mnt/collector.py\nstick ready\n", ""
        if script == "systemctl poweroff":
            self.proxmox.status = "stopped"
            return 255, "", "Connection closed"
        raise AssertionError(script)


@contextlib.contextmanager
def world(**system):
    base = Path(tempfile.mkdtemp(prefix="pv-test-"))
    try:
        (base / "id_ed25519.pub").write_text(KEY + "\n")
        yield World(base, **system)
    finally:
        shutil.rmtree(base)


def run(w, *extra, keep=False):
    discovery = pv.LiveDiscovery(w, w, w, SETTINGS, b"# collector.py\n", w.base / "out", "fixture-owner", "24h", KEY,
                                 extra=" ".join(extra), keep_on_failure=keep, settle=45)
    with contextlib.redirect_stderr(io.StringIO()):
        return discovery.run()


def test_the_run():
    with world() as w:
        code, result = run(w)
        assert code == 0, result
        assert result["status"] == "ok" and not [k for k, v in result["checks"].items() if not v["ok"]]
        assert w.events[0] == ("up", "fixture-owner", "medium", "24h", None, False, "live-discovery")
        assert [s[0] for s in w.scripts] == ["sha256", "image", "boot-image", "sha256", "detach", "free"], w.scripts
        assert w.scripts[0] == ("sha256", "902", "scsi1")
        assert w.scripts[1] == ("image", "pve-lab", "media", "debian-live-13.8.0-amd64-standard.iso", SETTINGS["live"]["url"], PIN)
        assert w.scripts[2] == ("boot-image", "902", "media:iso/debian-live-13.8.0-amd64-standard.iso")
        assert w.scripts[-1] == ("free", "media", "debian-live-13.8.0-amd64-standard.iso")
        # The guest prepared exactly the two extra disks, by their identity, and the stick carries the collector.
        assert w.prepared["old"] == ("/dev/disk/by-id/scsi-0QEMU_QEMU_HARDDISK_drive-scsi1", 8 * 1024 ** 3)
        assert w.prepared["stick"] == (("/dev/disk/by-id/scsi-0QEMU_QEMU_HARDDISK_drive-scsi2", 1024 ** 3), b"# collector.py\n")
        # The order: the lease's ownership is checked before the host writes to the VM, the slot lock is held
        # throughout, released before the guarded destroy.
        names = [e if isinstance(e, str) else e[0] for e in w.events]
        assert names == ["up", "lock", "ownership", "console closed", "unlock", "down"], names
        assert w.system.grub[0] == live.kernel_line(SETTINGS["live"]["kernel"], SETTINGS["live"]["parameters"])
        assert [t["line"] for t in result["typed"] if t["by"] == "operator"] == [*live.OPERATOR, live.POWER_OFF]
        out = Path(result["artifacts"])
        for name in ("result.json", "report.md", "console.txt"):
            assert stat.S_IMODE((out / name).stat().st_mode) == 0o600, name
        assert stat.S_IMODE(out.stat().st_mode) == 0o700
        assert json.loads((out / "result.json").read_text())["status"] == "ok"
        assert "Live-stick discovery on lab-disp-02: passed" in (out / "report.md").read_text()
        assert "DOKU-RUN-OBS-END" in (out / "console.txt").read_text()
        assert result["teardown"]["status"] == "ok" and result["teardown"]["image_removed"] is True


def test_failures():
    with world() as w:
        w.disk = ["a" * 64, "c" * 64]
        code, result = run(w)
        assert code == dv.EXIT_VERIFY and "old_disk.unchanged" in result["error"], result
        assert ("down", "lab-disp-02", "fixture-owner") in w.events and w.scripts[-1][0] == "free"
        assert "FAILED" in (Path(result["artifacts"]) / "report.md").read_text()
    with world() as w:
        w.disk = ["a" * 64, "c" * 64]
        code, result = run(w, keep=True)
        assert code == dv.EXIT_VERIFY and result["teardown"]["status"] == "kept", result
        assert not [e for e in w.events if e[0] == "down"] and w.scripts[-1][0] == "detach"
    with world() as w:
        w.image_state = "present"
        code, result = run(w)
        assert code == 0 and "free" not in [s[0] for s in w.scripts], "an image that was there before is kept"
    with world() as w:
        w.image_sha = "f" * 64
        code, result = run(w)
        assert code == dv.EXIT_GUARD and "not the pinned" in result["error"], result
        assert "boot-image" not in [s[0] for s in w.scripts] and ("down", "lab-disp-02", "fixture-owner") in w.events
    with world() as w:
        w.stick_differs = True
        code, result = run(w)
        assert code == dv.EXIT_ERROR and "the stick was not prepared" in result["error"] and not w.scripts, result
    with world() as w:
        w.up_code = dv.EXIT_CONFLICT
        code, result = run(w)
        assert code == dv.EXIT_CONFLICT and not w.scripts and not w.guest_calls, result
    with world(lvm="  pve root  -wi-a-----") as w:
        code, result = run(w)
        assert code == dv.EXIT_VERIFY and "live.boot.pve_inactive" in result["error"], result
    with world() as w:
        w.live_stops = False
        code, result = run(w)
        assert code == dv.EXIT_VERIFY and "live system's power-off" in result["error"], result
        assert [s[0] for s in w.scripts] == ["sha256", "image", "boot-image", "free"], w.scripts
    with world(lost_keys=9) as w:
        code, result = run(w)
        assert code == dv.EXIT_VERIFY and "GRUB's command line" in result["error"], result
        assert (Path(result["artifacts"]) / "console.txt").exists()
    with world() as w:
        w.down_code = dv.EXIT_ERROR
        code, result = run(w)
        assert code == dv.EXIT_ERROR and result["teardown"]["status"] == "failed", result


def test_entry_point():
    with world() as w:
        for argv, message in (
            (["--owner", "a b"], "--owner"),
            (["--owner", "x", "--ttl", "30d"], "--ttl"),
            (["--owner", "x", "--extra-parameters", "a;b"], "extra kernel parameters"),
            (["--owner", "x", "--ssh-public-key-file", str(w.base / "none")], "no Ed25519 public SSH key"),
        ):
            out = io.StringIO()
            args = ["--state-dir", str(w.base / "state"), "--work-dir", str(w.base / "out"), "live-discovery",
                    "--ssh-public-key-file", str(w.base / "id_ed25519.pub"), *argv]
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                code = pv.main(args, deps=w.d, host=w, guest=w)
            result = json.loads(out.getvalue())
            assert code == dv.EXIT_GUARD and message in result["error"], (argv, result)
            assert not w.events and not w.scripts


def test_host_scripts_refuse():
    """Each host script stops at its argument check, before any Proxmox command, for anything outside its scope."""
    bash = shutil.which("bash")
    cases = {
        "sha256": [["903x", "scsi1"], ["902", "scsi0"], ["902", "scsi1; reboot"], ["120", "scsi1"]],
        "image": [["pve-lab", "local", "debian-live-13.8.0-amd64-standard.iso", "https://x.invalid/a.iso", "a" * 64],
                  ["pve-core", "media", "debian-live-13.8.0-amd64-standard.iso", "https://x.invalid/a.iso", "a" * 64],
                  ["pve-lab", "media", "proxmox-ve_9.3-1.iso", "https://x.invalid/a.iso", "a" * 64],
                  ["pve-lab", "media", "debian-live-13.8.0-amd64-standard.iso", "http://x.invalid/a.iso", "a" * 64],
                  ["pve-lab", "media", "debian-live-13.8.0-amd64-standard.iso", "https://x.invalid/a.iso", "A" * 64]],
        "boot-image": [["902", "local:iso/debian-live-13.8.0-amd64-standard.iso"], ["101", "media:iso/debian-live-13.8.0-amd64-standard.iso"],
                       ["902", "media:iso/proxmox-ve_9.3-1.iso"]],
        "detach": [["100"], ["9021"]],
        "free": [["media", "proxmox-ve_9.3-1.iso"], ["local", "debian-live-13.8.0-amd64-standard.iso"]],
    }
    for name, argvs in cases.items():
        for argv in argvs:
            done = subprocess.run([bash, "-c", pv.HOST_SCRIPTS[name], "host", *argv], capture_output=True, text=True,
                                  timeout=30, env={"PATH": "/nonexistent"})
            assert done.returncode == 2 and done.stderr.startswith("refused"), (name, argv, done.returncode, done.stderr)
    # The live image the settings pin is one the scripts accept, by name and URL.
    import re
    assert re.fullmatch(r"https://[A-Za-z0-9./_-]+", SETTINGS["live"]["url"])
    assert pv.ISO_NAME.match(SETTINGS["live"]["url"].rsplit("/", 1)[-1])


def test_make_target():
    text = (ROOT / "Makefile").read_text()
    recipe = text[text.index("\nproxmox-install-live-discovery:"):]
    recipe = recipe[:recipe.index("\n\n")]
    assert 'test "$(PROXMOX_VALIDATION_APPROVED)" = yes' in recipe
    assert "$(DOKU_SECRETS) run /pve-management /netbox -- $(VENV)/bin/python scripts/proxmox-install-validate.py live-discovery" in recipe
    assert "$(MAKECMDGOALS)" not in recipe and "$(PROXMOX_EXTRA_PARAMETERS)" not in recipe, "operator values only as quoted variables"


def main():
    for test in (test_the_run, test_failures, test_entry_point, test_host_scripts_refuse, test_make_target):
        test()
        print(f"ok {test.__name__}")
    print("proxmox-install-validate: all checks passed")


if __name__ == "__main__":
    main()
