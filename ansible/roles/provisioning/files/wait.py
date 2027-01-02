#!/usr/bin/env python3
"""Runs in the discovery system once the machine has reported (#1304): it waits for the operator's approval. The screen
shows "waiting for approval" with the machine's model and the last characters of its serial, so that a person can tell
which machine it is; the machine keeps asking the answer service whether an authorization is open for it (POST
/waiting, over HTTPS pinned like the answer, the same rule: exactly one open authorization names this machine).

It decides nothing and writes nothing: exit 0 only when the service says an authorization is open, and the hook then
starts the same installation as the menu's authorized entry (install.sh: checked files, the disks to clear fetched and
checked again, the installer asking for its answer, released once). A network failure or a silent service is asked
again; another certificate than the pinned one, or a refused question, stops the waiting (exit 1) without sending
anything further. The identifiers and the pinned request are clear.py's, loaded from this directory."""
import http.client
import importlib.util
import json
import sys
import time
from pathlib import Path

EVERY = 30  # seconds between two questions
SHOWN = 4  # last characters of the serial on this machine's own screen


def load_clear(directory=Path(__file__).resolve().parent):
    spec = importlib.util.spec_from_file_location("clear", directory / "clear.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def model(sysfs=Path("/sys")):
    """The model as the firmware names it (vendor, family, product), for the screen and the list of waiting machines."""
    def read(name):
        try:
            return " ".join((sysfs / "class/dmi/id" / name).read_text().split())
        except OSError:
            return ""
    parts = []
    for part in (read("sys_vendor"), read("product_family"), read("product_name")):
        if part and part not in parts:
            parts.append(part)
    return " ".join(parts)[:64] or "unknown"


def tail(serial):
    return f"…{serial[-SHOWN:]}" if serial else "none"


def main(argv, clear=None, sysfs=Path("/sys"), sleep=time.sleep, rounds=None):
    server, fingerprint = argv
    clear = clear or load_clear()
    seen = clear.identifiers(sysfs)
    name = model(sysfs)
    body = json.dumps({**seen, "model": name}).encode()
    print(f"\n  WAITING FOR APPROVAL: {name}, serial {tail(seen['dmi']['system']['serial'])}", flush=True)
    print("  This machine asks the provisioning server every 30 seconds. Once the operator's authorization for it is open,\n"
          "  it installs Proxmox VE by itself. Nothing is written to a disk until then.", flush=True)
    problem = None
    while rounds is None or rounds > 0:
        rounds = None if rounds is None else rounds - 1
        try:
            status, data = clear.ask(server, fingerprint, "/waiting", body)
        except clear.Unpinned as refusal:
            print(f"  NOT WAITING: {refusal}. Restart this machine to try again.", flush=True)
            return 1
        except (OSError, http.client.HTTPException) as error:
            status, data = None, error.__class__.__name__
        if status == 403:
            print("  NOT WAITING: the provisioning server refused the question. Restart this machine to try again.", flush=True)
            return 1
        if status == 200:
            try:
                state = json.loads(data).get("state")
            except (ValueError, AttributeError):
                state = None
            if state == "authorized":
                print("  APPROVED: the operator's authorization for this machine is open. Starting the installation.", flush=True)
                return 0
            if state == "waiting":
                if problem:
                    print("  The provisioning server answers again; still waiting for approval.", flush=True)
                problem = None
                sleep(EVERY)
                continue
        reason = f"status {status}" if status is not None else data
        if reason != problem:
            print(f"  The provisioning server could not be asked ({reason}); asking again.", flush=True)
        problem = reason
        sleep(EVERY)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:3]))
