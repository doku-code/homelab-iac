# requirements:
# pyyaml==6.0.3
# wmill==1.876.1
"""The next free address and VMID for a new machine of a role, as NetBox sees them (read-only: nothing is reserved).

The allocation is doku-netbox's `next_free` (TASK-109), the one the workstation's `make netbox-*` targets use; this
script only supplies the workspace's read-only token. It differs from the copy it replaced: it walks every address
range of the role in address order (not only the first), matches the role's configuration context by slug or by id,
refuses provisioning rules without a `vmid_range` [low, high], and leaves out `proxmox_hosts`, `minimum` or
`opentofu_root` when the rules lack them (returned as null here, so the result keeps its keys) instead of failing; a
machine without custom fields counts as having no VMID. `free_addresses` counts the free addresses of every range of the
role (it counted the first range only). The result adds `ranges`, the role's address ranges, and its `note` is the
library's (it also says that a guest or address missing from NetBox is not seen). It reads one endpoint more,
`dcim/device-roles` (the role's id), before the configuration contexts.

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
DOKU_NETBOX = """doku-netbox @ https://git.doku-lab.net/doku-automation/doku-netbox-sdk/releases/download/v0.5.1/doku_netbox-0.5.1-py3-none-any.whl \\
    --hash=sha256:73c9045237329afd00f960a660e6f0eea2f59ce8943474fd2da9d27f191e34e5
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


def main(role: str = "k3s-server", cluster: str = "doku-lab"):
    with doku_netbox():
        from doku_netbox.allocation import next_free
        from doku_netbox.client import NetBox

        proposal = next_free(NetBox(NETBOX_URL, wmill.get_variable("f/netbox/read_token")), role, cluster)
        for key in ("proxmox_hosts", "minimum", "opentofu_root"):
            proposal.setdefault(key, None)
        return proposal
