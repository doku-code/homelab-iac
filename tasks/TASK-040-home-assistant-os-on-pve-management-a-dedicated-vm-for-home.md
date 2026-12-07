---
id: TASK-040
title: "Home Assistant OS on pve-management: a dedicated VM for home automation"
summary: home-assistant-01 (VM 390, 192.168.0.91) from the pinned HAOS image, OpenTofu root, DNS name, Homepage, monitoring, NetBox
type: task
status: blocked
priority: medium
milestone: M010
created: 2026-11-30
updated: 2026-12-07
tags: [home-assistant, smart-home, pve-management]
depends_on: []
related: [GUIDE-home-assistant-the-vm-first-sign-in-devices-backups-and-rest]
related_decisions: [ADR-003, ADR-008, ADR-011, ADR-016, ADR-017]
related_implementations: [services/home-assistant/packages/lighting.yaml, scripts/home-assistant-config.py]
related_tests: [tests/home-assistant.py, terraform/stacks/home-assistant/tests/home-assistant.tftest.hcl]
tests_justification: ""
verification_commands: ["make home-assistant-check", "make dns-check", "make homepage-k3s-check", "make observability-check", "make netbox-check"]
evidence: []
program:
  repo: Homelab/homelab-iac
  stage: operational-verification
  agent: none
  ci: none
  blockers:
  - 'operator: API token at /home-assistant (names and rooms)'
  - 'operator: the owner''s steps of the guide (last bulbs, pairing codes in Vaultwarden; WLED once its controller is built)'
  - 'backups: Proxmox Backup Server is TASK-066 (merged, deployment under way) and the restore path TASK-070; operator, 2026-11-30: comes with the backup work (M012)'
  authorization: 'needs the operator: the API token at /home-assistant and the owner''s steps of the guide'
  workstream: Home Services
---

<!--
Task: the operational unit that guides an agent through one implementation step.
Create when: work spans a session boundary or needs explicit verification evidence.
Status vocabulary: planned | in-progress | blocked | completed | cancelled.
Rules:
- Never mark completed without evidence (command output, test result, commit).
- If a command failed, record the failure. If nothing was verified, write "not verified".
- Keep summaries proportional: a small task needs two factual sentences, not a log.
- A feature or fix ships with its tests in the project's test framework, written in this task and listed in
  `related_tests`. If no test is possible, say why in `tests_justification`; `harness check` refuses a completed
  task that has implementation paths but neither.
-->

# Home Assistant OS on pve-management: a dedicated VM for home automation

## Goal

One Home Assistant OS VM on `pve-management` as the home automation hub (Govee bulbs by Matter, later the WLED rack
controller), independent of k3s, the shared PostgreSQL, Argo CD and the secret store at run time.

## Context

- Roots to copy the shape from: `terraform/stacks/dns` (VM from an image, local state, plan/apply targets).
- Allocation convention: one decade of VMIDs and addresses per role (`services/netbox/inventory.yaml`, `ranges`).
- Guide: [Home Assistant](../docs/guides/home-assistant-the-vm-first-sign-in-devices-backups-and-rest.md).

## Decisions taken in this task

- VMID 390, `192.168.0.91`: the next free decade (390-399, .91-.99; .90 is reserved for VM 700).
- The image is `.qcow2.xz`, which Proxmox cannot unpack: `scripts/haos-image.sh` downloads it on the node,
  checks the release's SHA256, unpacks it into `local:import`; the root imports it with `import_from`.
- GitHub's "latest" release (18.5) has no generic x86-64 image; the stable channel for it is 18.4, which is pinned.
- No cloud-init on an appliance: the fixed address is set once with `ha network update` through the guest agent
  (`scripts/haos-network.sh`), not by a DHCP reservation on the router.
- The port has no Proxmox firewall (multicast discovery); no Authentik (no OpenID Connect in Home Assistant, the
  companion app connects directly).
- Two names: `homeassistant.doku-lab.net` through Traefik (LAN only, the operator's choice of 2026-11-30) and
  `homeassistant.home.arpa` straight to the VM, so the cluster is never needed to reach it.
- `prevent_destroy`, `protection` and `ignore_changes` on the image: the system updates itself, the VM is never
  rebuilt for an update. Renovate is not used in this repository; a newer `HAOS_VERSION` would not touch the VM.

## Acceptance criteria

- [x] VM 390 `home-assistant-01` on `pve-management` with the requested shape, created by a reviewed plan.
- [x] Home Assistant OS boots, Supervisor and Core healthy, guest agent answers, disk 64 GiB.
- [x] Fixed address, DNS answer, reachable on the name and the address.
- [x] IPv6 link-local and multicast discovery work from the VM.
- [x] NetBox record, offline tests, guide.
- [x] `homeassistant.doku-lab.net` answers through the edge proxy pair since 2026-12-02 (the owner trusts
      `192.168.0.72` and `.73` as proxies), also with the k3s cluster stopped.
- [x] Homepage card and availability probe live.
- [ ] Backups: none exists. The cluster has no Proxmox Backup Server storage or job (M012); Home Assistant's own
      backups need the owner account. Operator, 2026-11-30: not now, it comes with the backup work.
- [x] Matter-first design (operator, 2026-12-02): the six Govee bulbs by native Matter, nothing Govee-specific
      deployed. Operator, 2026-12-03: Home Assistant is the only controller, no Apple Home and no HomeKit Bridge;
      WLED waits until the controller is built.
      The official Matter Server app is installed and healthy; IPv6 and mDNS checked from the VM (guide).
- [x] Apple devices in Home Assistant, not Apple Home (operator, 2026-12-03): the Apple TV integration and the
      companion app on two iPhones, added by the owner; the Matter integration added.
- [x] Lighting from Git (operator's go, 2026-12-03): looks per room, welcome home, nobody home, evening and
      movie automations in a package, deployed by `make home-assistant-config`.
- [ ] Names and rooms: the bulbs and the Apple TV under short entity IDs (`light.entrance`,
      `media_player.living_room_apple_tv`, ...), the Salon area merged into Living Room, an Entrance area; needs
      the API token at `/home-assistant` (creating it was refused to the agent; the operator creates it).
- [ ] Owner's steps: backups, the bulbs' codes in Vaultwarden, commissioning of the six bulbs (guide, "Owner's steps"); WLED once the controller is built.

## Verification

```
make home-assistant-check
make dns-check homepage-k3s-check observability-check netbox-check
make home-assistant-status
```

## Tests

| Test file | Covers | Command | Result |
|-----------|--------|---------|--------|
| `terraform/stacks/home-assistant/tests/home-assistant.tftest.hcl` | VM shape, refusal of the old environment, of other hosts and ranges, of development builds | `make home-assistant-check` | 4 passed |
| `tests/home-assistant.py` | pinned version and checksum agree, verify-before-unpack, script and Make guards, DNS answer, probes and NetBox entries name the same address | `make home-assistant-check` | ok |

## Evidence

| Check | Result | Reference (commit / output / doc) | Date |
|-------|--------|-----------------------------------|------|
| Image | `haos_ova-18.4.qcow2.xz` matched SHA256 `756ec485…5dc02d` (GitHub release asset digest), imported as `local:import/haos_ova-18.4.qcow2` | `make home-assistant-image` | 2026-11-30 |
| Plan | 1 to add, 0 to change, 0 to destroy; NetBox: VMID 390 free | `make home-assistant-plan`, plan SHA256 `371c929e…109986` | 2026-11-30 |
| Apply | VM 390 created: ovmf, q35, 2 cores, 4096 MiB, balloon 0, scsi0 64G on local-lvm, onboot 1, protection 1, agent on | `qm config 390` | 2026-11-30 |
| System | Home Assistant OS 18.4, Supervisor 2026.11.0, Core 2026.11.3, supported, no unhealthy or unsupported reason; data disk 62.3 GB | `ha info`, `ha resolution info`, `ha host info` | 2026-11-30 |
| Network | static 192.168.0.91/24, gateway .1, resolvers .20 and 9.9.9.9; IPv6 link-local answers ping from the workstation | `make home-assistant-status` | 2026-11-30 |
| DNS | `homeassistant.home.arpa` answers 192.168.0.91 on .20, .70 and .71 | `make dns-configure`, `dig` | 2026-11-30 |
| HTTP | port 80: `/manifest.json` 200, `/api/states` 401 without a login, onboarding not done; port 8123 answers 307 to port 80 on the same name | `curl` | 2026-11-30 |
| Discovery | the VM receives mDNS answers from Apple devices on the LAN (`_airplay._tcp`, `_companion-link._tcp`); no `_wled._tcp` answer: the controller was not found | `resolvectl query -p mdns` in the guest | 2026-11-30 |
| NetBox | `home-assistant-01` active, role home-assistant, tag iac; plan 0 to create, 0 to update | `make netbox-plan` | 2026-11-30 |
| Homepage | group Media (Jellyfin, Seerr, Radarr, Sonarr, Prowlarr, Plex, qBittorrent) and the Home Assistant card, each with its health source | `make homepage-k3s-check` | 2026-11-30 |
| Matter Server | official app `core_matter_server` 9.3.0 installed, started, boot auto, watchdog on, host network; log: "Matter Controller started", 0 nodes, attestation certificates (182) and 906 vendors fetched from the Matter ledger | `ha apps install`, `ha apps info`, `ha apps logs` through the guest agent | 2026-12-02 |
| IPv6 for Matter | VM: method automatic, link-local only, no router advertisement on the LAN (pfSense LAN `ramode` disabled, no IPv6 address); workstation to VM link-local ping 0 % loss | `ha network info`, pfSense `config.xml` (read), `ping -6` | 2026-12-02 |
| mDNS for Matter | browse from inside the Home Assistant container over 224.0.0.251 and ff02::fb: answers from the Apple TV home hub (`_airplay._tcp`, `_companion-link._tcp`, `_sleep-proxy._udp`) and from Home Assistant itself on both families; no Thread border router advertised (not needed for Wi-Fi bulbs) | stdlib mDNS PTR browse run in the `homeassistant` container | 2026-12-02 |
| Integrations | owner onboarding done; no Matter, HomeKit Bridge or WLED entry yet | `core.config_entries` (domains only) | 2026-12-02 |
| Apple devices | entries `matter`, `apple_tv` (zeroconf) and two `mobile_app` registrations; Apple TV 4K (3rd gen.) with a media player, a remote and a binary sensor; 0 Matter devices; no Apple TV, Matter or Mobile App error in the Core log. mDNS from the `homeassistant` container: only the Apple TV announces AirPlay, RAOP and Companion link | `.storage` registries (domains, models, counts), `ha core logs`, mDNS browse | 2026-12-03 |
| Lighting package | `make home-assistant-config` (first push, restart approved): copied, `configuration.yaml` loads `/config/packages`, `ha core check` valid; after the restart 4 automations, 7 scripts and `input_boolean.lighting_movie_mode` exist; Matter Server: 4 of 4 nodes registered | `core.restore_state` (entity IDs), `ha apps logs core_matter_server` | 2026-12-03 |
| Core restart hang | the restart left the old Core process a zombie in `io_ring_exit_work`; kernel RCU stall, every Docker command blocked, Home Assistant down about 15 min; `qm reboot` failed, `qm reset 390`: answers in 35 s, no unhealthy or unsupported state, Matter 4 of 4 nodes | `ps`, `dmesg` through the guest agent, `ha resolution info` | 2026-12-03 |
| First boot | setting the address during the first-boot downloads stalled the Supervisor update for about 4 minutes; it resumed alone. The script now waits for those jobs | `ha supervisor logs` | 2026-11-30 |
| Records pass (TASK-114) | stage planned → operational-verification: the VM runs and 9 of 12 criteria are done; the backup blocker now names TASK-066 (Proxmox Backup Server, merged to main 2026-12-05, live steps under way) and TASK-070 instead of 'no PBS storage' | TASK-066 evidence 2026-12-05 | 2026-12-07 |

## Completion summary

_Not completed._ Remaining: backups (none: no Proxmox Backup Server storage on the cluster; Home Assistant's own
backups are an owner's step); the names and rooms (API token at `/home-assistant`, created by the operator); the owner's steps of the guide: the last bulbs; WLED once
the controller is built. Then check the six Matter nodes in the Matter Server's log.
