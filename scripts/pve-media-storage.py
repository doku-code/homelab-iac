#!/usr/bin/env python3
"""The one-time registration of the shared storage `media`, printed from its definition (TASK-067).

terraform/stacks/pve-media-storage/media-storage.json is the single source: the OpenTofu root that reconciles the
definition reads it, and this script prints the commands root runs on the nodes. It runs nothing itself.

  pve-media-storage.py command   the `pvesm add` command (run once, as root, on one node: the definition is cluster-wide)
  pve-media-storage.py verify    the read-only checks to run as root on each of the five nodes
"""

import json
import re
import shlex
import sys
from pathlib import Path

DEFINITION = Path(__file__).resolve().parents[1] / "terraform/stacks/pve-media-storage/media-storage.json"
NODES = {"pve-management": "192.168.0.10", "pve-core": "192.168.0.11", "pve-infra": "192.168.0.12",
         "pve-compute": "192.168.0.14", "pve-lab": "192.168.0.16"}
ALLOWED_CONTENT = {"iso", "vztmpl", "import"}
OPTIONS_RE = re.compile(r"^vers=(3|4\.1|4\.2),hard,timeo=[1-9][0-9]*,retrans=[1-9][0-9]*\Z")


def load(path=DEFINITION):
    definition = json.loads(Path(path).read_text())
    problems = check(definition)
    if problems:
        raise SystemExit("refused: media-storage.json: " + "; ".join(problems))
    return definition


def check(d):
    """The operator's decisions (2026-12-05) the definition must keep."""
    problems = []
    if d.get("id") != "media" or d.get("type") != "nfs":
        problems.append("id media, type nfs")
    if d.get("server") != "192.168.0.13" or d.get("export") != "/mnt/backup-pool/media":
        problems.append("server 192.168.0.13, export /mnt/backup-pool/media (services/truenas/storage.yaml)")
    if d.get("path") != f"/mnt/pve/{d.get('id')}":
        problems.append("path /mnt/pve/<id> (the Proxmox default)")
    if set(d.get("nodes") or []) != set(NODES) or len(d.get("nodes") or []) != len(NODES):
        problems.append("nodes: exactly the five doku-lab nodes")
    content = set(d.get("content") or [])
    if not content or not content <= ALLOWED_CONTENT:
        problems.append("content among iso, vztmpl, import only (no guest disks, backups or snippets on media)")
    if not OPTIONS_RE.match(d.get("options") or ""):
        problems.append("options vers=…,hard,timeo=…,retrans=… (a hard mount: never a truncated image)")
    return problems


def add_command(d):
    return shlex.join(["pvesm", "add", "nfs", d["id"], "--server", d["server"], "--export", d["export"], "--path", d["path"],
                       "--options", d["options"], "--content", ",".join(sorted(d["content"])), "--nodes", ",".join(sorted(d["nodes"]))])


def verify_commands(d):
    sid = d["id"]
    return [f"ssh root@{address} 'pvesm status --storage {sid}; findmnt -no SOURCE,OPTIONS {d['path']}; ls -d {d['path']}/template/iso {d['path']}/template/cache {d['path']}/import'  # {node}"
            for node, address in sorted(NODES.items(), key=lambda kv: kv[1])]


def main(argv=None, out=sys.stdout):
    argv = sys.argv[1:] if argv is None else argv
    if argv not in (["command"], ["verify"]):
        print(__doc__, file=sys.stderr)
        return 2
    d = load()
    if argv == ["command"]:
        print(add_command(d), file=out)
    else:
        print("\n".join(verify_commands(d)), file=out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
