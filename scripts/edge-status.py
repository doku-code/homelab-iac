#!/usr/bin/env python3
"""State of the edge proxy pair (read-only): who holds the shared address, the proxy's version, the certificate.

Reads the Ansible inventory the OpenTofu root prints (`tofu output -json ansible_inventory`) on standard input:
    tofu -chdir=terraform/stacks/edge output -json ansible_inventory | scripts/edge-status.py
Exit status 1 when no container, or more than one, holds the shared address, or when one serves no certificate.
"""
import datetime
import json
import socket
import ssl
import subprocess
import sys

CHECK_NAME = "edge-check.doku-lab.net"


def remote(address, command):
    done = subprocess.run(
        ["ssh", "-n", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", f"root@{address}", command],
        capture_output=True, text=True, timeout=30, check=False,
    )
    return done.stdout.strip() if done.returncode == 0 else ""


def certificate_end(address):
    """End date of the certificate the proxy presents for a name of the domain, verified against the system's authorities."""
    context = ssl.create_default_context()
    try:
        with socket.create_connection((address, 443), timeout=5) as plain:
            with context.wrap_socket(plain, server_hostname=CHECK_NAME) as secured:
                end = ssl.cert_time_to_seconds(secured.getpeercert()["notAfter"])
                return datetime.datetime.fromtimestamp(end, datetime.timezone.utc)
    except (OSError, ssl.SSLError):
        return None


def main():
    hosts = json.load(sys.stdin)["all"]["children"]["edge"]["hosts"]
    holders, problems = [], []
    for name, host in sorted(hosts.items()):
        address, shared = host["ansible_host"], host["edge_service_address"]
        held = f" {shared}/" in remote(address, "ip -4 -o addr show")
        version = remote(address, "/usr/local/bin/traefik version | awk '/^Version/ {print $2}'") or "unreachable"
        end = certificate_end(address)
        if held:
            holders.append(name)
        if end is None:
            problems.append(f"{name} serves no trusted certificate")
        days = "none" if end is None else f"{end:%Y-%m-%d} ({(end - datetime.datetime.now(datetime.timezone.utc)).days} days)"
        print(f"{name}  {address}  traefik {version}  shared address {shared}: {'held' if held else 'standby'}  certificate until {days}")
    if len(holders) != 1:
        problems.append(f"the shared address is held by {len(holders)} containers")
    for problem in problems:
        print(f"PROBLEM: {problem}", file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
