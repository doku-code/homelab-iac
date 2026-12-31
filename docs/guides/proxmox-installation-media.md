---
title: Proxmox installation media on the shared storage `media`
description: The NFS storage media on the NAS holds every ISO, template and import image once; registration, privileges, adding and retiring images, audit, NAS outages, the lead's checklist
published: true
tags:
- guide
- current
- proxmox
- storage
- truenas
editor: markdown
date: '2026-12-31T00:00:00.000Z'
dateCreated: '2026-12-04T00:00:00.000Z'
---

# Proxmox installation media on the shared storage `media`

> **ID:** GUIDE-proxmox-installation-media · **Type:** guide · **Status:** current · **Updated:** 2026-12-31 · **Source:** Homelab/homelab-iac · commit [a6d847971a04](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/a6d847971a0425c3948225fa88e5ddddeb6fc52d/docs/guides/proxmox-installation-media.md) · `docs/guides/proxmox-installation-media.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/guides/proxmox-installation-media.md)
>
> **Related:** [TASK-067 — Shared Proxmox installation media on TrueNAS NFS: storage on every node, audit and consolidation, consumers](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-067-shared-proxmox-installation-media-on-truenas-nfs-storage-on.md) · [TASK-065 — Storage foundation on backup-pool: datasets, zvols and quotas as code, capacity monitoring](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-065-storage-foundation-on-backup-pool-datasets-zvols-and-quotas.md) · [TASK-083 — Disposable VM: provisioning waits 15 minutes for a guest agent that Ansible installs later](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-083-disposable-vm-provisioning-waits-15-minutes-for-a-guest-agen.md) · [ADR-012: External NVMe-backed Kubernetes storage, TrueNAS for backups, Ceph later](/docs/decisions/adr-012-external-nvme-storage-truenas-backups) · [ADR-021: autonomous engineering program, standing authorization and repository organizations](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv) · [TrueNAS: metrics, alerts, apps and storage as files](/docs/guides/truenas-metrics-alerts-and-apps-as-files) · [bpg/proxmox 0.112.0: NFS storage, download_file and datastores](/docs/reference/external/bpg-proxmox-0-112-shared-nfs-storage-and-download-file) · [Proxmox VE 9: an NFS storage whose server stops answering](/docs/reference/external/proxmox-ve-9-nfs-storage-with-an-unresponsive-server)

Installation media live once, on the NAS, and every node installs from the same file
([TASK-067](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-067-shared-proxmox-installation-media-on-truenas-nfs-storage-on.md)). The dataset
`backup-pool/media` (quota 25 GiB since #743, 100 GiB before; recordsize 1M; on `backup-pool` by the operator's
decision of 2026-12-22, a declared exception to "backups only", #757:
[placement](/docs/architecture/data-services#declared-exception-installation-media-on-backup-pool)) and its NFS export are described in `services/truenas/storage.yaml`
([TrueNAS guide](/docs/guides/truenas-metrics-alerts-and-apps-as-files)). Provider details and API privileges:
[bpg/proxmox reference](/docs/reference/external/bpg-proxmox-0-112-shared-nfs-storage-and-download-file).

## Decisions (operator, 2026-12-05)

- The storage is registered by **one controlled, privileged `pvesm add` as root**, then imported into OpenTofu; the
  general provisioning token never holds `Datastore.Allocate` on `/storage` permanently.
- The storage is registered for all four nodes (five until `pve-infra` left on 2026-12-30, #1115), reproducibly from Git, and reconciled through IaC.
- Guest disks (VMs and containers) stay on the nodes' NVMe storage: `media` carries no `images` or `rootdir` content.

## What is where

| Piece | Owner | Writes |
|---|---|---|
| Dataset `backup-pool/media`, NFS export `/mnt/backup-pool/media`, read-write for .10 .11 .12 .14 .16 only, root mapped to root | `services/truenas/storage.yaml` (TASK-065) | the TrueNAS storage targets |
| Storage definition `media` (`/etc/pve/storage.cfg`) | `terraform/stacks/pve-media-storage/media-storage.json`, reconciled by the root `pve-media-storage` | **root, by hand** (`pvesm add` once, `pvesm set` for a change); OpenTofu only imports and compares |
| Cloud images, container templates, ISOs from a published URL | `terraform/stacks/pve-media`, `proxmox_download_file.image[<key>]`, keys in its private `terraform.tfvars` | `make pve-media-apply` (steady token) |
| Retired images | `terraform/stacks/pve-media/retired-images.yaml` | the change that retires one |
| Home Assistant OS image (`.qcow2.xz`: Proxmox cannot unpack xz) | `scripts/haos-image.sh` (`make home-assistant-image`) | root over SSH, under a lock on the storage |
| "Is `media` usable on this node?" | `terraform/modules/media-datastore` | nothing (reads the node's storage list) |
| Plan policy | `scripts/tofu-plan-policy.py` | nothing (refuses plans) |
| Audit and definition drift | `scripts/media-audit.py` (`make media-audit`) | nothing (GET requests; `--checksum` runs `pvesm path` and `sha256sum` over SSH) |

Rules:

- **One owner per file.** Only `pve-media` (and the HAOS script for its one image) writes to `media`. A consumer
  references a volume ID (`media:import/<file>`, `media:vztmpl/<file>`, `media:iso/<file>`) and never owns the file.
  Proxmox has no cross-root lock for a download: ownership is the lock, and the root's state lock serialises its runs.
- **Checksum always.** `pve-media` refuses an image without a SHA-256 or SHA-512, a moving URL (`latest`, `current`,
  `daily`), two keys landing on one file name, and the name `haos_ova-*` (the HAOS script's). `overwrite = false`,
  `overwrite_unmanaged = false`: a file is never replaced under its name; a new version is a new key and a new file.
- **Never deleted by a plan.** Every download has `prevent_destroy`; `make pve-media-plan` and `make pve-media-apply`
  run the plan policy (`--forbid-delete proxmox_download_file`); and the steady token lacks `Datastore.Allocate`, so
  a content delete would fail with 403. Images are retired by the procedure below.
- **No fallback.** A root that installs from `media` calls `terraform/modules/media-datastore` and fails with its
  message when the storage is not active, not shared or lacks the content type on its node; it never substitutes
  `local`. The disposable-VM workflow's `up` refuses (exit 2) when `media` is unusable on `pve-lab`, even when
  `local:import` holds the same image (`down` still accepts a lease created before, so its VM can be destroyed).

## Privileges (PVE API documentation, apidoc of 2026-11-25; verify on the cluster)

| Operation | API call | Privilege | Who, when |
|---|---|---|---|
| Create the definition | `POST /storage` | `Datastore.Allocate` on `/storage` | root (`pvesm add`), once |
| Change the definition | `PUT /storage/{storage}` | `Datastore.Allocate` on `/storage` | root (`pvesm set`) |
| Read the definition (import, refresh, plan of `pve-media-storage`) | `GET /storage/{storage}` | `Datastore.Allocate` on `/storage/media` | `tofu@pve!mgmt` with the **temporary grant** below |
| List storages and their configuration (drift check) | `GET /storage` | entries with `Datastore.Audit` or `Datastore.AllocateSpace` on `/storage/<id>` | steady token (`Datastore.Audit`) |
| A node's storages: type, content, shared, active (`media-datastore` module, audit) | `GET /nodes/{node}/storage` | same filter | steady token (`Datastore.Audit`) |
| List files | `GET /nodes/{node}/storage/{storage}/content` | `Datastore.Audit` or `Datastore.AllocateSpace` | steady token (`Datastore.Audit`) |
| Download (`pve-media`) | `POST /nodes/{node}/storage/{storage}/download-url` | `Datastore.AllocateTemplate` on `/storage/media`, and `Sys.AccessNetwork` on `/nodes/{node}` (or `Sys.Audit`+`Sys.Modify` on `/`) | steady token |
| Delete a file | `DELETE /nodes/{node}/storage/{storage}/content/{volume}` | `Datastore.Allocate` on the storage | **nobody automated**: root `pvesm free`, with the operator's go |

Verified: the rows are read from the API documentation's permission checks; none was observed on this cluster yet.
That `GET /storage` returns the configuration fields (server, export, options, nodes) is how Proxmox answers but is
not in the documented return schema (only `storage`): the drift check compares them when present and otherwise
falls back to the per-node fields. The lead verifies the effective privileges on the cluster with:

```
pvesh get /access/permissions --path /storage/media --userid 'tofu@pve!mgmt'
pvesh get /access/permissions --path /nodes/pve-management --userid 'tofu@pve!mgmt'
```

Expected in steady state: `Datastore.Audit` and `Datastore.AllocateTemplate` set (1) on `/storage/media`, no
`Datastore.Allocate`; `Sys.AccessNetwork` on `/nodes/pve-management`.

### Steady grant (the downloads root, the module, the audit)

```
pveum role add MediaDownload -privs "Datastore.Audit Datastore.AllocateTemplate"
pveum acl modify /storage/media --roles MediaDownload --users tofu@pve --tokens 'tofu@pve!mgmt'
```

`Sys.AccessNetwork` on `/nodes/pve-management`: the role `IaCManagementVM` the token already holds there contains it
(check with the second `pvesh` line above; grant it only if it is missing). `Datastore.Audit` on `/storage/media` is
also what the consumers' plans need (home-assistant, disposable VMs: the disposable token `deploy-runner@pve!ci`
does not run those plans; the orchestrator uses the `/pve-management` token).

### Temporary grant (controlled operation: the import and a reconciliation plan of the definition)

Why a temporary grant and not a steady one: reading a definition needs `Datastore.Allocate` on `/storage/media`, which
also allows deleting every file on `media`. Why not only the read-only drift check: the operator asked for the
definition to be reconciled through IaC; the import puts it under OpenTofu, and its plans prove "no change". In
steady state the read-only drift check of `make media-audit` (`Datastore.Audit`) watches it; the root is planned only
when the audit reports drift or the definition changes.

```
pveum acl modify /storage/media --roles PVEDatastoreAdmin --users tofu@pve --tokens 'tofu@pve!mgmt'   # grant
# … make pve-media-storage-import / make pve-media-storage-plan …
pveum acl delete /storage/media --roles PVEDatastoreAdmin --users tofu@pve --tokens 'tofu@pve!mgmt'   # removal, right after
pvesh get /access/permissions --path /storage/media --userid 'tofu@pve!mgmt'                         # Datastore.Allocate gone
```

Record grant and removal (time, operator) in the task evidence. The root `pve-media-storage` is never applied: there
is no apply target, and its plan is refused by the policy unless it shows no change.

## Registration (once, as root)

Print the command from the definition (`make pve-media-storage-command`) and run it as root on one node; the
definition is cluster-wide:

```
pvesm add nfs media --server 192.168.0.13 --export /mnt/backup-pool/media --path /mnt/pve/media --options vers=4.2,hard,timeo=600,retrans=2 --content import,iso,vztmpl --nodes pve-compute,pve-core,pve-lab,pve-management
```

Then on each of the four nodes (`make pve-media-storage-command` prints these lines too):

```
ssh root@192.168.0.10 'pvesm status --storage media; findmnt -no SOURCE,OPTIONS /mnt/pve/media; ls -d /mnt/pve/media/template/iso /mnt/pve/media/template/cache /mnt/pve/media/import'  # pve-management
```

(and the same for .11, .12, .14, .16). Expected per node: `media  nfs  active  …` with the 25 GiB quota as total;
`192.168.0.13:/mnt/backup-pool/media` and options containing `vers=4.2`, `hard`, `timeo=600`, `retrans=2`; the three
directories (Proxmox creates them when it activates the storage; if `import` is missing, `pvesm list media` once
creates it). Then import, with the temporary grant: `make pve-media-storage-import` prints
`Import successful!`, and `make pve-media-storage-plan` prints `No changes. Your infrastructure matches the
configuration.` followed by `plan policy: ok`. If the plan shows a difference in an attribute the command does not
set (for example `disable`, `preallocation`, `snapshot_as_volume_chain`), add it to the resource in Git, never to the
cluster, and plan again.

Because the definition exists before any OpenTofu run, the downloads root and the consumers never read the storage
list right after creating it: the first-apply race of an OpenTofu-created storage does not exist. The module's live
path (`observed` unset, the provider's list read) is exercised by its tests with an empty answer.

### Mount options and content

- `vers=4.2`: TrueNAS serves NFSv3 and NFSv4 (no Kerberos), read on 2026-12-05.
- `hard,timeo=600,retrans=2`: the Linux defaults for NFS over TCP, written out so the definition states them. Hard,
  not soft: a soft mount can return a short read and hand a truncated image to an installation; with a hard mount a
  read during an outage waits until the NAS answers.
- Content `iso,vztmpl,import`. **No `snippets`**: a VM whose `cicustom` or hookscript points at `media:snippets` could
  not start during a NAS outage. TASK-083 (cloud-init wait for disposable VMs) may need snippets; if it does, it adds
  `snippets` with `pvesm set media --content import,iso,snippets,vztmpl` as root plus the same change in
  `media-storage.json` (and `scripts/pve-media-storage.py`, which refuses it today), and accepts that consequence for
  disposable VMs only.

### Changing the definition

Edit `media-storage.json` in a reviewed change; root runs the matching `pvesm set media …`; then the controlled
`make pve-media-storage-plan` shows no change. `make media-audit` reports any difference between the cluster and
the file in its `Definition` line.

## Adding an image

1. Find the published checksum (Debian: the dated `SHA512SUMS`; Ubuntu: `SHA256SUMS`; container templates: the
   SHA512 of `pveam available`'s index).
2. Add a key to `images` in `terraform/stacks/pve-media/terraform.tfvars` (the example shows the shape). Use a key
   that names the version; never reuse a key, never reuse a retired one.
3. `make pve-media-plan` prints `Plan: N to add, 0 to change, 0 to destroy.` and `plan policy: ok`; apply with the
   printed SHA-256.
4. Consumers use the volume ID from `tofu -chdir=terraform/stacks/pve-media output volumes`.

A new root that installs from `media` takes a `media_datastore` variable (default `media`), calls
`terraform/modules/media-datastore` for its node and content types, and puts
`precondition { condition = module.media.available, error_message = module.media.message }` on the guest.

## Retiring an image

Never by removing the key alone (the plan would be refused, and the delete would get a 403):

1. `make media-audit`: the file is unreferenced; the operator agrees to retire it.
2. Through the credentialed wrapper, on the workstation that holds the state:
   `tofu -chdir=terraform/stacks/pve-media state rm 'proxmox_download_file.image["<key>"]'`
   (prints `Removed proxmox_download_file.image["<key>"]` and `Successfully removed 1 resource instance(s).`).
3. Remove the key from the private `terraform.tfvars`; `make pve-media-plan` prints `No changes.`
4. Add the entry to `terraform/stacks/pve-media/retired-images.yaml` (key, volume, date, reason, the exact `state rm`)
   in the same change.
5. The file stays on `media` until root removes it (`pvesm free media:<content>/<file>` on one node) with the
   operator's go; then `file_removed` gets the date.

## Audit: where images are downloaded or referenced in the repository (2026-12-04, updated 2026-12-05)

Live roots keep their node-local copies for now (see [Live roots](#live-roots-migration-notes-for-the-lead)). Node:
as in the root's `terraform.tfvars.example` (the state on the workstation is authoritative; `make media-audit` shows
what is really there).

| Place | Kind | Datastore | Node | URL | Checksum | State |
|---|---|---|---|---|---|---|
| `terraform/stacks/pve-media-storage` `proxmox_storage_nfs.media` | storage definition | — | cluster-wide | — | — | **new**: registered by root, imported (part 1) |
| `terraform/stacks/pve-media` `proxmox_download_file.image` | import, vztmpl, iso | `media` | `pve-management` (downloads once for all) | `images` in tfvars (example: Debian 13 genericcloud 20261116-2664, debian-13-standard 13.6-1) | SHA-512/SHA-256 required | **new**, to apply (part 1) |
| `scripts/haos-image.sh` (`make home-assistant-image`) | import (unpacked .xz) | `media` (was `local`) | through `pve-management` | `github.com/home-assistant/operating-system/releases/download/<v>/haos_ova-<v>.qcow2.xz` | SHA-256 `HAOS_SHA256` in the Makefile | **switched** (part 1; refuses until media is active); lock on the storage |
| `terraform/stacks/home-assistant` `import_from` | import (reference) | `media_datastore` = `media` (was `local`), checked by `media-datastore` | `pve-core` | — | — | **switched** (part 2); `import_from` is in `ignore_changes`: no plan change |
| `terraform/stacks/disposable-vm` `image_id`, `scripts/disposable-vm.py` | import (reference) | `media` for `up` (was `local`); `local` still accepted for `down` of an older lease | `pve-lab` | — (the workflow downloads nothing) | — | **switched** (part 2); `up` refuses when media is unusable |
| `terraform/stacks/deploy-runner` `debian` | import | `profile.image_datastore` = `local` | `pve-core` | cloud.debian.org trixie 20261116-2664 genericcloud qcow2 | SHA-512 | live, kept |
| `terraform/stacks/ci-runner` `debian` (`ci-runner-…`) | import | `image_datastore` = `local` | `pve-core` | same | SHA-512 | live, kept |
| `terraform/stacks/k3s` `debian[node]` (bare name on `pve-lab`, `k3s-…` elsewhere) | import | `local` | `pve-core`, `pve-lab` (one per server node) | same | SHA-512 | live, kept |
| `terraform/stacks/storage` `debian` (`storage-…`) | import | `local` | `pve-compute` | same | SHA-512 | live, kept |
| `terraform/stacks/postgresql` `debian[node]` (`postgresql-…`) | import | `local` | `pve-core`, `pve-infra`, `pve-lab` | same | SHA-512 | live, kept |
| `terraform/stacks/dns` `debian[node]` (`dns-…`) | import | `local` | `pve-infra`, `pve-lab` | same | SHA-512 | live, kept |
| `terraform/stacks/phase` `debian` (`phase-…`) | import | `local` | `pve-compute` | same | SHA-512 | live, kept |
| `terraform/stacks/authentik` `debian` (`identity-…`) | import | `local` | `pve-lab` | same | SHA-512 | live, kept |
| `terraform/stacks/observability` `removed { proxmox_download_file.debian }`; `image_id` reads `media` | import (forgotten; reference) | `media_datastore` = `media` (was `local`) | `pve-management` | — | — | **switched** (#1101): the file on the former node is left unowned, an audit candidate |
| `terraform/stacks/edge` `removed { proxmox_download_file.template }`; `template_file_id` reads `media` | vztmpl (forgotten; reference) | `media_datastore` = `media` (was `local`) | `pve-core`, `pve-compute` | — | — | **switched** (#1101): the files on `pve-core` and the former node are left unowned, audit candidates |
| `terraform/stacks/vaultwarden` `template` (`vault-…`) | vztmpl | `local` | `pve-compute` | same | SHA-512 | live, kept |
| `terraform/stacks/media` `removed { proxmox_download_file.template }`; `template_file_id` reads `media` | vztmpl (forgotten; reference) | `media_datastore` = `media` (was `local`) | `pve-core` (parked) | — | — | **switched** (#1101): the file on the former node is left unowned, an audit candidate |
| `terraform/stacks/media` `removed { proxmox_download_file.debian }`, `pve-management-control` `removed { …ubuntu }` | import (forgotten) | `local` | `pve-infra`, `pve-management` | — | — | files left on the nodes, unowned: audit candidates |
| `terraform/stacks/pve-lab-controller` `linux` | import | `profile.image_datastore` | `profile.node` | tfvars | SHA-256 | **legacy**, untouched |
| `terraform/stacks/pve-lab-k3s` `linux[...]` | import | per placement | per placement | tfvars | SHA-256 | **legacy** (guests gone), untouched |
| `terraform/stacks/deb13-monitoring` `debian13_cloud` | import | `local` | `pve-core` | cloud.debian.org `trixie/latest/…` | **none** | **legacy** (guest gone), untouched |
| `terraform/examples/cloud-image-vm` `debian13_cloud` | import | `local` | `pve-lab` | cloud.debian.org `trixie/latest/…` | **none** | **legacy** example, untouched |
| `terraform/stacks/pve-core-windmill`, `pve-core-garage`, `pve-core-tfstate`, `pve-compute-forgejo-runner-migration` `template_file_id` | vztmpl (reference) | `pve_library` (old environment) | `pve-core`, `pve-compute` | — | — | **legacy**, untouched |
| `terraform/stacks/pve-compute-forgejo-runner`, `pve-tailscale-routers` `template_file_id` | vztmpl (reference, variable) | any `…:vztmpl/debian-13-standard_…` | tfvars | — | — | **legacy**, untouched |
| `scripts/pve-discover.py` (`make mgmt-discover`) | storage check (`--image-datastore local`) | `local` | `pve-management` | — | — | read-only, unchanged |
| Ansible `get_url` (roles and playbooks) | binaries, archives, signing keys (OpenTofu, k3s, Traefik, runner, …) | — | guests | — | pinned versions | **no installation media**: out of scope |

The doku-tofu-modules modules `headless-vm-disposable` (consumed by `disposable-vm`) and `headless-vm` (consumed by
`deploy-runner` since TASK-109), and the in-repository copy `terraform/modules/headless-vm` (kept only for the legacy
`pve-lab-k3s`) take the image as a volume ID (`image_id`): they need no change; their callers choose `media`.

## Live roots: migration notes for the lead

Switching `datastore_id` of a live root's `proxmox_download_file` replaces it: the plan destroys the node-local
file (the token lacks `Datastore.Allocate`, so the apply fails half-way; with the privilege it deletes a file a
running guest may still name) and downloads it again. **Do not switch in place.** Per root:

- **VM roots whose disk ignores `import_from`** (`deploy-runner` through doku-tofu-modules `headless-vm`, `ci-runner`, `k3s`,
  `storage`, `postgresql`, `dns`, `phase`, `authentik`, `observability`) and **container roots that ignore
  `template_file_id`** (`edge`, `vaultwarden`, `media`): leave as is until a guest is rebuilt. To switch one later,
  in one change: add `removed { from = proxmox_download_file.<name> lifecycle { destroy = false } }` (the pattern
  `media` and `pve-management-control` already use), point `import_from`/`template_file_id` at the `pve-media` volume
  ID through a `media_datastore` variable (default `media`) and the `media-datastore` module's precondition. Expected
  plan: "will no longer be managed" for the download, **no change** to the guest. The local file then has no owner:
  it appears in `make media-audit` as `duplicate` and can be removed under the consolidation procedure.
- **`pve-management-control`**: removed with VM 100 on 2026-12-29. The desktop ISO on `local` of `pve-management` has no
  owner any more; it stays until the operator decides about it.
- **`home-assistant`**: switched in part 2; it calls `media-datastore` for `pve-management`; plan shows no change
  (`import_from` is ignored). The check only blocks a plan that creates the VM: the root lists the node's VMs
  (`VM.Audit`, held on `/vms`) and, when VM 390 exists, plans whatever the state of `media`, so a change to the running
  hub can be planned during a NAS outage. A token that cannot see the VM is treated as a creation (safe direction).
- **`disposable-vm`**: switched in part 2; the next `make disposable-vm-up` needs the Debian image on `media`
  (`pve-media` apply) and `Datastore.Audit` on `/storage/media` for the `/pve-management` token. A lease created
  before keeps `local:import/…` in its stored tfvars: the root accepts it so `down` can destroy that VM.
- **Legacy roots**: never touched (AGENTS.md); their guests are gone or adopted elsewhere.

## Consolidating node-local copies

`scripts/media-audit.py` (`make media-audit`, read-only) lists per node the ISO, template, import and snippet files
on node-local storages with their size, whether the same file is on `media` (name and size; SHA-256 with
`MEDIA_AUDIT_CHECKSUM=yes`), and which guests name it (CD-ROM drives, `cicustom`, hookscripts, VM templates). It
classifies `copy` (not on media), `duplicate` (same name and size, and checksum when asked), `conflict` (same name,
other size or checksum), and lists files present on several nodes and unreferenced files on `media`. It never
copies, moves or deletes.

Procedure, one file at a time:

1. **Copy**: prefer adding the file's published URL and checksum to `pve-media` (`images`), so the copy has an owner
   and a verified origin. For a file without a public origin (a Windows ISO, a driver ISO), copy it by hand from the
   node (`cp` into `/mnt/pve/media/template/iso/`), then record its SHA-256 in the guide or task evidence.
2. **Verify**: `make media-audit MEDIA_AUDIT_CHECKSUM=yes`: the local copy must be `duplicate` with
   `sha256-verified`.
3. **Switch references**: a CD-ROM to `media:iso/<file>`, a root's reference as in the migration notes; plan shows
   no replacement of any guest.
4. **Remove the local copy** only when the audit lists it under "Removable after the operator's approval" (verified
   duplicate, no guest names it), **no OpenTofu state owns it** (a root's `proxmox_download_file` with that name: use
   a `removed` block first), and the operator said so for that file. Removal is `pvesm free <volid>` as root on the
   node (no automated token holds `Datastore.Allocate`); record the command and result.

"Unreferenced" means no guest configuration names the file: import images and templates are only read when a guest
is created, so a file used to build a running guest is unreferenced by design, and a rebuild needs the same image
on `media` before the local copy goes.

## When the NAS is down

Two different failures. **Unreachable** (TrueNAS off, network cut): the NFS port does not answer. **Stalled** (the
NAS answers on port 2049 but its I/O hangs: the USB disk hangs, ZFS suspends `backup-pool`): worse, see below.

Both:

- **Running guests are unaffected**: their disks are on the nodes' NVMe; nothing on `media` is read while they run.
  Backups (`vzdump` to Proxmox Backup Server) are unaffected. No snippets live on `media`, so no VM needs it to start.
- **A VM with an ISO from `media` in its CD-ROM drive**: starting or migrating it hangs until the NAS answers
  (hard mount). Eject installation ISOs after use.
- **Installations wait**: creating a VM from `media:import`, a container from `media:vztmpl` or booting an ISO fails
  with the module's message (OpenTofu) or the workflow's refusal (disposable VMs); there is no node-local fallback.
  Plans of `pve-media` stop at the precondition; a plan of `home-assistant` goes ahead for the existing VM (it stops
  only when it would create the VM).
- **Processes touching `/mnt/pve/media` wait** (hard mount): `ls` or `df` on that path hangs until the NAS answers.

Unreachable only: `pvestatd` first checks that the NFS port answers, finds it closed and marks `media` inactive (a
question mark on that storage); everything else stays green.

Stalled only: the port answers, so `pvestatd` goes on to activate the storage, and its stat of the mount point waits once the attribute cache has expired (#788; [Mitigations](#mitigations-763-investigation-788-test-nothing-changed)). `pvestatd` collects all
status in one loop, so on **all five nodes** the node status turns grey in the web interface (every guest and
storage with a question mark) although the guests run. A node **shutdown or reboot can hang** unmounting the hard
mount. Collectors that read filesystem statistics can stall on `/mnt/pve/media`: the Alloy agent of the Proxmox hosts
(`ansible/roles/alloy_agent`, `ansible/inventories/proxmox-hosts.yml`) skips NFS file systems and every mount under
`/mnt/pve` (`fs_types_exclude`, `mount_points_exclude` in `templates/config.alloy.j2`, checked by
`tests/pve-media.py`), so it is not affected; no other collector runs on the nodes from this repository.

### Recovery (stalled NAS)

1. Repair the NAS first: on TrueNAS, `zpool status backup-pool`; once the USB disk is back, `zpool clear backup-pool`.
   When the NAS answers again, everything resumes by itself; nothing to do on the nodes.
2. If it cannot be repaired soon (grey nodes, a reboot ahead): check that no VM has a `media` ISO attached
   (`grep -l 'media:iso/' /etc/pve/qemu-server/*.conf` on one node: `/etc/pve` is cluster-wide; eject what it
   lists if the VM can do without it). Then, as root on one node: `pvesm set media --disable 1`. Cluster-wide,
   `pvestatd` and every Proxmox tool stop looking at the storage from then on.
3. On each node (all five, since `pvestatd` is stuck on each; and before rebooting one): `umount -f -l /mnt/pve/media`.
   `-f` aborts the pending NFS requests, which releases a `pvestatd` stuck in them; `-l` detaches the mount at once.
   A process that stays stuck (state `D` in `ps`) is released only when the NAS answers or the node reboots. If the
   node status is still grey a few minutes later: `systemctl restart pvestatd`.
4. While disabled: no installation from `media` (the module reports it as not active), and the definition differs
   from `media-storage.json`: `make media-audit` reports `disable: the storage is disabled`, and
   `make pve-media-storage-plan` would show an update, refused by the policy. That is expected during the incident:
   **never put `disable` into Git** to make the plan quiet.
5. After repair, as root: `pvesm set media --delete disable` (Proxmox mounts it again on each node); `make media-audit`
   prints `Definition (media-storage.json): matches` again. Record the incident in the task or an investigation.

### Mitigations (#763 investigation, #788 test; nothing changed)

Where a stall blocks, from Proxmox's source ([reference](/docs/reference/external/proxmox-ve-9-nfs-storage-with-an-unresponsive-server)),
**read at the upstream head of git.proxmox.com on 2026-12-22, not verified against the installed version**. The
cluster reports Proxmox VE 9.3.1 on all five nodes (`pveversion`, read live on 2026-12-13:
the [capacity investigation](/docs/investigations/infrastructure-capacity-workload-placement-and-agent-compute#evidence) and the
[performance audit](/docs/investigations/performance-audit-baseline-and-cilium-adoption-plan-2026-12); the
inventory of 2026-11-16 still says 9.2.28). The installed `libpve-storage-perl` was not read: step 0 of the test
below compares it. Activation of an NFS
storage checks the server (an RPC null call, then port 2049), tests the mount point in a forked child with a 2 s
timeout, then creates the content directories (`template/iso`, `template/cache`, `import`) **in its own process, with
no timeout** unless the storage has `create-subdirs 0`. pvestatd activates every storage every 10 s, and so does each
API call that lists a node's storages. A stalled NAS (port open) passes the check, the mount point test passes from
the attribute cache, and the directory creation waits: pvestatd on all five nodes (grey nodes) and one pvedaemon or
pveproxy worker per such call (three each). An unreachable NAS fails the check after a bounded wait: up to about 12 s
per activation (the RPC call's 10 s timeout, then the port's 2 s), in each pvestatd cycle and in each API call that
lists the node's storages; the storage is then inactive, and nothing waits on the mount. Inferred from the source, not observed: the record of 2026-12-06 (`backup-pool` suspended at 16:07Z, TASK-105)
notes the pool only, nothing on the nodes.

Unaffected either way (inferred from the source, not observed): backups (vzdump leaves CD-ROM drives out and activates only what it backs up; PBS is its target),
guests without a `media` volume, other storages' operations (except a listing of all storages in the same call), and a
rebuild of the recovery-critical guests (DNS, edge, Phase, Vaultwarden, Authentik, PostgreSQL, k3s, observability: each
root downloads its own cloud image to the node's `local` storage). `media` serves ci-runner-pool, disposable-vm,
home-assistant, kiosk, validation-guest and pve-media. No HA resource and no storage replication exist: none is
declared in any root, and the [performance audit](/docs/investigations/performance-audit-baseline-and-cilium-adoption-plan-2026-12)
read "No HA resources, no replication" live (December 2026); step 0 of the test reads it again. The PBS VM's installer CD-ROM is
counted as gone (#745); no other VM is known to hold a `media` ISO (step 2 of the recovery lists them).

| Mitigation | Integrity | Availability during a stall | A recovery with the NAS down |
|---|---|---|---|
| `create-subdirs 0` (Proxmox's option; `create_subdirs` in `bpg/proxmox`) | none: the directories exist; a new content type needs its directory created by hand | expected from the source: pvestatd and the API stay responsive; **refuted by #788**: the node hung 8.5 minutes with it (below) | unchanged: installations from `media` wait or fail, nothing else needs it |
| `soft,timeo=100,retrans=2` | a failed read or write returns EIO after about a minute; `nfs(5)` warns of silent corruption in some cases. Writes here are Proxmox's checksummed downloads, which fail rather than store a short file | everything that waits fails after a minute instead: the directory creation, QEMU's open of an ISO (the VM's start fails), `ls`, an unmount | the same, sooner |
| `softreval` (with `hard`) | none | cached paths and attributes answer; uncached operations still wait | none |
| `ro` | protects the files | none | breaks the downloads of `pve-media` and imports: rejected |
| Proxmox's own check | none | already active: covers an unreachable NAS, not a stalled one | none |
| `nodes` without the nodes that never install | none | the stall only reaches the listed nodes | an installation on another node needs the list changed first: no node is excluded today, little to gain |
| An automount (a `dir` storage on an autofs path) | none | assumed, not read in the source or tested: pvestatd's 10 s status would keep it mounted, and a mount attempt during the outage would wait; not how the NFS plugin works | rejected |
| Disabled except during an installation (a Make target enables it) | none | nothing mounted, nothing waits | every installation path (the disposable-VM workflow, the roots, `pve-media`) needs a privileged toggle (`Datastore.Allocate` on `/storage/media`) and a root on a node; the definition differs from Git by design: rejected |
| A node-local copy of the images a recovery needs | none | none | already the case for the recovery-critical roots (above); `media` serves only non-critical guests |

**Recommendation of #763 withdrawn (#788).** #763 recommended `create-subdirs 0` from the source reading above. The
test below (#788) refuted it: with the option the node hung just as long (8.5 minutes), because pvestatd does not
block where #763 read it. The measurements:

| Case (#788, test storage `media-test` on `pve-lab` only) | Observed |
|---|---|
| Server stalled (`dmsetup suspend`), attributes still cached | no effect for 4 minutes |
| Server stalled, cache dropped | pvestatd hangs from about 35 s; the node shows unknown (grey); recovers by itself after the resume (`status update time (90 s)`) |
| Server stalled, cache dropped, `create-subdirs 0` | the same hang, 8.5 minutes; node unknown; recovers by itself (`status update time (517 s)`) |
| Where it blocks | pvestatd in `newfstatat` on the mount point, an NFS getattr; the plugin's own 2 s guards (the `-d` test and `df`) do not cover that call |
| Guest start with an ISO on the stalled storage | `qm start` fails after 36 s with `got timeout` |
| Server unreachable (VM stopped) | no hang: `pvesm` answers in 5–13 s with `not online`; the node stays online |
| Recovery | no restart of any Proxmox service needed |
| Versions | `pve-manager` 9.3.1, `libpve-storage-perl` 9.1.26, `qemu-server` 9.2.24 |

**Decided by the operator on 2026-12-29 (#788): (a).** The production configuration stays as it is. The known limit: while
the NAS stalls, the nodes that mount `media` show unknown and recover by themselves. The report of (c) may be prepared;
sending it needs a separate approval. The candidates that were weighed, none applied:

- **(a) Keep `hard` and the options as they are** (chosen). A stalled NAS greys the nodes for as long as
  it stalls and they recover without intervention; an unreachable NAS is already handled by Proxmox's check.
- **(b) `soft` with a bounded timeout, on `media` only**: what waits fails instead (a stat, an installation, an ISO
  start). Only by a separate operator decision after its own test on `media-test`; the integrity row of the table
  above still applies.
- **(c) Report the unguarded stat upstream** (Proxmox's bug tracker): the activation path stats the mount point
  outside the 2 s guard. Recommended alongside (a).

`create-subdirs 0` is not to be set for this purpose; nothing about it was changed in the roots or on the cluster.
The steady protections stay: the hosts' Alloy excludes NFS file systems and everything under `/mnt/pve`
(`ansible/roles/alloy_agent/templates/config.alloy.j2`) and must keep doing so, and installation ISOs are ejected after
use. The lesson for fault injection in general (a fault inside a guest reached the hypervisor's own daemon):
[disposable VM guide, fault injection](/docs/guides/disposable-vm#fault-injection).

**The test as #788 ran it on `pve-lab`** (disposable resources only; `media`, the NAS and the other nodes were not touched; the expectations are #763's, the table above what was observed):

0. The installed version against the reference: `pveversion -v` (record `pve-manager`, `libpve-storage-perl`,
   `libpve-common-perl`, `qemu-server`), then compare `/usr/share/perl5/PVE/Storage/NFSPlugin.pm`,
   `/usr/share/perl5/PVE/Storage/Plugin.pm` (`activate_storage`, `status`) and `/usr/share/perl5/PVE/Storage.pm`
   (`activate_storage`) with what the reference quotes. If they differ, read the installed code before going on.
   Also `ha-manager status` and `pvesr status`: expected empty.
1. A disposable VM on `pve-lab` as an NFS server (NFSv4.2) exporting a directory on a device-mapper device
   (`dmsetup create … linear`); a storage `media-test` (`nfs`, `--nodes pve-lab`, content `iso`, the same options as
   `media`) pointing at it, one small ISO on it.
2. Stall: `dmsetup suspend` on the server (the daemon answers, its I/O waits: the case of 2026-12-06). On `pve-lab`,
   for 3 minutes: `journalctl -u pvestatd` (`status update time`), the node's colour in the web interface, `time pvesm
   status`, the state of pvestatd in `ps -o stat` (`D`). Expected: the node grey, `pvesm status` waiting.
   `dmsetup resume`; everything resumes.
3. `pvesm set media-test --create-subdirs 0`, then step 2 again. Expected: the node stays green, `media-test` inactive,
   `pvesm status` answers in a few seconds.
4. A disposable VM with the ISO from `media-test` in its CD-ROM drive, stall, `qm start`: expected to wait (with the
   option or without); eject, start again: it starts.
5. Unreachable: stop the server VM. Expected: `media-test` inactive, the node green, with or without the option.
6. Clean up: `dmsetup resume`; `pvesm remove media-test`; `umount -f -l /mnt/pve/media-test` on `pve-lab`; the two
   disposable VMs destroyed.

The observations of #788 are the table above; where they contradict the source reading at the start of this section, they hold.

## Failure domain

`backup-pool` is a single 1 TB USB disk, explicitly not resilient (TASK-065). Losing it loses every file on `media`
but nothing irreplaceable: every image in `pve-media` comes from a published URL with its checksum (after a new disk,
a plan should show the missing files as to be downloaded again: check it before applying), the Home Assistant OS
image comes from `make home-assistant-image`. Files copied by hand without a public origin are the exception: keep
their source (the vendor's download page, the checksum) recorded. `media` is never a backup target.

## Deployment checklist for the lead (two parts)

State is created in the main checkout only (`~/repos/homelab-iac` on `agent-compute-01`), never in a worker clone. Every
credentialed command runs through `scripts/secrets.py run /pve-management -- … MGMT_INPUT_SOURCE=env`; below, that
prefix and suffix are written `‹cred› … ‹env›`.

### Part 1: storage, roots, module, audit, policy, targets, docs (branch `task-067-part1`)

Merging part 1 changes no consumer: nothing installs from `media` yet.

1. Merge part 1; `make pve-media-check` prints `Success! 2 passed` (pve-media-storage), `Success! 10 passed`
   (pve-media), `Success! 8 passed` (media-datastore), `pve-media: all checks passed`, `media-audit: all checks passed`.
2. NAS: `‹cred /truenas› make truenas-storage-plan` lists `backup-pool/media` and its share without change; on one
   node `showmount -e 192.168.0.13` lists `/mnt/backup-pool/media` for the five addresses.
3. `make pve-media-storage-command` prints the `pvesm add` line and the five check lines (as in Registration).
4. As root on `pve-management`: the `pvesm add` line. It prints nothing and exits 0. Then the five check lines:
   each prints `media nfs active …`, the NFS source with `vers=4.2,hard,timeo=600,retrans=2` among the options, and
   the three directories.
5. Before any grant, as root:
   - `pveum user token list tofu@pve` lists the user's tokens with their `privsep`. The temporary grant goes to the
     user `tofu@pve` and the token `mgmt` (with privilege separation a token gets the intersection of both), so every
     other `tofu@pve` token with `privsep` 0 also holds `Datastore.Allocate` on `/storage/media` during the window. If
     such a token exists: **stop**; the operator decides (remove or expire it for the window, or grant differently).
   - `pvesh get /access/permissions --path /storage/media --userid 'tofu@pve!mgmt'`: if `Datastore.Allocate` already
     appears (inherited from an ACL on `/` or `/storage` with propagate; `pveum acl list` shows which), **stop**: the
     "a delete gets 403" safeguard rests on its absence. The operator removes or narrows that ACL first.

   Steady grant (Privileges): `pveum role add MediaDownload …`, `pveum acl modify /storage/media …`; the two
   `pvesh get /access/permissions` lines show `Datastore.Audit` 1, `Datastore.AllocateTemplate` 1, no
   `Datastore.Allocate`, and `Sys.AccessNetwork` 1 on `/nodes/pve-management`.
6. `cp terraform/stacks/pve-media-storage/terraform.tfvars.example terraform/stacks/pve-media-storage/terraform.tfvars`;
   temporary grant (`pveum acl modify /storage/media --roles PVEDatastoreAdmin …`). **From here to step 9 nothing else
   runs with that token**: no `pve-media` plan or apply, no other root, no audit; only steps 7 and 8.
7. `‹cred› make pve-media-storage-import ‹env› PVE_MEDIA_STORAGE_GRANT=temporary` prints
   `proxmox_storage_nfs.media: Importing from ID "media"...` and `Import successful!`.
8. `‹cred› make pve-media-storage-plan ‹env› PVE_MEDIA_STORAGE_GRANT=temporary` prints `No changes. Your
   infrastructure matches the configuration.` and `plan policy: ok`. (A difference: stop; fix Git, never the cluster.)
9. Remove the temporary grant (`pveum acl delete …`); the `pvesh get /access/permissions` line no longer shows
   `Datastore.Allocate`. Record grant and removal.
10. `cp terraform/stacks/pve-media/terraform.tfvars.example terraform/stacks/pve-media/terraform.tfvars`, review the
    images; `‹cred› make pve-media-plan ‹env› PVE_MEDIA_NEW_STATE=yes` prints `Plan: 2 to add, 0 to change, 0 to
    destroy.`, `plan policy: ok` and the plan's SHA-256.
11. `‹cred› make pve-media-apply ‹env› PVE_MEDIA_APPLY_APPROVED=yes PVE_MEDIA_PLAN_SHA256=<sha>` prints the checksum
    `OK`, `plan policy: ok`, `Apply complete! Resources: 2 added, 0 changed, 0 destroyed.` and the outputs `volumes`.
12. On two nodes: `pvesm list media` shows `media:import/debian-13-genericcloud-amd64-20261116-2664.qcow2` and
    `media:vztmpl/debian-13-standard_13.6-1_amd64.tar.zst` with the same sizes.
13. `‹cred› make media-audit ‹env› MEDIA_AUDIT_CHECKSUM=yes > .local/media-audit-$(date +%F).txt`: the first lines are
    `Shared storage media: pve-compute active, …` (four nodes) and `Definition (media-storage.json): matches`; the
    last is `Nothing was copied, moved or deleted.` Record the summary line in TASK-067.

### Part 2: consumers (branch `task-067-part2`, after part 1's step 13)

Part 2 follows part 1 promptly: in between, `make home-assistant-image` writes only to `media` while the
home-assistant root still names `local:import/haos_ova-…` (harmless for the existing VM, whose image is ignored; a
recreation in that window would not find its image on `local`).

14. Merge part 2 (the home-assistant root, the disposable-VM root and workflow; `scripts/haos-image.sh` is already in
    part 1: it refuses until `media` is active); `make home-assistant-check` prints
    `Success! 8 passed` and `home-assistant: ok`; `make disposable-vm-check` prints `disposable-vm: all checks passed`.
15. `make home-assistant-image HOME_ASSISTANT_IMAGE_APPROVED=yes` prints
    `imported: media:import/haos_ova-18.4.qcow2 (… bytes virtual)` (or `already there: …`).
16. Home Assistant's private `terraform.tfvars`: rename a set `image_datastore` to `media_datastore` (or drop it).
    `‹cred› make home-assistant-plan ‹env› HOME_ASSISTANT_ALLOCATION_REVIEWED=yes` prints
    `No changes. Your infrastructure matches the configuration.` (the image is ignored after creation; the module
    only reads the storage list).
17. Disposable VMs: `make disposable-vm-up …` then `make disposable-vm-down …`; `up`'s JSON shows
    `"media_storage": true` and `"image": "media:import/debian-13-genericcloud-amd64-20261116-2664.qcow2"`. Regenerate
    `tests/fixtures/disposable-vm/root-plan-create.json` with `tests/fixtures/disposable-vm/make-root-plan.sh` (needs
    the doku-tofu-modules source) and commit it if it differs.
18. For each local copy the audit marks removable: the operator's go per file, then `pvesm free <volid>` as root on
    its node; record it. Leave every live root's own download in place (migration notes).
