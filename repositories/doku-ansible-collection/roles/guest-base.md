---
title: doku.infra.guest_base
description: ''
published: true
tags: []
editor: markdown
---

# doku.infra.guest_base

> **Source:** doku-automation/doku-ansible-collection · commit [564e51068237](https://git.doku-lab.net/doku-automation/doku-ansible-collection/src/commit/564e5106823730ea4cbc12ceb0dc5ca0fc299b05/roles/guest_base/README.md) · `roles/guest_base/README.md` · [on v0.2.0](https://git.doku-lab.net/doku-automation/doku-ansible-collection/src/tag/v0.2.0/roles/guest_base/README.md)

Baseline for Linux and Windows virtual machine guests: packages and QEMU guest agent (Linux, with `become`),
host name (both). Requires gathered facts. A rename on Windows needs a reboot, which the role does not perform.

## Variables

| Variable | Default | Description |
| --- | --- | --- |
| `guest_base_hostname` | `{{ inventory_hostname }}` | Host name to set on the guest. |
| `guest_base_linux_packages` | `["ca-certificates", "curl", "git", "qemu-guest-agent", "unzip"]` | Packages to install on Linux guests. |
| `guest_base_linux_services` | `["qemu-guest-agent"]` | Services to enable and start on Linux guests; they must be provided by the installed packages. |

## Example

```yaml
- name: Guest baseline
  hosts: guests
  gather_facts: true
  roles:
    - role: doku.infra.guest_base
      vars:
        guest_base_hostname: example-guest
```
