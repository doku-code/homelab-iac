---
title: doku.infra.internal_resolvers
description: ''
published: true
tags: []
editor: markdown
---

# doku.infra.internal_resolvers

> **Source:** doku-automation/doku-ansible-collection · commit [564e51068237](https://git.doku-lab.net/doku-automation/doku-ansible-collection/src/commit/564e5106823730ea4cbc12ceb0dc5ca0fc299b05/roles/internal_resolvers/README.md) · `roles/internal_resolvers/README.md` · [on v0.2.0](https://git.doku-lab.net/doku-automation/doku-ansible-collection/src/tag/v0.2.0/roles/internal_resolvers/README.md)

Makes your internal DNS servers the only resolvers of a static, systemd-networkd managed link, with a drop-in
for the unit that configures the interface of the default route (an empty `DNS=` resets the unit's list; the search
domain stays). It then reloads systemd-networkd and checks that the link keeps its addresses and default route and
that no other server is listed anywhere.

With every listed server down, the host resolves no name at all.

It changes nothing on a host where systemd-networkd is not active. It refuses, before any change, a host of an
excluded group, a host that is one of the servers, an empty list or a server that is not a private (RFC 1918) IPv4
address, a link without a `.network` file and a link configured by DHCPv4. Privilege escalation is left to the play.

## Variables

| Variable | Default | Description |
| --- | --- | --- |
| `internal_resolvers_servers` | `[]` | Private (RFC 1918) IPv4 addresses of the resolvers, in order; they become the link's only DNS servers. Must not be empty when the role runs. |
| `internal_resolvers_excluded_groups` | `[]` | Inventory groups whose hosts the role refuses, for example the group of the resolvers themselves. Must be a list, not a plain string. |
| `internal_resolvers_header` | `Managed by Ansible (role internal_resolvers).` | Comment at the top of the drop-in, written as one `#` line per line of the value. |
| `internal_resolvers_network_dir` | `/etc/systemd/network` | Directory below which the drop-in directory `<unit>.network.d` is created. |
| `internal_resolvers_dropin` | `50-internal-resolvers.conf` | File name of the drop-in. |
| `internal_resolvers_owner` | `root` | Owner and group of the drop-in and its directory. |
| `internal_resolvers_wait_retries` | `10` | Tries of each check after the reload. |
| `internal_resolvers_wait_delay` | `1` | Seconds between the tries. |

## Example

```yaml
- name: Internal resolvers
  hosts: guests
  become: true
  roles:
    - role: doku.infra.internal_resolvers
      vars:
        # A list of the private (RFC 1918) IPv4 addresses of your resolvers, defined in your inventory.
        internal_resolvers_servers: "{{ site_internal_resolvers }}"
        internal_resolvers_excluded_groups: [resolvers]
        internal_resolvers_header: |-
          Managed by Ansible (role internal_resolvers).
          Local edits are overwritten.
```
