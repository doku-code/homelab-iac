#!/usr/bin/env python3
"""scripts/proxmox-install-validate.py offline (#1107 step 3): the live-discovery run against fakes of the disposable
workflow, the host, the guest and a simulated live system on the serial console (the package's tests/test_live.py).
Nothing is contacted; no credential."""
import contextlib
import datetime
import hashlib
import importlib.util
import io
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import types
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
        assert w.scripts[2] == ("boot-image", "902", UP["lease"], "media:iso/debian-live-13.8.0-amd64-standard.iso")
        assert w.scripts[4] == ("detach", "902", UP["lease"])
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
        "sha256": [["903x", "scsi1"], ["902", "scsi8"], ["902", "scsi1; reboot"], ["120", "scsi1"]],
        "image": [["pve-lab", "local", "debian-live-13.8.0-amd64-standard.iso", "https://x.invalid/a.iso", "a" * 64],
                  ["pve-core", "media", "debian-live-13.8.0-amd64-standard.iso", "https://x.invalid/a.iso", "a" * 64],
                  ["pve-lab", "media", "proxmox-ve_9.3-1.iso", "https://x.invalid/a.iso", "a" * 64],
                  ["pve-lab", "media", "debian-live-13.8.0-amd64-standard.iso", "http://x.invalid/a.iso", "a" * 64],
                  ["pve-lab", "media", "debian-live-13.8.0-amd64-standard.iso", "https://x.invalid/a.iso", "A" * 64]],
        "boot-image": [["902", UP["lease"], "local:iso/debian-live-13.8.0-amd64-standard.iso"],
                       ["101", UP["lease"], "media:iso/debian-live-13.8.0-amd64-standard.iso"],
                       ["902", "x", "media:iso/debian-live-13.8.0-amd64-standard.iso"],
                       ["902", UP["lease"], "media:iso/proxmox-ve_9.3-1.iso"]],
        "detach": [["100", UP["lease"]], ["9021", UP["lease"]], ["902", "x"], ["902", ""]],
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
    # qm set as qemu-server's update does it, in the worst of its orders (#1107 run 4): a CD drive added to a VM with
    # a boot order is appended to the order read before the call, over a --boot given in the same call. With
    # $STATE/boot-ignored, --boot changes nothing (a refusal path).
    "qm": r"""#!/bin/bash
echo "qm $*" >> "$STATE/log"
case "$1" in
  status) [ -e "$STATE/absent" ] && { echo "Configuration file 'nodes/pve-lab/qemu-server/$2.conf' does not exist" >&2; exit 2; }
          [ -e "$STATE/status-answer" ] && { cat "$STATE/status-answer" >&2; exit "$(cat "$STATE/status-code")"; }
          echo "status: $(cat "$STATE/status")" ;;
  config)
    # $STATE/config-fails-at-<n>: the n-th `qm config` of the script fails (pmxcfs did not answer), the others answer.
    n=$(( $(cat "$STATE/config-calls" 2>/dev/null || echo 0) + 1 )); echo "$n" > "$STATE/config-calls"
    [ -e "$STATE/config-fails-at-$n" ] && { echo "ipcc_send_rec failed" >&2; exit 255; }
    cat "$STATE/config" ;;
  start) ;;
  set)
    shift 2; sata=""; boot=""; del=""; args=""
    while [ $# -gt 0 ]; do
      case "$1" in --sata0) sata="$2" ;; --boot) boot="$2" ;; --delete) del="$2" ;; --args) args="$2" ;; *) exit 9 ;; esac; shift 2
    done
    if [ -n "$args" ]; then
      sed -i '/^args:/d' "$STATE/config"
      if [ -e "$STATE/args-mangled" ]; then echo "args: $args,mangled" >> "$STATE/config"; else echo "args: $args" >> "$STATE/config"; fi
    fi
    before="$(sed -n 's/^boot: order=//p' "$STATE/config")"; order="$before"
    if [ -n "$del" ]; then
      sed -i "/^$del:/d" "$STATE/config"; order="$(tr ';' '\n' <<<"$order" | grep -vx "$del" | paste -sd';')"
    fi
    [ -n "$boot" ] && [ ! -e "$STATE/boot-ignored" ] && order="${boot#order=}"
    if [ -n "$sata" ]; then echo "sata0: $sata" >> "$STATE/config"; [ -n "$before" ] && order="$before;sata0"; fi
    sed -i '/^boot: /d' "$STATE/config"; [ -n "$order" ] && echo "boot: order=$order" >> "$STATE/config"
    ;;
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

        def host(script, *args, config=CONFIG, status="stopped", listed="", list_fails=False, present=False, boot_ignored=False):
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
            if boot_ignored:
                (state / "boot-ignored").write_text("")
            env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "STATE": str(state)}
            done = subprocess.run([bash, "-c", pv.HOST_SCRIPTS[script], "host", *args], capture_output=True, text=True,
                                  timeout=60, env=env)
            host.config = (state / "config").read_text()
            return done.returncode, done.stdout, done.stderr, (state / "log").read_text().splitlines()

        lease = UP["lease"]
        cdrom = f"sata0: {ISO},media=cdrom,size=1500M\n"
        # boot-image: sata0, never ide2 (the cloud-init drive); refused when sata0 is taken.
        code, _, _, log = host("boot-image", "902", lease, ISO)
        assert code == 0 and f"qm set 902 --sata0 {ISO},media=cdrom" in log and log[-1] == "qm start 902", log
        assert "boot: order=sata0;scsi0" in host.config, host.config
        # #1107 run 4: the drive and the order in two calls (in one, the order read before the call won and Debian
        # booted); for a generated installer, its CD-ROM alone. The stand-in qm models that worst case.
        installer = "local:iso/doku-validation-902-other-card.iso"
        code, _, err, log = host("boot-image", "902", lease, installer)
        assert code == 0 and "boot: order=sata0\n" in host.config and log[-1] == "qm start 902", (err, log, host.config)
        assert log.index(f"qm set 902 --sata0 {installer},media=cdrom") < log.index("qm set 902 --boot order=sata0"), log
        single = pv.HOST_BOOT_IMAGE.replace('--sata0 "$volume,media=cdrom" >/dev/null',
                                            '--sata0 "$volume,media=cdrom" --boot "order=$order" >/dev/null')
        assert single != pv.HOST_BOOT_IMAGE
        with unittest.mock.patch.dict(pv.HOST_SCRIPTS, {"boot-image": single.replace('set_order "$order"', "")}):
            host("boot-image", "902", lease, installer)
        assert "boot: order=scsi0;sata0" in host.config, "the stand-in reproduces run 4 with the single call"
        # The order read back is not the one asked for: refused, never started.
        for script, args in (("boot-image", (installer,)), ("boot-disk", ("scsi1",))):
            code, _, err, log = host(script, "902", lease, *args, boot_ignored=True)
            assert code == 3 and re.search(r"boots order=scsi0(;sata0)?, not order=(sata0|scsi1): not started", err), (script, err)
            assert "qm start 902" not in log, (script, log)
        code, _, err, log = host("boot-disk", "902", lease, "scsi1")
        assert code == 0 and "boot: order=scsi1\n" in host.config and log[-1] == "qm start 902", (err, log)
        assert not [line for line in log if "ide2" in line]
        code, _, err, log = host("boot-image", "902", lease, ISO, config=CONFIG + "sata0: local-lvm:vm-902-disk-9,size=1G\n")
        assert code == 2 and "sata0 of 902 is in use" in err and not [line for line in log if line.startswith("qm set")], log
        # detach: only this run's CD-ROM, and boot order back to scsi0.
        code, _, _, log = host("detach", "902", lease, config=CONFIG.replace("order=scsi0", "order=sata0;scsi0") + cdrom)
        assert code == 0 and log[-3:-1] == ["qm set 902 --delete sata0", "qm set 902 --boot order=scsi0"], log
        assert "boot: order=scsi0\n" in host.config and "sata0:" not in host.config, host.config
        code, _, _, log = host("detach", "902", lease)
        assert code == 0 and not [line for line in log if line.startswith("qm set")], log
        code, _, err, log = host("detach", "902", lease, config=CONFIG + "sata0: local-lvm:vm-902-disk-9,size=1G\n")
        assert code == 2 and "not this run's CD-ROM" in err and not [line for line in log if line.startswith("qm set")], log
        # stop: this lease's disposable VM only, stopped at once, then the CD-ROM removed.
        code, _, _, log = host("stop", "902", lease, config=CONFIG + cdrom, status="running")
        assert code == 0 and "qm stop 902" in log and log[-3:] == ["qm set 902 --delete sata0", "qm set 902 --boot order=scsi0",
                                                                   "qm config 902"], log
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
    recipe = text[text.index("\nproxmox-install-validate-install:"):]
    recipe = recipe[:recipe.index("\n\n")]
    assert 'test "$(PROXMOX_VALIDATION_APPROVED)" = yes' in recipe
    assert '[[ "$$DISPOSABLE_OWNER" =~ $(DISPOSABLE_OWNER_RE) ]]' in recipe
    assert ("$(DOKU_SECRETS) run /pve-management /netbox -- $(VENV)/bin/python scripts/proxmox-install-validate.py install "
            '--owner "$$DISPOSABLE_OWNER"') in recipe
    assert "$(MAKECMDGOALS)" not in recipe and "$(DISPOSABLE_OWNER)" not in recipe
    assert "proxmox-install-validate-install" in text[text.index(".PHONY: proxmox-install-live-discovery"):][:200]


# ── The installation run (install) ──────────────────────────────────────────────────────────────────────────────
import base64  # noqa: E402
import copy  # noqa: E402
import dataclasses  # noqa: E402
import shlex  # noqa: E402
import unittest.mock  # noqa: E402

import yaml  # noqa: E402

import test_generator as fake_generator  # noqa: E402  (tools/doku_proxmox_bootstrap/tests, on the path above)

validation = pv.validation


def synthetic_key(seed):
    """An Ed25519 public key line of valid encoding whose 32 bytes are a hash: no private half exists anywhere."""
    blob = b"\0\0\0\x0bssh-ed25519\0\0\0\x20" + hashlib.sha256(seed.encode()).digest()
    return "ssh-ed25519 " + base64.b64encode(blob).decode()


CONTROLLER_KEY = synthetic_key("controller") + " controller@offline"
HOST_KEY, OTHER_KEY = synthetic_key("installed"), synthetic_key("another")
# The first boot's `done` mark: after the plan, which the run makes with the real clock (an installation result refuses a
# first boot older than its plan, #1152); a second boot's mark an hour later.
_LATER = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=1)
DONE, DONE_AGAIN = _LATER.strftime("%Y-%m-%dT%H:%M:%SZ"), (_LATER + datetime.timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
EMPTY = hashlib.sha256(bytes(64 * 1024 ** 2)).hexdigest()  # the target's first 64 MiB, blank
WRITTEN, KEPT, CHANGED, OS, OS_BOOTED = "3" * 64, "1" * 64, "9" * 64, "5" * 64, "6" * 64
PPM = b"P6\n2 1\n255\n" + bytes([255, 0, 0, 0, 0, 255])
BLACK = b"P6\n2 1\n255\n" + bytes(6)  # a screen of one colour (run 4: what Debian's console showed by then)


def recorded_failed(result, check):
    """The run's installation-result.json, read by its consumer, says failed, with `check` among its failed checks."""
    made = pv.installation.read(json.loads((Path(result["artifacts"]) / "installation-result.json").read_text()))
    failed = [c["name"] for c in made["checks"] if not c["ok"]]
    assert made["status"] == "failed" and check in failed, (check, made["status"], failed)
    report = (Path(result["artifacts"]) / "report.md").read_text()
    assert "Installation result (doku.installation-result/1): failed" in report and check in report, report


def installer_observation():
    """The synthetic fixture with the installer VM's three disks: Debian, the empty target and the kept ext4 disk."""
    seen = json.loads((ROOT / "tools/doku_proxmox_bootstrap/tests/fixtures/hardware-observation.json").read_text())
    seen["storage"] = [fake_live.vm_disk("sda", "0QEMU_QEMU_HARDDISK_drive-scsi0", ["gpt", "pmbr", "ext4"], 16 * 1024 ** 3),
                       fake_live.vm_disk("sdb", pv.TARGET["serial"], [], 32 * 1024 ** 3),
                       fake_live.vm_disk("sdc", pv.KEPT["serial"], ["ext4"], 4 * 1024 ** 3)]
    return seen


# The installer VM as its observation describes it: what the installed system's firmware and card must show.
INSTALLED_SYSTEM = installer_observation()["identity"]["system"]
INSTALLED_MAC = next(c["mac_permanent"] for c in installer_observation()["network"] if not c["wireless"])


class InstallProxmox:
    def __init__(self, world):
        self.world, self.status = world, "running"
        self.others = {}  # other VMs of the cluster: vmid -> config
        self.local_free = 26 * 1024 ** 3  # `local` on pve-lab as last reported (26.0 GiB, #1236 comment 5410)

    def vms(self):
        return [{"vmid": vmid, "node": "pve-lab"} for vmid in self.others]

    def storages(self, node):
        assert node == "pve-lab"
        return [{"storage": "local", "content": "iso,import", "active": 1, "avail": self.local_free}]

    def vm_config(self, node, vmid):
        return self.others[vmid]

    def vm_status(self, node, vmid):
        assert (node, vmid) == ("pve-lab", 902)
        self.world.tick()
        return {"status": self.status}


class InstallWorld(World):
    """The workflow as World fakes it; the host, the VM's Debian system, the installers and the installed system as
    one fake machine with a clock: what boots, what each disk holds, what the host stores on `local`."""

    def __init__(self, base, settings, settings_path, source):
        super().__init__(base)
        self.proxmox = InstallProxmox(self)
        self.d = dv.Deps(None, self.proxmox, None, base / "state", base / "known_hosts", sleep=self.clock.sleep,
                         clock=self.clock)
        self.settings, self.settings_path, self.source = settings, settings_path, source
        self.target, self.kept, self.os_disk = EMPTY, KEPT, OS
        self.screen_fails, self.negative_writes_os, self.install_writes_os = set(), set(), False
        self.debian_state, self.free_interrupt, self.leave_box = "running", False, None
        self.engine_kwargs, self.containers_stopped, self.container_stop_fails = [], [], False
        self.lease_moves_at_stage = None
        self.boot, self.cdrom, self.stops_at = "debian", None, None
        self.install_seconds = 600
        self.negative_stops, self.negative_writes = set(), set()
        self.installed = False
        self.local = {}  # case -> the uploaded installer's bytes
        self.network_key, self.disk_key = HOST_KEY, HOST_KEY
        self.done_after = [DONE, DONE]  # the `done` mark read from the disk, then over SSH
        self.pinned, self.ssh_calls, self.passwords, self.stage_calls = None, [], [], []
        self.free_fails = False
        self.private_keys = "/etc/ssh/ssh_host_ed25519_key\n/etc/ssh/ssh_host_rsa_key\n"
        self.installer_writes_kept = False
        self.overrides = {}  # command -> what the installed system prints instead
        self.debian_hostname, self.issue = "lab-disp-02", None
        self.tamper = None  # "iso": the installer changed after its manifest; "answer": the password put in the answer
        self.negative_writes_kept, self.install_writes_target, self.kept_changes_late = set(), True, False
        self.run_object = None
        # #1107 run 4: the cases whose boot-image boots Debian from scsi0 (a wrong boot order); a black screen alone.
        self.boots_debian, self.screen_blank = set(), False

    def tick(self):
        if self.stops_at is not None and self.clock() >= self.stops_at:
            self.stops_at, self.proxmox.status = None, "stopped"
            if self.boot == "install":
                self.installed = True
                if self.install_writes_os:
                    self.os_disk = CHANGED
                if self.install_writes_target:
                    self.target = WRITTEN
                if self.installer_writes_kept:
                    self.kept = CHANGED

    # the host
    def script(self, name, *args, timeout=1800, data_path=None):
        assert name in pv.HOST_SCRIPTS and (data_path is None) == (name not in pv.UPLOADS), (name, data_path)
        args = tuple(map(str, args))
        self.scripts.append((name, *args))
        self.tick()
        status = self.proxmox.status
        if name == "sha256":
            assert status == "stopped", "the disks are read with the VM stopped"
            if args == ("902", "scsi1", str(64 * 1024 ** 2)):
                return self.target + "\n"
            if args == ("902", "scsi0"):
                return self.os_disk + "\n"
            assert args == ("902", "scsi2"), args
            return self.kept + "\n"
        if name == "put-iso":
            vmid, case, sha, size = args
            data = Path(data_path).read_bytes()
            assert vmid == "902" and hashlib.sha256(data).hexdigest() == sha and len(data) == int(size)
            self.local[case] = data
            return "stored\n"
        if name == "boot-image":
            vmid, lease, volume = args
            assert status == "stopped" and self.cdrom is None and lease == UP["lease"]
            case = volume.removeprefix("local:iso/doku-validation-902-").removesuffix(".iso")
            assert case in self.local, f"{volume} was not uploaded"
            self.cdrom, self.boot, self.proxmox.status = case, case, "running"
            if case in self.boots_debian:  # Debian from scsi0: it answers SSH, writes its disk, never powers off
                self.boot, self.os_disk = "debian", OS_BOOTED
                return ""
            if case == "install":
                self.stops_at = self.clock() + self.install_seconds
            elif case in self.negative_stops:
                self.stops_at = self.clock() + 60
            if case in self.negative_writes:
                self.target = CHANGED
            if case in self.negative_writes_kept:
                self.kept = CHANGED
            if case in self.negative_writes_os:
                self.os_disk = CHANGED
            return ""
        if name in ("detach", "stop"):
            assert args[1] == UP["lease"]
            if name == "stop":
                self.proxmox.status, self.stops_at = "stopped", None
            self.cdrom = None
            return ""
        if name == "free-iso":
            if self.free_interrupt and len(args) == 1:
                raise KeyboardInterrupt
            if self.free_fails:
                raise pv.Failure(dv.EXIT_ERROR, "host script exited 1: pvesm free failed")
            cases = sorted(self.local) if len(args) == 1 else [c for c in [args[1]] if c in self.local]
            for case in cases:
                del self.local[case]
            return "".join(f"removed {c}\n" for c in cases) + "done\n"
        if name == "boot-disk":
            vmid, lease, slot = args
            assert status == "stopped" and self.cdrom is None and lease == UP["lease"], (status, self.cdrom)
            self.boot = {"scsi0": "debian", "scsi1": "installed"}[slot]
            if slot == "scsi0":
                self.os_disk = OS_BOOTED  # a Debian boot writes its disk
            self.proxmox.status = "running"
            return ""
        if name == "powerdown":
            assert status == "running" and self.boot == "installed" and args[1] == UP["lease"]
            self.proxmox.status = "stopped"
            return "sent\n"
        if name == "screen":
            assert status == "running"
            if self.cdrom in self.screen_fails:
                raise pv.Failure(dv.EXIT_ERROR, "host script exited 1: screendump failed")
            return base64.b64encode(BLACK if self.boot == "debian" or self.screen_blank else PPM).decode()
        raise AssertionError(name)

    # the VM's Debian system
    def root(self, ip, script, *args, data=b"", timeout=900):
        assert ip == "192.168.0.242" and self.proxmox.status == "running" and self.boot == "debian", (self.boot,)
        self.guest_calls.append((script, args))
        if script == validation.EXCLUDED_DISK:
            assert args == ("/dev/disk/by-id/scsi-0QEMU_QEMU_HARDDISK_drive-scsi2", 4 * 1024 ** 3)
            return 0, "excluded disk ready\n", ""
        if script == "exec python3 -I -B -":
            assert data == b"# collector.py\n"
            return 0, json.dumps(installer_observation()), ""
        if script.startswith("hostname; "):
            return 0, f"{self.debian_hostname}\n{self.debian_state}\n", ""
        if script == validation.READ_INSTALLED:
            assert args == ("/dev/disk/by-id/scsi-0QEMU_QEMU_HARDDISK_drive-scsi1",) and self.installed
            issue = self.issue if self.issue is not None else f"ED25519 {validation.fingerprint(self.disk_key)}\n"
            return 0, (f"DOKU-INSTALLED-KEYS\n{self.disk_key} root@lab-disp-02\nssh-rsa AAAAB3Nza root@lab-disp-02\n"
                       f"DOKU-INSTALLED-REPORT status\nhostname 0\nDOKU-INSTALLED-REPORT done\n{self.done_after[0]}\n"
                       f"DOKU-INSTALLED-REPORT cluster\nstandalone\nDOKU-INSTALLED-REPORT issue\n{issue}"
                       "DOKU-INSTALLED-END\n"), ""
        if script == "systemctl poweroff":
            self.proxmox.status = "stopped"
            return 255, "", "Connection closed"
        raise AssertionError(script)

    # the installed system
    def port_open(self, ip):
        self.tick()
        return self.proxmox.status == "running" and self.boot in ("installed", "debian")

    def keyscan(self, ip):
        return self.network_key if self.port_open(ip) else ""

    def pin(self, ip, key):
        assert ip == "192.168.0.242"
        self.pinned = key

    def answers(self):
        fingerprint = validation.fingerprint(self.network_key)
        return {
            "systemctl is-system-running --wait || true": "running\n",
            "hostname -f": "lab-disp-02.validation.invalid\n",
            "pveversion -v": "proxmox-ve: 9.3.1 (running kernel: 6.17.2-1-pve)\n",
            "ip -j address": json.dumps([{"ifname": "vmbr0", "address": INSTALLED_MAC, "addr_info": [
                {"family": "inet", "local": "192.168.0.242", "prefixlen": 24}]}]),
            # The firmware's identity, the observed machine's (#1152: installed.identity).
            "cat /sys/class/dmi/id/product_uuid": INSTALLED_SYSTEM["uuid"] + "\n",
            "cat /sys/class/dmi/id/product_serial": INSTALLED_SYSTEM["serial"] + "\n",
            # The components a machine without a usable serial is identified by (#1294; unused for this one).
            "dmidecode -t 17": "Memory Device\n\tSerial Number: Not Specified\n",
            pv.installation.DISKS_UDEV: "ID_SERIAL=drive-scsi0\nDOKU_REMOVABLE=0\n\n",
            "sshd -T": "permitrootlogin prohibit-password\npasswordauthentication yes\n",
            "test -e /etc/pve/corosync.conf && echo present || echo absent": "absent\n",
            "cat /root/doku-install-report/status": "".join(f"{f} 0\n" for f in validation.FIRST_BOOT_FACTS),
            "cat /root/doku-install-report/done": self.done_after[1] + "\n",
            "cat /root/doku-install-report/cluster": "standalone\n",
            "cat /root/doku-install-report/host-keys": f"256 {fingerprint} root@lab-disp-02 (ED25519)\n",
            "cat /root/doku-install-report/hostname": "lab-disp-02.validation.invalid\n",
            "cat /root/doku-install-report/pveversion": "proxmox-ve: 9.3.1 (running kernel: 6.17.2-1-pve)\n",
            validation.private_key_scan_command(): self.private_keys + "DOKU-SCAN-EXIT 0\n",
        }

    def ssh(self, ip, command, data=b"", timeout=900):
        assert ip == "192.168.0.242" and self.pinned, "root over SSH only with a pinned key"
        assert self.proxmox.status == "running" and self.boot == "installed"
        self.ssh_calls.append(command)
        if command == validation.password_scan_command():
            self.passwords.append(data)
            return 0, "DOKU-SCAN-EXIT 1\n", ""
        if command == "systemctl poweroff":
            self.proxmox.status = "stopped"
            if self.kept_changes_late:
                self.kept = CHANGED
            return 255, "", "Connection closed"
        return 0, {**self.answers(), **self.overrides}[command], ""


class FakeInstalled:
    def __init__(self, world):
        self.world, self.known_hosts = world, None

    def port_open(self, ip):
        return self.world.port_open(ip)

    def keyscan(self, ip):
        return self.world.keyscan(ip)

    def pin(self, ip, key):
        self.world.pin(ip, key)

    def root(self, ip, command, data=b"", timeout=900):
        return self.world.ssh(ip, command, data, timeout)


class FakeTools(pv.Tools):
    """The package's own stages in this process (its fake password hashing), the negative installers through the
    real Tools.negative_iso; the container engine is the package tests' fake."""

    def __init__(self, world):
        engine = fake_generator.FakeEngine()

        def run(argv, **kwargs):  # what the negative builds' engine is given besides its arguments
            world.engine_kwargs.append({k: v for k, v in kwargs.items() if k != "env"})
            return engine(argv, **kwargs)
        super().__init__(run=run, engine="docker")
        self.world = world

    def stop_container(self, name):
        self.world.containers_stopped.append(name)
        if self.world.container_stop_fails is True:
            raise OSError("engine unreachable")
        if self.world.container_stop_fails:
            raise self.world.container_stop_fails

    def source_iso(self, settings):
        return self.world.source

    def stage_engine(self):
        return fake_generator.FakeEngine()

    def stage(self, args, password):
        self.world.stage_calls.append((args[0], password))
        assert password and len(password) >= 24
        err = io.StringIO()
        # The iso stage looks for docker or podman on PATH before it builds (the machine may have neither): PATH holds
        # only a stand-in, never run (the package tests' fake engine builds), so nothing else of the machine's is used.
        engine_dir = self.world.base / "engine-bin"
        if not engine_dir.exists():
            engine_dir.mkdir()
            (engine_dir / "docker").write_text("#!/bin/sh\necho 'the stand-in engine was run' >&2\nexit 99\n")
            (engine_dir / "docker").chmod(0o755)
        with unittest.mock.patch.dict(os.environ, {pv.PASSWORD_KEY: password, "PATH": str(engine_dir)}), \
                unittest.mock.patch.object(fake_generator.answer.subprocess, "run", fake_generator.FakeRun()), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            code = pv.bootstrap.main([str(a) for a in args], run=self.stage_engine())
        if code:
            raise pv.Failure(dv.EXIT_GUARD, f"the {args[0]} stage exited {code}: {err.getvalue().strip()[-300:]}")
        workdir = Path(args[args.index("--workdir") + 1]) if "--workdir" in args else None
        if args[0] == self.world.lease_moves_at_stage:  # the slot changes hands while the installers are built
            self.world.lease_id = "0000aaaa-another-lease"
        if args[0] == "iso" and self.world.leave_box:  # an interrupted build's box: its container may still run
            (workdir / self.world.leave_box).mkdir()
            (workdir / self.world.leave_box / "answer.toml").write_text("root-password-hashed = \"$6$synthetic\"\n")
        if args[0] == "iso" and self.world.tamper == "iso":
            with open(workdir / "lab-disp-02-installer.iso", "ab") as iso:
                iso.write(b"changed")
        if args[0] == "iso" and self.world.tamper == "answer":
            with open(workdir / "answer.toml", "a") as text:
                text.write(f"# {password}\n")
        return ""


@contextlib.contextmanager
def install_world(kind=None):
    base = Path(tempfile.mkdtemp(prefix="pv-install-test-"))
    try:
        source = base / "proxmox-ve_9.3-1.iso"
        source.write_bytes(b"synthetic official iso")
        (base / "debian-live.iso").write_bytes(b"synthetic live image")
        settings = copy.deepcopy(fake_generator.SETTINGS)
        settings["iso"]["sha256"] = hashlib.sha256(b"synthetic official iso").hexdigest()
        settings["live"]["sha256"] = hashlib.sha256(b"synthetic live image").hexdigest()
        settings["deployment_profiles"] = copy.deepcopy(SETTINGS["deployment_profiles"])  # the site's: its 32 GB minimum takes the 32 GiB disk
        settings["hardware_profiles"] = copy.deepcopy(SETTINGS["hardware_profiles"])  # the site's, which name those profiles
        settings_path = base / "settings.yaml"
        settings_path.write_text(yaml.safe_dump(settings))
        yield (kind or InstallWorld)(base, settings, settings_path, source)
    finally:
        shutil.rmtree(base)


def install(w, keep=False):
    run = pv.Installation(w, w, w, FakeInstalled(w), FakeTools(w), w.settings, b"# collector.py\n", w.base / "out",
                          "fixture-owner", "24h", CONTROLLER_KEY, keep_on_failure=keep, settings_path=w.settings_path)
    w.run_object = run
    with contextlib.redirect_stderr(io.StringIO()):
        return run.run()


DIGESTS = ["sha256"] * 3  # the Debian disk, the target's first 64 MiB, the kept disk
INSTALL_SCRIPTS = (DIGESTS + (["put-iso", "boot-image", "screen", "stop", "free-iso"] + DIGESTS) * 2
                   + ["put-iso", "boot-image", "detach", "free-iso"] + DIGESTS
                   + ["boot-disk", "powerdown", "boot-disk", "boot-disk"] + DIGESTS + ["stop", "free-iso"])


def test_the_install_run():
    with install_world() as w:
        code, result = install(w)
        assert code == 0, result
        failed = [k for k, v in result["checks"].items() if not v["ok"]]
        assert result["status"] == "ok" and not failed, failed
        assert w.events[0] == ("up", "fixture-owner", "medium", "24h", None, False, "installer")
        assert [s[0] for s in w.scripts] == INSTALL_SCRIPTS, [s[0] for s in w.scripts]
        # What boots, in order: both negatives on the empty target, the installer, the installed system, Debian, the
        # installed system again.
        boots = [s[-1] for s in w.scripts if s[0] in ("boot-image", "boot-disk")]
        # Each installer leaves local right after its run: never more than one is stored.
        assert [s for s in w.scripts if s[0] == "free-iso"] == [("free-iso", "902", "absent-disk"), ("free-iso", "902", "other-card"),
                                                                 ("free-iso", "902", "install"), ("free-iso", "902")], w.scripts
        assert boots == ["local:iso/doku-validation-902-absent-disk.iso", "local:iso/doku-validation-902-other-card.iso",
                         "local:iso/doku-validation-902-install.iso", "scsi1", "scsi0", "scsi1"], boots
        # Every assumption proven, partly proven, listed as not provable on a VM, or (the negatives) to be confirmed
        # on the screens, both named in the report (review 2, finding 1).
        states = {a["id"]: a["state"] for a in result["assumptions"]}
        confirm = "to be confirmed on the screenshots"
        assert states == {1: confirm, 2: confirm, 3: "not provable on a VM", 4: "proven", 5: "partly proven",
                          6: "not provable on a VM", 7: "proven", 8: "proven", 9: "partly proven", 10: "proven"}, states
        out = Path(result["artifacts"])
        report = (out / "report.md").read_text()
        for case in validation.NEGATIVE_CASES:
            assert result["evidence"][case] == f"negative-{case}-screen.png" and (out / f"negative-{case}-screen.png").is_file()
            assert f"{case}: `negative-{case}-screen.png`" in report, report
        assert result["disks_before"] == {"os": OS, "target_first_64_mib": EMPTY, "kept": KEPT}, result["disks_before"]
        for name in ("negative.absent-disk.no_power_off", "negative.other-card.target_unchanged", "install.target_written",
                     "target.blank_before", "negative.absent-disk.os_unchanged", "negative.other-card.os_unchanged",
                     "install.os_unchanged", "negative.absent-disk.screen", "negative.other-card.screen",
                     "installed.host_key_pinned", "installed.first_boot_once", "installed.secrets", "debian.boots_clean",
                     "excluded.unchanged_at_end", "negative.bound_covers_install", "answer.secrets", "installed.address"):
            assert result["checks"][name]["ok"], name
        # One password throughout, given to the stages and the password scan only, in no file the run keeps.
        generated = w.stage_calls[0][1]
        assert [c for c, _ in w.stage_calls] == ["check-input", "plan", "iso"] and {p for _, p in w.stage_calls} == {generated}
        assert w.passwords == [generated.encode() + b"\n"]
        assert not w.local and w.pinned == HOST_KEY
        # Review 2, finding 10: the negative builds' assistant writes to the log, never to standard output (the JSON).
        assert w.engine_kwargs == [{"stdout": 2}, {"stdout": 2}], w.engine_kwargs
        assert w.run_object.password is None, "the password is forgotten at the end"
        out = Path(result["artifacts"])
        kept = {p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()}
        assert not [k for k in kept if k.endswith(".iso") or k.endswith("answer.toml") or "embedded-answer" in k], kept
        for path in out.rglob("*"):
            if path.is_file():
                assert generated.encode() not in path.read_bytes(), path
                assert stat.S_IMODE(path.stat().st_mode) & 0o077 == 0, path
        assert {"result.json", "report.md", "observation.json", "install/deployment-input.json", "install/plan.json",
                "install/manifest.json", "installed-offline.txt", "installed-ssh.json",
                "negative-absent-disk-screen.png", "negative-other-card-screen.png", "installation-result.json"} <= kept, kept
        # #1152: the run's doku.installation-result/1, from the package's producer, as its consumers read it.
        made = pv.installation.read(json.loads((out / "installation-result.json").read_text()))
        assert made["status"] == "passed" and result["installation_result"]["status"] == "passed", made
        assert made["plan_digest"] == result["plan_digest"] and made["device"]["netbox_device_id"] == 1, made
        assert made["installed"]["hostname"] == "lab-disp-02.validation.invalid" and made["installed"]["proxmox_ve"] == "9.3.1"
        assert made["installed"]["address"] == "192.168.0.242/24" and made["installed"]["cluster"] == "standalone"
        assert [k["fingerprint"] for k in made["installed"]["host_keys"]] == [validation.fingerprint(HOST_KEY)]
        # Every check of the installation, the verification's among them, and none of the harness's own (review 1, 1).
        assert {c["name"] for c in made["checks"]} == {n for n in result["checks"] if n.startswith(pv.INSTALLATION_CHECKS)}
        assert set(pv.installation.REQUIRED_CHECKS) <= {c["name"] for c in made["checks"]}, made["checks"]
        assert {"install.os_unchanged", "install.excluded_unchanged", "excluded.unchanged_at_end", "installed.identity",
                "installed.login_screen", "installed.first_boot_once"} <= {c["name"] for c in made["checks"]}
        assert (out / "negative-absent-disk-screen.png").read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
        report = (out / "report.md").read_text()
        assert "Installation validation on lab-disp-02: passed" in report and "not provable on a VM" in report
        # The report reads the result back through its consumer (#1152, review 1 finding 8).
        assert "Installation result (doku.installation-result/1): passed" in report, report
        assert result["teardown"] == {"status": "ok", "destroyed": True, "generated": "removed", "work_directory": "clean", "error": None,
                                      "checks": {"vmid_absent": True}}, result["teardown"]
        assert signal.getsignal(signal.SIGTERM) is SIGTERM_HANDLER
        # The input: the target by its identity, the others excluded, the slot's address, the controller's key.
        document = json.loads((out / "install/deployment-input.json").read_text())
        roles = {d["udev"]["ID_SERIAL"]: d["role"] for d in document["disks"]}
        assert roles == {pv.TARGET["serial"]: "target", pv.KEPT["serial"]: "excluded",
                         "0QEMU_QEMU_HARDDISK_drive-scsi0": "excluded"}, roles
        assert document["network"]["address"] == "192.168.0.242/24" and document["ssh_public_keys"] == [CONTROLLER_KEY]


def test_install_failures():
    """Each failure: its check, the teardown, every generated installer removed, the result and the report."""
    def ended(w, result):
        assert ("down", "lab-disp-02", "fixture-owner") in w.events, w.events
        assert not w.local and result["teardown"]["generated"] in ("removed", "none uploaded"), result["teardown"]
        out = Path(result["artifacts"])
        assert (out / "result.json").is_file() and (out / "report.md").is_file()
        assert not list(out.rglob("*.iso")) and not list(out.rglob("answer.toml"))
        assert w.run_object.password is None

    report = "cat /root/doku-install-report/"
    for attribute, value, check in (("negative_writes_kept", {"other-card"}, "negative.other-card.excluded_unchanged"),
                                    ("install_writes_target", False, "install.target_written"),
                                    ("kept_changes_late", True, "excluded.unchanged_at_end")):
        with install_world() as w:
            setattr(w, attribute, value)
            code, result = install(w)
            assert code == dv.EXIT_VERIFY and not result["checks"][check]["ok"], (check, result)
            if check == "install.target_written":
                # The run stops before the installed system is reached: nothing verified, so no result at all.
                assert not (Path(result["artifacts"]) / "installation-result.json").exists(), result
                assert "installation_result" not in result, result
            elif check.startswith(pv.INSTALLATION_CHECKS):
                recorded_failed(result, check)
            ended(w, result)
    with install_world() as w:  # the slot changes hands after an upload: nothing more is booted, its files not touched
        original = w.script

        def script(name, *args, **kwargs):
            if name == "put-iso":
                w.lease_id = "0000aaaa-another-lease"
            return original(name, *args, **kwargs)
        w.script = script
        code, result = install(w)
        assert code == dv.EXIT_GUARD and "no longer this run's VM" in result["error"], result
        assert "boot-image" not in [s[0] for s in w.scripts] and "free-iso" not in [s[0] for s in w.scripts], w.scripts
    # Each check of the installed system against wrong evidence: it fails alone, the rest of the run goes on to the end.
    for check, change in (
        ("installed.release", {"pveversion -v": "proxmox-ve: 9.2.4 (running kernel: 6.14.8-2-pve)\n"}),
        ("installed.hostname", {"hostname -f": "lab-disp-02.other.invalid\n"}),
        ("installed.address", {"ip -j address": json.dumps([{"ifname": "vmbr0", "address": INSTALLED_MAC, "addr_info": [
            {"family": "inet", "local": "192.168.0.243", "prefixlen": 24}]}])}),
        ("installed.standalone", {report + "cluster": "member\n"}),
        ("installed.standalone", {"test -e /etc/pve/corosync.conf && echo present || echo absent": "present\n"}),
        ("installed.root_login", {"sshd -T": "permitrootlogin yes\npasswordauthentication yes\n"}),
        ("installed.first_boot", {report + "host-keys": ""}),
        ("installed.first_boot", {report + "status": "hostname 0\npveversion 1\n"}),
    ):
        with install_world() as w:
            w.overrides = change
            code, result = install(w)
            failed = sorted(k for k, v in result["checks"].items() if not v["ok"])
            assert code == dv.EXIT_VERIFY and failed == [check], (check, failed, result.get("error"))
            assert "excluded.unchanged_at_end" in result["checks"], "the run went on to the end"
            # The installation result says so too (#1152): failed, with that check failed.
            made = pv.installation.read(json.loads((Path(result["artifacts"]) / "installation-result.json").read_text()))
            assert made["status"] == "failed" and [c["name"] for c in made["checks"] if not c["ok"]] == [check], made
            ended(w, result)
    for attribute, value, check in (("debian_hostname", "debian", "debian.boots_clean"),
                                    ("issue", "no fingerprint here\n", "installed.login_screen")):
        with install_world() as w:
            setattr(w, attribute, value)
            code, result = install(w)
            failed = sorted(k for k, v in result["checks"].items() if not v["ok"])
            assert code == dv.EXIT_VERIFY and failed == [check], (check, failed, result.get("error"))
            ended(w, result)
    for tamper, check in (("iso", "iso.built"), ("answer", "answer.secrets")):
        with install_world() as w:  # these stop the run before anything is uploaded
            w.tamper = tamper
            code, result = install(w)
            assert code == dv.EXIT_VERIFY and check in result["error"] and not result["checks"][check]["ok"], result
            assert "put-iso" not in [s[0] for s in w.scripts]
            ended(w, result)

    for case in validation.NEGATIVE_CASES:
        with install_world() as w:  # a negative installer powers off: it went on
            w.negative_stops = {case}
            code, result = install(w)
            assert code == dv.EXIT_VERIFY and not result["checks"][f"negative.{case}.no_power_off"]["ok"], result
            ended(w, result)
        with install_world() as w:  # a negative installer wrote the target: the run stops there
            w.negative_writes = {case}
            code, result = install(w)
            assert code == dv.EXIT_VERIFY and f"negative.{case}.target_unchanged" in result["error"], result
            assert not [s for s in w.scripts if s[0] == "boot-disk"]
            assert ("put-iso", "902", "install") not in [s[:3] for s in w.scripts]
            ended(w, result)
    with install_world() as w:  # the installation does not power off within its bound
        w.install_seconds = pv.INSTALL_WAIT + 60
        code, result = install(w)
        assert code == dv.EXIT_VERIFY and not result["checks"]["install.powered_off"]["ok"], result
        ended(w, result)
    with install_world() as w:  # the installation takes longer than a negative run waits: the bound proves nothing
        w.install_seconds = pv.NEGATIVE_WAIT + 30
        code, result = install(w)
        assert code == dv.EXIT_VERIFY and not result["checks"]["negative.bound_covers_install"]["ok"], result
        ended(w, result)
    with install_world() as w:  # the installer wrote the excluded disk
        w.installer_writes_kept = True
        code, result = install(w)
        assert code == dv.EXIT_VERIFY and not result["checks"]["install.excluded_unchanged"]["ok"], result
        recorded_failed(result, "install.excluded_unchanged")  # review 1, finding 1: never a passed result
        ended(w, result)
    with install_world() as w:  # the network shows another key than the disk holds: never pinned, no root SSH
        w.network_key = OTHER_KEY
        code, result = install(w)
        assert code == dv.EXIT_VERIFY and "installed.host_key_pinned" in result["error"], result
        assert w.pinned is None and not w.ssh_calls
        ended(w, result)
    with install_world() as w:  # the first-boot script ran again on the second boot
        w.done_after = [DONE, DONE_AGAIN]
        code, result = install(w)
        assert code == dv.EXIT_VERIFY and not result["checks"]["installed.first_boot_once"]["ok"], result
        ended(w, result)
    with install_world() as w:  # a foreign private key on the installed system (root's own is pve-cluster's)
        w.private_keys += "/srv/leftover/deploy.key\n"
        code, result = install(w)
        assert code == dv.EXIT_VERIFY and not result["checks"]["installed.secrets"]["ok"], result
        ended(w, result)
    with install_world() as w:  # kept on failure: the VM stays, the generated installers do not
        w.negative_stops = {"absent-disk"}
        code, result = install(w, keep=True)
        assert code == dv.EXIT_VERIFY and result["teardown"]["status"] == "kept", result
        assert not [e for e in w.events if e[0] == "down"] and not w.local and result["teardown"]["generated"] == "removed"
    with install_world() as w:  # the installers could not be removed: the teardown failed, the result says what is left
        w.free_fails = True
        code, result = install(w)
        assert code == dv.EXIT_ERROR and result["teardown"]["status"] == "failed", result
        assert "local:iso/doku-validation-902-<case>.iso" in result["leftovers"], result["leftovers"]
    with install_world() as w:  # the slot holds another lease at the end: no host call names its VM's files
        w.negative_stops = {"absent-disk"}
        original = w.script

        def script(name, *args, **kwargs):
            if name == "stop":
                w.lease_id = "0000aaaa-another-lease"
            return original(name, *args, **kwargs)
        w.script = script
        code, result = install(w)
        assert "free-iso" not in [s[0] for s in w.scripts] and result["teardown"]["status"] == "failed", result
        assert "no longer this run's VM" in result["teardown"]["generated"], result["teardown"]
        assert not list(Path(result["artifacts"]).rglob("*.iso")), "the work directory's installers go regardless"
    with install_world() as w:  # the stages refuse the input: nothing uploaded, nothing booted
        w.settings_path.write_text(w.settings_path.read_text().replace("release: 9.3-1", "release: 9.2-1"))
        code, result = install(w)
        assert code == dv.EXIT_GUARD and "check-input stage" in result["error"], result
        assert [s[0] for s in w.scripts] == DIGESTS + ["stop"] and result["teardown"]["generated"] == "none uploaded"
        ended(w, result)
    review_2_failures(ended)


def review_2_failures(ended):
    """The failures review 2 of #1107 asked for, each with the check it fails and the teardown it still reaches."""
    for case in validation.NEGATIVE_CASES:
        with install_world() as w:  # finding 1: a negative run's screen not taken fails its check; it names why
            w.screen_fails = {case}
            code, result = install(w)
            failed = sorted(k for k, v in result["checks"].items() if not v["ok"])
            assert code == dv.EXIT_VERIFY and failed == [f"negative.{case}.screen"], failed
            assert result["evidence"][case].startswith("not taken: ") and "not taken" in (
                Path(result["artifacts"]) / "report.md").read_text()
            states = {a["id"]: a["state"] for a in result["assumptions"]}
            assert states[1 if case == "absent-disk" else 2] == "failed", states
            ended(w, result)
        with install_world() as w:  # finding 1: a negative that powers off has no screen either
            w.negative_stops = {case}
            code, result = install(w)
            assert not result["checks"][f"negative.{case}.screen"]["ok"], result["checks"]
            assert result["evidence"][case] == "not taken: the VM had powered off", result["evidence"]
            ended(w, result)
        with install_world() as w:  # finding 2: a negative installer wrote the Debian disk
            w.negative_writes_os = {case}
            code, result = install(w)
            failed = sorted(k for k, v in result["checks"].items() if not v["ok"])
            # Every later comparison is with the disks as they were before the first installer: each fails from here.
            assert code == dv.EXIT_VERIFY and f"negative.{case}.os_unchanged" in failed, failed
            assert all(f.endswith(".os_unchanged") for f in failed) and "install.os_unchanged" in failed, failed
            ended(w, result)
    with install_world() as w:  # finding 2: the installer wrote the Debian disk
        w.install_writes_os = True
        code, result = install(w)
        failed = sorted(k for k, v in result["checks"].items() if not v["ok"])
        assert code == dv.EXIT_VERIFY and failed == ["install.os_unchanged"], failed
        recorded_failed(result, "install.os_unchanged")  # review 1, finding 1
        ended(w, result)
    # #1107 run 4: a negative case's VM boots Debian (the order read back would refuse it now; the run's own checks
    # catch it all the same): the Debian address answers during the wait and the screen is blank, each a failed check.
    with install_world() as w:
        w.boots_debian = {"other-card"}
        code, result = install(w)
        checks = result["checks"]
        failed = sorted(k for k, v in checks.items() if not v["ok"])
        assert code == dv.EXIT_VERIFY and {"negative.other-card.debian_silent", "negative.other-card.screen"} <= set(failed), failed
        assert "192.168.0.242:22 answered after about" in checks["negative.other-card.debian_silent"]["detail"], checks
        assert "blank, one colour" in checks["negative.other-card.screen"]["detail"], checks
        assert checks["negative.absent-disk.debian_silent"]["ok"] and checks["negative.absent-disk.screen"]["ok"], checks
        ended(w, result)
    with install_world() as w:  # a blank screen alone fails its case; the address stayed silent
        w.screen_blank = True
        code, result = install(w)
        failed = sorted(k for k, v in result["checks"].items() if not v["ok"])
        assert code == dv.EXIT_VERIFY and failed == ["negative.absent-disk.screen", "negative.other-card.screen"], failed
        assert all(result["checks"][f"negative.{c}.debian_silent"]["ok"] for c in validation.NEGATIVE_CASES)
        ended(w, result)
    with install_world() as w:  # the installation's VM boots Debian: the wait stops when its address answers
        w.boots_debian = {"install"}
        code, result = install(w)
        detail = result["checks"]["install.powered_off"]["detail"]
        assert code == dv.EXIT_VERIFY and "192.168.0.242:22 answered after about" in result["error"], result["error"]
        assert "booted Debian, not the installer" in detail and int(detail.split("about ")[1].split(" s")[0]) < 60, detail
        ended(w, result)
    # Review 1, finding 2: another machine answers (its firmware's UUID differs from the plan's); finding 3: the
    # first-boot report names another host than the live system does.
    for change, check in (({"cat /sys/class/dmi/id/product_uuid": "00000000-0000-4000-8000-0000000000cd\n"},
                           "installed.identity"),
                          ({"cat /root/doku-install-report/hostname": "lab-disp-09.validation.invalid\n"},
                           "installed.hostname")):
        with install_world() as w:
            w.overrides = change
            code, result = install(w)
            failed = sorted(k for k, v in result["checks"].items() if not v["ok"])
            assert code == dv.EXIT_VERIFY and failed == [check], (check, failed, result.get("error"))
            recorded_failed(result, check)
            ended(w, result)
    with install_world() as w:  # finding 8: a target that is not blank stops the run before anything is built
        w.target = WRITTEN
        code, result = install(w)
        assert code == dv.EXIT_VERIFY and "target.blank_before" in result["error"], result
        assert not w.stage_calls and "put-iso" not in [s[0] for s in w.scripts], w.scripts
        ended(w, result)
    with install_world() as w:  # finding 8: Debian boots degraded (a unit failed) after the installation
        w.debian_state = "degraded"
        code, result = install(w)
        failed = sorted(k for k, v in result["checks"].items() if not v["ok"])
        assert code == dv.EXIT_VERIFY and failed == ["debian.boots_clean"], failed
        ended(w, result)
    with install_world() as w:  # finding 8: the first-boot report lacks its root-login fact
        w.overrides = {"cat /root/doku-install-report/status":
                       "".join(f"{f} 0\n" for f in validation.FIRST_BOOT_FACTS if f != "root-login")}
        code, result = install(w)
        failed = sorted(k for k, v in result["checks"].items() if not v["ok"])
        assert code == dv.EXIT_VERIFY and failed == ["installed.first_boot"], failed
        assert "missing: root-login" in result["checks"]["installed.first_boot"]["detail"]
        ended(w, result)
    # Finding 5: an interruption or an error while the installers are removed is recorded; the result, the report and
    # the leftovers are still written, the password forgotten.
    for keep in (False, True):
        with install_world() as w:
            w.free_interrupt = True
            if keep:
                w.negative_stops = {"absent-disk"}
            code, result = install(w, keep=keep)
            teardown = result["teardown"]
            assert teardown["generated"] == "not removed: KeyboardInterrupt: ", teardown
            assert teardown["status"] == ("kept" if keep else "failed") and code != dv.EXIT_OK, result
            assert "local:iso/doku-validation-902-<case>.iso" in result["leftovers"], result["leftovers"]
            out = Path(result["artifacts"])
            assert (out / "result.json").is_file() and (out / "report.md").is_file()
            assert w.run_object.password is None
    with install_world() as w:  # finding 5: Ctrl-C in the teardown's ownership check, before anything was cleaned
        original = w.ownership

        def ownership(name, owner):
            if "powerdown" in [s[0] for s in w.scripts] and w.scripts[-1][0] == "sha256":
                raise KeyboardInterrupt
            return original(name, owner)
        w.ownership = ownership
        code, result = install(w)
        teardown = result["teardown"]
        assert teardown["status"] == "failed" and teardown["generated"] == "not removed: KeyboardInterrupt: ", teardown
        assert teardown["work_directory"] == "clean" and w.run_object.password is None, teardown
        out = Path(result["artifacts"])
        assert not list(out.rglob("*.iso")) and not list(out.rglob("answer.toml")), "the work directory is cleaned"
        assert (out / "result.json").is_file() and "pvesm free" in result["leftovers"], result
    with install_world() as w:  # finding 9: the slot changes hands while the installers are built: nothing uploaded
        w.lease_moves_at_stage = "iso"
        code, result = install(w)
        assert code == dv.EXIT_GUARD and "no longer this run's VM" in result["error"], result
        assert "put-iso" not in [s[0] for s in w.scripts], w.scripts
    with install_world() as w:  # finding 5: an error (not a Failure) in the teardown's ownership checks
        original = w.ownership

        def ownership(name, owner):  # from the teardown on: the installed system's checks are done, the disks read
            if "powerdown" in [s[0] for s in w.scripts] and w.scripts[-1][0] == "sha256":
                raise OSError("connection reset")
            return original(name, owner)
        w.ownership = ownership
        code, result = install(w)
        teardown = result["teardown"]
        assert teardown["status"] == "failed" and teardown["error"] == "OSError: connection reset", teardown
        assert teardown["generated"] == "not removed: connection reset" and "pvesm free" in result["leftovers"], result
        assert code == dv.EXIT_ERROR and not [e for e in w.events if e[0] == "down"], w.events
        assert (Path(result["artifacts"]) / "result.json").is_file() and w.run_object.password is None
    # Finding 6: an interrupted build's box (its answer holds the password's hash) goes, its container stopped first.
    with install_world() as w:
        w.leave_box = "run-synthetic01"
        code, result = install(w)
        assert code == dv.EXIT_OK and result["teardown"]["work_directory"] == "clean", result["teardown"]
        assert w.containers_stopped == [pv.artifacts.container_name("run-synthetic01")], w.containers_stopped
        assert not list(Path(result["artifacts"]).rglob("run-*")), "the box is removed"
    with install_world() as w:  # its container cannot be stopped: said, and the teardown is not clean
        w.leave_box, w.container_stop_fails = "run-synthetic02", True
        code, result = install(w)
        assert code == dv.EXIT_ERROR and result["teardown"]["status"] == "failed", result["teardown"]
        assert "its container (engine unreachable)" in result["teardown"]["work_directory"], result["teardown"]
        assert "remove by hand" in result["leftovers"], result["leftovers"]
    with install_world() as w:  # finding 5: Ctrl-C while the work directory is cleaned: the password still forgotten
        w.leave_box, w.container_stop_fails = "run-synthetic03", KeyboardInterrupt
        code, result = install(w)
        teardown = result["teardown"]
        assert code == dv.EXIT_ERROR and teardown["status"] == "failed", teardown
        assert teardown["generated"] == "not removed: KeyboardInterrupt: " and w.run_object.password is None, teardown
        assert "the work directory was not cleaned: KeyboardInterrupt" in teardown["work_directory"], teardown
        assert "remove by hand" in result["leftovers"] and (Path(result["artifacts"]) / "result.json").is_file()
    # Finding 10: kept on failure after an upload, the output says the kept VM's CD-ROM may name a removed installer.
    with install_world() as w:
        w.negative_stops = {"other-card"}
        code, result = install(w, keep=True)
        assert "qm set 902 --delete sata0" in result["teardown"]["cdrom"] and "qm set 902 --delete sata0" in result["leftovers"]
    with install_world() as w:  # kept before any upload: nothing to say about a CD-ROM
        w.target = WRITTEN
        code, result = install(w, keep=True)
        assert "cdrom" not in result["teardown"] and "sata0" not in result["leftovers"], result


def test_install_network_matches_the_root():
    """The input's gateway and DNS are those terraform/stacks/disposable-vm gives the slot."""
    text = (ROOT / "terraform/stacks/disposable-vm/main.tf").read_text()
    assert f'gateway        = "{pv.GATEWAY}"' in text
    assert f'dns_servers    = ["{pv.DNS}"' in text
    assert '"${split("/", var.address)[0]}/24"' in text


def test_install_entry_point():
    with install_world() as w:
        out = io.StringIO()
        args = ["--state-dir", str(w.base / "state"), "--work-dir", str(w.base / "out"), "install", "--owner", "a b",
                "--ssh-public-key-file", str(w.base / "none")]
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = pv.main(args, deps=w.d, host=w, guest=w, installed=FakeInstalled(w), tools=FakeTools(w))
        assert code == dv.EXIT_GUARD and "--owner" in json.loads(out.getvalue())["error"]
        assert not w.events and not w.scripts
        assert pv.parse(["install", "--owner", "x", "--download"]).download is True
        assert not hasattr(pv.parse(["install", "--owner", "x"]), "extra_parameters")


INSTALL_FAKES = {
    "qm": FAKES["qm"],
    "pvesm": r"""#!/bin/bash
echo "pvesm $*" >> "$STATE/log"
case "$1" in
  path) echo "$STATE/local/${2##*/}" ;;
  free) grep -qxF -- "${2##*/}" "$STATE/free-fails" 2>/dev/null && exit 1; rm -f -- "$STATE/local/${2##*/}" ;;
  *) exit 9 ;;
esac
""",
    "pvesh": r"""#!/bin/bash
echo "pvesh $*" >> "$STATE/log"
case "$*" in
  *"--command screendump "*) last="${*: -1}"; printf 'P6\n1 1\n255\n\0\0\0' > "${last#screendump }" ;;
  *"--command system_powerdown") ;;
  *) exit 9 ;;
esac
""",
    # df --output=avail -B1 <dir>: the free bytes the test sets (or plenty).
    "df": r"""#!/bin/bash
echo "df $*" >> "$STATE/log"
[ "$1 $2" = "--output=avail -B1" ] || exit 9
echo "Avail"; cat "$STATE/avail" 2>/dev/null || echo 999999999999
""",
}


def test_install_host_scripts():
    """The installation run's host scripts: their refusals before any Proxmox command, and their behaviour against fake
    qm, pvesm and pvesh (the installers on `local` only, named for this VM; the VM's state and lease checked)."""
    bash = shutil.which("bash")
    lease = UP["lease"]
    refused = {
        "put-iso": [["903x", "install", "a" * 64, "10"], ["902", "other", "a" * 64, "10"], ["902", "install", "A" * 64, "10"],
                    ["902", "install", "a" * 64, "0"], ["902", "install", "a" * 64, "1e9"], ["120", "install", "a" * 64, "10"]],
        "free-iso": [["100"], ["902; rm -rf /"], ["902", "x"], ["902", "install; reboot"]],
        "boot-disk": [["902", lease, "scsi3"], ["902", lease, "sata0"], ["100", lease, "scsi1"], ["902", "x", "scsi1"],
                      ["902", "scsi1"]],
        "powerdown": [["100", lease], ["902", "x"]],
        "screen": [["100", lease], ["902", ""]],
        "boot-image": [["902", lease, "local:iso/doku-validation-903-install.iso"], ["902", lease, "local:iso/doku-validation-902-x.iso"],
                       ["902", lease, "local:iso/proxmox-ve_9.3-1.iso"], ["902", lease, "media:iso/doku-validation-902-install.iso"],
                       ["902", "", "local:iso/doku-validation-902-install.iso"]],
        "detach": [["902", "x"], ["100", lease]],
        "sha256": [["902", "scsi1", "0"], ["902", "scsi1", "-1"], ["902", "scsi1", "1;reboot"], ["902", "scsi8"]],
    }
    for name, argvs in refused.items():
        for argv in argvs:
            done = subprocess.run([bash, "-c", pv.HOST_SCRIPTS[name], "host", *argv], capture_output=True, text=True,
                                  timeout=30, env={"PATH": "/nonexistent"}, input="")
            assert done.returncode == 2 and done.stderr.startswith("refused"), (name, argv, done.returncode, done.stderr)

    with tempfile.TemporaryDirectory() as base:
        state, bin_dir = Path(base) / "state", Path(base) / "bin"
        bin_dir.mkdir()
        for name, text in INSTALL_FAKES.items():
            (bin_dir / name).write_text(text)
            (bin_dir / name).chmod(0o755)

        def host(script, *args, config=CONFIG, status="stopped", data=b"", local=(), free_fails=(), avail=None):
            shutil.rmtree(state, ignore_errors=True)
            (state / "local").mkdir(parents=True)
            (state / "config").write_text(config)
            (state / "status").write_text(status + "\n")
            (state / "log").write_text("")
            (state / "free-fails").write_text("".join(f"{name}\n" for name in free_fails))
            if avail is not None:
                (state / "avail").write_text(f"{avail}\n")
            for name in local:
                (state / "local" / name).write_bytes(b"x")
            env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "STATE": str(state), "TMPDIR": base}
            done = subprocess.run([bash, "-c", pv.HOST_SCRIPTS[script], "host", *args], capture_output=True, input=data,
                                  timeout=60, env=env)
            return (done.returncode, done.stdout.decode(), done.stderr.decode(), (state / "log").read_text().splitlines(),
                    sorted(p.name for p in (state / "local").iterdir()))

        iso = b"synthetic installer" * 100
        sha = hashlib.sha256(iso).hexdigest()
        # put-iso: stored under this VM's and case's name only after its size and SHA-256 matched; root's only.
        code, out, err, log, files = host("put-iso", "902", "install", sha, str(len(iso)), data=iso)
        assert code == 0 and out.strip() == "stored" and files == ["doku-validation-902-install.iso"], (err, files)
        assert stat.S_IMODE((state / "local/doku-validation-902-install.iso").stat().st_mode) == 0o600
        assert (state / "local/doku-validation-902-install.iso").read_bytes() == iso
        for wrong_sha, size, words in (("b" * 64, len(iso), "SHA-256"), (sha, len(iso) + 1, "bytes, not")):
            code, out, err, log, files = host("put-iso", "902", "install", wrong_sha, str(size), data=iso)
            assert code == 1 and words in err and files == [], (wrong_sha, size, err, files)
        # Review 2, finding 7: `local` must hold the upload and 2 GiB more, read before anything is written.
        need = len(iso) + pv.UPLOAD_MARGIN
        code, out, err, log, files = host("put-iso", "902", "install", sha, str(len(iso)), data=iso, avail=need)
        assert code == 0 and files == ["doku-validation-902-install.iso"], (err, files)
        assert any(line.startswith("df --output=avail -B1 -- ") for line in log), log
        for avail in (need - 1, "", "n/a"):
            code, out, err, log, files = host("put-iso", "902", "install", sha, str(len(iso)), data=iso, avail=avail)
            assert code == 2 and err.startswith("refused") and files == [], (avail, err, files)
        # free-iso: each of this VM's installers and a partial upload; another VM's stay.
        other = "doku-validation-903-install.iso"
        code, out, err, log, files = host("free-iso", "902", local=("doku-validation-902-install.iso",
                                          "doku-validation-902-absent-disk.iso.partial", other))
        assert code == 0 and out.split("\n")[-2] == "done" and "removed install" in out and files == [other], (out, files)
        code, out, err, log, files = host("free-iso", "902", local=("doku-validation-902-other-card.iso",),
                                          free_fails=("doku-validation-902-other-card.iso",))
        assert code != 0 and "done" not in out, "a failed removal is never reported done"
        # Review 2, finding 10: one failed removal does not stop the others.
        both = ("doku-validation-902-install.iso", "doku-validation-902-other-card.iso")
        code, out, err, log, files = host("free-iso", "902", local=both, free_fails=both[:1])
        assert code == 1 and out.split("\n")[:2] == ["not removed install", "removed other-card"], out
        assert files == [both[0]] and "done" not in out, files
        # One case only (each installer right after its run, review 2, finding 7): the others stay.
        code, out, err, log, files = host("free-iso", "902", "install", local=both)
        assert code == 0 and out.split() == ["removed", "install", "done"] and files == [both[1]], (out, files)
        code, out, err, log, files = host("free-iso", "902", "absent-disk", local=both)
        assert code == 0 and out.split() == ["done"] and files == list(both), (out, files)
        # boot-image takes this VM's generated installer from local; detach removes it again.
        volume = "local:iso/doku-validation-902-install.iso"
        # Review 2, finding 1: a generated installer boots alone (no Debian behind it); the live image keeps its fallback.
        code, out, err, log, files = host("boot-image", "902", lease, volume)
        assert code == 0 and log[-4:] == [f"qm set 902 --sata0 {volume},media=cdrom", "qm set 902 --boot order=sata0",
                                          "qm config 902", "qm start 902"], (err, log)
        live = "media:iso/debian-live-13.8.0-amd64-standard.iso"
        code, out, err, log, files = host("boot-image", "902", lease, live)
        assert code == 0 and log[-4:-2] == [f"qm set 902 --sata0 {live},media=cdrom", "qm set 902 --boot order=sata0;scsi0"], log
        cdrom = CONFIG + f"sata0: {volume},media=cdrom,size=1500M\n"
        code, out, err, log, files = host("detach", "902", lease, config=cdrom)
        assert code == 0 and log[-3:-1] == ["qm set 902 --delete sata0", "qm set 902 --boot order=scsi0"], log
        code, out, err, log, files = host("detach", "902", lease, config=CONFIG + "sata0: local:iso/doku-validation-903-install.iso,media=cdrom\n")
        assert code == 2 and "not this run's CD-ROM" in err, "another VM's installer is not this run's"
        # boot-disk: stopped, no CD-ROM left, then the one disk first.
        code, out, err, log, files = host("boot-disk", "902", lease, "scsi1")
        assert code == 0 and log[-3:] == ["qm set 902 --boot order=scsi1", "qm config 902", "qm start 902"], log
        code, out, err, log, files = host("boot-disk", "902", lease, "scsi1", status="running")
        assert code == 2 and "not stopped" in err and "qm start 902" not in log
        code, out, err, log, files = host("boot-disk", "902", lease, "scsi0", config=CONFIG + f"sata0: {volume},media=cdrom\n")
        assert code == 2 and "still holds a CD-ROM" in err and "qm start 902" not in log
        # Review 2, finding 9: boot-image, boot-disk and detach check the lease and the tag themselves.
        other_lease = "0000aaaa-another-lease"
        untagged = CONFIG.replace("tags: disposable;terraform", "tags: terraform")
        for script, args, config in (("boot-image", (volume,), CONFIG), ("boot-disk", ("scsi1",), CONFIG), ("detach", (), cdrom)):
            for lease_given, config_given, words in ((other_lease, config, "not lease"),
                                                     (lease, config.replace("tags: disposable;terraform", "tags: terraform"),
                                                      "no disposable tag")):
                code, out, err, log, files = host(script, "902", lease_given, *args, config=config_given)
                assert code == 2 and words in err and not [line for line in log if line.startswith("qm s")], (script, words, err, log)
        assert untagged != CONFIG
        # powerdown and screen: this lease's running VM only.
        code, out, err, log, files = host("powerdown", "902", lease, status="running")
        assert code == 0 and log[-1] == "pvesh create /nodes/pve-lab/qemu/902/monitor --command system_powerdown", log
        for status, config, words in (("stopped", CONFIG, "not running"), ("running", CONFIG, "not lease"),
                                      ("running", CONFIG.replace("tags: disposable;terraform", "tags: terraform"), "no disposable tag")):
            code, out, err, log, files = host("powerdown", "902", lease if words != "not lease" else "0000aaaa-another-lease",
                                              status=status, config=config)
            assert code == 2 and words in err and not [line for line in log if line.startswith("pvesh")], (words, err)
        code, out, err, log, files = host("screen", "902", lease, status="running")
        assert code == 0 and base64.b64decode(out) == b"P6\n1 1\n255\n\0\0\0", (out, err)
        assert not list(Path(base).glob("doku-screen-*")), "the screen's file is removed"
        # sha256: with a byte count, the digest of the disk's first bytes only; without, of the whole disk. (`test -b`
        # is a builtin: an exported function lets a regular file stand in for the block device.)
        disk = bytes(range(256)) * 512
        config = CONFIG + "scsi1: local-lvm:vm-902-disk-1,size=32G\n"
        env_test = {"BASH_FUNC_test%%": '() { if [ "$1" = -b ]; then [ -f "$2" ]; else builtin test "$@"; fi\n}'}
        assert "scsi0: local-lvm:vm-902-disk-0," in config
        for slot, extra, wanted in (("scsi1", "4096", hashlib.sha256(disk[:4096]).hexdigest()),
                                    ("scsi1", None, hashlib.sha256(disk).hexdigest()),
                                    ("scsi0", None, hashlib.sha256(disk[::-1]).hexdigest())):  # review 2, finding 2
            shutil.rmtree(state, ignore_errors=True)
            (state / "local").mkdir(parents=True)
            (state / "config").write_text(config)
            (state / "status").write_text("stopped\n")
            (state / "log").write_text("")
            (state / "local/local-lvm:vm-902-disk-1").write_bytes(disk)
            (state / "local/local-lvm:vm-902-disk-0").write_bytes(disk[::-1])
            done = subprocess.run([bash, "-c", pv.HOST_SCRIPTS["sha256"], "host", "902", slot, *([extra] if extra else [])],
                                  capture_output=True, text=True, timeout=60,
                                  env={"PATH": f"{bin_dir}:/usr/bin:/bin", "STATE": str(state), **env_test})
            assert done.returncode == 0 and done.stdout.strip() == wanted, (extra, done.stdout, done.stderr)


def test_host_transport():
    """Host.script through a fake ssh that runs the remote command line as the remote shell would: the fixed script on
    standard input with quoted arguments, or, for an upload, as `bash -c` with the file on standard input."""
    with tempfile.TemporaryDirectory() as base:
        base = Path(base)
        state, bin_dir = base / "state", base / "bin"
        (state / "local").mkdir(parents=True)
        (state / "log").write_text("")
        (state / "config").write_text(CONFIG)
        (state / "status").write_text("stopped\n")
        bin_dir.mkdir()
        for name, text in INSTALL_FAKES.items():
            (bin_dir / name).write_text(text)
            (bin_dir / name).chmod(0o755)
        (bin_dir / "ssh").write_text(f"""#!/bin/bash
while [ $# -gt 0 ]; do case "$1" in -o) shift 2 ;; -T) shift ;; root@192.168.0.16) shift; break ;; *) exit 9 ;; esac; done
export STATE={shlex.quote(str(state))} PATH={shlex.quote(str(bin_dir))}:/usr/bin:/bin
exec bash -c "$*"
""")
        (bin_dir / "ssh").chmod(0o755)
        host = pv.Host(ssh=str(bin_dir / "ssh"))
        iso = bytes(range(256)) * 64 + b"'\"$(reboot)`x`\n"
        (base / "a.iso").write_bytes(iso)
        with contextlib.redirect_stderr(io.StringIO()):
            out = host.script("put-iso", 902, "other-card", hashlib.sha256(iso).hexdigest(), len(iso), data_path=base / "a.iso")
            assert out.strip() == "stored" and (state / "local/doku-validation-902-other-card.iso").read_bytes() == iso
            out = host.script("free-iso", 902)
            assert out.split() == ["removed", "other-card", "done"] and not list((state / "local").iterdir()), out
            try:
                host.script("boot-disk", 902, "scsi1; touch /tmp/x")
                raise AssertionError("an argument with a shell word in it reached qm")
            except pv.Failure as error:
                assert error.code == dv.EXIT_GUARD and "refused" in str(error), error
        assert not [line for line in (state / "log").read_text().splitlines() if "touch" in line]


def test_real_stage_and_installed():
    """Tools.stage as a real child (`python -m doku_proxmox_bootstrap` with the package on PYTHONPATH): a valid input
    passes, a refused one is a guard failure. Installed against fake ssh-keyscan and ssh: the Ed25519 line of the
    scanned address only, and root SSH bound to the run's own known_hosts with strict checking."""
    fixtures = ROOT / "tools/doku_proxmox_bootstrap/tests/fixtures"
    tools = pv.Tools()
    with contextlib.redirect_stderr(io.StringIO()):
        out = tools.stage(["check-input", "--settings", fixtures / "settings.yaml", "--input", fixtures / "deployment-input.json"],
                          "synthetic-password-0001")
        assert "a valid doku.deployment-input/1" in out, out
        with tempfile.TemporaryDirectory() as base:
            wrong = json.loads((fixtures / "deployment-input.json").read_text())
            wrong["os"]["release"] = "9.2-1"
            (Path(base) / "input.json").write_text(json.dumps(wrong))
            try:
                tools.stage(["check-input", "--settings", fixtures / "settings.yaml", "--input", Path(base) / "input.json"], "x")
                raise AssertionError("a refused input passed")
            except pv.Failure as error:
                assert error.code == dv.EXIT_GUARD and "the pinned ISO" in str(error), error
    with tempfile.TemporaryDirectory() as base:
        base = Path(base)
        (base / "ssh-keyscan").write_text(f"""#!/bin/bash
echo "# 192.168.0.242:22 SSH-2.0-OpenSSH_10.0" >&2
echo "192.168.0.99 {OTHER_KEY}"
echo "192.168.0.242 {HOST_KEY}"
""")
        (base / "ssh").write_text('#!/bin/bash\nprintf "%s\\n" "$@"\nexit 0\n')
        for name in ("ssh-keyscan", "ssh"):
            (base / name).chmod(0o755)
        installed = pv.Installed(base / "known_hosts", ssh=str(base / "ssh"), keyscan=str(base / "ssh-keyscan"))
        assert installed.keyscan("192.168.0.242") == HOST_KEY
        assert installed.keyscan("192.168.0.243") == ""
        installed.pin("192.168.0.242", HOST_KEY)
        assert (base / "known_hosts").read_text() == f"192.168.0.242 {HOST_KEY}\n"
        assert stat.S_IMODE((base / "known_hosts").stat().st_mode) == 0o600
        code, out, _ = installed.root("192.168.0.242", "hostname -f")
        argv = out.splitlines()
        assert code == 0 and argv[-2:] == ["root@192.168.0.242", "hostname -f"], argv
        for option in ("StrictHostKeyChecking=yes", f"UserKnownHostsFile={base / 'known_hosts'}", "GlobalKnownHostsFile=/dev/null",
                       "BatchMode=yes", "ForwardAgent=no"):
            assert option in argv, option


def test_ppm_to_png():
    assert not pv.blank_ppm(PPM) and pv.blank_ppm(BLACK) and pv.blank_ppm(b"P6\n2 1\n255\n" + bytes([7, 8, 9] * 2))
    png = pv.ppm_to_png(PPM)
    assert png.startswith(b"\x89PNG\r\n\x1a\n") and b"IHDR" in png and png.endswith(b"IEND\xaeB`\x82")
    for bad in (b"P3\n1 1\n255\n0 0 0", b"P6\n2 2\n255\n\0\0\0"):
        try:
            pv.ppm_to_png(bad)
            raise AssertionError(bad)
        except ValueError:
            pass


# ── The single-stick run (#1236) ────────────────────────────────────────────────────────────────────────────────
import test_stick as fake_stick  # noqa: E402  (tools/doku_proxmox_bootstrap/tests)

# What each boot of the stick shows on the serial console (synthetic lines with the installer's real messages).
STICK_CONSOLE = {
    "stick-no-newc": b"Kernel command line: ro ramdisk_size=16777216 rw proxmox-start-auto-installer console=ttyS0,115200\r\n"
                     b"no device with valid ISO found, please check your installation medium\r\n",
    "stick-no-answer": b"found proxmox ISO image inside initrd image\r\n"
                       b"fetch-answer: no answer file on the partition labelled proxmox-ais\r\n",
    "install": b"found proxmox ISO image inside initrd image\r\nroot-password-hashed = $y$j9T$synthetic\r\n"
               b"starting the installation\r\n",
    "live": b"Kernel command line: BOOT_IMAGE=(loop)/live/vmlinuz boot=live components console=ttyS0,115200\r\n"
            b"user@debian:~$ ",
}


class Engines:
    """The container engine of every recipe: the stick's release and assembly (the package tests' stick engine), the
    iso stage's assistant otherwise."""

    def __init__(self):
        self.stick, self.iso = fake_stick.Engine(), fake_generator.FakeEngine()

    def __call__(self, argv, **kwargs):
        script = argv[-1]
        return (self.stick if "--pxe" in script or "truncate -s" in script else self.iso)(argv, **kwargs)


class StickWorld(InstallWorld):
    """InstallWorld with the stick: the VM's `args` (which case's stick), the install stick's one-time flag, the
    console each boot shows, what is left on the host after the destroy."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.args, self.flag, self.flag_clears = None, True, True
        self.leftover, self.put_interrupt = "", None
        self.leftover_before = ""  # what stick-leftovers answers before the run (an earlier, killed run's)
        self.unstick_fails = False  # unstick refused (the read-back differed, an SSH error)
        self.hangup_on = None  # the console boot whose first read gets SIGHUP (a closed terminal), args set
        self.leftovers_read = 0
        self.live = self.base / "debian-live.iso"
        self.free = 1024 ** 4  # the workstation's free bytes where the run works
        self.cached = None  # cached_bytes' answer; None: the fixture images' own sizes
        self.images_at = []  # (script, case, the stick images in the run's work directory) at each put-stick and free-stick

    def tick(self):
        again = self.installed and self.boot == "install" and self.stops_at is not None and self.clock() >= self.stops_at
        super().tick()
        if again:  # a second installation rewrites the installed system
            self.target = CHANGED

    def script(self, name, *args, timeout=1800, data_path=None):
        if self.images_at and self.images_at[-1][0] == "free-stick":
            # The first host script after a removal from `local`: the run has deleted that image from its work directory.
            self.images_at.append((name, "after", sorted(p.name for p in self.run_object.work.rglob("*-stick*.img"))))
        if name in ("stop", "detach"):
            out = super().script(name, *args, timeout=timeout, data_path=data_path)
            self.args = None
            return out
        if name not in ("put-stick", "boot-stick", "unstick", "free-stick", "stick-leftovers"):
            assert name != "boot-disk" or self.args is None, "a disk boots without the stick"
            return super().script(name, *args, timeout=timeout, data_path=data_path)
        assert (data_path is None) == (name not in pv.UPLOADS), (name, data_path)
        args = tuple(map(str, args))
        self.scripts.append((name, *args))
        self.tick()
        if name in ("put-stick", "free-stick") and len(args) > 1:
            self.images_at.append((name, args[1], sorted(p.name for p in self.run_object.work.rglob("*-stick*.img"))))
        if name == "put-stick":
            vmid, case, sha, size = args
            if case == self.put_interrupt:
                raise KeyboardInterrupt
            assert vmid == "902" and pv.artifacts.sha256_file(data_path) == sha and Path(data_path).stat().st_size == int(size)
            self.local[f"stick-{case}"] = sha
            return "stored\n"
        if name == "boot-stick":
            vmid, lease, case = args
            assert self.proxmox.status == "stopped" and self.cdrom is None and self.args is None and lease == UP["lease"]
            assert f"stick-{case}" in self.local, f"the {case} stick was not uploaded"
            self.args, self.proxmox.status = case, "running"
            if case == "install" and self.flag:
                self.boot, self.stops_at = "install", self.clock() + self.install_seconds
                self.flag = not self.flag_clears
            else:
                self.boot = "live" if case == "install" else f"stick-{case}"
            return ""
        if name == "unstick":
            assert args[1] == UP["lease"]
            if self.unstick_fails:
                raise pv.Failure(dv.EXIT_ERROR, "host script exited 2: refused: args of VM 902 are not this run's stick")
            self.args = None
            return "done\n"
        if name == "free-stick":
            removed = [c for c in pv.STICK_CASES if (len(args) == 1 or c == args[1]) and self.local.pop(f"stick-{c}", None)]
            return "".join(f"removed {c}\n" for c in removed) + "done\n"
        assert name == "stick-leftovers" and not args
        self.leftovers_read += 1
        return ((self.leftover_before if self.leftovers_read == 1 else self.leftover) or "none") + "\n"

    def console(self, vmid):
        assert vmid == 902 and self.proxmox.status == "running" and self.args is not None
        world, pending = self, [STICK_CONSOLE[self.boot]]

        class Stream:
            def read(self, timeout):
                if world.hangup_on == world.boot and world.args is not None:
                    world.hangup_on = None
                    os.kill(os.getpid(), signal.SIGHUP)  # the run's handler raises here, as from a closed terminal
                if pending:
                    return pending.pop()
                world.clock.sleep(timeout)
                return b""

            def write(self, data):
                pass

            def close(self):
                world.events.append("console closed")
        return Stream()


class FakeStickTools(FakeTools):
    def __init__(self, world):
        super().__init__(world)
        self.run = Engines()  # the controls' sticks, through Tools.negative_stick

    def stage_engine(self):
        return Engines()

    def live_iso(self, settings):
        return self.world.live

    def cached_bytes(self, settings):
        if self.world.cached is not None:
            return self.world.cached
        return {"iso": self.world.source.stat().st_size, "live": self.world.live.stat().st_size}

    def free_bytes(self, path):
        assert Path(path) == self.world.run_object.work, path
        return self.world.free

    def stage(self, args, password):
        out = super().stage(args, password)
        if args[0] == "stick" and self.world.tamper == "stick-password":  # the password in the image, its manifest updated
            workdir = Path(args[args.index("--workdir") + 1])
            image = workdir / "lab-disp-02-stick.img"
            with open(image, "r+b") as stream:
                stream.seek(5 * 1024 ** 2 + 7)
                stream.write(password.encode())
            manifest = json.loads((workdir / "lab-disp-02-stick.json").read_text())
            manifest["image"]["sha256"] = pv.artifacts.sha256_file(image)
            (workdir / "lab-disp-02-stick.json").write_text(json.dumps(manifest))
        return out


def single_stick(w, keep=False):
    run = pv.SingleStick(w, w, w, FakeInstalled(w), FakeStickTools(w), w.settings, b"# collector.py\n", w.base / "out",
                         "fixture-owner", "24h", CONTROLLER_KEY, keep_on_failure=keep, settings_path=w.settings_path)
    w.run_object = run
    with contextlib.redirect_stderr(io.StringIO()):
        return run.run()


STICK_CONTROL = ["put-stick", "boot-stick", "screen", "stop", "free-stick"] + DIGESTS
STICK_TEARDOWN = ["stop", "unstick", "free-stick", "stick-leftovers"]
STICK_SCRIPTS = (["stick-leftovers"] + DIGESTS + STICK_CONTROL * 2 + ["put-stick", "boot-stick", "detach"] + DIGESTS
                 + ["boot-disk", "powerdown", "boot-disk", "boot-disk"] + DIGESTS + DIGESTS
                 + ["boot-stick", "stop", "free-stick"] + DIGESTS + STICK_TEARDOWN)


def stick_artifacts(result):
    out = Path(result["artifacts"])
    return out, {p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()}


def test_workstation_space():
    """Tools.cached_bytes reads the cache without fetching; Tools.free_bytes measures the nearest existing directory."""
    with tempfile.TemporaryDirectory() as directory:
        cache = Path(directory) / "iso"
        cache.mkdir()
        settings = {"iso": {"url": "https://example.test/a/pve.iso"}, "live": {"url": "https://example.test/b/live.iso"}}
        (cache / "pve.iso").write_bytes(b"x" * 1234)
        with unittest.mock.patch.object(pv.site_install, "WORK", Path(directory)), \
                unittest.mock.patch.object(pv.site_install.urllib.request, "urlretrieve", side_effect=AssertionError("fetched")):
            assert pv.Tools().cached_bytes(settings) == {"iso": 1234, "live": None}
        free = pv.Tools().free_bytes(Path(directory) / "not" / "yet")
        assert free == shutil.disk_usage(directory).free and free > 0


def test_the_single_stick_run():
    with install_world(StickWorld) as w:
        code, result = single_stick(w)
        failed = [k for k, v in result["checks"].items() if not v["ok"]]
        assert code == 0 and result["status"] == "ok" and not failed, (failed, result.get("error"))
        assert w.events[0] == ("up", "fixture-owner", "medium", "24h", None, False, "single-stick")
        assert [s[0] for s in w.scripts] == STICK_SCRIPTS, [s[0] for s in w.scripts]
        # One stick on `local` at a time, each removed after its control, the install stick after the default boot.
        assert [s[2] for s in w.scripts if s[0] == "put-stick"] == ["no-newc", "no-answer", "install"]
        assert [s[3] for s in w.scripts if s[0] == "boot-stick"] == ["no-newc", "no-answer", "install", "install"]
        assert [s[1:] for s in w.scripts if s[0] == "free-stick"] == [("902", "no-newc"), ("902", "no-answer"),
                                                                      ("902", "install"), ("902",)], w.scripts
        # Each stick made just before its upload and deleted after its control (run 2 of #1236): at every upload and
        # every removal from `local` the work directory holds that stick's image and no other; none at the end.
        after = ("digest", "after", [])
        assert [(a, b, c) if a != DIGESTS[0] else ("digest", b, c) for a, b, c in w.images_at] == [
            ("put-stick", "no-newc", ["lab-disp-02-stick-no-newc.img"]),
            ("free-stick", "no-newc", ["lab-disp-02-stick-no-newc.img"]), after,
            ("put-stick", "no-answer", ["lab-disp-02-stick-no-answer.img"]),
            ("free-stick", "no-answer", ["lab-disp-02-stick-no-answer.img"]), after,
            ("put-stick", "install", ["lab-disp-02-stick.img"]),
            ("free-stick", "install", ["lab-disp-02-stick.img"]), after], w.images_at
        assert not list(w.run_object.work.rglob("*-stick*.img"))
        for name in ("stick.built", "stick.no_plain_password", "stick.no-newc.iso_not_found", "stick.no-newc.debian_silent",
                     "stick.no-newc.target_unchanged", "stick.no-newc.os_unchanged", "stick.no-newc.excluded_unchanged",
                     "stick.no-answer.iso_found", "stick.no-answer.no_power_off", "stick.no-answer.screen",
                     "stick.no-answer.target_unchanged", "stick.install.iso_found", "install.powered_off",
                     "install.target_written", "install.os_unchanged", "installed.host_key_pinned", "installed.first_boot_once",
                     "excluded.unchanged_at_end", "stick.default.live_reached", "stick.default.no_installer",
                     "stick.default.target_unchanged", "stick.default.os_unchanged", "stick.default.excluded_unchanged"):
            assert result["checks"][name]["ok"], name
        assert "stick.no-newc.screen" not in result["checks"], "the no-newc screen is evidence only"
        assert [c for c, _ in w.stage_calls] == ["check-input", "plan", "release", "stick"], w.stage_calls
        assert result["stick"]["shim"]["version"] == "1.0+syn" and result["stick"]["grub"]["version"] == "1+2.0+syn"
        assert result["stick"]["bytes"] == sum(p["sectors"] for p in result["stick"]["partitions"]) * 512 + 2 * 1024 ** 2
        # The lines each control showed, a crypt hash never among them.
        seen = result["console_seen"]
        assert seen["no-newc"][-1].startswith(pv.STICK_NOT_FOUND) and seen["no-answer"][0] == pv.STICK_FOUND
        assert seen["install"] == [pv.STICK_FOUND] and seen["default"][0].startswith("Kernel command line: BOOT_IMAGE"), seen
        out, kept = stick_artifacts(result)
        report = (out / "report.md").read_text()
        assert "**The single stick**" in report and f"`{pv.STICK_FOUND}`" in report and "shim 1.0+syn" in report, report
        assert "$y$" not in report and "Installation result (doku.installation-result/1): passed" in report
        # The stick is a disk the installer sees here: assumption 3 has checks (#1236 comment 5284), in result and report.
        states = {a["id"]: a["state"] for a in result["assumptions"]}
        assert states[3] == "partly proven" and states[4] == "proven", states
        assert "| 3 | the installation stick is never a candidate disk | partly proven | the stick is a QEMU USB" in report
        assert result["teardown"] == {"status": "ok", "destroyed": True, "generated": "removed", "work_directory": "clean",
                                      "error": None, "checks": {"vmid_absent": True}, "stick_leftovers": "none"}, result["teardown"]
        # Nothing of the sticks is kept: no image, no release, no answer; the password in no file; root's only.
        assert not [k for k in kept if k.endswith((".img", ".iso", "answer.toml")) or k.startswith("install/release")], kept
        assert {"console-stick-no-newc.txt", "console-stick-no-answer.txt", "console-stick-install.txt",
                "console-stick-default.txt", "negative-stick-no-answer-screen.png", "negative-stick-no-newc-screen.png",
                "installation-result.json", "install/lab-disp-02-stick.json", "report.md"} <= kept, kept
        generated = w.stage_calls[0][1]
        for path in out.rglob("*"):
            if path.is_file():
                assert generated.encode() not in path.read_bytes(), path
                assert stat.S_IMODE(path.stat().st_mode) & 0o077 == 0, path
        # The kept console is filtered as the report's lines (security review, finding 6): the crypt hash line is gone.
        console = (out / "console-stick-install.txt").read_text()
        assert pv.STICK_FOUND in console and "$y$" not in console and "password" not in console, console
        assert not w.local and w.args is None and w.run_object.password is None
        assert w.leftovers_read == 2, "the leftovers read before the run and after the destroy"


def test_single_stick_failures():
    # (d) fails: the flag is not cleared, the default boot starts the installer again: no live prompt, the installer's
    # line, the installed disk rewritten; the stick still removed and the leftovers read.
    with install_world(StickWorld) as w:
        w.flag_clears, w.install_seconds = False, 300
        code, result = single_stick(w)
        assert code == dv.EXIT_VERIFY and result["status"] == "failed", result.get("error")
        failed = sorted(k for k, v in result["checks"].items() if not v["ok"])
        assert failed == ["stick.default.live_reached", "stick.default.no_installer", "stick.default.target_unchanged"], failed
        assert "the installer started" in result["checks"]["stick.default.no_installer"]["detail"]
        assert {a["id"]: a["state"] for a in result["assumptions"]}[3] == "failed", "the stick no longer boots its live system"
        assert result["checks"]["stick.default.live_reached"]["detail"] == \
            f"no live system's prompt within {pv.LIVE_BOOT_WAIT} s (console-stick-default.txt)", "a fixed text, no console"
        assert [s[0] for s in w.scripts][-len(STICK_TEARDOWN):] == STICK_TEARDOWN and not w.local
        assert result["teardown"]["status"] == "ok" and result["teardown"]["stick_leftovers"] == "none"
    # The same with --keep-on-failure: the VM kept, its args removed (pending), every image removed, the leftovers read.
    with install_world(StickWorld) as w:
        w.flag_clears, w.install_seconds = False, 300
        code, result = single_stick(w, keep=True)
        assert code == dv.EXIT_VERIFY and result["teardown"]["status"] == "kept", result["teardown"]
        assert result["teardown"]["generated"] == "removed" and "qm stop 902" in result["teardown"]["stick"]
        assert [s[0] for s in w.scripts][-3:] == ["unstick", "free-stick", "stick-leftovers"] and not w.local
        assert "qm stop 902" in result["leftovers"], result["leftovers"]
    # Something left on the host after the destroy: the teardown fails and says what.
    with install_world(StickWorld) as w:
        w.leftover = "args on VM 903"
        code, result = single_stick(w)
        assert code == dv.EXIT_ERROR and result["teardown"]["status"] == "failed", result["teardown"]
        assert "leftovers on pve-lab: args on VM 903" in result["leftovers"], result["leftovers"]
    # Too little space where the run works (run 2 of #1236): refused before anything is leased or read on pve-lab, with
    # what it needs; the same with an image still to fetch, counted at its estimate.
    with install_world(StickWorld) as w:
        iso, live = w.source.stat().st_size, w.live.stat().st_size
        release = iso + pv.RELEASE_EXTRA
        need = release + pv.sticks.layout(release, live)[1] + pv.SPACE_MARGIN
        w.free = need - 1
        code, result = single_stick(w)
        assert code == dv.EXIT_GUARD and "refused before anything is leased" in result["error"], result.get("error")
        assert f"the release {release / pv.GIB:.1f} GiB" in result["error"] and "to fetch" not in result["error"]
        assert not w.scripts and not w.events and "up" not in result, (w.scripts, w.events)
    with install_world(StickWorld) as w:
        w.free = need
        code, result = single_stick(w)
        assert code == 0, result.get("error")
    with install_world(StickWorld) as w:
        w.cached, w.free = {"iso": iso, "live": None}, need
        code, result = single_stick(w)
        total = release + pv.sticks.layout(release, pv.LIVE_ESTIMATE)[1] + pv.LIVE_ESTIMATE + pv.SPACE_MARGIN
        assert code == dv.EXIT_GUARD and f"the images to fetch {pv.LIVE_ESTIMATE / pv.GIB:.1f} GiB" in result["error"] \
            and f"it needs {total / pv.GIB:.1f} GiB" in result["error"], result.get("error")
        assert not w.scripts and not w.events
    # Leftovers of an earlier (killed) run on pve-lab: refused before anything is leased (security review, finding 4).
    with install_world(StickWorld) as w:
        w.leftover_before = "image doku-validation-903-stick-install.img"
        code, result = single_stick(w)
        assert code == dv.EXIT_GUARD and "stick leftovers (image doku-validation-903" in result["error"], result.get("error")
        assert [s[0] for s in w.scripts] == ["stick-leftovers"] and "up" not in result and not w.events, (w.scripts, w.events)
    # unstick refused (finding 1): free-stick is still called, the images leave local, both outcomes reported.
    with install_world(StickWorld) as w:
        w.unstick_fails = True
        code, result = single_stick(w)
        assert [s[0] for s in w.scripts][-3:] == ["unstick", "free-stick", "stick-leftovers"] and not w.local, w.scripts
        assert result["teardown"]["status"] == "failed" and result["teardown"]["generated"].startswith("not removed: args: "), \
            result["teardown"]
        assert "images" not in result["teardown"]["generated"], "the images were removed"
    # SIGHUP (a closed terminal) while the stick's args are set: torn down as after Ctrl-C, the handler restored.
    with install_world(StickWorld) as w:
        w.hangup_on = "stick-no-answer"
        before = signal.getsignal(signal.SIGHUP)
        code, result = single_stick(w)
        assert code == dv.EXIT_ERROR and "interrupted (signal" in result["error"], result.get("error")
        assert [s[0] for s in w.scripts][-len(STICK_TEARDOWN):] == STICK_TEARDOWN and not w.local and w.args is None
        assert result["teardown"]["status"] == "ok" and signal.getsignal(signal.SIGHUP) == before
    # Interrupted during an upload: the stop removes the args, every stick of this VM goes, the work directory is clean.
    with install_world(StickWorld) as w:
        w.put_interrupt = "no-answer"
        code, result = single_stick(w)
        assert code == dv.EXIT_ERROR and "interrupted" in result["error"], result.get("error")
        assert [s[0] for s in w.scripts][-len(STICK_TEARDOWN):] == STICK_TEARDOWN and not w.local
        out, kept = stick_artifacts(result)
        assert result["teardown"]["status"] == "ok" and not [k for k in kept if k.endswith(".img")], kept
    # The root password in the stick image: refused before anything is uploaded.
    with install_world(StickWorld) as w:
        w.tamper = "stick-password"
        code, result = single_stick(w)
        assert code == dv.EXIT_VERIFY and not result["checks"]["stick.no_plain_password"]["ok"], result["checks"]
        # The install stick is made after the two controls (one image at a time): they ran; it was never uploaded.
        assert [s[2] for s in w.scripts if s[0] == "put-stick"] == ["no-newc", "no-answer"], w.scripts
        assert result["teardown"]["generated"] == "removed" and not w.local
        out, kept = stick_artifacts(result)
        assert not [k for k in kept if k.endswith(".img")], kept


STICK_FAKES = {
    **INSTALL_FAKES,
    # pvesm path answers $STATE/path-answer when there (a path of another shape), fails with $STATE/path-fails.
    "pvesm": INSTALL_FAKES["pvesm"].replace('  path) echo "$STATE/local/${2##*/}" ;;',
                                            '  path) [ -e "$STATE/path-fails" ] && exit 2; if [ -e "$STATE/path-answer" ]; then '
                                            'cat "$STATE/path-answer"; else echo "$STATE/local/${2##*/}"; fi ;;'),
    # stat -c '%u %a': the test's own files stand for root's ($STATE/foreign-owner: another user's).
    "stat": r"""#!/bin/bash
if [ "$1" = -c ] && [ "$2" = "%u %a" ]; then
  read -r u a < <(/usr/bin/stat -c '%u %a' "${@:3}")
  if [ -e "$STATE/foreign-owner" ]; then u=1000; elif [ "$u" = "$(id -u)" ]; then u=0; fi
  echo "$u $a"; exit 0
fi
exec /usr/bin/stat "$@"
""",
}


def test_stick_host_scripts():
    """The stick's host scripts (the lead's conditions, #1236 comment 5167): their refusals before any Proxmox command;
    one `args` template with the run's own image path; `args` removed at every stop; the leftovers read."""
    bash = shutil.which("bash")
    lease = UP["lease"]
    assert pv.STICK_ARGS.count("{") == 1 and "{path}" in pv.STICK_ARGS, "one variable: the image's path"
    assert [n for n, t in pv.HOST_SCRIPTS.items() if "--args" in t] == ["boot-stick", "boot-nvme", "boot-media"], \
        "only these set args"
    refused = {
        "put-stick": [["903x", "install", "a" * 64, "10"], ["902", "other", "a" * 64, "10"], ["902", "install", "A" * 64, "10"],
                      ["902", "install", "a" * 64, "0"], ["120", "install", "a" * 64, "10"], ["902", "../install", "a" * 64, "10"]],
        "boot-stick": [["902", lease, "other"], ["100", lease, "install"], ["902", "x", "install"], ["902", lease, "install;x"]],
        "unstick": [["100", lease], ["902", "x"]],
        "free-stick": [["100"], ["902", "x"], ["902", "install; reboot"]],
    }
    for name, argvs in refused.items():
        for argv in argvs:
            done = subprocess.run([bash, "-c", pv.HOST_SCRIPTS[name], "host", *argv], capture_output=True, text=True,
                                  timeout=30, env={"PATH": "/nonexistent"}, input="")
            assert done.returncode == 2 and done.stderr.startswith("refused"), (name, argv, done.returncode, done.stderr)

    with tempfile.TemporaryDirectory() as base:
        state, bin_dir = Path(base) / "state", Path(base) / "bin"
        bin_dir.mkdir()
        for name, text in STICK_FAKES.items():
            (bin_dir / name).write_text(text)
            (bin_dir / name).chmod(0o755)

        def host(script, *args, config=CONFIG, status="stopped", data=b"", local=(), marks=(), avail=None, text=None,
                 link=None, path_answer=None):
            shutil.rmtree(state, ignore_errors=True)
            (state / "local").mkdir(parents=True)
            (state / "conf").mkdir()
            (state / "config").write_text(config)
            (state / "status").write_text(status + "\n")
            (state / "log").write_text("")
            for mark in marks:
                (state / mark).write_text("")
            if avail is not None:
                (state / "avail").write_text(f"{avail}\n")
            for name, mode in local:
                (state / "local" / name).write_bytes(b"x")
                (state / "local" / name).chmod(mode)
            if link is not None:
                (state / "local" / image_name).symlink_to(link)
            if path_answer is not None:
                (state / "path-answer").write_text(path_answer)
            env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "STATE": str(state), "TMPDIR": base}
            done = subprocess.run([bash, "-c", text or pv.HOST_SCRIPTS[script], "host", *args], capture_output=True,
                                  input=data, timeout=60, env=env)
            return (done.returncode, done.stdout.decode(), done.stderr.decode(), (state / "log").read_text().splitlines(),
                    sorted(p.name for p in (state / "local").iterdir()))

        image_name = "doku-validation-902-stick-install.img"
        path = lambda name=image_name: f"{state}/local/{name}"  # noqa: E731
        args_of = lambda name=image_name: pv.STICK_ARGS.format(path=path(name))  # noqa: E731
        # put-stick: stored sparse under this VM's and case's name after its size and SHA-256 matched; root's only.
        data = b"\0" * (8 * 1024 ** 2) + b"synthetic stick"
        sha = hashlib.sha256(data).hexdigest()
        code, out, err, log, files = host("put-stick", "902", "install", sha, str(len(data)), data=data)
        assert code == 0 and out.strip() == "stored" and files == [image_name], (err, files)
        stored = (state / "local" / image_name)
        assert stored.read_bytes() == data and stat.S_IMODE(stored.stat().st_mode) == 0o600
        assert stored.stat().st_blocks * 512 < 1024 ** 2, "written sparse"
        for wrong_sha, size, words in (("b" * 64, len(data), "SHA-256"), (sha, len(data) + 1, "bytes, not")):
            code, out, err, log, files = host("put-stick", "902", "install", wrong_sha, str(size), data=data)
            assert code == 1 and words in err and files == [], (wrong_sha, size, err, files)
        for avail in (len(data) + pv.UPLOAD_MARGIN - 1, "n/a"):
            code, out, err, log, files = host("put-stick", "902", "install", sha, str(len(data)), data=data, avail=avail)
            assert code == 2 and err.startswith("refused") and files == [], (avail, err, files)
        # boot-stick: the fixed template with this VM's image, read back, then the order scsi1 and the start.
        code, out, err, log, files = host("boot-stick", "902", lease, "install", local=((image_name, 0o600),))
        assert code == 0 and log[-5:] == [f"qm set 902 --args {args_of()}", "qm config 902", "qm set 902 --boot order=scsi1",
                                          "qm config 902", "qm start 902"], (err, log)
        assert f"args: {args_of()}\n" in (state / "config").read_text()
        cdrom = CONFIG + "sata0: local:iso/doku-validation-902-install.iso,media=cdrom\n"
        for kwargs, words in (({}, "not a stored stick"), ({"local": ((image_name, 0o644),)}, "root's only"),
                              ({"local": ((image_name, 0o600),), "marks": ("foreign-owner",)}, "root's only"),
                              ({"local": ((image_name, 0o600),), "config": CONFIG + "args: -device foo\n"}, "already has args"),
                              ({"local": ((image_name, 0o600),), "config": cdrom}, "CD-ROM"),
                              ({"local": ((image_name, 0o600),), "status": "running"}, "not stopped"),
                              ({"local": ((image_name, 0o600),), "config": CONFIG.replace("tags: disposable;terraform", "tags: x")},
                               "no disposable tag")):
            code, out, err, log, files = host("boot-stick", "902", lease, "install", **kwargs)
            assert code == 2 and words in err and not [line for line in log if line.startswith(("qm set", "qm start"))], \
                (words, err, log)
        code, out, err, log, files = host("boot-stick", "902", "0000aaaa-another-lease", "install", local=((image_name, 0o600),))
        assert code == 2 and "not lease" in err
        target = Path(base) / "elsewhere.img"
        target.write_bytes(b"x")
        target.chmod(0o600)
        code, out, err, log, files = host("boot-stick", "902", lease, "install", link=target)
        assert code == 2 and "not a stored stick" in err and "qm start 902" not in log, "a symbolic link is not the stick"
        code, out, err, log, files = host("boot-stick", "902", lease, "no-answer", local=((image_name, 0o600),))
        assert code == 2 and "not a stored stick" in err, "only the case's own image"
        code, out, err, log, files = host("boot-stick", "902", lease, "install", local=((image_name, 0o600),),
                                          marks=("args-mangled",))
        assert code == 3 and "not the stick's" in err and "qm start 902" not in log, (err, log)
        # Every stop and detach removes exactly this VM's stick args; any other args are refused, never removed.
        stick_config = CONFIG + f"args: {args_of()}\n"
        for script, status in (("stop", "running"), ("detach", "stopped")):
            code, out, err, log, files = host(script, "902", lease, config=stick_config, status=status)
            assert code == 0 and "qm set 902 --delete args" in log and "args:" not in (state / "config").read_text(), (script, err)
        for other in ("-device foo", pv.STICK_ARGS.format(path=path("doku-validation-903-stick-install.img"))):
            code, out, err, log, files = host("stop", "902", lease, config=CONFIG + f"args: {other}\n", status="running")
            assert code == 2 and "not this run's stick" in err and "qm set 902 --delete args" not in log, (other, err)
        code, out, err, log, files = host("unstick", "902", lease, config=stick_config, status="running")
        assert code == 0 and out.strip() == "done" and "args:" not in (state / "config").read_text(), err
        code, out, err, log, files = host("boot-disk", "902", lease, "scsi1", config=stick_config)
        assert code == 2 and "still has args" in err and "qm start 902" not in log
        # free-stick: this VM's images and a partial upload; another VM's stay; a failed removal is never done.
        other = ("doku-validation-903-stick-install.img", 0o600)
        code, out, err, log, files = host("free-stick", "902", local=((image_name, 0o600), other,
                                          ("doku-validation-902-stick-no-newc.img.partial", 0o600)))
        assert code == 0 and out.split("\n")[-2] == "done" and files == [other[0]], (out, files)
        code, out, err, log, files = host("free-stick", "902", "no-newc", local=((image_name, 0o600),))
        assert code == 0 and out.split() == ["done"] and files == [image_name], (out, files)
        # stick-leftovers: args on any VM of the range, any stick image (the configuration directory a stand-in here).
        text = pv.HOST_SCRIPTS["stick-leftovers"].replace("/etc/pve/qemu-server", f"{state}/conf")
        assert text != pv.HOST_SCRIPTS["stick-leftovers"]
        code, out, err, log, files = host("stick-leftovers", text=text)
        assert code == 0 and out == "none\n", (out, err)
        shutil.rmtree(state, ignore_errors=True)
        code, out, err, log, files = host("stick-leftovers", text=text.replace("found=0\n", f"found=0\necho 'args: x' > {state}/conf/903.conf\n", 1),
                                          local=(("doku-validation-904-stick-no-answer.img.partial", 0o600),))
        assert code == 0 and out.splitlines() == ["args on VM 903", "image doku-validation-904-stick-no-answer.img.partial"], out
        # It answers `none` only when it could look (security review, finding 2): without the configuration directory
        # (pmxcfs not mounted), with pvesm path failing or answering another shape, it fails.
        code, out, err, log, files = host("stick-leftovers", text=text.replace(f"{state}/conf", f"{state}/absent"))
        assert code == 2 and "is not there" in err and "none" not in out, (code, out, err)
        for kwargs in ({"marks": ("path-fails",)}, {"path_answer": ""}, {"path_answer": "relative/doku-validation-901-stick-install.img"},
                       {"path_answer": f"{base}/nowhere/doku-validation-901-stick-install.img"},
                       {"path_answer": f"{base}/another-file.img", "local": (("doku-validation-903-stick-install.img", 0o600),)}):
            code, out, err, log, files = host("stick-leftovers", text=text, **kwargs)
            assert code != 0 and "none" not in out, (kwargs, code, out, err)
        # The path pattern (condition 1's guard): a path with a comma, an empty one, another file's: refused before
        # `args` are set, an upload is written or a file removed.
        for answer in (f"{state}/local/a,b/{image_name}", "", f"{state}/local/doku-validation-902-stick-install.iso",
                       f"{state}/local/doku-validation-903-stick-install.img"):
            code, out, err, log, files = host("boot-stick", "902", lease, "install", local=((image_name, 0o600),),
                                              path_answer=answer)
            assert code == 2 and "refused: stick path" in err and not [l for l in log if l.startswith(("qm set", "qm start"))], \
                (answer, err, log)
            code, out, err, log, files = host("put-stick", "902", "install", sha, str(len(data)), data=data, path_answer=answer)
            assert code == 2 and "refused: stick path" in err and files == [], (answer, err, files)
            code, out, err, log, files = host("free-stick", "902", local=((image_name, 0o600),), path_answer=answer)
            assert code == 2 and files == [image_name] and not [l for l in log if l.startswith("pvesm free")], (answer, err)
            code, out, err, log, files = host("unstick", "902", lease, config=stick_config, status="running",
                                              path_answer=answer)
            assert code == 2 and "qm set 902 --delete args" not in log, (answer, err, log)
        # OWNED in unstick: another lease's VM keeps its args.
        code, out, err, log, files = host("unstick", "902", "0000aaaa-another-lease", config=stick_config, status="running")
        assert code == 2 and "not lease" in err and "qm set 902 --delete args" not in log, (err, log)
        # A `qm config` that fails is never read as "no args", "no CD-ROM" or "removed" (finding 5): whichever one read
        # fails, a boot script starts nothing and a stop, detach or unstick does not end 0.
        cases = [("boot-disk", ("scsi1",), {}, "start"), ("boot-stick", ("install",), {}, "start"),
                 ("boot-image", (ISO,), {}, "start"),
                 ("stop", (), {"config": stick_config, "status": "running"}, "exit"),
                 ("detach", (), {"config": stick_config + "sata0: " + ISO + ",media=cdrom\n"}, "exit"),
                 ("unstick", (), {"config": stick_config, "status": "running"}, "exit")]
        for script, extra, kwargs, outcome in cases:
            log = host(script, "902", lease, *extra, local=((image_name, 0o600),), **kwargs)[3]
            reads = log.count("qm config 902")
            assert reads >= 2 and (outcome == "exit" or "qm start 902" in log), (script, log)
            for at in range(1, reads + 1):
                code, out, err, log, files = host(script, "902", lease, *extra, local=((image_name, 0o600),),
                                                  marks=(f"config-fails-at-{at}",), **kwargs)
                assert code != 0 and "qm start 902" not in log, (script, at, code, log)


def test_stage_detail():
    """A failed stage's detail in the report is its own refusal line, not the assistant's output before it (run 1 of
    #1236: the stop note quoted xorriso's lines with `?` for their ends)."""
    raw = ("Error: reading /.disk/info to identify ISO: Error extracting \"/.disk/info\"\n"
           "libburn : SORRY : Read start address 882848s larger than number of readable blocks 835840\n"
           "refused: an earlier refusal\nrefused: the assistant failed: no release is kept\n")
    assert pv.stage_detail(raw) == "the assistant failed: no release is kept"
    assert pv.stage_detail("libburn : SORRY : something\nTraceback …\n") == "no refusal line from the stage; its output is in the log"
    assert pv.stage_detail("refused: " + "x" * 400 + "\x1b[31m\n") == "x" * 300
    assert "\x1b" not in pv.stage_detail("refused: bad \x1b[31mcolour\n")


def test_secret_lines():
    """Each half of SECRET_LINE drops a line on its own (security review: the one test line matched both), and the
    run's password in a line drops it too; a line of interest without either stays."""
    typed = "SYN-typed-0001"  # stands for the run's generated password
    cases = [("root-password-hashed = see the answer", True), ("hash $6$saltsalt$abcdef", True), ("$y$j9T$synthetic", True),
             ("$2b$12$synthetic", True), (f"answer: typed {typed}", True),
             ("found proxmox ISO image inside initrd image", False), ("fetch-answer: no answer file", False)]
    for line, dropped in cases:
        assert pv.secret(line, typed) is dropped, line
        assert (pv.seen_lines(line, typed) == []) is dropped, line
        assert (pv.without_secrets(f"before\n{line}\nafter", typed) == "before\nafter") is dropped, line
    assert not pv.SECRET_LINE.search("found proxmox ISO image") and pv.SECRET_LINE.search("PASSWORD")


PROTECT_CONFIG = CONFIG + "".join(f"scsi{n}: local-lvm:vm-902-disk-{n},size={gb}G\n" for n, gb in ((1, 32), (2, 32), (3, 4), (4, 4)))


def test_nvme_host_scripts():
    """The NVMe disks of the storage-protection machine (#1236 increment 2; the lead's decision 2, comment 5322), under
    the stick's rules: fixed templates, one per slot; the image paths derived and checked by pattern; sparse images with
    the free space checked for their whole size; `args` read back before every start; every stop removes exactly one
    of the allowed combinations and refuses any other; the images read by the leftovers check."""
    bash = shutil.which("bash")
    lease = UP["lease"]
    assert pv.NVME_ARGS.count("{path}") == 1 and set(re.findall(r"\{(\w+)\}", pv.NVME_ARGS)) == {"path", "slot"}
    assert "serial=DOKUSYN-NVME-{slot}" in pv.NVME_ARGS and pv.NVME_SLOTS == {1: 15 * 1024 ** 3, 2: 2 * 1024 ** 3}
    refused = {
        "boot-nvme": [["902", lease, "other"], ["100", lease, "debian"], ["902", "x", "debian"], ["902", lease, "debian;x"]],
        "make-nvme": [["100", lease], ["902", "x"], ["902;x", lease]],
        "free-nvme": [["100"], ["902x"], ["90"]],
        "sha256-nvme": [["100", "1"], ["902", "3"], ["902", "1", "0"], ["902", "1", "x"], ["902", "1;x"]],
        "boot-stick": [["902", lease, "install", "other"], ["902", lease, "install", "nvme;x"]],
    }
    for name, argvs in refused.items():
        for argv in argvs:
            done = subprocess.run([bash, "-c", pv.HOST_SCRIPTS[name], "host", *argv], capture_output=True, text=True,
                                  timeout=30, env={"PATH": "/nonexistent"}, input="")
            assert done.returncode == 2 and done.stderr.startswith("refused"), (name, argv, done.returncode, done.stderr)

    with tempfile.TemporaryDirectory() as base:
        state, bin_dir = Path(base) / "state", Path(base) / "bin"
        bin_dir.mkdir()
        for name, text in STICK_FAKES.items():
            (bin_dir / name).write_text(text)
            (bin_dir / name).chmod(0o755)

        def host(script, *args, config=PROTECT_CONFIG, status="stopped", local=(), marks=(), avail=None, text=None,
                 links=(), path_answer=None, free_fails=(), sparse=(), data=b""):
            shutil.rmtree(state, ignore_errors=True)
            (state / "local").mkdir(parents=True)
            (state / "conf").mkdir()
            for name, mode in local:
                (state / "local" / name).write_bytes(b"x")
                (state / "local" / name).chmod(mode)
            for name, size, written in sparse:  # a sparse image of `size` bytes with its first `written` bytes written
                with open(state / "local" / name, "wb") as handle:
                    handle.write(b"\1" * written)
                    handle.truncate(size)
                (state / "local" / name).chmod(0o600)
            for name, target in links:
                (state / "local" / name).symlink_to(target)
            (state / "config").write_text(config)
            (state / "status").write_text(status + "\n")
            (state / "log").write_text("")
            for mark in marks:
                (state / mark).write_text("")
            if avail is not None:
                (state / "avail").write_text(f"{avail}\n")
            if path_answer is not None:
                (state / "path-answer").write_text(path_answer)
            if free_fails:
                (state / "free-fails").write_text("".join(f"{name}\n" for name in free_fails))
            env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "STATE": str(state), "TMPDIR": base}
            done = subprocess.run([bash, "-c", text or pv.HOST_SCRIPTS[script], "host", *args], capture_output=True,
                                  timeout=60, env=env, input=data)
            return (done.returncode, done.stdout.decode(), done.stderr.decode(), (state / "log").read_text().splitlines(),
                    sorted(p.name for p in (state / "local").iterdir()))

        nvme = {n: f"doku-validation-902-nvme-{n}.img" for n in (1, 2)}

        # put-stick counts this VM's NVMe images' unwritten part as taken (review of comment 5378, finding 6).
        stick = "doku-validation-902-stick-install.img"
        data = b"\0" * (4 * 1024 ** 2) + b"synthetic stick"
        sha = hashlib.sha256(data).hexdigest()
        images = ((nvme[1], 64 * 1024 ** 2, 1024 ** 2), (nvme[2], 32 * 1024 ** 2, 0))
        unwritten = sum(size for _, size, _ in images) - 1024 ** 2
        for avail, ok in ((len(data) + pv.UPLOAD_MARGIN + unwritten, True), (len(data) + pv.UPLOAD_MARGIN + unwritten - 1, False)):
            code, out, err, log, files = host("put-stick", "902", "install", sha, str(len(data)), data=data, avail=avail,
                                              sparse=images)
            if ok:
                assert code == 0 and out.strip() == "stored", (avail, err)
            else:
                assert code == 2 and "this VM's NVMe images" in err and stick not in files, (avail, err, files)
        code, out, err, log, files = host("put-stick", "902", "install", sha, str(len(data)), data=data,
                                          avail=len(data) + pv.UPLOAD_MARGIN)  # no images: the stick and the margin
        assert code == 0, err
        other = (("doku-validation-903-nvme-1.img", 64 * 1024 ** 2, 0),)  # another VM's images are not this run's
        code, out, err, log, files = host("put-stick", "902", "install", sha, str(len(data)), data=data,
                                          avail=len(data) + pv.UPLOAD_MARGIN, sparse=other)
        assert code == 0, err
        code, out, err, log, files = host("put-stick", "902", "install", sha, str(len(data)), data=data,
                                          links=((nvme[1], "/nonexistent"),))
        assert code == 2 and "is a link" in err and stick not in files, err
        stick = "doku-validation-902-stick-install.img"
        path = lambda name: f"{state}/local/{name}"  # noqa: E731
        reversed_ = pv.NVME_ARGS.format(path=path(nvme[2]), slot=2) + " " + pv.NVME_ARGS.format(path=path(nvme[1]), slot=1)
        both = lambda boot="", vm="902": (pv.NVME_ARGS.format(path=path(f"doku-validation-{vm}-nvme-1.img"), slot=1) + boot + " "  # noqa: E731
                                          + pv.NVME_ARGS.format(path=path(f"doku-validation-{vm}-nvme-2.img"), slot=2))
        stored = tuple((name, 0o600) for name in nvme.values())
        elsewhere = Path(base) / "elsewhere.img"  # a link to a file that is root's only by itself: still refused
        elsewhere.write_bytes(b"x")
        elsewhere.chmod(0o600)
        started = lambda log: [line for line in log if line.startswith(("qm set", "qm start"))]  # noqa: E731

        # make-nvme: both images, blank, sparse, root's only, of their fixed sizes; only on the storage-protection shape.
        code, out, err, log, files = host("make-nvme", "902", lease)
        assert code == 0 and out.strip() == "made" and files == sorted(nvme.values()), (err, files)
        for n, name in nvme.items():
            made = state / "local" / name
            assert made.stat().st_size == pv.NVME_SLOTS[n] and made.stat().st_blocks == 0 and stat.S_IMODE(made.stat().st_mode) == 0o600
        total = sum(pv.NVME_SLOTS.values())
        for kwargs, words in (({"config": CONFIG}, "not a storage-protection machine"),
                              ({"local": ((nvme[2], 0o600),)}, "exists"),
                              ({"links": ((nvme[1], Path(base) / "elsewhere"),)}, "exists"),
                              ({"avail": total + pv.UPLOAD_MARGIN - 1}, "bytes free"),
                              ({"avail": "n/a"}, "no free space read"),
                              ({"config": CONFIG.replace("tags: disposable;terraform", "tags: x")}, "no disposable tag")):
            code, out, err, log, files = host("make-nvme", "902", lease, **kwargs)
            assert code == 2 and words in err, (kwargs, err)
            assert not [f for f in files if f not in dict(kwargs.get("local", ())) and f not in dict(kwargs.get("links", ()))], files
        code, out, err, log, files = host("make-nvme", "902", lease, avail=total + pv.UPLOAD_MARGIN)
        assert code == 0, err

        # boot-nvme: both disks by the fixed templates, read back, then the order scsi0 and the start.
        twin = both().replace("serial=DOKUSYN-NVME-2", "serial=drive-scsi2")
        for mode, args in (("debian", both()), ("installed", both(pv.NVME_BOOT)), ("reversed", reversed_), ("twin", twin)):
            code, out, err, log, files = host("boot-nvme", "902", lease, mode, local=stored)
            assert code == 0 and log[-5:] == [f"qm set 902 --args {args}", "qm config 902", "qm set 902 --boot order=scsi0",
                                              "qm config 902", "qm start 902"], (mode, err, log)
        cdrom = PROTECT_CONFIG + "sata0: local:iso/doku-validation-902-install.iso,media=cdrom\n"
        for kwargs, words in (({}, "not a stored NVMe image"), ({"local": stored[:1]}, "not a stored NVMe image"),
                              ({"local": ((nvme[1], 0o644), (nvme[2], 0o600))}, "root's only"),
                              ({"local": stored, "marks": ("foreign-owner",)}, "root's only"),
                              ({"local": stored[1:], "links": ((nvme[1], elsewhere),)}, "not a stored NVMe image"),
                              ({"local": stored, "config": CONFIG}, "not a storage-protection machine"),
                              ({"local": stored, "config": PROTECT_CONFIG + "args: -device foo\n"}, "already has args"),
                              ({"local": stored, "config": cdrom}, "CD-ROM"),
                              ({"local": stored, "status": "running"}, "not stopped")):
            code, out, err, log, files = host("boot-nvme", "902", lease, "debian", **kwargs)
            assert code == 2 and words in err and not started(log), (kwargs, words, err, log)
        code, out, err, log, files = host("boot-nvme", "902", lease, "debian", local=stored, marks=("args-mangled",))
        assert code == 3 and "not its NVMe disks'" in err and "qm start 902" not in log, (err, log)

        # boot-stick with `nvme`: the stick's template, then both disks; the same conditions as boot-nvme.
        with_stick = pv.STICK_ARGS.format(path=path(stick)) + " " + both()
        code, out, err, log, files = host("boot-stick", "902", lease, "install", "nvme", local=((stick, 0o600), *stored))
        assert code == 0 and log[-5:] == [f"qm set 902 --args {with_stick}", "qm config 902", "qm set 902 --boot order=scsi1",
                                          "qm config 902", "qm start 902"], (err, log)
        for kwargs, words in (({"local": ((stick, 0o600),)}, "not a stored NVMe image"),
                              ({"local": ((stick, 0o600), *stored), "config": CONFIG}, "not a storage-protection machine")):
            code, out, err, log, files = host("boot-stick", "902", lease, "install", "nvme", **kwargs)
            assert code == 2 and words in err and not started(log), (kwargs, err, log)
        code, out, err, log, files = host("boot-stick", "902", lease, "install", local=((stick, 0o600), *stored))
        assert code == 0 and f"qm set 902 --args {pv.STICK_ARGS.format(path=path(stick))}" in log, "without nvme: the stick alone"

        # Every stop removes exactly one allowed combination; any other `args` are refused and stay.
        assert reversed_.index("DOKUSYN-NVME-2") < reversed_.index("DOKUSYN-NVME-1") and reversed_ != both()
        for allowed in (both(), both(pv.NVME_BOOT), reversed_, twin, with_stick, pv.STICK_ARGS.format(path=path(stick))):
            for script, status in (("stop", "running"), ("detach", "stopped"), ("unstick", "running")):
                code, out, err, log, files = host(script, "902", lease, config=PROTECT_CONFIG + f"args: {allowed}\n", status=status)
                assert code == 0 and "qm set 902 --delete args" in log and "args:" not in (state / "config").read_text(), (script, allowed, err)
        for other in (both(vm="903"), both(pv.NVME_BOOT).replace("dokunvme1,bootindex=1", "dokunvme1") + ",bootindex=1",
                      both() + " " + pv.STICK_ARGS.format(path=path(stick)), pv.NVME_ARGS.format(path=path(nvme[1]), slot=1),
                      both().replace("serial=DOKUSYN-NVME-2", "serial=OTHER"), both() + " -device foo",
                      pv.STICK_ARGS.format(path=path(stick)) + " " + reversed_, reversed_ + pv.NVME_BOOT,
                      both().replace("serial=DOKUSYN-NVME-1", "serial=drive-scsi2"), twin.replace("drive-scsi2", "drive-scsi3")):
            code, out, err, log, files = host("stop", "902", lease, config=PROTECT_CONFIG + f"args: {other}\n", status="running")
            assert code == 2 and "not this run's stick" in err and "qm set 902 --delete args" not in log, (other, err)
        code, out, err, log, files = host("boot-disk", "902", lease, "scsi1", config=PROTECT_CONFIG + f"args: {both()}\n")
        assert code == 2 and "still has args" in err and "qm start 902" not in log
        # A path of another shape refuses every script that derives it, before `args` are set, an image made or removed.
        for answer in ("", f"{state}/local/a,b/{nvme[1]}", f"{state}/local/doku-validation-903-nvme-1.img", f"{state}/local/{nvme[1]}.iso"):
            for script, args in (("boot-nvme", ("902", lease, "debian")), ("make-nvme", ("902", lease)), ("free-nvme", ("902",)),
                                 ("stop", ("902", lease))):
                config = PROTECT_CONFIG + (f"args: {both()}\n" if script == "stop" else "")
                code, out, err, log, files = host(script, *args, local=stored, path_answer=answer, config=config, status="running" if script == "stop" else "stopped")
                assert code == 2 and "refused" in err and not started(log) and files == sorted(nvme.values()), (script, answer, err, log)
                assert not [line for line in log if line.startswith("pvesm free")], (script, answer)

        # sha256-nvme: an image's digest, whole or of its head, with the VM stopped; a link or a running VM refused.
        for args in (("902", "1"), ("902", "2", "1")):
            code, out, err, log, files = host("sha256-nvme", *args, local=stored)
            assert code == 0 and out == hashlib.sha256(b"x").hexdigest() + "\n", (args, out, err)
        for kwargs, words in (({"local": stored, "status": "running"}, "not stopped"),
                              ({"local": stored[1:], "links": ((nvme[1], elsewhere),)}, "not a stored NVMe image"),
                              ({"local": stored, "path_answer": f"{state}/local/doku-validation-903-nvme-1.img"}, "nvme path")):
            code, out, err, log, files = host("sha256-nvme", "902", "1", **kwargs)
            assert code == 2 and words in err and not out, (kwargs, err)

        # free-nvme: this VM's two images; another VM's stay; a failed removal is never `done`.
        other = ("doku-validation-903-nvme-1.img", 0o600)
        code, out, err, log, files = host("free-nvme", "902", local=(*stored, other))
        assert code == 0 and out.splitlines() == ["removed 1", "removed 2", "done"] and files == [other[0]], (out, files)
        code, out, err, log, files = host("free-nvme", "902", local=stored, free_fails=(nvme[1],))
        assert code == 1 and out.splitlines() == ["not removed 1", "removed 2"] and files == [nvme[1]], (code, out, files)
        # Only from a VM that is stopped or absent (review of comment 5378, finding 3): QEMU holds a running VM's images.
        for status in ("running", "paused"):
            code, out, err, log, files = host("free-nvme", "902", local=stored, status=status)
            assert code == 2 and "neither stopped nor absent" in err and files == sorted(nvme.values()), (status, err)
            assert not [line for line in log if line.startswith("pvesm free")], log
        code, out, err, log, files = host("free-nvme", "902", local=stored, marks=("absent",))
        assert code == 0 and out.splitlines() == ["removed 1", "removed 2", "done"] and not files, (code, out, err)
        # "Absent" is exactly the host's answer (round 2, finding 3): exit 2 and that sentence for this node, nothing else.
        absent = "Configuration file 'nodes/pve-lab/qemu-server/902.conf' does not exist"
        for answer, code_of in ((f"ipcc_send_rec[1] failed: Unknown error -1\n{absent}", 2), (f"{absent}\nmore", 2),
                                (absent.replace("pve-lab", "pve-core"), 2), (absent.replace("902", "903"), 2),
                                (absent, 1), (absent, 255), (f" {absent}", 2)):
            code, out, err, log, files = host("free-nvme", "902", local=stored, marks=("status-answer",),
                                              text="printf '%s' " + shlex.quote(answer) + ' > "$STATE/status-answer"; echo '
                                              + str(code_of) + ' > "$STATE/status-code"\n' + pv.HOST_SCRIPTS["free-nvme"])
            assert code == 2 and "neither stopped nor absent" in err and files == sorted(nvme.values()), (answer, code_of, err)
        code, out, err, log, files = host("free-nvme", "902", local=stored, marks=("status-answer",),
                                          text="printf '%s' " + shlex.quote(absent) + ' > "$STATE/status-answer"; echo 2 > '
                                          '"$STATE/status-code"\n' + pv.HOST_SCRIPTS["free-nvme"])
        assert code == 0 and not files, (code, err)
        code, out, err, log, files = host("free-nvme", "902", local=stored, marks=("config-fails-at-1",),
                                          text=pv.HOST_SCRIPTS["free-nvme"].replace('qm status "$vmid"', 'qm statusx "$vmid"'))
        assert code == 2 and "neither stopped nor absent" in err and files == sorted(nvme.values()), (code, err)

        # stick-leftovers reads the NVMe images too.
        text = pv.HOST_SCRIPTS["stick-leftovers"].replace("/etc/pve/qemu-server", f"{state}/conf")
        code, out, err, log, files = host("stick-leftovers", text=text, local=(("doku-validation-904-nvme-2.img", 0o600),))
        assert code == 0 and out.splitlines() == ["image doku-validation-904-nvme-2.img"], (out, err)
        code, out, err, log, files = host("stick-leftovers", text=text)
        assert code == 0 and out == "none\n", (out, err)


# ── The storage-protection run (#1236 increment 2) ───────────────────────────────────────────────────────────────

PROTECT_KINDS = {"blank": [], "ext4": ["ext4"], "rpool": ["gpt", "pmbr", "zfs_member"],
                 "dokuforeign": ["gpt", "pmbr", "zfs_member"], "pve": ["gpt", "pmbr", "vfat", "lvm2_member"],
                 "installed-ext4": ["gpt", "pmbr", "vfat", "lvm2_member"], "installed-zfs": ["gpt", "pmbr", "vfat", "zfs_member"]}
ZEROS = hashlib.sha256(bytes(pv.HEAD_BYTES)).hexdigest()


class ProtectWorld(World):
    """A storage-protection VM as one fake machine: each disk's metadata and the version of its bytes (its digests), the
    NVMe images and the order the host attaches them in, what Debian lists and the collector sees, the stick's
    installation onto the targets of the run's input."""

    def __init__(self, base, settings, settings_path, source):
        super().__init__(base)
        self.proxmox = InstallProxmox(self)
        self.d = dv.Deps(None, self.proxmox, None, base / "state", base / "known_hosts", sleep=self.clock.sleep,
                         clock=self.clock)
        self.settings, self.settings_path, self.source = settings, settings_path, source
        self.live, self.free, self.cached = base / "debian-live.iso", 1024 ** 4, None
        self.tamper, self.lease_moves_at_stage, self.leave_box = None, None, None
        self.engine_kwargs, self.stage_calls, self.run_object = [], [], None
        self.disks = {s: "blank" for s in pv.PROTECT_BYTES}
        self.version = {s: 0 for s in [pv.OS_SLOT, *pv.PROTECT_BYTES]}
        self.images, self.order, self.args = False, None, None  # the NVMe images; boot-nvme's mode; the VM's args
        self.boot, self.stops_at, self.install_seconds = "debian", None, 600
        self.local, self.tools = {}, None
        self.leftover, self.leftovers_read = "", 0
        # failure injections
        self.installer_writes, self.renames, self.collide, self.not_refused = set(), False, True, False
        self.dirty = set()  # disks whose first bytes are not zeros though no signature shows
        self.stripe, self.hidden, self.refusal_writes, self.order_ignored = False, set(), False, False
        self.refusal_touches, self.refusal_renames = set(), False  # what changes on the disks while a stage refuses
        self.tools_fail, self.unstick_running = False, 0  # the tools' installation fails; unstick on a running VM
        self.zfs_ready_calls, self.zfs_unloadable = 0, 0  # ZFS_READY calls; from which call ZFS cannot be loaded
        self.nvme_status_fails = False  # free-nvme refused while the VM exists (its status not read)
        self.leftovers_interrupt = False

    def tick(self):
        if self.stops_at is not None and self.clock() >= self.stops_at:
            self.stops_at, self.proxmox.status = None, "stopped"
            document = self.run_object.document
            serials = {pv.serial_of(s): s for s in pv.PROTECT_BYTES}
            targets = [serials[next(v for v in d["udev"].values() if v in serials)] for d in document["disks"]
                       if d["role"] == "target"]
            zfs = document["profile"] == pv.MIRROR
            for slot in targets:
                self.disks[slot] = "installed-zfs" if zfs else "installed-ext4"
                self.version[slot] += 1
            for slot in self.installer_writes:
                self.version[slot] += 1
            if self.renames:
                for slot, kind in self.disks.items():
                    if kind in ("rpool", "pve"):
                        self.disks[slot] = f"{kind}-OLD"
                        self.version[slot] += 1

    def digest(self, slot, head):
        if head and self.disks.get(slot) == "blank" and slot not in self.dirty:
            return ZEROS
        return hashlib.sha256(f"{slot}-{'head' if head else 'whole'}-{self.version[slot]}".encode()).hexdigest()

    # the host
    def script(self, name, *args, timeout=1800, data_path=None):
        assert name in pv.HOST_SCRIPTS and (data_path is None) == (name not in pv.UPLOADS), (name, data_path)
        args = tuple(map(str, args))
        self.scripts.append((name, *args))
        self.tick()
        status = self.proxmox.status
        if name in ("sha256", "sha256-nvme"):
            assert status == "stopped", "the disks are read with the VM stopped"
            slot = args[1] if name == "sha256" else f"nvme{args[1]}"
            assert slot != "nvme" or self.images
            return self.digest(slot, len(args) == 3) + "\n"
        if name == "make-nvme":
            assert not self.images and status == "stopped" and args[1] == UP["lease"]
            self.images, self.disks["nvme1"], self.disks["nvme2"] = True, "blank", "blank"
            return "made\n"
        if name == "free-nvme":
            if self.vm_present and self.nvme_status_fails:  # qm status answered something else than stopped or absent
                raise dv.Failure(dv.EXIT_ERROR, f"refused: VM {args[0]} is neither stopped nor absent: ipcc_send_rec failed")
            if self.vm_present and status != "stopped":  # QEMU holds the images (review of comment 5378, finding 3)
                raise dv.Failure(dv.EXIT_ERROR, f"refused: VM {args[0]} is neither stopped nor absent: status: {status}")
            had, self.images = self.images, False
            return ("removed 1\nremoved 2\n" if had else "") + "done\n"
        if name == "boot-nvme":
            assert status == "stopped" and self.args is None and self.images and args[1] == UP["lease"]
            self.order, self.args, self.boot, self.proxmox.status = args[2], f"nvme-{args[2]}", "debian", "running"
            self.version[pv.OS_SLOT] += 1
            return ""
        if name == "boot-disk":
            assert status == "stopped" and self.args is None and args[2] == pv.OS_SLOT and not self.images
            self.boot, self.proxmox.status, self.order = "debian", "running", None
            self.version[pv.OS_SLOT] += 1
            return ""
        if name == "put-stick":
            assert args[1] == "install" and pv.artifacts.sha256_file(data_path) == args[2]
            self.local["stick-install"] = args[2]
            return "stored\n"
        if name == "boot-stick":
            assert status == "stopped" and self.args is None and "stick-install" in self.local
            assert args[2:] == (("install", "nvme") if self.images else ("install",)), args
            self.args, self.boot, self.order = "stick", "install", "debian" if self.images else None
            self.proxmox.status, self.stops_at = "running", self.clock() + self.install_seconds
            return ""
        if name in ("stop", "unstick"):
            assert args[1] == UP["lease"]
            if name == "stop":
                self.proxmox.status, self.stops_at = "stopped", None
            elif status != "stopped":  # a pending change: only a kept VM's teardown does that
                self.unstick_running += 1
            self.args = None
            return "done\n" if name == "unstick" else ""
        if name == "free-stick":
            removed = self.local.pop("stick-install", None)
            return ("removed install\n" if removed else "") + "done\n"
        if name == "stick-leftovers":
            self.leftovers_read += 1
            if self.leftovers_interrupt and (self.run_object.work / "listing-ambiguous-after.txt").exists():
                raise KeyboardInterrupt  # a second Ctrl-C while the failed teardown is recorded
            if self.images:  # what the real check lists of this VM's images
                return "".join(f"image doku-validation-902-nvme-{n}.img\n" for n in (1, 2)) + (self.leftover and self.leftover + "\n")
            return (self.leftover or "none") + "\n"
        raise AssertionError(name)

    def console(self, vmid):
        assert self.args == "stick" and self.proxmox.status == "running"
        pending, world = [STICK_CONSOLE["install"]], self

        class Stream:
            def read(self, timeout):
                if pending:
                    return pending.pop()
                world.clock.sleep(timeout)
                return b""

            def write(self, data):
                pass

            def close(self):
                world.events.append("console closed")
        return Stream()

    # what the VM's Debian system sees
    def attached(self):
        slots = [pv.OS_SLOT, "scsi1", "scsi2", "scsi3", "scsi4"]
        names = {s: f"sd{'abcde'[i]}" for i, s in enumerate(slots)}
        if self.images and self.order:
            reversed_ = self.order == "reversed" and not self.order_ignored
            first, second = ("nvme2", "nvme1") if reversed_ else ("nvme1", "nvme2")
            slots += ["nvme1", "nvme2"]
            names.update({first: "nvme0n1", second: "nvme1n1"})
        return slots, names

    def observation(self):
        seen = json.loads((ROOT / "tools/doku_proxmox_bootstrap/tests/fixtures/hardware-observation.json").read_text())
        slots, names = self.attached()
        seen["storage"] = []
        for slot in slots:
            kind = self.disks.get(slot, "ext4") if slot != pv.OS_SLOT else "os"
            kinds = ["gpt", "pmbr", "ext4"] if slot == pv.OS_SLOT else PROTECT_KINDS[kind.removesuffix("-OLD")]
            kinds = [] if slot in self.hidden else kinds
            size = 16 * 1024 ** 3 if slot == pv.OS_SLOT else pv.PROTECT_BYTES[slot]
            if slot.startswith("nvme"):
                short = "drive-scsi2" if slot == "nvme2" and self.order == "twin" and self.collide else f"DOKUSYN-NVME-{slot[-1]}"
                disk = fake_live.vm_disk(names[slot], f"QEMU_NVMe_Ctrl_{short}", kinds, size)
                disk.update(kind="nvme", model="QEMU NVMe Ctrl", rotational=False)
                disk["udev"] = {"ID_SERIAL": f"QEMU_NVMe_Ctrl_{short}", "ID_SERIAL_SHORT": short, "ID_MODEL": "QEMU_NVMe_Ctrl"}
            else:
                disk = fake_live.vm_disk(names[slot], pv.serial_of(slot), kinds, size)
                disk["udev"]["ID_SERIAL_SHORT"] = f"drive-{slot}"
            seen["storage"].append(disk)
        return seen

    def listing(self, asked):
        slots, names = self.attached()
        lines = []
        for slot in asked:
            assert slot in slots, (slot, slots)
            dev, kind = f"/dev/{names[slot]}", self.disks[slot]
            lines += [f"DOKU-LISTING disk {slot} {dev}", "DOKU-LISTING sfdisk"]
            if kind in ("blank", "ext4"):
                lines.append(f"sfdisk: {dev}: does not contain a recognized partition table")
            else:
                lines += ["label: gpt", f"label-id: {slot}-{self.version[slot]}", f"device: {dev}", "",
                          f"{dev}1 : start=2048, size=1048576, type=6A898CC3"]
            # PART_ENTRY_DISK follows the kernel's enumeration, as the parent's device number does (comment 5433).
            lines += ["DOKU-LISTING blkid", f"DEVNAME={dev}"] + ([f"TYPE={kind}"] if kind != "blank" else []) + [
                f"PART_ENTRY_DISK=number-of-{names[slot]}", ""]
        lines.append("DOKU-LISTING zpool")
        if not any(c[0] == validation.PROTECT_TOOLS and c[1] == ("yes",) for c in self.guest_calls):
            lines.append("no ZFS tools")
        installed = [s for s in slots if self.disks.get(s) == "installed-zfs"]
        by_id = lambda s: (f"nvme-QEMU_NVMe_Ctrl_DOKUSYN-NVME-{s[-1]}" if s.startswith("nvme")  # noqa: E731
                           else f"scsi-0QEMU_QEMU_HARDDISK_drive-{s}")
        if installed:
            lines += ["   pool: rpool", "     id: 1", "  state: ONLINE", " config:", "", "\trpool  ONLINE",
                      "\t  mirror-0  ONLINE" if len(installed) > 1 and not self.stripe else ""]
            lines += [f"\t    {by_id(s)}-part3  ONLINE" for s in installed]
        for slot in slots:
            kind = self.disks.get(slot)
            if kind in ("rpool", "dokuforeign", "rpool-OLD"):
                lines += [f"   pool: {kind}", "     id: 2", "  state: ONLINE", " config:", "", f"\t{kind}  ONLINE",
                          f"\t  {by_id(slot)}-part1  ONLINE"]
        lines.append("DOKU-LISTING pvs")
        groups = {}
        for slot in slots:
            kind = self.disks.get(slot)
            if kind in ("pve", "installed-ext4", "pve-OLD"):
                vg = "pve-OLD" if kind == "pve-OLD" else "pve"
                lines.append(f"  /dev/{names[slot]}3 {vg}")
                groups[vg] = groups.get(vg, 0) + 1
        lines.append("DOKU-LISTING vgs")
        lines += [f"  {vg} {n} 3" for vg, n in groups.items()]
        lines += ["DOKU-LISTING kernel", "6.12.0-syn-cloud-amd64", "DOKU-LISTING dkms", "zfs/2.3.2, 6.12.0-syn-cloud-amd64, "
                  "x86_64: installed"]
        lines.append("DOKU-LISTING end")
        return "\n".join(lines) + "\n"

    def root(self, ip, script, *args, data=b"", timeout=900):
        assert ip == "192.168.0.242" and self.proxmox.status == "running" and self.boot == "debian", (self.boot,)
        self.guest_calls.append((script, args))
        if script == validation.PROTECT_TOOLS:
            if self.tools_fail:
                return 100, "", "E: Unable to locate package zfs-dkms"
            zfs = ("kernel 6.12.0-syn-cloud-amd64 zfs 2.3.2-1\nkernel 6.12.0-syn-amd64 zfs 2.3.2-1\nzfs 2.3.2-1\n"
                   "seconds_zfs 310\n")
            return 0, ("kernel_default 6.12.0-syn-amd64\nseconds_base 40\n" + (zfs if args == ("yes",) else "")
                       + "tools ready\n"), ""
        if script == validation.ZFS_READY:
            self.zfs_ready_calls += 1
            if self.zfs_unloadable and self.zfs_ready_calls >= self.zfs_unloadable:
                return 1, "kernel 6.12.1-syn-cloud-amd64\nmodprobe: FATAL: Module zfs not found\ndkms status:\n", ""
            return 0, "kernel 6.12.0-syn-cloud-amd64\nzfs 2.3.2-1\nzfs ready\n", ""
        if script == validation.FOREIGN:
            kind, slot = args
            assert self.disks[slot] == "blank" and (slot.startswith("scsi") or self.images), (slot, self.disks[slot])
            self.disks[slot], self.version[slot] = kind, self.version[slot] + 1
            return 0, f"foreign {kind} ready\n", ""
        if script == pv.live_route.OLD_DISK:
            slot = args[0].rsplit("drive-", 1)[1]
            assert args == (f"/dev/disk/by-id/scsi-{pv.serial_of(slot)}", pv.PROTECT_BYTES[slot]) and self.disks[slot] == "blank"
            self.disks[slot], self.version[slot] = "pve", self.version[slot] + 1
            return 0, "old disk ready\n", ""
        if script == validation.WIPE:
            (slot,) = args
            self.disks[slot], self.version[slot] = "blank", self.version[slot] + 1
            return 0, "wiped\n", ""
        if script == validation.LISTING:
            return 0, self.listing(args), ""
        if script == "exec python3 -I -B -":
            return 0, json.dumps(self.observation()), ""
        if script.startswith("hostname; "):
            return 0, "lab-disp-02\nrunning\n", ""
        if script == "systemctl poweroff":
            self.proxmox.status = "stopped"
            return 255, "", "Connection closed"
        raise AssertionError(script)

    def port_open(self, ip):
        self.tick()
        return self.proxmox.status == "running" and self.boot == "debian"


class FakeProtectTools(FakeStickTools):
    def refusal(self, args, password):
        """The check-input stage in this process, as FakeTools.stage runs it: its exit code and refusal, never raised."""
        self.world.stage_calls.append((args[0], password))
        if self.world.refusal_writes:  # a stage that wrote something before refusing
            (Path(args[args.index("--input") + 1]).parent / "plan.json").write_text("{}\n")
        for slot in self.world.refusal_touches:  # the disks changed while it refused (as if it had reached them)
            self.world.version[slot] += 1
        if self.world.refusal_renames:
            self.world.disks.update({slot: "renamed-" + kind for slot, kind in self.world.disks.items() if kind in ("rpool", "pve")})
        if self.world.not_refused:
            return 0, ""
        err = io.StringIO()
        with unittest.mock.patch.dict(os.environ, {pv.PASSWORD_KEY: password}), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            code = pv.bootstrap.main([str(a) for a in args])
        return code, pv.refusal_text(err.getvalue())


def protection(w, group, keep=False):
    run = pv.StorageProtection(w, w, w, FakeInstalled(w), FakeProtectTools(w), w.settings, b"# collector.py\n",
                               w.base / "out", "fixture-owner", "24h", CONTROLLER_KEY, keep_on_failure=keep,
                               settings_path=w.settings_path, group=group)
    w.run_object = run
    with contextlib.redirect_stderr(io.StringIO()):
        return run.run()


def failed_checks(result):
    return sorted(k for k, v in result["checks"].items() if not v["ok"])


def test_protection_package_parts():
    """The package's pieces of the storage-protection runs: the two-target input, the mirror's own settings, the
    listing's parser and the checks over it, the refusal's text; the guest scripts refuse a bad slot before anything."""
    with install_world(ProtectWorld) as w:
        w.images, w.order = True, "debian"
        seen = w.observation()
        document = validation.vm_input(seen, name="lab-disp-02", target_serial=pv.serial_of("scsi1"),
                                       second_serial=pv.serial_of("scsi2"), address="192.168.0.242/24",
                                       gateway=pv.GATEWAY, dns=pv.DNS, domain=pv.DOMAIN, ssh_public_keys=[CONTROLLER_KEY],
                                       release=w.settings["iso"]["release"], password_key=pv.PASSWORD_KEY, device_id=1,
                                       last_updated="2027-01-01T00:00:00Z", profile=pv.MIRROR)
        assert [d["udev"]["ID_SERIAL"] for d in document["disks"] if d["role"] == "target"] == [
            pv.serial_of("scsi1"), pv.serial_of("scsi2")]
        for second, words in ((pv.serial_of("scsi1"), "the same disk"), ("NO-SUCH", "0 observed disks")):
            try:
                validation.vm_input(seen, name="lab-disp-02", target_serial=pv.serial_of("scsi1"), second_serial=second,
                                    address="192.168.0.242/24", gateway=pv.GATEWAY, dns=pv.DNS, domain=pv.DOMAIN,
                                    ssh_public_keys=[CONTROLLER_KEY], release=w.settings["iso"]["release"], password_key=pv.PASSWORD_KEY,
                                    device_id=1, last_updated="2027-01-01T00:00:00Z", profile=pv.MIRROR)
                raise AssertionError(second)
            except pv.bootstrap.Refused as refusal:
                assert words in str(refusal), refusal
        raw = yaml.safe_load(w.settings_path.read_text())
        made = validation.protection_settings(raw)
        for name in (pv.MIRROR, pv.NVME):
            assert name in made["deployment_profiles"] and name not in raw["deployment_profiles"]
        assert made["deployment_profiles"][pv.MIRROR]["zfs"] == {"raid": "raid1"} and pv.bootstrap.check_settings(made)
        # The NVMe cases' profile: the site's validation profile but for its minimum, which slot 1 meets, and the room
        # on the validation host's `local` (26.0 GiB free, comment 5410) holds both images, a stick and the margin.
        nvme, site = made["deployment_profiles"][pv.NVME], raw["deployment_profiles"][pv.EXT4]
        assert {k: v for k, v in nvme.items() if k not in ("description", "min_size_bytes")} == \
            {k: v for k, v in site.items() if k not in ("description", "min_size_bytes")}
        assert nvme["min_size_bytes"] <= pv.NVME_SLOTS[1] < site["min_size_bytes"]
        assert nvme["min_size_bytes"] >= 2 * nvme["lvm"]["swapsize"] * 1024 ** 3, "the installer's swap at most half the disk"
        assert sum(pv.NVME_SLOTS.values()) + pv.UPLOAD_MARGIN == 19 * 1024 ** 3
        assert pv.NVME_SLOTS[1] >= 16000000000 and pv.NVME_SLOTS[1] >= 2 * nvme["lvm"]["swapsize"] * 1024 ** 3
        assert [pv.PROTECT_CASES[c]["profile"] for c in ("nvme", "order")] == [pv.NVME, pv.NVME]
        for name in (pv.MIRROR, pv.NVME):
            try:
                validation.protection_settings({**raw, "deployment_profiles": {**raw["deployment_profiles"],
                                                                               name: made["deployment_profiles"][name]}})
                raise AssertionError(f"a site profile named {name}")
            except pv.bootstrap.Refused as refusal:
                assert "never one of the site's deployment profiles" in str(refusal)
        try:
            validation.nvme_profile({**raw, "deployment_profiles": {**raw["deployment_profiles"],
                                                                    pv.EXT4: made["deployment_profiles"][pv.MIRROR]}})
            raise AssertionError("an NVMe profile from a mirror")
        except pv.bootstrap.Refused as refusal:
            assert "one-disk ext4" in str(refusal)
        # The listing: complete or refused; pools, groups and metadata read per slot.
        w.disks.update(scsi1="installed-zfs", scsi2="installed-zfs", scsi3="rpool", scsi4="pve")
        w.guest_calls.append((validation.PROTECT_TOOLS, ("yes",)))
        listing = validation.listing_of(w.listing(["scsi1", "scsi2", "scsi3", "scsi4", "nvme1", "nvme2"]))
        assert [(p["name"], p["mirror"], p["slots"]) for p in validation.pools_of(listing)] == [
            ("rpool", True, ["scsi1", "scsi2"]), ("rpool", False, ["scsi3"])], validation.pools_of(listing)
        assert validation.groups_of(listing) == {"pve": ["scsi4"]}
        assert validation.mirror_check(listing, ("scsi1", "scsi2"))["ok"]
        assert not validation.mirror_check(listing, ("scsi1", "scsi3"))["ok"]
        assert validation.kept_pool_check(listing, listing, "rpool", "scsi3")["ok"]
        assert validation.kept_group_check(listing, listing, "pve", "scsi4")["ok"]
        assert validation.metadata_check(listing, listing, "scsi3")["ok"]
        w.version["scsi3"] += 1
        changed = validation.listing_of(w.listing(["scsi1", "scsi2", "scsi3", "scsi4"]))
        assert not validation.metadata_check(listing, changed, "scsi3")["ok"] and validation.metadata_check(listing, changed, "scsi4")["ok"]
        assert not validation.metadata_check(listing, changed, "nvme1")["ok"], "a disk the later listing misses"
        w.disks["scsi3"] = "rpool-OLD"
        renamed = validation.listing_of(w.listing(["scsi1", "scsi2", "scsi3", "scsi4"]))
        assert not validation.kept_pool_check(listing, renamed, "rpool", "scsi3")["ok"]
        cut = w.listing(["scsi1"]).replace("DOKU-LISTING end\n", "")
        try:
            validation.listing_of(cut)
            raise AssertionError("an incomplete listing")
        except pv.bootstrap.Refused:
            pass
        # A mirror whose pool spans a third disk, or one that is not a mirror.
        w.disks.update(scsi3="installed-zfs")
        three = validation.listing_of(w.listing(["scsi1", "scsi2", "scsi3"]))
        assert not validation.mirror_check(three, ("scsi1", "scsi2"))["ok"]
        w.disks.update(scsi3="blank")
        w.stripe = True
        stripe = validation.listing_of(w.listing(["scsi1", "scsi2", "scsi3"]))
        assert not validation.mirror_check(stripe, ("scsi1", "scsi2"))["ok"], "a pool on both targets, not a mirror"
        # The collector's signature: seen, or not (the disk blank to it, another kind, the serial on no disk).
        w.disks.update(scsi3="rpool")
        seen = w.observation()
        assert validation.signature_seen_check(seen, pv.serial_of("scsi3"), "zfs_member")["ok"]
        assert not validation.signature_seen_check(seen, pv.serial_of("scsi3"), "lvm2_member")["ok"]
        assert not validation.signature_seen_check(seen, "NO-SUCH", "zfs_member")["ok"]
        w.hidden = {"scsi3"}
        assert not validation.signature_seen_check(w.observation(), pv.serial_of("scsi3"), "zfs_member")["ok"]
    assert pv.refusal_text("noise\nrefused: deployment input refused:\n  disks[3]: one\n  disks[4]: two\nafter\n  later\n") == (
        "refused: deployment input refused:\n  disks[3]: one\n  disks[4]: two")
    assert pv.refusal_text("no refusal\n") == ""
    assert validation.refusal_check(1, "  disks[3]: an excluded disk holds zfs_member: …", "an excluded disk holds zfs_member")["ok"]
    assert not validation.refusal_check(0, "", "an excluded disk holds zfs_member")["ok"]
    assert not validation.refusal_check(1, "  disks[3]: other", "an excluded disk holds zfs_member")["ok"]
    bash = shutil.which("bash")
    for script, argv in ((validation.FOREIGN, ["xfs", "scsi3"]), (validation.FOREIGN, ["ext4", "scsi0"]),
                         (validation.FOREIGN, ["ext4", "nvme3"]), (validation.FOREIGN, ["ext4", "sdb"]),
                         (validation.WIPE, ["scsi0"]), (validation.WIPE, ["/dev/sdb"]), (validation.LISTING, ["scsi8"]),
                         (validation.PROTECT_TOOLS, ["maybe"])):
        done = subprocess.run([bash, "-c", script, "doku", *argv], capture_output=True, text=True, timeout=30,
                              env={"PATH": "/nonexistent"})
        assert done.returncode == 2 and "refused" in done.stderr, (argv, done.returncode, done.stderr)


def test_zfs_for_every_kernel():
    """Comment 5409: ZFS built for every kernel image in the boot directory, the one that boots after the next restart
    as well as the one that runs; a kernel whose module is still missing after DKMS's build refuses, as do no image, a
    running kernel without one and an image name that is no version. Stand-in commands, a synthetic boot directory."""
    bash = shutil.which("bash")
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        stubs, boot = tmp / "bin", tmp / "boot"
        stubs.mkdir()
        stubs_text = {
            "uname": 'echo "$RUNNING"',
            "apt-get": 'echo "apt-get $*" >> "$LOG"',
            "modinfo": '[ "$1" = -k ] && grep -qx "$2" "$BUILT" || exit 1; [ "$3" = -F ] && echo 2.3.9-0+deb13u1; exit 0',
            "dkms": 'echo "dkms $*" >> "$LOG"; if [ "$1" = autoinstall ] && [ "$3" != "$UNBUILDABLE" ]; then '
                    'echo "$3" >> "$BUILT"; fi; [ "$1" = status ] && echo "zfs/2.3.9: added"; exit 0',
        }
        for name, body in stubs_text.items():
            (stubs / name).write_text(f"#!{bash}\n{body}\n")
            (stubs / name).chmod(0o755)

        def run(images, running="6.12.0-syn-cloud-amd64", built=(), unbuildable="none"):
            shutil.rmtree(boot, ignore_errors=True)
            boot.mkdir()
            for image in images:
                (boot / f"vmlinuz-{image}").write_text("")
            (tmp / "built").write_text("".join(f"{k}\n" for k in built))
            (tmp / "log").write_text("")
            done = subprocess.run([bash, "-c", "set -euo pipefail\n" + validation.ZFS_KERNELS + 'zfs_kernels "$1"',
                                   "doku", str(boot)], capture_output=True, text=True, timeout=30,
                                  env={"PATH": f"{stubs}:/usr/bin:/bin", "RUNNING": running, "LOG": str(tmp / "log"),
                                       "BUILT": str(tmp / "built"), "UNBUILDABLE": unbuildable})
            return done, (tmp / "log").read_text().splitlines()

        old, new = "6.12.0-syn-cloud-amd64", "6.12.1-syn-cloud-amd64"
        # The running kernel built by zfs-dkms's installation, the newer one only by the explicit build: both named.
        done, log = run([old, new], built=[old])
        assert done.returncode == 0, done.stderr
        assert done.stdout.splitlines() == [f"kernel {old} zfs 2.3.9-0+deb13u1", f"kernel {new} zfs 2.3.9-0+deb13u1"]
        assert log[0] == f"apt-get install -y -q --no-install-recommends linux-headers-{old} linux-headers-{new}", log
        assert log[1] == "apt-get install -y -q --no-install-recommends dkms zfs-dkms zfsutils-linux", log
        assert log[2:] == [f"dkms autoinstall -k {new}"], "built only where the module was missing"
        # A kernel whose module DKMS does not build: refused, with DKMS's state.
        done, log = run([old, new], built=[old], unbuildable=new)
        assert done.returncode == 1 and f"no ZFS module for the kernel {new}" in done.stderr, done.stderr
        assert "zfs/2.3.9: added" in done.stderr and done.stdout == f"kernel {old} zfs 2.3.9-0+deb13u1\n", done.stdout
        # No image, the running kernel without one, a name that is no version: refused before anything is installed.
        for images, words in (([], "no kernel image in"), ([new], f"the running kernel {old} has no image"),
                              ([old, "x; rm"], "refused: kernel image")):
            done, log = run(images)
            assert done.returncode == 2 and words in done.stderr and log == [], (images, done.stderr, log)
        # Every listing records the kernel that runs and DKMS's state (the real script, no slot, stand-in commands).
        for name, body in (("pvs", "exit 0"), ("vgs", "exit 0"), ("dkms", 'echo "zfs/2.3.9, $RUNNING, x86_64: installed"')):
            (stubs / name).write_text(f"#!{bash}\n{body}\n")
            (stubs / name).chmod(0o755)
        done = subprocess.run([bash, "-c", validation.LISTING, "doku"], capture_output=True, text=True, timeout=30,
                              env={"PATH": str(stubs), "RUNNING": new})
        listing = validation.listing_of(done.stdout)
        assert listing["kernel"] == new and listing["dkms"] == f"zfs/2.3.9, {new}, x86_64: installed", done.stdout
        assert listing["zpool"] == "no ZFS tools", listing
        (stubs / "dkms").unlink()
        done = subprocess.run([bash, "-c", validation.LISTING, "doku"], capture_output=True, text=True, timeout=30,
                              env={"PATH": str(stubs), "RUNNING": new})
        assert validation.listing_of(done.stdout)["dkms"] == "no dkms", done.stdout


def test_metadata_beside_the_enumeration():
    """Comment 5433: the refusals run's other-pool case listed scsi3 as sde before and sdd after the restart, and
    blkid's PART_ENTRY_DISK, the parent disk's device number, followed it (8:64, then 8:48); nothing else differed.
    The device's name and number are no metadata of the disk: that listing is as it was; any other key still counts."""
    def listing(dev, number, size="8370176", label="dokuforeign", uuid="5f0e9a1c2b3d4e6f"):
        lines = [f"DOKU-LISTING disk scsi3 {dev}", "DOKU-LISTING sfdisk", "label: gpt",
                 "label-id: 0C3F3A9E-1D2B-4C5A-9E8F-7A6B5C4D3E2F", f"device: {dev}", "unit: sectors",
                 f"{dev}1 : start=2048, size={size}, type=6A898CC3-1DD2-11B2-99A6-080020736631, "
                 'uuid=1B2C3D4E-5F60-4718-8293-A4B5C6D7E8F9, name="zfs-5f0e9a1c2b3d4e6f"',
                 f"{dev}9 : start=8372224, size=16384, type=6A945A3B-1DD2-11B2-99A6-080020736631",
                 "DOKU-LISTING blkid", f"DEVNAME={dev}", "PTUUID=0c3f3a9e-1d2b-4c5a-9e8f-7a6b5c4d3e2f", "PTTYPE=gpt", "",
                 f"DEVNAME={dev}1", f"LABEL={label}", "VERSION=5000", f"UUID={uuid}", "TYPE=zfs_member", "USAGE=filesystem",
                 "PART_ENTRY_SCHEME=gpt", 'PART_ENTRY_NAME=zfs-5f0e9a1c2b3d4e6f',
                 "PART_ENTRY_UUID=1b2c3d4e-5f60-4718-8293-a4b5c6d7e8f9",
                 "PART_ENTRY_TYPE=6a898cc3-1dd2-11b2-99a6-080020736631", "PART_ENTRY_NUMBER=1",
                 "PART_ENTRY_OFFSET=2048", f"PART_ENTRY_SIZE={size}", f"PART_ENTRY_DISK={number}", "",
                 f"DEVNAME={dev}9", "PART_ENTRY_SCHEME=gpt", "PART_ENTRY_UUID=2c3d4e5f-6071-4829-93a4-b5c6d7e8f9a0",
                 "PART_ENTRY_TYPE=6a945a3b-1dd2-11b2-99a6-080020736631", "PART_ENTRY_NUMBER=9",
                 "PART_ENTRY_OFFSET=8372224", "PART_ENTRY_SIZE=16384", f"PART_ENTRY_DISK={number}", "",
                 "DOKU-LISTING zpool", "DOKU-LISTING pvs", "DOKU-LISTING vgs", "DOKU-LISTING kernel",
                 "6.12.124-syn-cloud-amd64", "DOKU-LISTING dkms", "DOKU-LISTING end"]
        return validation.listing_of("\n".join(lines) + "\n")

    before, after = listing("/dev/sde", "8:64"), listing("/dev/sdd", "8:48")
    assert before["disks"]["scsi3"]["blkid"] != after["disks"]["scsi3"]["blkid"], "the run's difference, reproduced"
    assert validation.metadata_check(before, after, "scsi3")["ok"], validation.metadata_check(before, after, "scsi3")
    assert validation.DEVICE_ONLY_KEYS == ("PART_ENTRY_DISK",)
    # What is on the disk still counts, whatever its device: a partition's size, the pool's name, its identity.
    for changed in (listing("/dev/sdd", "8:48", size="8370175"), listing("/dev/sdd", "8:48", label="rpool"),
                    listing("/dev/sdd", "8:48", uuid="6a1f0b2d3c4e5f70"), listing("/dev/sde", "8:64", size="8370175")):
        assert not validation.metadata_check(before, changed, "scsi3")["ok"]
    # The device name is a placeholder, not left out: a partition listed under another number still differs.
    renumbered = listing("/dev/sdd", "8:48")
    renumbered["disks"]["scsi3"]["blkid"] = renumbered["disks"]["scsi3"]["blkid"].replace("DEVNAME=/dev/sdd9", "DEVNAME=/dev/sdd8")
    assert not validation.metadata_check(before, renumbered, "scsi3")["ok"]
    # Only the key itself is left out, not a line that merely contains its name.
    labelled = listing("/dev/sdd", "8:48", label="PART_ENTRY_DISK=8:64")
    assert not validation.metadata_check(listing("/dev/sde", "8:64", label="PART_ENTRY_DISK=8:48"), labelled, "scsi3")["ok"]


def test_blank_probe():
    """Review of comment 5378, finding 8: blank only when blkid -p exits 2 with nothing printed and the disk has no
    partition; an ambivalent probe, a read or usage error, any output, or a partition is not blank."""
    bash = shutil.which("bash")
    assert validation.BLANK in validation.FOREIGN and validation.BLANK in validation.WIPE
    with tempfile.TemporaryDirectory() as base:
        bin_dir = Path(base)
        (bin_dir / "blkid").write_text('#!/bin/bash\nprintf "%s" "$BLKID_OUT"; exit "$BLKID_CODE"\n')
        (bin_dir / "lsblk").write_text('#!/bin/bash\nfor ((i = 0; i < LSBLK_LINES; i++)); do echo sdx; done\n')
        (bin_dir / "wc").write_text('#!/bin/bash\nexec /usr/bin/wc "$@"\n')
        for name in ("blkid", "lsblk", "wc"):
            (bin_dir / name).chmod(0o755)
        for code, out, lines, blank in ((2, "", 1, True), (0, "/dev/sdx: TYPE=\"ext4\"", 1, False), (8, "", 1, False),
                                        (4, "", 1, False), (1, "", 1, False), (2, "error: /dev/sdx: Input/output error", 1, False),
                                        (2, "", 2, False), (2, "", 0, False)):
            done = subprocess.run([bash, "-c", "set -euo pipefail\nshopt -s inherit_errexit\n" + validation.BLANK +
                                   'if blank /dev/sdx; then echo blank; else echo "not blank"; fi'],
                                  capture_output=True, text=True, timeout=30,
                                  env={"PATH": str(bin_dir), "BLKID_CODE": str(code), "BLKID_OUT": out, "LSBLK_LINES": str(lines)})
            assert done.returncode == 0 and done.stdout.strip() == ("blank" if blank else "not blank"), (code, out, lines, done)


def test_the_storage_protection_runs():
    # refusals: three cases on one VM, each refused at the input stage for its signature, nothing made after the input.
    with install_world(ProtectWorld) as w:
        code, result = protection(w, "refusals")
        assert code == 0 and result["status"] == "ok" and not failed_checks(result), (failed_checks(result), result.get("error"))
        assert w.events[0][-1] == "storage-protection"
        refused = "refused at the input stage; every disk as it was"
        assert {c: e["outcome"] for c, e in result["cases"].items()} == {
            "rpool": refused, "other-pool": refused, "pve-beside-ext4": refused}, result["cases"]
        assert [c for c, _ in w.stage_calls] == ["check-input"] * 3, "no stick, no release: nothing made"
        assert not [s for s in w.scripts if s[0] in ("put-stick", "boot-stick", "make-nvme")], w.scripts
        # A negative test shows the protected disks unchanged (the operator; comment 5378, finding 1): every disk's
        # digest with the VM stopped before and after the refusal, the listing after, the kept pool or group.
        assert [s[2] for s in w.scripts if s[0] == "sha256"] == ["scsi0", "scsi1", "scsi2", "scsi3", "scsi4"] * 6
        for case, kept in (("rpool", "kept_pool"), ("other-pool", "kept_pool"), ("pve-beside-ext4", "kept_group")):
            for name in [f"{case}.{slot}.unchanged" for slot in ("scsi0", "scsi1", "scsi2", "scsi3", "scsi4")] + [
                    f"{case}.{slot}.metadata" for slot in ("scsi1", "scsi2", "scsi3", "scsi4")] + [f"{case}.{kept}"]:
                assert result["checks"][name]["ok"], name
        assert [s[0] for s in w.scripts if s[0] in ("sha256", "boot-disk")][5:7] == ["sha256", "sha256"]
        assert sum(1 for s in w.scripts if s[0] == "boot-disk") == 3, "Debian again after each refusal, for its listing"
        assert [c[1] for c in w.guest_calls if c[0] in (validation.FOREIGN, pv.live_route.OLD_DISK, validation.WIPE)] == [
            ("rpool", "scsi3"), ("scsi3",), ("dokuforeign", "scsi3"), ("scsi3",),
            (f"/dev/disk/by-id/scsi-{pv.serial_of('scsi3')}", 4 * 1024 ** 3)]
        assert result["tools"] == {"zfs": True, "seconds_base": 40, "seconds_zfs": 310, "zfs_version": "2.3.2-1",
                                   "zfs_kernels": {"6.12.0-syn-cloud-amd64": "2.3.2-1", "6.12.0-syn-amd64": "2.3.2-1"},
                                   "kernel_default": "6.12.0-syn-amd64"}
        # ZFS loaded after each boot once built (comment 5409): the three boots after the refusals, each recorded.
        assert w.zfs_ready_calls == 3 and [b["zfs"] for b in result["boots"]] == [True] * 3, result.get("boots")
        assert result["boots"][0] == {"what": "the Debian system after the refusal", "kernel": "6.12.0-syn-cloud-amd64",
                                      "zfs": True}
        listing = validation.listing_of((Path(result["artifacts"]) / "listing-rpool-after.txt").read_text())
        assert listing["kernel"] == "6.12.0-syn-cloud-amd64" and "zfs/2.3.2" in listing["dkms"], listing
        out = Path(result["artifacts"])
        assert "an excluded disk holds zfs_member" in (out / "refusal-rpool.txt").read_text()
        assert "an excluded disk holds lvm2_member" in (out / "refusal-pve-beside-ext4.txt").read_text()
        report = (out / "report.md").read_text()
        assert f"| rpool | validation-mirror-zfs | scsi1, scsi2 | scsi3 rpool | {refused} |" in report, report
        assert "ZFS 2.3.2-1 built by DKMS in 310 s for the kernels 6.12.0-syn-cloud-amd64" in report, report
        assert report.count("- the Debian system after the refusal: kernel 6.12.0-syn-cloud-amd64, ZFS loaded") == 3
        kept = {p.name for p in out.rglob("*") if p.is_file()}
        assert {f"listing-{c}-{when}.txt" for c in ("rpool", "other-pool", "pve-beside-ext4") for when in ("before", "after")} <= kept

    # ZFS that cannot be loaded after a restart (comment 5409: a newer kernel booted): the run is refused at that
    # boot, naming the kernel, before the listing after or any later case; the teardown still runs.
    with install_world(ProtectWorld) as w:
        w.zfs_unloadable = 1
        code, result = protection(w, "refusals")
        assert code == dv.EXIT_ERROR, (code, result.get("error"))
        assert result["error"].startswith("ZFS cannot be loaded in the Debian system after the refusal (kernel "
                                          "6.12.1-syn-cloud-amd64, exit 1): ") and "no case runs on it" in result["error"]
        assert "Module zfs not found" in result["error"], result["error"]
        assert result["boots"] == [{"what": "the Debian system after the refusal", "kernel": "6.12.1-syn-cloud-amd64",
                                    "zfs": False}]
        assert not (Path(result["artifacts"]) / "listing-rpool-after.txt").exists(), "no listing read without ZFS"
        assert [c[1] for c in w.guest_calls if c[0] == validation.FOREIGN] == [("rpool", "scsi3")], "no later case"
        assert result["teardown"]["status"] == "ok", result["teardown"]
    # The tools that name no kernel with a module are refused before any case.
    with install_world(ProtectWorld) as w:
        original = w.root
        w.root = lambda ip, script, *a, **k: ((0, "seconds_base 40\nzfs 2.3.2-1\nseconds_zfs 310\ntools ready\n", "")
                                               if script == validation.PROTECT_TOOLS else original(ip, script, *a, **k))
        code, result = protection(w, "refusals")
        assert code == dv.EXIT_ERROR and result["error"] == "the tools named no kernel with a ZFS module", result.get("error")
        assert not [c for c in w.guest_calls if c[0] == validation.FOREIGN]

    # A refusal during which a disk changed: the kept disk's digest, or the kept pool's name, shows it.
    for touched, renames, failing in (({"scsi3"}, False, ["rpool.scsi3.unchanged"]), ({"scsi0"}, False, ["rpool.scsi0.unchanged"]),
                                      (set(), True, ["rpool.kept_pool"])):
        with install_world(ProtectWorld) as w:
            w.refusal_touches, w.refusal_renames = touched, renames
            code, result = protection(w, "refusals")
            assert code == dv.EXIT_VERIFY and set(failing) <= set(failed_checks(result)), (touched, failed_checks(result))
            assert result["cases"]["rpool"]["outcome"] == "failed"

    # The collector does not see the foreign pool: the case fails though the stage refuses for another reason.
    with install_world(ProtectWorld) as w:
        w.hidden = {"scsi3"}
        code, result = protection(w, "refusals")
        assert code == dv.EXIT_VERIFY and "rpool.seen.scsi3" in failed_checks(result), failed_checks(result)

    # A stage that writes before it refuses: something was made after the input.
    with install_world(ProtectWorld) as w:
        w.refusal_writes = True
        code, result = protection(w, "refusals")
        assert "rpool.nothing_made" in failed_checks(result) and "made: ['plan.json']" in result["checks"]["rpool.nothing_made"]["detail"]

    # An input stage that does not refuse fails the case (and the run).
    with install_world(ProtectWorld) as w:
        w.not_refused = True
        code, result = protection(w, "refusals")
        assert code == dv.EXIT_VERIFY and "rpool.refused" in failed_checks(result), failed_checks(result)
        assert result["cases"]["rpool"]["outcome"] == "failed"

    # The installed cases on their own VMs: targets written, every other disk as it was, the listings compared.
    for group, extra in (("mirror", ["mirror.mirror"]), ("rpool-beside-ext4", ["rpool-beside-ext4.kept_pool"]),
                         ("pve-beside-zfs", ["pve-beside-zfs.mirror", "pve-beside-zfs.kept_group"])):
        with install_world(ProtectWorld) as w:
            code, result = protection(w, group)
            assert code == 0 and not failed_checks(result), (group, failed_checks(result), result.get("error"))
            (case,) = pv.PROTECT_GROUPS[group]
            assert result["cases"][case]["outcome"] == "installed; every other disk as it was", result["cases"]
            for name in extra + [f"{case}.scsi0.unchanged", f"{case}.scsi1.written", f"{case}.scsi3.unchanged",
                                 f"{case}.scsi3.metadata", f"{case}.scsi4.unchanged", f"{case}.iso_found",
                                 f"{case}.powered_off", f"{case}.stick_built", f"{case}.no_plain_password"]:
                assert result["checks"][name]["ok"], (group, name)
            assert result["cases"][case]["read"] == {"scsi0": "whole", "scsi1": "first 64 MiB", "scsi2": "first 64 MiB",
                                                     "scsi3": "whole", "scsi4": "whole"}
            assert [c for c, _ in w.stage_calls] == ["release", "check-input", "plan", "stick"], w.stage_calls
            assert not w.local and w.args is None and result["teardown"]["stick_leftovers"] == "none"
            out = Path(result["artifacts"])
            report = (out / "report.md").read_text()
            if case != "mirror":  # the two mixed cases: the kept disk's listing in full, before and after
                assert f"**{case}: scsi3 before**" in report and f"**{case}: scsi3 after**" in report, report
            kept = {p.name for p in out.rglob("*") if p.is_file()}
            assert {f"listing-{case}-before.txt", f"listing-{case}-after.txt", f"observation-{case}.json",
                    f"console-{case}.txt", "report.md"} <= kept, kept
            assert not [k for k in kept if k.endswith((".img", ".iso", "answer.toml"))], kept
            # What an interrupted stick build leaves is looked for in every case's directory and the release's.
            assert w.run_object.local_directories() == [w.run_object.work / "release", w.run_object.work / f"case-{case}"]
            for path in out.rglob("*"):
                if path.is_file():
                    assert stat.S_IMODE(path.stat().st_mode) & 0o077 == 0, path

    # nvme: the NVMe case, the order case on images made again and seen in the other order, the ambiguous case refused.
    with install_world(ProtectWorld) as w:
        code, result = protection(w, "nvme")
        assert code == 0 and not failed_checks(result), (failed_checks(result), result.get("error"))
        assert {c: e["outcome"] for c, e in result["cases"].items()} == {
            "nvme": "installed; every other disk as it was", "order": "installed; every other disk as it was",
            "ambiguous": "refused at the input stage; every disk as it was"}, result["cases"]
        assert [s[3] for s in w.scripts if s[0] == "boot-nvme"] == ["debian", "debian", "reversed", "debian", "twin", "twin"]
        for slot in ("scsi0", "scsi1", "scsi2", "scsi3", "scsi4", "nvme1", "nvme2"):
            assert result["checks"][f"ambiguous.{slot}.unchanged"]["ok"], slot
        assert result["cases"]["ambiguous"]["read"]["nvme1"] == "first 64 MiB"
        assert [s[0] for s in w.scripts if s[0] in ("make-nvme", "free-nvme")] == [
            "make-nvme", "free-nvme", "make-nvme", "free-nvme", "make-nvme", "free-nvme"], "made fresh per case, removed at the end"
        assert result["checks"]["order.names_differ"]["ok"] and "nvme1n1" in result["checks"]["order.names_differ"]["detail"]
        assert result["checks"]["ambiguous.shared_seen"]["ok"] and result["checks"]["ambiguous.refused"]["ok"]
        assert result["tools"]["zfs"] is False, "no pool is made or listed in the nvme group"
        assert result["cases"]["nvme"]["read"]["nvme2"] == "whole" and result["cases"]["nvme"]["read"]["nvme1"] == "first 64 MiB"
        assert result["teardown"]["generated"] == "removed" and not w.images

    # The other order changes nothing the kernel shows: the order case proves nothing and fails.
    with install_world(ProtectWorld) as w:
        w.order_ignored = True
        code, result = protection(w, "nvme")
        assert failed_checks(result) == ["order.names_differ"], failed_checks(result)

    # The keys do not collide on the VM: the ambiguous case is "not provable on this VM", with what was seen.
    with install_world(ProtectWorld) as w:
        w.collide = False
        code, result = protection(w, "nvme")
        assert code == 0 and not failed_checks(result), failed_checks(result)
        assert result["cases"]["ambiguous"]["outcome"].startswith("not provable on this VM: ID_SERIAL_SHORT 'drive-scsi2' "
                                                                  "on 1 observed disk(s)"), result["cases"]["ambiguous"]
        assert "ambiguous.refused" not in result["checks"]

    # The installer writes a disk that is no target, or renames the kept pool or group: the case fails, the stick and
    # the images still removed.
    for group, writes, renames, failed in (("mirror", {"scsi4"}, False, "mirror.scsi4.unchanged"),
                                           ("nvme", {"nvme2"}, False, "nvme.nvme2.unchanged"),
                                           ("rpool-beside-ext4", set(), True, "rpool-beside-ext4.kept_pool"),
                                           ("pve-beside-zfs", set(), True, "pve-beside-zfs.kept_group")):
        with install_world(ProtectWorld) as w:
            w.installer_writes, w.renames = writes, renames
            code, result = protection(w, group)
            assert code == dv.EXIT_VERIFY and failed in failed_checks(result), (group, failed_checks(result))
            assert not w.local and w.args is None and not w.images and result["teardown"]["status"] == "ok", result["teardown"]

    # A target not blank before the installation stops the case before any stick is made: a signature on it is refused
    # by the input stage already; bytes without one, by the blank check.
    with install_world(ProtectWorld) as w:
        w.disks["scsi2"] = "ext4"
        code, result = protection(w, "mirror")
        assert code == dv.EXIT_GUARD and "signature(s) not approved for destruction" in result["error"], result["error"]
        assert not [s for s in w.scripts if s[0] == "put-stick"] and result["cases"]["mirror"]["outcome"] == "failed"
    with install_world(ProtectWorld) as w:
        w.dirty = {"scsi2"}
        code, result = protection(w, "mirror")
        assert code == dv.EXIT_VERIFY and "mirror.scsi2.blank_before" in failed_checks(result), failed_checks(result)
        assert not [s for s in w.scripts if s[0] == "put-stick"]

    # Normal ends remove the args from a stopped VM only.
    with install_world(ProtectWorld) as w:
        code, result = protection(w, "nvme")
        assert code == 0 and w.unstick_running == 0

    # The teardown's ownership check fails (review of comment 5378, finding 2): the NVMe images count as made, the
    # leftovers are read again, and what is left names them.
    with install_world(ProtectWorld) as w:
        original = w.ownership

        def ownership(name, owner):  # every case done: the next check is the teardown's
            if (w.run_object.work / "listing-ambiguous-after.txt").exists():
                raise OSError("connection reset")
            return original(name, owner)
        w.ownership = ownership
        code, result = protection(w, "nvme")
        teardown = result.get("teardown")
        assert teardown and teardown["status"] == "failed" and teardown["generated"] == "not removed: connection reset", result
        assert teardown["stick_leftovers"] == "image doku-validation-902-nvme-1.img; image doku-validation-902-nvme-2.img", teardown
        assert "-nvme-<n>.img" in result["leftovers"] and "leftovers on pve-lab: image doku-validation-902-nvme-1.img" in \
            result["leftovers"], result["leftovers"]
        assert "stick images: not removed" in result["leftovers"], "not 'none uploaded' (finding 2)"
        assert w.scripts[-1][0] == "stick-leftovers"

    # Kept on a failure before any stick (finding 3): the args removed as a pending change, the images not removed
    # while QEMU holds them, and the kept message says so.
    with install_world(ProtectWorld) as w:
        w.tools_fail = True
        code, result = protection(w, "nvme", keep=True)
        teardown = result["teardown"]
        assert code != 0 and teardown["status"] == "kept", teardown
        assert w.unstick_running == 1 and w.args is None and w.images, (w.unstick_running, w.args, w.images)
        assert "NVMe images not removed: refused: VM 902 is neither stopped nor absent" in teardown["generated"], teardown
        assert "qm stop 902, then pvesm free local:iso/doku-validation-902-nvme-1.img" in teardown["nvme"], teardown
        assert "qm stop 902, then pvesm free" in result["leftovers"], result["leftovers"]

    # One storage-protection VM at a time (finding 4): a second run on this workstation is refused while the first
    # holds the lock, and a run is refused while another VM of this machine exists; other VMs do not matter.
    with install_world(ProtectWorld) as w:
        held = pv.dv.Lock(w.d.state_dir / ".storage-protection.lock", w.d, "test").acquire(0)
        try:
            code, result = protection(w, "mirror")
        finally:
            held.release()
        assert code == dv.EXIT_CONFLICT and "one storage-protection run at a time" in result["error"], result.get("error")
        assert not w.scripts and not w.events, (w.scripts, w.events)
    with install_world(ProtectWorld) as w:
        w.proxmox.others = {903: {"scsi0": "local-lvm:vm-903-disk-1", "scsi4": "local-lvm:vm-903-disk-5"}}
        code, result = protection(w, "mirror")
        assert code == dv.EXIT_GUARD and "another storage-protection machine exists (VM 903)" in result["error"], result
        assert not w.events, w.events
    with install_world(ProtectWorld) as w:
        w.proxmox.others = {903: {"scsi0": "local-lvm:vm-903-disk-1"}, 120: {"scsi4": "other"}}
        code, result = protection(w, "mirror")
        assert code == 0, result.get("error")
        pv.dv.Lock(w.d.state_dir / ".storage-protection.lock", w.d, "test").acquire(0).release()  # let go at the end

    # Round 2, finding 1: a group with NVMe disks needs the images, a stick and 2 GiB free on `local` before the lease.
    with install_world(ProtectWorld) as w:
        run_need = sum(pv.NVME_SLOTS.values()) + pv.UPLOAD_MARGIN
        w.proxmox.local_free = run_need  # the images and the margin, not the stick
        code, result = protection(w, "nvme")
        assert code == dv.EXIT_GUARD and "local on pve-lab has 19.0 GiB free; the NVMe images, a stick and 2 GiB need" in \
            result["error"] and not w.events, result.get("error")
    for free in (None, "27"):
        with install_world(ProtectWorld) as w:
            w.proxmox.local_free = free
            code, result = protection(w, "nvme")
            assert code == dv.EXIT_GUARD and "the free space of local on pve-lab was not read" in result["error"], result
            assert not w.events
    with install_world(ProtectWorld) as w:  # a group without NVMe disks does not ask
        w.proxmox.local_free = None
        code, result = protection(w, "mirror")
        assert code == 0, result.get("error")

    # Round 2, finding 2: free-nvme refused at the teardown (the VM's status not read) is tried again once the VM is
    # destroyed, before the leftovers are read; the teardown then ends clean.
    with install_world(ProtectWorld) as w:
        original = w.ownership

        def ownership(name, owner):
            if (w.run_object.work / "listing-ambiguous-after.txt").exists():
                w.nvme_status_fails = True
            return original(name, owner)
        w.ownership = ownership
        code, result = protection(w, "nvme")
        assert code == 0 and result["teardown"]["status"] == "ok" and result["teardown"]["generated"] == "removed", result["teardown"]
        assert [x[0] for x in w.scripts][-3:] == ["free-nvme", "free-nvme", "stick-leftovers"], w.scripts[-4:]
        assert [e[0] for e in w.events][-1] == "down" and not w.images

    # Round 2, finding 4: a second Ctrl-C while a failed teardown reads the leftovers is recorded, the result written.
    with install_world(ProtectWorld) as w:
        original = w.ownership

        def ownership(name, owner):
            if (w.run_object.work / "listing-ambiguous-after.txt").exists():
                raise OSError("connection reset")
            return original(name, owner)
        w.ownership, w.leftovers_interrupt = ownership, True
        code, result = protection(w, "nvme")
        assert result["teardown"]["status"] == "failed" and result["teardown"]["stick_leftovers"] == "not read: interrupted", \
            result["teardown"]
        assert (Path(result["artifacts"]) / "result.json").is_file() and "leftovers on pve-lab: not read: interrupted" in \
            result["leftovers"], result["leftovers"]

    # Round 2, finding 5: the run's domain is the one the validation-only profiles are tied to.
    assert pv.DOMAIN == pv.inputs.VALIDATION_DOMAIN


def test_storage_protection_entry_and_target():
    args = pv.parse(["storage-protection", "--owner", "x", "--group", "nvme"])
    assert args.group == "nvme" and args.command == pv.PROTECT_MACHINE
    with contextlib.redirect_stderr(io.StringIO()):
        try:
            pv.parse(["storage-protection", "--owner", "x", "--group", "other"])
            raise AssertionError("an unknown group")
        except SystemExit:
            pass
    text = (ROOT / "Makefile").read_text()
    recipe = text[text.index("\nproxmox-install-validate-storage-protection:"):]
    recipe = recipe[:recipe.index("\n\n")]
    assert 'test "$(PROXMOX_VALIDATION_APPROVED)" = yes' in recipe and '[[ "$$DISPOSABLE_OWNER" =~ $(DISPOSABLE_OWNER_RE) ]]' in recipe
    assert "^(refusals|mirror|rpool-beside-ext4|pve-beside-zfs|nvme)$$" in recipe and \
        set(pv.PROTECT_GROUPS) == {"refusals", "mirror", "rpool-beside-ext4", "pve-beside-zfs", "nvme"}
    assert ("scripts/proxmox-install-validate.py storage-protection --group \"$(PROXMOX_PROTECTION_GROUP)\" --owner "
            '"$$DISPOSABLE_OWNER"') in recipe
    assert "proxmox-install-validate-storage-protection" in text[text.index(".PHONY: proxmox-install-live-discovery"):][:300]
    # Every case of the table is in exactly one group; every group's VM is the storage-protection machine.
    assert sorted(c for g in pv.PROTECT_GROUPS.values() for c in g) == sorted(pv.PROTECT_CASES)
    assert pv.StorageProtection.MACHINE == "storage-protection" and pv.StorageProtection.MACHINE in pv.dv.MACHINES


def test_single_stick_entry_and_target():
    assert pv.parse(["single-stick", "--owner", "x", "--download"]).download is True
    text = (ROOT / "Makefile").read_text()
    recipe = text[text.index("\nproxmox-install-validate-single-stick:"):]
    recipe = recipe[:recipe.index("\n\n")]
    assert 'test "$(PROXMOX_VALIDATION_APPROVED)" = yes' in recipe and '[[ "$$DISPOSABLE_OWNER" =~ $(DISPOSABLE_OWNER_RE) ]]' in recipe
    assert ("$(DOKU_SECRETS) run /pve-management /netbox -- $(VENV)/bin/python scripts/proxmox-install-validate.py "
            'single-stick --owner "$$DISPOSABLE_OWNER"') in recipe
    assert "proxmox-install-validate-single-stick" in text[text.index(".PHONY: proxmox-install-live-discovery"):][:200]
    machine = pv.dv.MACHINES[pv.STICK_MACHINE]
    assert machine["memory_mib"] == 6144 and machine["disks"] == pv.dv.MACHINES[pv.INSTALL_MACHINE]["disks"]


# ── The single-media run (#1236 increment 3) ─────────────────────────────────────────────────────────────────────
# The VM's stick runs the package's real launcher (media.main: identify, housekeeping, the boot step, the results, the
# discovery, the bundle) and its real console (app.handle and screens.render on the real model), in a thread whose
# output is the serial port: frames as a terminal draws them, lines as the launcher prints them. Each stick's PROVDATA
# is the tree stick.assemble gave the assembly (copied by the engine's stand-in), kept across its boots; GRUB's flag,
# the answer the boot step writes and the installer's targets from it; the installed system's first boot writes its
# report onto the stick.

import curses  # noqa: E402
import threading  # noqa: E402

fake_media = load("test_media", ROOT / "tools/doku_proxmox_bootstrap/tests/test_media.py")
media, stick_module = fake_media.media, fake_media.stick
tui_model = media.model  # the console's model, as the launcher imports it
app, screens = fake_media.app, fake_media.screens
STICK_SERIAL = "QEMU_QEMU_USB_HARDDRIVE_1-0000:00:1d.7-1-0:0"  # what udev names a QEMU usb-storage disk by (synthetic)
PROTECT_KINDS["old-stick"] = ["gpt", "vfat", "vfat", "ext4", "vfat", "ext4"]
PROTECT_KINDS["old-install"] = ["lvm2_member"]  # the onsite group's existing installation (validation.OLD_INSTALL)
KEYS = {b"\x1b[B": curses.KEY_DOWN, b"\x1b[A": curses.KEY_UP, b"\r": "\r"}
REAL_SIGNAL = signal.signal


def thread_signal(number, handler):
    """signal.signal for the launcher's thread: Python sets handlers in the main thread only (the run's own there)."""
    if threading.current_thread() is threading.main_thread():
        return REAL_SIGNAL(number, handler)
    return signal.SIG_DFL


class PowerCut(BaseException):
    """The VM stopped while its live system waited for a key."""


class MediaEngines(Engines):
    """Engines, and each single-media stick's PROVDATA as the assembly was given it (its datafs mount), copied into a
    tree of its own (boot, answer, data) under the image's SHA-256; a mark in the image makes each image distinct."""

    def __init__(self, world):
        super().__init__()
        self.world = world

    def __call__(self, argv, **kwargs):
        mounts = {}
        for i, a in enumerate(argv):
            if a == "-v":
                host, inside, _ = argv[i + 1].rsplit(":", 2)
                mounts[inside] = Path(host)
        done = super().__call__(argv, **kwargs)
        datafs = mounts.get(f"{stick_module.MEDIA_SOURCE}/datafs")
        if datafs is not None and "truncate -s" in argv[-1]:
            self.world.made += 1
            image = mounts["/work"] / "stick.img"
            with open(image, "r+b") as stream:
                stream.seek(1024 ** 2)
                stream.write(f"synthetic stick {self.world.made}".encode())
            tree = self.world.base / f"stick-tree-{self.world.made}"
            shutil.copytree(datafs, tree / "data", symlinks=True)
            (tree / "boot" / "EFI" / "debian").mkdir(parents=True)
            (tree / "boot" / "EFI" / "debian" / "grubenv").write_bytes(stick_module.grubenv(False))
            (tree / "answer").mkdir()
            self.world.trees_made[pv.artifacts.sha256_file(image)] = tree
        return done


class LiveHost(fake_media.FakeHost):
    """test_media's live system on this VM: the stick sdb, the VM's disks as the collector sees them, a disk that
    carries the stick's labels while the old stick image is on scsi4, keys from the serial port."""

    def __init__(self, launcher, root):
        super().__init__(root)
        self.launcher, self.world = launcher, launcher.world
        self.properties = {"ID_SERIAL": STICK_SERIAL}
        if self.world.disks.get(pv.OLD_STICK_SLOT) == "old-stick" and not self.world.old_stick_hidden:
            self.listing += fake_media.stick_devices("/dev/sdc", tran="sata", rm=False)

    def collect(self):
        self.collections += 1
        return self.world.observation()

    def read_links(self):
        return {}

    def pause(self, prompt):
        """As Host.pause on a terminal: the keys typed before the prompt dropped (setcbreak's flush), then the prompt,
        then one key."""
        with self.launcher.cond:
            self.launcher.keys.clear()
        self.launcher.emit(prompt + "\r\n")
        self.launcher.key()


class Launcher:
    """The stick's live boots on the VM, one after another (a reboot boots the stick again; GRUB's flag then starts
    the installer), in a thread that runs until it needs a key; the serial port's stream."""

    def __init__(self, world, case):
        self.world, self.case = world, case
        self.cond, self.out, self.keys = threading.Condition(), bytearray(), []
        self.state, self.killed, self.errors = "running", False, []
        self.thread = threading.Thread(target=self.main, daemon=True)
        self.thread.start()

    def emit(self, text):
        with self.cond:
            self.out += text.encode()
            self.cond.notify_all()

    def key(self):
        with self.cond:
            self.state = "waiting"
            self.cond.notify_all()
            while not self.keys and not self.killed:
                self.cond.wait()
            if self.killed:
                raise PowerCut
            self.state = "running"
            return self.keys.pop(0)

    def loop(self, session, environment, on_frame=None):
        view = screens.View()
        while True:
            lines = screens.render(session, view, screens.MIN_ROWS, screens.MIN_COLS)
            self.emit("\x1b[H\x1b[2J" + "\r\n".join(lines))
            session, view, done = app.handle(session, view, self.key(), environment)
            if done:
                return session

    def main(self):
        try:
            while True:
                tree = self.world.trees[self.case]
                host = LiveHost(self, tree)
                self.world.launcher_boots.append(self.case)
                try:
                    media.main(host=host, clock=self.world.now, loop=self.loop,
                               say=lambda line: self.emit(line + "\r\n"), mounts=tree)
                except fake_media.Refused as error:
                    self.emit(f"DOKU-MEDIA refused: {error}\r\n")
                    while True:  # the launcher leaves a shell
                        self.key()
                if "reboot" in host.events:
                    if self.world.grub(self.case) == "install":
                        self.emit(pv.STICK_FOUND + "\r\n")
                        return
                    continue
                assert host.events[-1] == "poweroff", host.events
                self.world.proxmox.status = "stopped"
                return
        except PowerCut:
            pass
        except BaseException as error:  # noqa: BLE001 the test reports it
            self.errors.append(error)
            self.world.thread_errors.append(f"{type(error).__name__}: {error}")
        finally:
            with self.cond:
                self.state = "done"
                self.cond.notify_all()

    def read(self, timeout):
        with self.cond:
            while not self.out and self.state == "running":
                if not self.cond.wait(30):
                    raise AssertionError("the live system neither printed nor waited for 30 s")
            if self.out:
                data = bytes(self.out)
                self.out.clear()
                return data
        self.world.clock.sleep(timeout)
        return b""

    def write(self, data):
        with self.cond:
            self.keys.append(KEYS.get(data, data.decode()))
            self.state = "running"
            self.cond.notify_all()

    def kill(self):
        with self.cond:
            self.killed = True
            self.cond.notify_all()
        self.thread.join(30)
        assert not self.thread.is_alive(), "the live system did not stop"


class MediaWorld(ProtectWorld):
    """ProtectWorld with the single-media sticks: each stored stick's tree, the VM's args (live or attached, which
    stick), the launcher on the serial port, GRUB's flag, the installation from the answer the boot step wrote, the
    installed system (its first boot's report onto the stick, SSH), the card's counters."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.made, self.trees_made, self.trees = 0, {}, {}
        self.launcher, self.launcher_boots, self.thread_errors = None, [], []
        self.answer_targets, self.installs, self.first_booted = [], 0, False
        self.started = datetime.datetime.now(datetime.timezone.utc)
        self.guest_sends = False  # the guest sends frames during its second live boot
        # InstallWorld's installed system, its first boot after any plan of the run (the fake clock runs fast)
        later = (self.started + datetime.timedelta(hours=6)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.network_key, self.disk_key, self.done_after = HOST_KEY, HOST_KEY, [later, later]
        self.pinned, self.ssh_calls, self.passwords, self.overrides = None, [], [], {}
        self.private_keys = "/etc/ssh/ssh_host_ed25519_key\n/etc/ssh/ssh_host_rsa_key\n"
        self.kept_changes_late, self.kept, self.issue = False, None, None
        # failure injections
        self.report_differs = False  # the report on the stick is not the one the system's files give
        self.no_first_boot_report = False
        self.old_stick_hidden = False  # the launcher does not see the old stick's labels
        self.grub_keeps_flag = False  # GRUB starts the installer without clearing the flag
        self.break_confirmation = False  # the stale control's handoff: its confirmation damaged on the stick
        # The VM's Debian after its attached boot: the kernel that runs (the generic one PROTECT_TOOLS made the default)
        # and whether it sees the stick; the genericcloud kernel has no USB at all.
        self.debian_kernel, self.debian_usb = "6.12.123+deb13-amd64", True
        self.no_old_install = False  # OLD_INSTALL answers ready but leaves the disk blank
        self.used_read = None  # what READ_USED finds instead of the stick's used/ handoffs (a {name: files} map)
        self.used_alter = None  # a change made to each used/ plan as READ_USED reads it (plan -> plan)

    def now(self):
        """Real time and the fake clock's advance: the stages stamp envelopes and plans on the real clock."""
        return datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=self.clock())

    def tick(self):
        if self.stops_at is not None and self.clock() >= self.stops_at:
            self.stops_at, self.proxmox.status = None, "stopped"
            if self.boot == "install":
                self.installs += 1
                for slot, zfs in self.answer_targets:
                    self.disks[slot] = "installed-zfs" if zfs else "installed-ext4"
                    self.version[slot] += 1

    def grub(self, case):
        """The stick's GRUB at a boot: the flag set → the menu clears it and starts the installer, with the answer the
        boot step wrote on PROXMOX-AIS; otherwise the live system."""
        tree = self.trees[case]
        env = tree / "boot" / "EFI" / "debian" / "grubenv"
        if stick_module.flag_of(env.read_bytes()) != "install":
            return "live"
        if not self.grub_keeps_flag:
            env.write_bytes(fake_media.grub_cleared())
        text = (tree / "answer" / media.ANSWER_FILE).read_text()
        values = re.findall(r'^filter\.(ID_SERIAL|ID_SERIAL_SHORT|ID_WWN) = "([^"]+)"$', text, re.M)
        seen = self.observation()
        slots = dict(zip((d["name_kernel"] for d in seen["storage"]), self.attached()[0] + ["stick"]))
        self.answer_targets = [(slots[d["name_kernel"]], 'filesystem = "zfs' in text) for d in seen["storage"]
                               if any(d["udev"].get(k) == v for k, v in values)]
        self.boot, self.stops_at = "install", self.clock() + self.install_seconds
        return "install"

    def tree_digest(self, case):
        digest = hashlib.sha256(self.local[f"stick-{case}"].encode())
        for path in sorted(self.trees[case].rglob("*")):
            digest.update(str(path.relative_to(self.trees[case])).encode())
            if path.is_file():
                digest.update(path.read_bytes())
        return digest.hexdigest()

    def stop_launcher(self):
        if self.launcher is not None:
            self.launcher.kill()
            self.launcher = None

    def observation(self):
        seen = super().observation()
        if self.args is not None and self.args[0] in ("live", "attached"):
            disk = fake_live.vm_disk("sdf", STICK_SERIAL, ["gpt", "pmbr", "vfat", "vfat", "ext4", "vfat", "ext4"],
                                     4 * 1024 ** 3)
            disk.update(kind="usb", removable=True, model="QEMU USB HARDDRIVE",
                        udev={"ID_SERIAL": STICK_SERIAL, "ID_MODEL": "QEMU_USB_HARDDRIVE", "ID_BUS": "usb"})
            seen["storage"].append(disk)
        return seen

    def first_boot_report(self):
        """What the installed system's first-boot step writes onto the stick: stick-write.pl's JSON of its files."""
        facts = self.facts()
        if self.report_differs:
            facts = {**facts, "done": (self.started + datetime.timedelta(hours=7)).strftime("%Y-%m-%dT%H:%M:%SZ") + "\n"}
        results = self.trees["media"] / "data" / "results"
        results.mkdir(exist_ok=True)
        (results / "lab-disp-02-20270101T000000Z.json").write_bytes(validation.first_boot_report_bytes(facts))

    def facts(self):
        answers = self.answers()
        return {f: answers[f"cat /root/doku-install-report/{f}"] for f in validation.REPORT_FACTS}

    # the host
    def script(self, name, *args, timeout=1800, data_path=None):
        if name not in ("put-stick", "boot-media", "free-stick", "stop", "boot-disk", "tap", "sha256-stick",
                        "powerdown", "stick-leftovers", "unstick"):
            return super().script(name, *args, timeout=timeout, data_path=data_path)
        assert name in pv.HOST_SCRIPTS and (data_path is None) == (name not in pv.UPLOADS), (name, data_path)
        args = tuple(map(str, args))
        self.scripts.append((name, *args))
        self.tick()
        status = self.proxmox.status
        if name == "put-stick":
            vmid, case, sha, size = args
            assert case in pv.MEDIA_CASES and pv.artifacts.sha256_file(data_path) == sha
            self.local[f"stick-{case}"], self.trees[case] = sha, self.trees_made.pop(sha)
            if case == "stale" and self.break_confirmation:
                (self.trees[case] / "data" / "session" / "handoff" / "confirmation.json").write_text("{}\n")
            return "stored\n"
        if name == "boot-media":
            vmid, lease, case, mode, slot = args
            assert status == "stopped" and self.args is None and f"stick-{case}" in self.local and lease == UP["lease"]
            assert mode == "attached" or slot in ("scsi1", "scsi2"), (mode, slot)
            self.args, self.order, self.proxmox.status = (mode, case), slot, "running"
            if mode == "attached":
                if slot == pv.OS_SLOT:
                    self.boot = "debian"
                    self.version[pv.OS_SLOT] += 1
                else:
                    assert self.disks[slot].startswith("installed"), (slot, self.disks[slot])
                    self.boot = "installed"
                    if not self.first_booted and not self.no_first_boot_report:
                        self.first_boot_report()
                    self.first_booted = True
            elif self.grub(case) != "install":
                self.boot = "launcher"
            return ""
        if name == "stop":
            assert args[1] == UP["lease"]
            self.stop_launcher()
            self.proxmox.status, self.stops_at, self.args = "stopped", None, None
            return ""
        if name == "boot-disk":
            vmid, lease, slot = args
            assert status == "stopped" and self.args is None and lease == UP["lease"]
            if slot == pv.OS_SLOT:
                self.boot = "debian"
                self.version[pv.OS_SLOT] += 1
            else:
                assert self.disks[slot].startswith("installed")
                self.boot = "installed"
            self.proxmox.status = "running"
            return ""
        if name == "powerdown":
            assert status == "running" and self.boot == "installed"
            self.proxmox.status = "stopped"
            return "sent\n"
        if name == "tap":
            assert status == "running"
            rx = 3 if self.guest_sends and self.launcher_boots.count("media") >= 2 else 0  # frames of the second boot
            return f"rx_packets {rx}\nrx_bytes {rx * 90}\ntx_packets 4\n"
        if name == "sha256-stick":
            assert status == "stopped"
            return self.tree_digest(args[1]) + "\n"
        if name == "free-stick":
            cases = pv.MEDIA_CASES if len(args) == 1 else (args[1],)
            removed = [c for c in cases if self.local.pop(f"stick-{c}", None)]
            return "".join(f"removed {c}\n" for c in removed) + "done\n"
        if name == "unstick":
            self.args = None
            return "done\n"
        assert name == "stick-leftovers"
        self.leftovers_read += 1
        return (self.leftover or "none") + "\n"

    def console(self, vmid):
        assert vmid == 902 and self.proxmox.status == "running" and self.args is not None
        world = self
        if self.boot == "launcher":
            if self.launcher is None:
                self.launcher = Launcher(self, self.args[1])
            source = self.launcher
        else:
            pending = [(pv.STICK_FOUND + "\r\n").encode()] if self.boot == "install" else []

            class Source:
                def read(self, timeout):
                    if pending:
                        return pending.pop()
                    world.clock.sleep(timeout)
                    return b""

                def write(self, data):
                    pass
            source = Source()

        class Stream:
            def read(self, timeout):  # as SerialStream: once the VM stopped, its console has closed (round 3, finding 1)
                if world.proxmox.status == "stopped":
                    world.clock.sleep(0.1)
                    raise pv.bootstrap.Refused("the serial console closed")
                data = source.read(timeout)
                world.tick()  # the VM may have powered off while the read waited: QEMU gone, the console with it
                if world.proxmox.status == "stopped" and not data:
                    raise pv.bootstrap.Refused("the serial console closed")
                return data

            def write(self, data):
                source.write(data)

            def close(self):
                world.events.append("console closed")
        return Stream()

    # the VM's Debian system
    def root(self, ip, script, *args, data=b"", timeout=900):
        if script == validation.USB_READY:
            self.guest_calls.append((script, args))
            sees = self.debian_usb and "-cloud-" not in self.debian_kernel and self.boot == "debian"
            return 0, f"kernel {self.debian_kernel}\n" + ("usb sdf\n" if sees else "") + "usb listed\n", ""
        if script == validation.OLD_STICK:
            (slot,) = args
            assert self.disks[slot] == "blank"
            self.guest_calls.append((script, args))
            self.disks[slot], self.version[slot] = "old-stick", self.version[slot] + 1
            return 0, "".join(f"label /dev/sde{n} {label}\n" for n, label in media.LABELS.items()) + "old stick ready\n", ""
        if script == validation.UNCLEAN_EXT4:
            (slot,) = args
            assert self.disks[slot] == "blank"
            self.guest_calls.append((script, args))
            self.disks[slot], self.version[slot] = "ext4", self.version[slot] + 1
            return 0, "features has_journal ext_attr needs_recovery extent 64bit\nunclean ext4 mounted\n", ""
        if script == validation.OLD_INSTALL:
            (slot,) = args
            assert self.disks[slot] == "blank" and self.args == ("attached", "universal"), (slot, self.args)
            self.guest_calls.append((script, args))
            if not self.no_old_install:
                self.disks[slot], self.version[slot] = "old-install", self.version[slot] + 1
            return 0, "signature LVM2_member\nold installation ready\n", ""
        if script == validation.READ_USED:
            assert self.args is not None and self.args[0] == "attached", self.args
            self.guest_calls.append((script, args))
            lines = []
            if self.used_read is not None:
                for name, files in self.used_read.items():
                    lines.append(f"DOKU-USED {name}")
                    lines += [f"DOKU-USED-FILE {f} {base64.b64encode(json.dumps(v).encode()).decode()}"
                              for f, v in files.items()]
                return 0, "\n".join(lines + ["used read"]) + "\n", ""
            for d in sorted((self.trees[self.args[1]] / "data" / "used").glob("*/")):
                lines.append(f"DOKU-USED {d.name}")
                for f in ("plan.json", "input.json"):
                    data = (d / f).read_bytes()
                    if f == "plan.json" and self.used_alter is not None:
                        data = json.dumps(self.used_alter(json.loads(data))).encode()
                    lines.append(f"DOKU-USED-FILE {f} {base64.b64encode(data).decode()}")
            return 0, "\n".join(lines + ["used read"]) + "\n", ""
        if script in (validation.READ_INSTALLED, validation.READ_INSTALLED_ZFS):
            self.guest_calls.append((script, args))
            slots = [a.rsplit("drive-", 1)[1] for a in args]
            zfs = script == validation.READ_INSTALLED_ZFS
            assert all(self.disks[s] == ("installed-zfs" if zfs else "installed-ext4") for s in slots), slots
            issue = self.issue if self.issue is not None else f"ED25519 {validation.fingerprint(self.disk_key)}\n"
            return 0, (f"DOKU-INSTALLED-KEYS\n{self.disk_key} root@lab-disp-02\nssh-rsa AAAAB3Nza root@lab-disp-02\n"
                       f"DOKU-INSTALLED-REPORT status\nhostname 0\nDOKU-INSTALLED-REPORT done\n{self.done_after[0]}\n"
                       f"DOKU-INSTALLED-REPORT cluster\nstandalone\nDOKU-INSTALLED-REPORT issue\n{issue}"
                       "DOKU-INSTALLED-END\n"), ""
        return super().root(ip, script, *args, data=data, timeout=timeout)

    # the installed system
    def port_open(self, ip):
        self.tick()
        return self.proxmox.status == "running" and self.boot in ("debian", "installed")

    def keyscan(self, ip):
        return self.network_key if self.port_open(ip) and self.boot == "installed" else ""

    pin = InstallWorld.pin
    ssh = InstallWorld.ssh

    def answers(self):
        seen = json.loads((ROOT / "tools/doku_proxmox_bootstrap/tests/fixtures/hardware-observation.json").read_text())
        mac = next(c["mac_permanent"] for c in seen["network"] if not c["wireless"])
        facts = InstallWorld.answers(self)
        facts = {**facts, "cat /sys/class/dmi/id/product_uuid": seen["identity"]["system"]["uuid"] + "\n",
                 "cat /sys/class/dmi/id/product_serial": seen["identity"]["system"]["serial"] + "\n",
                 "ip -j address": json.dumps([{"ifname": "vmbr0", "address": mac, "addr_info": [
                     {"family": "inet", "local": "192.168.0.242", "prefixlen": 24}]}])}
        report = {f: facts[f"cat /root/doku-install-report/{f}"] for f in validation.REPORT_FACTS}
        facts[validation.report_facts_command()] = "".join(
            f"{validation.REPORT_FACTS_MARK} {f} {base64.b64encode(v.encode()).decode()}\n" for f, v in report.items())
        facts[pv.FIRST_BOOT_UNITS] = ("DOKU-UNIT proxmox-first-boot-network-online.service\n"
                                      "Id=proxmox-first-boot-network-online.service\nActiveState=inactive\n"
                                      "Result=success\nBefore=doku-first-boot-stick.service\n"
                                      "before doku-first-boot-stick.service\nDOKU-STICK-STEP\nwritten\n")
        return facts


class FakeMediaTools(FakeProtectTools):
    def __init__(self, world):
        super().__init__(world)
        self.run = MediaEngines(world)  # the controls' sticks, through Tools.media_control_stick

    def stage_engine(self):
        return MediaEngines(self.world)


@contextlib.contextmanager
def media_world():
    with install_world(MediaWorld) as w, unittest.mock.patch.object(signal, "signal", thread_signal):
        try:
            yield w
        finally:
            w.stop_launcher()


def single_media(w, group, keep=False):
    run = pv.SingleMedia(w, w, w, FakeInstalled(w), FakeMediaTools(w), w.settings, b"# collector.py\n", w.base / "out",
                         "fixture-owner", "24h", CONTROLLER_KEY, keep_on_failure=keep, settings_path=w.settings_path,
                         group=group)
    run.now = w.now
    w.run_object = run
    with contextlib.redirect_stderr(io.StringIO()):
        return run.run()


def test_the_single_media_runs():
    """Both groups end to end on the fake VM, the launcher and its console the package's own: every one of the twelve
    points shown by its checks, the keys an operator types, the controls refused by the boot step, one installation,
    the report read back from the stick, nothing of the sticks left."""
    for group in ("ext4", "mirror"):
        with media_world() as w:
            code, result = single_media(w, group)
            assert not w.thread_errors, w.thread_errors
            assert code == 0 and result["status"] == "ok", (group, result.get("error"), failed_checks(result))
            assert all(result["points"][p]["ok"] for p in pv.POINTS), {p: v for p, v in result["points"].items()
                                                                        if not v["ok"]}
            assert w.installs == 1, "one installation: the controls and the result boot install nothing"
            installed = {"ext4": {"scsi2": "installed-ext4"}, "mirror": {"scsi1": "installed-zfs", "scsi2": "installed-zfs"}}
            assert {s: k for s, k in w.disks.items() if k.startswith("installed")} == installed[group], w.disks
            assert w.disks["scsi3"] == "ext4" and w.disks["scsi4"] == "blank", "the unclean disk kept, the old stick wiped"
            assert result["controls"]["stale"]["reasons"][0].startswith(pv.CONTROLS["stale"]), result["controls"]
            assert any(r.startswith(pv.CONTROLS["expired"]) for r in result["controls"]["expired"]["reasons"])
            # the boots of the stick's live system: the old-stick control, the two controls, the handoff, its boot step,
            # the result boot
            assert w.launcher_boots == ["universal", "stale", "expired", "media", "media", "media"], w.launcher_boots
            keys = result["keys"]
            assert keys[:5] == ["2", "3", "5", "6", "4"] and keys[-3:] == ["Enter", "h", "q"], keys
            point_4 = keys[keys.index("4") + 1:keys.index("6", 5)]
            assert point_4 == (["Down", "Down", "Space"] if group == "ext4" else ["Down", "Down", "Space", "k", "u"]), point_4
            out = Path(result["artifacts"])
            screen = {f: " ".join((out / f).read_text().split()) for f in result["screens"]}  # as one line
            assert any("HANDED OFF: q RESTARTS INTO THE INSTALLATION" in t for t in screen.values())
            if group == "ext4":
                assert result["installation_result"]["status"] == "passed", result["installation_result"]
                made = json.loads((out / "installation-result.json").read_text())
                assert made["plan_digest"] != result["plan_digest"], "the result names the plan the console handed off"
            else:
                assert any("A mirror's targets are changed on the controller" in t for t in screen.values())
            assert "stick.report_agrees" in result["checks"] and result["checks"]["media.network_silent"]["ok"]
            assert result["teardown"]["status"] == "ok" and not any(k.startswith("stick-") for k in w.local), w.local
            left = {p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()}
            assert not [f for f in left if f.endswith((".img", "password.crypt", "answer.toml"))], sorted(left)
            report = (out / "report.md").read_text()
            assert "| 12 | `expired." in report and "Status: ok" in report, report[:2000]


def test_a_screen_is_read_once_it_settled():
    """The fourth single-media run: the awaited words of a message had come, the rest of its line was still on its way,
    and the kept screen had no new digest. shot() reads until the console is quiet, and a console that never is ends."""
    class Clock:
        now = 0.0

        def clock(self):
            return self.now
    pieces = [b"The plan was recomputed: digest 11111111 ", b"-> 22222222. ", b"Target a -> b"]
    live = object.__new__(pv.Live)
    live.console, live.screen = pv.live_route.Console(None, None), pv.terminal.Screen(24, 80)
    live.run = types.SimpleNamespace(d=Clock())

    def pump(seconds):
        live.run.d.now += seconds
        chunk = pieces.pop(0) if pieces else b""
        live.console.raw += chunk
        live.screen.feed(chunk)
        return True
    live.pump = pump
    assert live.shows("The plan was recomputed") and "22222222" not in live.screen
    with tempfile.TemporaryDirectory() as directory:
        run = types.SimpleNamespace(result={"screens": []}, work=Path(directory), password="synthetic-password")
        text = pv.SingleMedia.shot(run, live, "4-target")
    assert "digest 11111111 -> 22222222. Target a -> b" in text, text
    pieces.extend([b"."] * 1000)
    started = live.run.d.now
    live.settle()
    assert live.run.d.now - started <= 16, "a console that never falls quiet does not hold the run"


def test_a_control_waits_for_its_own_line():
    """The third single-media run: control() waited on "bundle \\S+: ", which the refusal's own crypt line satisfied,
    so it never waited for the offer (and in the second run its q went to the pause). Each case's line matches what the
    launcher prints after the key, never a line printed before it; since() reads only what came after a mark."""
    name = "lab-disp-02"
    before = f"{pv.MARK} bundle {name}: its crypt was removed"
    lines = {"stale": f"{pv.MARK} bundle {name}: offered {pv.NO_CREDENTIAL}",
             "expired": f"{pv.MARK} bundle {name}: its authorization expired at 2027-01-01T12:00:00Z by this clock: "
                        "not offered (it holds no crypt)"}
    for case, line in lines.items():
        assert re.search(pv.control_after(case, name), line), case
        assert not re.search(pv.control_after(case, name), before), case
        assert not re.search(pv.control_after(case, name), line.replace(name, "lab-disp-01")), case
    assert not re.search(pv.control_after("expired", name), lines["expired"].replace("holds no crypt", "crypt stays"))
    live = object.__new__(pv.Live)
    live.console = pv.live_route.Console(None, None)
    live.console.raw = (before + "\r\n").encode()
    mark = live.mark()
    live.console.raw += b"\x1b[1mafter\x1b[0m\r\n"
    assert before in live.since(0) and before not in live.since(mark) and "after" in live.since(mark), live.since(mark)


def test_a_control_that_never_powers_off():
    """The second ext4 run (main ceecd2be): the stale control's live system did not power off and its console was lost.
    A live system whose systemctl poweroff fails (the launcher then leaves a shell) and one whose refusal never pauses:
    the control stops naming what did not come and the console's last line, its console text already on disk while
    the run still waits, kept after the failure, and the run tears down."""
    real_wait = pv.SingleMedia.wait_stopped
    for injection, wanted in (
            ("poweroff-fails", "the live system's power-off after the stale control: VM 902 still running after 300 s; "
                               "the console's last line: DOKU-MEDIA refused: systemctl poweroff failed (exit 1): "
                               "Failed to power off system (console-control-stale.txt)"),
            ("no-pause", "the stale control: the refusal's pause did not come within 120 s; the console's last line: ")):
        with media_world() as w, contextlib.ExitStack() as patches:
            seen_while_waiting = []

            def wait(run, vmid, seconds, what, detail=None):
                if "stale control" in what:  # the file is there, filtered, while the run still waits
                    path = run.work / "console-control-stale.txt"
                    seen_while_waiting.append(path.read_text() if path.is_file() else None)
                return real_wait(run, vmid, seconds, what, detail=detail)
            patches.enter_context(unittest.mock.patch.object(pv.SingleMedia, "wait_stopped", wait))

            def poweroff(host):
                host.events.append("poweroff")
                if host.launcher.case == "stale":
                    host.launcher.emit("root:$6$synthetic$notarealhash:0:0\r\n")  # a line the filter must drop
                    raise fake_media.media.Refused("systemctl poweroff failed (exit 1): Failed to power off system")
            if injection == "poweroff-fails":
                patches.enter_context(unittest.mock.patch.object(LiveHost, "poweroff", poweroff, create=True))
            else:
                real_pause = LiveHost.pause

                def pause(host, prompt):  # no terminal: the flow reads no key and prints no prompt
                    if host.launcher.case != "stale":
                        return real_pause(host, prompt)
                patches.enter_context(unittest.mock.patch.object(LiveHost, "pause", pause))
            code, result = single_media(w, "ext4")
            assert not w.thread_errors, w.thread_errors
            assert code == dv.EXIT_VERIFY and wanted in result["error"], (injection, code, result.get("error"))
            assert result["teardown"]["status"] == "ok", result["teardown"]
            kept = (w.run_object.work / "console-control-stale.txt").read_text()
            assert "DOKU-MEDIA boot-step refused" in kept and not any(pv.secret(x, None) for x in kept.split("\n")), kept
            assert "$6$" not in kept and not any("$6$" in x for x in result["console_seen"]["control-stale"])
            assert any("DOKU-MEDIA" in line for line in result["console_seen"]["control-stale"])
            if injection == "poweroff-fails":
                assert seen_while_waiting and seen_while_waiting[0] and "nothing handed off" in seen_while_waiting[0], \
                    seen_while_waiting
                assert "DOKU-MEDIA refused: systemctl poweroff failed" in kept
            else:
                assert not seen_while_waiting, "no wait for a power-off after a missing line"
                assert not result.get("controls"), "the run stopped at the stale control"


def test_the_onsite_group():
    """The onsite group end to end: an on-site authorization in its two steps; scsi1 made an existing installation and
    chosen on the console with nothing preselected, its one signature acknowledged, the card chosen; the host name alone
    refused, then the host name and the disk's short identity; scsi1 installed, scsi2 and the kept disks unchanged; the
    handed-off plan read back from the stick and named by the installation result. No control runs in this group."""
    with media_world() as w:
        code, result = single_media(w, "onsite")
        assert not w.thread_errors, w.thread_errors
        assert code == 0 and result["status"] == "ok", (result.get("error"), failed_checks(result))
        assert all(result["points"][p]["ok"] for p in pv.ONSITE_POINTS), {p: v for p, v in result["points"].items()
                                                                           if not v["ok"]}
        assert 12 not in result["points"] and not result.get("controls"), result.get("controls")
        assert w.installs == 1 and {s: k for s, k in w.disks.items() if k.startswith("installed")} == \
            {"scsi1": "installed-ext4"}, w.disks
        assert w.disks["scsi2"] == "blank" and result["checks"]["excluded.scsi2.unchanged"]["ok"], w.disks
        assert w.disks["scsi3"] == "ext4" and w.disks["scsi4"] == "blank"
        assert w.launcher_boots == ["universal", "media", "media", "media"], w.launcher_boots
        keys = result["keys"]
        point_4 = keys[keys.index("4") + 1:keys.index("3", keys.index("4"))]
        assert point_4 == ["Down", "Space", "a"], point_4
        typed = "".join(k for k in keys[keys.index("7") + 1:] if len(k) == 1 or k == "Enter")
        assert typed == "lab-disp-02Enterlab-disp-02 -scsi1Enterhq", typed
        for name in ("onsite.nothing_preselected", "onsite.target_chosen", "onsite.signature_acknowledged",
                     "onsite.card_chosen", "onsite.short_identity_required", "onsite.plan_recovered",
                     "onsite.old_installation"):
            assert result["checks"][name]["ok"], (name, result["checks"][name])
        out = Path(result["artifacts"])
        made = json.loads((out / "installation-result.json").read_text())
        assert made["status"] == "passed" and "authorization" in result and "plan_digest" not in result, made["status"]
        screen = {f: " ".join((out / f).read_text().split()) for f in result["screens"]}
        assert any("That is not the host name and the disk's short identity" in t for t in screen.values())
        assert result["teardown"]["status"] == "ok" and not any(k.startswith("stick-") for k in w.local), w.local
        left = {p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()}
        assert not [f for f in left if f.endswith((".img", "password.crypt", "answer.toml"))], sorted(left)
        assert "Status: ok" in (out / "report.md").read_text()


def test_onsite_group_failures():
    """The onsite group fails on its own checks and still tears down: the existing installation not made, a disk shown
    preselected, the host name alone confirming, no handoff in used/, another plan there, the armed plan's digest with
    another target, or its target with another digest."""
    real_confirm, real_start = tui_model.confirm, tui_model.start

    def preselected(context, seen, now):  # a disk marked ERASE before any choice
        session = real_start(context, seen, now)
        if session.derived is None:
            return session
        derived = copy.deepcopy(session.derived)
        for d in derived["disks"]:
            if d["udev"].get("ID_SERIAL_SHORT") == "drive-scsi2":
                d["role"] = "target"
        return dataclasses.replace(session, derived=derived)

    def lenient(session, typed, now=None):  # the host name alone confirms
        return real_confirm(session, pv_typed(session, typed), now)

    def pv_typed(session, typed):
        return tui_model.confirmation_text(session) if typed == session.derived["host"]["hostname"] else typed
    other = {"plan": {"digest": "0" * 64, "bound": {"target_disks": []}}, "input": {"host": {"hostname": "lab-disp-02"}}}
    alters = {"other-digest": lambda plan: {**plan, "digest": "0" * 64},
              "other-target": lambda plan: {**plan, "bound": {**plan["bound"], "target_disks": [
                  {"property": "ID_SERIAL", "value": pv.serial_of("scsi2")}]}}}
    for injection, check in (("no-old-install", "onsite.old_installation"),
                             ("preselected", "onsite.nothing_preselected"),
                             ("host-name-alone", "onsite.short_identity_required"),
                             ("no-used", "onsite.plan_recovered"), ("other-plan", "onsite.plan_recovered"),
                             ("other-digest", "onsite.plan_recovered"), ("other-target", "onsite.plan_recovered")):
        with media_world() as w, contextlib.ExitStack() as patches:
            w.no_old_install = injection == "no-old-install"
            w.used_read = {} if injection == "no-used" else {"x": other} if injection == "other-plan" else None
            w.used_alter = alters.get(injection)
            if injection == "preselected":
                patches.enter_context(unittest.mock.patch.object(tui_model, "start", preselected))
            if injection == "host-name-alone":
                patches.enter_context(unittest.mock.patch.object(tui_model, "confirm", lenient))
            code, result = single_media(w, "onsite")
            assert not w.thread_errors, w.thread_errors
            assert code == dv.EXIT_VERIFY and check in failed_checks(result), (injection, code, failed_checks(result))
            assert result["teardown"]["status"] == "ok" and not any(k.startswith("stick-") for k in w.local), injection


def test_single_media_failures():
    """A frame from the guest, a report on the stick that is not the system's, a first boot that wrote none, a control
    refused for another reason than its own, a crypt the refusal left, an old stick the launcher did not see, a flag
    GRUB did not clear, no offer after the pause's key: the run fails on that check and still tears down."""
    cases = [("rx", "media.network_silent"), ("report", "media.result_recovered"),
             ("no-report", "media.result_recovered"), ("other-reason", "stale.refused_by_the_boot_step"),
             ("keep-crypt", "stale.crypt_removed"), ("hidden-old-stick", "kept.launcher_refused"),
             ("flag-kept", "media.no_second_installation"), ("cloud-kernel", "media.usb_ready"),
              ("no-usb", "media.usb_ready"), ("no-offer", "stale.crypt_removed")]
    real_handoff = validation.offline_handoff

    def unaltered(*args, alter=None, **kwargs):  # the stale control's plan as it was confirmed
        return real_handoff(*args, **kwargs)
    for injection, check in cases:
        with media_world() as w, contextlib.ExitStack() as patches:
            w.guest_sends = injection == "rx"
            w.report_differs = injection == "report"
            w.no_first_boot_report = injection == "no-report"
            w.old_stick_hidden = injection == "hidden-old-stick"
            w.grub_keeps_flag = injection == "flag-kept"
            if injection == "cloud-kernel":
                w.debian_kernel = "6.12.123+deb13-cloud-amd64"
            w.debian_usb = injection != "no-usb"
            if injection == "other-reason":
                w.break_confirmation = True
                patches.enter_context(unittest.mock.patch.object(validation, "offline_handoff", unaltered))
            if injection == "keep-crypt":
                patches.enter_context(unittest.mock.patch.object(media, "drop_crypt", lambda *args: None))
            if injection == "no-offer":  # after the key the launcher offers nothing: the control must not pass
                patches.enter_context(unittest.mock.patch.object(media, "offered", lambda *args, **kwargs: None))
            code, result = single_media(w, "ext4")
            assert not w.thread_errors, w.thread_errors
            assert code == dv.EXIT_VERIFY and check in failed_checks(result), (injection, code, failed_checks(result))
            assert result["teardown"]["status"] == "ok", result["teardown"]
            if injection in ("report", "no-report"):
                assert "stick.report_agrees" in failed_checks(result)
            if injection in ("cloud-kernel", "no-usb"):  # before the wipe and the observation: no disk touched
                detail = result["checks"]["media.usb_ready"]["detail"]
                assert ("the cloud kernel 6.12.123+deb13-cloud-amd64, built without USB" in detail
                        if injection == "cloud-kernel" else "0 removable USB disk(s) under kernel" in detail), detail
                assert validation.WIPE not in [c[0] for c in w.guest_calls] and "media.stick_seen" not in result["checks"]
            if injection == "other-reason":
                reasons = result["controls"]["stale"]["reasons"]
                assert reasons and not any(r.startswith(pv.CONTROLS["stale"]) for r in reasons), reasons


def test_the_generic_kernel_and_usb_ready():
    """The VM's Debian gets Debian's generic kernel as GRUB's default (the cloud one has no USB), and the attached boot
    is checked for it and for the one stick (the lead's first single-media run, 2027-01-01)."""
    tools = validation.PROTECT_TOOLS
    assert "apt-get install -y -q --no-install-recommends linux-image-amd64" in tools
    assert "! -name '*-cloud-*'" in tools and "/etc/default/grub.d/99-doku-generic-kernel.cfg" in tools
    assert tools.index("linux-image-amd64") < tools.index("zfs_kernels /boot"), "ZFS built for the generic kernel too"
    assert 'set default=' in tools and "echo \"kernel_default $generic\"" in tools
    assert validation.usb_ready("kernel 6.12.123+deb13-amd64\nusb sdf\nusb listed\n") == ("6.12.123+deb13-amd64",
                                                                                         ["sdf"])
    for out, reason in (("kernel 6.12.123+deb13-cloud-amd64\nusb listed\n", "cloud kernel"),
                        ("kernel 6.12.123+deb13-amd64\nusb listed\n", "0 removable USB disk(s)"),
                        ("kernel 6.12.123+deb13-amd64\nusb sdf\nusb sdg\nusb listed\n", "2 removable USB disk(s)"),
                        ("kernel 6.12.123+deb13-amd64\n", "could not be listed")):
        try:
            validation.usb_ready(out)
            raise AssertionError(out)
        except validation.Refused as refusal:
            assert reason in str(refusal), refusal
    bash = shutil.which("bash")
    if bash:
        assert subprocess.run([bash, "-n", "-c", tools], capture_output=True).returncode == 0
        assert subprocess.run([bash, "-n", "-c", validation.USB_READY], capture_output=True).returncode == 0
        generic_kernel_in_bash(bash)


def generic_kernel_in_bash(bash):
    """GENERIC_KERNEL run by bash against a synthetic /boot and GRUB: apt-get a stand-in, update-grub one that writes
    grub.cfg the way grub-mkconfig names its entries (with or without the submenu) and takes GRUB_DEFAULT from the
    drop-in only when it honours it."""
    uuid = "0123abcd-0000-4000-8000-00000000cafe"
    for submenu, honours, kernels, wanted in (
            (True, True, ["6.12.123+deb13-cloud-amd64", "6.12.123+deb13-amd64"], "kernel_default 6.12.123+deb13-amd64"),
            (False, True, ["6.12.123+deb13-cloud-amd64", "6.12.123+deb13-amd64"], "kernel_default 6.12.123+deb13-amd64"),
            (True, True, ["6.12.123+deb13-cloud-amd64"], "no generic kernel in "),
            (True, False, ["6.12.123+deb13-cloud-amd64", "6.12.123+deb13-amd64"], "GRUB's default is not")):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "boot/grub").mkdir(parents=True)
            (tmp / "bin").mkdir()
            for k in kernels:
                (tmp / f"boot/vmlinuz-{k}").write_text("")
            (tmp / "bin/apt-get").write_text("#!/bin/sh\nexit 0\n")
            entries = "".join(f"menuentry 'Debian, with Linux {k}' $menuentry_id_option 'gnulinux-{k}-advanced-{uuid}' {{\n}}\n"
                              for k in kernels)
            (tmp / "bin/update-grub").write_text(
                "#!/bin/bash\ndefault=0\n"
                + (f"[ -r {tmp}/grubd/99-doku-generic-kernel.cfg ] && . {tmp}/grubd/99-doku-generic-kernel.cfg && "
                   "default=\"$GRUB_DEFAULT\"\n" if honours else "")
                + f"cat > {tmp}/boot/grub/grub.cfg <<CFG\nset default=\"$default\"\n"
                + f"menuentry 'Debian' \\$menuentry_id_option 'gnulinux-simple-{uuid}' {{\n}}\n"
                + (f"submenu 'Advanced options' \\$menuentry_id_option 'gnulinux-advanced-{uuid}' {{\n"
                   if submenu else "")
                + entries.replace("$", "\\$") + ("}\n" if submenu else "") + "CFG\n")
            for f in ("apt-get", "update-grub"):
                (tmp / "bin" / f).chmod(0o755)
            script = "set -euo pipefail\n" + validation.GENERIC_KERNEL.replace("/etc/default/grub.d", f"{tmp}/grubd") \
                .replace("/boot", f"{tmp}/boot")
            done = subprocess.run([bash, "-c", script], capture_output=True, text=True,
                                  env={**os.environ, "PATH": f"{tmp}/bin:{os.environ['PATH']}"})
            said = done.stdout + done.stderr
            assert wanted in said and (done.returncode == 0) == wanted.startswith("kernel_default"), (submenu, honours,
                                                                                                      kernels, said)
            if done.returncode == 0:
                cfg = (tmp / "boot/grub/grub.cfg").read_text()
                entry = f"gnulinux-6.12.123+deb13-amd64-advanced-{uuid}"
                assert f'set default="{f"gnulinux-advanced-{uuid}>" if submenu else ""}{entry}"' in cfg, cfg


def test_media_host_scripts():
    """The single-media host scripts (the lead's condition 4, comment 5510): the stick in its own fixed templates with
    removable=on, live or attached, in the compared list; refusals before any Proxmox command; the card's counters and
    the stored stick's digest read only."""
    bash = shutil.which("bash")
    lease = UP["lease"]
    assert "removable=on" in pv.MEDIA_LIVE and pv.MEDIA_LIVE.endswith(",bootindex=1") and "bootindex" not in pv.MEDIA_ATTACHED
    assert pv.MEDIA_LIVE.count("{") == 1 and pv.MEDIA_ATTACHED.count("{") == 1
    refused = {
        "boot-media": [["902", lease, "install", "live", "scsi1"], ["902", lease, "media", "live", "scsi0"],
                       ["902", lease, "media", "attached", "scsi3"], ["902", lease, "media", "other", "scsi1"],
                       ["100", lease, "media", "live", "scsi1"], ["902", "x", "media", "live", "scsi1"],
                       ["902", lease, "media;x", "live", "scsi1"]],
        "tap": [["100"], ["902;x"], [""]],
        "sha256-stick": [["902", "install"], ["100", "media"], ["902", "../media"]],
        "put-stick": [["902", "medium", "a" * 64, "10"]],
    }
    for name, argvs in refused.items():
        for argv in argvs:
            done = subprocess.run([bash, "-c", pv.HOST_SCRIPTS[name], "host", *argv], capture_output=True, text=True,
                                  timeout=30, env={"PATH": "/nonexistent"}, input="")
            assert done.returncode == 2 and done.stderr.startswith("refused"), (name, argv, done.returncode, done.stderr)

    with tempfile.TemporaryDirectory() as base:
        state, bin_dir = Path(base) / "state", Path(base) / "bin"
        bin_dir.mkdir()
        for name, text in STICK_FAKES.items():
            (bin_dir / name).write_text(text)
            (bin_dir / name).chmod(0o755)
        machine = CONFIG + "scsi4: local-lvm:vm-902-disk-4,size=4G\n"

        def host(script, *args, config=machine, status="stopped", local=(), text=None, marks=()):
            shutil.rmtree(state, ignore_errors=True)
            (state / "local").mkdir(parents=True)
            for mark in marks:
                (state / mark).write_text("")
            (state / "config").write_text(config)
            (state / "status").write_text(status + "\n")
            (state / "log").write_text("")
            for file, mode in local:
                (state / "local" / file).write_bytes(b"synthetic stick")
                (state / "local" / file).chmod(mode)
            env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "STATE": str(state), "TMPDIR": base}
            done = subprocess.run([bash, "-c", text or pv.HOST_SCRIPTS[script], "host", *args], capture_output=True,
                                  timeout=60, env=env)
            return (done.returncode, done.stdout.decode(), done.stderr.decode(), (state / "log").read_text().splitlines(),
                    sorted(p.name for p in (state / "local").iterdir()))

        image = "doku-validation-902-stick-media.img"
        path = f"{state}/local/{image}"
        for mode, slot, template in (("live", "scsi1", pv.MEDIA_LIVE), ("live", "scsi2", pv.MEDIA_LIVE),
                                     ("attached", "scsi0", pv.MEDIA_ATTACHED), ("attached", "scsi2", pv.MEDIA_ATTACHED)):
            code, out, err, log, files = host("boot-media", "902", lease, "media", mode, slot, local=((image, 0o600),))
            assert code == 0 and log[-5:] == [f"qm set 902 --args {template.format(path=path)}", "qm config 902",
                                              f"qm set 902 --boot order={slot}", "qm config 902", "qm start 902"], (err, log)
            # every stop removes it: it is in the list of allowed args, compared exactly
            code, out, err, log, files = host("stop", "902", lease, config=machine + f"args: {template.format(path=path)}\n",
                                              status="running")
            assert code == 0 and "qm set 902 --delete args" in log, (mode, err)
        code, out, err, log, files = host("boot-media", "902", lease, "media", "live", "scsi1", local=((image, 0o600),),
                                          marks=("args-mangled",))
        assert code == 3 and "not the stick's" in err and "qm start 902" not in log, "args read back before the start"
        other = pv.MEDIA_LIVE.format(path=path).replace("removable=on,", "")
        code, out, err, log, files = host("stop", "902", lease, config=machine + f"args: {other}\n", status="running")
        assert code == 2 and "qm set 902 --delete args" not in log, "without removable=on it is no template of the list"
        for kwargs, words in (({"config": CONFIG}, "not a storage-protection machine"), ({}, "not a stored stick"),
                              ({"local": ((image, 0o644),)}, "root's only"),
                              ({"local": ((image, 0o600),), "config": machine + "args: -device foo\n"}, "already has args"),
                              ({"local": ((image, 0o600),), "status": "running"}, "not stopped")):
            code, out, err, log, files = host("boot-media", "902", lease, "media", "live", "scsi1", **kwargs)
            assert code == 2 and words in err and not [x for x in log if x.startswith(("qm set", "qm start"))], (words, err)
        # sha256-stick: the stored stick's digest, the VM stopped; tap: the running VM's counters, read only
        code, out, err, log, files = host("sha256-stick", "902", "media", local=((image, 0o600),))
        assert code == 0 and out.strip() == hashlib.sha256(b"synthetic stick").hexdigest(), (err, out)
        code, out, err, log, files = host("sha256-stick", "902", "media", local=((image, 0o600),), status="running")
        assert code == 2 and "not stopped" in err
        net = Path(base) / "net" / "tap902i0" / "statistics"
        net.mkdir(parents=True)
        for counter, value in (("rx_packets", "0"), ("rx_bytes", "0"), ("tx_packets", "7")):
            (net / counter).write_text(value + "\n")
        text = pv.HOST_SCRIPTS["tap"].replace("/sys/class/net", f"{base}/net")
        assert text != pv.HOST_SCRIPTS["tap"]
        code, out, err, log, files = host("tap", "902", status="running", text=text)
        assert code == 0 and out.splitlines() == ["rx_packets 0", "rx_bytes 0", "tx_packets 7"], (out, err)
        assert not [x for x in log if x.startswith(("qm set", "qm start", "qm stop"))], log
        (net / "rx_packets").write_text("n/a\n")
        code, out, err, log, files = host("tap", "902", status="running", text=text)
        assert code == 2 and "rx_packets" in err
        code, out, err, log, files = host("tap", "902", status="stopped", text=text)
        assert code == 2 and "not running" in err
        # free-stick without a case: every case, the media ones too
        sticks = [(f"doku-validation-902-stick-{c}.img", 0o600) for c in pv.STICK_CASES + pv.MEDIA_CASES]
        code, out, err, log, files = host("free-stick", "902", local=sticks)
        assert code == 0 and files == [] and out.splitlines()[-1] == "done", (out, files)


def test_single_media_entry_and_target():
    args = pv.parse(["single-media", "--owner", "x", "--group", "mirror"])
    assert args.group == "mirror" and args.command == pv.MEDIA_MACHINE
    with contextlib.redirect_stderr(io.StringIO()):
        try:
            pv.parse(["single-media", "--owner", "x", "--group", "nvme"])
            raise AssertionError("an unknown group")
        except SystemExit:
            pass
    text = (ROOT / "Makefile").read_text()
    recipe = text[text.index("\nproxmox-install-validate-single-media:"):]
    recipe = recipe[:recipe.index("\n\n")]
    assert 'test "$(PROXMOX_VALIDATION_APPROVED)" = yes' in recipe and '[[ "$$DISPOSABLE_OWNER" =~ $(DISPOSABLE_OWNER_RE) ]]' in recipe
    assert "^(ext4|mirror|onsite)$$" in recipe and set(pv.MEDIA_GROUPS) == {"ext4", "mirror", "onsite"}
    assert 'scripts/proxmox-install-validate.py single-media --group "$(PROXMOX_MEDIA_GROUP)" --owner' in recipe
    assert "proxmox-install-validate-single-media" in text[text.index(".PHONY: proxmox-install-live-discovery"):][:300]
    assert pv.SingleMedia.MACHINE == "storage-protection" and pv.SingleMedia.MACHINE in pv.dv.MACHINES



def main():
    for test in (test_the_run, test_failures, test_teardown_after_every_failure, test_host_scripts_behave, test_entry_point,
                 test_host_scripts_refuse, test_make_target, test_the_install_run, test_install_failures,
                 test_install_network_matches_the_root, test_install_entry_point, test_install_host_scripts, test_host_transport,
                 test_real_stage_and_installed, test_workstation_space, test_the_single_stick_run, test_single_stick_failures,
                 test_stick_host_scripts, test_nvme_host_scripts, test_protection_package_parts,
                 test_blank_probe, test_metadata_beside_the_enumeration, test_zfs_for_every_kernel, test_the_storage_protection_runs, test_storage_protection_entry_and_target,
                 test_secret_lines, test_stage_detail, test_single_stick_entry_and_target,
                 test_ppm_to_png, test_media_host_scripts, test_single_media_entry_and_target,
                 test_the_single_media_runs, test_a_screen_is_read_once_it_settled,
                 test_a_control_waits_for_its_own_line, test_the_onsite_group,
                 test_onsite_group_failures, test_single_media_failures, test_a_control_that_never_powers_off):
        test()
        print(f"ok {test.__name__}")
    print("proxmox-install-validate: all checks passed")


if __name__ == "__main__":
    main()
