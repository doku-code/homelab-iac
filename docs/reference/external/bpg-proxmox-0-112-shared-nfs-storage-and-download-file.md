---
id: REF-bpg-proxmox-0-112-shared-nfs-storage-and-download-file
title: "bpg/proxmox 0.112.0: NFS storage, download_file and datastores on Proxmox VE 9.2"
summary: proxmox_storage_nfs, proxmox_download_file and proxmox_datastores in provider 0.112.0, their replacement and checksum behaviour, mock limits, and the Proxmox privileges they need
type: api-reference
status: current
importance: 3
technology: bpg/proxmox OpenTofu provider, Proxmox VE storage API
version: bpg/proxmox 0.112.0 (the version pinned by every root); Proxmox VE 9.2; OpenTofu 1.13.9
source: provider schema (`tofu providers schema -json` of 0.112.0), mocked tofu test runs in terraform/stacks/pve-media (2026-12-04); Proxmox privileges from the PVE API's permission rules as known to the author, not yet checked against the cluster
source_authority: official
verified: 2026-12-04
created: 2026-12-04
updated: 2026-12-04
tags: [reference, external, proxmox, opentofu, storage]
related_tasks: [TASK-067]
related_milestones: [M023]
related_implementations: []
---
# bpg/proxmox 0.112.0: NFS storage, download_file and datastores

## Purpose

What [TASK-067](../../../tasks/TASK-067-shared-proxmox-installation-media-on-truenas-nfs-storage-on.md) relies on when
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

`terraform/stacks/pve-media/main.tf` (storage, downloads) and `terraform/modules/media-datastore/main.tf` (usability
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

## Proxmox privileges (to verify with `/access/permissions` before the first apply)

| Operation | Privilege | Path |
|---|---|---|
| Create the storage definition | `Datastore.Allocate` | `/storage` |
| Read, update or delete the definition (refresh) | `Datastore.Allocate` | `/storage/media` |
| List the storage and its content, use a file for a guest (CD-ROM, `import_from`, LXC template) | `Datastore.Audit` (or `Datastore.AllocateSpace`) | `/storage/media` |
| Download into it (`download-url`) | `Datastore.AllocateTemplate` | `/storage/media` |
| … and probe the network from the node | `Sys.AccessNetwork` (or `Sys.Modify` on `/`) | `/nodes/<download node>` |
| Delete a file (not used by any root; a destroy) | `Datastore.Allocate` | `/storage/media` |

## Verification

`make pve-media-check` (offline, mocked). Live behaviour (registration, download, privileges) is verified by the
lead's checklist in the [installation media guide](../../guides/proxmox-installation-media.md).

## Sources

- Provider schema printed by `tofu providers schema -json` for `registry.opentofu.org/bpg/proxmox` 0.112.0.
- Proxmox VE API viewer (`/api2/json` permission rules of `POST /storage`, `GET /storage/{storage}`,
  `POST /nodes/{node}/storage/{storage}/download-url`).
