"""`make <target>` of an approval-gated live target is refused, and nothing it could reach runs (TASK-134).

The guard variable is set empty on the make command line, which beats the environment and a parent make's MAKEFLAGS
(GNU make decodes MAKEFLAGS before its arguments). That alone is a rule of make's: if it ever changed, or a later
Makefile change read `$(origin ...)` or used `override`, a run that approves the target around the test would really
deploy or write the secret store. So every run here also gets an environment built from scratch, nothing inherited:
- PATH: a directory of stubs first, then /usr/bin:/bin. kubectl, helm, ssh, phase, ansible-playbook, tofu, terraform,
  curl, python and python3 (the scripts the recipes start by path, scripts/secrets.py and scripts/ensure-secrets.py,
  run through `/usr/bin/env python3`) each write a marker file and exit 97;
- make variables on the command line pointing the Makefile's own tool paths at stubs: VENV (and so ANSIBLE,
  PLANE_OBJECTS, DOKU_SECRETS and every `$(VENV)/bin/...`), TOFU and CONTROLLER_PYTHON;
- HOME: an empty temporary directory (no kubeconfig, no Phase or SSH configuration under it); no KUBECONFIG, no
  DBUS_* (no keyring), no MAKE* variable except the approving MAKEFLAGS of the second run (reaper.run adds only
  its process mark).
Each target is run twice, once without approval and once approving it in the environment and in MAKEFLAGS; both must
be refused by its approval check and leave the marker absent.
"""
import tempfile
from pathlib import Path

import reaper  # tests/fixtures: make and whatever it starts end together on a timeout

STUBS = ("kubectl", "helm", "ssh", "phase", "ansible-playbook", "tofu", "terraform", "curl", "python", "python3")
STUB_EXIT = 97


def _stub(path: Path, marker: Path) -> None:
    path.write_text(f'#!/bin/sh\nprintf "%s\\n" "$0 $*" >> "{marker}"\nexit {STUB_EXIT}\n')
    path.chmod(0o755)


def refused(root: Path, target: str, guard: str) -> None:
    with tempfile.TemporaryDirectory(prefix="make-refusal.") as directory:
        base = Path(directory)
        stubs, venv, home, marker = base / "bin", base / "venv" / "bin", base / "home", base / "marker"
        for path in (stubs, venv, home):
            path.mkdir(parents=True)
        for name in STUBS:
            _stub(stubs / name, marker)
        for name in ("python", "python3", "ansible-playbook", "doku-secrets"):
            _stub(venv / name, marker)
        argv = ["make", "-C", str(root), target, f"VENV={venv.parent}", f"TOFU={stubs / 'tofu'}",
                f"CONTROLLER_PYTHON={stubs / 'python3'}", f"{guard}="]
        scratch = {"PATH": f"{stubs}:/usr/bin:/bin", "HOME": str(home), "LANG": "C.UTF-8"}
        for env in (scratch, {**scratch, guard: "yes", "MAKEFLAGS": f"{guard}=yes"}):
            assert argv[-1] == f"{guard}=", argv  # the override, before the approving run
            result = reaper.run(argv, capture_output=True, text=True, env=env, timeout=120)
            assert result.returncode != 0 and "Approve" in result.stderr + result.stdout, \
                (target, env.get(guard), result.stdout[-500:], result.stderr[-500:])
            assert not marker.exists(), f"{target}: a stubbed tool ran: {marker.read_text()}"
