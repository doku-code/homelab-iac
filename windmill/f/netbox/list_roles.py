# requirements:
# pyyaml==6.0.3
# wmill==1.876.1
"""Machine roles that can be provisioned, with the rules NetBox holds for each (read-only).

NetBox is read through doku-netbox's client (TASK-109): TLS verified, pagination followed only on NetBox's own host.

doku-netbox comes from its release file on DokuLab's forge only, hash-pinned (the lines below are requirements-doku.txt's, kept equal by
tests/windmill-netbox.py), installed for this run with --no-deps; never from pypi.org. So the script needs the package
release on git.doku-lab.net (Forgejo) before it reads NetBox: without it, it fails with a message naming the release page.
Windmill is never a recovery path (ADR-005); nothing that repairs the platform depends on this script.
"""
import contextlib
import subprocess
import sys
import tempfile
from pathlib import Path

import wmill

NETBOX_URL = "https://netbox.doku-lab.net"
RELEASES = "https://git.doku-lab.net/doku-automation/doku-netbox-sdk/releases"
DOKU_NETBOX = """doku-netbox @ https://git.doku-lab.net/doku-automation/doku-netbox-sdk/releases/download/v0.8.0/doku_netbox-0.8.0-py3-none-any.whl \\
    --hash=sha256:97d24a68f18cefb1ee6ca46e911b10f10ef41d58a12bf444d2d944b1d54bc0b1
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
            # No traceback: the cause is almost always the forge (Forgejo down or unreachable from the worker).
            raise RuntimeError(f"doku-netbox could not be installed from its release on DokuLab's forge ({RELEASES}): "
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
