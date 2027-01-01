#!/usr/bin/env python3
"""Runs on the machine in discovery, in memory: the collector, then its observation to the provisioning server. Nothing is
written to a disk and nothing is installed. The digest shown is the one the controller prints for the same observation."""
import json
import subprocess
import sys
import urllib.error
import urllib.request


def main(server, collector):
    print("DokuLab hardware discovery: reading this machine, nothing is written to its disks", flush=True)
    done = subprocess.run([sys.executable, "-I", "-B", collector], capture_output=True, timeout=1020)
    if done.returncode:
        print("DISCOVERY FAILED: the collector stopped:", done.stderr.decode(errors="replace")[-400:])
        return 1
    seen = json.loads(done.stdout)
    print(f"read: {len(seen.get('disks') or [])} disks, {len(seen.get('interfaces') or [])} network cards, "
          f"{len(seen.get('anomalies') or [])} remarks")
    request = urllib.request.Request(f"http://{server}/observations", data=done.stdout, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=30) as answer:
            print(f"DISCOVERY SENT to {server}: {answer.read(64).decode(errors='replace').strip()}")
    except urllib.error.URLError as error:
        print(f"DISCOVERY FAILED: {server} did not take the observation ({error})")
        return 1
    print("Nothing was installed or changed. Power off with: sudo poweroff")
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:3]))
