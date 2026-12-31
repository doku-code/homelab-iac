---
title: 'Proxmox VE 9: an NFS storage whose server stops answering'
description: Where Proxmox's storage code waits on a hard NFS mount whose server stalls or is unreachable, what create-subdirs and the nfs(5) options change; read in the source
published: true
tags:
- api-reference
- current
- reference
- external
- proxmox
- storage
- nfs
editor: markdown
date: '2026-12-31T00:00:00.000Z'
dateCreated: '2026-12-22T00:00:00.000Z'
---

# Proxmox VE 9: an NFS storage whose server stops answering

> **ID:** REF-proxmox-ve-9-nfs-storage-with-an-unresponsive-server · **Type:** api-reference · **Status:** current · **Updated:** 2026-12-31 · **Source:** Homelab/homelab-iac · commit [a6d847971a04](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/a6d847971a0425c3948225fa88e5ddddeb6fc52d/docs/reference/external/proxmox-ve-9-nfs-storage-with-an-unresponsive-server.md) · `docs/reference/external/proxmox-ve-9-nfs-storage-with-an-unresponsive-server.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/reference/external/proxmox-ve-9-nfs-storage-with-an-unresponsive-server.md)
>
> **Related:** [bpg/proxmox 0.112.0: NFS storage, download_file and datastores](/docs/reference/external/bpg-proxmox-0-112-shared-nfs-storage-and-download-file) · [Proxmox installation media on the shared storage `media`](/docs/guides/proxmox-installation-media)

## Purpose

What the Proxmox storage layer does with a `hard` NFS storage when the server is unreachable or stalls, read in the
source (#763). Read on 2026-12-22 at the head of each repository (git.proxmox.com, `blob_plain` of `HEAD`):

| Package (Debian changelog's head) | Files |
|---|---|
| `libpve-storage-perl` 9.1.26 | `src/PVE/Storage.pm` (`activate_storage`, `storage_info`), `src/PVE/Storage/NFSPlugin.pm`, `src/PVE/Storage/Plugin.pm` (`activate_storage`, `status`, `config_aware_base_mkdir`) |
| `libpve-common-perl` 9.2.16 | `src/PVE/Tools.pm` (`run_fork_with_timeout`, `df`) |
| `pve-manager` 9.3.1 | `PVE/Service/pvestatd.pm` (`update_status`, `update_storage_status`), `PVE/Service/pvedaemon.pm`, `PVE/Service/pveproxy.pm` |
| `qemu-server` 9.2.26 | `src/PVE/QemuConfig.pm` (`get_backup_volumes`), `src/PVE/VZDump/QemuServer.pm` |
| `nfs(5)` | man7.org, `soft`/`softerr`/`hard`, `softreval`, `timeo`, `retrans`, `intr` |

Read at the upstream head, **not verified against the installed version**. The cluster reports Proxmox VE 9.3.1 on
all five nodes (`pveversion`, read live on 2026-12-13: the [capacity investigation](/docs/investigations/infrastructure-capacity-workload-placement-and-agent-compute#evidence);
the inventory of 2026-11-16 still says 9.2.28). The installed `libpve-storage-perl` was not read: step 0 of the
guide's test on `pve-lab` compares the installed files with the lines below before anyone relies on them.

## Endpoint or function

**Activation** (`PVE::Storage::activate_storage`, called for every storage by `storage_info`, and for the storages of
a guest's volumes by start, migration and backup):

1. `storage_check_enabled`: a disabled storage, or one whose `nodes` leave this node out, stops here.
2. `check_connection` (NFS plugin): with `vers=4…` in the options, `rpcinfo -T tcp <server> nfs 4` with a 10 s timeout,
   and on failure a TCP connect to port 2049 with a 2 s timeout (`showmount -e` for NFSv3). Failure: `storage 'media'
   is not online`; nothing touches the mount. An NFS server whose daemon answers the null call while its disk hangs
   passes this check.
3. `NFSPlugin::activate_storage`: whether it is mounted is read from `/proc/mounts`; only when it is not, `mkpath` of
   the mount point (its comment: "only call mkpath when not mounted (avoid hang when NFS server is offline") and
   `mount -t nfs … -o <options>`, with no timeout of its own.
4. `Plugin::activate_storage`: `-d <path>` in a forked child with a 2 s timeout ("this path test may hang indefinitely
   on unresponsive mounts"); then, **unless `create-subdirs` is 0** (default 1), `File::Path::make_path` of each
   content directory (`template/iso`, `template/cache`, `import` for our content) **in the calling process, without a
   timeout**.

**Status** (`Plugin::status`): `PVE::Tools::df` in a forked child with a 2 s timeout. pve-common's comment: "NFS syscall
can't be interrupted, so alarm does not work ... Only SIGKILL can interrupt a pending NFS operation ... So fork()";
after the timeout the parent sends SIGKILL and waits for the child (`FIXME: hangs if $child doesn't exits?! (D
state)`). Since Linux 2.6.25 a hard NFS wait is killable (`nfs(5)`: `intr` is ignored), so the child ends.

## Request

What runs the activation of a storage: pvestatd for every storage every 10 s; each API call that lists a node's
storages; a guest's start, migration or backup for the storages of its volumes.

## Response

The storage is reported inactive (`active: 0`) when a check fails or times out; a step without a timeout waits.

**pvestatd**: every 10 s, one loop, each step in an `eval`: node, QEMU, LXC status, then `update_storage_status`
(`storage_info` of every storage: activation, then status), then the others. A step that blocks blocks the loop:
nothing more is broadcast by that node, and the web interface shows it grey with question marks.

**API**: listing a node's storages (`GET /nodes/{node}/storage`: the web interface's storage tree, `pvesm status`,
`make media-audit`, `scripts/pve-discover.py`) runs the same `storage_info` in a worker of pvedaemon or pveproxy; each
has 3 workers by default (`max_workers => 3`). Listing a storage's content (`…/storage/media/content`) reads the
directory in the worker.

**Backups**: `get_backup_volumes` leaves CD-ROM drives out, and vzdump activates only the volumes it backs up: a VM
with an ISO from the NFS storage in its drive is backed up without touching it.

## Known limitations

What follows for a stalled hard mount, inferred from the source and not observed:

- The `-d` check passes from the attribute cache, then `make_path` stats the content directories in the calling
  process: once the cache has expired (`acdirmin` 30 s, `acdirmax` 60 s by default), the stat goes to the server and
  waits, as long as the server stalls. In pvestatd, on every node that has the storage: the node turns grey. In an API
  worker: each call that lists the node's storages holds a worker, three such calls take all of a daemon's workers.
- With `create-subdirs 0`, step 4 is the forked `-d` only: the storage becomes inactive after 2 s at each activation
  and pvestatd goes on; nothing else in activation or status touches the mount in the calling process.
  **Refuted by the test of #788** (`pve-lab`, `pve-manager` 9.3.1, `libpve-storage-perl` 9.1.26): with the option,
  pvestatd hung 8.5 minutes in `newfstatat` on the mount point (an NFS getattr outside the 2 s guards), the node
  unknown, recovering by itself after the resume. The measurements and the candidates:
  [installation media guide, Mitigations](/docs/guides/proxmox-installation-media#mitigations-763-investigation-788-test-nothing-changed).
- Unreachable (no answer on 2049): a bounded wait, step 2 failing within about 12 s (10 s, then 2 s) at each activation, in pvestatd's cycle and in each API call that lists the node's storages; the storage is then inactive and nothing waits on the mount
  in Proxmox's own code. A process that opens a file under the mount still waits (hard).
- A VM with an ISO from the storage: its start (and migration) activates the storage, then QEMU opens the file:
  with a hard mount it waits until the server answers, with the VM's configuration lock held.

## Parameters

The storage option `create-subdirs` (default 1, above) and the mount options of `nfs(5)`:

- `hard` (default): requests are retried indefinitely; a process waits, killable by SIGKILL only.
- `soft` / `softerr`: a request fails after `retrans` retransmissions with EIO / ETIMEDOUT. "A so-called "soft" timeout
  can cause silent data corruption in certain cases. As such, use the soft or softerr option only when client
  responsiveness is more important than data integrity."
- `timeo` (deciseconds; TCP default 600) with linear backoff ("After each retransmission the timeout is increased by
  timeo up to the maximum of 600 seconds"); `retrans` (TCP default 2). With `soft`, a request fails after about
  `timeo × (1 + 2 + … + (retrans + 1))`: `timeo=600,retrans=2` 6 minutes, `timeo=100,retrans=2` 1 minute.
- `softreval`: serve paths and attributes from the cache when revalidation times out; with `hard`, uncached operations
  still wait.
- `ro`: refuses writes, including Proxmox's own downloads (`download-url`) and imports into the storage.
- Proxmox does not remount on a change of `options`: they apply at the next mount (after an unmount or a reboot).
  `create-subdirs` is read at each activation and applies at once.

## Usage example

`pvesm set <storage> --create-subdirs 0` (root on a node, cluster-wide); in OpenTofu:

`bpg/proxmox` 0.112.0's `proxmox_storage_nfs` has `create_subdirs` and `create_base_path`
([the provider's reference](/docs/reference/external/bpg-proxmox-0-112-shared-nfs-storage-and-download-file)).

## Verification

Read in the source only; the test on `pve-lab` in the
[installation media guide](/docs/guides/proxmox-installation-media#mitigations-763-investigation-788-test-nothing-changed)
replaced the inferences with observations (#788): the `create-subdirs 0` inference above did not hold.
