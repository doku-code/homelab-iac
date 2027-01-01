#!/usr/bin/env python3
"""Turn the CI workflows that run on a push to main into the merge gate's step plan (TASK-064).

scripts/merge-gate.sh runs the copy beside itself (main's trusted copy, when lead-integrate.sh runs it) on the
candidate's own workflow YAML, so the gate runs the steps of the commit it validates: every `run:` step of every
gated workflow, in order. The only steps it does not run are the reviewed ones in SKIPS, which set up the CI
machine (checkout, tool installation into /usr/local/bin or /opt). A skip is keyed on the workflow, the step name
and the sha256 of the step's text (its run or uses, env and with): a changed install step is refused until the
table is reviewed again. Machine paths are rewritten by SUBSTITUTIONS. Anything the gate cannot run faithfully
(expressions, step conditions, another shell, defaults, an unlisted push workflow) is an error, never a silent skip.

The gate also plans the base commit (origin/main) with this same parser: a run step the candidate removes is
printed and refused unless the lead accepts it (--accept-removed-steps in lead-integrate.sh).

The tools the skipped steps would install come from root-owned paths that ansible/roles/agent_worker installs
with the CI pins (TOOLS); --check-tools verifies every archive and installed file against them before any step runs.

  merge-gate-steps.py --root DIR --list
  merge-gate-steps.py --root DIR --emit OUT [--base-root BASE] [--accept-removed]
  merge-gate-steps.py --check-tools DIR
  merge-gate-steps.py --harness-config-diff BASE.yaml CANDIDATE.yaml   (lead-integrate.sh: paths/documents changed?)
  merge-gate-steps.py --generated-files HARNESS_DIR ROOT               (what the gate's patch may create or modify)
  merge-gate-steps.py --check-maps-patch PATCH HARNESS_DIR ROOT LS_FILES  (lead-integrate.sh, before `git apply`)
"""
from __future__ import annotations

import argparse
import ast
import fnmatch
import hashlib
import json
import os
import re
import shlex
import stat
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

import yaml

WORKFLOW_DIR = ".forgejo/workflows"
# Run in this order: the workflows a push to main triggers that validate the commit.
GATED = ("validate.yml", "harness-docs-validate.yml")
# Every other workflow, why the gate does not run it, and the only triggers it may have: "triggers" lists the
# allowed keys of `on:`, "on_sha256" pins `on:` exactly (sha256 of its canonical JSON; a tuple while a reviewed change
# of the trigger list is on its way: main's parser judges a candidate's workflows, so the new pin lands one change
# before the list it pins; the old pin stays in the change of the list and leaves in a later one, because a local run
# with MERGE_GATE_BASE (and tests/merge-gate.py) plans the base's workflows with the candidate's parser. An integration
# never does: lead-integrate.sh plans both with main's parser). A listed workflow with other
# triggers, and an unlisted one that runs on a push, a workflow_run or a schedule, are refused.
NOT_GATED = {
    "deploy.yml": {"reason": "manual OpenTofu plan/apply on the deploy runner: an operation, not a check",
                   "triggers": ("workflow_dispatch",)},
    "harness-wiki-publish.yml": {"reason": "publishes the documentation to the Wiki.js page tree (branch wiki): publication, not a check",
                                 "on_sha256": "2fa8248ad39e3918ccd4b347b421fab26658e1c59165e687816d743b01a6a195"},
    "publish-ci-base.yml": {"reason": "manual image build and push: publication, not a check",
                            "triggers": ("workflow_dispatch",)},
    "publish-vulnerability-lookup.yml": {"reason": "manual image build and push (#543): publication, not a check",
                                         "triggers": ("workflow_dispatch",)},
}
# An unlisted workflow may only be started by hand: anything else (push, schedule, workflow_run, create, release,
# issue_comment, pull_request_target, ...) would run code on a runner without the gate.
UNLISTED_TRIGGERS = ("workflow_dispatch",)
# Forgejo 17.0.1 (modules/actions/workflows.go) runs every *.yml/*.yaml found recursively in the first of these
# directories that exists, and IsWorkflow() matches by plain prefix: only top-level regular files of
# .forgejo/workflows are accepted; anything else under these prefixes is refused.
WORKFLOW_PREFIXES = (".forgejo/workflows", ".gitea/workflows", ".github/workflows")
WORKFLOW_ROOTS = (".forgejo", ".gitea", ".github")

# The steps unit's network (scripts/lead-integrate.sh and the agent_worker role's proof both take it from main's copy
# through --unit-network, never from the candidate's). The checks unit has no network at all (PrivateNetwork=yes).
# AF_UNIX stays: terraform and tofu `validate` talk to their provider plugins over Unix sockets in $TMPDIR (go-plugin;
# traced on the workstation), so it cannot be dropped. Only explicit prefixes: systemd 259 refuses the names
# localhost, link-local and multicast in a transient unit's IPAddressDeny=; gate_network() checks every entry.
# Nothing on loopback is allowed, the resolver stub 127.0.0.53 included (a listener on 0.0.0.0 or :: answers there
# too): the unit gets a resolv.conf naming public resolvers and a hosts file with the addresses the lead resolved for
# `hosts`, bound over /etc/resolv.conf and /etc/hosts, and systemd-resolved's varlink sockets are inaccessible, so
# glibc cannot ask the stub through nss-resolve either.
GATE_NETWORK = {
    "deny": ("127.0.0.0/8", "::1/128",  # loopback: the lead's listeners, port-forwards and tunnels
             "169.254.0.0/16", "fe80::/10",  # link-local, cloud metadata addresses included
             "224.0.0.0/4", "ff00::/8", "255.255.255.255/32",  # multicast and broadcast
             "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10", "fc00::/7",
             "64:ff9b::/96", "64:ff9b:1::/48"),  # NAT64: an IPv4 address behind a translator
    # Public resolvers for the steps' DNS (outbound UDP and TCP 53 to them is not denied).
    "resolvers": ("1.1.1.1", "9.9.9.9"),
    # Homelab hosts the steps need, resolved by the lead at unit start (getent: the LAN's DNS) and written into the
    # unit's hosts file: the DokuLab package index (requirements-doku.txt, installed by `make setup-controller` with
    # pip --isolated, so the step cannot be pointed at a pre-fetched copy) and the doku.infra release asset
    # (ansible/requirements.yml). LIMIT: git.doku-lab.net is the edge pair's shared address, and IPAddressAllow= is
    # per address, every port: every name and port the edge pair serves is reachable from the steps unit. Follow-up:
    # a filtering forward proxy, or a per-uid nftables rule (needs the operator's approval).
    "hosts": ("git.doku-lab.net",),
    "families": ("AF_UNIX", "AF_INET", "AF_INET6", "AF_NETLINK"),
    # Path sockets and trees on this workstation the gate has no business reaching ("-": no error where absent).
    "inaccessible": ("-/run/dbus", "-/run/cups", "-/run/docker.sock", "-/run/containerd", "-/run/snapd.socket",
                     "-/run/snapd-snap.socket", "-/run/avahi-daemon", "-/run/xrdp", "-/run/user",
                     "-/run/systemd/resolve/io.systemd.Resolve", "-/run/systemd/resolve/io.systemd.Resolve.Monitor",
                     "-/srv/agent-work", "-/srv/agent-review", "-/srv/agents"),
}
EDGE_LIMIT = ("every name and port on the edge pair's shared address is reachable from the steps unit "
              "(IPAddressAllow= is per address)")
# Checks (not machine setup) in SKIPS: each is skipped only because the steps unit has no loopback. None since the
# Plane adapter's contract test left with Plane (TASK-126).
LOOPBACK_SKIPS: set[tuple[str, str]] = set()
# The steps unit tells the steps it has no loopback (--unit-network sets it in the unit's environment): tests that
# start a local server for one case skip that case, and say so, when it is set.
NO_LOOPBACK_ENV = "MERGE_GATE_NO_LOOPBACK"


def gate_network() -> dict:
    """GATE_NETWORK, refused unless every deny entry is an explicit prefix and every resolver an address systemd
    and glibc parse, and no resolver is in a denied range."""
    import ipaddress
    for prefix in GATE_NETWORK["deny"]:
        if "/" not in prefix:
            raise PlanError(f"GATE_NETWORK deny: {prefix!r} is not an explicit address prefix")
        try:
            ipaddress.ip_network(prefix, strict=True)
        except ValueError as error:
            raise PlanError(f"GATE_NETWORK deny: {prefix!r}: {error}") from None
    for resolver in GATE_NETWORK["resolvers"]:
        try:
            address = ipaddress.ip_address(resolver)
        except ValueError as error:
            raise PlanError(f"GATE_NETWORK resolvers: {resolver!r}: {error}") from None
        if any(address in ipaddress.ip_network(p) for p in GATE_NETWORK["deny"]):
            raise PlanError(f"GATE_NETWORK resolvers: {resolver} is in a denied range")
    return GATE_NETWORK


def _resolve(host: str) -> list[str]:
    """The addresses the lead's resolver gives for host (getent ahosts, as before), sorted, IPv4 first."""
    import ipaddress
    import subprocess
    out = subprocess.run(["getent", "ahosts", host], capture_output=True, text=True).stdout
    found = set()
    for line in out.splitlines():
        try:
            found.add(ipaddress.ip_address(line.split()[0]))
        except (ValueError, IndexError):
            continue
    return [str(a) for a in sorted(found, key=lambda a: (a.version, a))]


def _own_global_ipv6() -> list[str]:
    """This host's global IPv6 addresses (/proc/net/if_inet6, scope 00): reached from the unit they are local."""
    import ipaddress
    path = Path(os.environ.get("MERGE_GATE_IF_INET6", "/proc/net/if_inet6"))
    try:
        lines = path.read_text().splitlines()
    except OSError:
        return []
    found = set()
    for line in lines:
        fields = line.split()
        if len(fields) >= 4 and fields[3] == "00" and re.fullmatch(r"[0-9a-f]{32}", fields[0]):
            found.add(ipaddress.IPv6Address(bytes.fromhex(fields[0])))
    return [str(a) for a in sorted(found)]


def _public_ipv4() -> str:
    """The site's public IPv4 (hairpin through the firewall's port forwards): MERGE_GATE_PUBLIC_IPV4 if set, else
    what the first public resolver sees (TXT whoami.cloudflare, class CH, answered by 1.1.1.1)."""
    import ipaddress
    import socket
    import struct
    # The address is the site's: no error names it (ipaddress's own message would quote the value).
    given = os.environ.get("MERGE_GATE_PUBLIC_IPV4")
    if given:
        try:
            return str(ipaddress.IPv4Address(given))
        except ValueError:
            raise PlanError("MERGE_GATE_PUBLIC_IPV4 is not an IPv4 address") from None
    ident = os.getpid() & 0xFFFF
    query = (struct.pack(">HHHHHH", ident, 0x0100, 1, 0, 0, 0) + b"\x06whoami\x0acloudflare\x00"
             + struct.pack(">HH", 16, 3))
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(5)
        sock.sendto(query, ("1.1.1.1", 53))
        reply = sock.recv(512)
    if len(reply) < 12 or struct.unpack(">H", reply[:2])[0] != ident or struct.unpack(">H", reply[6:8])[0] < 1:
        raise PlanError("cannot learn the site's public IPv4 (whoami.cloudflare); set MERGE_GATE_PUBLIC_IPV4")
    at = 12
    while reply[at]:  # the question's name
        at += reply[at] + 1
    at += 5  # its end, type, class
    at += 2 if reply[at] & 0xC0 == 0xC0 else len(reply[at:].split(b"\x00", 1)[0]) + 1  # the answer's name
    rtype, _cls, _ttl, length = struct.unpack(">HHIH", reply[at:at + 10])
    data = reply[at + 10:at + 10 + length]
    if rtype != 16 or not data:
        raise PlanError("cannot learn the site's public IPv4 (no TXT answer); set MERGE_GATE_PUBLIC_IPV4")
    try:
        return str(ipaddress.IPv4Address(data[1:1 + data[0]].decode("ascii", "replace")))
    except ValueError:
        raise PlanError("the public resolver's whoami answer is not an IPv4 address; set MERGE_GATE_PUBLIC_IPV4") from None


def unit_network(outdir: Path) -> tuple[list[str], list[str]]:
    """The steps unit's network properties and the addresses resolved at unit start that the role's proof checks.
    Writes outdir/resolv.conf and outdir/hosts (bound over /etc) and outdir/props (one property per line)."""
    import ipaddress
    net = gate_network()
    if not re.fullmatch(r"/[A-Za-z0-9._/-]+", str(outdir)):
        raise PlanError(f"--unit-network: {str(outdir)!r} is not a plain absolute path")
    hosts = {}
    for host in net["hosts"]:
        hosts[host] = _resolve(host)
        if not hosts[host]:
            raise PlanError(f"cannot resolve {host}, which the steps need (GATE_NETWORK hosts)")
    dynamic = _own_global_ipv6() + [_public_ipv4()]
    deny = list(net["deny"]) + [f"{a}/{ipaddress.ip_address(a).max_prefixlen}" for a in dynamic]
    allow = sorted({f"{a}/{ipaddress.ip_address(a).max_prefixlen}" for addrs in hosts.values() for a in addrs})
    outdir.mkdir(parents=True, exist_ok=True)
    (outdir / "resolv.conf").write_text("# merge gate: public resolvers only (GATE_NETWORK resolvers)\n"
                                        + "".join(f"nameserver {r}\n" for r in net["resolvers"]) + "options edns0\n")
    (outdir / "hosts").write_text("# merge gate: the hosts the steps need, as the lead resolved them at unit start\n"
                                  "127.0.0.1 localhost\n::1 localhost ip6-localhost ip6-loopback\n"
                                  + "".join(f"{a} {h}\n" for h, addrs in hosts.items() for a in addrs))
    props = [f"InaccessiblePaths={p}" for p in net["inaccessible"]] + [
        f"IPAddressDeny={' '.join(deny)}", f"IPAddressAllow={' '.join(allow)}",
        f"RestrictAddressFamilies={' '.join(net['families'])}",
        f"BindReadOnlyPaths={outdir}/resolv.conf:/etc/resolv.conf", f"BindReadOnlyPaths={outdir}/hosts:/etc/hosts",
        f"Environment={NO_LOOPBACK_ENV}=1"]
    (outdir / "props").write_text("".join(p + "\n" for p in props))
    return props, dynamic


_CHECKOUT = "the gate checks out the exact candidate commit itself, full history, in a fresh directory"
# (workflow, step name, sha256 of the step text) -> (reason, tools the gate must find on PATH in its place).
SKIPS = {
    ("validate.yml", "Check out repository",
     "010d258d43bec766c81641c3ba351dcd8dd84f37bcdb333adeb7eb4e7b4dfaca"): (_CHECKOUT, ()),
    ("validate.yml", "Install verified secret scanner",
     "0870e28009d14c80170b05647353575fe2b394a0a83b7593b1968382ac309745"): (
        "installs gitleaks into /usr/local/bin; the gate uses the role's verified copy", ("gitleaks",)),
    ("validate.yml", "Install validation tools",
     "8235dede96d9187995bd2808d63d0db51af881b448c68db2ec413e6ac7e51945"): (
        "apt-get on the CI container; the validation guest and the workstation have the packages (php-cli since #588)",
        ("php", "python3", "unzip")),
    ("validate.yml", "Install standalone Compose v2 for static validation",
     "ea0c80f62b9819b854172f220b80afc55c09e7a71dc73280efff6d6432ca8c31"): (
        "installs docker-compose into /usr/local/bin; the gate uses the role's verified copy", ("docker-compose",)),
    ("validate.yml", "Install Terraform",
     "8d547136839acb070c04ee646ab26df4125a9dad3924478abbf6bc0e37d99c78"): (
        "installs terraform into /usr/local/bin; the gate uses the role's verified copy", ("terraform",)),
    ("validate.yml", "Install pinned controller Python",
     "1b797f4b429e4d01c0f675c2c63f10dc4d9d31516093512e1b362ca15c9f6dee"): (
        "unpacks Python into /opt/controller-python; the gate passes MERGE_GATE_CONTROLLER_PYTHON instead",
        ("$MERGE_GATE_CONTROLLER_PYTHON",)),
    ("validate.yml", "Install pinned OpenTofu",
     "f93687ef51db4a8eaa05e30c79eecab375fb890e1657b497c1c4575fbdc094e3"): (
        "installs tofu into /usr/local/bin; the gate uses the role's verified copy", ("tofu",)),
    ("validate.yml", "Install pinned kubectl for offline Kustomize rendering",
     "97f16f677f97f5dab7c16ab5a550e2d4aee8dbcfdf316b0e6a8a6fe479407fea"): (
        "installs kubectl into /usr/local/bin; the gate uses the role's verified copy", ("kubectl",)),
    ("harness-docs-validate.yml", "Check out repository",
     "010d258d43bec766c81641c3ba351dcd8dd84f37bcdb333adeb7eb4e7b4dfaca"): (_CHECKOUT, ()),
    ("harness-docs-validate.yml", "Install Python",
     "0dfe51cf37a62db6d13488991a98672cfa9e6609e2cce4a1d7dbaf60f4f0a26b"): (
        "apt-get on the CI container; the workstation has the packages", ("git", "python3")),
}
# A reviewed new text of a skipped step on its way (the two-step rule of the trigger pins): (workflow, step name, new
# sha256) -> its key in SKIPS, the same skip under either text. Main's parser judges a candidate's workflows, so the new
# digest lands here one change before the workflows; the old key stays for a local run with MERGE_GATE_BASE (and the
# test), which plans the base's workflows with the candidate's parser (an integration plans both with main's). A
# later change puts the new digest in SKIPS and empties this.
SKIPS_NEXT = {
    # The checkout action pinned by commit, its tag in a comment (Renovate, pull request 4).
    ("validate.yml", "Check out repository", "a986859dda2e8e0cb2d46ca54990994368c5b4c5b38e8a2e830ddbc93fec2b73"):
        ("validate.yml", "Check out repository", "010d258d43bec766c81641c3ba351dcd8dd84f37bcdb333adeb7eb4e7b4dfaca"),
    ("harness-docs-validate.yml", "Check out repository", "a986859dda2e8e0cb2d46ca54990994368c5b4c5b38e8a2e830ddbc93fec2b73"):
        ("harness-docs-validate.yml", "Check out repository", "010d258d43bec766c81641c3ba351dcd8dd84f37bcdb333adeb7eb4e7b4dfaca"),
    # php-cli added to the apt-get list (#588: tests/suricata-pfsense.py runs the PHP program it sends to pfSense). The
    # gate requires php on PATH in its place (the SKIPS entry), under either text.
    ("validate.yml", "Install validation tools", "140e69233c978c8f1bc6c339cf1730ed6ccdf074854caec3f71817914db9e90e"):
        ("validate.yml", "Install validation tools", "8235dede96d9187995bd2808d63d0db51af881b448c68db2ec413e6ac7e51945"),
}
# workflow -> [(CI machine path, replacement)]: applied to every step of that workflow that the gate runs.
SUBSTITUTIONS = {
    "validate.yml": [("/opt/controller-python/bin/python3", '"$MERGE_GATE_CONTROLLER_PYTHON"')],
    # /tmp is shared on the workstation: the gate's own temporary directory instead.
    "harness-docs-validate.yml": [("/tmp/harness-venv", '"$MERGE_GATE_TMP/harness-venv"')],
}
# The gate's own step, not in CI: the trusted `harness docs index` and the candidate's `make docs-maps`, right after
# the controller environment exists. Stale generated files end the gate with exit 3 and a patch that
# lead-integrate.sh applies only to the generated files.
MAPS_AFTER = ("validate.yml", "Rebuild controller environment")
# Concurrency (TASK-112). The gate runs the plan in order; a step may overlap with its neighbours only when main's
# parser marks it concurrent, and every other step is a barrier: it starts when everything before it has ended and
# nothing after it starts before it ends. So whatever builds state later steps read (the controller environment, the
# collections, the harness venv, the generated docs, an install a step adds) stays in order, and a workflow edit that
# adds an unknown kind of step only makes it serial. A step is concurrent when each of its lines (blank lines,
# comments and `set -euo pipefail` aside) matches CONCURRENT_LINES: an offline check that writes only below its own
# temporary directory or its own `.local/tofu-check/<root>` (each Make target names its own roots), or when its exact
# text was reviewed for that (CONCURRENT_REVIEWED: workflow, name and the sha256 of the step as the gate renders it, so
# its script, its environment merged from the workflow, the job and the step, and its working directory; an edited
# step, or one that gains an environment variable at any level, is a barrier again until it is reviewed). A step with a
# working directory is always a barrier. Concurrent steps share the checkout, the controller venv (written only by barriers before them) and
# TMPDIR (each takes its own mktemp).
CONCURRENT_LINES = re.compile(
    r"(?:[A-Z][A-Z0-9_]*=[A-Za-z0-9_./-]* )*"
    r"(?:make [a-z0-9][a-z0-9-]*-check"
    r"|\.venv/bin/python tests/[a-z0-9][a-z0-9_-]*\.py"
    r"|docker-compose -f [A-Za-z0-9_./-]+ config --quiet"
    r"|git show --format= --check HEAD)")
CONCURRENT_REVIEWED = {
    ("validate.yml", "Validate Terraform formatting and configuration", "868d9a9b7cc6bf775463f7907cf4a73062d41b2dba5ee07831c58c551f08f51d"):
        "terraform fmt and validate of the legacy roots, each with its own TF_DATA_DIR, the plugin cache in the step's "
        "own mktemp",
    ("validate.yml", "Validate Ansible playbooks", "9e973c13938fc729dbd3712c4c89119b76494252f4e7d10d17f3c27ba1c0f9ec"):
        "ansible-playbook --syntax-check of each playbook against the collections installed before it",
    ("validate.yml", "Validate OpenTofu root terraform/stacks/disposable-vm offline", "c8872ad4578481121cb835acd3944b0717f39fe1e19bcd631afc4e120c01a49d"):
        "tofu fmt, init, validate and test with TF_DATA_DIR in its own mktemp",
    ("validate.yml", "Check the hash-pinned DokuLab packages", "8c17145d3f54e5faef4ef5224857c36116d0aee15155292403789f2cb7080a31"):
        "reads the installed versions of the controller venv",
    ("validate.yml", "Test the Wiki.js portal export and its checks offline", "6f7d0c7ceb14985917239faa34e2f3a8a83bf79576e7e25c9fe125ff2abc81b5"):
        "tests/wiki.py, tests/forgejo-external-wiki.py (a fake Forgejo in the process, no listener) and an export into its own mktemp",
    ("validate.yml", "Parse configuration and check script syntax", "f337964301be9cf2ebb34c9ad55d7bdc87bc97b32599792c27e6a1ff8cd3d2ea"):
        "scripts/check-quality.py parses files and writes nothing",
}
STEP_KEYS = {"name", "run", "uses", "with", "env", "working-directory", "shell", "id"}
JOB_KEYS = {"if", "runs-on", "steps", "env", "name", "timeout-minutes", "permissions", "needs"}

# The tools the skipped steps install, exactly as CI pins them (tests/merge-gate.py compares with validate.yml
# and the role's defaults). archive: the downloaded file, kept in <tools>/archives; member: the file in it that
# is installed as <tools>/bin/<name> (None: the download is the binary); tree: unpacked whole under <tools>/<tree>.
TOOL_OWNER_UID = 0  # the role installs them as root
TOOLS = {
    "gitleaks": {"version": "8.30.1", "archive": "gitleaks_8.30.1_linux_x64.tar.gz",
                 "sha256": "551f6fc83ea457d62a0d98237cbad105af8d557003051f41f3e7ca7b3f2470eb", "member": "gitleaks"},
    "docker-compose": {"version": "2.39.4", "archive": "docker-compose-linux-x86_64",
                       "sha256": "7af95166a730b87e172d4fc9aefea8725d3c6c7327d59149267b452114ddb7d4", "member": None},
    "terraform": {"version": "1.16.1", "archive": "terraform_1.16.1_linux_amd64.zip",
                  "sha256": "745d33b4b02b7980c62a38ec1beea24ee084ea8caf3f503c200554bd9a0cbe49", "member": "terraform"},
    "tofu": {"version": "1.13.9", "archive": "tofu_1.13.9_linux_amd64.zip",
             "sha256": "bc44eb6b06446ba83bd4072114891987f590f66cca712737a7f1147c50c539ce", "member": "tofu"},
    "kubectl": {"version": "1.35.8", "archive": "kubectl",
                "sha256": "874d5e72dbb819f43cff16bcd1e4f8bac5b7f2361fe1e55049b0a6c676fb0cbf", "member": None},
    "python": {"version": "3.14.0",
               "archive": "cpython-3.14.0+20251014-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz",
               "sha256": "493c477b4a88bb1ea2f6c6f57fa0e88ffbe55d9e7b1405c4699f2d41c04eb154", "tree": "python"},
}


# The providers the steps' `init -lockfile=readonly` install (TASK-119): from a filesystem mirror the role keeps under
# <tools>/providers (packed layout: <host>/<namespace>/<type>/terraform-provider-<type>_<version>_<platform>.zip, the
# registry's own zip), never from a registry. merge-gate.sh points TF_CLI_CONFIG_FILE at <tools>/providers.tfrc, which
# has a filesystem_mirror and no `direct` block. The versions are those the lock files name (provider_locks, read as
# data); the role derives the same list with --provider-locks when it is applied, and check_providers refuses a run
# whose lock files name a version the mirror lacks. OpenTofu and Terraform check each zip against the lock file
# themselves (zh: the zip's SHA-256, h1: its contents; one match is enough), so a tampered zip fails the step.
PROVIDER_HOSTS = ("registry.opentofu.org", "registry.terraform.io")
PROVIDER_PLATFORM = "linux_amd64"
PROVIDERS_DIR = "providers"
PROVIDERS_CONFIG = "providers.tfrc"
PROVIDERS_APPLY = "make agent-compute-configure"
_LOCK_NAME = ".terraform.lock.hcl"
# A lock file is a few kB (31 of them hold one provider each); anything larger is refused unread.
LOCK_MAX_BYTES = 1 << 20
# A root other than the first (a candidate's checkout, for a provider bump) may add at most this many versions to each
# provider the first root (main) already names, and no provider main does not name (review of TASK-119, finding 1).
MAX_NEW_VERSIONS = 2
_LOCK_OPEN = re.compile(r'provider "([^"\n]*)" \{')
_LOCK_VERSION = re.compile(r'  version += "([^"\n]*)"')
_LOCK_HASH = re.compile(r'    "([^"\n]*)",?')
_PROVIDER_PART = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
_PROVIDER_VERSION = re.compile(r"(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})")


def providers_config(mirror: Path) -> str:
    """The CLI configuration the gate's steps get (the role writes exactly this text)."""
    return ("# Managed by Ansible (agent_worker, TASK-119): the merge gate's providers come only from this mirror.\n"
            "provider_installation {\n"
            "  filesystem_mirror {\n"
            f'    path = "{mirror}"\n'
            "  }\n"
            "}\n")


def provider_zip(type_: str, version: str) -> str:
    return f"terraform-provider-{type_}_{version}_{PROVIDER_PLATFORM}.zip"


def _printable(text: str) -> str:
    """Candidate text for the gate's output: control characters removed, as merge-gate.sh does with `tr -d`."""
    return re.sub(r"[\x00-\x1f\x7f]", "", text)


def _lock_files_worktree(root: Path):
    """(relative path, problem or None, read) for every lock file below root, .git excepted."""
    for path in sorted(root.rglob(_LOCK_NAME)):
        rel = path.relative_to(root)
        if rel.parts[0] == ".git":
            continue
        if path.is_symlink() or not path.is_file():
            yield str(rel), "a symlink or not a regular file", None
            continue
        size = path.stat().st_size
        yield str(rel), (f"{size} bytes, more than {LOCK_MAX_BYTES}" if size > LOCK_MAX_BYTES else None), path.read_bytes


# The parser's git, isolated as the gate's own (`ggit` in merge-gate.sh): no system or global configuration, no
# fsmonitor or hooks, no lazy fetch of a partial clone, and nothing inherited that points git elsewhere (GIT_DIR,
# GIT_OBJECT_DIRECTORY, GIT_ALTERNATE_OBJECT_DIRECTORIES, GIT_CONFIG_*: every GIT_* variable is dropped).
_GIT_ISOLATION = ("-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null")


def _git(root: Path, *args: str) -> bytes:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL="/dev/null", GIT_NO_LAZY_FETCH="1")
    return subprocess.run(["git", *_GIT_ISOLATION, "-C", str(root), *args], capture_output=True, check=True, env=env).stdout


def commit_of(root: Path, ref: str) -> str:
    return _git(root, "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}").decode().strip()


def _lock_files_committed(root: Path, commit: str):
    """The same from a commit's tree, never root's working tree: an untracked or modified lock file changes nothing
    (review of TASK-119, finding 2)."""
    listing = _git(root, "ls-tree", "-r", "-z", "-l", "--full-tree", commit)
    for record in listing.split(b"\0"):
        meta, _, name = record.decode("utf-8", "surrogateescape").partition("\t")
        if not name or name.rsplit("/", 1)[-1] != _LOCK_NAME:
            continue
        mode, _kind, oid, size = meta.split()
        if mode not in ("100644", "100755"):
            yield name, f"mode {mode}: a symlink or not a regular file", None
            continue
        if int(size) > LOCK_MAX_BYTES:
            yield name, f"{size} bytes, more than {LOCK_MAX_BYTES}", None
            continue
        yield name, None, lambda oid=oid: _git(root, "cat-file", "blob", oid)


def _lock_blocks(text: str) -> tuple[list[tuple[str, list[str], list[str]]], str | None]:
    """The provider blocks of a lock file, line by line (linear in its length): (source, versions, quoted hashes), or
    the first line this reader does not accept. Outside a block only blank and comment lines; a block opens with
    `provider "..." {` at the start of a line and closes with `}` alone."""
    blocks: list = []
    current = None
    for number, line in enumerate(text.split("\n"), 1):
        if current is None:
            opened = _LOCK_OPEN.fullmatch(line)
            if opened:
                current = (opened.group(1), [], [])
            elif line.strip() and not line.startswith("#"):
                return blocks, f"line {number}: outside a provider block, not a comment"
            continue
        if line == "}":
            blocks.append(current)
            current = None
        elif "provider" in line and _LOCK_OPEN.search(line):
            return blocks, f"line {number}: a provider block inside another"
        elif version := _LOCK_VERSION.fullmatch(line):
            current[1].append(version.group(1))
        elif digest := _LOCK_HASH.fullmatch(line):
            current[2].append(digest.group(1))
    if current is not None:
        return blocks, f"provider {current[0]!r} is never closed"
    return blocks, None


def provider_locks(root: Path, committed: str | None = None) -> tuple[dict, list[str]]:
    """(host, namespace, type, version) -> {"zh": sorted zip hashes, "files": lock files} for every lock file below
    root (its working tree, or the tree of the commit `committed`), and the problems: a lock file that is a symlink, too large,
    under a dot directory (tofu would read it from a root there, so it is not skipped) or not read exactly, a host the
    mirror does not serve, a name or version outside the plain forms."""
    found: dict = {}
    problems: list[str] = []
    files = _lock_files_committed(root, committed) if committed else _lock_files_worktree(root)
    for rel, problem, read in files:
        parts = rel.split("/")
        if problem is None and any(part.startswith(".") for part in parts[:-1]):
            problem = "under a dot directory: tofu would still read it from a root there"
        if problem is not None:
            problems.append(f"{rel}: {problem}")
            continue
        blocks, problem = _lock_blocks(read().decode("utf-8", errors="replace"))
        if problem is not None:
            problems.append(f"{rel}: a provider block this reader cannot read ({problem})")
            continue
        for source, versions, hashes in blocks:
            parts = source.split("/")
            if len(versions) != 1:
                problems.append(f"{rel}: {source!r} has no single version")
                continue
            version = versions[0]
            if len(parts) != 3 or parts[0] not in PROVIDER_HOSTS or not all(_PROVIDER_PART.fullmatch(p) for p in parts[1:]):
                problems.append(f"{rel}: provider {source!r} is not on {' or '.join(PROVIDER_HOSTS)}: the gate's "
                                "mirror serves only those registries")
                continue
            if not _PROVIDER_VERSION.fullmatch(version):
                problems.append(f"{rel}: {source} version {version!r} is not a plain MAJOR.MINOR.PATCH")
                continue
            zh = sorted(h[3:] for h in hashes if re.fullmatch(r"zh:[0-9a-f]{64}", h))
            if not zh:
                problems.append(f"{rel}: {source} {version} lists no zh: hash (the zips' SHA-256)")
                continue
            entry = found.setdefault((*parts, version), {"zh": set(), "files": []})
            entry["zh"].update(zh)
            entry["files"].append(rel)
    for entry in found.values():
        entry["zh"] = sorted(entry["zh"])
    return found, problems


def provider_entries(locks: dict) -> list[dict]:
    """The role's list as JSON entries: one per provider version, with its zip, its path in the mirror and its zh."""
    return [{"host": h, "namespace": n, "type": t, "version": v, "zip": provider_zip(t, v), "platform": PROVIDER_PLATFORM,
             "path": f"{h}/{n}/{t}/{provider_zip(t, v)}", "zh": e["zh"], "files": e["files"]}
            for (h, n, t, v), e in sorted(locks.items())]


def provider_key(text: str) -> tuple[str, str, str] | None:
    """host/namespace/type as the reader accepts it, or None."""
    parts = text.split("/")
    if len(parts) == 3 and parts[0] in PROVIDER_HOSTS and all(_PROVIDER_PART.fullmatch(p) for p in parts[1:]):
        return parts[0], parts[1], parts[2]
    return None


def provider_list(main: Path, candidates: list[Path] = (), max_new: int = MAX_NEW_VERSIONS,
                  allow: list[tuple[str, str, str]] = ()) -> tuple[dict, list[str], str]:
    """The role's list, and main's commit: the providers the lock files of main's tree (refs/heads/main of the checkout
    `main`, whatever it has checked out) name, and from each candidate's HEAD only versions of those providers, at
    most max_new new versions per provider over all candidates together, so a lock file a candidate writes cannot have
    root download any provider, or any number of versions (review of TASK-119, finding 1). A provider in `allow` is
    admitted beyond main's set, under the same cap; nothing else of that tree is. For a version main names, main's zh:
    hashes alone decide (a candidate's hashes count only for the versions it adds). Entries carry the candidate root
    they come from in `files`."""
    commit = commit_of(main, "refs/heads/main")
    found, problems = provider_locks(main, committed=commit)
    named = {key[:3] for key in found}
    admitted = named | set(allow)
    main_versions = set(found)
    added: dict = {}
    for root in candidates:
        more, extra = provider_locks(root, committed=commit_of(root, "HEAD"))
        problems += [f"{root}: {p}" for p in extra]
        for key, entry in sorted(more.items()):
            files = [f"{root}/{f}" for f in entry["files"]]
            if key[:3] not in admitted:
                problems.append(f"{', '.join(files)}: {'/'.join(key[:3])} is a provider main ({commit[:12]}) does not "
                                "name: only main's providers are mirrored, and one named by --allow-provider")
                continue
            if key not in main_versions:
                versions = added.setdefault(key[:3], set())
                versions.add(key[3])
                if len(versions) > max_new:
                    problems.append(f"{', '.join(files)}: more than {max_new} new versions of {'/'.join(key[:3])} "
                                    f"({', '.join(sorted(versions))}): at most {max_new} per provider over every "
                                    "root other than main")
                    continue
            target = found.setdefault(key, {"zh": [], "files": []})
            if key not in main_versions:
                target["zh"] = sorted(set(target["zh"]) | set(entry["zh"]))
            target["files"] += files
    return found, problems, commit


def check_providers(root: Path, tools: Path, owner_uid: int = 0) -> tuple[list[str], list[str]]:
    """Problems with the mirror for the lock files below root, and one line per provider it serves to them. Every
    version a lock file names must be in the mirror as a root-owned, read-only zip whose SHA-256 is one of the lock
    files' zh hashes; the configuration must be exactly providers_config()."""
    locks, problems = provider_locks(root)
    served: list[str] = []
    mirror = tools / PROVIDERS_DIR
    config = tools / PROVIDERS_CONFIG
    if not mirror.is_dir() or mirror.is_symlink() or not config.is_file() or config.is_symlink():
        return problems + [f"{mirror} or {config} missing: the role installs the provider mirror ({PROVIDERS_APPLY})"], served
    _trusted(mirror, problems, owner_uid)
    _trusted(config, problems, owner_uid)
    if config.read_text(encoding="utf-8", errors="replace") != providers_config(mirror):
        problems.append(f"{config} is not the configuration the gate expects ({PROVIDERS_APPLY} writes it)")
    for (host, namespace, type_, version), entry in sorted(locks.items()):
        where = mirror / host / namespace / type_
        archive = where / provider_zip(type_, version)
        name = f"{host}/{namespace}/{type_} {version}"
        files = ", ".join(entry["files"][:3]) + (f" and {len(entry['files']) - 3} more" if len(entry["files"]) > 3 else "")
        if not archive.is_file() or archive.is_symlink():
            problems.append(f"{name} ({files}) is not in the gate's provider mirror: the lead applies the role "
                            f"({PROVIDERS_APPLY}) from a checkout whose lock files name it")
            continue
        if not all([_trusted(p, problems, owner_uid) for p in (mirror / host, mirror / host / namespace, where, archive)]):
            continue
        digest = _file_sha256(archive)
        if digest not in entry["zh"]:
            problems.append(f"{name}: {archive} matches none of the zh: hashes of {files}: the lead applies the role "
                            f"({PROVIDERS_APPLY}) again")
            continue
        served.append(f"{name} sha256:{digest} ({len(entry['files'])} lock files)")
    return problems, served


class PlanError(Exception):
    pass


class PinError(PlanError):
    """A NOT_GATED workflow whose `on:` matches none of its pins."""

    def __init__(self, workflow: str, digest: str):
        super().__init__(f"{workflow}: its triggers changed (on: sha256 {digest}); review NOT_GATED")
        self.workflow = workflow


class StrictLoader(yaml.SafeLoader):
    """SafeLoader that refuses what Forgejo's YAML 1.2 reader and PyYAML's YAML 1.1 would read differently, or what
    only serves to blow up: aliases (and so alias bombs), duplicate keys (last wins in PyYAML, silently), and keys
    YAML 1.1 reads as booleans, except the bare `on` (normalized by load()) and never together with a quoted "on"."""

    def compose_node(self, parent, index):
        if self.check_event(yaml.AliasEvent):
            event = self.peek_event()
            raise yaml.composer.ComposerError(None, None, "YAML aliases are refused", event.start_mark)
        return super().compose_node(parent, index)

    def construct_mapping(self, node, deep=False):
        seen = {}
        for key_node, _ in node.value:
            key = self.construct_object(key_node, deep=True)
            if isinstance(key, bool) and not (key_node.tag == "tag:yaml.org,2002:bool" and key_node.value == "on"
                                              and key_node.style is None):
                raise yaml.constructor.ConstructorError(
                    None, None, f"key {key_node.value!r} reads as a boolean in YAML 1.1 and as a string in 1.2", key_node.start_mark)
            try:
                hash(key)
            except TypeError:
                raise yaml.constructor.ConstructorError(None, None, "unhashable key", key_node.start_mark) from None
            if key in seen:
                raise yaml.constructor.ConstructorError(None, None, f"duplicate key {key_node.value!r}", key_node.start_mark)
            seen[key] = key_node
        if True in seen and "on" in seen:
            raise yaml.constructor.ConstructorError(None, None, "both `on` and \"on\": one of them would be ignored",
                                                    node.start_mark)
        return super().construct_mapping(node, deep=deep)


def strict_load(text: str):
    return yaml.load(text, Loader=StrictLoader)  # noqa: S506 (a SafeLoader subclass)


def load(root: Path, workflow: str) -> dict:
    try:
        data = strict_load((root / WORKFLOW_DIR / workflow).read_text())
    except yaml.YAMLError as error:
        raise PlanError(f"{workflow}: {error}") from None
    if not isinstance(data, dict):
        raise PlanError(f"{workflow}: not a mapping")
    if True in data:  # PyYAML reads the bare key `on` as True
        data["on"] = data.pop(True)
    return data


def check_workflow_entries(entries: list[tuple[str, str]]) -> list[str]:
    """Problems with (mode, path) entries of a commit's tree (`git ls-tree -r`): only top-level regular files of
    .forgejo/workflows may exist under the workflow prefixes Forgejo reads."""
    problems = []
    for mode, path in entries:
        if path in WORKFLOW_ROOTS:
            problems.append(f"{path}: not a directory (mode {mode})")
            continue
        if not path.startswith(WORKFLOW_PREFIXES):
            continue
        name = path[len(WORKFLOW_DIR) + 1:] if path.startswith(WORKFLOW_DIR + "/") else None
        if name is None:
            problems.append(f"{path}: Forgejo may read it as a workflow; only top-level files of {WORKFLOW_DIR} are allowed")
        elif "/" in name:
            problems.append(f"{path}: in a subdirectory (Forgejo lists workflows recursively)")
        elif mode != "100644":
            problems.append(f"{path}: mode {mode}, not a regular 100644 file")
    return problems


def _workflow_tree_problems(root: Path) -> list[str]:
    """The same rules on a directory tree (local runs and the lead's extracted copy)."""
    entries = []
    for top in WORKFLOW_ROOTS:
        base = root / top
        if not os.path.lexists(base):
            continue
        if base.is_symlink() or not base.is_dir():
            entries.append(("120000" if base.is_symlink() else "100644", top))
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            for name in dirnames + filenames:
                full = Path(dirpath) / name
                rel = full.relative_to(root).as_posix()
                if not rel.startswith(WORKFLOW_PREFIXES):
                    continue
                st = os.lstat(full)
                if stat.S_ISDIR(st.st_mode) and rel == WORKFLOW_DIR:
                    continue
                kind = "120000" if stat.S_ISLNK(st.st_mode) else "040000" if stat.S_ISDIR(st.st_mode) else \
                    ("100755" if st.st_mode & 0o111 else "100644") if stat.S_ISREG(st.st_mode) else "other"
                entries.append((kind, rel + ("/" if kind == "040000" and rel != WORKFLOW_DIR else "")))
    return check_workflow_entries(entries)


def _triggers(data: dict) -> dict:
    on = data.get("on") or {}
    if isinstance(on, str):
        return {on: None}
    if isinstance(on, list):
        return {name: None for name in on}
    return dict(on)


def _branch_matches(patterns, branch: str) -> bool:
    """CI's branch filter: the last matching pattern wins, a leading ! negates (`*` and `**` both match main)."""
    matched = False
    for pattern in patterns:
        negate = pattern.startswith("!")
        if fnmatch.fnmatchcase(branch, pattern[1:] if negate else pattern):
            matched = not negate
    return matched


def triggers_on_push_to_main(data: dict) -> bool:
    on = _triggers(data)
    if "push" not in on:
        return False
    push = on["push"]
    if not isinstance(push, dict):
        return True
    if "branches" in push:
        return _branch_matches(push["branches"] or [], "main")
    if "branches-ignore" in push:
        return not _branch_matches(push["branches-ignore"] or [], "main")
    # Only tag filters: a branch push does not trigger it.
    return not ("tags" in push or "tags-ignore" in push)


def _on_digest(data: dict) -> str:
    return hashlib.sha256(json.dumps(data.get("on"), sort_keys=True, default=str).encode()).hexdigest()


def step_digest(step: dict) -> str:
    """sha256 of what a step does: its run or uses text, plus its env and with (pins live there)."""
    text = json.dumps({"code": step.get("run", step.get("uses")), "env": step.get("env"), "with": step.get("with")},
                      sort_keys=True, default=str)
    return hashlib.sha256(text.encode()).hexdigest()


def _no_expression(where: str, value) -> None:
    if "${{" in str(value):
        raise PlanError(f"{where}: contains a ${{{{ }}}} expression the gate cannot evaluate")


def _scalar(value) -> str:
    # As CI renders env values: booleans lowercase, null empty.
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _env(where: str, env) -> dict:
    env = env or {}
    for key, value in env.items():
        _no_expression(f"{where} env {key}", value)
    return {str(k): _scalar(v) for k, v in env.items()}


def check_workflow_set(root: Path) -> None:
    problems = _workflow_tree_problems(root)
    if problems:
        raise PlanError("; ".join(problems))
    for path in sorted((root / WORKFLOW_DIR).glob("*.y*ml")):
        if path.name in GATED:
            continue
        data = load(root, path.name)
        rule = NOT_GATED.get(path.name)
        if rule is None:
            other = sorted(set(_triggers(data)) - set(UNLISTED_TRIGGERS))
            if other:
                raise PlanError(f"{path.name}: runs on {', '.join(other)} but is neither gated nor listed in NOT_GATED "
                                "(an unlisted workflow may only have workflow_dispatch)")
        elif "on_sha256" in rule:
            pins = rule["on_sha256"]
            if _on_digest(data) not in ((pins,) if isinstance(pins, str) else tuple(pins)):
                raise PinError(path.name, _on_digest(data))
        elif not set(_triggers(data)) <= set(rule["triggers"]):
            raise PlanError(f"{path.name}: may only run on {', '.join(rule['triggers'])}, not {sorted(_triggers(data))}")


def check_skips_next():
    """A SKIPS_NEXT entry stands for its own step only: the same workflow and step name as the SKIPS key it maps to,
    and that key reviewed in SKIPS. Checked here, by the trusted copy, not only by the candidate's tests."""
    for new, old in SKIPS_NEXT.items():
        if not (isinstance(new, tuple) and isinstance(old, tuple) and len(new) == len(old) == 3):
            raise PlanError(f"SKIPS_NEXT: {new!r} -> {old!r}: both sides are (workflow, step name, sha256)")
        if new[:2] != old[:2]:
            raise PlanError(f"SKIPS_NEXT: {new[0]} step {new[1]!r} maps to {old[0]} step {old[1]!r}: a new text keeps "
                            "its workflow and step name")
        if old not in SKIPS:
            raise PlanError(f"SKIPS_NEXT: {new[0]} step {new[1]!r} maps to a key that is not in SKIPS (sha256 {old[2]})")


def plan(root: Path) -> list[dict]:
    """Every step of the gated workflows in order: {workflow, job, name, action: run|skip|maps, ...}."""
    check_skips_next()
    check_workflow_set(root)
    steps = []
    for workflow in GATED:
        data = load(root, workflow)
        if "defaults" in data:
            raise PlanError(f"{workflow}: workflow-level 'defaults' is not supported by the merge gate")
        wf_env = _env(workflow, data.get("env"))
        for job_id, job in (data.get("jobs") or {}).items():
            where = f"{workflow} job {job_id}"
            extra = set(job) - JOB_KEYS
            if extra:
                raise PlanError(f"{where}: unsupported keys {sorted(extra)}")
            job_env = {**wf_env, **_env(where, job.get("env"))}
            for number, step in enumerate(job.get("steps") or [], 1):
                name = str(step.get("name") or step.get("run") or step.get("uses") or f"step {number}").splitlines()[0]
                here = f"{where} step '{name}'"
                extra = set(step) - STEP_KEYS
                if extra:
                    # `if:`, `continue-on-error:`, `timeout-minutes:`... change what runs: refuse, never guess.
                    raise PlanError(f"{here}: unsupported keys {sorted(extra)}")
                digest = step_digest(step)
                entry = {"workflow": workflow, "job": job_id, "name": name, "digest": digest}
                skip = SKIPS.get(SKIPS_NEXT.get((workflow, name, digest), (workflow, name, digest)))
                if skip:
                    entry.update(action="skip", reason=skip[0], requires=list(skip[1]))
                elif any(k[:2] == (workflow, name) for k in SKIPS):
                    raise PlanError(f"{here}: changed since its skip was reviewed (sha256 {digest}); "
                                    "review the step and update SKIPS in the trusted gate")
                elif "uses" in step:
                    raise PlanError(f"{here}: an action (uses: {step['uses']}) the gate cannot run and SKIPS does not cover")
                elif "run" not in step:
                    raise PlanError(f"{here}: neither run nor uses")
                else:
                    if step.get("shell", "bash") != "bash":
                        raise PlanError(f"{here}: shell '{step['shell']}' is not supported (bash only)")
                    script = str(step["run"])
                    _no_expression(here, script)
                    _no_expression(here, step.get("working-directory", ""))
                    for old, new in SUBSTITUTIONS.get(workflow, []):
                        script = script.replace(old, new)
                    entry.update(action="run", script=script,
                                 env={**job_env, **_env(here, step.get("env"))},
                                 workdir=step.get("working-directory"))
                steps.append(entry)
                if (workflow, name) == MAPS_AFTER:
                    steps.append({"workflow": "merge-gate", "job": "-",
                                  "name": "generated docs are current (harness docs index, make docs-maps)",
                                  "action": "maps", "digest": ""})
    if not any(e["action"] == "maps" for e in steps):
        raise PlanError(f"cannot place the docs-maps check: no step {MAPS_AFTER[1]!r} in {MAPS_AFTER[0]}")
    return steps


def concurrency_digest(entry: dict) -> str:
    """sha256 of a run step as the gate runs it (render): script, merged env and working directory."""
    return hashlib.sha256(render(entry).encode()).hexdigest()


def concurrency(entry: dict) -> str | None:
    """Why a run step may overlap with its concurrent neighbours, or None: a barrier (see CONCURRENT_LINES)."""
    if entry["action"] != "run" or entry.get("workdir"):
        return None
    reviewed = CONCURRENT_REVIEWED.get((entry["workflow"], entry["name"], concurrency_digest(entry)))
    if reviewed:
        return "reviewed: " + reviewed
    lines = [line.strip() for line in entry["script"].splitlines()]
    lines = [line for line in lines if line and not line.startswith("#") and line != "set -euo pipefail"]
    if lines and all(CONCURRENT_LINES.fullmatch(line) for line in lines):
        return "offline checks only"
    return None


def _keyed(steps: list[dict]) -> dict:
    """Run steps by (workflow, name, occurrence): two steps of the same name stay two steps."""
    seen: dict = {}
    keyed = {}
    for e in steps:
        if e["action"] != "run":
            continue
        n = seen[(e["workflow"], e["name"])] = seen.get((e["workflow"], e["name"]), 0) + 1
        keyed[(e["workflow"], e["name"], n)] = e
    return keyed


def _label(key) -> str:
    return f"{key[0]}: {key[1]}" + (f" (#{key[2]})" if key[2] > 1 else "")


def compare(base: list[dict], candidate: list[dict]) -> tuple[list[str], list[str], list[str], list[str]]:
    """(run steps of the base that the candidate no longer has, run steps with the same name and another body,
    run steps that both have but in another order, run steps only the candidate has). Order matters: a step runs
    with what the steps before it did."""
    base_keyed, cand_keyed = _keyed(base), _keyed(candidate)
    removed = [_label(k) for k in base_keyed if k not in cand_keyed]
    changed = [_label(k) for k, e in base_keyed.items() if k in cand_keyed and cand_keyed[k]["digest"] != e["digest"]]
    common_base = [k for k in base_keyed if k in cand_keyed]
    common_cand = [k for k in cand_keyed if k in base_keyed]
    moved = [f"{_label(k)} (was {common_base.index(k) + 1}., now {i + 1}. of the steps both run)"
             for i, k in enumerate(common_cand) if common_base[i] != k]
    added = [_label(k) for k in cand_keyed if k not in base_keyed]
    return removed, changed, moved, added


def workflow_gate_changes(base_root: Path, cand_root: Path) -> list[str]:
    """Workflow changes that count as gate changes: an added workflow, another `on:`, another `runs-on:`, and what no
    step digest covers: the workflow's `env:`, a job's `env:` and a job's `if:` (CI skips a job whose `if:` is false
    and gives every step the job's environment, which could make test cases skip themselves after the merge)."""
    def jobs_key(data, key):
        return {name: job.get(key) for name, job in (data.get("jobs") or {}).items() if isinstance(job, dict)}

    def jobs_runs_on(data):
        return jobs_key(data, "runs-on")
    base_files = {p.name for p in (base_root / WORKFLOW_DIR).glob("*.y*ml")}
    changes = []
    for path in sorted((cand_root / WORKFLOW_DIR).glob("*.y*ml")):
        if path.name not in base_files:
            changes.append(f"{path.name}(added)")
            continue
        base, cand = load(base_root, path.name), load(cand_root, path.name)
        if base.get("on") != cand.get("on"):
            changes.append(f"{path.name}(on)")
        if jobs_runs_on(base) != jobs_runs_on(cand):
            changes.append(f"{path.name}(runs-on)")
        if base.get("env") != cand.get("env"):
            changes.append(f"{path.name}(env)")
        for key in ("env", "if"):
            before, after = jobs_key(base, key), jobs_key(cand, key)
            for job in sorted(set(before) | set(after)):
                if before.get(job) != after.get(job):
                    changes.append(f"{path.name}(job {job} {key})")
    return changes


HARNESS_GUARDED = ("paths", "documents")


def harness_config_diff(base_file: Path, candidate_file: Path) -> list[str]:
    """Keys of harness.yaml that decide where the harness reads and writes, and differ between base and candidate."""
    def read(path):
        if not path.is_file():
            return None
        return strict_load(path.read_text()) or {}
    base, cand = read(base_file), read(candidate_file)
    if base is None or cand is None:
        return [] if base is cand else ["harness.yaml (added or removed)"]
    return [key for key in HARNESS_GUARDED if base.get(key) != cand.get(key)]


def generated_files(harness_dir: Path, root: Path) -> tuple[list[str], list[str]]:
    """(files the trusted harness writes and may create, patterns of the pages docs-maps may rewrite).

    Both come from main's trusted code: the harness's own `generated_paths` for main's harness.yaml, and the PAGES of
    main's scripts/docs-maps.py (a file, such as a .md page or a generated .json, or every *.md directly in a folder).
    docs-maps never creates a page.
    """
    sys.path.insert(0, str(harness_dir))
    from harness.core.config import load as load_config  # noqa: E402  (the trusted copy, from origin/main)
    from harness.hooks import generated_paths  # noqa: E402
    new = sorted({str(p) for p in generated_paths(load_config(root)) if p})
    pages = []
    tree = ast.parse((root / "scripts/docs-maps.py").read_text())
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(getattr(x, "id", "") == "PAGES" for x in node.targets):
            pages = [p if Path(p).suffix else p.rstrip("/") + "/*.md" for p in ast.literal_eval(node.value)]
    if not pages:
        raise PlanError("scripts/docs-maps.py at the base defines no PAGES")
    return new, pages


_HEADER_OK = re.compile(r"^(index [0-9a-f]+\.\.[0-9a-f]+( 100644)?|new file mode 100644|--- (a/\S+|/dev/null)|\+\+\+ b/\S+)$")


def check_maps_patch(text: str, new: list[str], pages: list[str], existing: dict) -> tuple[list[str], list[str]]:
    """(problems, touched paths) of the gate's generated-docs patch. `existing`: path -> index mode at the merge.

    Allowed: modifications of existing regular files (100644) that are generated (`new` or a page pattern, a `*`
    never crossing a /), and new 100644 files under exactly the names in `new`. Anything else is a problem: a
    deletion, rename, copy, mode change, symlink (120000), binary patch, quoted path, or a header git would read
    differently from this parser.
    """
    problems, touched = [], []

    def generated(path):
        return path in new or any(fnmatch.fnmatchcase(path, pattern) and path.count("/") == pattern.count("/")
                                  for pattern in pages)

    blocks = re.split(r"(?m)^(?=diff --git )", text)
    if blocks and blocks[0].strip():
        problems.append("text before the first `diff --git`")
    for block in blocks[1:]:
        lines = block.split("\n")
        match = re.fullmatch(r"diff --git a/(\S+) b/(\S+)", lines[0])
        if not match or match.group(1) != match.group(2):
            problems.append(f"unusable header: {lines[0]!r} (quoted, renamed or with spaces)")
            continue
        path = match.group(1)
        touched.append(path)
        created = False
        for line in lines[1:]:
            if line.startswith("@@") or line == "":
                break
            if not _HEADER_OK.match(line):
                problems.append(f"{path}: not a plain text modification ({line!r})")
                break
            if line == "new file mode 100644":
                created = True
            if line.startswith(("--- a/", "+++ b/")) and line[6:] != path:
                problems.append(f"{path}: header names another path ({line!r})")
            if line.startswith("index ") and not created and not line.endswith(" 100644"):
                problems.append(f"{path}: index line without mode 100644 ({line!r})")
        if created:
            if path in existing:
                problems.append(f"{path}: created, but it exists")
            elif path not in new:
                problems.append(f"{path}: a new file outside the generated names ({', '.join(new)})")
        elif path not in existing:
            problems.append(f"{path}: modified, but it does not exist")
        elif existing[path] != "100644":
            problems.append(f"{path}: index mode {existing[path]}, not 100644")
        elif not generated(path):
            problems.append(f"{path}: not a generated file ({', '.join(new + pages)})")
    if len(set(touched)) != len(touched):
        problems.append("a path appears twice")
    if not touched:
        problems.append("an empty patch")
    return problems, touched


def render(entry: dict) -> str:
    lines = [f"# {entry['workflow']} / {entry['job']} / {entry['name']}"]
    lines += [f"export {key}={shlex.quote(value)}" for key, value in entry["env"].items()]
    if entry.get("workdir"):
        lines.append(f"cd {shlex.quote(entry['workdir'])}")
    lines.append(entry["script"])
    return "\n".join(lines) + "\n"


def emit(steps: list[dict], out: Path) -> None:
    """plan.tsv (index, action, label, script or reason; a require row per tool of a skip) and concurrent.tsv (index and
    reason of each run step that may overlap with its concurrent neighbours; every other step is a barrier)."""
    out.mkdir(parents=True, exist_ok=True)
    rows, concurrent = [], []
    for index, entry in enumerate(steps, 1):
        label = re.sub(r"[\x00-\x1f\x7f]", " ", f"{entry['workflow']}: {entry['name']}")  # one TSV row, no escapes
        if entry["action"] == "run":
            script = out / f"{index:03d}.sh"
            script.write_text(render(entry))
            rows.append(f"{index}\trun\t{label}\t{script}")
            why = concurrency(entry)
            if why:
                concurrent.append(f"{index}\t{why}")
        elif entry["action"] == "maps":
            rows.append(f"{index}\tmaps\t{label}\tthe generated files of main's harness and docs-maps")
        else:
            rows.append(f"{index}\tskip\t{label}\t{entry['reason']}")
            rows += [f"{index}\trequire\t{label}\t{tool}" for tool in entry["requires"]]
    (out / "plan.tsv").write_text("\n".join(rows) + "\n")
    (out / "concurrent.tsv").write_text("".join(line + "\n" for line in concurrent))


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _trusted(path: Path, problems: list[str], owner_uid: int) -> bool:
    """Not a symlink (unless allowed by the caller), owned by root, not writable by group or others."""
    st = path.lstat()
    if st.st_uid != owner_uid or st.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
        problems.append(f"{path}: must be owned by uid {owner_uid} and not group/other-writable")
        return False
    return True


def check_tools(directory: Path, tools: dict = TOOLS, owner_uid: int = 0) -> list[str]:
    """Problems with the installed tools; empty when every archive and installed file matches its pin."""
    problems: list[str] = []
    for sub in (directory, directory / "archives", directory / "bin"):
        if not sub.is_dir() or sub.is_symlink():
            return [f"{sub}: missing or not a directory"]
        _trusted(sub, problems, owner_uid)
    for name, pin in tools.items():
        archive = directory / "archives" / pin["archive"]
        if not archive.is_file() or archive.is_symlink():
            problems.append(f"{name}: {archive} missing")
            continue
        _trusted(archive, problems, owner_uid)
        if _file_sha256(archive) != pin["sha256"]:
            problems.append(f"{name}: {archive} does not match the pinned sha256")
            continue
        if "tree" in pin:
            problems += _check_tree(archive, directory / pin["tree"], pin["tree"], owner_uid)
            continue
        installed = directory / "bin" / name
        if not installed.is_file() or installed.is_symlink():
            problems.append(f"{name}: {installed} missing")
            continue
        _trusted(installed, problems, owner_uid)
        member = pin.get("member")
        if member is None:
            expected = pin["sha256"]
        elif pin["archive"].endswith(".zip"):
            with zipfile.ZipFile(archive) as zf:
                expected = _sha256(zf.read(member))
        else:
            with tarfile.open(archive) as tf:
                expected = _sha256(tf.extractfile(member).read())
        if _file_sha256(installed) != expected:
            problems.append(f"{name}: {installed} differs from {member or 'the download'} in the pinned release")
    return problems


def _check_tree(archive: Path, target: Path, top: str, owner_uid: int) -> list[str]:
    problems: list[str] = []
    if not target.is_dir() or target.is_symlink():
        return [f"{target}: missing"]
    with tarfile.open(archive) as tf:
        for member in tf:
            parts = Path(member.name).parts
            if not parts or parts[0] != top:
                continue
            path = target.joinpath(*parts[1:])
            if member.isdir():
                if not path.is_dir() or path.is_symlink():
                    problems.append(f"{path}: missing directory")
                else:
                    _trusted(path, problems, owner_uid)
            elif member.issym():
                if not path.is_symlink() or os.readlink(path) != member.linkname:
                    problems.append(f"{path}: symlink differs from the release")
            elif member.isfile():
                if not path.is_file() or path.is_symlink():
                    problems.append(f"{path}: missing")
                elif _file_sha256(path) != _sha256(tf.extractfile(member).read()):
                    problems.append(f"{path}: differs from the release")
                else:
                    _trusted(path, problems, owner_uid)
            if len(problems) > 20:
                problems.append("... (stopped after 20 problems)")
                return problems
    return problems


# ── the execution budget's bound (TASK-118) ──────────────────────────────────────────────────────────────────────
# One number for the parallelism nested inside a gate: the steps that overlap (jobs) times the workers each step's own
# pool starts (TEST_JOBS, read by every test that pools) stays within the CPUs the unit may use. scripts/merge-gate.sh
# exports TEST_JOBS to every step; scripts/lead-integrate.sh computes the same for the report from the unit's cgroup;
# tests/fixtures/budget.py gives a test run outside the gate (a worker, a CI job) the same CPU count.
DEFAULT_JOBS = 4  # concurrent steps at most by default (TASK-112: the memory of 6 at once filled a 9 GB machine)
CGROUP_ROOT = Path("/sys/fs/cgroup")


def own_cgroup(proc: Path = Path("/proc/self/cgroup")) -> str | None:
    """This process's cgroup v2 path ("0::<path>"), or None where there is none (cgroup v1 only, no /proc)."""
    try:
        for line in proc.read_text().splitlines():
            if line.startswith("0::"):
                return line[3:] or "/"
    except OSError:
        pass
    return None


def granted_cpus(cgroup: str | None = None, root: Path = CGROUP_ROOT, cap: int | None = None) -> tuple[int, str]:
    """The CPUs this process may use and where the number comes from: the processors it may run on (affinity),
    lowered by the tightest cpu.max quota of its cgroup and of every parent visible to it (a unit's CPUQuota=, its
    slice's, a container's own limit at the root of its cgroup namespace), whole CPUs (rounded down), never below 1.
    cap: an upper bound handed down (an inherited TEST_JOBS: a gate run inside a step of another gate)."""
    try:
        cpus = len(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        cpus = os.cpu_count() or 1
    source = "processors"
    path = own_cgroup() if cgroup is None else cgroup
    if path is not None:
        directory = root / path.strip("/")
        while True:
            try:
                quota, period = (directory / "cpu.max").read_text().split()[:2]
                if quota != "max" and int(period) > 0:
                    limit = max(1, int(quota) // int(period))
                    if limit < cpus:
                        cpus, source = limit, "cpu.max of /" + str(directory.relative_to(root)).strip(".")
            except (OSError, ValueError):
                pass
            if directory == root or root not in directory.parents:
                break
            directory = directory.parent
    if cap is not None and 0 < cap < cpus:
        cpus, source = cap, "TEST_JOBS handed down"
    return max(1, cpus), source


def budget(cpus: int, jobs: int | None = None) -> tuple[int, int]:
    """(concurrent steps, workers per step) for `cpus` granted CPUs: jobs given by hand stand (MERGE_GATE_JOBS), else
    at most DEFAULT_JOBS and never more than the CPUs; per step the CPUs shared out, never below 1. So
    jobs x test_jobs <= cpus whenever jobs <= cpus (always by default; by hand above the CPUs, test_jobs is 1)."""
    jobs = jobs or max(1, min(DEFAULT_JOBS, cpus))
    return jobs, max(1, cpus // jobs)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--list", action="store_true")
    group.add_argument("--emit", type=Path)
    group.add_argument("--check-tools", type=Path)
    group.add_argument("--provider-locks", type=Path, nargs="+", metavar="ROOT",
                       help="the providers the lock files of the first ROOT's refs/heads/main and of each further ROOT's "
                            "HEAD (only versions of main's providers, at most --max-new-versions each over all of "
                            "them) name, as JSON (the role's list); main's commit on stderr")
    group.add_argument("--check-providers", nargs=2, type=Path, metavar=("ROOT", "TOOLS"),
                       help="refuse a lock file below ROOT that names a provider TOOLS/providers lacks")
    group.add_argument("--harness-config-diff", nargs=2, type=Path, metavar=("BASE", "CANDIDATE"))
    group.add_argument("--check-workflow-tree", type=Path, metavar="LS_TREE_Z",
                       help="`git ls-tree -r -z --full-tree <commit>` output: refuse workflow entries Forgejo may read")
    group.add_argument("--gate-network", action="store_true", help="print the steps unit's network configuration")
    group.add_argument("--gate-network-json", action="store_true",
                       help="the same as one JSON object of space-separated strings (the agent_worker role's proof)")
    group.add_argument("--unit-network", metavar="DIR",
                       help="write DIR/resolv.conf, DIR/hosts and DIR/props for the steps unit; print the properties "
                            "and, as target=ADDR, the addresses resolved now that the proof must find filtered")
    group.add_argument("--workflow-changes", nargs=2, type=Path, metavar=("BASE_ROOT", "CANDIDATE_ROOT"))
    group.add_argument("--generated-files", nargs=2, type=Path, metavar=("HARNESS_DIR", "ROOT"))
    group.add_argument("--check-maps-patch", nargs=4, type=Path, metavar=("PATCH", "HARNESS_DIR", "ROOT", "LS_FILES"))
    group.add_argument("--cpu-budget", action="store_true",
                       help="print `cpus=N jobs=N test_jobs=N source=...`: the bound for the steps (TASK-118)")
    parser.add_argument("--max-new-versions", type=int, default=MAX_NEW_VERSIONS,
                        help="--provider-locks: new versions per provider the roots other than the first may add")
    parser.add_argument("--allow-provider", action="append", default=[], metavar="HOST/NAMESPACE/TYPE",
                        help="--provider-locks: a provider main does not name that the further roots may add")
    parser.add_argument("--cgroup", help="--cpu-budget: this cgroup path (default: this process's own)")
    parser.add_argument("--cgroup-root", type=Path, default=CGROUP_ROOT)
    parser.add_argument("--jobs", type=int, help="--cpu-budget: concurrent steps set by hand (MERGE_GATE_JOBS)")
    parser.add_argument("--cap", type=int, help="--cpu-budget: an upper bound handed down (an inherited TEST_JOBS)")
    parser.add_argument("--base-root", type=Path, help="plan this tree too and refuse removed run steps")
    parser.add_argument("--accept-removed", action="store_true")
    args = parser.parse_args()
    if args.cpu_budget:
        if (args.jobs is not None and not 1 <= args.jobs <= 99) or (args.cap is not None and args.cap < 1):
            print("merge-gate-steps: --jobs must be 1 to 99 and --cap at least 1", file=sys.stderr)
            return 2
        cpus, source = granted_cpus(args.cgroup, args.cgroup_root, args.cap)
        jobs, test_jobs = budget(cpus, args.jobs)
        print(f"cpus={cpus} jobs={jobs} test_jobs={test_jobs} source={source.replace(' ', '_')}")
        return 0
    if args.harness_config_diff:
        for key in harness_config_diff(*args.harness_config_diff):
            print(key)
        return 0
    if args.check_workflow_tree:
        entries = []
        for record in args.check_workflow_tree.read_bytes().split(b"\0"):
            if record:
                meta, _, path = record.decode("utf-8", "surrogateescape").partition("\t")
                entries.append((meta.split()[0], path))
        problems = check_workflow_entries(entries)
        for problem in problems:
            print(f"merge-gate-steps: workflow tree refused: {problem!r}"[:400], file=sys.stderr)
        return 1 if problems else 0
    if args.unit_network:
        try:
            props, dynamic = unit_network(Path(args.unit_network))
        except (PlanError, OSError, ValueError) as error:
            print(f"merge-gate-steps: {error}", file=sys.stderr)
            return 1
        print("\n".join(props + [f"target={a}" for a in dynamic]))
        return 0
    if args.gate_network or args.gate_network_json:
        try:
            network = gate_network()
        except PlanError as error:
            print(f"merge-gate-steps: {error}", file=sys.stderr)
            return 1
        if args.gate_network_json:
            print(json.dumps({key: " ".join(values) for key, values in network.items()}))
            return 0
        for key, values in network.items():
            print(key, " ".join(values))
        return 0
    if args.workflow_changes:
        try:
            for change in workflow_gate_changes(*args.workflow_changes):
                print(change)
        except (OSError, yaml.YAMLError, PlanError) as error:
            print(f"merge-gate-steps: cannot compare the workflows: {error}", file=sys.stderr)
            return 2
        return 0
    if args.generated_files:
        new, pages = generated_files(*args.generated_files)
        print("\n".join([f"new {p}" for p in new] + [f"page {p}" for p in pages]))
        return 0
    if args.check_maps_patch:
        patch, harness_dir, root, ls_files = args.check_maps_patch
        new, pages = generated_files(harness_dir, root)
        existing = {}
        for line in ls_files.read_text().splitlines():  # `git ls-files -s`: mode sha stage\tpath
            meta, _, path = line.partition("\t")
            existing[path] = meta.split()[0]
        problems, touched = check_maps_patch(patch.read_text(), new, pages, existing)
        for problem in problems:
            print(f"merge-gate-steps: maps patch refused: {problem}", file=sys.stderr)
        print("\n".join(touched))
        return 1 if problems else 0
    if args.provider_locks:
        if args.max_new_versions < 0:
            print("merge-gate-steps: --max-new-versions must be 0 or more", file=sys.stderr)
            return 2
        allow = [provider_key(text) for text in args.allow_provider]
        if None in allow:
            print(_printable(f"merge-gate-steps: --allow-provider takes host/namespace/type on {' or '.join(PROVIDER_HOSTS)}: "
                             f"{args.allow_provider!r}"), file=sys.stderr)
            return 2
        try:
            locks, problems, commit = provider_list(args.provider_locks[0], args.provider_locks[1:], args.max_new_versions, allow)
            print(f"merge-gate-steps: main is {commit} (refs/heads/main of {args.provider_locks[0]})"
                  + "".join(f"; allowed beyond it: {'/'.join(key)}" for key in allow), file=sys.stderr)
        except (OSError, subprocess.CalledProcessError) as error:
            locks, problems = {}, [f"the committed lock files cannot be read: {error}"]
        for problem in problems:
            print(_printable(f"merge-gate-steps: PROVIDER {problem}"), file=sys.stderr)
        if problems:
            return 1
        print(json.dumps(provider_entries(locks)))
        return 0
    if args.check_providers:
        problems, served = check_providers(*args.check_providers, TOOL_OWNER_UID)
        for problem in problems:
            print(_printable(f"merge-gate-steps: PROVIDER {problem}"), file=sys.stderr)
        for line in served if not problems else []:
            print(_printable(f"merge-gate-steps: provider from the mirror: {line}"))
        return 1 if problems else 0
    if args.check_tools:
        problems = check_tools(args.check_tools, TOOLS, TOOL_OWNER_UID)
        for problem in problems:
            print(f"merge-gate-steps: TOOL {problem}", file=sys.stderr)
        if not problems:
            print("merge-gate-steps: tools verified: " + ", ".join(f"{n} {p['version']}" for n, p in TOOLS.items()))
        return 1 if problems else 0
    try:
        steps = plan(args.root)
        if args.base_root:
            try:
                base_steps = plan(args.base_root)
            except PinError as error:
                # The base's list has no pin here: this parser dropped the old pin in the change of the list. Only
                # where the candidate's parser plans the base: a local run with MERGE_GATE_BASE and the test (an
                # integration plans both with main's parser, which pins its own list).
                raise PlanError(f"the base's {error}: this parser no longer pins the base's trigger list. Keep both "
                                f"pins of {error.workflow} in the change of the list (the base still has the old one) "
                                "and drop the old pin in a later change (the two-step rule of the engineering "
                                "orchestration guide)") from error
            removed, changed, moved, added = compare(base_steps, steps)
            for name in changed:
                print(f"merge-gate-steps: !!! CHANGED RUN STEP (same name, other body): {name}")
            for name in moved:
                print(f"merge-gate-steps: !!! MOVED RUN STEP (another order than main): {name}")
            for name in added:
                print(f"merge-gate-steps: !!! ADDED RUN STEP (the candidate runs it, main does not): {name}")
            for name in removed:
                print(f"merge-gate-steps: !!! REMOVED RUN STEP (main runs it, the candidate does not): {name}")
            if removed and not args.accept_removed:
                raise PlanError(f"{len(removed)} run step(s) removed; refused without --accept-removed-steps")
    except PlanError as error:
        print(f"merge-gate-steps: {error}", file=sys.stderr)
        return 2
    if args.emit:
        emit(steps, args.emit)
    else:
        for index, entry in enumerate(steps, 1):
            note = f"  ({entry['reason']})" if entry["action"] == "skip" else ""
            note += "  [concurrent]" if concurrency(entry) else ""
            print(f"{index:3d} {entry['action']:4s} {entry['workflow']}: {entry['name']}{note}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
