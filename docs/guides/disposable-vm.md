---
title: Disposable VM
description: How make disposable-vm-up|down|list|check claim a NetBox slot, plan and guard one VM, apply, configure and verify it, and remove it again; exit codes, state, guards and recovery.
published: true
tags:
- guide
- current
- disposable-vm
- opentofu
- ansible
- netbox
editor: markdown
date: '2026-12-31T00:00:00.000Z'
dateCreated: '2026-12-04T00:00:00.000Z'
---

# Disposable VM

> **ID:** GUIDE-disposable-vm · **Type:** guide · **Status:** current · **Updated:** 2026-12-31 · **Source:** Homelab/homelab-iac · commit [14e3b293b491](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/14e3b293b4913796035dfe1cdb8f075b0d3a8e49/docs/guides/disposable-vm.md) · `docs/guides/disposable-vm.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/guides/disposable-vm.md)
>
> **Related:** [TASK-058 — First operational workflow: provision a disposable Linux VM from one CLI](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-058-first-operational-workflow-provision-a-disposable-linux-vm-f.md) · [TASK-061 — doku-netbox v0.2.0: disposable leases and plan-file allocation checks](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-061-doku-netbox-v0-2-0-disposable-leases-and-plan-file-allocatio.md) · [ADR-005: Windmill over a versioned service catalog](/docs/decisions/adr-005-windmill-service-catalog) · [ADR-008: Workstation bootstrap, validation-only CI](/docs/decisions/adr-008-workstation-bootstrap-ct301-validation-only) · [ADR-016: NetBox is the inventory and IPAM source of truth, populated from Git and read-only discovery](/docs/decisions/adr-016-netbox-is-the-inventory-and-ipam-source-of-truth-populated-f) · [ADR-021: autonomous engineering program, standing authorization and repository organizations](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv) · [Proxmox installation media on the shared storage `media`](/docs/guides/proxmox-installation-media)

The first operational workflow of the program (TASK-058): a person or an agent at the operator workstation gets
a Debian 13 VM on `pve-lab` that is configured, monitored and verified, in one command, and removes it with
another. Nothing about it is permanent: four fixed slots, a lease in NetBox, a state per lease on the workstation.

## Commands

```sh
make disposable-vm-up   DISPOSABLE_VM_APPROVED=yes DISPOSABLE_OWNER=<who> [DISPOSABLE_SIZE=small|medium] [DISPOSABLE_TTL=24h, at most 7d] [DISPOSABLE_KEEP_ON_FAILURE=yes]
make disposable-vm-down DISPOSABLE_VM_APPROVED=yes DISPOSABLE_NAME=lab-disp-0N [DISPOSABLE_OWNER=<who>]
make disposable-vm-list                      # leases in NetBox, lease directories here, and what does not match
make disposable-vm-check                     # offline: tests/disposable-vm.py and the playbook syntax check
```

`up`, `down` and `list` wrap `scripts/disposable-vm.py` in `doku-secrets run` (`/pve-management /netbox` for up and
down, `/netbox` for list, which never reads Proxmox): the Proxmox token and the NetBox token exist only in that
process's environment. OpenTofu gets `PROXMOX_VE_API_TOKEN` and no other secret. doku-netbox gets the NetBox write
token, stored as `NETBOX_SYNC_TOKEN` under `/netbox`, as `DOKU_NETBOX_TOKEN` (the only name it reads; the store has
no such entry and needs none), together with `DOKU_NETBOX_CONFIG=services/netbox/doku-netbox.yaml` and
`DOKU_NETBOX_URL=https://netbox.doku-lab.net`, and no other secret. ssh, ssh-keygen, Ansible and the host-key script
get no secret. Every child's environment is built from an allowlist, not filtered: the session (`PATH`, `HOME`,
`LANG`/`LC_*`, `TERM`, `TMPDIR`, `SSH_AUTH_SOCK`, `USER`, `XDG_*`, `SSL_CERT_FILE`/`SSL_CERT_DIR`) plus what that
child needs, so nothing else `/netbox` or `/pve-management` holds (NetBox's secret key and token pepper, its
administrator password) reaches any child. Secrets are never on a command line, in a file or in the output; the script never calls `scripts/secrets.py`. The Make targets hand the owner, name,
size and TTL to the shell only as quoted environment variables, checked whole before use. The result
is one JSON document on stdout (name, vmid, node, address, lease, owner, expires, plan SHA256, checks, status,
exit code); the log goes to stderr.

| Exit code | Meaning |
|---|---|
| 0 | done and verified |
| 1 | a tool or API failed or answered something unreadable (OpenTofu, Ansible, doku-netbox, Proxmox) |
| 2 | refused by a guard: input, preflight, plan policy, ownership, a lease that does not match its slot |
| 3 | conflict: the lock is held, no slot after three attempts, the lease is no longer ours, the slot's VMID or a volume of it exists, an unarchived lease directory |
| 4 | verification failed (after up or after down) |

Every failure, including an API error or malformed tool output, still ends with the JSON result. When `up` fails
after the lease, it tears down what it created (guarded destroy if anything was applied, then the lease release)
and reports the outcome under `teardown`; `DISPOSABLE_KEEP_ON_FAILURE=yes` keeps the VM, the lease and the directory
for inspection, to be removed later with `disposable-vm-down`. A lease that fails validation (wrong slot, VMID,
address or id) is never released or used for a path: `teardown` says `lease left for manual release` with its name.

## Slots and sizes

The slots are the lease pool `disposable` of `services/netbox/doku-netbox.yaml`, generated from the `leases` section
of `services/netbox/inventory.yaml` by `scripts/netbox-sync.py doku-config` (inventory.yaml stays the one source;
`tests/netbox.py` fails while the file is out of date). The same file sets `max_ttl: 7d`, which the script enforces
before it takes a lease. `tests/disposable-vm.py` checks that the pool, the script's slot table and the validations
of the OpenTofu root accept exactly the same four slots. The reconciliation (`make netbox-plan`) creates the lease tag
and its three custom fields once and leaves a released slot's VM record alone.

| Slot | VMID | Address |
|---|---|---|
| lab-disp-01 | 901 | 192.168.0.241 |
| lab-disp-02 | 902 | 192.168.0.242 |
| lab-disp-03 | 903 | 192.168.0.243 |
| lab-disp-04 | 904 | 192.168.0.244 |

`pve-lab` only; `small` is 1 core, 1 GiB, 8 GB, `medium` 2 cores, 2 GiB, 16 GB. `up --machine live-discovery`
(medium only) gives the shape of the live-stick validation run (#1107 step 3, `make proxmox-install-live-discovery`:
[the route](/docs/guides/proxmox-ve-automated-installation#the-live-stick-route-proven-on-a-vm)): UEFI, an 8 GB and a 1 GB extra
disk; `up --machine installer` (medium only) that of the installation run (#1107 step 3, `make
proxmox-install-validate-install`): UEFI, 4 GiB, a 32 GB installation target and a 4 GB disk that must survive; `up --machine single-stick` (medium
only) that of the single-stick run (#1236, `make proxmox-install-validate-single-stick`): the installer's disks with
6 GiB, for the installer image held in memory; `up --machine storage-protection` (medium only) that of the
storage-protection cases (#1236 increment 2): UEFI, 6 GiB, two 32 GB targets on scsi1 and scsi2 (a ZFS mirror) and two
4 GB disks on scsi3 and scsi4 that must survive. The
plan policy refuses any other shape (firmware, EFI disk, disks, memory) for such a lease, and the standard machine is
unchanged. The VM gets the operator's public key
(`--ssh-public-key-file`, default `~/.ssh/id_ed25519.pub`): Ed25519 only, any other key is refused (exit 2) before
a lease is taken. The image is the Debian 13 cloud
image already on the shared installation media storage, `media:import` (the newest
`…debian-13-genericcloud-amd64….qcow2`, or `DISPOSABLE_IMAGE_ID`; it is put there by `make pve-media-apply`, see the
[installation media guide](/docs/guides/proxmox-installation-media)); nothing is downloaded. When `media` is not active and
shared on `pve-lab`, `up` stops with exit 2: a copy in `local:import` is never used instead. No DNS name in v1: use the address.

## What `up` does

1. Takes `.local/disposable/.lock` (flock; another run waits up to five minutes, then exit 3).
2. Preflight, read-only through the Proxmox API: `pve-lab` online, enough free memory (VM plus 1 GiB), the thin pool
   `local-lvm` with the machine's disks in full free plus 8 GiB for the guests beside it (`DISK_HEADROOM`), the `media`
   storage active and shared with the `import` content type, the image present, at least one slot VMID free.
3. `doku-netbox lease acquire --role disposable --owner … --ttl …`: the slot's address becomes `active`, its VM
   record `active` with the lease fields. Exit 3 (slot taken meanwhile) is retried twice; any other failure is not.
   The lease must match the slot table above; its VMID must not exist and no `vm-<id>-*` volume of it may be left
   on `pve-lab` (a destroy would remove an orphan).
4. Creates `.local/disposable/<name>/` (0700) with `lease.json` and `disposable.tfvars.json` (0600), takes the slot's
   own lock and only then lets go of the claim lock: no other run reaches the slot in between.
5. `tofu init` with `TF_DATA_DIR` and `-backend-config=path=` in that directory, `tofu plan -out up.tfplan`.
6. Records the plan's SHA256, then the **policy guard** on `tofu show -json`: exactly one managed resource, a
   `proxmox_virtual_environment_vm` with action `create`, node `pve-lab`, the lease's VMID, name and address, tag
   `disposable`, the lease id in the description; anything else (update, replace, a second VM, another resource,
   a data source that writes) is exit 2. Then `doku-netbox allocation-check --cluster doku-lab --plan-json`.
7. Confirms the lease with `doku-netbox lease show <name>`: state `leased` and our lease id, or exit 3 and nothing
   applied. A failing `lease show` stops the run (exit 3 for its conflict, otherwise 1); there is no fallback. Re-checks the SHA256 and applies exactly
   that plan file.
8. Pins the host key (`scripts/pin-guest-hostkey.sh`: network key and on-disk key must agree), writes the root's
   `ansible_inventory` output and runs `configure-disposable-vm.yml` (`doku.infra.headless_baseline`, `alloy_agent` with
   `alloy_agent_external_labels: {lifecycle: disposable}`, key-only SSH) with strict host key checking.
9. Verifies: VM running and the guest agent reporting the address; SSH with the pinned key (hostname, `cloud-init
   status` done, `qemu-guest-agent`, `systemd-timesyncd`, `alloy`, `ssh` active); `node_load1{instance="<name>"}`
   in VictoriaMetrics within three minutes; the lease active in NetBox.

## What `down` does

1. Ownership guards, all of which must hold, or exit 2 before anything is planned: the name is one of the four
   slots; `.local/disposable/<name>/lease.json` exists and matches the slot table (and `DISPOSABLE_OWNER`, if given);
   the live VM is on `pve-lab`, has the slot's name and VMID (901–904), the `disposable` tag and the lease id in its
   description. A VM that is absent while the state still holds it is refused too (resolve by hand).
2. `tofu plan -destroy -out down.tfplan`, guarded to exactly one `delete` of that VM (judged by its values before
   the destroy), the lease confirmed in NetBox: our lease id in state `leased` or `expired` (ownership is the lease
   id, expiry only marks the slot for reclaim; up's apply needs `leased`). Any other answer is exit 3 and a VM whose
   lease NetBox no longer holds is resolved by hand. SHA256 recorded and re-checked, applied.
3. `ssh-keygen -R <address>` (a failure is a failed check), `doku-netbox lease release <name> --lease-id <id>` (record offline, address reserved,
   nothing deleted in NetBox).
4. Verifies: state empty, VMID absent, no `vm-<id>-*` volume on any image storage of `pve-lab`, no lease on the
   slot in NetBox, and no `node_load1` sample of the VM in the last scrape interval two intervals after the destroy.
5. Moves the lease directory to `.local/disposable/archive/<name>-<timestamp>/`.

Destroying the workflow's own VM once these guards pass is routine under ADR-021 (disposable sandbox resources).
It never touches a VM the guards do not identify as its own.

## State and recovery

- Everything local lives in `.local/disposable/` (git-ignored): one directory per active lease with its state,
  plan files, plan JSON, SHA256 files and inventory, plus `archive/`. The workstation is the only place that runs
  the workflow in v1 (ADR-008); running it from `deploy-runner-01` is an operator decision for later.
- A run that died midway: `make disposable-vm-list` shows the NetBox lease and the local directory; `disposable-vm-down`
  removes the VM and releases the lease. If the VM never got created, `down` releases the lease and archives the
  directory without a destroy.
- A lease directory whose lease NetBox no longer holds makes `up` of that slot exit 3; archive it by hand after
  checking that no VM 90N exists.
- Monitoring: the series carry `lifecycle="disposable"`, so `HostSilent` does not fire once the VM is gone.

## Lifecycle conventions

What holds for every disposable VM, and where each piece is recorded (#816). Read from the code and configuration
named; the live state (which slots are leased, free memory on `pve-lab`) was not read for this guide.

| Item | Convention | Where it is set or recorded |
|---|---|---|
| Naming | `lab-disp-01`..`04`, VMID 901–904, address .241–.244, one fixed triple per slot; no other name, no DNS name | the lease pool (`services/netbox/inventory.yaml` `leases`), the script's slot table and the root's validations; `tests/disposable-vm.py` holds them equal |
| Sizes | `small` 1 core, 1 GiB, 8 GB; `medium` 2 cores, 2 GiB, 16 GB; nothing larger | `SIZES` in the script, `local.sizes` in the root |
| Capacity | at most four at once (the slots), at most 8 GiB together; `up` refuses a start that would leave `pve-lab` less than 1 GiB free (`MEMORY_HEADROOM`). `pve-lab` (28 GiB usable) also carries declared permanent guests (the kiosk, `pg-03`): leave them their memory | preflight of `up`; the [cluster inventory](/docs/investigations/new-proxmox-cluster-inventory) |
| Timestamps | the expiry: NetBox custom field `lease_expires` (UTC) and `expires` in `lease.json`; claim and release: NetBox's change log of the VM record; removal: the archive directory's name (`archive/<name>-<timestamp>`) | doku-netbox `lease acquire` / `release`; `down` step 5 |
| Owner string | `<who>-<work package>-<purpose>`, e.g. `lead-788-nfs-stall`: who runs it, the work package that needs it, a word for why. Letters, digits and `._@-`, at most 64 characters, no personal data (the string is stored in NetBox) | `DISPOSABLE_OWNER`, checked by `OWNER_RE`; NetBox `lease_owner` |
| Lifetime | `DISPOSABLE_TTL`, default 24h, at most 7d; an expired lease is not removed by anything, it raises an alert (below) | `max_ttl` of the lease pool |
| Cleanup | only `make disposable-vm-down` by the lead, with its ownership guards; never an automatic destroy | [What `down` does](#what-down-does) |
| Orphans | a guest on a slot's VMID without a lease: alert `DisposableGuestWithoutLease`; a lease directory without its lease, or a lease without a directory: `make disposable-vm-list` (`orphans`) | [Expiry and orphans](#expiry-and-orphans) |
| Inventory | each slot's NetBox VM record (role `disposable`, tag `disposable`, the three lease fields), active while leased, offline after | doku-netbox; the inventory job observes the guest |
| Monitoring | Alloy with `lifecycle="disposable"` on every series; `HostSilent` leaves them out | `configure-disposable-vm.yml` |
| Patching | class `disposable-vms`, mechanism `rebuild`: never patched in place, a newer image date in the root instead | `services/os-patching/inventory.yaml` |
| Homepage card | none: no routed name and no service directory, so `tests/service-integration.py` asks for none; an internal engineering mechanism gets a card only with the operator's approval (2026-12-09) | AGENTS.md, service integration contract |

### Isolation: what there is and what there is not

- **Network: none beyond the production LAN.** The VM's only interface is on `vmbr0` of `pve-lab`, the same LAN as
  every service (192.168.0.0/24); no VLAN, no Proxmox firewall rule in the root. A disposable VM reaches what any
  host on the LAN reaches, and is reached the same way. **Gap**: a test that floods, scans or answers on the LAN
  (DHCP, DNS, ARP) affects production; such a test needs a separate network, which does not exist (a new network is
  a decision of its own).
- **Storage: `pve-lab`'s `local-lvm`**, on the host's one NVMe, shared with the other guests of `pve-lab`; never a
  shared or NAS storage (the root refuses `local`, `local-lvm` and `lab-vms` as the media storage, and places the disk
  only on `local-lvm`). **Gap**: no I/O limit; a VM that saturates the disk slows its neighbours on `pve-lab`.
- **Compute: one node.** CPU is not reserved or capped beyond the size's cores.

### What protects production

- The plan guard: exactly one `create` of one VM on `pve-lab` with the slot's VMID, name, address and tag, or
  nothing is applied; doku-netbox's `allocation-check` against the inventory.
- The ownership guards of `down`: it removes only a VM it identifies as its own (slot, VMID, tag, lease id).
- No credential on the VM: the operator's public key only, key-only SSH, no Proxmox or NetBox token; the workflow runs
  only at the workstation (ADR-008).
- The memory headroom of `up`, the four-slot limit and the 7-day maximum.
- What does **not** protect production: network or disk isolation (above), and a fault injected inside a guest that
  reaches the hypervisor ([Fault injection](#fault-injection)).

## Expiry and orphans

Nobody has to run a command to see an expired lease: the inventory job's topology push
(`scripts/topology-model.py`, every 15 minutes with `make netbox-autosync` on the workstation) publishes per slot,
from what it already reads:

| Series | Value |
|---|---|
| `homelab_disposable_lease_expires_timestamp_seconds{name}` | the lease's `lease_expires` while the slot's NetBox record is active with a lease id, else 0; an expiry that cannot be read is 1 (long expired) |
| `homelab_disposable_guest_present{name}` | 1 when the inventory job's Proxmox snapshot lists a guest with the slot's VMID on any node; not published without a snapshot |
| `homelab_disposable_kept{name}` | 1 while `services/netbox/disposable-kept.yaml` marks the slot kept on purpose |

Two warnings in vmalert (`services/observability/alerts.yml`), each after 30 minutes:

- **`DisposableLeaseExpired`**: the lease expired and the guest still exists. Resolve with `make disposable-vm-down
  DISPOSABLE_NAME=<slot>`, or by marking the slot kept on purpose.
- **`DisposableGuestWithoutLease`**: a guest holds a slot's VMID while NetBox has no lease on it (made outside the
  workflow, or its lease released by hand). `down` refuses it (no lease directory that matches): resolve by hand
  after checking what it is.

Kept on purpose: an entry in `services/netbox/disposable-kept.yaml` (slot, reason, optionally the work package and
an `until` date) silences both for that slot; it changes nothing in NetBox and removes nothing. None is kept today (`lab-disp-01`, kept
for the PBS backup test, was retired on 2026-12-29, #744). Without a push for
an hour both alerts go quiet and `TopologyModelStale` reports the push instead.

`make disposable-vm-list` reports in `orphans` what only the workstation can see: `directories_without_lease` (a
lease directory whose lease id NetBox no longer holds: `up` of that slot exits 3 until it is archived by hand,
[State and recovery](#state-and-recovery)) and `leases_without_directory` (a lease taken elsewhere or whose directory
was lost: `down` refuses it, resolve by hand). Not detected by either: a leftover `vm-90N-*` volume without a guest
(the snapshot lists guests, not volumes); `up`'s preflight refuses the slot while one exists, and `down`'s verification
checks for it.

## Fault injection

A disposable VM is where faults are injected (a stalled server, a full disk, a broken network service), on
resources that exist only for the test. Before the experiment, write down on its work package:

1. **Where it runs**: `pve-lab` only, on a slot VM, with the test resource scoped to that node (a storage with
   `--nodes pve-lab`, a test name); never `media`, the NAS, another node or a permanent guest. Record the versions
   (`pveversion -v`): the result holds for them.
2. **The host services that consume the faulted resource**, and for each what it does with it:
   - `pvestatd`: polls every storage and guest of the node every 10 s, in one loop;
   - `pvedaemon` and `pveproxy`: each API call or web page that lists the node's storages or reads the resource holds
     one worker (three workers each);
   - HA (`pve-ha-lrm`, `pve-ha-crm`) and storage replication (`pvesr`): none is declared today; read `ha-manager
     status` and `pvesr status` first, and stop if either is not empty;
   - backup jobs (vzdump): they activate only what they back up; check that no job runs on `pve-lab` during the test.
3. **The expected state of the node if they hang**: `pvestatd` stuck means the node and all its guests and storages
   shown unknown (grey) in the web interface and the API while the guests keep running; stuck API workers mean slow or
   failing pages and `pvesm`/`qm` calls on that node; a guest whose start touches the resource fails or waits.
4. **The abort and recovery step**, ready before the fault: the command that undoes it (resume the device, start the
   server again), what to check after it (`journalctl -u pvestatd` shows a `status update time`, the node green,
   `pvesm status` answering), and the cleanup (the test storage removed, a forced lazy unmount on `pve-lab`, the VMs
   removed with `disposable-vm-down`). No restart of a Proxmox service unless the recovery does not happen by itself.
5. **The expected result and the stop condition** (a duration, the first sign of a hang outside the test resource).
6. Afterwards: record what was observed, including what contradicts the expectation, in the guide that owns the
   subject.

Worked example, #788: an NFS server in a disposable VM exported a directory on a device-mapper device; a storage
`media-test` (`--nodes pve-lab`, the options of `media`) pointed at it; `dmsetup suspend` stalled the server's I/O
while its daemon kept answering. Expected from the source (#763): `create-subdirs 0` keeps pvestatd responsive.
Observed: pvestatd on `pve-lab` hung in a stat of the mount point once the attribute cache expired, with or without
the option (8.5 minutes with it), the node shown unknown, recovering by itself after the resume; an unreachable server
caused no hang. The recommendation was withdrawn; the table and the candidates are in the
[installation media guide](/docs/guides/proxmox-installation-media#mitigations-763-investigation-788-test-nothing-changed).
The lesson: a fault inside a guest stalled the hypervisor's status daemon, and the node's status for every guest on
it, although nothing outside the test was touched; a test like it runs only on `pve-lab`, kept short, with the
resume ready.

## Files

- `scripts/disposable-vm.py`: the orchestrator. The Proxmox client sends GET requests only, with verified TLS
  (`PVE_CA_FILE` for a private CA). Overrides: `DISPOSABLE_PVE_ENDPOINT` (default `https://192.168.0.16:8006/`),
  `DISPOSABLE_METRICS_URL` (default `http://192.168.0.55:8428`), `KNOWN_HOSTS`, `DISPOSABLE_IMAGE_ID`, `TOFU`, and the
  programs `DISPOSABLE_DOKU_NETBOX` and `DISPOSABLE_ANSIBLE_PLAYBOOK` (default: `.venv/bin/doku-netbox` and
  `.venv/bin/ansible-playbook`, then `PATH`).
- `services/netbox/disposable-kept.yaml`: the slots kept past their lease on purpose (#816).
- `scripts/topology-model.py` (`disposable_series`): the slot series, pushed with the topology model;
  `tests/topology-model.py` (`disposable`) and `tests/observability.py` (`disposable_leases`) test them and the two
  alerts.
- `services/netbox/doku-netbox.yaml`: the doku-netbox configuration (generated, no secrets): lease pool, `max_ttl`,
  and what the reconciliation reads.
- `terraform/stacks/disposable-vm/`: the root, over `headless-vm-disposable` of doku-tofu-modules (the release pinned in its `main.tf`; the lease
  id goes into the VM description through the module's `description` input), with its mocked `tofu test` suite;
  inputs, plan shape and outputs in its README.
- `ansible/playbooks/configure-disposable-vm.yml`: the configuration.
- `tests/disposable-vm.py` and `tests/fixtures/disposable-vm/`: plan-guard fixtures, the workflow against a fake
  Proxmox, doku-netbox, OpenTofu and SSH (every doku-netbox call checked against the pinned package's parser),
  ownership refusals, exit codes, the lock, Make guards, which child gets which secret, no secret on any command
  line or output, one slot table for the configuration, the script and the root.
