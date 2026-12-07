---
title: 'bpg/proxmox 0.112.0: NFS storage, download_file and datastores'
description: proxmox_storage_nfs, proxmox_download_file and proxmox_datastores in provider 0.112.0, their replacement and checksum behaviour, mock limits, and the Proxmox privileges they need
published: true
tags:
- api-reference
- current
- reference
- external
- proxmox
- opentofu
- storage
editor: markdown
date: '2026-12-06T00:00:00.000Z'
dateCreated: '2026-12-04T00:00:00.000Z'
---

# bpg/proxmox 0.112.0: NFS storage, download_file and datastores

> **ID:** REF-bpg-proxmox-0-112-shared-nfs-storage-and-download-file · **Type:** api-reference · **Status:** current · **Updated:** 2026-12-06 · **Source:** Homelab/homelab-iac · commit [cac40ea26dbf](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/cac40ea26dbf7d46af5b638be101379021abfdc7/docs/reference/external/bpg-proxmox-0-112-shared-nfs-storage-and-download-file.md) · `docs/reference/external/bpg-proxmox-0-112-shared-nfs-storage-and-download-file.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/reference/external/bpg-proxmox-0-112-shared-nfs-storage-and-download-file.md)
>
> **Related:** [Proxmox hosts](/docs/guides/proxmox-hosts) · [TASK-067 — Shared Proxmox installation media on TrueNAS NFS: storage on every node, audit and consolidation, consumers](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-067-shared-proxmox-installation-media-on-truenas-nfs-storage-on.md) · [M023 — P0 storage: backup-pool, Proxmox Backup Server, shared installation media, Garage and centralized data services](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/milestones/M023-p0-storage-backup-pool-proxmox-backup-server-shared-installa.md)

## Purpose

What [TASK-067](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-067-shared-proxmox-installation-media-on-truenas-nfs-storage-on.md) relies on when
the root `terraform/stacks/pve-media` registers the shared storage `media` and downloads images into it.

## Endpoint or function

Resources and data sources of the provider (schema of 0.112.0), backed by the PVE storage API.

## Parameters

- `proxmox_storage_nfs` (alias `proxmox_virtual_environment_storage_nfs`): required `id`, `server`, `export`;
  optional `content` (set: `backup`, `images`, `import`, `iso`, `rootdir`, `snippets`, `vztmpl`), `nodes` (set),
  `options` (NFS mount options string), `disable`, `preallocation`, `create_base_path`, `create_subdirs`,
  `snapshot_as_volume_chain`, a `backups` block; `shared` is computed (an NFS storage is always shared).
- `proxmox_download_file` (alias `proxmox_virtual_environment_download_file`): the PVE `download-url` API.
  `content_type` is `iso`, `import` or `vztmpl`; `checksum` + `checksum_algorithm` (`md5` … `sha512`) are checked by
  Proxmox; `decompression_algorithm` is `gz`, `lzo`, `zst` or `bz2` (no `xz`: scripts/haos-image.sh unpacks Home
  Assistant OS itself). `overwrite` (default **true**) replaces the file when its size changed or the URL reports
  another size; `false` disables the size probing. `overwrite_unmanaged` (default false) refuses a file of the same
  name that the state does not own. `node_name`, `datastore_id`, `content_type`, `file_name` and `url` force
  replacement: changing the datastore of a live root's download destroys the old file and downloads again.
- `proxmox_datastores` (alias `proxmox_virtual_environment_datastores`): `node_name`, `filters` (`id`,
  `content_types`, `target`) and the list `datastores` (`id`, `type`, `active`, `enabled`, `shared`,
  `content_types`, space fields).
- `proxmox_file` / `proxmox_files`: one file or the files of a datastore on a node (computed size, volume ID).

## Request

`proxmox_storage_nfs` calls `POST /storage` (create), `GET`/`PUT`/`DELETE /storage/{storage}`.
`proxmox_download_file` calls `POST /nodes/{node}/storage/{storage}/download-url` and reads
`GET /nodes/{node}/storage/{storage}/content`. `proxmox_datastores` calls `GET /nodes/{node}/storage`.

## Response

`GET /nodes/{node}/storage` returns per storage `storage`, `type`, `content` (comma list), `active`, `enabled`,
`shared` and space fields, only for storages the token may audit. `download-url` returns a task ID; the provider
waits for the task (`upload_timeout`, default 600 s).

## Usage example

`terraform/stacks/pve-media-storage/main.tf` (the definition, imported, never applied), `terraform/stacks/pve-media/main.tf` (downloads) and `terraform/modules/media-datastore/main.tf` (usability
check with a caller precondition).

## Known limitations

- **Mocks.** `datastores` is an optional, non-computed attribute: `mock_provider` leaves it null, and OpenTofu 1.13
  refuses `override_data` for it ("Non-computed field `datastores` is not allowed to be overridden"). The module
  `terraform/modules/media-datastore` therefore takes the node's answer through a test-only variable (`observed`).
- **Expect failures.** A `tofu test` can expect the failure of a root's resource, variable, output or check, not of
  a module's output (`expect_failures` refuses `module.x.output.y`). The "media is unusable" error is therefore a
  precondition on the caller's resource, with the module's `message`.
- **Collisions.** The root's state lock serialises two runs of the same root; one root owns all files on `media`.
  Proxmox's download writes to a temporary name and renames after the checksum matched (pve-common's
  `download_file_from_url`, as understood, not observed here); it holds no cluster-wide lock, so two different
  owners of one file name would both download. That is why consumers reference volume IDs and never own a file.
- **Content type `import`.** Accepted for directory-based storages (dir, NFS, CIFS) by Proxmox VE 8.3 and later; the
  roots already use `local:import` on the installed 9.2. `images` and `rootdir` are deliberately not enabled on
  `media` (guest disks stay on NVMe, ADR-012).

## Proxmox privileges

Status: **read from the API documentation, not observed on the cluster.** Source: the `permissions` entry of each
call in the PVE API viewer's `apidoc.js` (Last-Modified 2026-11-25, Proxmox VE 9.2).

| Operation (API call) | Privilege | Path |
|---|---|---|
| Create the definition (`POST /storage`; the provider's create) | `Datastore.Allocate` | `/storage` |
| Update the definition (`PUT /storage/{storage}`) | `Datastore.Allocate` | `/storage` |
| Read one definition (`GET /storage/{storage}`; the provider's import and refresh) | `Datastore.Allocate` | `/storage/media` |
| List definitions (`GET /storage`), a node's storages (`GET /nodes/{node}/storage`, read by `proxmox_datastores`), a storage's content | `Datastore.Audit` or `Datastore.AllocateSpace` (entries without it are filtered out, no 403) | `/storage/media` |
| Download (`POST …/download-url`; `proxmox_download_file`) | `Datastore.AllocateTemplate`, and `Sys.AccessNetwork` on `/nodes/{node}` or `Sys.Audit`+`Sys.Modify` on `/` | `/storage/media` |
| Delete a file (`DELETE …/content/{volume}`; a destroy of `proxmox_download_file`) | `Datastore.Allocate` (backups: `Datastore.AllocateSpace` with `VM.Backup`) | `/storage/media` |

Recommendation: the steady token gets **`Datastore.Audit` and `Datastore.AllocateTemplate` on `/storage/media`** (a
custom role) and `Sys.AccessNetwork` on the download node; never `Datastore.Allocate` permanently (it allows deleting
every file on the storage). Consumers and the audit need `Datastore.Audit` only. Reading the definition through the
provider needs `Datastore.Allocate` on `/storage/media`: granted temporarily for the import and a reconciliation plan,
removed right after ([guide](/docs/guides/proxmox-installation-media)). `GET /storage` documents only `storage` in
its return schema; Proxmox returns the section's configuration too, which the read-only drift check uses when present.

Verify on the cluster (as root):

```
pvesh get /access/permissions --path /storage/media --userid 'tofu@pve!mgmt'
pvesh get /access/permissions --path /nodes/pve-management --userid 'tofu@pve!mgmt'
```

## Unverified until the live run (record the outcome here)

- **Import ID.** `tofu import proxmox_storage_nfs.media media` assumes the storage ID is the import ID (the provider's
  documentation for 0.112.0 was not checked against a live import).
- **Attributes after import.** The provider may read attributes the `pvesm add` command does not set
  (`create_base_path`, `create_subdirs`, `disable`, `preallocation`, `snapshot_as_volume_chain`, `backups`) and the
  first plan may show them as changes. Put the value the cluster reports into Git (the resource or
  `media-storage.json`), never change the cluster to match, and plan again until "No changes".
- **`GET /storage` fields.** Whether the index returns the configuration fields (server, export, options, nodes) to a
  token with `Datastore.Audit` only; without them the drift check compares only the per-node fields.
- **No overwrite.** That `download-url` refuses to replace an existing file of the same name with
  `overwrite = false` and `overwrite_unmanaged = false` (the provider checks before the call; observed behaviour not
  recorded).
- **NFSv4 mount.** That every node mounts with `vers=4.2` against TrueNAS (NFSv3 and NFSv4 enabled, no Kerberos):
  `findmnt -no OPTIONS /mnt/pve/media` on each node.
- The privileges table above (documentation, not observed).

## Verification

`make pve-media-check` (offline, mocked). Live behaviour (registration, download, privileges) is verified by the
lead's checklist in the [installation media guide](/docs/guides/proxmox-installation-media).

## Sources

- Provider schema printed by `tofu providers schema -json` for `registry.opentofu.org/bpg/proxmox` 0.112.0.
- Proxmox VE API viewer, `apidoc.js` (Last-Modified 2026-11-25): permission rules of `GET`/`POST /storage`,
  `GET`/`PUT /storage/{storage}`, `GET /nodes/{node}/storage`, `GET`/`DELETE …/content`, `POST …/download-url`.

## Changing the datastore of an existing guest

Read in the provider's source at tag v0.112.0 (`proxmoxtf/resource/vm/vm.go`, `vm/disk/schema.go`,
`container/container.go`, 2026-12-06), not observed on the cluster:

- `proxmox_virtual_environment_vm`, `disk.datastore_id` (default `local-lvm`) is not `ForceNew`. A change is an
  update in place: `vmPlanDiskLocationAndSizeChanges` queues a `move_disk` (`delete` of the original) for a disk the
  VM owns and sets `shutdownForDisksRequired`; `vmUpdate` powers the VM off first, or fails with "move disks
  between datastores" when `reboot_after_update = false` forbids it (every root of this repository sets it).
- `initialization.datastore_id` (default `local-lvm`) is not `ForceNew` either. On a change `vmUpdate` powers the
  VM off, deletes the cloud-init drive and creates `<datastore>:cloudinit` again.
- `proxmox_virtual_environment_container`, `disk.datastore_id` (default `local`) **is `ForceNew`**: a change
  replaces the container (destroy, create from the template).

Consequence for the roots: a `disk_datastore` that differs from the live storage shows in the plan as an in-place
update of a VM's `disk[*].datastore_id` or `initialization[0].datastore_id`, or as `-/+` of a container. See
[Proxmox hosts](/docs/guides/proxmox-hosts).
