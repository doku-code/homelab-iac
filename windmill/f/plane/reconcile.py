# requirements:
# pyyaml==6.0.3
"""Scheduled Plane reconciliation of the program tasks (TASK-056, docs/guides/plane.md "Scheduled reconciliation").

Reads tasks/ and milestones/ from the public homelab-iac repository at main (an archive download, read-only),
installs the hash-pinned doku-plane from requirements-doku.txt and the vendored harness from that same archive,
and runs `scripts/plane-sync.py reconcile` there. The Plane API key is the workspace variable f/plane/api_key
(written by make windmill-bootstrap from Phase /plane, key PLANE_API_KEY); it reaches the subprocess in its
environment only and is never printed. Any error fails the job (Windmill shows and alerts on failed jobs); drift
and conflicts are in the result, which is also printed as one JSON line for the logs.
"""
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

import wmill

ARCHIVE = "https://git.doku-lab.net/Homelab/homelab-iac/archive/main.tar.gz"
PLANE_URL = "https://plane.doku-lab.net"
PLANE_WORKSPACE = "homelab-iac"
PLANE_PROJECT = "HOMEL"
SOURCE = "homelab-iac/tasks"
OWNERSHIPS = ("git", "plane")


def fetch(target: Path) -> Path:
    """The repository at main, extracted under target; returns its root."""
    archive = target / "main.tar.gz"
    with urllib.request.urlopen(urllib.request.Request(ARCHIVE, method="GET"), timeout=60) as response:
        archive.write_bytes(response.read())
    with tarfile.open(archive) as tar:
        tar.extractall(target / "src", filter="data")  # no absolute paths, links out or devices
    (root,) = [p for p in (target / "src").iterdir() if p.is_dir()]
    return root


def install(root: Path, lib: Path) -> None:
    """doku-plane (hash-pinned, from the DokuLab index named in the file) and the harness, into lib only."""
    pip = [sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check", "--target", str(lib)]
    subprocess.run([*pip, "--isolated", "--require-hashes", "--no-deps", "--only-binary", ":all:", "-r",
                    str(root / "requirements-doku.txt")], check=True)
    subprocess.run([*pip, "--no-deps", str(root / "tools/agent-harness")], check=True)


def main(dry_run: bool = True, ownership: str = "git"):
    if ownership not in OWNERSHIPS:
        raise ValueError(f"ownership must be one of {OWNERSHIPS}")
    key = wmill.get_variable("f/plane/api_key")
    with tempfile.TemporaryDirectory() as directory:
        work = Path(directory)
        root = fetch(work)
        lib = work / "lib"
        install(root, lib)
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": directory, "PYTHONPATH": str(lib),
               "PLANE_API_KEY": key, "PLANE_SYNC_HARNESS": f"{sys.executable} -m harness.cli",
               "PLANE_SYNC_RUNNER": "windmill"}  # the schedule itself: exempt from the local schedule check
        report = work / "report.json"
        command = [sys.executable, str(root / "scripts/plane-sync.py"), "reconcile", "--root", str(root),
                   "--ownership", ownership, "--url", PLANE_URL, "--workspace", PLANE_WORKSPACE,
                   "--project", PLANE_PROJECT, "--source", SOURCE, "--report", str(report)]
        if not dry_run:
            command.append("--apply")
        result = subprocess.run(command, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
                                timeout=900)
        print(result.stderr.replace(key, "***")[-8000:])
        if result.returncode != 0:
            raise RuntimeError(f"plane-sync reconcile failed (exit {result.returncode}); see the log above")
        outcome = json.loads(report.read_text())
    counts = {k: len(outcome.get(k) or []) for k in ("operations", "drift", "conflicts", "failed", "stale_labels")}
    print(json.dumps({"plane_reconcile": {"mode": outcome["mode"], "ownership": ownership, **counts}}))
    return outcome
