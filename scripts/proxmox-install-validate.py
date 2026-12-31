#!/usr/bin/env python3
"""Proxmox VE installation tooling proven on a disposable VM of pve-lab (#1107 step 3), on scripts/disposable-vm.py's
slot, lease, plan policy and guarded destroy (its `live-discovery` machine).

  scripts/proxmox-install-validate.py live-discovery --owner WHO [--extra-parameters "WORD ..."] [--keep-on-failure]

through `make proxmox-install-live-discovery`, which runs it under doku-secrets with /pve-management (the read-only
Proxmox API and OpenTofu) and /netbox (the lease). The host is reached as scripts/pin-guest-hostkey.sh reaches it: the
workstation's root SSH to pve-lab, with fixed scripts whose arguments the scripts check again.

live-discovery (comment 4769): the route of the first physical discovery, a stock Debian live system booted from a
stick on a machine whose internal disk holds an old Proxmox VE installation, must leave that disk untouched.
  1. `up` of a live-discovery VM (UEFI, OS disk, an 8 GB disk on scsi1, a 1 GB disk on scsi2), verified as any.
  2. From its Debian system: scsi1 made into an old Proxmox VE disk, scsi2 into a FAT stick carrying collector.py
     (doku_proxmox_bootstrap.live: OLD_DISK, STICK); then the VM powers off.
  3. Through the host, the VM stopped: SHA-256 of the whole old disk.
  4. The pinned live image on `media` (the host downloads it and checks its SHA-256; kept if it was there before),
     attached as CD-ROM and booted first.
  5. On the serial console: GRUB's command line boots the image's kernel with its menu entry's parameters (less
     `quiet splash`, plus the serial console and --extra-parameters); then the operator's commands (live.OPERATOR)
     run the collector from the stick; the run reads the state before and after and the observation back.
  6. The live system powers off; SHA-256 of the old disk again; the CD-ROM detached.
  7. Teardown: guarded destroy, lease released, the image removed from `media` if this run put it there; on failure
     with --keep-on-failure, everything is kept.
Result: .local/proxmox-install/validation/live-discovery-<UTC time>/ holds result.json (each check), report.md (for the
work package) and console.txt (the serial console). JSON result on stdout, log on stderr. Exit codes as
disposable-vm.py's: 0 passed, 1 tool failure, 2 refused, 3 conflict, 4 a check failed.
"""
import argparse
import datetime
import hashlib
import importlib.util
import json
import os
import re
import select
import shlex
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools/doku_proxmox_bootstrap/src"))
# Module imports, not `from … import` (tests/collection-adoption.py counts imported names).
import doku_proxmox_bootstrap.cli as bootstrap  # noqa: E402
import doku_proxmox_bootstrap.collector as discovery  # noqa: E402
import doku_proxmox_bootstrap.live as live_route  # noqa: E402

_spec = importlib.util.spec_from_file_location("disposable_vm", ROOT / "scripts/disposable-vm.py")
dv = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(dv)

SETTINGS = ROOT / "services/proxmox-install/settings.yaml"
WORK = ROOT / ".local/proxmox-install/validation"
MACHINE = "live-discovery"
SIZE = "medium"
# The VM's disks inside its guests: QEMU names a SCSI disk without a serial after its drive.
OLD_DISK = {"slot": "scsi1", "serial": "0QEMU_QEMU_HARDDISK_drive-scsi1", "bytes": 8 * 1024 ** 3}
STICK = {"slot": "scsi2", "serial": "0QEMU_QEMU_HARDDISK_drive-scsi2", "bytes": 1 * 1024 ** 3}
STOP_WAIT = 180  # seconds for the Debian system to power off
LIVE_STOP_WAIT = 300  # seconds for the live system to power off after the operator's last command
ISO_NAME = re.compile(r"debian-live-[0-9.]+-amd64-standard\.iso\Z")

HOST_SHA256 = r"""set -euo pipefail
vmid="$1"; slot="$2"
[[ "$vmid" =~ ^90[1-4]$ && "$slot" =~ ^scsi[1-7]$ ]] || { echo "refused: $vmid $slot" >&2; exit 2; }
test "$(qm status "$vmid")" = "status: stopped" || { echo "refused: VM $vmid is not stopped" >&2; exit 2; }
volume="$(qm config "$vmid" | sed -n "s/^$slot: \([^,]*\),.*/\1/p")"
case "$volume" in "local-lvm:vm-$vmid-disk-"[0-9]*) ;; *) echo "refused: $slot of $vmid is '$volume'" >&2; exit 2 ;; esac
path="$(pvesm path "$volume")"
test -b "$path" || { echo "refused: $path is not an active block device" >&2; exit 2; }
sha256sum "$path" | cut -d' ' -f1
"""

HOST_IMAGE = r"""set -euo pipefail
node="$1"; storage="$2"; file="$3"; url="$4"; sha="$5"
[[ "$node" == pve-lab && "$storage" == media && "$file" =~ ^debian-live-[0-9.]+-amd64-standard\.iso$ &&
   "$url" =~ ^https://[A-Za-z0-9./_-]+$ && "$sha" =~ ^[0-9a-f]{64}$ ]] || { echo "refused" >&2; exit 2; }
if pvesm list "$storage" --content iso | awk '{print $1}' | grep -qxF "$storage:iso/$file"; then
  echo present
else
  pvesh create "/nodes/$node/storage/$storage/download-url" --content iso --filename "$file" --url "$url" \
    --checksum "$sha" --checksum-algorithm sha256 >&2
  echo downloaded
fi
sha256sum "$(pvesm path "$storage:iso/$file")" | cut -d' ' -f1
"""

HOST_BOOT_IMAGE = r"""set -euo pipefail
vmid="$1"; volume="$2"
[[ "$vmid" =~ ^90[1-4]$ && "$volume" =~ ^media:iso/debian-live-[0-9.]+-amd64-standard\.iso$ ]] || { echo "refused" >&2; exit 2; }
test "$(qm status "$vmid")" = "status: stopped" || { echo "refused: VM $vmid is not stopped" >&2; exit 2; }
qm set "$vmid" --ide2 "$volume,media=cdrom" --boot "order=ide2;scsi0" >/dev/null
qm start "$vmid"
"""

HOST_DETACH = r"""set -euo pipefail
vmid="$1"
[[ "$vmid" =~ ^90[1-4]$ ]] || { echo "refused" >&2; exit 2; }
test "$(qm status "$vmid")" = "status: stopped" || { echo "refused: VM $vmid is not stopped" >&2; exit 2; }
qm set "$vmid" --delete ide2 --boot "order=scsi0" >/dev/null
"""

HOST_FREE = r"""set -euo pipefail
storage="$1"; file="$2"
[[ "$storage" == media && "$file" =~ ^debian-live-[0-9.]+-amd64-standard\.iso$ ]] || { echo "refused" >&2; exit 2; }
pvesm free "$storage:iso/$file"
"""

HOST_SCRIPTS = {"sha256": HOST_SHA256, "image": HOST_IMAGE, "boot-image": HOST_BOOT_IMAGE, "detach": HOST_DETACH,
                "free": HOST_FREE}


class Failure(dv.Failure):
    pass


def log(message):
    dv.log(message)


# ── Interfaces the tests fake ──────────────────────────────────────────────────────────────────────────────────


class Host:
    """pve-lab over the workstation's root SSH: fixed scripts on standard input, their arguments on the command line."""

    def __init__(self, address=dv.NODE_ADDRESS, ssh="ssh"):
        self.address, self.ssh = address, ssh

    def argv(self, *remote, tty=False):
        return [self.ssh, "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", *(["-T"] if not tty else []),
                f"root@{self.address}", *remote]

    def script(self, name, *args, timeout=1800):
        text = HOST_SCRIPTS[name]
        log(f"root@{self.address}: {name} {' '.join(map(str, args))}")
        try:
            done = subprocess.run(self.argv("bash", "-s", "--", *map(shlex.quote, map(str, args))), input=text, text=True,
                                  capture_output=True, timeout=timeout, env=dv.child_env())
        except (OSError, subprocess.TimeoutExpired) as error:
            raise Failure(dv.EXIT_ERROR, f"host script failed: {error}") from None
        if done.stderr:
            print(done.stderr[-4000:], file=sys.stderr, end="")
        if done.returncode != 0:
            raise Failure(dv.EXIT_GUARD if done.returncode == 2 else dv.EXIT_ERROR,
                          f"host script exited {done.returncode}: {done.stderr.strip()[-300:]}")
        return done.stdout

    def console(self, vmid):
        """The VM's serial port (its QEMU socket on the host) as a byte stream."""
        return SerialStream(subprocess.Popen(self.argv("socat", "-", f"UNIX-CONNECT:/var/run/qemu-server/{int(vmid)}.serial0"),
                                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=sys.stderr,
                                             env=dv.child_env()))


class SerialStream:
    def __init__(self, process):
        self.process = process

    def read(self, timeout):
        ready, _, _ = select.select([self.process.stdout], [], [], timeout)
        if not ready:
            return b""
        chunk = os.read(self.process.stdout.fileno(), 65536)
        if not chunk:
            raise bootstrap.Refused("the serial console closed")
        return chunk

    def write(self, data):
        self.process.stdin.write(data)
        self.process.stdin.flush()

    def close(self):
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(10)
            except subprocess.TimeoutExpired:
                self.process.kill()


class Guest:
    """The VM's Debian system as user debian, with the host key pinned by `up`."""

    def __init__(self, known_hosts, ssh="ssh"):
        self.known_hosts, self.ssh = known_hosts, ssh

    def root(self, ip, script, *args, data=b"", timeout=900):
        command = " ".join(["sudo", "bash", "-c", shlex.quote(script), "doku"] + [shlex.quote(str(a)) for a in args])
        argv = [self.ssh, "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-o",
                f"UserKnownHostsFile={self.known_hosts}", "-o", "ConnectTimeout=10", f"{dv.SSH_USER}@{ip}", command]
        try:
            done = subprocess.run(argv, input=data, capture_output=True, timeout=timeout, env=dv.child_env())
        except (OSError, subprocess.TimeoutExpired) as error:
            return 255, "", str(error)
        return done.returncode, done.stdout.decode("utf-8", "replace"), done.stderr.decode("utf-8", "replace")


# ── The run ────────────────────────────────────────────────────────────────────────────────────────────────────


def by_id(disk):
    return f"/dev/disk/by-id/scsi-{disk['serial']}"


class LiveDiscovery:
    def __init__(self, workflow, host, guest, settings, collector_bytes, work, owner, ttl, ssh_public_key, extra="",
                 keep_on_failure=False, lock_timeout=300, settle=45):
        self.w, self.host, self.guest = workflow, host, guest
        self.d = workflow.d
        self.pins = bootstrap.check_live(settings.get("live") or {})
        self.collector = collector_bytes
        self.work, self.owner, self.ttl, self.key = Path(work), owner, ttl, ssh_public_key
        self.extra, self.keep, self.lock_timeout, self.settle = extra, keep_on_failure, lock_timeout, settle
        self.file = self.pins["url"].rsplit("/", 1)[-1]
        if not ISO_NAME.match(self.file):
            raise Failure(dv.EXIT_GUARD, f"settings.live.url names {self.file!r}, not a Debian live standard image")
        self.volume = f"{dv.MEDIA_DATASTORE}:iso/{self.file}"
        self.line = live_route.kernel_line(self.pins["kernel"], self.pins["parameters"], extra)

    def wait_stopped(self, vmid, seconds, what):
        ends = self.d.clock() + seconds
        while self.d.proxmox.vm_status(dv.NODE, vmid).get("status") != "stopped":
            if self.d.clock() > ends:
                raise Failure(dv.EXIT_VERIFY, f"{what}: VM {vmid} still running after {seconds} s")
            self.d.sleep(5)

    def prepare(self, ip):
        code, out, err = self.guest.root(ip, live_route.OLD_DISK, by_id(OLD_DISK), OLD_DISK["bytes"])
        if code != 0 or out.strip().splitlines()[-1:] != ["old disk ready"]:
            raise Failure(dv.EXIT_ERROR, f"the old disk was not prepared (exit {code}): {err.strip()[-300:]}")
        code, out, err = self.guest.root(ip, live_route.STICK, by_id(STICK), STICK["bytes"], data=self.collector)
        want = hashlib.sha256(self.collector).hexdigest()
        if code != 0 or out.strip().splitlines()[-1:] != ["stick ready"] or f"{want}  /mnt/collector.py" not in out:
            raise Failure(dv.EXIT_ERROR, f"the stick was not prepared with collector.py {want[:16]}… (exit {code}): "
                                         f"{err.strip()[-300:]}")

    def power_off(self, ip):
        self.guest.root(ip, "systemctl poweroff", timeout=60)  # the connection may drop: the VM's state decides

    def old_disk_sha256(self, vmid):
        out = self.host.script("sha256", vmid, OLD_DISK["slot"]).strip()
        if not re.fullmatch(r"[0-9a-f]{64}", out):
            raise Failure(dv.EXIT_ERROR, f"no SHA-256 of the old disk: {out[-100:]!r}")
        return out

    def image(self):
        lines = self.host.script("image", dv.NODE, dv.MEDIA_DATASTORE, self.file, self.pins["url"],
                                 self.pins["sha256"], timeout=3600).split()
        if len(lines) != 2 or lines[0] not in ("present", "downloaded"):
            raise Failure(dv.EXIT_ERROR, f"the live image on {dv.MEDIA_DATASTORE}: unexpected answer {lines!r}")
        if lines[1] != self.pins["sha256"]:
            raise Failure(dv.EXIT_GUARD, f"{self.volume} has SHA-256 {lines[1][:16]}…, not the pinned "
                                         f"{self.pins['sha256'][:16]}…: not booted (remove it by hand)")
        return lines[0] == "downloaded"

    def run(self):
        result = {"action": MACHINE, "image": self.file, "extra_parameters": self.extra, "kernel_line": self.line,
                  "checks": {}, "typed": []}
        self.work.mkdir(mode=0o700, parents=True, exist_ok=False)
        os.chmod(self.work, 0o700)  # mkdir's mode is masked, and a setgid parent passes its bit on
        code, up = self.w.up(self.owner, SIZE, self.ttl, None, self.key, self.keep, self.lock_timeout, machine=MACHINE)
        result["up"] = {k: up.get(k) for k in ("name", "vmid", "address", "lease", "status", "error", "teardown")}
        if code != dv.EXIT_OK:
            return self.finish(code, result, f"up failed: {up.get('error')}")
        name, vmid, ip = up["name"], up["vmid"], dv.host(up["address"])
        result["machine"] = name
        slot = self.w.slot_lock(name).acquire(self.lock_timeout)
        downloaded, console, failure = False, None, None
        try:
            self.prepare(ip)
            self.power_off(ip)
            self.wait_stopped(vmid, STOP_WAIT, "the Debian system's power-off")
            before = self.old_disk_sha256(vmid)
            result["old_disk_before"] = before
            downloaded = self.image()
            self.w.ownership(name, self.owner)  # the VM is still this lease's before the host writes to its config
            self.host.script("boot-image", vmid, self.volume)
            stream = self.host.console(vmid)
            console = live_route.Console(stream.read, stream.write, clock=self.d.clock, sleep=self.d.sleep)
            try:
                live_route.grub_boot(console, self.line, self.pins["initrd"], settle=self.settle)
                live_route.session(console)
            finally:
                stream.close()
            self.wait_stopped(vmid, LIVE_STOP_WAIT, "the live system's power-off")
            after = self.old_disk_sha256(vmid)
            result["old_disk_after"] = after
            self.host.script("detach", vmid)
            result["checks"] = live_route.checks(console.transcript, before, after, OLD_DISK["serial"], STICK["serial"])
            failed = sorted(k for k, v in result["checks"].items() if not v["ok"])
            if failed:
                failure = Failure(dv.EXIT_VERIFY, "checks failed: " + ", ".join(failed))
        except (Failure, bootstrap.Refused, *dv.TOOL_ERRORS) as error:
            failure = error if isinstance(error, dv.Failure) else Failure(
                dv.EXIT_VERIFY if isinstance(error, bootstrap.Refused) else dv.EXIT_ERROR, str(error))
        finally:
            if console is not None:
                result["typed"] = console.typed
                write_private(self.work / "console.txt", console.transcript)
            slot.release()
        if failure is not None and self.keep:
            result["teardown"] = {"status": "kept", "reason": "--keep-on-failure", "image_downloaded": downloaded}
        else:
            result["teardown"] = self.teardown(name, downloaded)
        if failure is None and result["teardown"]["status"] != "ok":
            failure = Failure(dv.EXIT_ERROR, "teardown failed")
        return self.finish(failure.code if failure else dv.EXIT_OK, result, str(failure) if failure else None)

    def teardown(self, name, downloaded):
        code, down = self.w.down(name, self.owner, self.lock_timeout)
        outcome = {"status": "ok" if code == dv.EXIT_OK else "failed", "error": down.get("error"), "checks": down.get("checks")}
        if downloaded:
            try:
                self.host.script("free", dv.MEDIA_DATASTORE, self.file)
                outcome["image_removed"] = True
            except Failure as error:
                outcome.update(status="failed", image_removed=False, image_error=str(error))
        return outcome

    def finish(self, code, result, error):
        result["status"] = "ok" if code == dv.EXIT_OK else "failed"
        if error:
            result["error"] = error
            log(f"FAILED: {error}")
        result["exit_code"] = code
        result["artifacts"] = str(self.work)
        write_private(self.work / "result.json", json.dumps(result, indent=2, default=str) + "\n")
        write_private(self.work / "report.md", live_route.report(result))
        return code, result


def write_private(path, text):
    dv.write_private(path, text)


# ── Entry point ─────────────────────────────────────────────────────────────────────────────────────────────────


def parse(argv):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--state-dir", default=str(ROOT / ".local/disposable"))
    parser.add_argument("--work-dir", default=str(WORK))
    parser.add_argument("--pve-endpoint", default=os.environ.get("DISPOSABLE_PVE_ENDPOINT", f"https://{dv.NODE_ADDRESS}:8006/"))
    parser.add_argument("--cafile", default=os.environ.get("PVE_CA_FILE") or None)
    parser.add_argument("--metrics-url", default=os.environ.get("DISPOSABLE_METRICS_URL", dv.job_metrics.VICTORIAMETRICS_URL))
    parser.add_argument("--known-hosts", default=os.environ.get("KNOWN_HOSTS", str(Path.home() / ".ssh/known_hosts")))
    parser.add_argument("--lock-timeout", type=int, default=300)
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("live-discovery")
    run.add_argument("--owner", required=True)
    run.add_argument("--ttl", default="24h")
    run.add_argument("--ssh-public-key-file", default=str(Path.home() / ".ssh/id_ed25519.pub"))
    run.add_argument("--extra-parameters", default="")
    run.add_argument("--keep-on-failure", action="store_true")
    return parser.parse_args(argv)


def execute(args, deps, host, guest):
    if not dv.OWNER_RE.match(args.owner):
        raise Failure(dv.EXIT_GUARD, "--owner: letters, digits and . _ @ - only, at most 64 characters")
    if not dv.TTL_RE.match(args.ttl) or dv.ttl_seconds(args.ttl) > dv.ttl_seconds(dv.MAX_TTL):
        raise Failure(dv.EXIT_GUARD, f"--ttl: hours or days, at most {dv.MAX_TTL}")
    key_file = Path(args.ssh_public_key_file)
    key = key_file.read_text().strip() if key_file.is_file() else ""
    if not re.fullmatch(r"ssh-ed25519 [A-Za-z0-9+/]+=*( [^\r\n]*)?", key):
        raise Failure(dv.EXIT_GUARD, f"no Ed25519 public SSH key (ssh-ed25519 AAAA… [comment]) in {key_file}")
    try:
        settings = bootstrap.load_settings(SETTINGS)
        stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        run = LiveDiscovery(dv.Workflow(deps, args.pve_endpoint), host, guest, settings,
                            Path(discovery.__file__).read_bytes(), Path(args.work_dir) / f"{MACHINE}-{stamp}", args.owner,
                            args.ttl, key, extra=args.extra_parameters, keep_on_failure=args.keep_on_failure,
                            lock_timeout=args.lock_timeout)
    except bootstrap.Refused as error:
        raise Failure(dv.EXIT_GUARD, str(error)) from None
    return run.run()


def main(argv=None, deps=None, host=None, guest=None):
    args = parse(argv)
    try:
        if deps is None:
            deps = dv.Deps(dv.Runner(), dv.Proxmox(args.pve_endpoint, args.cafile), dv.Metrics(args.metrics_url),
                           args.state_dir, args.known_hosts, doku_netbox=dv.tool("doku-netbox", "DISPOSABLE_DOKU_NETBOX"),
                           tofu=os.environ.get("TOFU", "tofu"), ansible=dv.tool("ansible-playbook", "DISPOSABLE_ANSIBLE_PLAYBOOK"))
        code, result = execute(args, deps, host or Host(), guest or Guest(args.known_hosts))
    except (dv.Failure, *dv.TOOL_ERRORS) as error:
        failure = dv.as_failure(error)
        log(f"FAILED: {failure}")
        code, result = failure.code, {"action": args.command, "status": "failed", "error": str(failure), "exit_code": failure.code}
    print(json.dumps(result, indent=2, default=str))
    return code


if __name__ == "__main__":
    sys.exit(main())
