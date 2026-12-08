---
title: doku-netbox-sdk
description: ''
published: true
tags: []
editor: markdown
---

# doku-netbox-sdk

> **Source:** doku-automation/doku-netbox-sdk · commit [9f332b17e268](https://git.doku-lab.net/doku-automation/doku-netbox-sdk/src/commit/9f332b17e26884ec4400ebae2d23bf175b356bf8/README.md) · `README.md` · [on v0.2.1](https://git.doku-lab.net/doku-automation/doku-netbox-sdk/src/tag/v0.2.1/README.md)

NetBox inventory, IPAM and reconciliation for DokuLab: plan-before-apply sync from Proxmox and declared
infrastructure, never deletes. Python package `doku-netbox` (import `doku_netbox`, console script `doku-netbox`).

It compares three kinds of data and keeps them apart:

| Data | Comes from | In NetBox |
|------|------------|-----------|
| **Intended**: VMs of the infrastructure code (name, VMID, host, address, role, platform); site, roles, platforms, clusters, prefixes, ranges, configuration contexts, device models, devices, ports, stated cables, services | a machines file or saved `tofu output`, and the YAML configuration | written; these fields are overwritten when they differ |
| **Observed**: state, size, disks, hardware addresses and host of every guest | a snapshot of the Proxmox API, recorded by the caller and passed in as data | sizing copied; unknown guests created once as *discovered*; missing guests **flagged**, never deleted |
| **NetBox**: rack positions, asset tags, comments, own tags, contacts, names of discovered guests | people, in the web interface | never overwritten |

Safety rules:

- `plan` reads only and writes a plan file; `apply` writes **only what a plan file says**, never anything else.
- Plans hold `create` and `update` operations only. The client has no delete method. Records whose guest
  vanished are tagged and set to *decommissioning*; deleting stays a person's decision.
- `apply` re-checks every field against NetBox before writing anything: if a person changed something since
  the plan, nothing is written. It refuses a plan for another NetBox, a plan older than
  `snapshot_max_age_hours`, and a plan made from a stale Proxmox snapshot.
- Applying is idempotent: applying the same plan twice writes nothing the second time; a new plan after an
  apply is empty.
- The NetBox token comes from `DOKU_NETBOX_TOKEN` only (no flag), is never printed, logged or written to the
  plan file. TLS is always verified; plain HTTP is accepted for a loopback address only.
- Serial numbers and hardware addresses are never printed. Hardware addresses are in the plan file, because
  `apply` needs them: plan files and snapshots are written with mode `0600`; do not commit them.
  Everywhere else (messages, exceptions, review lines as they are stored in `Plan.review`, the `label` and
  `display` of an operation, `repr` of operations and plans) a hardware address is shortened to its first three
  octets: `BC:24:11:…`. A text is redacted before it is cut, and a part of an address left at a cut (by this
  package, or where PyYAML shortens a quoted line with ` ... `) is shortened too. `doku_netbox.redact_text`
  (`doku_netbox.redact.redact`) does the same for a caller.
- The one output that holds hardware addresses by design is the snapshot `discover` writes: to `--output FILE`
  (mode `0600`), or to standard output when that is a pipe or a file. On a terminal it is refused unless
  `--stdout` is given.

## Install

From the Forgejo package registry of `doku-automation`. Use `--index-url` (not `--extra-index-url`) for the
package itself so that no other index can supply a package of the same name; its one dependency, PyYAML, comes
from PyPI:

```sh
python3 -m venv .venv
.venv/bin/pip install 'PyYAML>=6.0'
.venv/bin/pip install --no-deps \
  --index-url https://git.doku-lab.net/api/packages/doku-automation/pypi/simple \
  doku-netbox==0.2.0
```

A private registry needs credentials: `pip` reads them from `~/.netrc` or from the URL
(`https://<user>:<token>@git.doku-lab.net/...`, a token with `read:package`).

With uv, pin the package to the index in `pyproject.toml`:

```toml
[[tool.uv.index]]
name = "doku-automation"
url = "https://git.doku-lab.net/api/packages/doku-automation/pypi/simple"
explicit = true

[tool.uv.sources]
doku-netbox = { index = "doku-automation" }
```

Python 3.11 or later.

## Configure

| Setting | Where |
|---------|-------|
| NetBox URL | `--url`, else `DOKU_NETBOX_URL`, else `netbox.url` in the configuration |
| NetBox token | `DOKU_NETBOX_TOKEN` only (v2 tokens `nbt_…` are sent as `Bearer`, v1 tokens as `Token`) |
| Configuration file | `--config FILE`, else `DOKU_NETBOX_CONFIG` |
| Extra CA bundle | `--ca-file`, else `netbox.ca_file` |

The configuration is a YAML file; [`examples/config.yaml`](https://git.doku-lab.net/doku-automation/doku-netbox-sdk/src/tag/v0.2.1/examples/config.yaml) documents every key. Nothing
about an installation is built in: the five tags the tool writes (`iac`, `discovered`, `needs_review`,
`container`, `gone` are their purposes; slug, name and colour are yours), the custom fields, the site, the
Proxmox sources and their clusters, where the infrastructure code lives (`iac.description`,
`iac.defined_in_url`, `iac.roots`), and the whole intended inventory.

The token needs view, add and change on the objects the plan touches; it never needs delete.
`allocation-check` and `next-free` need view only.

## Use

The usual cycle, with the token from the secret store:

```sh
# 1. Record what Proxmox reports (read-only, on a node or with any read-only client), then normalise it.
doku-netbox discover --config netbox.yaml --source main --input proxmox-main.json --output observed-main.json

# 2. Plan: what would change, and what needs a person's decision. Writes nothing to NetBox.
doku-secrets run /netbox -- doku-netbox plan --config netbox.yaml \
  --tofu-output k8s=k8s-inventory.json --observed main=observed-main.json --output plan.json

# 3. Review the plan, then apply exactly that plan.
doku-secrets run /netbox -- doku-netbox apply --plan plan.json
```

`doku-secrets run /netbox -- doku-netbox plan` works as is when the `/netbox` path of the store holds
`DOKU_NETBOX_TOKEN` (and, optionally, `DOKU_NETBOX_URL`).

### Commands

| Command | Does | Needs NetBox |
|---------|------|--------------|
| `plan [--machines FILE] [--tofu-output ROOT=FILE] [--observed SOURCE=FILE] [--output plan.json]` | prints the operations (`create …`, `update …: field: old -> new`), a summary and `review:` lines; writes the plan file | read |
| `apply --plan FILE` | applies the plan file, prints `created`, `updated`, `exists`, `unchanged` per operation | write (view, add, change) |
| <code>discover &#45;&#45;source NAME &#45;&#45;input FILE &#91;&#45;&#45;output FILE &#124; &#45;&#45;stdout&#93;</code> | turns a recording of the Proxmox API into a snapshot (offline); it holds the guests' hardware addresses, so it is not printed on a terminal without `--stdout` | no |
| <code>allocation&#45;check &#45;&#45;cluster NAME &#40;&#45;&#45;plan&#45;json FILE &#124; &#45;&#45;tofu&#45;plan FILE &#124; &#45;&#45;machines FILE&#41; &#91;&#45;&#45;optional&#93;</code> | are the VMIDs and addresses of a saved OpenTofu plan free in NetBox? `--plan-json` reads `tofu show -json` output as JSON from any path (`-`: standard input); exit 3 on a conflict; `--optional` passes with a message when NetBox or the token is unavailable | read |
| `next-free --role ROLE --cluster NAME` | JSON proposal of the next free VMID (from the role's `provisioning.vmid_range` context) and address (from the role's IP range); reserves nothing | read |
| `lease acquire --role ROLE --owner WHO --ttl 24h [--name SLOT]` | leases the first free slot of the role (see [Disposable leases](#disposable-leases)); one JSON object on standard output; exit 3 when no slot is free or another lease won | write (view, add, change) |
| `lease release SLOT [--lease-id ID]` | frees the slot; exit 3 when the lease id does not hold it; idempotent | write (view, change) |
| `lease list [--role ROLE]` | the slots and their state as JSON | read |
| `lease show SLOT [--lease-id ID]` | one slot and its holder as JSON (name, vmid, address, state, lease_id, owner, expires); with `--lease-id`, exit 3 unless that lease holds it | read |

Exit codes: 0 done, 1 NetBox or input error, 2 usage or configuration error, 3 allocation or lease conflict,
4 apply refused (nothing written).

### Inputs

**Intended machines**, either a list (`--machines`):

```yaml
- {name: k8s-server-01, vmid: 310, node: pve1, address: 198.51.100.40, role: k8s-server, platform: debian-13, root: k8s}
```

or the saved output of a root, `tofu -chdir=<root> output -json ansible_inventory > k8s-inventory.json`
(`--tofu-output k8s=k8s-inventory.json`), read with that root's entry under `iac.roots` (Ansible group, role,
platform, default node). The tool never runs `tofu` itself.

**Proxmox recording** (`discover --input`): one JSON object mapping API paths to the `data` of their answer.
Only `/cluster/resources?type=vm` is required; per-guest `…/config` adds addresses, hardware addresses and
disks; `/cluster/status` names the cluster. For instance on a node, as a user with the `PVEAuditor` role:

```sh
{
  printf '{"/cluster/status": %s,\n' "$(pvesh get /cluster/status --output-format json)"
  printf '"/cluster/resources?type=vm": %s' "$(pvesh get /cluster/resources --type vm --output-format json)"
  pvesh get /cluster/resources --type vm --output-format json |
    jq -r '.[] | select((.template // 0) != 1) | "\(.node)/\(.type)/\(.vmid)"' |
    while read -r guest; do
      printf ',\n"/nodes/%s/config": %s' "$guest" "$(pvesh get "/nodes/$guest/config" --output-format json)"
    done
  printf '}\n'
} > proxmox-main.json
```

**Allocation check** after a root's plan is saved:

```sh
tofu -chdir=<root> show -json plan.tfplan > plan.json
doku-secrets run /netbox -- doku-netbox allocation-check --cluster main-cluster --tofu-plan plan.json --optional
```

What `allocation-check` and `next-free` guarantee, and what they do not:

- **They see only NetBox.** A VMID or an address is free *in NetBox*. A Proxmox guest that was never discovered
  into NetBox can still hold the VMID, and a device using an address that NetBox does not record can still
  hold the address. Proxmox refuses a duplicate VMID when the VM is created; **nothing refuses a duplicate IP
  address**, so keep discovery current before allocating.
- **Nothing is reserved.** Two plans checked, or two proposals made, before either machine is recorded in
  NetBox can both pass and choose the same VMID or address. Serialise provisioning, or take a slot with
  `lease acquire` first (below): the leased slot's record and address then belong to the slot's name.
- Addresses are compared by host whatever the mask: `192.0.2.40/24` and `192.0.2.40/32` are the same address.
- `next-free` walks every IP range of the role in address order and proposes the first free address; it never
  proposes an address outside the role's ranges. VMIDs come from the role's `vmid_range` and the VMIDs NetBox
  records on the cluster.

### Disposable leases

A *slot* is a fixed name, VMID and address, configured under `leases.pools` (see
[`examples/config.yaml`](https://git.doku-lab.net/doku-automation/doku-netbox-sdk/src/tag/v0.2.1/examples/config.yaml)): which role, cluster, tag and custom fields are used is the
configuration's, nothing is built in. `plan` creates the lease tag, the three custom fields and every slot's
address as `reserved`, once; afterwards only the lease commands change them.

```sh
doku-secrets run /netbox -- doku-netbox lease acquire --role disposable --owner alice --ttl 24h
# {"name": "lab-disp-01", "vmid": 901, "address": "192.168.0.241/24", "lease_id": "…", "owner": "alice", "expires": "2026-12-05T10:00:00Z"}
tofu -chdir=<root> show -json plan.tfplan > .local/plan.json
doku-secrets run /netbox -- doku-netbox allocation-check --cluster doku-lab --plan-json .local/plan.json
doku-secrets run /netbox -- doku-netbox lease show lab-disp-01 --lease-id …   # exit 3 unless still ours
doku-secrets run /netbox -- doku-netbox lease release lab-disp-01 --lease-id …
doku-secrets run /netbox -- doku-netbox lease list
```

- **acquire** takes the first slot whose address is `reserved` and has no lease (or `--name`): the address
  becomes `active` with the lease id and is assigned to the slot's VM record (interface `net0`, created when
  missing), and the record becomes `active` with the lease tag, the lease id (a UUID4), the owner and the expiry
  (ISO 8601, UTC). `--ttl` takes `30m`, `24h`, `7d`, no more than `leases.max_ttl`.
- **release** sets the record `offline`, clears its lease fields, clears the address's lease id and puts it back
  to `reserved`, unassigned. **Nothing is deleted**: the record stays, and `plan` does not report a released
  slot (tagged, no lease id) as missing or gone. With `--lease-id`, only the lease that holds the slot can
  release it (exit 3 otherwise, also for a slot in use without any lease id); releasing a free slot writes
  nothing. It refuses before writing anything when the address is assigned to an interface outside the slot's
  record (exit 3), or when the record exists but the address does not (exit 1).
- **show** prints one slot and its holder; with `--lease-id` it exits 3 unless that lease holds the slot.
- **list** shows each slot as `free`, `leased`, `expired` (the expiry passed; nothing releases it
  automatically), `inconsistent` (record and address disagree; release it) or `missing` (the address is not in
  NetBox: apply the reconciliation plan).
- Every write goes through a plan applied by `apply_plan`, as `apply` does: the same path allowlist, a
  read-only preflight that refuses when NetBox changed since the slot was read, creates and updates only.
  Missing custom fields and the tag are created by the same plan. The token needs view, add and change on
  virtual machines, VM interfaces, IP addresses, tags and custom fields; never delete.

What a lease guarantees, and what it does not. **NetBox has no transactions and no conditional writes**, so a
lease is optimistic:

- An acquire decides on one read of the slot and builds its plan from that same read: every update records the
  free values it saw as its `before`. `apply_plan` compares each object with them just before changing it and
  stops if anything changed; after writing, the acquire reads the record and the address once more and fails
  with exit 3 unless both carry its own lease id. On the first use of a slot, NetBox's unique name per cluster
  refuses the second record, and that acquire exits 3 too.
- **The re-read detects a lost race; it does not prevent one.** An acquire that is between its check and its
  write when another one finishes can still overwrite the winner's record or address *after* the winner's
  confirming read: the winner has exited 0 and its lease no longer holds. When the writes interleave closely,
  both can also lose (both exit 3) and the slot is `inconsistent` until it is released. A losing acquire never
  writes after it has lost, so it never undoes someone else's lease.
- So the caller must **serialise acquires** (the orchestrator holds a lock around the workflow) and **confirm
  ownership with `lease show NAME --lease-id ID` right before using the slot** (and before destroying it).
- **Lease ids are not secrets or capabilities**: anyone who can read NetBox sees them (`lease list` prints
  them). They protect against a stale release by the holder of an earlier lease, not against a person with
  write access to NetBox.
- **`allocation-check` is not a lease guard.** It compares names only: a plan whose VM is named like the slot
  passes whoever holds the lease. Check the lease with `lease show`, the plan with `allocation-check`.
- A lease is a record in NetBox, not a lock on Proxmox or on the network.

### As a library

```python
from doku_netbox import Config, NetBox, Plan, apply_plan, compute_plan
from doku_netbox.intended import machines_from_list

config = Config.load("netbox.yaml")
api = NetBox.from_environment(config.netbox_url)  # token from DOKU_NETBOX_TOKEN
plan = compute_plan(config, machines_from_list([...]), {}, api, netbox_url=api.url)
print("\n".join(plan.lines()), plan.summary(), *plan.review, sep="\n")
result = apply_plan(Plan.from_json(plan.to_json()), api, netbox_url=api.url)
```

### Extending the plan

A caller that knows more than the configuration (hardware facts, cables a host hears over LLDP) adds its own
operations to the same plan. `compute_plan(..., planner_factory=...)` builds the planner from the caller's
factory (called once with `api`; it returns a `Planner` or a subclass); the caller keeps it and plans with it
after `compute_plan` returns. The plan's `operations` and `review` are the planner's own lists, so whatever the
caller plans lands in the plan, after the package's operations, and is applied with them.

The planner's state is shared, so the caller's operations see what the package planned in the same run:

- `cache`: every object asked for, under `Planner.key(path, query)`. Asked for again, it is not planned twice
  and the fields of the first request stand: a second spelling of a manufacturer of the same slug does not
  rename it. A planned object is a `Ref`, an object NetBox has is its record.
- `claims`: addresses already given to an owner; `address()` reports a second owner instead of planning it.
- `cabled`: ports a planned cable uses (by `value_key` of the port); `cable()` reports a second cable on a port.
- `pending_fields`: custom fields the plan creates; `find()` finds nothing by them yet (NetBox would ignore the
  filter).

```python
from doku_netbox import Plan, Planner, apply_plan, compute_plan
from doku_netbox.plan import ref


class Heard(Planner):
    """Plans the cables the configuration states after the ones a host heard."""

    def __init__(self, api):
        super().__init__(api)
        self.stated = []

    def cable(self, label, a, b, fields):
        self.stated.append((label, a, b, fields))  # held back while compute_plan runs

    def finish(self, heard):
        for label, a, b, fields in heard + self.stated:  # a port keeps the first cable; the other is a review line
            super().cable(label, a, b, fields)


kept = []
plan = compute_plan(config, machines, snapshots, api, netbox_url=api.url, planner_factory=lambda api: kept.append(Heard(api)) or kept[-1])
(r,) = kept
site = r.cache[Planner.key("dcim/sites", {"slug": "example-lab"})]
host = r.cache[Planner.key("dcim/devices", {"name": "pve-a", "site_id": ref(site)})]
nic0 = r.cache[Planner.key("dcim/interfaces", {"device_id": ref(host), "name": "nic0"})]
port2 = ...  # the switch port, found the same way
r.finish([("cable pve-a nic0 - switch 2", nic0, port2, {"description": "LLDP"})])
r.ensure("manufacturer ACME", "dcim/manufacturers", {"slug": "acme"}, {"name": "ACME", "slug": "acme"})
# -> the package's request for slug acme stands (its name, not "ACME"); nothing more is planned
r.ensure("device pve-a CPU", "dcim/inventory-items", {"device_id": ref(host), "name": "CPU"}, {"device": ref(host), "name": "CPU"})

result = apply_plan(Plan.from_json(plan.to_json()), api, netbox_url=api.url, extra_paths={"dcim/inventory-items"})
```

`apply_plan` (and `check_plan`) accept the API paths the package writes (`doku_netbox.plan.WRITABLE_PATHS`) and
the caller's `extra_paths` for that one call; an operation on any other path refuses the whole plan before
anything is written. `extra_paths` are list paths such as `dcim/inventory-items` (no leading or trailing `/`).

A subclass that overrides `Planner.key` changes the cache key `ensure` uses (since 0.2.1 `ensure` calls
`self.key`); keep it consistent with `value_key`, or leave it alone.

## Scope

0.2.0 adds the leases of fixed slots and `allocation-check --plan-json`; 0.2.1 hides hardware addresses in every
message and adds `planner_factory` to extend a plan ([CHANGELOG.md](/repositories/doku-netbox-sdk/changelog)).

### 0.1.0

Ported from homelab-iac `scripts/netbox-sync.py`, `windmill/f/netbox/next_free.py`: the reconciliation of the
schema (tags, custom fields, site, roles, platforms, clusters, IPAM roles, prefixes, ranges, configuration
contexts), device models with interface templates, racks (placement filled only while empty), devices with
their ports, addresses and services, stated cables, the VMs of the infrastructure code, other-cluster VMs,
extra addresses, discovered guests (created once, flagged when missing), reporting of retired records, Proxmox
discovery (as data), the allocation check of a saved plan, and the next-free proposal.

Not included: host hardware facts and LLDP cables (`discover-hardware`), Tailscale tunnels
(`discover-tailscale`), Wi-Fi networks and the private overlay file, `prune`, `identities`, `icons`, `export`
and `document`. See [CHANGELOG.md](/repositories/doku-netbox-sdk/changelog).

## Develop

```sh
python3 -m venv .venv && .venv/bin/pip install -e '.[test]'
.venv/bin/ruff check . && .venv/bin/ruff format --check . && .venv/bin/pytest -q && .venv/bin/python -m build
```

The tests run offline: recorded Proxmox and OpenTofu fixtures under `tests/fixtures/` and a fake NetBox HTTP
server (`tests/fakenetbox.py`) that answers DELETE with 405 and records every request. See [AGENTS.md](/repositories/doku-netbox-sdk/agents).

## Licence

MIT, see [LICENSE](https://git.doku-lab.net/doku-automation/doku-netbox-sdk/src/tag/v0.2.1/LICENSE).

## Documentation of this release

- [AGENTS.md](/repositories/doku-netbox-sdk/agents) (`AGENTS.md`)
- [Changelog](/repositories/doku-netbox-sdk/changelog) (`CHANGELOG.md`)
