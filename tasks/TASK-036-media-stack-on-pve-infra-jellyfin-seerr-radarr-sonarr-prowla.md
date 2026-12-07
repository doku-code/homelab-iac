---
id: TASK-036
title: "Media services on pve-infra: Jellyfin, Seerr, Radarr, Sonarr and Prowlarr, one container each"
summary: "One unprivileged container per media service on pve-infra, the NAS's qBittorrent as download client; shared PostgreSQL, NAS read-only, a test area."
type: task
status: blocked
priority: medium
milestone: M010
created: 2026-11-26
updated: 2026-12-07
tags: [media, jellyfin, docker-compose]
depends_on: []
related: [GUIDE-media-stack]
related_decisions: [ADR-015, ADR-017]
related_implementations: []
related_tests: [tests/media.py, terraform/stacks/media/tests/media.tftest.hcl, tests/postgresql.py]
tests_justification: ""
verification_commands: ["make media-check", "make postgresql-check", "make authentik-check"]
evidence: []
program:
  repo: Homelab/homelab-iac
  stage: operational-verification
  agent: none
  ci: none
  blockers:
  - 'operator: indexer accounts in Prowlarr'
  - 'operator: playback on a real device (HEVC 10-bit, tone mapping)'
  authorization: 'needs the operator: indexer accounts in Prowlarr and playback on a real device'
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

# Media stack on pve-infra: Jellyfin, Seerr, Radarr, Sonarr, Prowlarr and qBittorrent on a Compose VM

## Goal

A complete self-hosted media chain to try beside Plex (which stays on the NAS, untouched): Jellyfin, Seerr,
Radarr, Sonarr, Prowlarr and qBittorrent on one VM of `pve-infra` under Docker Compose, with the shared
PostgreSQL where the application supports it, the NAS library read-only for Jellyfin, a test area for
downloads and imports, and hardware transcoding on the host's graphics adapter. Operator's request of 2026-11-26.

## Context

- Pattern followed: a workstation root (`terraform/stacks/dns`, `storage`) plus an Ansible role; databases through
  `ansible/vars/postgresql-apps.yml`; routes outside k3s like `services/ingress/legacy-routes.yaml`; forward
  authentication like Homepage (ADR-017).
- Found before building: `pve-infra` is a Celeron N5095A (Jasper Lake) with 7.6 GiB, not an N95; the NAS exports
  nothing over NFS, refuses anonymous SMB, and no NAS account exists in the store; PostgreSQL admitted the k3s
  nodes only and a role only into the database of its own name.
- Guide for operation: [media stack](../docs/guides/media-stack.md).

## Acceptance criteria

- [x] VM `media-01` (380, 192.168.0.80) on `pve-infra` from `terraform/stacks/media`; data disk for configuration, cache and the test area.
- [x] Six applications from pinned images, healthy; they return by themselves after a reboot of the VM.
- [x] Seerr, Radarr, Sonarr and Prowlarr on the shared PostgreSQL over TLS (log databases for the three Arr tools); Jellyfin on SQLite on the VM.
- [x] Radarr, Sonarr and qBittorrent have no path to the NAS; their only folders are the test area; imports are hard links.
- [x] Applications connected to each other by the playbook; a second run changes nothing.
- [x] Names over HTTPS on the LAN; the four tools behind Authentik and the VM's firewall; local administrators kept.
- [x] Graphics adapter passed to the VM; a real Jellyfin session transcodes on it.
- [x] One movie and one series through the whole chain with freely licensed media.
- [x] Nightly archive of configuration and databases; restore procedure written.
- [x] NAS library mounted read-only in Jellyfin and seen: `make media-mounts`, library 5 entries read-only in Jellyfin (Evidence 2026-11-27).
- [ ] Indexers in Prowlarr: the operator's accounts.
- [ ] Playback on a real device, HEVC 10-bit and tone mapping: the operator's test.

## Verification

```
make media-check
make postgresql-check
make authentik-check
make media-status
scripts/secrets.py run /authentik -- .venv/bin/python scripts/sso-check.py media
```

## Tests

| Test file | Covers | Command | Result |
|-----------|--------|---------|--------|
| `tests/media.py` | Compose project, NAS protection, graphics device, firewall, data disk guard, connections script, databases, routes, Make guards | `make media-check` | PASS 2026-11-26 |
| `terraform/stacks/media/tests/media.tftest.hcl` | VM contract, optional adapter, refused ranges and raw device | `make media-check` | 4 passed |
| `tests/postgresql.py` | further databases reachable by their role only, media VM as client | `make postgresql-check` | PASS 2026-11-26 |
| `tests/authentik.py`, `scripts/sso-check.py` | blueprint, outpost, routes ask Authentik; live sign-in | `make authentik-check`; `sso-check.py media` | PASS; `ok media` (four tools HTTP 200 after sign-in, 302 without) |

## Evidence

| Check | Result | Reference (commit / output / doc) | Date |
|-------|--------|-----------------------------------|------|
| VM | `Apply complete! Resources: 2 added`; later plan: `No changes` | `make media-apply`, `make media-plan` | 2026-11-26 |
| PostgreSQL | four roles, seven databases; cluster healthy after the reload; Radarr, Sonarr, Prowlarr report `postgreSQL 17.12`; every connection `tls true` | `make postgresql-configure`, `make media-status` | 2026-11-26 |
| Applications | six containers running, health answers 200 | `make media-status` | 2026-11-26 |
| Connections | second run: `changed=0` | `make media-configure MEDIA_ANSIBLE_ARGS="--tags connect"` | 2026-11-26 |
| Firewall | LAN: 8096 and 5055 answer; 7878, 8989, 9696, 8080 do not | `curl` from the workstation | 2026-11-26 |
| Movie end to end | Seerr request (Big Buck Bunny, TMDB 10378) → Radarr → qBittorrent → imported automatically, 2 hard links → listed by Jellyfin. The torrent was handed to qBittorrent in Radarr's category by hand: no indexer exists | scratch script on the VM | 2026-11-26 |
| Series end to end | Seerr request (Pioneer One, season 1) → Sonarr → qBittorrent → `Season 1/…S01E01…`, 2 hard links → listed by Jellyfin. Same remark | scratch script on the VM | 2026-11-26 |
| Direct play | `SupportsDirectPlay=True`, file served with HTTP 206, no ffmpeg process | Jellyfin API session | 2026-11-26 |
| Hardware transcoding | limited client: ffmpeg with `-hwaccel vaapi`, `scale_vaapi`, `h264_vaapi`; adapter busy time +4.5 s; session report `vaapi`. Repeated after a reboot | Jellyfin API session; `vainfo` | 2026-11-26 |
| Reboot | first reboot: Jellyfin stayed stopped (Docker started before the render device existed). Fixed (Docker waits for the device); second reboot: six containers up by themselves | `docker ps` after `systemctl reboot` | 2026-11-26 |
| Archive | `media-<date>.tar.zst` with seven dumps, Jellyfin's SQLite copy and the configuration; copied to the workstation | `make media-backup` | 2026-11-26 |
| Restore from an archive | not verified | | |
| NAS library | not verified: no export on the NAS | `showmount -e 192.168.0.13` empty | 2026-11-26 |
| Records pass (TASK-114) | status blocked: the NAS library criterion checked on the 2026-11-27 `make media-mounts` row; what remains is the operator's (indexer accounts in Prowlarr, playback on a real device); the restore drill is not done on purpose (completion summary) | Evidence 2026-11-27; completion summary | 2026-12-07 |

## Rebuild as containers (2026-11-27)

The operator asked on 2026-11-26 for one Proxmox container per service instead of the Compose VM, and for their
existing qBittorrent on the NAS instead of a second one. What changed:

- `terraform/stacks/media`: five unprivileged containers (381 to 385, `.81` to `.85`); the VM stays in the root,
  stopped and no longer started at boot, until its deletion is approved.
- Role `media_service` replaces `media_stack`: native installs pinned by version and checksum.
- `scripts/pve-media-mounts.sh`: the NAS shares (read-only), the test area and the graphics device.
- `scripts/media-connect.py` replaces the script that ran on the VM; the download client is the NAS's qBittorrent,
  from which nothing is removed.
- PostgreSQL clients: `.82/31` and `.84/31` instead of `.80/32`. Routes: one address per service, no qBittorrent.

| Date | What | Result |
|---|---|---|
| 2026-11-27 | NFS shares on the NAS for `192.168.0.12` (`plex_media`, `downloads`), read-only, all users mapped to `apps` | mounted from pve-infra; a write is refused ("Read-only file system") |
| 2026-11-27 | `make media-plan` / `media-apply` | 6 to add, 1 to change, 0 to destroy; five containers running |
| 2026-11-27 | `make media-mounts` | library 5 entries read-only in Jellyfin; downloads read-only and test area read-write in Radarr and Sonarr; `/dev/dri/renderD128` in Jellyfin |
| 2026-11-27 | `make media-check` | PASS (7 tests, 6 mocked OpenTofu runs) |
| 2026-11-27 | `make media-configure` | five services active, health HTTP 200; Radarr, Sonarr, Prowlarr and Seerr on the shared PostgreSQL |
| 2026-11-27 | `make media-connect`, twice | first run wires everything, the NAS's qBittorrent accepted by Radarr and Sonarr; second run writes nothing |
| 2026-11-27 | Firewall and routes | 7878, 8989, 9696 closed for another LAN host, 8096 and 5055 open; `jellyfin` and `seerr` names HTTP 200; `sso-check.py media` ok |
| 2026-11-27 | `make media-backup` | archive with 7 dumps, Seerr's settings and Jellyfin's databases; no empty file |
| 2026-11-27 | Jellyfin on the Plex library | libraries Movies, Series, Animes created; scan running (67 items after a few minutes) |
| 2026-11-27 | Forced transcode of a file of the Plex library | **FAILED**: ffmpeg "Driver does not support VBR RC mode (supported modes: CQP)": the node's driver runs without the HuC firmware. `enable_guc=2` is written on the node; it needs a restart of pve-infra, which the session's permission check refused. Hardware transcoding in the container: not verified |
| 2026-11-27 | A request from Seerr to Jellyfin through the NAS's qBittorrent | not verified (it would add a torrent to the operator's qBittorrent) |
| 2026-11-27 | The same forced transcode after the operator restarted pve-infra (`enable_guc` 2, "HuC: authenticated for all workloads") | 8 HLS segments, about 24 s of 720p H.264, in 4.1 s; adapter busy time +4.8 s; session report `vaapi`. Direct play still serves the file untouched |
| 2026-11-27 | VM `media-01` (380) deleted on the operator's word: `make media-plan` / `media-apply` | 0 to add, 0 to change, 2 to destroy; the VM and its two disks are gone. Its cloud image could not be deleted by the automation's token (no `Datastore.Allocate`, on purpose): forgotten by the root (`removed` block) and freed by root on the node. The `igpu` mapping keeps only the workstation's node |

## Completion summary

Deployed as five containers and working, with hardware transcoding. Remaining: indexers in Prowlarr (the
operator's accounts), a first real request from Seerr to Jellyfin, playback on a real device. Not done on purpose: Pulsarr, a VPN in
front of qBittorrent, Alloy on the VM (memory is tight on this host), a restore drill.
