# requirements:
# pyyaml==6.0.3
# wmill==1.876.1
"""Machine roles that can be provisioned, with the rules NetBox holds for each (read-only).

NetBox is read through doku-netbox's client (TASK-109): TLS verified, pagination followed only on NetBox's own host.

doku-netbox comes from the DokuLab index only, hash-pinned (the lines below are requirements-doku.txt's, kept equal by
tests/windmill-netbox.py), installed for this run with --no-deps; never from pypi.org. So the script needs the package
registry on git.doku-lab.net (Forgejo) before it reads NetBox: without it, it fails with a message naming the registry.
Windmill is never a recovery path (ADR-005); nothing that repairs the platform depends on this script.
"""
import contextlib
import subprocess
import sys
import tempfile
from pathlib import Path

import wmill

NETBOX_URL = "https://netbox.doku-lab.net"
REGISTRY = "https://git.doku-lab.net/api/packages/doku-automation/pypi/"
DOKU_NETBOX = """--index-url https://git.doku-lab.net/api/packages/doku-automation/pypi/simple/
doku-netbox==0.2.1 \\
    --hash=sha256:79ed59c2c024695ee393a3f26f2b1755dbbbb396d5cf64a9dd48a87126c27afd \\
    --hash=sha256:09e9cbf51a74984dcf3b3318a34f075950b88d6de056b3ca8ad8943ca059f41c
"""


@contextlib.contextmanager
def doku_netbox():
    """The pinned doku-netbox, installed into a directory of this run and first on the import path while the block
    runs; the directory is removed afterwards."""
    with tempfile.TemporaryDirectory(prefix="doku-netbox-") as directory:
        work = Path(directory)
        (work / "requirements.txt").write_text(DOKU_NETBOX)
        try:
            subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check",
                            "--target", str(work / "lib"), "--isolated", "--require-hashes", "--no-deps",
                            "--only-binary", ":all:", "-r", str(work / "requirements.txt")], check=True)
        except (subprocess.CalledProcessError, OSError) as error:
            # No traceback: the cause is almost always the registry (Forgejo down or unreachable from the worker).
            raise RuntimeError(f"doku-netbox could not be installed from the DokuLab package registry ({REGISTRY}): "
                               f"this script needs it before it reads NetBox ({type(error).__name__}, pip's output "
                               "above). Read NetBox in its web interface, or on the workstation with make netbox-*.") from None
        sys.path.insert(0, str(work / "lib"))
        try:
            yield
        finally:
            sys.path.remove(str(work / "lib"))


def main():
    with doku_netbox():
        from doku_netbox.client import NetBox

        api = NetBox(NETBOX_URL, wmill.get_variable("f/netbox/read_token"))
        ranges = {r["role"]["slug"]: r for r in api.list("ipam/ip-ranges") if r.get("role")}
        roles = []
        for context in api.list("extras/config-contexts"):
            rules = (context.get("data") or {}).get("provisioning")
            if not rules:
                continue
            for role in context["roles"]:
                address_range = ranges.get(role["slug"])
                roles.append({
                    "role": role["slug"],
                    "name": role["name"],
                    "opentofu_root": rules["opentofu_root"],
                    "ansible_group": rules.get("ansible_group"),  # none: a role no playbook configures (home-assistant)
                    "vmid_range": rules["vmid_range"],
                    "proxmox_hosts": rules["proxmox_hosts"],
                    "minimum": rules["minimum"],
                    "address_range": f"{address_range['start_address']} - {address_range['end_address']}" if address_range else None,
                })
        return sorted(roles, key=lambda entry: entry["role"])
