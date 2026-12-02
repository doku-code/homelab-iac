---
title: Home Assistant
description: 'Operate home-assistant-01: how it was built, the owner''s steps, the Matter-first smart home (Govee bulbs by native Matter, WLED by HomeKit Bridge, Apple Home by multi-admin), backups and restore'
published: true
tags:
- guide
- current
- home-assistant
- smart-home
editor: markdown
date: '2026-12-02T00:00:00.000Z'
dateCreated: '2026-11-30T00:00:00.000Z'
---

# Home Assistant

> **ID:** GUIDE-home-assistant-the-vm-first-sign-in-devices-backups-and-rest · **Type:** guide · **Status:** current · **Updated:** 2026-12-02 · [Source](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/guides/home-assistant-the-vm-first-sign-in-devices-backups-and-rest.md)

`home-assistant-01` is the home automation hub: VM 390 on `pve-management`, Home Assistant OS, at
`192.168.0.91`.

| Address | Path | Use |
|---|---|---|
| <https://homeassistant.doku-lab.net> | The edge proxy pair, the platform's certificate, LAN only | Every day, and in the companion app |
| <http://homeassistant.home.arpa> or `http://192.168.0.91` | Straight to the VM | When the edge pair is down |

Home Assistant 2026.11 serves on port 80; the usual port 8123 still answers and redirects there.

The `doku-lab.net` name is served by the edge proxy pair
([ADR-020](/docs/decisions/adr-020-recovery-critical-services-run-on-their-own-guests-outside-k)), not by the
cluster. Home Assistant answers it only because it trusts the two edge containers: Settings > System > Network >
HTTP server, "X-Forwarded-For" on, trusted proxies `192.168.0.72` and `192.168.0.73` (set by the operator on
2026-12-02; the three k3s server addresses from before can be removed). Since 2026.11 this is set only there, by
an administrator (an `http:` block in `configuration.yaml` is ignored); confirm a change within 5 minutes or it
goes back. Without it the name answers "400 Bad Request".

It is outside k3s on purpose. Lights and Apple Home keep working while the application platform is under
maintenance or down: at run time the VM needs only its own disk and the LAN; the internet only for updates.
On 2026-12-02 the three k3s servers were stopped for twelve minutes and the name kept answering through the
edge pair. Its database is the built-in SQLite recorder on the VM's disk.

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
IPv6 link-local). Do not move the VM to an isolated VLAN without an mDNS and IPv6 plan (see "What is ready" under
"Smart home: Matter first").

No Authentik sign-in (exception to ADR-017): Home Assistant has no OpenID Connect login of its own and the
companion app and Apple Home talk to it directly. It uses its own accounts; turn on two-factor authentication in
the owner's profile. Its route accepts the LAN only (`admin-lan`): it is not reachable from the internet.

## First steps for the owner

Done by the owner: the account (onboarding finished), the trusted proxies. Still to do, in this order:

1. **Multi-factor authentication** on the owner's profile (profile > Security), if not on yet.
2. **iPhone.** Install "Home Assistant" from the App Store on the home Wi-Fi; it finds the server by itself.
   Sign in with the owner account and allow local network access, Bluetooth and notifications.
3. **Backups.** Settings > System > Backups > set up automatic backups; download the emergency kit (the
   encryption key) and keep it in the password manager. See "Backups and restore".
4. **Smart home devices**: the Matter-first steps in the next section.

## Smart home: Matter first

Decided by the operator on 2026-12-02: the six Govee RGBWW bulbs are Matter-certified and are controlled by
native Matter, locally, with no Govee account, cloud or extra service.

| Device | Into Home Assistant | Into Apple Home |
|---|---|---|
| The six Govee bulbs (Matter over Wi-Fi) | Matter, commissioned by the iPhone app from each bulb's own Matter QR code | Matter multi-admin: shared from Home Assistant; Apple Home becomes a second controller |
| The WLED rack controller and any other device without Matter | its own local integration (WLED: built in) | HomeKit Bridge, which lists only these |

Rules:

- **Nothing Govee-specific runs here**: no Govee account or API key, no Govee cloud integration, no Govee2MQTT,
  no MQTT broker, no "Govee lights local". Home Assistant's Matter Server talks to the bulbs over the LAN;
  neither Kubernetes nor the internet is in the path of turning a light on.
- **Matter before Govee Home, never the reverse.** Govee's Matter FAQ: to use Matter and Govee Home together,
  the bulb must join Matter first; changing its Wi-Fi network in Govee Home turns Matter off, and the bulb must be
  reset and commissioned again. Govee Home stays optional, for firmware updates and Govee's own effects.
- **One path to Apple Home per device.** A bulb shared by Matter is never also exposed by HomeKit Bridge, or
  Apple Home shows it twice.
- **No Bluetooth on the VM.** The iPhone does the Bluetooth part of commissioning and hands the bulb to Home
  Assistant over the network; the VM has no USB or Bluetooth device and needs none.

### What is ready (checked 2026-12-02)

| Item | State |
|---|---|
| Matter Server app (official, `core_matter_server`) | installed 9.3.0, running, starts at boot, Supervisor watchdog on, host network; controller started with 0 devices; device attestation certificates and the vendor list fetched from the Matter ledger |
| Matter integration | **not added yet** (owner's step 1 below): it needs an administrator in the interface |
| IPv6 on the VM | on (automatic). Link-local address only: the LAN has no IPv6 prefix (pfSense LAN: no IPv6 address, router advertisements off). Home Assistant's Matter page needs IPv6 enabled on the host, not internet IPv6 or DHCPv6 |
| IPv6 between hosts | the workstation reaches the VM's link-local address, 0 % loss |
| mDNS and multicast | from inside Home Assistant, a browse over IPv4 (224.0.0.251) and IPv6 (ff02::fb) gets answers from the Apple TV home hub and from Home Assistant itself on both |
| Path to the Wi-Fi | one flat LAN: the VM's bridge (no Proxmox firewall, unknown multicast flooded), the switch, the access points. No VLAN, no mDNS reflector |

Repeat the checks: `make home-assistant-status` (address and IPv6);
`qm guest exec 390 -- ha apps info core_matter_server` and `ha apps logs core_matter_server` on `pve-management`.

### Owner's steps

1. **Matter integration.** Settings > Devices & services: under "Discovered", Matter > Configure > Submit (it
   connects to the installed Matter Server app). If it is not listed: Add integration > Matter > Submit.
2. **Before the bulbs.** iPhone on the home Wi-Fi with its 2.4 GHz band available (the bulbs are 2.4 GHz only;
   not a guest network, no client isolation), Bluetooth on. Photograph each bulb's Matter QR code (on the bulb or
   its box) and keep the photos in Vaultwarden, never in Git: the code is needed to commission a bulb again after
   a reset.
3. **First bulb.** Screw it in and power it on; do not open Govee Home. Govee asks to finish within 15 minutes of
   first power-on (otherwise switch it off and on). In the Home Assistant app: Settings > Connectivity > Matter >
   Add device > "No. It's new." > scan the bulb's QR code > Add to Home Assistant. Name it and give it an area.
4. **The five other bulbs.** Same, one at a time.
5. **Share each bulb with Apple Home** (multi-admin). In the Home Assistant app: Settings > Connectivity > Matter
   > Devices > the bulb > Share device > Share device, then "Add to Apple Home". The device's menu > Manage
   fabrics then lists Home Assistant and Apple. Apple Home uses its own new code: the printed one works only for
   the first controller.
6. **WLED.** Power the rack controller; it appears under Settings > Devices & services > "Discovered" > Add.
   If not, Add integration > WLED and enter its address. This changes nothing on the controller.
7. **HomeKit Bridge for what has no Matter.** Add integration > HomeKit Bridge; then its Configure: inclusion
   mode "include" and pick the entities one by one (the WLED light, later other non-Matter devices). Do not
   include the whole `light` domain: it would bring the six bulbs and Apple Home would show them twice. Scan the
   bridge's code from the notification with the Home app.
8. **Apple TV as home hub.** On the Apple TV: Settings > Users and Accounts > the default user is signed in to the
   same Apple Account; Settings > AirPlay and HomeKit shows the home. In the Home app: Home Settings > Home Hubs &
   Bridges lists the Apple TV as "Connected". The hub runs Apple Home's automations and remote access; Home
   Assistant does not depend on it.
9. **Govee Home, optional.** Only after a bulb is in Matter: tap "+" in Govee Home with the phone on the same
   Wi-Fi, for firmware updates and effects. Never change the bulb's Wi-Fi from Govee Home.

### If something goes wrong

- **Commissioning stops after the bulb joined the Wi-Fi** (the app waits, then cannot reach the device): the
  bulb and the VM must see each other by mDNS and IPv6. Check the phone is on the main network, restart the
  Matter Server app, read its log. If it still fails, the next step is an IPv6 unique-local prefix with router
  advertisements on the pfSense LAN: a network change that needs the operator's go. It was not done because
  Matter over Wi-Fi does not require it.
- **A bulb must join again** (moved Wi-Fi, reset): factory-reset it as Govee's manual says for the model, then
  step 3 with its saved code, then step 5.
- **A bulb shows twice in Apple Home**: remove it from HomeKit Bridge's entities.
- **Firmware**: Home Assistant's Matter update entity checks the Matter ledger every 12 hours, but only vendors
  that publish there are updated that way; for the bulbs, Govee Home is the way (optional).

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
