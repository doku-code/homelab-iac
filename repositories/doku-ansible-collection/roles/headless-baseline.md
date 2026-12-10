---
title: doku.infra.headless_baseline
description: ''
published: true
tags: []
editor: markdown
---

# doku.infra.headless_baseline

> **Source:** doku-automation/doku-ansible-collection · commit [564e51068237](https://git.doku-lab.net/doku-automation/doku-ansible-collection/src/commit/564e5106823730ea4cbc12ceb0dc5ca0fc299b05/roles/headless_baseline/README.md) · `roles/headless_baseline/README.md` · [on v0.2.0](https://git.doku-lab.net/doku-automation/doku-ansible-collection/src/tag/v0.2.0/roles/headless_baseline/README.md)

Refreshes apt, installs a short package list, sets the host name and enables services on a headless Debian
guest. Privilege escalation is left to the play.

## Variables

| Variable | Default | Description |
| --- | --- | --- |
| `headless_baseline_hostname` | `{{ inventory_hostname }}` | Host name to set on the guest. |
| `headless_baseline_packages` | `["ca-certificates", "curl", "python3", "qemu-guest-agent", "systemd-timesyncd"]` | Debian packages to install. |
| `headless_baseline_services` | `["qemu-guest-agent", "systemd-timesyncd"]` | systemd services to enable and start; they must be provided by the installed packages. |
| `headless_baseline_apt_cache_valid_time` | `0` | Maximum age in seconds of the apt cache before it is refreshed; `0` refreshes on every run. |

## Example

```yaml
- name: Baseline
  hosts: guests
  become: true
  roles:
    - role: doku.infra.headless_baseline
      vars:
        headless_baseline_apt_cache_valid_time: 3600
```
