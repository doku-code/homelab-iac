---
title: Media services (parked)
description: Parked since 2026-12-30 and how to un-park; what runs where, how a request travels from Seerr to the real library, what of the NAS is writable and why, the recycling bin, and how to operate, test, back up and restore the media services.
published: true
tags:
- guide
- current
- media
- jellyfin
- lxc
editor: markdown
date: '2026-12-30T00:00:00.000Z'
dateCreated: '2026-11-26T00:00:00.000Z'
---

# Media services (parked)

> **ID:** GUIDE-media-stack · **Type:** guide · **Status:** current · **Updated:** 2026-12-30 · **Source:** Homelab/homelab-iac · commit [b23e76873bf6](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/b23e76873bf6cffec021c1a6b0d7a26bbe3c7841/docs/guides/media-stack.md) · `docs/guides/media-stack.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/guides/media-stack.md)
>
> **Related:** [TASK-036 — Media services on pve-infra: Jellyfin, Seerr, Radarr, Sonarr and Prowlarr, one container each](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-036-media-stack-on-pve-infra-jellyfin-seerr-radarr-sonarr-prowla.md) · [TASK-037 — TrueNAS under management: metrics in Grafana, apps as code, housekeeping](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-037-truenas-under-management-metrics-in-grafana-apps-as-code-hou.md) · [ADR-015: PostgreSQL runs on three Patroni VMs outside k3s](/docs/decisions/adr-015-postgresql-runs-on-three-patroni-vms-outside-k3s) · [ADR-017: Authentik is the single sign-on of the platform, declared in Git, never a bootstrap dependency](/docs/decisions/adr-017-authentik-is-the-single-sign-on-of-the-platform-declared-in)

A self-hosted media chain beside Plex, which keeps running on the NAS with its library access unchanged. Since
2026-11-27 each service has its own unprivileged container on `pve-infra` (the operator's choice: separate guests
in the Proxmox tree). The first version, one Compose VM (`media-01`, VM 380), was deleted the same day. Since
2026-12-09 (TASK-036) the chain works on the operator's real library and downloads, not only on a test area:
request in Seerr, Radarr or Sonarr, the NAS's qBittorrent, a copy into the library, Jellyfin. Automatic acquisition
stays off until the operator has confirmed sources, profiles and settings (below).

## Parked since 2026-12-30

The six containers (381 to 386) left `pve-infra` before that node leaves the cluster (#1100) and are **parked** on
`pve-core`, disks on `core-vms`: stopped, `onboot` 0, nothing deleted (#1101). `pve-core` has neither the NAS mounts
nor the graphics device the stack needs, so they stay stopped until the operator chooses their node (#1099). The
sections below describe the stack as it ran on `pve-infra` (192.168.0.12), which is what un-parking restores.

How the repository says it, and what keeps it so:

| Where | While parked |
|---|---|
| `terraform/stacks/media` | `parked = true` (the only value its validation accepts), node `pve-core`, `core-vms`: `start_on_boot` false, not started; output `parked` |
| `make media-mounts` | refused: `MEDIA_NODE_ADDRESS` is empty (no prepared node) and the root's output `parked` is not `false` |
| `configure-media.yml`, the node's play | targets the group `media_node`, which no inventory defines while parked, and refuses while the containers are in `services/parked-hosts.yaml` |
| `make media-plan` | fails until the state entries are dropped and the containers adopted at `pve-core` ([Proxmox hosts](/docs/guides/proxmox-hosts#a-container-moved-by-hand), `make media-state-drop`, the operator's decision #1118): the containers were moved by hand, the state still names `pve-infra`, which left the cluster (HTTP 595) |
| `make media-status` | says `node: none prepared` |
| `services/parked-hosts.yaml` | the six names: `HostSilent` and `ServiceNotAnswering` leave them out, `ParkedHostReporting` warns if one answers again; the patch report does not contact them |
| `ansible/vars/dns.yml` | `jellyfin` and `seerr` declared `parked`: their DNS answers are probed, their pages and machine paths are not; `media` keeps its `sign-in` probe (Authentik answers it with the tools stopped, so a lost forward authentication shows) |
| Homepage | the five cards say "parked, not running" |
| NetBox | `scripts/netbox-sync.py` records a Git VM named in `services/parked-hosts.yaml` as `offline` |
| Backups | the job `pbs-media-daily` stays: a stopped container is still backed up |

**Un-parking** is a code change, never a tfvars value alone, after the operator's decision on the node:

1. Prepare the node: the NAS exports the shares to its address (the table under "Storage"), and for hardware
   transcoding it has the graphics device. Move the containers there (`pct migrate`, the documented way:
   [Proxmox hosts](/docs/guides/proxmox-hosts)) if it is not `pve-core`.
2. In one change: the media root's `node` and `disk_datastore` (default and validation), `parked` allowed `false` and
   set so in the example and the private tfvars; `MEDIA_NODE_ADDRESS` in the Makefile; the host of the
   chosen node in a group `media_node` of `ansible/inventories/proxmox-hosts.yml` (the `pve_media_boot` play);
   `ansible/vars/dns.yml`: `jellyfin` and `seerr` back to `page` (their machine paths stay declared), then
   `scripts/access-probes.py` and `scripts/grafana-dashboards.py`; the Homepage descriptions; the six entries out of
   `services/parked-hosts.yaml` (the three alert lists follow it, `tests/observability.py`).
3. After the merge, with the state entries already adopted at their node (see above): `media-plan` (expected:
   `start_on_boot` false to true on each container, in place; a create is refused, a replacement too), `media-apply`,
   `make media-mounts`, start the containers, `make media-status`; the next NetBox sync records them `active` again.
   A move to another node than `pve-core` is the same adoption again, at that node.

## What runs where

| Service | Container | Address | Installed from | Its data |
|---|---|---|---|---|
| Jellyfin | `jellyfin` (381) | 192.168.0.81:8096 | Jellyfin's Debian repository, version held | SQLite and metadata on the container's disk (`/var/lib/jellyfin`) |
| Seerr | `seerr` (382) | 192.168.0.82:5055 | built from the tagged source, pinned Node.js | PostgreSQL `seerr`; settings file in `/var/lib/seerr` |
| Radarr | `radarr` (383) | 192.168.0.83:7878 | the project's release archive | PostgreSQL `radarr`, `radarr_log` |
| Sonarr | `sonarr` (384) | 192.168.0.84:8989 | the project's release archive | PostgreSQL `sonarr`, `sonarr_log` |
| Prowlarr | `prowlarr` (385) | 192.168.0.85:9696 | the project's release archive | PostgreSQL `prowlarr`, `prowlarr_log` |
| FlareSolverr | `flaresolverr` (386) | 192.168.0.86:8191 | the project's Linux release archive (bundles its Chromium) | none: Prowlarr's helper, rebuilt from Git ([below](#flaresolverr-prowlarrs-helper)) |
| qBittorrent | NAS app `qbit-vpn` | 192.168.0.13:8080 | the operator's own, behind a VPN | on the NAS ([TrueNAS guide](/docs/guides/truenas-metrics-alerts-and-apps-as-files)) |

Versions and checksums are in `ansible/vars/media.yml`. PostgreSQL is the shared cluster (`192.168.0.60`, TLS).
Jellyfin supports only SQLite.

## Names and sign-in

| Name | What | Sign-in |
|---|---|---|
| `https://jellyfin.doku-lab.net` | Jellyfin | its own accounts; `admin` (store path `/media`, `MEDIA_ADMIN_PASSWORD`) |
| `https://seerr.doku-lab.net` | Seerr | Jellyfin's accounts |
| `https://media.doku-lab.net/radarr/`, `/sonarr/`, `/prowlarr/` | the tools | Authentik (group `homelab-admins`) |

All from the LAN only. Jellyfin and Seerr are not behind Authentik: TV and phone apps cannot pass it. The three
tools keep a local `admin` (same password) and only answer Traefik, each other and the workstation.

## How a request travels

::block-diagram
```mermaid
flowchart LR
  person([Request in Seerr]) --> seerr[Seerr]
  seerr -->|movie| radarr[Radarr]
  seerr -->|series| sonarr[Sonarr]
  prowlarr[Prowlarr] -.->|indexers| radarr
  prowlarr -.->|indexers| sonarr
  radarr -->|torrent, category radarr| qbit[qBittorrent on the NAS]
  sonarr -->|torrent, category sonarr| qbit
  qbit -->|downloads, read-only| radarr
  qbit -->|downloads, read-only| sonarr
  radarr -->|copy into Movies| library[(Plex library on the NAS)]
  sonarr -->|copy into Series, Animes| library
  library -->|read-only| jellyfin[Jellyfin]
  library --> plex[Plex, unchanged]
```
::

- Seerr is where a title is asked for. Radarr (movies) and Sonarr (series) keep the list of wanted titles, pick a
  release, follow the download and file the result. Prowlarr holds the indexers and pushes them to both.
- qBittorrent downloads on the NAS into `/downloads/incomplete` and moves a finished download to
  `/downloads/complete/<name>` (categories `radarr` and `sonarr` have no folder of their own). Radarr and Sonarr
  see that directory at exactly the same path, read-only, so no remote path mapping is needed, and **copy** the
  file into the library. A hard link is impossible: downloads (`fastpool`) and library (`tank`) are different
  pools, so different filesystems. "Use hard links instead of copy" stays as the applications have it: they fall
  back to a copy by themselves. A copy of a large file takes as long as the NAS needs to read and write it once
  over the network.
- The torrent stays in qBittorrent and keeps seeding: the download client never removes finished or failed
  downloads.
- Jellyfin shows the Plex library (and the test area); Plex sees the same files, as before.

## Storage: what is writable and why

| What | NAS export for `192.168.0.12` | On the node `pve-infra` | In the containers |
|---|---|---|---|
| Plex library (its dataset on `tank`) | read-write, every user mapped to `apps` (568) | NFS read-only `/mnt/media-nas/plex` | Jellyfin: `/media/plex`, read-only |
| the same, for the imports | (the same export) | NFS read-write `/mnt/media-nas/plex-rw` | Radarr: `Movies` at `/media/library/Movies`; Sonarr: `Series` and `Animes` at `/media/library/Series`, `/media/library/Animes`; read-write |
| Finished downloads (`fastpool/downloads/complete`) | read-only, mapped to `apps` | NFS read-only `/mnt/media-nas/downloads-complete` | Radarr, Sonarr: `/downloads/complete`, read-only |
| Downloads, the parent (`fastpool/downloads`) | **disabled** for the node (must stay so) | not mounted | none |
| Test area | | `/srv/media-test` (node's own disk) | Radarr, Sonarr: `/data/media`, read-write; Jellyfin: read-only |
| Recycling bin | | `/srv/media-test/recycle` | Radarr, Sonarr: `/data/media/recycle` |

- **Why the library is writable**: Radarr and Sonarr must file what they import into it. Only the three
  directories they file into are bound, each only into the tool that needs it: Radarr sees only its films folder,
  Sonarr only its series folders, and neither sees the library's other folders or the dataset's root. Jellyfin stays
  read-only at every layer it has (its own mount on the node and its bind). Prowlarr and Seerr get no NAS path.
- **Downloads are read-only everywhere**: qBittorrent alone writes them; Radarr and Sonarr only copy from them.
- **The parent downloads share stays disabled for the node.** `complete` and `incomplete` are datasets of their
  own under `fastpool/downloads`. While the parent's share was exported to `pve-infra`, an NFSv4 mount of
  `/mnt/fastpool/downloads/complete` landed on the parent's empty directory (0 entries, nothing used) instead of the
  child dataset; with the parent's share disabled, the same mount shows the finished downloads (seen live on
  2026-12-09). `make media-mounts` removes the old mount of the parent (`/mnt/media-nas/downloads`, its fstab line
  too) and refuses an empty `complete`, saying the parent share must not be exported to the node. If qBittorrent
  really has no finished download at that moment, run it again after one.
- Writes reach the NAS as `apps` (568:568), the owner Plex already uses, so Plex reads the new files as it reads
  the old ones. Inside the containers the NAS's files show as `nobody`: the containers are unprivileged and the
  NAS decides access, not the container.
- `make media-mounts` refuses rather than guesses: a mount not in the mode of its table (`ro` or `rw`), an fstab
  line for one of its mount points that says something else, an absent or empty `complete` export, a library directory that
  does not exist or is not writable stop it before any container changes. It never creates anything on the NAS.
- If the NAS is away, the mount points are empty, immutable directories; Jellyfin refuses to start on an empty
  library rather than drop it from its database.
- `tests/media.py` holds this table: a bind more, a mode changed or a read-only check removed fails it.

### Protection of the files already in the library

Set by `make media-connect` in Radarr and Sonarr (Settings → Media Management, advanced settings shown):

| Setting | Value | Why |
|---|---|---|
| Root folders | Radarr `/media/library/Movies`; Sonarr `/media/library/Series`, `/media/library/Animes` | the library's own folders, as Plex uses them |
| Library import | never run | the existing folders are not added as movies or series; Radarr and Sonarr list them as "unmapped" and leave them. Do not use "Library Import" or "Import existing" unless you mean to: the applications could rename or move what they take over |
| Recycling bin | `/data/media/recycle`, cleanup **never** (0 days) | a file Radarr or Sonarr replaces (an upgrade) or deletes is moved there, outside the library, never destroyed |
| Delete empty folders | off | no folder of the library is removed because it looks empty |
| Unmonitor deleted movies / episodes | on | a file deleted outside the application is not fetched again |
| Set permissions | off | the NAS decides ownership (`apps`) |
| Use hard links instead of copy | as the application has it | impossible across pools: the application copies |

The old test root folders (`/data/media/test-movies`, `/data/media/test-series`) and their two test items (Big Buck
Bunny, Pioneer One) are removed from the applications' lists by the script, only when the application knows no
file in them; the directories of the test area stay. Seerr files new requests in the same folders: movies in
`Movies`, series in `Series`, anime in `Animes`.

### The recycling bin

The bin is on the node's own disk (about 30 GiB free): a movie that is replaced lands there in full, because the
bin is on another filesystem than the library (Radarr and Sonarr copy it there, then remove it from the library).
Nothing empties it by itself.

- **See what is in it**: in the node's shell, `ls -la /srv/media-test/recycle` (one directory per movie or series,
  as it was in the library).
- **Restore a file**: copy it back to the same folder of the library through a writable path, e.g. from the Radarr
  container: `pct exec <radarr-id> -- runuser -u media -- cp --preserve=timestamps /data/media/recycle/<folder>/<file> /media/library/Movies/<folder>/`,
  then Radarr → the movie → "Refresh & Scan". The same with Sonarr and `/media/library/Series` or `Animes`.
- **Empty it**: Radarr or Sonarr → System → Tasks → "Clean Up Recycle Bin" removes only what is older than the
  cleanup days, so with 0 it does nothing; empty it from the node's shell after checking its content:
  `find /srv/media-test/recycle -mindepth 1 -delete`.
- Watch the node's free space (`df -h /srv`): a full system disk stops the node's services.

### Back to read-only

1. On the node, take the library away from the tools: `pct set <radarr-id> --delete mp2` and
   `pct set <sonarr-id> --delete mp2,mp3`, then `pct reboot` each. Restore the previous mount script (`git revert`
   of the change) if `/downloads/complete` should go too, and run `make media-mounts MEDIA_MOUNTS_APPROVED=yes`.
   Then `umount /mnt/media-nas/plex-rw` and delete its line in `/etc/fstab` (the same for `downloads-complete` if
   it goes).
2. On the NAS, make the Plex library's export read-only again (Shares → NFS → the share → "Read only").
   This alone already makes every write from the node fail, whatever is bound.
3. Remove the library root folders from Radarr and Sonarr (Settings → Media Management → Root Folders); the
   files stay.

## What happens at boot

Proxmox starts the containers (`onboot`) as soon as the node is up. The node mounts the NAS's shares from fstab with
`nofail` and does not try again, so after a power interruption, when the NAS is minutes behind the node, Radarr and
Sonarr fail to start (the directories they bind do not exist yet) and Jellyfin starts with an empty library (seen
on 2026-12-11).

`homelab-media-boot.service` on the media node (`pve-infra` until 2026-12-30; role `pve_media_boot`) runs once after Proxmox has started its guests.
For each container with the tag `media`, `onboot: 1` and a bind on an NFS share, it asks for the mount every 15 s,
then starts the container if it is stopped and restarts it if it does not see the share. A share that is there leaves
the container alone. Seerr and Prowlarr bind nothing and are not touched.

**Limits.** It waits 30 minutes (`pve_media_boot_wait_seconds`); later than that it fails and a person runs it again.
It starts a stopped container at most 3 times and restarts one that lacks its share at most once (then it gives that
container a minute to show the share); a container still failing is reported (`failed: CT <id>` in the journal, the
unit ends `failed`) and left as it is, and a `pct exec` that does not answer within 20 seconds counts as no answer.
It runs at boot only: a NAS that goes away while the node is up is not its job. A container without the tag, or with
`onboot: 0`, is not started.

**Deploy** (from the workstation; installs and enables the unit, touches no container):

```
.venv/bin/ansible-playbook -i ansible/inventories/proxmox-hosts.yml ansible/playbooks/configure-media.yml --check --diff
.venv/bin/ansible-playbook -i ansible/inventories/proxmox-hosts.yml ansible/playbooks/configure-media.yml --diff
```

**See that it worked**, on the node: `journalctl -b -u homelab-media-boot` ends with `running with its shares` for
Jellyfin, Radarr and Sonarr, and `systemctl is-failed homelab-media-boot` does not say `failed`. Without a restart,
`systemctl start homelab-media-boot` with everything healthy only prints those lines; after `pct stop <radarr-id>`
it starts that container again (interrupts it, so choose the moment). Only a restart of the node shows the ordering
after Proxmox's start and the wait for a late NAS.

**Remove:** `systemctl disable homelab-media-boot` and delete the unit and `/usr/local/libexec/homelab-media-boot`,
after taking the second play out of the playbook.

## Automatic acquisition

Nothing is fetched by itself: Prowlarr has no indexer, so neither Radarr nor Sonarr can search. `make
media-connect` adds no indexer and never adds a title. Where the switches are, for when the operator wants them:

- Prowlarr → Indexers: the content sources (the operator's accounts). An indexer added there reaches Radarr and
  Sonarr by itself (full sync).
- Seerr → Settings → Services → Radarr / Sonarr → "Enable Automatic Search" (on by default, left as Seerr has it):
  an approved request asks Radarr or Sonarr to search at once. A request by an administrator is approved at once;
  another user's waits for an administrator unless that user is given "Auto-Approve" (Seerr → Users).
- Radarr and Sonarr → Settings → Indexers → each indexer: "Enable Automatic Search" and "Enable RSS"; →
  Settings → Import Lists: none exists.
- Radarr and Sonarr → Settings → Profiles: the quality profiles (Seerr uses `HD-1080p`); confirm them before the
  first indexer.

## Operation

```
make media-status                                                     # services, health, mounts
scripts/secrets.py run /media /postgresql -- make media-configure MEDIA_CONFIGURE_APPROVED=yes
make media-mounts MEDIA_MOUNTS_APPROVED=yes                           # NAS shares, test area, graphics device (before media-connect)
scripts/secrets.py run /media /homepage -- make media-connect MEDIA_CONNECT_APPROVED=yes
make media-backup                                                     # one archive on the workstation
make media-check                                                      # offline tests
```

- A new container: `media-plan` / `media-apply`, `media-hostkeys`, `media-configure`, `media-mounts`, `media-connect`.
- An update: new version and checksum in `ansible/vars/media.yml`, then `media-configure`.
- A container is reached with `ssh root@<address>` from the workstation, or from the Proxmox console.

## What the operator still does

- **Indexers**: in Prowlarr, with your accounts (see "Automatic acquisition"); an indexer behind Cloudflare's check
  gets the tag `flaresolverr` ([FlareSolverr](#in-prowlarr)).
- **Quality profiles**: in Radarr and Sonarr, before the first indexer; and which profile Seerr uses.
- **Accounts**: Jellyfin users for the household (Jellyfin → Dashboard → Users); they sign in to Seerr with the
  same accounts.
- **Apple TV**: the Jellyfin app ("Swiftfin" or "Infuse") with `https://jellyfin.doku-lab.net` and a Jellyfin
  account; a first playback of an HDR or HEVC 10-bit file shows whether it plays directly or is tone mapped.

## One request from start to finish

1. In Seerr, request a title (for a series, pick the seasons) and approve it.
2. Radarr or Sonarr shows it under `/media/library/Movies`, `Series` or `Animes`.
3. With an indexer, Radarr or Sonarr finds a release and hands it to qBittorrent in the category `radarr` or
   `sonarr`; without one, hand the torrent to qBittorrent in that category yourself.
4. When it is finished (`/downloads/complete/<name>`), Radarr or Sonarr copies it into the library; Jellyfin's
   scheduled scan (or Dashboard → Libraries → Scan) shows it. The torrent stays in qBittorrent.

## Hardware transcoding

Jellyfin uses the node's graphics device (`/dev/dri/renderD128`, Intel Jasper Lake) through VA-API with the
low-power encoders: H.264, HEVC 8/10-bit and VP9 decode, H.264 encode, no AV1. The node keeps the adapter (it is
not handed whole to a guest any more). The low-power encoders need the HuC firmware, which the node's driver loads only
with `enable_guc=2` (written by `make media-mounts`, effective after a restart of the node; until then a transcode
fails with "Driver does not support VBR RC mode"). Verified in the container on 2026-11-27 after the node's
restart: a 1080p file sent to a limited client came out as 720p H.264 about six times faster than it plays, and
the session reported `vaapi`. To see it work: play something a device cannot play as it is, then
Jellyfin → Dashboard → Activity shows the transcode and its hardware method.

Tone mapping (HDR to SDR, for a device that cannot show HDR) is off. With VPP tone mapping on, every transcode of
an HDR film failed on this graphics device ("VAAPI driver doesn't support HDR", 2026-12-09); the other path needs an
OpenCL runtime (`intel-opencl-icd`), which Debian 13 does not package. Verified the same day on a 2160p HEVC 10-bit
HDR film: decoded and encoded on the graphics device (`-hwaccel vaapi`, `h264_vaapi`, low power) at about five times
playback speed. An HDR film transcoded for a device without HDR therefore shows dull colours; a device that plays it
directly (an Apple TV 4K on an HDR screen) is not affected.

Jellyfin knows the edge proxies (`192.168.0.72`, `192.168.0.73`, Dashboard → Networking → Known proxies): it then
logs and limits by the client's address instead of the proxy's. The setting takes effect when Jellyfin restarts.

## Backup and restore

`make media-backup` writes `media-<time>.tar.zst` under `.local/media-backups`: Jellyfin's databases (consistent
copies) and configuration, and Seerr's settings. It is run by hand. The seven PostgreSQL databases are in the
shared cluster's backups ([PostgreSQL backups](/docs/guides/postgresql-backups)), not in this archive.

- A lost container: rebuild it (`media-apply`, `media-configure`, `media-mounts`); Radarr, Sonarr, Prowlarr and
  Seerr find their state in PostgreSQL again.
- Jellyfin: stop it, unpack `jellyfin.tar` over `/etc/jellyfin` and `/var/lib/jellyfin` (the `*.db.copy` files
  replace `data/*.db`), start it.
- A database: from the cluster's backups ([PostgreSQL backups](/docs/guides/postgresql-backups)); the archives made before
  2026-12-09 also hold a dump of each (`pg_restore … <file>.dump`, with a PostgreSQL 17 client).

## FlareSolverr: Prowlarr's helper

An indexer behind Cloudflare's browser check is refused by Prowlarr ("blocked by CloudFlare Protection"). The
operator chose FlareSolverr (#327, 2026-12-16; #601): Prowlarr sends the requests of the indexers that carry its
tag to FlareSolverr, which opens them in a headless Chromium, passes the check and returns the page.

- **Internal only.** No DNS name, no route, no Homepage card (`NO_CARD` in `tests/service-integration.py`: an
  internal mechanism), no Authentik: it has no interface, only an API on port 8191, unauthenticated, that opens any
  address it is given. Its firewall has its own rule: Prowlarr, the workstation and the cluster's nodes (for its
  probe), nothing else; the other media containers do not admit it (`tests/media.py` asserts both sets, and that no
  DNS answer, edge backend or k3s route names its address).
- **Same pattern as the others.** Its own unprivileged container (386, `.86`), the project's release archive pinned
  by version and SHA-256 in `ansible/vars/media.yml`, a systemd service as the `media` user. Renovate proposes the
  version only; the checksum is changed by hand in the same change (the release's published digest). A version
  bumped alone fails loudly at `media-configure` with a checksum mismatch, and nothing is installed. On Linux it
  draws into Xvfb even when headless; the role installs Xvfb and the libraries its bundled Chromium links, and
  checks with `ldd` before the start that exactly one bundled browser finds them all. `ldd` sees the linked
  libraries only: one the browser opens at run time shows at the first request. Each version is downloaded once,
  its archive removed after unpacking, and the older versions removed once the service runs the new one (a 6 GB
  disk). At its first start it fetches the driver matching its Chromium (outbound HTTPS, allowed from the containers).
- **Residual risk** (stated, no output filter; #601 review 1). The unit has the Arr tools' sandbox
  (`NoNewPrivileges`, `ProtectSystem=full`, `ProtectHome`, `PrivateTmp`), but it runs a browser on pages it does not
  control, and the container's egress is not filtered: a page's scripts can reach any address the container can,
  LAN included. Who may ask it to open a page is limited to Prowlarr, the workstation and the nodes; what a page
  opened that way does next is not. An output rule in the container that drops private destinations (except its
  resolver) would close that; it is not written because it needs the container's resolver and update paths checked
  live, and it would be its own change. Its log at `info` may write the requested addresses, and an indexer's
  address can carry its key: see deployment step 6.
- **Monitoring.** The cluster probes `http://192.168.0.86:8191/health` (`services/observability/cluster.alloy`);
  `ServiceNotAnswering` fires after 5 minutes without an answer. `make media-status` prints its line.
- **Backup.** None: it holds no data (`services/pbs/backup-jobs.yaml`, `excluded`). A lost container is rebuilt.
- **Size.** 2 cores, 1 GiB and 1 GiB of swap: one Chromium per request. The six containers' memory ceilings add up
  to 8960 MiB against the 7.6 GiB stated for pve-infra; they are ceilings, not reservations. Before `media-plan` the
  lead reads the node's real headroom (memory in use and available on pve-infra, and the containers' actual use)
  and lowers a ceiling if the sum of what runs would not fit.

### Deployment (the lead, after the merge)

1. Read pve-infra's memory headroom first (see "Size" above). Then copy the `flaresolverr` line of `terraform/stacks/media/terraform.tfvars.example` into the private
   `terraform.tfvars`.
2. `make media-plan MEDIA_ALLOCATION_REVIEWED=yes MGMT_INPUT_SOURCE=…`: expected `1 to add, 0 to change, 0 to
   destroy` (`module.service["flaresolverr"]`); the NetBox allocation check finds `.86` free in the media range.
   Then `make media-apply MEDIA_APPLY_APPROVED=yes MEDIA_PLAN_SHA256=<printed> MGMT_INPUT_SOURCE=…`.
3. `make media-hostkeys` (pins the new container's host key).
4. `make media-configure MEDIA_CONFIGURE_APPROVED=yes`, with the store paths as in "Operation" above, on **every**
   container, never limited to the new one: the role names each container of the media group in the others'
   `/etc/hosts`, and Prowlarr reaches FlareSolverr by that name (#800: a run limited to `flaresolverr` left Prowlarr
   unable to resolve it, and `make media-connect` failed at Prowlarr's proxy test). Expected: "Check the bundled browser finds every library it links"
   passes (otherwise it names the missing library: add its package to `media_flaresolverr_packages`), the service
   answers on 8191.
5. `make media-status`: `flaresolverr CT 386 192.168.0.86  unit active  health HTTP 200`.
6. One request from the workstation, which the firewall admits:
   `curl -s -X POST http://192.168.0.86:8191/v1 -H 'Content-Type: application/json' -d '{"cmd":"request.get","url":"https://example.org/","maxTimeout":60000}' | jq -r .status`
   prints `ok`. Then read the service's log (`journalctl -u flaresolverr` on the container): the request's address
   must not appear. At `info` it does (observed at the deployment of 2026-12-23), so `media_flaresolverr_settings`
   sets `LOG_LEVEL` to `warning`: an indexer's address with its key never lands in the log.
7. After Argo CD syncs the observability application, Grafana shows `probe_success` 1 for the target
   `flaresolverr` of the web probes.
8. `make netbox-plan`: the new container appears as a guest to register (then `netbox-apply` as usual).

### In Prowlarr

1. **The proxy, by `make media-connect`** (#800, the operator's decision on #795). It ensures the tag
   `flaresolverr` and one indexer proxy of implementation FlareSolverr, named `FlareSolverr`, host
   `http://flaresolverr:8191/` (the container's name, as the applications reach each other: role `media_service`
   names every media container in each one's `/etc/hosts`, so `media-configure` must have run on Prowlarr's container
   since FlareSolverr joined; otherwise Prowlarr's test of the proxy fails with "Name or service not known" and the run
   names the fix, `MEDIA_ANSIBLE_ARGS="--limit prowlarr"`), carrying that tag,
   every other field at Prowlarr's default (request timeout 60 s). It is built from Prowlarr's own schema. A proxy
   whose host or tag differs is corrected, its other fields and tags kept. Two FlareSolverr proxies are refused
   before anything is written: keep one. It never edits an indexer, never removes a proxy or a tag, and adds no
   Homepage card (FlareSolverr stays `NO_CARD`, above). Prowlarr tests the proxy before it saves, so FlareSolverr
   not answering from Prowlarr fails the run there. `make media-connect MEDIA_CONNECT_PLAN=yes` (same credentials,
   no approval) reads only and prints the `plan:` lines of this step: the tag and the proxy, nothing else. API
   details: [Prowlarr indexer proxies and tags](/docs/reference/external/prowlarr-indexer-proxy-and-tag-api).
2. **The indexer, by the operator.** Indexers → the indexer refused by Cloudflare → Edit → Tags: add
   `flaresolverr`. **Test**, then **Save**. Only indexers with that tag go through FlareSolverr; the others stay
   direct. Which indexers get the tag stays a person's choice.
3. Check: the indexer's test passes, and a search from Prowlarr returns results. Prowlarr's log (System → Logs)
   names FlareSolverr for that indexer's requests.

## Pulsarr

Pulsarr would be one more container beside Seerr: it reads Plex watchlists (with a Plex token) and turns them
into Radarr and Sonarr requests. It makes sense if Plex stays the place where people choose what to watch. Not
deployed.

## Verification

| Check | Command or place |
|---|---|
| Offline tests | `make media-check` |
| Services and mounts | `make media-status` |
| Connections, written only once | second `make media-connect` prints no `changed:` line |
| Mounts in their mode | `make media-mounts` stops on any mount not as its table says; `make media-status` |
| Routes | `https://media.doku-lab.net/radarr/` asks Authentik; ports 7878, 8989, 9696 refuse the LAN |
| FlareSolverr | `make media-status` (health 200); the request of its deployment step 6; port 8191 refuses the LAN |
