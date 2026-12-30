---
title: Home Assistant
description: 'Operate home-assistant-01: how it was built, the owner''s steps, the Matter-first smart home (Govee bulbs by native Matter, Home Assistant the only controller), backups and restore'
published: true
tags:
- guide
- current
- home-assistant
- smart-home
editor: markdown
date: '2026-12-30T00:00:00.000Z'
dateCreated: '2026-11-30T00:00:00.000Z'
---

# Home Assistant

> **ID:** GUIDE-home-assistant-the-vm-first-sign-in-devices-backups-and-rest · **Type:** guide · **Status:** current · **Updated:** 2026-12-30 · **Source:** Homelab/homelab-iac · commit [bacfba4ae89c](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/bacfba4ae89cd2a957e22adb820313980b623cdb/docs/guides/home-assistant-the-vm-first-sign-in-devices-backups-and-rest.md) · `docs/guides/home-assistant-the-vm-first-sign-in-devices-backups-and-rest.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/guides/home-assistant-the-vm-first-sign-in-devices-backups-and-rest.md)
>
> **Related:** [TASK-040 — Home Assistant OS on pve-management: a dedicated VM for home automation](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-040-home-assistant-os-on-pve-management-a-dedicated-vm-for-home.md) · [ADR-011: k3s first, Argo CD for GitOps, Headlamp for administration](/docs/decisions/adr-011-k3s-first-argocd-headlamp) · [ADR-016: NetBox is the inventory and IPAM source of truth, populated from Git and read-only discovery](/docs/decisions/adr-016-netbox-is-the-inventory-and-ipam-source-of-truth-populated-f) · [ADR-017: Authentik is the single sign-on of the platform, declared in Git, never a bootstrap dependency](/docs/decisions/adr-017-authentik-is-the-single-sign-on-of-the-platform-declared-in)

`home-assistant-01` is the home automation hub: VM 390 on `pve-core`, disks on `core-vms` (since 2026-12-30, #1101; `pve-infra` from 2026-12-14, `pve-management` before), Home Assistant OS, at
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

It is outside k3s on purpose. The lights keep working while the application platform is under
maintenance or down: at run time the VM needs only its own disk and the LAN; the internet only for updates.
On 2026-12-02 the three k3s servers were stopped for twelve minutes and the name kept answering through the
edge pair. Its database is the built-in SQLite recorder on the VM's disk.

## What is in Git and what is not

| In Git | Not in Git: lives on the VM's disk |
|---|---|
| The VM (`terraform/stacks/home-assistant`): 2 cores, 4 GiB without ballooning, 64 GiB on `local-lvm`, UEFI without Secure Boot, q35, VirtIO, guest agent, starts with the host, protected against deletion | Everything Home Assistant holds: accounts, devices, automations, history, add-ons |
| The image it was created from: Home Assistant OS 18.4, SHA256 in the `Makefile` | The versions it runs today: it updates itself (Settings > System > Updates) |
| Its fixed address, DNS answer, Homepage card, availability probe and NetBox record | Pairing codes, tokens and the backup encryption key: never in Git |
| The lighting looks and automations (`services/home-assistant/packages/lighting.yaml`), copied to `/config/packages` by `make home-assistant-config` | Automations, scenes and dashboards made in the interface (`automations.yaml`, `.storage`) |

The image version is used once. Raising `HAOS_VERSION` later changes nothing on the running VM, and the root
refuses to destroy it (`prevent_destroy`). Never rebuild the VM to update Home Assistant.

## Operate

| Need | Command |
|---|---|
| Address, resolvers and IPv6 state as the guest reports them | `make home-assistant-status` |
| Offline checks | `make home-assistant-check` |
| Set the fixed address again (after a restore to a fresh VM) | `make home-assistant-network HOME_ASSISTANT_NETWORK_APPROVED=yes` |
| A command inside the guest, from `pve-core` | `qm guest exec 390 -- ha info` (`ha core logs`, `ha supervisor logs`, `ha backups list`) |

A first deployment is four steps, listed above the targets in the `Makefile`: image, plan, apply, network.
`scripts/haos-image.sh` downloads the release asset on the node, compares its SHA256 with the pinned one and
only then unpacks it (Proxmox cannot unpack `.xz`). `scripts/haos-network.sh` sets the address with Home
Assistant's own `ha network update` through the guest agent, after the first-boot downloads are done.

The port has no Proxmox firewall in front of it: Matter devices and WLED find each other by multicast (mDNS,
IPv6 link-local). Do not move the VM to an isolated VLAN without an mDNS and IPv6 plan (see "What is ready" under
"Smart home: Matter first").

No Authentik sign-in (exception to ADR-017): Home Assistant has no OpenID Connect login of its own and the
companion app talks to it directly. It uses its own accounts; turn on two-factor authentication in
the owner's profile. Its route accepts the LAN only (`admin-lan`): it is not reachable from the internet.

## First steps for the owner

Done by the owner: the account (onboarding finished), the trusted proxies, the companion app on two iPhones,
the Apple TV integration and the Matter integration (checked 2026-12-03). Still to do, in this order:

1. **Multi-factor authentication** on the owner's profile (profile > Security), if not on yet.
2. **Backups.** Settings > System > Backups > set up automatic backups; download the emergency kit (the
   encryption key) and keep it in the password manager. See "Backups and restore".
3. **Smart home devices**: the Matter-first steps in the next section; the Apple devices after it.

## Smart home: Matter first

Decided by the operator on 2026-12-02: the six Govee RGBWW bulbs are Matter-certified and are controlled by
native Matter, locally, with no Govee account, cloud or extra service. On 2026-12-03: **Home Assistant is the
only controller**; Apple Home is not used (no Matter sharing to it, no HomeKit Bridge). The iPhone runs the Home
Assistant app, which is the remote, the dashboard and the voice entry (Assist).

| Device | Into Home Assistant |
|---|---|
| The six Govee bulbs (Matter over Wi-Fi) | Matter, commissioned by the Home Assistant iPhone app from each bulb's own Matter QR code |
| The WLED rack controller (not built yet) and any other device without Matter | its own local integration (WLED: built in) |

Rules:

- **Nothing Govee-specific runs here**: no Govee account or API key, no Govee cloud integration, no Govee2MQTT,
  no MQTT broker, no "Govee lights local". Home Assistant's Matter Server talks to the bulbs over the LAN;
  neither Kubernetes nor the internet is in the path of turning a light on.
- **Matter before Govee Home, never the reverse.** Govee's Matter FAQ: to use Matter and Govee Home together,
  the bulb must join Matter first; changing its Wi-Fi network in Govee Home turns Matter off, and the bulb must be
  reset and commissioned again. Govee Home stays optional, for firmware updates and Govee's own effects.
- **One controller.** The bulbs join Home Assistant's Matter fabric only. Should another controller ever be
  wanted, Matter multi-admin adds it later from Home Assistant (device > Share device) without re-pairing.
- **No Bluetooth on the VM.** The iPhone does the Bluetooth part of commissioning and hands the bulb to Home
  Assistant over the network; the VM has no USB or Bluetooth device and needs none.

### What is ready (checked 2026-12-02)

| Item | State |
|---|---|
| Matter Server app (official, `core_matter_server`) | installed 9.3.0, running, starts at boot, Supervisor watchdog on, host network; controller started with 0 devices; device attestation certificates and the vendor list fetched from the Matter ledger |
| Matter integration | added by the owner (2026-12-03), 0 devices yet |
| IPv6 on the VM | on (automatic). Link-local address only: the LAN has no IPv6 prefix (pfSense LAN: no IPv6 address, router advertisements off). Home Assistant's Matter page needs IPv6 enabled on the host, not internet IPv6 or DHCPv6 |
| IPv6 between hosts | the workstation reaches the VM's link-local address, 0 % loss |
| mDNS and multicast | from inside Home Assistant, a browse over IPv4 (224.0.0.251) and IPv6 (ff02::fb) gets answers from the Apple TV and from Home Assistant itself on both |
| Path to the Wi-Fi | one flat LAN: the VM's bridge (no Proxmox firewall, unknown multicast flooded), the switch, the access points. No VLAN, no mDNS reflector |

Repeat the checks: `make home-assistant-status` (address and IPv6);
`qm guest exec 390 -- ha apps info core_matter_server` and `ha apps logs core_matter_server` on `pve-core`.

### Owner's steps

1. **Matter integration** (done 2026-12-03). For a new installation: Settings > Devices & services, under
   "Discovered", Matter > Configure > Submit; it connects to the installed Matter Server app.
2. **Before the bulbs.** iPhone on the home Wi-Fi with its 2.4 GHz band available (the bulbs are 2.4 GHz only;
   not a guest network, no client isolation), Bluetooth on. The phone talks to a new bulb over Bluetooth, gives
   it the Wi-Fi network and hands it to Home Assistant; after that the bulb and Home Assistant talk over Wi-Fi and
   the phone is no longer needed. Put a numbered sticker (1 to 6) on each bulb's base.
3. **Save each bulb's pairing code** (in Vaultwarden, never in Git): it is needed to pair a bulb again after a
   reset, and the print on the bulb is hard to reach once it is screwed in. Folder `Home/Matter` (a `/` nests
   folders); one Secure Note per bulb named `Matter · Govee bulb <n> · <room>`; a hidden field "Pairing code" with
   the 11 digits printed under the QR code (enough to pair without the QR), text fields "Model" and "Room", and a
   photo of the QR code as an attachment.
4. **First bulb.** Screw it in and power it on; do not open Govee Home. Govee asks to finish within 15 minutes of
   first power-on (otherwise switch it off and on). In the Home Assistant app: Settings > Connectivity > Matter >
   Add device > "No. It's new." > scan the bulb's QR code (or More options… and the 11 digits) > Add to Home
   Assistant. If iOS asks for an "Accessory Name", that name stays inside iOS: the bulb goes to Home Assistant,
   not to Apple Home. Then name it like its note (`Govee bulb <n>`) and give it an area.
5. **The five other bulbs.** Same, one at a time.
6. **Govee Home, optional.** Only after a bulb is in Matter: tap "+" in Govee Home with the phone on the same
   Wi-Fi, for firmware updates and effects. Never change the bulb's Wi-Fi from Govee Home.
7. **WLED, later** (the rack controller is not built yet). Once it is on the Wi-Fi, it appears under Settings >
   Devices & services > "Discovered" > Add; if not, Add integration > WLED and its address.

### If something goes wrong

- **Commissioning stops after the bulb joined the Wi-Fi** (the app waits, then cannot reach the device): the
  bulb and the VM must see each other by mDNS and IPv6. Check the phone is on the main network, restart the
  Matter Server app, read its log. If it still fails, the next step is an IPv6 unique-local prefix with router
  advertisements on the pfSense LAN: a network change that needs the operator's go. It was not done because
  Matter over Wi-Fi does not require it.
- **A bulb must join again** (moved Wi-Fi, reset): factory-reset it as Govee's manual says for the model, then
  step 4 with its saved code.
- **Firmware**: Home Assistant's Matter update entity checks the Matter ledger every 12 hours, but only vendors
  that publish there are updated that way; for the bulbs, Govee Home is the way (optional).

## Apple devices in Home Assistant

The Apple devices are integrated into Home Assistant directly, not through Apple Home (operator, 2026-12-03).
From inside Home Assistant, the only Apple device that announces itself on the LAN is the Apple TV "Salon"
(AirPlay and Companion protocol over IPv4 and IPv6); no HomePod, no Mac awake at the time of the check.

| Device | Integration | State 2026-12-03 | What it gives |
|---|---|---|---|
| Apple TV 4K (3rd generation), "Salon" | Apple TV (built in, local, found by mDNS) | added by the owner: a media player, a remote and a binary sensor; no error in the log | what plays and in which app, play/pause, power, app launch, remote keys; automations such as dimming the bulbs when a film starts |
| The two iPhones | Mobile App (the Home Assistant companion app) | both registered; 4 of their 67 entities enabled | presence, notifications (actionable), widgets, Control Center and Lock Screen controls, Siri Shortcuts and Assist by voice, Apple Watch, CarPlay |
| A Mac, later | the Home Assistant app for macOS (Mobile App) | not installed | same as an iPhone, plus the menu bar |
| A HomePod, later | Apple TV integration (media player) | none on the LAN | what plays, play/pause, volume |

Useful next steps, all in the interface:

- **iPhone sensors.** Settings > Devices & services > Mobile App > the phone > the disabled entities: enable
  what an automation needs (battery level and state, Focus, connection type, geocoded location); keep the rest
  off to spare the battery and the recorder. The app's own Settings > Companion App > Sensors lists the same.
- **Presence.** Each phone's `device_tracker` gives home or away (Settings > People: attach each phone to its
  person), which turns lights off when everyone has left.
- **Siri without Apple Home.** The Shortcuts app offers the Home Assistant app's actions (Assist, run a script,
  perform an action); a shortcut named for example "Movie time" then runs by voice through Siri and controls the
  bulbs through Home Assistant.
- **The Apple TV's address** (`.101`) comes from DHCP; the integration follows the device by its identifier and
  mDNS, not by the address, so no reservation is needed.
- **Thread.** The Apple TV can be a Thread border router only for Apple Home, and none is advertised on the LAN.
  The bulbs use Wi-Fi and need no Thread; a Thread device later would need a border router of Home
  Assistant's own (a Thread USB stick on the VM, a separate decision).

## Lighting

Since 2026-12-03 the lighting comes from Git: `services/home-assistant/packages/lighting.yaml`, a Home Assistant
package that `configuration.yaml` loads (`homeassistant: packages: !include_dir_named packages`, the previous file
kept as `configuration.yaml.before-packages`). Edit it in Git, never on the VM; automations made in the interface
stay in `automations.yaml` and are not touched.

Rules: the switch and the app always win (nothing turns on a light that is off, except the entrance on arrival
after dark, and nothing undoes a manual change); a few triggers (arrival, departure, sunset, the Apple TV), no
motion sensors; presence is `zone.home`, the number of people home, so nobody is named in Git; rooms are targeted
by area, so a new bulb follows its room's looks.

| Look (script) | Room | Light |
|---|---|---|
| Living room bright | living room | 100 %, 4000 K |
| Living room evening | living room | 60 %, 2700 K |
| Movie time | living room | 12 %, 2700 K |
| Bedroom focus | bedroom (the desk) | 100 %, 4500 K |
| Bedroom evening | bedroom | 45 %, 2700 K |
| Bedroom ambiance | bedroom | 15 %, warm amber |
| Good night | every light | the others fade out in 5 s, the bedroom in 30 s |

[//]: # (end of table)

| Automation | When | Guard |
|---|---|---|
| Welcome home | the number of people home goes up | between 30 min before sunset and 30 min after sunrise, the entrance off; it turns off after 15 min unless someone changed it |
| Nobody home | nobody home for 5 min | none: every light off |
| Evening | 30 min before sunset | someone home; only the living room lights already on turn warm, over 2 min |
| Movie | the Apple TV plays something other than music (3 s), pauses (5 s), stops (15 s) | in the dark with living room lights on; dims only those lights, 30 % on pause, back to the state before on stop |

The bulbs (Govee H6008) take 2700 to 6500 K; warmer looks use a colour. Deploy and check:

```
scripts/secrets.py run /home-assistant -- make home-assistant-config HOME_ASSISTANT_CONFIG_APPROVED=yes
scripts/secrets.py run /home-assistant -- make home-assistant-config-status
```

The push copies the packages through the guest agent, runs `ha core check`, then reloads scripts, automations and
helpers through the API with the token at `/home-assistant` (`HOME_ASSISTANT_TOKEN`). Only the first push, which
added the include line, restarted Core.

**Siri, without Apple Home**: in the Shortcuts app, a new shortcut > Add action > Home Assistant > "Run script" >
the look, and name the shortcut as it will be spoken ("Movie time", "Good night"). Assist in the app understands
"turn on Good night" and the lights by name and room.

**Known issue (2026-12-03): a Core restart can hang the VM.** The first push restarted Core; the old Core process
did not exit (a zombie in `io_ring_exit_work`, the kernel's io_uring teardown), the kernel reported an RCU stall
and every Docker command blocked: Home Assistant was down until the VM was reset (`qm reboot` could not finish,
`qm reset 390`; back in 35 s, all four bulbs reconnected, the recorder noted an unclean shutdown). Kernel
`6.18.58-haos`. If Settings > System > Restart or an update ever leaves the interface down for more than five
minutes and `qm guest exec 390 -- ha core info` times out, the same applies: `qm reset 390` on its node (`pve-core`).
Pushes now only reload; watch the next Home Assistant OS release notes.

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
