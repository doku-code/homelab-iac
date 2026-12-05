#!/usr/bin/env python3
"""Read-only audit of installation media on the doku-lab nodes (TASK-067).

For every node: the ISO images, container templates, import images and snippets on node-local storages (`local`
and any other storage that is not shared), with their size; whether the same file is on the shared storage `media`
(by name and size, and by SHA-256 with --checksum); and which guests reference it (a CD-ROM drive, cicustom
snippets, a hookscript, any other volume ID in a guest's configuration, VM templates included).

Classification of each node-local file:
  duplicate   the same name and size on media (and the same SHA-256 when --checksum ran): the local copy is
              redundant once no guest references it
  copy        not on media: a candidate to copy there (see the guide's consolidation procedure)
  conflict    the same name on media with another size or checksum: resolve by hand, never overwrite
and, independently, `referenced by` (guests) or unreferenced.

It never copies, moves or deletes anything. API calls are GET requests only; --checksum additionally runs
`pvesm path` and `sha256sum` on the nodes over SSH (read-only commands, root@<node>).

Usage (through `make media-audit`, credentials from the secret store):
  media-audit.py [--endpoint https://192.168.0.10:8006/] [--storage media] [--checksum] [--json] [--cafile CA]
"""

import argparse
import json
import os
import re
import shlex
import ssl
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ENDPOINT_RE = re.compile(r"^https://192\.168\.0\.(10|11):8006/?\Z")
NODE_ADDRESSES = {"pve-management": "192.168.0.10", "pve-core": "192.168.0.11", "pve-infra": "192.168.0.12",
                  "pve-compute": "192.168.0.14", "pve-lab": "192.168.0.16"}
MEDIA_CONTENT = ("iso", "vztmpl", "import", "snippets")
VOLID_RE = re.compile(r"(?<![\w.-])([A-Za-z][\w.-]*):(iso|vztmpl|import|snippets)/([^,\s]+)")
STORAGE_RE = re.compile(r"^[a-z][a-z0-9-]{1,31}\Z")
# The only volume IDs and paths that ever reach a remote shell (the --checksum mode). A file name comes from a storage
# listing, so anybody who can put a file on a node or on the NAS chooses it: `local:iso/x;reboot;.iso` must never run.
SAFE_VOLID_RE = re.compile(r"^[A-Za-z][\w.-]*:(iso|vztmpl|import|snippets)/[A-Za-z0-9._-]+\Z")
SAFE_PATH_RE = re.compile(r"^/[A-Za-z0-9._/-]+\Z")
EXIT_OK, EXIT_ERROR, EXIT_GUARD = 0, 1, 2
DEFINITION = Path(__file__).resolve().parents[1] / "terraform/stacks/pve-media-storage/media-storage.json"


def definition_drift(api, desired, node_storages):
    """Read-only reconciliation of the storage definition (Datastore.Audit is enough): what every node reports
    (GET /nodes/{node}/storage: type, content, shared, active) and, where the index shows them, the configured server,
    export, options and nodes (GET /storage). Returns {"<where>": "<difference>"}; empty when the cluster matches."""
    drift, sid = {}, desired["id"]
    for node, storages in sorted(node_storages.items()):
        entry = next((s for s in storages if s.get("storage") == sid), None)
        if node not in desired["nodes"]:
            if entry is not None:
                drift[node] = "lists the storage although the definition does not name this node"
            continue
        if entry is None:
            drift[node] = "storage missing"
            continue
        content = set((entry.get("content") or "").split(",")) - {""}
        if entry.get("type") not in (None, desired["type"]):
            drift[node] = f"type {entry.get('type')}"
        elif content != set(desired["content"]):
            drift[node] = f"content {','.join(sorted(content))}, wanted {','.join(sorted(desired['content']))}"
        elif not entry.get("shared"):
            drift[node] = "not shared"
    try:
        index = next((s for s in api.get("/storage") if s.get("storage") == sid), None)
    except urllib.error.HTTPError as error:
        index = None
        drift["configuration"] = f"not readable (HTTP {error.code})"
    if index is not None:
        for key in ("server", "export", "options", "path"):
            if key in index and index[key] != desired[key]:
                drift[key] = f"{index[key]}, wanted {desired[key]}"
        if "nodes" in index and set(str(index["nodes"]).split(",")) != set(desired["nodes"]):
            drift["nodes"] = f"{index['nodes']}, wanted {','.join(sorted(desired['nodes']))}"
        if "disable" in index and str(index["disable"]) in ("1", "true"):
            drift["disable"] = "the storage is disabled"
    return drift


class Failure(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


class Proxmox:
    """GET-only Proxmox VE API client with verified TLS. The token is never printed."""

    def __init__(self, endpoint, token, cafile=None):
        self.base = endpoint.rstrip("/") + "/api2/json"
        self.headers = {"Authorization": f"PVEAPIToken={token}"}
        self.context = ssl.create_default_context(cafile=cafile)

    def get(self, path, **params):
        url = self.base + path + (("?" + urllib.parse.urlencode(params)) if params else "")
        request = urllib.request.Request(url, headers=self.headers, method="GET")
        with urllib.request.urlopen(request, context=self.context, timeout=30) as response:
            return json.load(response)["data"]


def remote_command(argv):
    """The one string ssh hands to the remote root shell: every argument quoted (ssh joins its arguments with spaces
    and the remote shell parses them again, so unquoted arguments would be shell code)."""
    return shlex.join(argv)


def ssh_runner(node, argv):
    """Runs a read-only command on a node as root; returns its standard output."""
    address = NODE_ADDRESSES[node]
    result = subprocess.run(["ssh", "-o", "BatchMode=yes", f"root@{address}", "--", remote_command(argv)],
                            capture_output=True, text=True, timeout=1800, check=False)
    if result.returncode != 0:
        raise Failure(EXIT_ERROR, f"{node}: {' '.join(argv[:1])} failed: {result.stderr.strip()[:200]}")
    return result.stdout


def file_name(volid):
    return volid.split("/", 1)[1] if "/" in volid else volid.split(":", 1)[-1]


def references(api, guests, unreadable=None):
    """{volid: [guest label, ...]} for every media volume ID found in a guest configuration. A configuration the token
    may not read (403) or that vanished meanwhile is recorded in `unreadable` and skipped: the audit goes on."""
    found = {}
    for guest in guests:
        kind, node, vmid = guest.get("type"), guest.get("node"), guest.get("vmid")
        if kind not in ("qemu", "lxc") or node is None or vmid is None:
            continue
        try:
            config = api.get(f"/nodes/{node}/{kind}/{vmid}/config")
        except urllib.error.HTTPError as error:
            if unreadable is not None:
                unreadable.append(f"{node}/{kind}/{vmid}: HTTP {error.code}")
            continue
        label = f"{node}/{vmid} {guest.get('name') or config.get('name') or config.get('hostname') or ''}".strip()
        if config.get("template") in (1, "1"):
            label += " (template)"
        for key, value in sorted(config.items()):
            if not isinstance(value, str) or key in ("description", "digest"):
                continue
            for storage, content, name in VOLID_RE.findall(value):
                found.setdefault(f"{storage}:{content}/{name}", []).append(f"{label} [{key}]")
    return found


def media_on(storages, storage_id):
    return next((s for s in storages if s.get("storage") == storage_id), None)


def audit(api, storage_id="media", checksum=False, run=ssh_runner, desired=None):
    nodes = sorted(n["node"] for n in api.get("/nodes") if n.get("status") == "online")
    offline = sorted(n["node"] for n in api.get("/nodes") if n.get("status") != "online")
    report = {"storage": storage_id, "nodes": nodes, "offline_nodes": offline, "media": {}, "local": [],
              "media_files": [], "notes": []}

    # The shared storage, seen from each node: registered, active, shared.
    media_files, media_reader, node_storages = {}, None, {}
    for node in nodes:
        storages = api.get(f"/nodes/{node}/storage")
        node_storages[node] = storages
        state = media_on(storages, storage_id)
        report["media"][node] = ("absent" if state is None else
                                 "active" if state.get("active") and state.get("shared") else
                                 "active, not shared" if state.get("active") else "inactive")
        if report["media"][node] == "active" and media_reader is None:
            media_reader = node
            for entry in api.get(f"/nodes/{node}/storage/{storage_id}/content"):
                if entry.get("content") in MEDIA_CONTENT:
                    media_files[(entry["content"], file_name(entry["volid"]))] = entry
    if media_reader is None:
        report["notes"].append(f"storage {storage_id} is not active and shared on any node: every local file is listed as copy")

    guests = api.get("/cluster/resources", type="vm")
    report["unreadable_guests"] = []
    refs = references(api, guests, report["unreadable_guests"])
    if report["unreadable_guests"]:
        report["notes"].append("guest configurations not read (their references are unknown, so nothing they might name is "
                               "removable): " + ", ".join(report["unreadable_guests"]))

    # Node-local media.
    for node in nodes:
        for storage in api.get(f"/nodes/{node}/storage"):
            content = set((storage.get("content") or "").split(","))
            if storage.get("shared") or storage.get("storage") == storage_id or not storage.get("active"):
                continue
            if not content & set(MEDIA_CONTENT):
                continue
            for entry in api.get(f"/nodes/{node}/storage/{storage['storage']}/content"):
                if entry.get("content") not in MEDIA_CONTENT:
                    continue
                volid, name = entry["volid"], file_name(entry["volid"])
                twin = media_files.get((entry["content"], name))
                item = {"node": node, "volid": volid, "content": entry["content"], "size": entry.get("size"),
                        "on_media": f"{storage_id}:{entry['content']}/{name}" if twin else None,
                        "referenced_by": refs.get(volid, [])}
                if twin is None:
                    item["status"] = "copy"
                elif twin.get("size") != entry.get("size"):
                    item["status"] = "conflict"
                    item["reason"] = f"size {entry.get('size')} here, {twin.get('size')} on {storage_id}"
                else:
                    item["status"] = "duplicate"
                report["local"].append(item)

    if checksum:
        sums = {}
        for item in report["local"]:
            if not SAFE_VOLID_RE.match(item["volid"]) or (item["on_media"] and not SAFE_VOLID_RE.match(item["on_media"])):
                item["checksum_refused"] = "file name with characters outside letters, digits, dot, dash, underscore: not hashed"
                if item["status"] == "duplicate":
                    item["status"] = "conflict"
                    item["reason"] = "unsafe file name: inspect by hand"
                continue
            item["sha256"] = sha256(run, item["node"], item["volid"])
            if item["status"] == "duplicate":
                twin = item["on_media"]
                if twin not in sums:
                    sums[twin] = sha256(run, media_reader, twin)
                item["media_sha256"] = sums[twin]
                if item["sha256"] != sums[twin]:
                    item["status"] = "conflict"
                    item["reason"] = "same name and size, another SHA-256"
                else:
                    item["checksum_verified"] = True

    # Same file name on several nodes (the copies consolidation removes).
    by_name = {}
    for item in report["local"]:
        by_name.setdefault((item["content"], file_name(item["volid"])), []).append(item["node"])
    report["copies_on_several_nodes"] = {f"{c}/{n}": sorted(v) for (c, n), v in sorted(by_name.items()) if len(v) > 1}

    for (content, name), entry in sorted(media_files.items()):
        report["media_files"].append({"volid": entry["volid"], "size": entry.get("size"),
                                      "referenced_by": refs.get(entry["volid"], [])})

    if desired is not None:
        report["definition_drift"] = definition_drift(api, desired, node_storages)
        if report["definition_drift"]:
            report["notes"].append("the storage definition differs from media-storage.json: reconcile (guide, Changing the definition)")

    report["summary"] = {
        "copy": sum(1 for i in report["local"] if i["status"] == "copy"),
        "duplicate": sum(1 for i in report["local"] if i["status"] == "duplicate"),
        "conflict": sum(1 for i in report["local"] if i["status"] == "conflict"),
        "unreferenced_local": sum(1 for i in report["local"] if not i["referenced_by"]),
        # Redundant and unused: what the operator may approve for removal (after --checksum).
        "removable_after_approval": sorted(f"{i['node']} {i['volid']}" for i in report["local"]
                                           if i["status"] == "duplicate" and not i["referenced_by"] and i.get("checksum_verified")
                                           and not report["unreadable_guests"]),
        "unreferenced_media": sum(1 for i in report["media_files"] if not i["referenced_by"]),
    }
    if not checksum and report["summary"]["duplicate"]:
        report["notes"].append("duplicates matched by name and size only: run with --checksum before removing anything")
    return report


def sha256(run, node, volid):
    if not SAFE_VOLID_RE.match(volid):
        raise Failure(EXIT_GUARD, f"refused: unsafe volume ID {volid!r}")
    path = run(node, ["pvesm", "path", volid]).strip()
    if not SAFE_PATH_RE.match(path):
        raise Failure(EXIT_ERROR, f"{node}: unexpected path for {volid}")
    out = run(node, ["sha256sum", "--", path]).split()
    if not out or not re.fullmatch(r"[0-9a-f]{64}", out[0]):
        raise Failure(EXIT_ERROR, f"{node}: no SHA-256 for {volid}")
    return out[0]


def human(size):
    if not isinstance(size, int):
        return "?"
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if size < 1024 or unit == "TiB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024


def render(report):
    lines = [f"Shared storage {report['storage']}: " + ", ".join(f"{n} {s}" for n, s in sorted(report["media"].items()))]
    if "definition_drift" in report:
        drift = report["definition_drift"]
        lines.append("Definition (media-storage.json): " + ("matches" if not drift else "; ".join(f"{k}: {v}" for k, v in sorted(drift.items()))))
    if report["offline_nodes"]:
        lines.append("Offline (not audited): " + ", ".join(report["offline_nodes"]))
    lines.append("")
    lines.append(f"{'STATUS':<10} {'NODE':<15} {'SIZE':>10}  VOLUME  (referenced by)")
    for item in sorted(report["local"], key=lambda i: (i["status"], i["node"], i["volid"])):
        refs = "; ".join(item["referenced_by"]) or "unreferenced"
        extra = f" [{item['reason']}]" if item.get("reason") else ""
        mark = " sha256-verified" if item.get("checksum_verified") else (" not hashed (unsafe name)" if item.get("checksum_refused") else "")
        lines.append(f"{item['status']:<10} {item['node']:<15} {human(item['size']):>10}  {item['volid']}  ({refs}){extra}{mark}")
    if report["copies_on_several_nodes"]:
        lines.append("")
        lines.append("Same file on several nodes:")
        lines += [f"  {name}: {', '.join(nodes)}" for name, nodes in report["copies_on_several_nodes"].items()]
    lines.append("")
    lines.append(f"Files on {report['storage']}:")
    for item in report["media_files"]:
        lines.append(f"  {human(item['size']):>10}  {item['volid']}  ({'; '.join(item['referenced_by']) or 'unreferenced'})")
    s = report["summary"]
    lines.append("")
    lines.append(f"Summary: {s['copy']} to copy, {s['duplicate']} duplicated, {s['conflict']} in conflict, "
                 f"{s['unreferenced_local']} local unreferenced, {s['unreferenced_media']} on {report['storage']} unreferenced.")
    if s["removable_after_approval"]:
        lines.append("Removable after the operator's approval (verified duplicate, unreferenced): " + ", ".join(s["removable_after_approval"]))
    lines += [f"Note: {n}" for n in report["notes"]]
    lines.append("Unreferenced means no guest configuration names the file: import images and templates are only read when a guest")
    lines.append("is created, and a file may still be owned by an OpenTofu root (proxmox_download_file): see the guide before removing.")
    lines.append("Nothing was copied, moved or deleted.")
    return "\n".join(lines)


def main(argv=None, api=None, run=ssh_runner, out=sys.stdout):
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--endpoint", default=os.environ.get("PROXMOX_VE_ENDPOINT", "https://192.168.0.10:8006/"))
    parser.add_argument("--storage", default="media")
    parser.add_argument("--checksum", action="store_true", help="compare SHA-256 of local copies and media (reads every file)")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--cafile")
    args = parser.parse_args(argv)
    try:
        if not ENDPOINT_RE.match(args.endpoint):
            raise Failure(EXIT_GUARD, f"refused: {args.endpoint} is not the doku-lab API (https://192.168.0.10:8006/ or .11)")
        if not STORAGE_RE.match(args.storage) or args.storage in ("local", "local-lvm", "lab-vms"):
            raise Failure(EXIT_GUARD, f"refused: {args.storage} is not a shared media storage ID")
        if api is None:
            token = os.environ.get("PROXMOX_VE_API_TOKEN")
            if not token:
                raise Failure(EXIT_GUARD, "PROXMOX_VE_API_TOKEN missing: run through the secret store (make media-audit)")
            api = Proxmox(args.endpoint, token, args.cafile)
        desired = json.loads(DEFINITION.read_text()) if args.storage == "media" else None
        report = audit(api, args.storage, args.checksum, run, desired)
    except Failure as failure:
        print(str(failure), file=sys.stderr)
        return failure.code
    except urllib.error.HTTPError as error:
        print(f"Proxmox API: HTTP {error.code} {error.reason}", file=sys.stderr)
        return EXIT_ERROR
    except urllib.error.URLError as error:
        print(f"Proxmox API unreachable: {error.reason}", file=sys.stderr)
        return EXIT_ERROR
    print(json.dumps(report, indent=2, sort_keys=True) if args.json else render(report), file=out)
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
