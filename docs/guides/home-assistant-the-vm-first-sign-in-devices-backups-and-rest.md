---
title: Home Assistant
description: 'Operate home-assistant-01: how it was built, the owner''s first steps, Matter, Govee, WLED and Apple Home, backups and how to restore'
published: true
tags:
- guide
- current
- home-assistant
- smart-home
editor: markdown
date: '2026-11-30T00:00:00.000Z'
dateCreated: '2026-11-30T00:00:00.000Z'
---

# Home Assistant

> **ID:** GUIDE-home-assistant-the-vm-first-sign-in-devices-backups-and-rest · **Type:** guide · **Status:** current · **Updated:** 2026-11-30 · [Source](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/guides/home-assistant-the-vm-first-sign-in-devices-backups-and-rest.md)

`home-assistant-01` is the home automation hub: VM 390 on `pve-management`, Home Assistant OS, at
`192.168.0.91`.

| Address | Path | Use |
|---|---|---|
| <https://homeassistant.doku-lab.net> | Traefik on k3s, the platform's certificate, LAN only | Every day, and in the companion app |
| <http://homeassistant.home.arpa> or `http://192.168.0.91` | Straight to the VM | When the cluster is down |

Home Assistant 2026.11 serves on port 80; the usual port 8123 still answers and redirects there.

The `doku-lab.net` name answers "400 Bad Request" until Home Assistant trusts the ingress. Since 2026.11 this is
set only in its own settings (an `http:` block in `configuration.yaml` is ignored), by an administrator:
Settings > System > Network > HTTP server: turn on "X-Forwarded-For" and enter the trusted proxies
`192.168.0.40`, `192.168.0.41` and `192.168.0.42` (the three k3s servers). Home Assistant restarts; open it again
and confirm the change within 5 minutes, or it goes back. Add an address there if a fourth server joins.

**To do once (since 2026-12-01):** add `192.168.0.72` and `192.168.0.73`, the two edge proxy containers
([ADR-020](/docs/decisions/adr-020-recovery-critical-services-run-on-their-own-guests-outside-k)), to the same
list and keep the three servers for now. The name then moves from the cluster to the edge pair like the other
names outside k3s (the two lines are described in `ansible/vars/edge.yml`), and answers while the cluster is down.

It is outside k3s on purpose. Lights and Apple Home keep working while the application platform is under
maintenance: at run time the VM needs only its own disk, the LAN and (for updates and cloud integrations) the
internet. Its database is the built-in SQLite recorder on the VM's disk.

## What is in Git and what is not

| In Git | Not in Git: lives on the VM's disk |
|---|---|
| The VM (`terraform/stacks/home-assistant`): 2 cores, 4 GiB without ballooning, 64 GiB on `local-lvm`, UEFI without Secure Boot, q35, VirtIO, guest agent, starts with the host, protected against deletion | Everything Home Assistant holds: accounts, devices, automations, history, add-ons |
| The image it was created from: Home Assistant OS 18.4, SHA256 in the `Makefile` | The versions it runs today: it updates itself (Settings > System > Updates) |
| Its fixed address, DNS answer, Homepage card, availability probe and NetBox record | Pairing codes, tokens and the backup encryption key: never in Git |

The image version is used once. Raising `HAOS_VERSION` later changes nothing on the running VM, and the root
refuses to destroy it (`prevent_destroy`). Never rebuild the VM to update Home Assistant.

## Operate

| Need | Command |
|---|---|
| Address, resolvers and IPv6 state as the guest reports them | `make home-assistant-status` |
| Offline checks | `make home-assistant-check` |
| Set the fixed address again (after a restore to a fresh VM) | `make home-assistant-network HOME_ASSISTANT_NETWORK_APPROVED=yes` |
| A command inside the guest, from `pve-management` | `qm guest exec 390 -- ha info` (`ha core logs`, `ha supervisor logs`, `ha backups list`) |

A first deployment is four steps, listed above the targets in the `Makefile`: image, plan, apply, network.
`scripts/haos-image.sh` downloads the release asset on the node, compares its SHA256 with the pinned one and
only then unpacks it (Proxmox cannot unpack `.xz`). `scripts/haos-network.sh` sets the address with Home
Assistant's own `ha network update` through the guest agent, after the first-boot downloads are done.

The port has no Proxmox firewall in front of it: HomeKit, Matter and WLED find each other by multicast (mDNS,
IPv6 link-local). Do not move the VM to an isolated VLAN without an mDNS and IPv6 plan.

No Authentik sign-in (exception to ADR-017): Home Assistant has no OpenID Connect login of its own and the
companion app and Apple Home talk to it directly. It uses its own accounts; turn on two-factor authentication in
the owner's profile. Its route accepts the LAN only (`admin-lan`): it is not reachable from the internet.

## First steps for the owner

Nothing below was done by automation: no account, pairing or device exists yet.

1. **Owner account.** Open <http://homeassistant.home.arpa> (the other name works after the next step), choose "Create my smart home", create the
   account, set the home's location and time zone. Then profile > Security > enable multi-factor authentication.
2. **The `doku-lab.net` name.** Trust the ingress as described at the top of this page, then use
   <https://homeassistant.doku-lab.net>.
3. **iPhone.** Install "Home Assistant" from the App Store on the home Wi-Fi; it finds the server by itself.
   Sign in with the owner account and allow local network access and notifications.
4. **Backups.** Settings > System > Backups > set up automatic backups; download the emergency kit (the
   encryption key) and keep it in the password manager. See "Backups and restore".
5. **Matter, only if the bulbs support it.** Read the model on the box or in the Govee app and check it in
   Govee's Matter list. If it does: Settings > Devices & services > Add integration > Matter; accept the
   Matter Server add-on. The Matter Server runs on this VM, never in k3s.
6. **First Govee bulb.** In order of preference:
   - Matter over Wi-Fi (if step 5 applies): in the Govee app, put the bulb in Matter pairing mode, then in the
     Home Assistant app: Settings > Devices & services > Add device > Add Matter device, scan the code. The
     phone must be on the same 2.4 GHz-capable Wi-Fi as the bulb.
   - Otherwise "Govee lights local": in the Govee app, open the bulb's settings and turn on "LAN Control" (only
     some models have it), then Add integration > Govee lights local.
   - Otherwise it stays in the Govee app. A cloud integration would need an unofficial component; none is
     installed, by decision.
7. **The five other bulbs.** Same path as the first, one at a time; name each and give it an area as it appears.
8. **WLED.** Power the rack controller; Home Assistant shows it under Settings > Devices & services as
   "Discovered" > Add. If not, Add integration > WLED and enter its address. This changes nothing on the
   controller.
9. **Apple Home.** Add integration > HomeKit Bridge, choose the domains to expose (start with `light`), then scan
   the code from the notification with the Home app on the iPhone. Do not expose through the bridge a bulb that
   is also added to Apple Home directly by Matter: pick one path per device.
10. **Apple TV as home hub.** On the Apple TV: Settings > Users and Accounts > the default user is signed in to the
   same Apple Account; Settings > AirPlay and HomeKit shows the home. In the Home app: Home Settings > Home Hubs &
   Bridges lists the Apple TV as "Connected". The hub is what makes Siri and automations work away from home.

## Backups and restore

State on 2026-11-30: **the VM has no backup yet.**

- The cluster has no Proxmox Backup Server storage and no backup job (backups are M012, not started), so there
  was no schedule to add the VM to. When that exists, VM 390 joins it like any other guest: its disk has
  `backup=1` and the guest agent freezes the filesystem for a consistent copy.
- Home Assistant's own backups are the owner's step 4 above. They are written to the VM's disk; a copy outside
  the VM needs a share: Settings > System > Storage > Add network storage, usage "Backup", then choose it as a
  backup location. No share was created for it on the NAS.

Restore Home Assistant's own backup: on a fresh Home Assistant OS VM, the first page offers "Restore from
backup"; upload the file and give the encryption key from the emergency kit. To get that fresh VM: restore VM 390
from a Proxmox backup when one exists, or create it again from this root (the four deployment steps; the old
state file is set aside first, and only when VM 390 is really gone).
