#!/usr/bin/env python3
"""The on-site stick for named hosts (#1236, on-site selection): their intents, their on-site bundles, one stick.

  scripts/secrets.py run /netbox -- scripts/proxmox-install-onsite.py DEVICE... --decision REF --country C
      --timezone ZONE --keyboard LAYOUT [--valid-hours H] [--authorized DEVICE=DIGEST]... [--name N] [--download]

For each device (its NetBox name) the intent, a deployment input without its hardware (no serial, UUID, disk or MAC),
is made from what the repository declares and the device's NetBox record, never a new copy of a value:
  - hostname: the device's name; domain, gateway and DNS: the site's network context (services/netbox/inventory.yaml,
    config_contexts), whose prefix must hold the address;
  - the management address: the device's primary port in the inventory, else the one address whose `reserved_for`
    names it; never both, never none;
  - the profile: the one deployment profile of the one hardware profile covering the device's type
    (services/proxmox-install/settings.yaml); a standalone one intends no cluster, a member one the one cluster the
    inventory's sources name;
  - the public keys: the set the workstation trusts (ansible/roles/agent_compute, keys/), as the manual installation;
  - the NetBox record (read-only token): its id, last change, status (planned or staged only), asset tag and cluster;
  - a device renamed from an earlier one (`renamed_from`) is repurposed: the earlier identity is retired in the work
    package its `retired_in` names, or the device is refused;
  - the root password: a reference to the secret store's /hosts/<device>, key PROXMOX_ROOT_PASSWORD, never a value.
A device the inventory declares in use (a cluster, a `facts` address, an active status) is refused, and so is a
management address that answers on the network (ping, SSH or the Proxmox port): it is not free to be installed.

Without --authorized the package's onsite-bundle stage makes each host's authorization, prints what it permits and its
digest, and writes nothing usable. Once the operator has authorized every digest, the same command with
--authorized DEVICE=DIGEST for every device (and nothing else changed) checks the free space, makes each bundle (the
crypt made under the secret store's runner for /hosts/<device>, the password reaching openssl on standard input only,
never printed or written), then the release (reused when it checks) and one single-media stick holding every bundle:
.local/proxmox-install/onsite/<N>.img, mode 0600, with its SHA-256, size and the earliest expiry printed. The
bundles' directories are removed once the image holds them. No approval is implied: the stick erases nothing until
the host name is typed on the machine's console, and then only the one disk chosen there.
"""
import argparse
import datetime
import hashlib
import importlib.util
import ipaddress
import json
import os
import re
import shutil
import socket
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools/doku_proxmox_bootstrap/src"))

import doku_proxmox_bootstrap.cli as bootstrap  # noqa: E402
import doku_proxmox_bootstrap.deployment_input as inputs  # noqa: E402
import doku_proxmox_bootstrap.envelope as authorizations  # noqa: E402
import doku_proxmox_bootstrap.stick as sticks  # noqa: E402

SETTINGS = ROOT / "services/proxmox-install/settings.yaml"
INVENTORY = ROOT / "services/netbox/inventory.yaml"
KEYS = ROOT / "keys"
TRUSTED = ROOT / "ansible/roles/agent_compute/defaults/main.yml"
WORK = ROOT / ".local/proxmox-install/onsite"
PACKAGE = ROOT / "tools/doku_proxmox_bootstrap/src"
SECRETS = ROOT / "scripts/secrets.py"
PASSWORD = {"store": "phase", "key": "PROXMOX_ROOT_PASSWORD"}
DEVICE = re.compile(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?")
DIGEST = re.compile(r"[0-9a-f]{64}")
IN_USE = ("active", "offline", "failed", "decommissioning")  # an inventory status that is not free to install
PORTS = (22, 8006)
# What the per-host secret runner inherits: the store's own settings, nothing read from /netbox.
KEPT = ("PATH", "HOME", "LANG", "LC_ALL", "TERM", "USER", "LOGNAME", "TMPDIR", "SSL_CERT_FILE")
KEPT_PREFIXES = ("PHASE_", "SECRET_STORE", "SECRETS_", "DOKU_SECRETS", "AGE_")
MARGIN = 512 << 20


class Refused(Exception):
    pass


def load(path):
    try:
        return yaml.safe_load(Path(path).read_text())
    except (OSError, yaml.YAMLError) as error:
        raise Refused(f"{path}: not readable ({error.__class__.__name__})") from None


def only(items, what):
    if len(items) != 1:
        raise Refused(f"{what}: {len(items)} found, exactly one wanted")
    return items[0]


# ── What the repository declares ──────────────────────────────────────────────────────────────────────────────────


def site_network(inventory):
    """The site's network context (config_contexts): prefix, gateway, one DNS server, domain."""
    site = inventory["site"]["slug"]
    found = [c["data"]["network"] for c in inventory.get("config_contexts") or []
             if site in (c.get("sites") or []) and isinstance((c.get("data") or {}).get("network"), dict)]
    network = only(found, f"the network context of site {site}")
    dns = network.get("dns_servers") or []
    if len(dns) != 1:
        raise Refused(f"the site's network context names {len(dns)} DNS servers: the installer takes one")
    return {"prefix": ipaddress.ip_network(network["prefix"]), "gateway": network["gateway"], "dns": dns[0],
            "domain": network["domain"]}


def declared_device(inventory, device):
    entry = only([d for d in inventory.get("devices") or [] if d.get("name") == device],
                 f"the inventory's device {device}")
    used = [what for what, held in (("a cluster", entry.get("cluster")), ("a facts address", entry.get("facts")),
                                    ("status " + str(entry.get("status")), entry.get("status") in IN_USE)) if held]
    if used:
        raise Refused(f"{device}: the inventory declares it in use ({', '.join(used)}): not installed from a stick")
    return entry


def held_elsewhere(inventory, device, address):
    """The inventory's other holders of the address: another device's port or facts address, an address entry that is
    not this device's reservation (review 5565, W3)."""
    ip, holders = ipaddress.ip_interface(address).ip, []
    for other in inventory.get("devices") or []:
        for port in other.get("ports") or []:
            if port.get("address") and ipaddress.ip_interface(port["address"]).ip == ip and \
                    not (other.get("name") == device and port.get("primary")):
                holders.append(f"{other.get('name')} port {port.get('name')}")
        if other.get("facts") and ipaddress.ip_interface(other["facts"]).ip == ip:
            holders.append(f"{other.get('name')}'s facts address")
    for entry in inventory.get("addresses") or []:
        if ipaddress.ip_interface(entry["address"]).ip == ip and entry.get("reserved_for") != device:
            holders.append(f"the address entry {entry['address']} ({entry.get('status')}"
                           f"{', reserved for ' + entry['reserved_for'] if entry.get('reserved_for') else ''})")
    return holders


def netbox_holders(api, device, address):
    """NetBox's IP records of the address that are not this device's: one assigned to another device's or a virtual
    machine's interface, or an unassigned one that is not a reservation (review 5565, W3)."""
    ip, holders = ipaddress.ip_interface(address).ip, []
    for record in api.list("ipam/ip-addresses", {"address": str(ip)}):
        try:
            if ipaddress.ip_interface(record.get("address")).ip != ip:
                continue
        except ValueError:
            continue
        status = record.get("status")
        status = status.get("value") if isinstance(status, dict) else status
        assigned = record.get("assigned_object") or None
        owner = ((assigned or {}).get("device") or {}).get("name") \
            if record.get("assigned_object_type") == "dcim.interface" else None
        if (assigned is None and status == "reserved") or (assigned is not None and owner == device):
            continue
        holders.append(f"NetBox IP record {record.get('id')} ({status}, "
                       + (f"assigned to {owner or (assigned or {}).get('name') or record.get('assigned_object_type')}"
                          if assigned else "not assigned") + ")")
    return holders


def management_address(inventory, entry):
    device = entry["name"]
    ported = [p["address"] for p in entry.get("ports") or [] if p.get("primary") and p.get("address")]
    reserved = [a["address"] for a in inventory.get("addresses") or []
                if a.get("reserved_for") == device and a.get("status") == "reserved"]
    if ported and reserved:
        raise Refused(f"{device}: a primary port address and a reserved address both name it: one is wrong")
    return ipaddress.ip_interface(only(ported or reserved, f"{device}'s management address (its primary port, or "
                                                             "the reserved address naming it)"))


def profile_of(settings, entry):
    device = entry["name"]
    hardware = [name for name, h in settings["hardware_profiles"].items() if entry.get("type") in h["device_types"]]
    name = only(hardware, f"the hardware profile of {device}'s type {entry.get('type')}")
    deployments = settings["hardware_profiles"][name]["deployment_profiles"]
    if len(deployments) != 1:
        raise Refused(f"{device}: hardware profile {name} allows {len(deployments)} deployment profiles: the on-site "
                      "stick takes a device with exactly one")
    return deployments[0]


def site_cluster(inventory):
    return only(sorted({s["cluster"] for s in (inventory.get("sources") or {}).values() if s.get("cluster")}),
                "the cluster the inventory's sources name")


def trusted_keys():
    files = load(TRUSTED)["agent_compute_authorized_keys"]
    keys = []
    for name in files:
        path = KEYS / name
        if path.parent != KEYS or not path.is_file():
            raise Refused(f"keys/{name}: not a key file of the repository")
        keys += [line.strip() for line in path.read_text().splitlines() if line.strip()]
    if not keys:
        raise Refused("the workstation trusts no public key")
    return keys


# ── What NetBox holds ─────────────────────────────────────────────────────────────────────────────────────────────


def netbox_record(api, device, entry):
    found = [d for d in api.list("dcim/devices", {"name": device}) if d.get("name") == device]
    if not found:
        hint = (f" (the inventory renames {entry['renamed_from']}: the repurpose plan is applied first, "
                "make netbox-repurpose)") if entry.get("renamed_from") else ""
        raise Refused(f"{device}: NetBox holds no device of that name{hint}")
    record = only(found, f"NetBox's device {device}")
    status = record.get("status")
    status = status.get("value") if isinstance(status, dict) else status
    if status not in inputs.INSTALLABLE:
        raise Refused(f"{device}: NetBox status {status!r}: only a planned or staged device is installed")
    if record.get("cluster"):
        raise Refused(f"{device}: NetBox records it as a cluster member: it is retired from the cluster first")
    tag = record.get("asset_tag")
    if not isinstance(tag, str) or not tag:
        raise Refused(f"{device}: NetBox holds no asset tag for it (NetBox owns it: set it there first)")
    return {"id": record["id"], "last_updated": record["last_updated"], "status": status, "asset_tag": tag,
            "in_cluster": bool(record.get("cluster"))}


def intent_for(device, inventory, settings, record, locale, keys):
    entry = declared_device(inventory, device)
    network, address = site_network(inventory), management_address(inventory, entry)
    if address.network != network["prefix"]:
        raise Refused(f"{device}: its address {address} is not in the site's prefix {network['prefix']}")
    profile = profile_of(settings, entry)
    member = settings["deployment_profiles"][profile]["cluster"] == "member"
    previous = None
    if entry.get("renamed_from"):
        if not entry.get("retired_in"):
            raise Refused(f"{device}: renamed from {entry['renamed_from']}, whose retirement no work package records "
                          "(retired_in)")
        previous = {"name": entry["renamed_from"], "retired": True, "work_package": entry["retired_in"]}
    return {
        "source": {"netbox": {"device_id": record["id"], "last_updated": record["last_updated"]}},
        "target": {"name": device, "asset_tag": record["asset_tag"], "kind": "repurposed" if previous else "new",
                   "lifecycle": record["status"], "in_cluster": record["in_cluster"],
                   "intended_cluster": site_cluster(inventory) if member else None, "previous": previous},
        "os": {"product": settings["iso"]["product"], "release": settings["iso"]["release"]},
        "profile": profile,
        "host": {"hostname": device, "domain": network["domain"], "timezone": locale["timezone"],
                 "keyboard": locale["keyboard"], "country": locale["country"], "mailto": f"root@{network['domain']}"},
        "network": {"address": str(address), "gateway": network["gateway"], "dns": network["dns"]},
        "ssh_public_keys": list(keys),
        "secrets": {"root_password": {**PASSWORD, "path": f"/hosts/{device}"}},
        "discrepancies": [],
    }


# ── The network, the disk, the runner ─────────────────────────────────────────────────────────────────────────────


def answering(address, run=subprocess.run, connect=socket.create_connection):
    """What answers at the address: a ping, or a TCP port of PORTS. Nothing answering is what installing needs."""
    heard = []
    code = run(["ping", "-c", "2", "-W", "1", "-q", str(address)], capture_output=True, timeout=10).returncode
    if code == 0:
        heard.append("ping")
    elif code != 1:  # 1: no reply; anything else (2: an error) says nothing about the address (review 5565, W3)
        raise Refused(f"{address}: ping ended with exit {code}: whether the address is in use is unknown")
    for port in PORTS:
        try:
            connect((str(address), port), timeout=1).close()
            heard.append(f"tcp {port}")
        except OSError:
            pass
    return heard


def needed_bytes(settings, release_ready, iso_path, live_path):
    """The image (the release and the live system with the file systems' room) and, when it is made now, the
    release: checked before anything is written."""
    iso, live = Path(iso_path).stat().st_size, Path(live_path).stat().st_size
    return (iso if not release_ready else 0) + int((iso + live) * 1.05) + MARGIN


def runner_env(environ):
    env = {k: v for k, v in environ.items() if k in KEPT or k.startswith(KEPT_PREFIXES)}
    env["PYTHONPATH"] = str(PACKAGE)
    return env


def shown(path):
    path = Path(path)
    return str(path.relative_to(ROOT)) if path.is_relative_to(ROOT) else str(path)


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def site_helpers():
    """scripts/proxmox-install.py's cache of the pinned images and netbox-sync's NetBox address: one copy each."""
    loaded = {}
    for name, file in (("install", "proxmox-install.py"), ("sync", "netbox-sync.py")):
        spec = importlib.util.spec_from_file_location(f"site_{name}", ROOT / "scripts" / file)
        loaded[name] = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(loaded[name])
    return loaded


# ── The run ───────────────────────────────────────────────────────────────────────────────────────────────────────


def authorized_pairs(values, devices):
    pairs = {}
    for value in values:
        device, sep, digest = value.partition("=")
        if not sep or device not in devices or device in pairs or not DIGEST.fullmatch(digest):
            raise Refused(f"--authorized {value!r}: DEVICE=DIGEST, once for each device named, the 64-hex digest")
        pairs[device] = digest
    if pairs and set(pairs) != set(devices):
        raise Refused(f"--authorized: a digest for every device or none (missing: "
                      f"{', '.join(d for d in devices if d not in pairs)})")
    return pairs


def run(args, api, helpers, run_command=subprocess.run, probe=answering, out=print):
    devices = list(dict.fromkeys(args.devices))
    bad = [d for d in devices if not DEVICE.fullmatch(d)]
    if bad or len(devices) != len(args.devices):
        raise Refused(f"devices: each a NetBox device name, once ({', '.join(bad) or 'a name twice'})")
    pairs = authorized_pairs(args.authorized, devices)
    inventory, settings = load(INVENTORY), bootstrap.load_settings(SETTINGS)
    locale = {"country": args.country, "timezone": args.timezone, "keyboard": args.keyboard}
    keys = trusted_keys()
    intents = bootstrap.private_dir(bootstrap.private_dir(WORK) / "intents")
    paths = {}
    for device in devices:
        entry = declared_device(inventory, device)
        management_address(inventory, entry), profile_of(settings, entry)  # the declaration first, then NetBox
        intent = intent_for(device, inventory, settings, netbox_record(api, device, entry), locale, keys)
        address = ipaddress.ip_interface(intent["network"]["address"]).ip
        holders = held_elsewhere(inventory, device, intent["network"]["address"]) + \
            netbox_holders(api, device, intent["network"]["address"])
        if holders:
            raise Refused(f"{device}: {address} is held elsewhere ({'; '.join(holders)}): one of them is wrong")
        heard = probe(address)
        if heard:
            raise Refused(f"{device}: {address} answers on the network ({', '.join(heard)}): the address is in use")
        paths[device] = intents / f"{device}.json"
        bootstrap.iso.write_private(paths[device], (json.dumps(intent, indent=2, sort_keys=True) + "\n").encode())
        out(f"{device}: intent {shown(paths[device])} (profile {intent['profile']}, {intent['network']['address']}, "
            f"NetBox {intent['target']['lifecycle']}; {address} does not answer)")
    image = WORK / f"{args.name}.img"
    if image.is_file() and not image.is_symlink():  # an earlier image and its crypts: never written by mistake (W2)
        image.unlink()
        out(f"{shown(image)}: the earlier image is removed")
    stage = ["onsite-bundle", "--settings", str(SETTINGS), "--workdir", str(WORK), "--decision", args.decision,
             "--valid-hours", str(args.valid_hours)]
    if not pairs:
        for device in devices:
            if bootstrap.main(stage + ["--intent", str(paths[device])]) != 0:
                raise Refused(f"{device}: the on-site authorization was refused (above)")
        out("Nothing usable is written. Once the operator has authorized each digest on the decision work package, "
            "run again with the same options and PROXMOX_ONSITE_DIGESTS='" +
            " ".join(f"{d}=<digest>" for d in devices) + "'.")
        return None
    iso_path = helpers["install"].source_iso(settings, args.download)
    live_path = helpers["install"].live_iso(settings, args.download)
    release = WORK / "release"
    try:
        sticks.check_release(release, settings, bootstrap.FIRST_BOOT.read_bytes())
        ready = True
    except (bootstrap.Refused, OSError, ValueError, KeyError):
        ready = False
    need, free = needed_bytes(settings, ready, iso_path, live_path), shutil.disk_usage(WORK).free
    if free < need:
        raise Refused(f"{WORK}: {free >> 20} MiB free, {need >> 20} MiB needed: nothing made")
    # The release first, and every pending authorization kept until the image exists (review 5565, W1): a failure of
    # the release, a bundle or the stick costs the operator no new authorization.
    if not ready and bootstrap.main(["release", "--settings", str(SETTINGS), "--workdir", str(WORK),
                                     "--source-iso", str(iso_path)]) != 0:
        raise Refused("the release stage was refused (above); no bundle and no stick made")
    env = runner_env(os.environ)
    bundles = []
    try:
        for device in devices:
            bundles.append(WORK / "bundle" / device)  # removed in the finally, even after a stage that failed (W4)
            # -P: the working directory is not put on sys.path; PYTHONPATH (runner_env) names the package alone.
            argv = [sys.executable, str(SECRETS), "run", f"/hosts/{device}", "--", sys.executable, "-P", "-m",
                    "doku_proxmox_bootstrap"] + stage + ["--intent", str(paths[device]),
                                                         "--authorized-digest", pairs[device], "--keep-pending"]
            if run_command(argv, env=env, cwd=ROOT).returncode != 0:
                raise Refused(f"{device}: its bundle was not made (above); no stick made")
        if bootstrap.main(["media-stick", "--settings", str(SETTINGS), "--workdir", str(WORK), "--release",
                           str(release), "--live-iso", str(live_path), "--name", args.name]
                          + [part for b in bundles for part in ("--bundle", str(b))]) != 0:
            raise Refused("the media-stick stage was refused (above)")
        expiry = min(json.loads((b / "envelope.json").read_text())["expires"] for b in bundles)
    finally:
        for b in bundles:
            shutil.rmtree(b, ignore_errors=True)
    image.chmod(0o600)
    for device in devices:  # the image exists: the authorizations are used
        (WORK / "onsite" / f"{device}-pending.json").unlink(missing_ok=True)
    out(f"{shown(image)}: {image.stat().st_size} bytes, sha256 {sha256_file(image)}, mode 0600; on-site "
        f"bundles {', '.join(devices)}; valid until {expiry} (the earliest)")
    out("The bundles' directories are removed: the image is the one copy of their crypts. Nothing is approved by it: "
        "the stick erases nothing until the host name is typed on the machine's console.")
    return image


def parser():
    p = argparse.ArgumentParser(prog="proxmox-install-onsite.py", description=__doc__.split("\n\n")[0])
    p.add_argument("devices", nargs="+", help="the NetBox device names")
    p.add_argument("--decision", required=True, help="where the operator's decision is recorded")
    p.add_argument("--valid-hours", type=int, default=24, help="1 to 72 (default 24)")
    p.add_argument("--authorized", action="append", default=[], help="DEVICE=DIGEST, the digest the operator authorized")
    p.add_argument("--country", required=True, help="the installer's country code (two letters)")
    p.add_argument("--timezone", required=True, help="a zone of the zone table, such as Area/Location")
    p.add_argument("--keyboard", required=True, help="the installer's keyboard layout")
    p.add_argument("--name", default="onsite-stick", help="the image's name (default onsite-stick)")
    p.add_argument("--download", action="store_true", help="fetch the pinned images when they are not cached")
    return p


def main(argv=None):
    args = parser().parse_args(argv)
    token = os.environ.get("NETBOX_READ_TOKEN")
    if not token:
        print("proxmox-install-onsite: set NETBOX_READ_TOKEN in the environment (store path /netbox)", file=sys.stderr)
        return 2
    helpers = site_helpers()
    try:
        run(args, helpers["sync"].NetBox(helpers["sync"].NETBOX_URL, token), helpers)
    except (Refused, bootstrap.Refused) as refusal:
        print(f"proxmox-install-onsite: {refusal}: refused", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
