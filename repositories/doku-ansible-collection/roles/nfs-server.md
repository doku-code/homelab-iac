---
title: doku.infra.nfs_server
description: ''
published: true
tags: []
editor: markdown
---

# doku.infra.nfs_server

> **Source:** doku-automation/doku-ansible-collection · commit [564e51068237](https://git.doku-lab.net/doku-automation/doku-ansible-collection/src/commit/564e5106823730ea4cbc12ceb0dc5ca0fc299b05/roles/nfs_server/README.md) · `roles/nfs_server/README.md` · [on v0.2.0](https://git.doku-lab.net/doku-automation/doku-ansible-collection/src/tag/v0.2.0/roles/nfs_server/README.md)

NFSv4-only server for one dedicated data disk: creates (never re-formats) and mounts the filesystem, exports it
to a client list and, unless disabled, replaces `nftables.conf` with an allow-list for NFS. Refuses an empty client
list and catch-all entries before changing anything. Requires gathered facts; privilege escalation is left to the
play.

## Variables

| Variable | Default | Description |
| --- | --- | --- |
| `nfs_server_data_device` | required | Block device holding the exported filesystem, preferably a stable `/dev/disk/by-id/...` path. |
| `nfs_server_data_mount` | required | Mount point of the data filesystem; this path is exported. |
| `nfs_server_clients` | required | IPv4 addresses or CIDR ranges allowed to mount the export; used for the exports and the firewall. Must not be empty and must not contain an empty entry, a wildcard (`*`) or a catch-all range (`0.0.0.0/0`, `::/0`); the role fails before changing anything otherwise. |
| `nfs_server_debian_versions` | `["13"]` | Debian major versions the role accepts (integers are compared as strings). |
| `nfs_server_fstype` | `ext4` | Filesystem type created on and mounted from the data device. |
| `nfs_server_mount_options` | `defaults,noatime,discard` | Mount options of the data filesystem. |
| `nfs_server_export_options` | `rw,sync,no_subtree_check,root_squash` | Export options applied to every client. Use `no_root_squash` only for clients that must create root-owned directories, such as a Kubernetes NFS CSI driver. |
| `nfs_server_exports_file` | `/etc/exports.d/nfs_server.exports` | Exports drop-in file written by the role; its directory is created. |
| `nfs_server_exports_header` | `# Managed by Ansible (role nfs_server). Listed clients only.` | Comment lines written at the top of `nfs_server_exports_file`, without a trailing newline. Every line must start with `#`. |
| `nfs_server_nfs_conf_file` | `/etc/nfs.conf.d/10-nfs_server.conf` | nfs.conf drop-in that disables NFSv3 and enables NFSv4. |
| `nfs_server_manage_firewall` | `true` | Write `nfs_server_nftables_conf` and enable nftables. The file is replaced as a whole, so other rules in it are lost; disable this when the firewall is managed elsewhere. |
| `nfs_server_nftables_conf` | `/etc/nftables.conf` | nftables configuration file written when `nfs_server_manage_firewall` is true. |
| `nfs_server_firewall_header` | `# Managed by Ansible (role nfs_server). Own table only: NFS (2049) for the listed clients, nobody else.` | Comment lines written after the interpreter line of `nfs_server_nftables_conf`, without a trailing newline. Every line must start with `#`. |

## Example

```yaml
- name: Storage server
  hosts: storage
  become: true
  roles:
    - role: doku.infra.nfs_server
      vars:
        nfs_server_data_device: /dev/disk/by-id/example-data-disk
        nfs_server_data_mount: /export/data
        nfs_server_clients: [198.51.100.0/29]
```
