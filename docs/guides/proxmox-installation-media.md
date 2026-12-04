---
id: GUIDE-proxmox-installation-media
title: "Proxmox installation media on the shared storage media"
summary: The NFS storage media on the NAS holds every ISO, template and import image once; registration, adding images, audit and consolidation, NAS outages, the lead's checklist
type: guide
status: current
importance: 3
created: 2026-12-04
updated: 2026-12-04
tags: [guide, proxmox, storage, truenas]
related: [TASK-067, TASK-065, ADR-012, ADR-021, GUIDE-truenas-metrics-alerts-and-apps-as-files, REF-bpg-proxmox-0-112-shared-nfs-storage-and-download-file]
source_paths: [terraform/stacks/pve-media, terraform/modules/media-datastore, scripts/media-audit.py, scripts/haos-image.sh, scripts/disposable-vm.py]
---

# Proxmox installation media on the shared storage `media`

Installation media live once, on the NAS, and every node installs from the same file
([TASK-067](../../tasks/TASK-067-shared-proxmox-installation-media-on-truenas-nfs-storage-on.md)). The dataset
`backup-pool/media` (quota 100 GiB, recordsize 1M) and its NFS export to the five hosts are described in
`services/truenas/storage.yaml` ([TrueNAS guide](truenas-metrics-alerts-and-apps-as-files.md)); the Proxmox side is
the OpenTofu root `terraform/stacks/pve-media`. Provider details and privileges:
[bpg/proxmox reference](../reference/external/bpg-proxmox-0-112-shared-nfs-storage-and-download-file.md).

## What is where

| Piece | Owner | Content |
|---|---|---|
| Dataset `backup-pool/media`, NFS export `/mnt/backup-pool/media` to .10 .11 .12 .14 .16, root kept as root | `services/truenas/storage.yaml` (TASK-065) | the files |
| Storage `media` (type `nfs`, server `192.168.0.13`, export `/mnt/backup-pool/media`, options `vers=4.2`, content `iso,vztmpl,import,snippets`, nodes: all five) | `terraform/stacks/pve-media`, `proxmox_storage_nfs.media` | the definition in `/etc/pve/storage.cfg` |
| Cloud images, container templates, ISOs downloaded from a published URL | `terraform/stacks/pve-media`, `proxmox_download_file.image[<key>]`, keys in its private `terraform.tfvars` | one file each, downloaded by `pve-management`, checksum verified by Proxmox |
| Home Assistant OS image (`.qcow2.xz`: Proxmox cannot unpack xz) | `scripts/haos-image.sh` (`make home-assistant-image`) | `media:import/haos_ova-<version>.qcow2` |
| Is `media` usable on a node? | `terraform/modules/media-datastore` | `available` and `message` for a caller's precondition |

Rules:

- **One owner per file.** Only `pve-media` (and the HAOS script for its one image) writes to `media`. A consumer
  references a volume ID (`media:import/<file>`, `media:vztmpl/<file>`, `media:iso/<file>`) and never owns the file.
  Two roots never download the same name: there is no cross-root lock in Proxmox, so ownership is the lock.
- **Checksum always.** `pve-media` refuses an image without a SHA-256 or SHA-512, a moving URL (`latest`, `current`,
  `daily`) and two keys landing on one file name. `overwrite = false`, `overwrite_unmanaged = false`: a file is never
  replaced under its name; a new version is a new key and a new file.
- **No fallback.** A root that installs from `media` fails when the storage is not active, not shared or lacks the
  content type on its node; it never substitutes `local`. The disposable-VM workflow refuses (exit 2) when `media` is
  unusable on `pve-lab`, even when `local:import` holds the same image.
- **No guest disks, no backups on `media`.** Content `images`, `rootdir` and `backup` are refused by the root's
  validation: disks stay on NVMe (ADR-012), backups belong to Proxmox Backup Server (TASK-066).

## Registration

The current automation token cannot register a storage. Two ways, a decision for the operator:

1. **Grant the token for the registration** (simplest): `Datastore.Allocate` on `/storage` (creating a cluster-wide
   storage definition), then `make pve-media-plan` / `make pve-media-apply` create it. Afterwards the token needs,
   on `/storage/media` only: `Datastore.Allocate` (refresh of the definition), `Datastore.AllocateTemplate`
   (downloads), `Datastore.Audit` (listing, using files); and `Sys.AccessNetwork` on `/nodes/pve-management`
   (download-url). The `/storage` grant can be removed after the first apply.
2. **Register as root once, adopt it**: on one node, `pvesm add nfs media --server 192.168.0.13 --export
   /mnt/backup-pool/media --options vers=4.2 --content iso,vztmpl,import,snippets` (the definition is cluster-wide),
   then `tofu -chdir=terraform/stacks/pve-media import proxmox_storage_nfs.media media` through the credentialed
   wrapper, and a plan that shows no change to the storage. The token needs only the `/storage/media` privileges
   above. (Import support of `proxmox_storage_nfs` is not verified offline: if the import is refused, use way 1.)

Both need the NFS export to answer: TrueNAS shares `/mnt/backup-pool/media` to the five host addresses with root
mapped to root (Proxmox writes as root). NFS 4.2 assumes the NAS's NFS service has NFSv4 enabled; if the mount fails
with a protocol error, set `nfs.options = "vers=3"` in `terraform.tfvars` (the root accepts `vers=3`, `vers=4.1`,
`vers=4.2`; never `soft`).

After registration, on every node: `pvesm status --storage media` shows `active`; `ls /mnt/pve/media` shows the
directories Proxmox created (`template/iso`, `template/cache`, `import`, `snippets`).

## Adding an image

1. Find the published checksum (Debian: the dated `SHA512SUMS`; Ubuntu: `SHA256SUMS`; container templates: the
   SHA512 of `pveam available`'s index).
2. Add a key to `images` in `terraform/stacks/pve-media/terraform.tfvars` (the example shows the shape). Use a key
   that names the version; never reuse a key for another file.
3. `make pve-media-plan`: the plan adds one `proxmox_download_file.image["<key>"]` on `pve-management`, datastore
   `media`. Apply with the plan's SHA-256.
4. Consumers use the volume ID from `tofu -chdir=terraform/stacks/pve-media output volumes`.

A new root that installs from `media` takes a `media_datastore` variable (default `media`), calls
`terraform/modules/media-datastore` for its node and content types, and puts
`precondition { condition = module.media.available, error_message = module.media.message }` on the guest.

## Audit: where images are downloaded or referenced in the repository (2026-12-04)

Live roots keep their node-local copies for now (see [Live roots](#live-roots-migration-notes-for-the-lead)). Node:
as in the root's `terraform.tfvars.example` (the state on the workstation is authoritative; `make media-audit` shows
what is really there).

| Place | Kind | Datastore | Node | URL | Checksum | State |
|---|---|---|---|---|---|---|
| `terraform/stacks/pve-media` `proxmox_download_file.image` | import, vztmpl, iso | `media` | `pve-management` (downloads once for all) | `images` in tfvars (example: Debian 13 genericcloud 20261116-2664, debian-13-standard 13.6-1) | SHA-512/SHA-256 required | **new**, to apply |
| `scripts/haos-image.sh` (`make home-assistant-image`) | import (unpacked .xz) | `media` (was `local`) | through `pve-management` | `github.com/home-assistant/operating-system/releases/download/<v>/haos_ova-<v>.qcow2.xz` | SHA-256 `HAOS_SHA256` in the Makefile | **switched**; lock on the storage |
| `terraform/stacks/home-assistant` `import_from` | import (reference) | `media_datastore` = `media` (was `local`) | `pve-management` | — | — | **switched**; `import_from` is in `ignore_changes`: no plan change |
| `terraform/stacks/disposable-vm` `image_id`, `scripts/disposable-vm.py` | import (reference) | `media` (was `local`) | `pve-lab` | — (the workflow downloads nothing) | — | **switched**; refuses when media is unusable |
| `terraform/stacks/pve-management-control` `desktop_iso` | iso, CD-ROM `ide2` of VM 100 | `profile.image_datastore` = `local` | `pve-management` | `releases.ubuntu.com/26.04.1/ubuntu-26.04.1-desktop-amd64.iso` | SHA-256 | live, kept (see below) |
| `terraform/stacks/deploy-runner` `debian` | import | `profile.image_datastore` = `local` | `pve-core` | cloud.debian.org trixie 20261116-2664 genericcloud qcow2 | SHA-512 | live, kept |
| `terraform/stacks/ci-runner` `debian` (`ci-runner-…`) | import | `image_datastore` = `local` | `pve-core` | same | SHA-512 | live, kept |
| `terraform/stacks/k3s` `debian[node]` (bare name on `pve-lab`, `k3s-…` elsewhere) | import | `local` | `pve-core`, `pve-lab` (one per server node) | same | SHA-512 | live, kept |
| `terraform/stacks/storage` `debian` (`storage-…`) | import | `local` | `pve-compute` | same | SHA-512 | live, kept |
| `terraform/stacks/postgresql` `debian[node]` (`postgresql-…`) | import | `local` | `pve-core`, `pve-infra`, `pve-lab` | same | SHA-512 | live, kept |
| `terraform/stacks/dns` `debian[node]` (`dns-…`) | import | `local` | `pve-infra`, `pve-lab` | same | SHA-512 | live, kept |
| `terraform/stacks/phase` `debian` (`phase-…`) | import | `local` | `pve-compute` | same | SHA-512 | live, kept |
| `terraform/stacks/authentik` `debian` (`identity-…`) | import | `local` | `pve-lab` | same | SHA-512 | live, kept |
| `terraform/stacks/observability` `debian` (`observability-…`) | import | `local` | `pve-management` | same | SHA-512 | live, kept |
| `terraform/stacks/edge` `template[node]` (`edge-…`) | vztmpl | `local` | `pve-core`, `pve-infra` | download.proxmox.com debian-13-standard_13.6-1_amd64.tar.zst | SHA-512 | live, kept |
| `terraform/stacks/vaultwarden` `template` (`vault-…`) | vztmpl | `local` | `pve-compute` | same | SHA-512 | live, kept |
| `terraform/stacks/media` `template` (bare name) | vztmpl | `local` | `pve-infra` | same | SHA-512 | live, kept |
| `terraform/stacks/media` `removed { proxmox_download_file.debian }`, `pve-management-control` `removed { …ubuntu }` | import (forgotten) | `local` | `pve-infra`, `pve-management` | — | — | files left on the nodes, unowned: audit candidates |
| `terraform/stacks/pve-lab-controller` `linux` | import | `profile.image_datastore` | `profile.node` | tfvars | SHA-256 | **legacy**, untouched |
| `terraform/stacks/pve-lab-k3s` `linux[...]` | import | per placement | per placement | tfvars | SHA-256 | **legacy** (guests gone), untouched |
| `terraform/stacks/deb13-monitoring` `debian13_cloud` | import | `local` | `pve-core` | cloud.debian.org `trixie/latest/…` | **none** | **legacy** (guest gone), untouched |
| `terraform/examples/cloud-image-vm` `debian13_cloud` | import | `local` | `pve-lab` | cloud.debian.org `trixie/latest/…` | **none** | **legacy** example, untouched |
| `terraform/stacks/pve-core-windmill`, `pve-core-garage`, `pve-core-tfstate`, `pve-compute-forgejo-runner-migration` `template_file_id` | vztmpl (reference) | `pve_library` (old environment) | `pve-core`, `pve-compute` | — | — | **legacy**, untouched |
| `terraform/stacks/pve-compute-forgejo-runner`, `pve-tailscale-routers` `template_file_id` | vztmpl (reference, variable) | any `…:vztmpl/debian-13-standard_…` | tfvars | — | — | **legacy**, untouched |
| `scripts/pve-discover.py` (`make mgmt-discover`) | storage check (`--image-datastore local`) | `local` | `pve-management` | — | — | read-only, unchanged |
| Ansible `get_url` (roles and playbooks) | binaries, archives, signing keys (OpenTofu, k3s, Traefik, runner, …) | — | guests | — | pinned versions | **no installation media**: out of scope |

The doku-tofu-modules module `headless-vm-disposable` (consumed by `disposable-vm`) and the in-repository
`terraform/modules/headless-vm` (consumed by `deploy-runner` and the legacy `pve-lab-k3s`) take the image as a
volume ID (`image_id`): they need no change; their callers choose `media`.

## Live roots: migration notes for the lead

Switching `datastore_id` of a live root's `proxmox_download_file` replaces it: the plan destroys the node-local
file (the token lacks `Datastore.Allocate`, so the apply fails half-way; with the privilege it deletes a file a
running guest may still name) and downloads it again. **Do not switch in place.** Per root:

- **VM roots whose disk ignores `import_from`** (`deploy-runner` through `modules/headless-vm`, `ci-runner`, `k3s`,
  `storage`, `postgresql`, `dns`, `phase`, `authentik`, `observability`) and **container roots that ignore
  `template_file_id`** (`edge`, `vaultwarden`, `media`): leave as is until a guest is rebuilt. To switch one later,
  in one change: add `removed { from = proxmox_download_file.<name> lifecycle { destroy = false } }` (the pattern
  `media` and `pve-management-control` already use), point `import_from`/`template_file_id` at the `pve-media` volume
  ID through a `media_datastore` variable (default `media`) and the `media-datastore` module's precondition. Expected
  plan: "will no longer be managed" for the download, **no change** to the guest. The local file then has no owner:
  it appears in `make media-audit` as `duplicate` and can be removed under the consolidation procedure.
- **`pve-management-control`**: the desktop ISO is attached as the CD-ROM of VM 100 (the workstation itself);
  repointing it is an in-place update of the running workstation's configuration. Leave as is; when the ISO is no
  longer needed, ejecting it (`file_id = "none"`) plus a `removed` block is the clean end, an operator decision.
- **`home-assistant`**: switched in this change; plan shows no change (`import_from` is ignored).
- **`disposable-vm`**: switched; the next `make disposable-vm-up` needs the Debian image on `media` (`pve-media`
  apply) and `Datastore.Audit` on `/storage/media` for the token that runs it.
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
   node, or a token with `Datastore.Allocate`; record the command and result.

"Unreferenced" means no guest configuration names the file: import images and templates are only read when a guest
is created, so a file used to build a running guest is unreferenced by design, and a rebuild needs the same image
on `media` before the local copy goes.

## When the NAS is down

- **Running guests are unaffected**: their disks are on the nodes' NVMe; nothing on `media` is read while they run.
  Exception: a VM with an ISO from `media` still in its CD-ROM drive; a read of that drive blocks until the NAS is
  back, and starting or migrating that VM waits for the storage. Eject installation ISOs after the installation.
- **Installations wait**: creating a VM from `media:import`, a container from `media:vztmpl` or booting an ISO
  fails with the module's message (OpenTofu) or the workflow's refusal (disposable VMs); no node-local fallback.
  Plans of `pve-media` downloads stop at the precondition.
- **Proxmox itself**: `pvestatd` shows `media` as inactive (a question mark in the interface); the mount is a hard
  NFS mount, so a process already reading a file waits instead of getting a truncated image. Nothing needs to be
  done when the NAS returns.

## Failure domain

`backup-pool` is a single 1 TB USB disk, explicitly not resilient (TASK-065). Losing it loses every file on `media`
but nothing irreplaceable: every image in `pve-media` comes from a published URL with its checksum (after a new disk,
a plan should show the missing files as to be downloaded again; check it before applying), the Home Assistant OS image comes from
`make home-assistant-image`, and snippets must live in Git. Files copied by hand without a public origin are the
exception: keep their source (the vendor's download page, the checksum) recorded. `media` is never a backup target.

## Checklist for the lead (in order)

All live steps from the workstation, credentials from the store; nothing here was run by the worker.

1. NAS: `make truenas-storage-plan` shows `backup-pool/media` and its NFS share unchanged (TASK-065); on one node,
   `showmount -e 192.168.0.13` lists `/mnt/backup-pool/media` for the node's address.
2. Decide the registration way (above) and grant the privileges; check them with
   `pvesh get /access/permissions --path /storage/media` for the automation token.
3. `cp terraform/stacks/pve-media/terraform.tfvars.example terraform/stacks/pve-media/terraform.tfvars` and review
   the images.
4. `make pve-media-check` (offline).
5. Way 2 only: `pvesm add nfs media …` as root on one node, then the import through
   `scripts/secrets.py run /pve-management -- …` with `MGMT_INPUT_SOURCE=env`.
6. `scripts/secrets.py run /pve-management -- make pve-media-plan MGMT_INPUT_SOURCE=env PVE_MEDIA_NEW_STATE=yes`:
   expect `proxmox_storage_nfs.media` created (way 1) or unchanged (way 2) and one download per image on
   `pve-management`; nothing destroyed. Record the plan summary.
7. `scripts/secrets.py run /pve-management -- make pve-media-apply MGMT_INPUT_SOURCE=env PVE_MEDIA_APPLY_APPROVED=yes PVE_MEDIA_PLAN_SHA256=<sha>`.
8. On each node: `pvesm status --storage media` is `active`; `pvesm list media` shows the same files everywhere.
9. `make home-assistant-image HOME_ASSISTANT_IMAGE_APPROVED=yes`: `imported: media:import/haos_ova-18.4.qcow2`
   (or `already there`).
10. Home Assistant plan with the private `terraform.tfvars` (rename a set `image_datastore` to `media_datastore`, or
    drop it): `make home-assistant-plan …` shows **no changes**.
11. `make disposable-vm-up …` then `make disposable-vm-down …`: the preflight shows `media_storage: true` and the
    image `media:import/debian-13-genericcloud-amd64-20261116-2664.qcow2`. Regenerate the plan fixture with
    `tests/fixtures/disposable-vm/make-root-plan.sh` (needs the doku-tofu-modules source) and commit it if it differs.
12. `scripts/secrets.py run /pve-management -- make media-audit MGMT_INPUT_SOURCE=env MEDIA_AUDIT_CHECKSUM=yes`;
    store the output under `.local/` and record the summary in TASK-067.
13. For each local copy the audit marks removable: the operator's go per file, then `pvesm free <volid>` on its node;
    record it. Leave every live root's own download in place (migration notes).
