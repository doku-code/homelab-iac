---
title: Network boot for Proxmox installations
description: 'The network boot service (TFTP and HTTP, no DHCP): deployment, publishing a Proxmox VE release, the DHCP entry of one machine, what happens when a part is down, and the safe first boot of a machine with an old disk.'
published: true
tags:
- guide
- current
- proxmox
- bare-metal
- pxe
editor: markdown
date: '2027-01-01T00:00:00.000Z'
dateCreated: '2027-01-01T00:00:00.000Z'
---

# Network boot for Proxmox installations

> **ID:** GUIDE-network-provisioning · **Type:** guide · **Status:** current · **Updated:** 2027-01-01 · **Source:** Homelab/homelab-iac · commit [129e93d7f012](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/129e93d7f012a62af73b9bb2c5615cf53b271b6c/docs/guides/network-provisioning.md) · `docs/guides/network-provisioning.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/guides/network-provisioning.md)
>
> **Related:** [Install Proxmox VE by hand from the official ISO](/docs/guides/operator-manual-proxmox-install) · [Proxmox VE automated installation](/docs/guides/proxmox-ve-automated-installation) · [Beelink mini PC (`pve-rack`, former `pve-infra`): operator procedure, phases A to M](/docs/guides/operator-procedure-pve-rack) · [ThinkStation P340 Tiny with Intel AMT: operator procedure, phases A to M](/docs/guides/operator-procedure-p340-amt)

A machine's UEFI firmware asks DHCP for an address, loads iPXE over TFTP, and iPXE shows a menu with the official
Proxmox VE installer. **Nothing in the menu erases anything by itself**, no entry starts alone, and there is no automated
installation in it yet.

```text
firmware -> DHCP (pfSense: address, next server, file) -> TFTP snponly.efi, autoexec.ipxe
         -> HTTP boot.ipxe (the menu, on the VM) -> HTTP /catalog (kernel, initrd, image: Garage, read-only key)
```

| Part | Where | Owner |
|---|---|---|
| VM `infra-provisioning-01` | pve-core, outside k3s | `terraform/stacks/provisioning` |
| TFTP, HTTP, menu, firewall | the VM | `ansible/roles/provisioning` |
| Images | Garage's bucket `boot-images`; the VM's key only reads it | `services/garage/buckets.yaml` |
| Boot files | the official ISO prepared by Proxmox's own tool (`prepare-iso --pxe`) | the `release` stage of `doku_proxmox_bootstrap` |
| DHCP | pfSense; this VM never answers DHCP | the operator |

Everything served is public on the LAN over plain HTTP: no answer file, password or key goes there.

## Deploy

```sh
scripts/secrets.py run /garage -- make garage-buckets-plan       # the bucket boot-images and its two keys
scripts/secrets.py run /garage -- make garage-buckets-apply GARAGE_APPLY_APPROVED=yes
make provisioning-plan PROVISIONING_ALLOCATION_REVIEWED=yes PROVISIONING_NEW_STATE=yes MGMT_INPUT_SOURCE=...
make provisioning-apply PROVISIONING_APPLY_APPROVED=yes PROVISIONING_PLAN_SHA256=... MGMT_INPUT_SOURCE=...
make provisioning-hostkeys
scripts/secrets.py run /provisioning -- make provisioning-configure PROVISIONING_CONFIGURE_APPROVED=yes
```

## Publish a Proxmox VE release

Prepare it once per release, then copy it. Both sides check the SHA-256; a published release is never changed.

```sh
PYTHONPATH=tools/doku_proxmox_bootstrap/src .venv/bin/python -m doku_proxmox_bootstrap release \
  --settings services/proxmox-install/settings.yaml --workdir .local/proxmox-install/pxe --source-iso <official ISO>
scripts/secrets.py run /provisioning -- make provisioning-publish PROVISIONING_PUBLISH_APPROVED=yes
make provisioning-status
```

If publishing stops partway, run it again to the end, then `make provisioning-status`, before starting any machine.
The menu's release is `provisioning_proxmox_release` in the role's defaults.

## DHCP: one machine at a time

pfSense (ISC DHCP) offers network boot in a **static mapping**, so only the named machine gets it. Services > DHCP Server
> LAN > DHCP Static Mappings > Add:

| Field | Value |
|---|---|
| MAC Address | the machine's onboard card |
| IP Address | the machine's own reserved address |
| Hostname | its name |
| Network Booting > Enable | checked |
| Next Server | the VM's address |
| UEFI 64 bit File Name | `snponly.efi` |

Leave the other fields empty, save, apply. Nobody else's DHCP answer changes. iPXE runs `autoexec.ipxe` from the TFTP
server before it looks at the file name again, so it does not load itself in a loop. **Rollback:** delete the mapping,
apply. Remove it after the installation too.

Changing pfSense is the operator's decision, each time.

## The machine

- UEFI only, **Secure Boot off**, IPv4 network boot on, at least 10 GB of memory: the whole image is held in
  memory, and the installer stopped at 6 and 7 GB in the test, and started at 9 ("Initramfs unpacking failed: write error").
- After the installation, put the disk before the network in the boot order.
- **A machine whose old disk must not start on this network:** the firmware starts the next boot entry when network boot
  fails, which can be that disk. Before connecting the cable, turn the disk's entry off in the firmware and restart once
  without the cable: the old system must not start. If it does, disconnect the disk for the first test. In the menu, do
  not choose **Leave**.

## Hardware discovery

The menu's first entry loads the stock Debian live system whole into memory (tested with 6 GB), runs the project's collector
and sends the observation to the VM. It writes to no disk. The screen shows `DISCOVERY SENT` and a digest
(Alt+F8 brings it back).

```sh
make provisioning-live-release        # once per Debian release, before publishing
make provisioning-observations        # brings them to .local/ and checks each one
```

An observation is a claim: anyone on the LAN can send one, and nothing acts on it by itself. Compare its identity with
the machine's label, then copy it to `.local/proxmox-install/<device>/observation.json`. From there the existing steps
apply: the NetBox plan (`make netbox-repurpose`, shown before it is applied) and the installation plan. The VM keeps at
most 200 and never replaces one.

## When a part is down

| Down | Effect |
|---|---|
| The VM, or TFTP | network boot fails; the firmware goes to its next entry. Installed machines start from their disk |
| TrueNAS or Garage | the menu still shows; loading the installer fails with a message and returns to the menu |
| A download stops | the same: nothing starts half-loaded |
| A restart after an installation | the menu waits; it never installs again by itself |

The VM holds no data and has no backup: it is rebuilt with the commands above. Nothing in production needs it.

## Later

- The automated installation (an approved plan, its answer delivered to one machine) is not in the menu: #1107, #1237.
- The same service from one laptop for a full rebuild: the role names no physical host; the addresses and the catalogue
  are variables. Not built (#1291).
