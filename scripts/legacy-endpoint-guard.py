#!/usr/bin/env python3
"""The guard in front of every Terraform target of a legacy root (Makefile LEGACY_ENDPOINT_GUARD, #821).

  legacy-endpoint-guard.py <root>     exit 0 only when the root's Proxmox endpoint is positively known and is not
                                      an address of the cluster doku-lab; exit 1 with the reason otherwise

Fails closed (#821 review): the endpoint must be read from the root's own terraform.tfvars or terraform.tfvars.json
(exactly one of them, one plain `proxmox_endpoint = "<url>"` line or JSON string) as a literal
https://<IPv4>[:port][/...] that is not 192.168.0.10, .11, .12, .14 or .16, and nothing else may decide it. Refused:

- TF_VAR_proxmox_endpoint in the environment, or any TF_CLI_ARGS* (which can carry -var or -var-file);
- a *.auto.tfvars, *.auto.tfvars.json or *.tf.json file in the root (Terraform reads them after terraform.tfvars);
- a provider "proxmox" block whose endpoint is anything but var.proxmox_endpoint, or no such block at all;
- a cluster address written anywhere in the root's *.tf files (a default, a provider literal);
- a host name, a value that cannot be read, a file that cannot be read.

Not seen by this guard: what a wrapper adds to the environment after it (the secrets wrappers of controller-*,
garage-* and workstations-* run inside the recipe line). Standard library only: it runs before setup-controller.
"""
from __future__ import annotations

import ipaddress
import json
import os
import re
import sys
from pathlib import Path

CLUSTER = {ipaddress.ip_address(f"192.168.0.{n}") for n in (10, 11, 12, 14, 16)}
CLUSTER_TEXT = re.compile(r"//192\.168\.0\.(10|11|12|14|16)(?![0-9])")
URL = re.compile(r"https://([0-9.]+)(:[0-9]{1,5})?(/[^\s\"']*)?")
TFVARS_LINE = re.compile(r'\s*proxmox_endpoint\s*=\s*"([^"\\$%]*)"\s*(#.*)?')
PROVIDER = re.compile(r'^\s*provider\s+"?proxmox"?\s*\{')


class Refused(Exception):
    pass


def provider_endpoints(text: str) -> list[str]:
    """The right-hand side of every `endpoint =` inside a provider "proxmox" block; a block that opens and closes on
    one line, or braces this reading cannot follow, yields "<unreadable>"."""
    found, lines, i = [], text.splitlines(), 0
    while i < len(lines):
        if not PROVIDER.match(lines[i]):
            i += 1
            continue
        depth, j, block = 0, i, []
        while j < len(lines):
            line = re.sub(r'"(?:[^"\\]|\\.)*"', '""', lines[j].split("#", 1)[0].split("//", 1)[0])
            depth += line.count("{") - line.count("}")
            block.append(lines[j])
            if depth <= 0:
                break
            j += 1
        if depth != 0 or len(block) < 2 or "<<" in "\n".join(block):
            found.append("<unreadable>")
        for line in block[1:-1]:
            match = re.match(r"\s*endpoint\s*=\s*(.+?)\s*$", line)
            if match:
                found.append(match.group(1))
        i = j + 1
    return found


def endpoint_from_tfvars(root: Path) -> str:
    hcl, js = root / "terraform.tfvars", root / "terraform.tfvars.json"
    present = [p for p in (hcl, js) if p.exists()]
    if len(present) != 1:
        raise Refused("no terraform.tfvars names proxmox_endpoint" if not present else
                      "both terraform.tfvars and terraform.tfvars.json exist: which one decides is not read")
    if present[0] == js:
        value = json.loads(js.read_text()).get("proxmox_endpoint")
        if not isinstance(value, str):
            raise Refused("terraform.tfvars.json names no proxmox_endpoint string")
        return value
    lines = [line for line in hcl.read_text().splitlines() if "proxmox_endpoint" in line]
    matches = [TFVARS_LINE.fullmatch(line) for line in lines]
    if len(lines) != 1 or not matches[0]:
        raise Refused("terraform.tfvars does not hold exactly one plain line proxmox_endpoint = \"<url>\"")
    return matches[0].group(1)


def check(root: Path, environ) -> str:
    """The endpoint the root plans against, or Refused."""
    if "TF_VAR_proxmox_endpoint" in environ:
        raise Refused("TF_VAR_proxmox_endpoint is set: the endpoint would not be the one read here")
    cli = sorted(k for k in environ if k.startswith("TF_CLI_ARGS"))
    if cli:
        raise Refused(f"{', '.join(cli)} set: it can carry -var or -var-file")
    if not root.is_dir():
        raise Refused("no such root")
    extra = sorted(p.name for p in root.iterdir() if p.name.endswith((".auto.tfvars", ".auto.tfvars.json", ".tf.json")))
    if extra:
        raise Refused(f"{', '.join(extra)} can set the endpoint after terraform.tfvars")
    sources = {p.name: p.read_text() for p in sorted(root.glob("*.tf"))}
    for name, text in sources.items():
        if CLUSTER_TEXT.search(text):
            raise Refused(f"{name} writes a new-cluster address (192.168.0.10/.11/.12/.14/.16)")
    endpoints = [e for text in sources.values() for e in provider_endpoints(text)]
    if not endpoints or any(e != "var.proxmox_endpoint" for e in endpoints):
        raise Refused("its provider \"proxmox\" endpoint is not var.proxmox_endpoint alone"
                      + (f" ({', '.join(sorted(set(endpoints)))})" if endpoints else " (no provider block found)"))
    value = endpoint_from_tfvars(root)
    match = URL.fullmatch(value)
    try:
        address = ipaddress.IPv4Address(match.group(1)) if match else None
    except ValueError:
        address = None
    if address is None:
        raise Refused("proxmox_endpoint is not https://<IPv4 address>: a host name or another form is not checked")
    if address in CLUSTER:
        raise Refused(f"proxmox_endpoint targets the new-cluster address {address} (192.168.0.10/.11/.12/.14/.16), "
                      "not a retired host address it once was")
    return value


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print("usage: legacy-endpoint-guard.py <root>", file=sys.stderr)
        return 2
    root = Path(argv[0])
    try:
        check(root, os.environ)
    except Refused as refused:
        print(f"{root}: refused by the legacy endpoint guard: {refused}. The old environment no longer exists: legacy "
              "roots have nothing left to manage.", file=sys.stderr)
        return 1
    except Exception as error:  # noqa: BLE001 - any failure is a refusal (#821 review)
        print(f"{root}: refused by the legacy endpoint guard: it could not read the root ({type(error).__name__}).",
              file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
