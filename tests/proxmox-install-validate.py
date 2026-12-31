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
import signal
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
SIGTERM_HANDLER = signal.getsignal(signal.SIGTERM)  # the test's own (scratch's): every run must put it back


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
        self.lease_id = UP["lease"]  # the lease the slot holds now
        self.vm_present = True
        self.lock_code = 0
        self.image_error = None
        self.interrupt = None  # "ctrl-c" | "sigterm": during the console
        self.down_interrupt = False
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
        if self.down_interrupt:
            raise KeyboardInterrupt
        assert self.proxmox.status == "stopped", "the guarded destroy runs on a stopped VM"
        if not self.down_code:
            self.vm_present = False
        return self.down_code, {"status": "ok" if not self.down_code else "failed", "checks": {"vmid_absent": True}}

    def slot_lock(self, name):
        assert name == "lab-disp-02"
        if self.lock_code:
            raise dv.Failure(self.lock_code, "lab-disp-02 is locked by another run")
        return Lock(self)

    def ownership(self, name, owner):
        self.events.append(("ownership", name, owner))
        return {"lease_id": self.lease_id, "name": name}, ({"name": name} if self.vm_present else None)

    # the host
    def script(self, name, *args, timeout=1800):
        assert name in pv.HOST_SCRIPTS
        self.scripts.append((name, *map(str, args)))
        if name == "sha256":
            assert self.proxmox.status == "stopped", "the old disk is read with the VM stopped"
            return self.disk[sum(1 for s in self.scripts if s[0] == "sha256") - 1] + "\n"
        if name == "image":
            if self.image_error:
                raise pv.Failure(dv.EXIT_ERROR, self.image_error)
            return f"{self.image_state}\n{self.image_sha}\n"
        if name == "stop":
            assert args[1] == UP["lease"]
            self.proxmox.status = "stopped"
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
                if world.interrupt and world.system.stage == "shell":
                    if world.interrupt == "sigterm":
                        os.kill(os.getpid(), signal.SIGTERM)
                    raise KeyboardInterrupt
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
        assert [s[0] for s in w.scripts] == ["sha256", "image", "boot-image", "sha256", "detach", "stop", "free"], w.scripts
        assert w.scripts[5] == ("stop", "902", UP["lease"])
        assert w.scripts[0] == ("sha256", "902", "scsi1")
        assert w.scripts[1] == ("image", "pve-lab", "media", "debian-live-13.8.0-amd64-standard.iso", SETTINGS["live"]["url"], PIN)
        assert w.scripts[2] == ("boot-image", "902", "media:iso/debian-live-13.8.0-amd64-standard.iso")
        assert w.scripts[-1] == ("free", "media", "debian-live-13.8.0-amd64-standard.iso")
        # The guest prepared exactly the two extra disks, by their identity, and the stick carries the collector.
        assert w.prepared["old"] == ("/dev/disk/by-id/scsi-0QEMU_QEMU_HARDDISK_drive-scsi1", 8 * 1024 ** 3)
        assert w.prepared["stick"] == (("/dev/disk/by-id/scsi-0QEMU_QEMU_HARDDISK_drive-scsi2", 1024 ** 3), b"# collector.py\n")
        # The order: the lease is checked to be this run's right after the lock, before the host writes to the VM and
        # before the teardown; the slot lock is held throughout and released before the guarded destroy.
        names = [e if isinstance(e, str) else e[0] for e in w.events]
        assert names == ["up", "lock", "ownership", "ownership", "console closed", "unlock", "ownership", "down"], names
        assert result["teardown"]["image"] == "removed" and "leftovers" not in result
        assert signal.getsignal(signal.SIGTERM) is SIGTERM_HANDLER
        assert w.system.grub[0] == live.kernel_line(SETTINGS["live"]["kernel"], SETTINGS["live"]["parameters"])
        assert [t["line"] for t in result["typed"] if t["by"] == "operator"] == [*live.OPERATOR, live.POWER_OFF]
        out = Path(result["artifacts"])
        for name in ("result.json", "report.md", "console.txt"):
            assert stat.S_IMODE((out / name).stat().st_mode) == 0o600, name
        assert stat.S_IMODE(out.stat().st_mode) == 0o700
        assert json.loads((out / "result.json").read_text())["status"] == "ok"
        assert "Live-stick discovery on lab-disp-02: passed" in (out / "report.md").read_text()
        assert "DOKU-RUN-OBS-END" in (out / "console.txt").read_text()
        assert result["teardown"]["status"] == "ok" and result["teardown"]["destroyed"] is True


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
        assert "may remain: make disposable-vm-down DISPOSABLE_VM_APPROVED=yes DISPOSABLE_NAME=lab-disp-02" in result["leftovers"]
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
        assert code == dv.EXIT_ERROR and "the stick was not prepared" in result["error"], result
        assert [s[0] for s in w.scripts] == ["stop"], "nothing on the host but the teardown's stop"
    with world() as w:
        w.up_code = dv.EXIT_CONFLICT
        code, result = run(w)
        assert code == dv.EXIT_CONFLICT and not w.scripts and not w.guest_calls, result
    with world(lvm="  pve root  -wi-a-----") as w:  # activated, the hash unchanged: recorded, the run passes
        code, result = run(w)
        assert code == dv.EXIT_OK, result
        assert result["observations"]["live.boot.pve_volumes"]["activated"] is True, result["observations"]
        assert "**Observed**" in (Path(result["artifacts"]) / "report.md").read_text()
    with world() as w:
        w.live_stops = False
        code, result = run(w)
        assert code == dv.EXIT_VERIFY and "live system's power-off" in result["error"], result
        assert [s[0] for s in w.scripts] == ["sha256", "image", "boot-image", "stop", "free"], w.scripts
    with world(lost_keys=9) as w:
        code, result = run(w)
        assert code == dv.EXIT_VERIFY and "GRUB's command line" in result["error"], result
        assert (Path(result["artifacts"]) / "console.txt").exists()
    with world() as w:
        w.down_code = dv.EXIT_ERROR
        code, result = run(w)
        assert code == dv.EXIT_ERROR and result["teardown"]["status"] == "failed", result
        # The image the VM still references stays, and the result says what is left.
        assert "free" not in [s[0] for s in w.scripts] and result["teardown"]["image"] == "kept (the VM was not destroyed)"
        assert "DISPOSABLE_NAME=lab-disp-02" in result["leftovers"] and "downloaded by this run: still there" in result["leftovers"]


def test_teardown_after_every_failure():
    """Finding 1, 3, 5 and 8 of the review (comment 4787): each failure ends with the teardown (or what is left), the
    result and the report."""
    def finished(result):
        out = Path(result["artifacts"])
        return (out / "result.json").is_file() and (out / "report.md").is_file()

    with world() as w:  # the slot holds another lease after the lock: nothing is touched, nothing destroyed
        w.lease_id = "0000aaaa-another-lease"
        code, result = run(w)
        assert code == dv.EXIT_GUARD and "no longer this run's VM" in result["error"], result
        assert not w.guest_calls and not w.scripts and not [e for e in w.events if e[0] == "down"], w.events
        assert "may remain" in result["leftovers"] and finished(result)
    with world() as w:  # the VM is gone after the lock
        w.vm_present = False
        code, result = run(w)
        assert code == dv.EXIT_GUARD and "VM absent" in result["error"] and not w.scripts, result
    with world() as w:  # the lock times out: the teardown still runs
        w.lock_code = dv.EXIT_CONFLICT
        code, result = run(w)
        assert code == dv.EXIT_CONFLICT and "locked by another run" in result["error"], result
        assert [s[0] for s in w.scripts] == ["stop"] and ("down", "lab-disp-02", "fixture-owner") in w.events
        assert result["teardown"]["status"] == "ok" and finished(result)
    for interrupt in ("ctrl-c", "sigterm"):
        with world() as w:  # interrupted in the live system: the VM is running, so it is stopped before the destroy
            w.interrupt = interrupt
            code, result = run(w)
            assert code == dv.EXIT_ERROR and "interrupted" in result["error"], (interrupt, result)
            assert [s[0] for s in w.scripts] == ["sha256", "image", "boot-image", "stop", "free"], w.scripts
            assert ("down", "lab-disp-02", "fixture-owner") in w.events and result["teardown"]["status"] == "ok"
            assert finished(result) and (Path(result["artifacts"]) / "console.txt").is_file()
    assert signal.getsignal(signal.SIGTERM) is SIGTERM_HANDLER, "the run puts the previous SIGTERM handler back"
    with world() as w:  # the image request did not answer: the image may be there, and the result says so
        w.image_error = "host script failed: timed out after 3600 s"
        code, result = run(w)
        assert code == dv.EXIT_ERROR and result["teardown"]["status"] == "failed", result
        assert "free" not in [s[0] for s in w.scripts] and result["teardown"]["image"] == "may have been downloaded"
        assert "may have been downloaded (or still be downloading)" in result["leftovers"]
    with world() as w:  # interrupted during the teardown
        w.down_interrupt = True
        w.disk = ["a" * 64, "c" * 64]
        code, result = run(w)
        assert code == dv.EXIT_VERIFY and result["teardown"]["status"] == "failed", result
        assert "DISPOSABLE_NAME=lab-disp-02" in result["leftovers"] and finished(result)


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
        "stop": [["100", "5f0c1e2a-8d3b-4e7a-9c61-0000000000aa"], ["902", "x"], ["902", "lease; qm destroy 100"], ["902", ""]],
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


FAKES = {
    "qm": r"""#!/bin/bash
echo "qm $*" >> "$STATE/log"
case "$1" in
  status) echo "status: $(cat "$STATE/status")" ;;
  config) cat "$STATE/config" ;;
  set|start) ;;
  stop) echo stopped > "$STATE/status" ;;
  *) exit 9 ;;
esac
""",
    "pvesm": r"""#!/bin/bash
echo "pvesm $*" >> "$STATE/log"
case "$1" in
  list) [ -e "$STATE/list-fails" ] && { echo "storage 'media' is not online" >&2; exit 255; }; cat "$STATE/list" ;;
  path) echo "$STATE/media/${2##*/}" ;;
  *) exit 9 ;;
esac
""",
    "pvesh": r"""#!/bin/bash
echo "pvesh $*" >> "$STATE/log"
printf 'iso' > "$STATE/media/debian-live-13.8.0-amd64-standard.iso"
""",
}
CONFIG = """boot: order=scsi0
description: Disposable%20VM%2C%20lease%205f0c1e2a-8d3b-4e7a-9c61-0000000000aa.
ide2: local-lvm:vm-902-cloudinit,media=cdrom
scsi0: local-lvm:vm-902-disk-0,size=16G
tags: disposable;terraform
"""
ISO = "media:iso/debian-live-13.8.0-amd64-standard.iso"


def test_host_scripts_behave():
    """Finding 2, 3 and 4 of the review: the host scripts against fake qm, pvesm and pvesh."""
    bash = shutil.which("bash")
    with tempfile.TemporaryDirectory() as base:
        state, bin_dir = Path(base) / "state", Path(base) / "bin"
        bin_dir.mkdir()
        for name, text in FAKES.items():
            (bin_dir / name).write_text(text)
            (bin_dir / name).chmod(0o755)

        def host(script, *args, config=CONFIG, status="stopped", listed="", list_fails=False, present=False):
            shutil.rmtree(state, ignore_errors=True)
            (state / "media").mkdir(parents=True)
            (state / "config").write_text(config)
            (state / "status").write_text(status + "\n")
            (state / "list").write_text(listed)
            (state / "log").write_text("")
            if list_fails:
                (state / "list-fails").write_text("")
            if present:
                (state / "media/debian-live-13.8.0-amd64-standard.iso").write_text("iso")
            env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "STATE": str(state)}
            done = subprocess.run([bash, "-c", pv.HOST_SCRIPTS[script], "host", *args], capture_output=True, text=True,
                                  timeout=60, env=env)
            return done.returncode, done.stdout, done.stderr, (state / "log").read_text().splitlines()

        lease = UP["lease"]
        cdrom = f"sata0: {ISO},media=cdrom,size=1500M\n"
        # boot-image: sata0, never ide2 (the cloud-init drive); refused when sata0 is taken.
        code, _, _, log = host("boot-image", "902", ISO)
        assert code == 0 and f"qm set 902 --sata0 {ISO},media=cdrom --boot order=sata0;scsi0" in log and log[-1] == "qm start 902", log
        assert not [line for line in log if "ide2" in line]
        code, _, err, log = host("boot-image", "902", ISO, config=CONFIG + "sata0: local-lvm:vm-902-disk-9,size=1G\n")
        assert code == 2 and "sata0 of 902 is in use" in err and not [line for line in log if line.startswith("qm set")], log
        # detach: only this run's CD-ROM, and boot order back to scsi0.
        code, _, _, log = host("detach", "902", config=CONFIG + cdrom)
        assert code == 0 and "qm set 902 --delete sata0 --boot order=scsi0" in log, log
        code, _, _, log = host("detach", "902")
        assert code == 0 and not [line for line in log if line.startswith("qm set")], log
        code, _, err, log = host("detach", "902", config=CONFIG + "sata0: local-lvm:vm-902-disk-9,size=1G\n")
        assert code == 2 and "not this run's CD-ROM" in err and not [line for line in log if line.startswith("qm set")], log
        # stop: this lease's disposable VM only, stopped at once, then the CD-ROM removed.
        code, _, _, log = host("stop", "902", lease, config=CONFIG + cdrom, status="running")
        assert code == 0 and "qm stop 902" in log and log[-1] == "qm set 902 --delete sata0 --boot order=scsi0", log
        code, _, _, log = host("stop", "902", lease, config=CONFIG.replace("%20", " ").replace("%2C", ","), status="running")
        assert code == 0 and "qm stop 902" in log, "the description in clear text too"
        code, _, _, log = host("stop", "902", lease)
        assert code == 0 and "qm stop 902" not in log, log
        for config, message in ((CONFIG, "not lease 0000aaaa-another-lease's"),
                                (CONFIG.replace("tags: disposable;terraform", "tags: terraform"), "no disposable tag")):
            code, _, err, log = host("stop", "902", "0000aaaa-another-lease" if "tags: d" in config else lease,
                                     config=config, status="running")
            assert code == 2 and message in err and "qm stop 902" not in log, (message, err, log)
        # image: a failing listing stops the script (never "downloaded"); a file already there is present.
        args = ("pve-lab", "media", "debian-live-13.8.0-amd64-standard.iso", SETTINGS["live"]["url"], PIN)
        code, out, _, log = host("image", *args, list_fails=True, present=True)
        assert code != 0 and "downloaded" not in out and not [line for line in log if line.startswith("pvesh")], (out, log)
        code, out, _, log = host("image", *args, listed=f"{ISO} iso 1500000000\n", present=True)
        assert code == 0 and out.split()[0] == "present" and not [line for line in log if line.startswith("pvesh")], out
        code, out, _, log = host("image", *args, present=True)
        assert code == 0 and out.split()[0] == "present", "a file at the path, not listed: present"
        code, out, _, log = host("image", *args)
        assert code == 0 and out.split()[0] == "downloaded" and [line for line in log if line.startswith("pvesh create")], out
        assert out.split()[1] == hashlib.sha256(b"iso").hexdigest()


def test_make_target():
    text = (ROOT / "Makefile").read_text()
    recipe = text[text.index("\nproxmox-install-live-discovery:"):]
    recipe = recipe[:recipe.index("\n\n")]
    assert 'test "$(PROXMOX_VALIDATION_APPROVED)" = yes' in recipe
    assert "$(DOKU_SECRETS) run /pve-management /netbox -- $(VENV)/bin/python scripts/proxmox-install-validate.py live-discovery" in recipe
    assert "$(MAKECMDGOALS)" not in recipe and "$(PROXMOX_EXTRA_PARAMETERS)" not in recipe, "operator values only as quoted variables"


def main():
    for test in (test_the_run, test_failures, test_teardown_after_every_failure, test_host_scripts_behave, test_entry_point, test_host_scripts_refuse, test_make_target):
        test()
        print(f"ok {test.__name__}")
    print("proxmox-install-validate: all checks passed")


if __name__ == "__main__":
    main()
