---
title: doku-netbox-sdk
description: ''
published: true
tags: []
editor: markdown
---

# doku-netbox-sdk

> **Source:** doku-automation/doku-netbox-sdk · commit [5a962fbab14b](https://git.doku-lab.net/doku-automation/doku-netbox-sdk/src/commit/5a962fbab14b844abb2a389a1d701196961012f7/README.md) · `README.md` · [on v0.8.0](https://git.doku-lab.net/doku-automation/doku-netbox-sdk/src/tag/v0.8.0/README.md)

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
  octets: `02:00:5E:…`. A text is redacted before it is cut, and a part of an address left at a cut (by this
  package, or where PyYAML shortens a quoted line with ` ... `) is shortened too. `doku_netbox.redact_text`
  (`doku_netbox.redact.redact`) does the same for a caller.
- The one output that holds hardware addresses by design is the snapshot `discover` writes: to `--output FILE`
  (mode `0600`), or to standard output when that is a pipe or a file. On a terminal it is refused unless
  `--stdout` is given.

## Install

**From a release (version 0.5.0 and later).** Every release of the repository carries the wheel and the sdist as
attachments, and its notes list their SHA-256. Install one file by its release URL, pinned by that hash, from a requirements file:

```sh
cat > requirements-doku.txt <<'EOF'
doku-netbox @ https://<forge>/<owner>/doku-netbox-sdk/releases/download/vX.Y.Z/doku_netbox-X.Y.Z-py3-none-any.whl \
    --hash=sha256:<the wheel's SHA-256 from the release notes>
EOF
.venv/bin/pip install --isolated --require-hashes --no-deps --only-binary :all: -r requirements-doku.txt
```

The release workflow prints these two lines (wheel and sdist) for the release it made. The dependency PyYAML comes from
PyPI, pinned by hash in its own requirements file (see below). Nothing here needs the package registry or a token.

**From the package registry: versions up to the last one published there (0.2.1).** From the Forgejo package registry of `doku-automation` only, pinned by the sha256 of its wheel and sdist (the values
the registry's simple page lists for the release). Never install it through a second (extra) index or next to
a public one: pip has no index priority, so a package of the same name on another index could win. CI runs this
block as written against the registry (`readme-install` in `.forgejo/workflows/ci.yml`):

<!-- install:begin -->
```sh
python3 -m venv .venv
cat > requirements-doku.txt <<'EOF'
--index-url https://git.doku-lab.net/api/packages/doku-automation/pypi/simple/
doku-netbox==0.2.1 \
    --hash=sha256:79ed59c2c024695ee393a3f26f2b1755dbbbb396d5cf64a9dd48a87126c27afd \
    --hash=sha256:09e9cbf51a74984dcf3b3318a34f075950b88d6de056b3ca8ad8943ca059f41c
EOF
.venv/bin/pip install --isolated --require-hashes --no-deps --only-binary :all: -r requirements-doku.txt
.venv/bin/python -c 'from importlib.metadata import version; print(version("doku-netbox"))'
```
<!-- install:end -->

Its one dependency, PyYAML (`>=6.0`), is not on that registry. Install it from PyPI in its own step, pinned by hash
as well, from a requirements file of its own (never the one that names the Forgejo index): generate it with
`echo 'PyYAML==<version>' | uv pip compile --generate-hashes - -o requirements-pypi.txt`, review it, then
`.venv/bin/pip install --isolated --require-hashes --only-binary :all: --no-deps -r requirements-pypi.txt`.

A private registry needs a `read:package` token. Keep it out of index URLs, command lines and shell history: pip
reads it from `~/.netrc` (mode 0600) with `machine git.doku-lab.net`, `login <user>`, `password <token>`.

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

## Quick start

Read-only, against a NetBox you can look at. Nothing is written to NetBox or to disk by these commands.

```sh
export DOKU_NETBOX_URL=https://netbox.example.org   # your NetBox; TLS is always verified
export DOKU_NETBOX_TOKEN=...                         # a token that may view objects (read-only is enough here)
cp examples/config.yaml netbox.yaml                  # then edit it: site, roles, tags, clusters are yours to name

doku-netbox plan --config netbox.yaml                # compares the configuration with NetBox, prints what would change
doku-netbox host resolve some-device                 # what NetBox holds for one device (identities as fingerprints)
```

How to read the output of `plan`: one line per operation, `create <object>` or `update <object>: field: old -> new`, then
a summary (`plan: N to create, M to update, nothing deleted`) and `review:` lines, which are things a person should look
at (a record the plan will not touch, a snapshot that is missing, a difference that is left as it is). Conflicts, if
any, are decisions only a person can take: they are listed and never written. A plan with no operations means NetBox
already matches the configuration. To change NetBox, save the plan with `--output plan.json`, read it, and apply that
file with `apply --plan plan.json --digest <the digest `plan` printed>` (see [Use](#use)).

## Configure

| Setting | Where |
|---------|-------|
| NetBox URL | `--url`, else `DOKU_NETBOX_URL`, else `netbox.url` in the configuration |
| NetBox token | `DOKU_NETBOX_TOKEN` only (v2 tokens `nbt_…` are sent as `Bearer`, v1 tokens as `Token`) |
| Configuration file | `--config FILE`, else `DOKU_NETBOX_CONFIG` |
| Extra CA bundle | `--ca-file`, else `netbox.ca_file` |

The configuration is a YAML file; [`examples/config.yaml`](https://git.doku-lab.net/doku-automation/doku-netbox-sdk/src/tag/v0.8.0/examples/config.yaml) documents every key. Nothing
about an installation is built in: the five tags (`iac`, `discovered`, `needs_review`, `container`, `gone`;
their slug, name and colour are yours), the custom fields, the site, the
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

# 3. Review the plan (its digest was printed in step 2), then apply exactly that plan.
doku-secrets run /netbox -- doku-netbox apply --plan plan.json --digest sha256:<the digest printed>
```

`doku-secrets run /netbox -- doku-netbox plan` works as is when the `/netbox` path of the store holds
`DOKU_NETBOX_TOKEN` (and, optionally, `DOKU_NETBOX_URL`).

### Commands

| Command | Does | Needs NetBox |
|---------|------|--------------|
| `plan [--machines FILE] [--tofu-output ROOT=FILE] [--observed SOURCE=FILE] [--output plan.json]` | prints the operations (`create …`, `update …: field: old -> new`), a summary and `review:` lines; writes the plan file | read |
| <code>apply &#45;&#45;plan FILE &#40;&#45;&#45;digest SHA256 &#124; &#45;&#45;unreviewed&#41; &#91;&#45;&#45;accept&#45;conflicts&#93;</code> | applies the plan file, prints `created`, `updated`, `exists`, `unchanged` per operation; a plan file that holds conflicts is refused (exit 4) unless `--accept-conflicts` | write (view, add, change) |
| <code>discover &#45;&#45;source NAME &#45;&#45;input FILE &#91;&#45;&#45;output FILE &#124; &#45;&#45;stdout&#93;</code> | turns a recording of the Proxmox API into a snapshot (offline); it holds the guests' hardware addresses, so it is not printed on a terminal without `--stdout` | no |
| <code>allocation&#45;check &#45;&#45;cluster NAME &#40;&#45;&#45;plan&#45;json FILE &#124; &#45;&#45;tofu&#45;plan FILE &#124; &#45;&#45;machines FILE&#41; &#91;&#45;&#45;optional&#93;</code> | are the VMIDs and addresses of a saved OpenTofu plan free in NetBox? `--plan-json` reads `tofu show -json` output as JSON from any path (`-`: standard input); exit 3 on a conflict; `--optional` passes with a message when NetBox or the token is unavailable | read |
| `next-free --role ROLE --cluster NAME` | JSON proposal of the next free VMID (from the role's `provisioning.vmid_range` context) and address (from the role's IP range); reserves nothing | read |
| `lease acquire --role ROLE --owner WHO --ttl 24h [--name SLOT]` | leases the first free slot of the role (see [Disposable leases](#disposable-leases)); one JSON object on standard output; exit 3 when no slot is free or another lease won | write (view, add, change) |
| `lease release SLOT [--lease-id ID]` | frees the slot; exit 3 when the lease id does not hold it; idempotent | write (view, change) |
| `lease list [--role ROLE]` | the slots and their state as JSON | read |
| `lease show SLOT [--lease-id ID]` | one slot and its holder as JSON (name, vmid, address, state, lease_id, owner, expires); with `--lease-id`, exit 3 unless that lease holds it | read |
| <code>host resolve NAME &#91;&#45;&#45;output FILE &#124; &#45;&#45;stdout&#93;</code> | what NetBox holds for a device: identity, type, role, site, platform, state, interfaces with hardware addresses, addresses, out-of-band address, installation profile, and what is missing; identities are shown as fingerprints, the full JSON only to a private file or `--stdout` | read |
| `host reconcile --observation FILE [--device NAME] [--output plan.json]` | plans what a `doku.hardware-observation/1` adds to its device (see [Host lifecycle](#host-lifecycle)); exit 3 when conflicts are found; apply the file with `apply` | read |
| `host fields [--output plan.json]` | plans the device fields NetBox lacks (`system_uuid`, `firmware_version`, `firmware_date`, `hardware_fingerprint`, `ssh_host_key`) and moves each system UUID still in `local_context_data.system_uuid` into its field (one update per device, the other keys kept); exit 3 when a device holds two different UUIDs; apply the file with `apply` | read |
| `host installed --result FILE [--output plan.json]` | plans what a `doku.installation-result/1` does to its device (see [Host lifecycle](#host-lifecycle)): when it passed, the `ssh_host_key` filled while empty and no state change (the device stays `staged`), `staged` -> `failed` when it did not; exit 3 when the result does not fit the device; apply the file with `apply` | read |
| `host classify NAME --observation FILE` | `new`, `same`, `replacement` or `repurposed` hardware for that device name | read |
| `host repurpose NAME --role SLUG --observation FILE [--output plan.json]` | plans a new name, a new role and the state `planned` for the offline (or inventory) device that holds the observed identity | read |
| `host reserve NAME --interface IF --address A/N [--oob-address A/N --oob-interface IF] [--no-primary] [--apply]` | shows the plan that reserves the addresses on the interface and sets the primary and out-of-band address; with `--apply` writes it and reads back; idempotent; exit 3 when refused | read; with `--apply` write (view, add, change) |
| `host state NAME --from STATE --to STATE [--apply]` | shows the move (see [Host lifecycle](#host-lifecycle) for the allowed ones), writes it with `--apply`; exit 3 when the device is not in `--from` | read; with `--apply` write (view, change) |
| <code>host intent NAME &#91;&#45;&#45;expect&#45;status STATE&#93; &#91;&#45;&#45;require KEY&#93; &#91;&#45;&#45;output FILE &#124; &#45;&#45;stdout&#93;</code> | reads the `doku.host-intent/1` back and lists what is missing; `--require` adds keys to gateway, DNS servers and domain; exit 3 when anything is | read |

Exit codes: 0 done, 1 NetBox or input error, 2 usage or configuration error, 3 allocation, lease or host conflict
(or an incomplete host intent), 4 apply refused (nothing written).

### After a failed apply

Exit 4 means the preflight refused the plan (NetBox changed since the plan, a stale plan or snapshot, another
NetBox): nothing was written. Make a new plan with `plan`.

Exit 1 can come after some writes (a NetBox error, a refused request, a cut connection; since 0.4.0 also an
interrupt). From 0.4.0 `apply` first prints what was written before the failure (`created`, `updated`, with the
path and id) and a summary, then the error. If the last request was a POST or PATCH whose answer was cut, it says
that this request may or may not have been applied. Then:

1. Look at that object in NetBox if the last request is named as uncertain.
2. Run `plan` again and read it with its `review:` lines: it lists only what is still to do, because applying is
   idempotent and a plan made after a partial apply holds what remains. Applying the same plan file again is
   also safe: what already holds the planned values is reported `exists` or `unchanged`.
3. `apply` the new plan. If the same error returns, fix its cause (the message names the request and the HTTP
   status) first; nothing is rolled back and nothing is ever deleted.

Before 0.4.0 a failed apply printed only the error; compare NetBox with the plan file or run `plan` again.

### Inputs

**Intended machines**, either a list (`--machines`):

```yaml
- {name: k8s-server-01, vmid: 310, node: pve1, address: 198.51.100.40, role: k8s-server, platform: debian-13, root: k8s}
```

or the saved output of a root, `tofu -chdir=<root> output -json ansible_inventory > k8s-inventory.json`
(`--tofu-output k8s=k8s-inventory.json`), read with that root's entry under `iac.roots` (Ansible group, role,
platform, default node). The tool never runs `tofu` itself.

**Proxmox recording** (`discover --input`): one JSON object mapping API paths to the `data` of their answer.
Only `/cluster/resources?type=vm` is required; a guest is *observed* (compared with NetBox) only when its
`…/config` is there too, which adds addresses, hardware addresses and disks; `/cluster/status` names the cluster
and says which nodes are online. For instance on a node, as a user with the `PVEAuditor` role:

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

### Observed, not observed, confirmed absent

A Proxmox node that is down, a timeout or a guest whose configuration cannot be read is not a deletion, an empty
inventory or a change. `discover` and `plan` tell three states apart:

| State | When | What the plan does |
|---|---|---|
| **observed** | the guest is listed, its configuration was read and Proxmox knows its state and size | compares it with NetBox as always |
| **not observed** | the guest is listed, but its node is offline or did not answer, its configuration could not be read, or Proxmox reports its state as `unknown` | nothing for it or what derives from it (record, ports, hardware addresses, disks, addresses, primary address, services, tags, status); no Git-versus-Proxmox line; NetBox keeps what it holds |
| **confirmed absent** | the listing was read and holds guests, the guest is not in it, and the node that held it answered (the rule below) | flags the record `gone` and `decommissioning`, and reports a Git machine as not found, as before |

The rules, exactly:

- A snapshot is **complete** when its listing holds at least one guest (templates are not guests), every node
  answered, and every listed guest is observed.
- A guest missing from the listing is **confirmed absent** when all of these hold, and is otherwise *not decided*
  (nothing is flagged, a review line says why):
  1. the listing holds at least one guest;
  2. the listing holds at least one of the guests NetBox records on the cluster, if NetBox records any. The records
     that count: those of the cluster (a cluster still to be created has none; a record without a cluster belongs
     to no cluster) with a VMID, except lease slots and records tagged `gone`;
  3. the node that held it answered. That node is the node of the snapshot whose device NetBox records as the
     guest's host; else, for the IaC source, the node Git names; else (no host, or a host that is no node of the
     snapshot: renamed, removed, or a wrong `device_names`) every node of the snapshot must have answered.
- While rule 2 fails for a source (its listing is *unaccounted for*), nothing is **recorded** from that listing
  either: a listed guest NetBox does not hold gets no record, from the discovered guests or from Git (a Git machine
  whose VMID is listed and that NetBox does not hold; a Git machine that is not listed is planned from Git as
  always). Nor is a listed discovered guest whose record carries the `gone` tag compared (a reused VMID): comparing
  it would drop the tag. A record created or revived from the listing would make the next listing look accounted
  for, so the protection holds on every run, not only the first. The review line names these guests. Other
  guests NetBox already holds are compared as always (a Git machine's record keeps a `gone` tag: Git never drops
  it).
- A record that already carries the `gone` tag is not named as "not decided": there is nothing left to decide.
- Each VMID is decided once per source, whether Git or NetBox asks first: a machine is never "not found" and "not
  decided" in the same plan.
- A lease slot is never flagged; a leased slot whose guest is confirmed absent is reported, a released one (no
  guest by design) is not mentioned.

**The listing depends on the discovery token.** Proxmox returns from `/cluster/resources` only the guests the
token holds `VM.Audit` on. The discovery token (or user) needs `VM.Audit` on `/vms` (the `PVEAuditor` role on
`/`, propagated, gives it, with `Sys.Audit` for the node details). A listing filtered down to nothing, or to guests
NetBox has never seen, decides and records nothing (rules 1 and 2), on every run. **A listing filtered only in
part cannot be detected**:
it looks exactly like guests removed from nodes that answered, and those guests are flagged (status and tag;
nothing is ever deleted). Keep the token's permission on `/vms`, not on single pools or guests.

**When the guests really are gone.** A cluster whose every recorded guest was removed (and perhaps replaced by
new ones) looks exactly like a filtered listing: the plan decides and records nothing, and its review lines say
so, on every run. The way out is a person's: tag the records `gone` in NetBox (the tag the plan itself sets, named
in the line; or delete them). Tagged records no longer count for rule 2, so the next plan records the listed
guests and flags the tagged records `decommissioning`; the plan after is empty. For an empty listing the same
tagging ends the "not decided" line.

**Cost of a node that does not answer.** After two calls in a row to a node (its status, its network, or a guest's
configuration) that could not reach it (a connection failure or a timeout: an `OSError`, which includes
`TimeoutError` and `urllib.error.URLError`, except `urllib.error.HTTPError`, which is an answer), its remaining guests are not asked and are recorded as not observed
(`configuration (not asked after 2 failed calls: connection or timeout)`); the node's review line says so. A node
that hangs costs at most two client timeouts, whatever the number of its guests. Any answer resets the count,
an error status included (a 403 on a node without `Sys.Audit`, a 500 on one guest, whether the client raises
urllib's `HTTPError` or wraps it in another type): such an error leaves that guest not observed and the node's
other guests are still asked. A client that wraps its timeouts in another exception
type disables the cut-off: its timeouts then each cost one call.

A listing item without a `vmid` or a `node`, or with a VMID that is not a number, fails `discover`: dropped, its
guest would look removed.

The plan prints one review line per node with guests it could not observe, and one per node that did not answer
and has no guest in the listing (it makes the discovery incomplete), for example:

```text
review: lab: Proxmox node pve-b is offline: 2 guest(s) not observed (370 dns-01, 998 tools); NetBox keeps what it holds for them, they are compared again once Proxmox describes them
review: lab: 1 guest(s) in NetBox or Git are not in the Proxmox listing, but the node that held them, pve-b, did not answer: not decided, not flagged 'Not on Proxmox' (998 tools); decided once the discovery is complete
```

Once the node answers again, its guests are compared as before (a change made meanwhile is written).

**In the snapshot.** Each node has `online` (from the cluster's status) and `answered` (whether anything asked of
it succeeded), each guest `observed` and `missing` (what could not be read, by kind of error only), and the
snapshot a `completeness` summary (`complete`, `guests_listed`, `nodes_answered`, `nodes_not_answered`,
`guests_observed`, `guests_not_observed`). An error or a timeout on one node or guest never stops the others from being read; only
a failure to read the cluster's resource list fails `discover`. A guest that is not observed keeps what the list
carried, with sizes `null` rather than `0`. `doku_netbox.observe.observation(snapshot)` gives the three states
to a library caller.

**In the plan file.** Each entry under `snapshots` has, besides `taken`, `age_hours` and `stale`: `complete`,
`guests_listed`, `nodes_answered`, `nodes_not_answered`, `guests_observed` and `guests_not_observed`. Nothing about observation is
written to NetBox (no custom field, no journal entry): availability is shown where it is acted on (the plan and its
review lines); a value in NetBox would be stale exactly while a node is down, and would be a write on every outage.

**Snapshots written before 0.3.0** have no `observed`, `answered` or `completeness`. They are read conservatively:
a guest whose state is `unknown` (with or without a name), or whose node is listed `online: false`, is not
observed; a node listed online answered; a node the snapshot does not list answered if one of its guests is
observed, otherwise nobody knows (and nothing is flagged gone on it).

**Snapshots written by 0.3.0, read by 0.2.x.** The keys are additions, but not every value means the same: a guest
that is not observed has `memory_mb`, `disk_mb` and `vcpus` `null` (0.2.1 wrote `0`), a state Proxmox did not give
is `unknown`, and a node known only through its guests has `online: null`. 0.2.1 would plan `-> None` for such a
guest where it planned `-> 0`; plan with the version that discovered.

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
[`examples/config.yaml`](https://git.doku-lab.net/doku-automation/doku-netbox-sdk/src/tag/v0.8.0/examples/config.yaml)): which role, cluster, tag and custom fields are used is the
configuration's, nothing is built in. `plan` creates the lease tag, the three custom fields and every slot's
address as `reserved`, once; afterwards only the lease commands change them.

```sh
doku-secrets run /netbox -- doku-netbox lease acquire --role disposable --owner alice --ttl 24h
# {"name": "scratch-01", "vmid": 901, "address": "192.0.2.241/24", "lease_id": "…", "owner": "alice", "expires": "2026-12-05T10:00:00Z"}
tofu -chdir=<root> show -json plan.tfplan > .local/plan.json
doku-secrets run /netbox -- doku-netbox allocation-check --cluster doku-lab --plan-json .local/plan.json
doku-secrets run /netbox -- doku-netbox lease show scratch-01 --lease-id …   # exit 3 unless still ours
doku-secrets run /netbox -- doku-netbox lease release scratch-01 --lease-id …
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

### Host lifecycle

For a physical host that is installed and then inventoried, from 0.5.0. NetBox is the record; nothing here talks to the
host, to DHCP or to DNS.

- **Device fields** (`plan.DEVICE_FIELDS`, declared by the plan that first writes them, or all at once by `host fields`): custom
  fields of `dcim.device`, filled only (written while empty; a different held value is a conflict, never written):
  `system_uuid` (text, a UUID), `firmware_version` and `firmware_date` (a date) from the observation's firmware (a newer firmware,
  by its date, is a review line instead of a conflict, and is not written over the held one), `hardware_fingerprint` (from the
  observation) and `ssh_host_key` (the SHA256 fingerprint of the ed25519 host key, from a passed installation result only, which
  also replaces another held key: a new installation has a new one).
  The **hardware fingerprint** is a hint for a person, never proof of identity: `system:` or `cards-parts:` (the identity form it
  was made from: the serial number and system UUID, or, for a machine without them, every wired card's permanent address and the
  component serials) and 12 hex digits of the SHA-256 of those normalized values; no time, port or disk name, IP address or health
  value is in it, and an incomplete read (a serial or UUID not read, a section missing, an anomaly other than a maker's `placeholder`)
  makes none (a review line says why).
- **Representation** (`hosts.REPRESENTATION`): NetBox has no native field for the system UUID, the installation profile or the
  installation parameters, so: the UUID is the device field `system_uuid` (filled by `reconcile`). During the move it is read
  from `local_context_data.system_uuid` too; when the two disagree, nothing is bound, moved or filled by it and `host resolve`
  refuses. It is written to the field only: the reconcile of the device or `host fields` moves it there in one update that clears
  that one key and keeps every other key of the local context. The profile is the key `install_profile` and the parameters the object
  `install` of the rendered configuration context. Gateway, DNS servers and domain are read from the existing `network`
  key, `install` overriding it (`install` also holds `ntp_servers`, `timezone`, `keyboard`, `cluster` (the *intended*
  cluster) and `secret_refs`). The out-of-band address is the native `oob_ip`; the state is the device `status`;
  the device `cluster` is the actual membership only.
- **Installed** (`installation.reconcile_installation`): reads a `doku.installation-result/1` (what the first boot of an installed
  Proxmox VE recorded and the verification found; the closed schema `schemas/installation-result-1.schema.json` is a byte-identical copy of the
  authoritative one, digest beside it). The reader validates against the schema first, refuses another major version, and applies the
  contract's consumer rules: every required check is listed, the status is `passed` exactly when every listed check is ok (a result that says
  otherwise contradicts itself and is refused), and a passed result has no null fact and lists a host key and a first-boot fact. The result is
  bound to the device by its NetBox id, asset tag and identity; anything that differs (asset tag, serial, system UUID, and for a passed result the hostname against the
  name, the management address, the management hardware address) is a conflict and nothing is planned; for a failed result a hostname that is not
  the device's is a review line, so that the failure can still be recorded. The management address and hardware address checks run for passed results only, and the hardware
  address may be on any interface of the device. A review line says when the device changed in NetBox after the result was verified, and when
  NetBox holds neither the serial number nor the system UUID (only the id and the asset tag tie the result to the device). When it fits, a passed result plans no
  state change (an installation does not declare equipment operational: post-installation configuration and the final validation come first, and
  the move to `active` stays an explicit `host state`); it writes the device field `ssh_host_key` from the result's one ed25519 host key:
  filled while empty, and another held key replaced (a system installed again has a new one), as an update line that says so. A failed result plans the move to `failed`, with a
  guard on the device so that a device that changed since is not moved.
- **Fill-only for single fields** (`hardware.fill_device`, `fill_primary_mac`, `fill_inventory_item`): the rule `reconcile_observation` applies, for a
  caller that holds a `Planner` and observed one field (a device's serial number and system UUID, a port's primary hardware address, the fields of
  a part) by its own means. Written while NetBox holds nothing; left alone when equal; a different held value is a `Conflict` in `planner.conflicts`
  (values as fingerprints or shortened) and never an operation. An empty, unreadable or placeholder observation plans nothing and clears nothing.
  `reconcile_observation` calls the same functions. `compute_plan`'s plan carries the planner's own `conflicts` list, like `operations` and
  `review`. `apply_plan` keeps its meaning: a plan with conflicts is refused with nothing written unless `accept_conflicts=True`, and then its
  operations are written and the conflicts stay open; a conflicting value is in no operation, so it reaches NetBox through neither path.
- **Resolve** (`hosts.resolve_host`): one read of the device and what hangs on it. Addresses and hardware addresses
  are looked up by `interface_id` and checked on what came back.
- **Reconcile** (`hardware.reconcile_observation`): reads a `doku.hardware-observation/1` (plain JSON, the collector's contract: the closed schema
  `schemas/hardware-observation-1.schema.json` is a byte-identical copy of the authoritative one, with its digest beside it;
  the observation is validated against it first and another major version is refused; only identity,
  CPU, memory modules, storage, network, BIOS and management are read, telemetry never) and plans. The observation binds
  to a device by its serial or system UUID (the UUID also in its byte-swapped form), never by a name or an address,
  and a placeholder (`Default string`, `System manufacturer`, zeros, a UUID that is none, all zeros, all F or a vendor
  default in either byte order) is no identity, in the observation or in NetBox (a placeholder held in NetBox is not
  written over, and the plan says so). For a planned device that holds no identity yet the caller names it (`device=`) and the plan says so; the
  device must be planned, staged or offline, and if the evidence contradicts the binding (another device type, a hardware
  address held elsewhere, or hardware addresses held on the device and none observed) nothing is planned. One-sided evidence (NetBox holds a serial, the observation only a UUID) proves
  nothing either way. A machine with neither a usable serial nor UUID (the maker left placeholders) is identified by **every
  permanent address of its wired cards and its component serials** (memory modules, fixed disks), never by one kind alone:
  a wired card is not wireless, sits on the PCI bus (a USB or virtual card has no `pci_slot`) and has a universally
  administered address; a component serial is no placeholder and has letters, digits, `.`, `_` and `-` only. A wired PCI
  card whose address is unknown, two cards with one address, or two components with one serial, refuse. A device matches
  when its ports hold every such address, its inventory at least one such serial, and it holds no hardware address that was
  not observed, unless every observed card and component is on it (then that address is a review line) (bound by
  `cards_and_components`; the plan's review line names the ports and the inventory items, no value). Refused, with the
  reason: an address or a serial held by another device, several devices holding the evidence, a device that holds a usable
  serial or UUID, a device holding addresses that were not observed, and without a device name a partial match. A named
  planned, staged or offline device that holds part of the evidence (or none) and nothing that contradicts it, no
  component serial the observation does not show among them, is bound by the argument: what it lacks is recorded then,
  and identifies it afterwards. The rule is not read when the machine has a
  usable serial or UUID. Every operation of such a plan carries the evidence as a guard (the devices holding each address
  and serial, and the device's serial and system UUID), so `apply` refuses it when NetBox changed meanwhile.
  A part whose serial another device's part holds (a module moved between hosts) is a conflict naming both, never a second
  record; nothing is changed on the other device.
  It fills what is empty (serial, the device fields, interfaces, hardware addresses, parts as inventory items).
  What differs is a `Conflict` (kind, object, field, held, observed) in `plan.conflicts`, printed and stored in the
  plan file, never written. A firmware version that changed is an *observed change*, planned and
  listed in the review lines, not a conflict. Parts are named as the sync already names them (`CPU`, `Memory N`, the
  disk's kernel name) and matched by serial number first, then by name; a port that exists without a hardware address under another
  name is reported instead of getting a twin. An observation only fills: what it does not show is not taken as
  missing; nothing is deleted, and no address or hardware address moves between devices. Replacement hardware is a new
  device that inherits nothing; `hosts.plan_repurpose` renames and re-roles the offline device that holds the identity
  (and plans it `planned`), found the same way as `reconcile` finds it.
- **Reserve** (`hosts.reserve_addresses`): the management address (and the out-of-band one) as a `reserved` record on the
  named interface, set as primary, then read back. The address is written with the prefix length of an existing
  prefix and lies in no recorded address range. A taken, duplicate, ownerless or differently masked address, an equal
  out-of-band address or another primary address is a conflict (`HostConflict`), never resolved and nothing is planned
  for it; after a race the exception says what this run had written. A NetBox reservation is not a DHCP lease and
  not a DNS record, and changes neither.
- **State** (`hosts.set_state`): `planned` -> `staged` -> `active`; `staged` -> `planned` or `failed`; `failed` ->
  `planned` or `staged`; `active` -> `offline` or `decommissioning`; `offline` -> `active`. Anything else is refused (an `offline` or
  `inventory` device goes back to `planned` only through `repurpose`). The device must be in the state the move starts
  from, otherwise it is a conflict. The move to `active` also moves the device's `reserved` addresses to `active`.
  **A device under the lifecycle** is marked `lifecycle: true` in the `devices` of the synchronization's configuration. The
  synchronization then never writes what the lifecycle commands own (`plan.LIFECYCLE_OWNED`, the one list): of the device
  its `status`, `serial`, `asset_tag`, `local_context_data` (the identity), `primary_ip4`, `primary_ip6` and `oob_ip`; of
  the addresses of its interfaces their `status`; every field of the parts (inventory items) recorded for it. A new such
  device starts `planned`. A difference between the configuration and NetBox in one of these fields is a review line, not
  a write; anything else that differs is planned or reviewed as before. (`status: null` alone still leaves only the
  status to the lifecycle.)
- **Host intent** (`hosts.host_intent`): `doku.host-intent/1`, NetBox's part of what an installation needs (the
  installation input of the generator in homelab-iac is built from it and from the observation), read back, with the
  list of what is missing (`.missing`): identity, platform, site, profile, the management interface with its primary
  hardware address and address, gateway (inside the subnet), DNS servers and domain, and the state `planned` or
  `staged`. Secrets are references `{"store": "phase", "path": "/hosts/NAME", "key": "ROOT_PASSWORD"}` under
  `install.secret_refs`; any other value is reported, not copied. The document has the sections `physical_host` (what
  NetBox holds about the machine) and `deployment_intent` (what is to be installed), and `provenance`; the closed schema
  `schemas/host-intent-1.schema.json` is authoritative in this package (the definitions `PhysicalHost`, `DeploymentIntent`
  and `SecretReference`), and what is emitted is validated against it. It holds the identity: write it to a file.

Everything is written through `apply_plan`, so it is idempotent and a partial apply is resumed without duplicates.
Identities (serial, UUID, WWN, asset tag, hardware fingerprint, SSH host key) are shown as `#` and eight hex digits (`redact.fingerprint`), hardware
addresses shortened, in every line for people. The plan file format is `doku-netbox-plan/3` (conflicts, and a `digest`); plan files of
`/2` and earlier must be made again.

**The plan reviewed is the plan applied.** Every plan file carries `digest`, the SHA-256 of its content. It is printed when
the plan is written (`plan`, `host reconcile|repurpose|reserve|state` with `--output`); a file that was edited afterwards,
or has no digest, does not read back. `apply --plan FILE --digest sha256:…` refuses any other plan than the one reviewed;
`apply_plan(expect_digest=)` and the host functions (`apply_host_plan`, `set_state`, `reserve_addresses`) do the same. `apply` needs
the digest or an explicit `--unreviewed`; `host reserve|state --apply` write a plan made in the same run, which nobody reviewed, and
say so (to review first, save the plan with `--output` and apply the file with its digest). `apply` never recomputes: it refuses the whole plan, writing nothing, when it
is older than its validity (`max_age_hours`, never raised by the file), when it was made for another NetBox, when a
snapshot it was made from is stale, when an object it updates no longer holds the values it was made from, or when an
object it creates exists with other values (`apply` of a plan whose objects exist unchanged writes nothing). The lease
commands build and apply their plan in one step and do not save it.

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

The public API is `doku_netbox` itself (`__all__` in `__init__`) and the names listed in `__all__` of these
submodules: `plan`, `observe`, `allocation`, `intended`, and `client.NetBox`. Anything else is internal and may change
in a minor release. A failed `apply_plan` raises its error with `.partial` (the `ApplyResult` so far).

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

## Versioning and supported versions

The package follows [Semantic Versioning](https://semver.org/). What counts as its public interface:

- the **command line**: command and option names, exit codes, and the JSON the commands print (`lease`, `host intent`,
  `host resolve`, `allocation-check`, `next-free`);
- the **plan file format** (`doku-netbox-plan/N`): a change to it is a breaking change and bumps the format; a plan file
  of another format is refused, never guessed;
- the **contracts** the package reads or writes (`doku.hardware-observation/N`, `doku.host-intent/N`, with their
  JSON Schemas under `src/doku_netbox/schemas/`): a change a consumer cannot read is a new major, and the reader refuses
  another major;
- the names the library exports in `__all__` (see [As a library](#as-a-library)).

Everything else (private names with a leading underscore, the wording of review lines and messages, the order of
output lines) can change in any release. A breaking change goes into the next major version; before 1.0, into the next minor one, and the
[CHANGELOG](/repositories/doku-netbox-sdk/changelog) says so under the version.

**Supported versions, said honestly:** the test suite runs offline, against an in-memory imitation of the NetBox REST API
(`tests/fakenetbox.py`) and against recordings of the Proxmox API (`tests/fixtures/`, a synthetic Proxmox VE 9 node
among them). It does not run against a real NetBox or a real Proxmox in CI, so **no release of either is certified
by the tests**; the package is tested against those imitations only. It speaks NetBox's REST API (v1 `Token` and v2
`nbt_` bearer tokens) and needs a NetBox that has hardware (MAC address) objects, so NetBox 4.2 or later is assumed (not verified here);
older releases have not been tried. Python 3.11 or later; PyYAML 6 or later is the one dependency.

## Scope

Features by version ([CHANGELOG.md](/repositories/doku-netbox-sdk/changelog)):

- 0.2.0: the leases of fixed slots and `allocation-check --plan-json`.
- 0.2.1: hardware addresses hidden in every message; `planner_factory` to extend a plan.
- 0.3.0: guests are told apart as observed, not observed and confirmed absent.
- 0.4.0: a failed or interrupted `apply` keeps what it wrote (`.partial`, printed by the CLI); `NetBoxError.method`,
  `.path` and `.status`; `__all__` in `plan`, `observe`, `allocation` and `intended`; `py.typed`; `netbox_url=` for
  `leases.acquire` and `release`; a configuration with an incomplete list entry is refused with exit 2.
- 0.6.0: the fill-only functions for single observed fields (`hardware.fill_device`, `fill_primary_mac`, `fill_inventory_item`), `Planner.conflicts`.
- 0.7.0: a machine without a usable system serial or UUID is identified by its wired cards and component serials (`bind_device`, `classify_hardware`, `reconcile`, `repurpose`).
- 0.8.0: device fields for the system UUID, the firmware, a hardware fingerprint and the SSH host key (`plan.DEVICE_FIELDS`), filled by `host reconcile` and `host installed`; `host fields` moves the system UUID out of the local context.
- 0.5.0: the host lifecycle (`host` commands, `hosts` and `hardware` modules, structured conflicts in the plan file, which is now format `doku-netbox-plan/3`, with a digest; `apply` refuses a plan file with conflicts unless `--accept-conflicts`).

The install block above pins the release published when this was written (0.2.1, with its hashes); a feature
listed here for a later version needs that release.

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
server (`tests/fakenetbox.py`) that answers DELETE with 405 and records every request. See [CONTRIBUTING.md](/repositories/doku-netbox-sdk/contributing)
for people and [AGENTS.md](/repositories/doku-netbox-sdk/agents) for coding agents.

Release: bump `__version__` in `src/doku_netbox/__init__.py` (the only place the version is written), add a
`CHANGELOG.md` entry, merge to `main`, then tag that commit `vX.Y.Z`; the release workflow tests, builds and checks
the files against the tag, then attaches them to the repository's release with their SHA-256 in its notes
([AGENTS.md](/repositories/doku-netbox-sdk/agents#work)); nothing is uploaded to the package registry. The install block above is for the last version published
there and stays as it is.

## Licence

MIT, see [LICENSE](https://git.doku-lab.net/doku-automation/doku-netbox-sdk/src/tag/v0.8.0/LICENSE).

## Documentation of this release

- [AGENTS.md](/repositories/doku-netbox-sdk/agents) (`AGENTS.md`)
- [Changelog](/repositories/doku-netbox-sdk/changelog) (`CHANGELOG.md`)
- [Contributing to doku-netbox](/repositories/doku-netbox-sdk/contributing) (`CONTRIBUTING.md`)
