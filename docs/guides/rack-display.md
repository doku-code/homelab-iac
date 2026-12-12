---
title: Rack Display
description: 'The Grafana folder Rack Display: six pages for a 2560x720 kiosk, the playlist Git owns, the kiosk''s read-only service account and token, what that identity can still reach, and what no series gives'
published: true
tags:
- guide
- current
editor: markdown
date: '2026-12-12T00:00:00.000Z'
dateCreated: '2026-12-12T00:00:00.000Z'
---

# Rack Display

> **ID:** GUIDE-rack-display · **Type:** guide · **Status:** current · **Updated:** 2026-12-12 · **Source:** Homelab/homelab-iac · commit [5e3962fb127a](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/5e3962fb127a3409c3f639fa9bde0448bc466845/docs/guides/rack-display.md) · `docs/guides/rack-display.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/guides/rack-display.md)
>
> **Related:** [Grafana 13.3.1 playlist resource API and service accounts](/docs/reference/external/grafana-13-3-1-playlist-resource-api-and-service-accounts)

The Grafana folder **Rack Display** holds six pages for the rack's screen (2560 x 720, a browser in kiosk mode) and
the playlist that rotates them. Work package #467; the kiosk guest and its browser are #465 and #466.

## The pages

Generated like the Infrastructure ones (`scripts/grafana-dashboards.py`, `Rack` helper; `--check` in the tests). One
mechanism, no hand-made JSON. Every page: two rows of panels (six large values with their sparkline, then three
compact charts or bars), **18 grid rows** (676 of the 720 px, nothing scrolls), the same heights on the five generated pages,
refresh 1 min (nothing is collected faster), time picker hidden. The sixth page, the live map, is the one exception
(below). The look has four rules, the same on the five generated pages:

- **Colour for state only on values**: green, amber, red from the thresholds. A value with no data is never green: it
  reads **none yet** in neutral grey (the empty result becomes -1, mapped to that text).
- **Lines** (five at most per chart) each have their own muted tone (sage, sand, clay, lilac, teal; no saturated blue) and
  a legend; a chart of "the busiest machines" draws the five largest series of the whole range, chosen once (MetricsQL
  `topk_avg`, one query per rank), so each line is one machine with its own tone.
- **Switch utilisation** divides a port's received rate by its speed from `ifSpeed`, which this switch gives in bit/s for
  its 1 Gbit/s ports (1000000000) and in **Mbit/s** for its 10 Gbit/s ports (10000, read live): a value of 1000000 or
  less is multiplied by 10^6. A port with no link (speed 0) is left out, as is one at the 32-bit ceiling 4294967295.
- **Bars** are neutral grey until a threshold says otherwise (amber, then red): one rule, no green bars.
- **Numbers** are whole; a duration keeps Grafana's own precision (15 ms, 1.2 s). Names are those a person reads
  (pfSense, Cloudflare, Quad9; services as on Security Operations, `Telnet · 23`).

| Page (uid) | Values | Charts |
|---|---|---|
| **Infrastructure Overview** (`rack-infrastructure`) | critical alerts, Proxmox nodes up (of 5), guests silent (seen in the last day, not answering now), busiest processor, fullest memory, fullest disk | processor, memory, processor temperature: the five largest machines |
| **Kubernetes and Applications** (`rack-kubernetes`) | nodes not ready, pods not running, deployments short of replicas, restarts in 24 h, services not answering, availability in 24 h | processor (bounded by the cluster's cores) and memory of the five largest namespaces; slowest answers |
| **Network** (`rack-network`) | Internet up, time to reach it, DNS servers answering (of 2), download, upload, busiest switch port | Internet traffic, round trip (pfSense, Cloudflare, Quad9), busiest switch ports |
| **Storage and Power** (`rack-storage`) | TrueNAS up, pools not healthy, fullest pool, shared storage, hottest NVMe, replication lag | pool space, shared storage per filesystem, NVMe temperature of the five hottest hosts |
| **Security and Operations** (`rack-security`) | critical alerts, oldest backup, database backup age, CI jobs waiting, automation failing (scheduled jobs: deployments, syncs, publications), blocked inbound per minute | blocked per minute, source countries, targeted services |

Only series that already exist: `tests/rack-display.py` checks every metric name against what the other dashboards,
the SNMP walk, the recording rules and the alert rules use, and that no panel is empty. The firewall figures use the
recording rules (`pfsense:firewall_*`).

### The sixth page: the live map

**Security Map** (`rack-threat-map`, work package #540) is hand-made, not generated: the live map of
[Security Operations](/docs/guides/security-dashboards#security-operations) as the main panel (16 of 24 columns, all 18 grid rows)
beside three compact panels from that dashboard (blocked inbound per minute, source countries 1 h, targeted services
1 h). The map is the same Business Charts panel with the same code (`services/observability/panels/security-map.js`,
copied into this page's JSON by `panels/build.py`, which `--check` verifies) and the same query (the blocked inbound
events of the last 30 s). **Its refresh is 10 s, not 1 min**: the map replays each event one refresh interval behind the
firewall, and `tests/security-map.py` checks that the board's refresh is the code's `CONFIG.refreshMs`. The page makes
one Loki query every 10 s while the playlist shows it, and none while another page is shown. The other pages keep 1 min.

Nothing changes for the kiosk to read it: its proxy passes `GET` (the plugin's files under `/public/plugins/`, the
geometry under `/public/homelab-geo/`) and `POST /api/ds/query` (the Loki and VictoriaMetrics queries), and the Viewer
account reads every dashboard and data source ([below](#what-the-identity-can-still-reach)); `tests/kiosk.py` is
unchanged.

"Shared storage" is storage-01's exported filesystems (its data disk under `/srv`, the NFS share of the cluster's volumes),
from the node exporter. The volume claims themselves are not on this page: the kubelet reports only two, at 0.03 %.

### Not available: no series gives it

Not drawn as an empty panel. What would give it:

| Wanted | What would give it |
|---|---|
| Argo CD synchronization status | Argo CD's metrics endpoint (`argocd_app_info` with `sync_status` and `health_status`) scraped by the cluster's collector and allowed in its keep list; none is collected today |
| UPS and power (load, battery, runtime, mains) | a UPS exporter (NUT or SNMP of the UPS) scraped by the observability VM |
| Storage replication other than the database's (TrueNAS replication tasks, Proxmox storage replication) | the TrueNAS exporter's replication task state, or a `pve_*` exporter; only PostgreSQL replication lag exists (shown) |
| NVMe wear and SMART health (only temperatures exist) | the node exporter's `smartctl` or NVMe collector, or a smartctl exporter, on the Proxmox hosts |
| Proxmox guests expected against running; guests without a backup | an exporter of the Proxmox API (`pve_up`, `pve_guest_info`); today a guest is "silent" only once seen in the last day |
| Per-host power draw, fan speed | an IPMI/BMC exporter |

The "oldest backup" tile reads **none yet** until the backup server holds a backup (it waits for its encryption keys).
Changing a page is a change to its function in `scripts/grafana-dashboards.py`, then `scripts/grafana-dashboards.py`
to regenerate.

## The playlist

`services/observability/rack-display-playlist.yml` is the playlist: uid `rack-display`, title "DokuLab — Rack Display",
30 s, the six pages in order (the live map last). **Git owns it**: `make observability-configure` creates it when missing and replaces it
when it differs (title, interval, items), so an edit made in Grafana's interface is put back at the next run. Through
the resource API `playlist.grafana.app/v1` with the uid as the object's name ([reference](/docs/reference/external/grafana-13-3-1-playlist-resource-api-and-service-accounts)); the
play reaches Grafana where the role already does (127.0.0.1:3000 on the VM, the local administrator).

What a person may change: other playlists (this play touches only `rack-display`), the dashboards of other folders. The
kiosk can be pointed at another playlist by a variable of the kiosk role (#466); the URL it shows is
`/playlists/play/rack-display?kiosk`.

## The kiosk's identity

The service account `rack-display-kiosk`, role **Viewer**, created and, if a person raised or disabled it, restored by
the same play. Its token is made **once** (Grafana shows it at creation only) and written to Phase, path `/kiosk`, key
`GRAFANA_KIOSK_TOKEN`, through `scripts/secrets.py set` on standard input, under `no_log`: never printed, never an
argument. A later run reads the stored token, asks Grafana whether it is the account's and changes nothing; a missing
or refused token is replaced (every token of the account deleted, a new one stored; if it cannot be stored it is
deleted again).

**The identity is its own approved step.** A deploy of the dashboards creates no account and no token: the identity tasks
run only when `observability_rack_display_identity` is true (default **false**), which the Make variable
`RACK_DISPLAY_IDENTITY_APPROVED=yes` sets (anything else leaves it unset). The playlist needs no identity and is
reconciled on every run. Two commands:

```bash
# dashboards, rules and the playlist: no /kiosk path, no identity
scripts/secrets.py run / /monitoring /postgresql /authentik -- make observability-configure OBSERVABILITY_CONFIGURE_APPROVED=yes

# the kiosk's service account and token, after the operator's decision: /kiosk among the store paths
scripts/secrets.py run / /monitoring /postgresql /authentik /kiosk -- make observability-configure OBSERVABILITY_CONFIGURE_APPROVED=yes RACK_DISPLAY_IDENTITY_APPROVED=yes
```

The second command is also the one to run again to put the account back to an enabled Viewer or to replace a refused token.

No anonymous access, no change to `grafana.ini`, no plugin, no Homepage card.

### What the identity can still reach

Viewer is the **least that renders the pages** in the open-source edition: with the organisation role `None` a service
account reads no data source, so every panel would be empty, and per-data-source permissions are an Enterprise
feature. So the token (a bearer credential held by the kiosk) can:

- open every dashboard and folder of the organisation (not only Rack Display);
- **query every data source freely**: VictoriaMetrics, and **Loki, which holds the firewall logs** (source addresses of
  blocked traffic), through the data source proxy and the query API;
- list and play playlists, nothing else: it cannot write dashboards, playlists, data sources, users or tokens.

Narrowing this needs one of: Grafana Enterprise data source permissions (not owned); a read-only proxy in front of
Grafana that allows only the playlist and the six dashboards' queries (new service); or a second Grafana
organisation holding copies of the pages and only the metrics data source (changes how users and dashboards are
provisioned). None was done: each affects other users or adds a component. Treat the token like a Viewer's login, keep
it out of the kiosk's disk image, and rotate it by deleting the account's tokens (the next run makes another).

## After deployment (the lead)

Run the first command above (and the second after the operator's decision), open `/playlists/play/rack-display?kiosk` at 2560x720 and check: six pages
rotating every 30 s, nothing scrolling, values in state colours; `GRAFANA_KIOSK_TOKEN` present in Phase `/kiosk`; a
second run changing nothing (token kept, playlist unchanged); in Grafana the account `rack-display-kiosk` is a Viewer.
Not run by the implementer: the play, the rendering, the label values (`device="re0"` on the pfSense node series, the
switch's `ifOperStatus` job).
