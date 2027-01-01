# requirements:
# pyyaml==6.0.3
# wmill==1.876.1
"""What NetBox holds, per role and status, and how many records still wait for a person's review (read-only).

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
from collections import Counter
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


def main():
    with doku_netbox():
        from doku_netbox.client import NetBox

        api = NetBox(NETBOX_URL, wmill.get_variable("f/netbox/read_token"))
        machines = api.list("virtualization/virtual-machines")
        devices = api.list("dcim/devices")

        def tags(record):
            return {tag["slug"] for tag in record["tags"]}

        return {
            "devices": len(devices),
            "virtual_machines": len(machines),
            "defined_in_git": sum("iac" in tags(m) for m in machines),
            "discovered": sum("discovered" in tags(m) for m in machines),
            "needs_review": sum("needs-review" in tags(r) for r in machines + devices),
            "by_role": dict(sorted(Counter((m["role"] or {}).get("slug", "none") for m in machines).items())),
            "by_status": dict(sorted(Counter(m["status"]["value"] for m in machines).items())),
            "by_host": dict(sorted(Counter((m["device"] or {}).get("name", "none") for m in machines).items())),
        }
