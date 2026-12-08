---
id: TASK-133
title: "Homepage reconciled with the service inventory: no retired service, no installation placeholder, native widgets where they exist"
summary: "After Plane's card and the PBS card: every card checked against what is deployed (destination, name, icon, widget, state, authentication, link), OpenProject accurate, Garage administration, object browser and Hubble continued"
type: task
status: in-progress
priority: medium
milestone: M026
created: 2026-12-08
updated: 2026-12-08
tags: []
depends_on: []
related:
- TASK-101
- TASK-100
- TASK-078
- TASK-127
- REF-homepage-v2-8-0-service-widgets-credentials-each-needs
related_decisions: []
related_implementations:
- services/homepage/config/services.yaml
- services/homepage/config/custom.js
- services/homepage/metrics/server.py
- services/homepage/metrics/sources.json
related_tests:
- tests/service-integration.py
- tests/homepage-k3s.py
- tests/homepage.py
tests_justification: ""
verification_commands:
- .venv/bin/python tests/service-integration.py
- .venv/bin/python tests/homepage-k3s.py
- .venv/bin/python tests/homepage.py
evidence:
- '2026-12-08 worker (offline): cards corrected in cc1cbdc0, tests/homepage-k3s.py added to Validate in d3590384; service-integration, homepage-k3s and homepage tests pass; no link was requested, the list to check is in the task body'
- '2026-12-08 04:38Z read live by the lead: adguard.doku-lab.net answers 302 to its login page; pve-compute.doku-lab.net 200; the Grafana dashboard link redirects to Grafana''s sign-in; the wiki answers 404 to an anonymous request for any page (guests are denied by design; docs/guides/garage is in the export); the Hubble query returns hubble-relay and hubble-ui ready; AdGuard on 192.168.0.71 answers, 192.168.0.70 did not (its host node was down, so 1 of 2 was the truth)'
- '2026-12-08 worker round 2 (review of a0c61855): PENDING static, wiki pages by the exporter''s rules, node facts compared tolerant of wording, resolver pair tied to the internal_resolvers role, claims narrowed; offline tests pass'
- '2026-12-08 05:14Z: round 2 reviewed: mergeable (one nit: the node-card rule compares facts with digits only). Config digest recomputed on the merge with TASK-127''s card change (32d4b9517a6b8426, the test''s own algorithm)'
program:
  repo: homelab-iac
  stage: operational-verification
  agent: 'claude-worker session, claude-opus-5-5 at medium, 2026-12-08'
  workspace: /srv/agent-work/task-133-homepage-audit
  branch: worktree-task-133-homepage-audit
  pr: ''
  ci: none
  artifacts: []
  blockers: []
  authorization: 'granted 2026-12-08: the directive N of the operator (engineering integration, platform polish and software lifecycle), saved under .local/reviews/directives; approval boundaries unchanged except the decommissioning of Plane within its stated prerequisites'
  workstream: Home Services
---

# Homepage reconciled with the service inventory: no retired service, no installation placeholder, native widgets where they exist

## Goal

Every card of the dashboard says the truth about a service that exists: a destination a person opens, a name, an
icon of one family, a description that does not go stale, a state that turns red or says "no fresh data" when its
backend does not answer, and native widgets only where they need no administrator credential.

## Context

- Operator's request of 2026-12-08 (the brief of this task); earlier audit TASK-100, Garage interfaces TASK-101, PBS
  card TASK-127 (not touched here), pool runner TASK-078 (blocked: ci-runner-02 does not exist).
- Facts used: `services/netbox/inventory.yaml` (devices), `ansible/vars/dns.yml`, `ansible/vars/edge.yml`, the guest
  placement read live on 2026-12-04 ([handoff](../docs/handoff.md)), the Home Assistant guide (no Apple Home since
  2026-12-03).
- Native widgets: [Homepage v2.8.0 service widgets](../docs/reference/external/homepage-v2-8-0-service-widgets-credentials-each-needs.md).

## Acceptance criteria

- [x] No card names a retired service or a machine that is not deployed; no installation placeholder outside the
  PBS card (TASK-127).
- [x] Proxmox node descriptions match NetBox's record; AdGuard covers both resolvers; OpenProject checked.
- [x] Every card: icon of the dashboard-icons PNG family (Remote desktop group excepted), HTTPS link by name with a
  DNS answer (AdGuard: plain HTTP, recorded), no API path, a service status line (HEALTH_CARDS) that stops claiming a state after 2 min.
- [x] `tests/service-integration.py` fails for each class of defect fixed; `tests/homepage-k3s.py` runs in Validate.
- [ ] The lead checks the links listed below from the LAN and the new status lines on the live dashboard.

## Audit table (2026-12-08)

| Card | Destination | Checked | Wrong | Changed | Open, and why |
|---|---|---|---|---|---|
| AdGuard DNS | http://adguard.doku-lab.net (was http://192.168.0.20) | DNS answer, the role's firewall (port 80 open to the LAN on both VMs), icon | raw address; described dns-01 only; state checked the shared address only | link by name; "two resolvers"; status = dns-01 and dns-02 each answer (kind `urls`) | plain HTTP: AdGuard has no TLS route, one would need DNS and edge changes, not done; native widget needs the admin login: not added |
| Authentik | https://auth.doku-lab.net | DNS, edge, health URL in-cluster | nothing | none | native widget needs view-User/Event rights: not appropriate |
| Grafana | https://grafana.doku-lab.net | DNS, edge, /api/health | nothing | none | native widget calls /api/admin/stats (server admin): not appropriate |
| NetBox | https://netbox.doku-lab.net | DNS, route | nothing | none | no native widget |
| Forgejo | https://git.doku-lab.net | DNS, edge | nothing | none | `gitea` widget possible with a read-only token of a bot account (notification, repository, issue read); the lead's credential; not added |
| CI runners | Actions page of homelab-iac | runner roots, TASK-078 | named ci-runner-02, which does not exist; its status watched it, so the card was red for a machine never deployed | description without machine names; status watches ci-runner-01 only | add ci-runner-02 to `sources.json` when TASK-078 deploys it (the test refuses it before) |
| Windmill | https://windmill.doku-lab.net | DNS, route, version check | nothing | none | no native widget |
| Headlamp | https://headlamp.doku-lab.net | DNS, chart route | nothing | none | no native widget |
| Hubble | https://hubble.doku-lab.net | route (LAN + Authentik), status | state checked the interface only; without the relay it shows no flow | status = hubble-ui and hubble-relay Deployments ready (kube-state-metrics, kind `deployments`) | the operator's own click (TASK-100); access log (TASK-103); needs kube-state-metrics to cover kube-system (lead reads the line) |
| Argo CD | https://argocd.doku-lab.net | DNS, route | "keeps every k3s service in sync" overstated (Cilium and Hubble come from the k3s role) | "GitOps · k3s applications from Git" | `argocd` widget possible with a local read-only account's token; the lead's credential; not added |
| OpenProject | https://openproject.doku-lab.net | link, icon openproject.png (exists upstream), group Services, status /health_checks/default (no forward auth on the route, so the check reaches the application; 5xx when its database fails) | nothing | none | no native widget |
| Renovate | the bot's Forgejo page | CronJob status | nothing | none | |
| Phase, Vaultwarden, Wiki.js | their names | DNS, edge or route | nothing | none | no native widgets |
| Nextcloud | https://cloud.doku-lab.net | DNS, edge | nothing | none | `nextcloud` widget possible with the read-only `NC-Token` (serverinfo); the lead's credential; not added |
| Seerr, Radarr, Sonarr, Prowlarr | their names, media.doku-lab.net paths | DNS, routes | nothing | none | widgets need the administrator API key: not appropriate |
| Home Assistant | https://homeassistant.doku-lab.net | guide | "Apple Home": not used since 2026-12-03 | "Home automation · lights · Matter" | widget needs a long-lived user token: not appropriate |
| Jellyfin, qBittorrent VPN | their names | sidecar widgets | nothing | none | native widgets would duplicate the sidecar with an admin key or the full login |
| Router | https://pfsense.doku-lab.net | icon | pfsense.svg, the only SVG of the page | pfsense.png | widget needs a package on the router: not appropriate |
| Switch | https://switch.doku-lab.net | icon qnap.png (QSS switch) | nothing | none | the `qnap` widget is for QTS NAS, not the switch |
| k3s, PostgreSQL | Headlamp; Grafana dashboard `postgresql` (exists) | descriptions (three servers, three members) | nothing | none | the Kubernetes integration would need a service account with cluster read access, so it stays disabled on purpose |
| Garage | https://wiki.doku-lab.net/docs/guides/garage (was the source file on Forgejo) | TASK-101 state | "opens its guide" placeholder wording; documentation link to the source instead of the published wiki | wiki page; "Shared S3 · TrueNAS app · guide and buckets" | administration interface and object browser: TASK-101 (in review, not merged); nothing done here, it exposes the admin API |
| Workstation | Grafana virtual-machines?var-host=mgmt-control-01 (dashboard exists) | icon, text | mdi icon outside the family; description named the machine | ubuntu-linux.png; "Operator workstation · lead, workers, merge gate" | |
| PVE Management, Core, Infra, Lab, Compute | their names | placement of 2026-12-04 against the descriptions | Core listed storage and runner (on pve-compute) and missed DNS and edge; Infra listed DNS and PostgreSQL (it runs edge-01 and the media containers); Lab missed Authentik and dns-02; Management "control plane"; Compute a dated note | descriptions are the hardware of NetBox's record (CPU, RAM, disk or NIC): a live migration cannot make them wrong; the widget shows the guests | |
| TrueNAS | https://truenas.doku-lab.net | | nothing | none | `truenas` widget needs an API key: the page never calls the NAS API |
| Proxmox Backup Server | https://pbs.doku-lab.net | | "being installed" | untouched (TASK-127) | exempted by name from the placeholder test until TASK-127 |
| Remote Desktop (header) | https://pve-compute.doku-lab.net (was "#") | | no destination | opens Proxmox, where the machines are started | mdi/si icons kept in this group (its own style) |
| Win11 Dev, Win11 Game | RDP launchers | | nothing | none | |

Status lines (custom.js): an HTTP check is red on no answer, 404 or 5xx; 401/403 count as answering (login pages).
New: when the services collector's data is older than 120 s, or the page has had no snapshot for 120 s (sidecar down,
or an expired sign-in answering the login page), every service status line (the cards of HEALTH_CARDS) reads "No
fresh data · checked N min ago" in red instead of keeping its last colour.

Still open (review of a0c61855, finding 2): the widgets keep their last state when the snapshot stops or their own
collector stalls: the Proxmox node cards (online/offline and figures), the k3s, PostgreSQL and TrueNAS widgets and the
Remote desktop running dots. The age check reads `updated_at.services` only. Each of these widgets draws its own figures
and colours in its own function, so the same rule means one age per collector (`proxmox`, `k3s`, `postgres`, `truenas`)
and a stale state in each renderer: a change of the widgets' code rather than of the cards, left for a follow-up so this
change stays a reconciliation of the cards. It shows no false green that was not there before.

Links for the lead to check from the LAN: http://adguard.doku-lab.net, https://wiki.doku-lab.net/docs/guides/garage,
https://pve-compute.doku-lab.net (Remote Desktop header),
https://grafana.doku-lab.net/d/virtual-machines?var-host=mgmt-control-01. On the live page: the AdGuard line
("2 of 2 answering"), the Hubble line ("2 of 2 ready"), the CI runners line ("1 of 1 reporting"), the Router and
Workstation icons.

AdGuard opens AdGuard Home's own sign-in over plain HTTP, as the raw address did (review finding 9): the
"authentication behaviour" item stays open for this card; HTTPS needs an edge route and a DNS change for the name.

Not done, for the lead: the sidecar still collects Plex every 10 s although no card draws it; credentials for the
optional widgets above (Argo CD read-only account, Forgejo read-only bot token, Nextcloud NC-Token).

## Verification

```
.venv/bin/python tests/service-integration.py
.venv/bin/python tests/homepage-k3s.py
.venv/bin/python tests/homepage.py
```

## Tests

| Test file | Covers | Command | Result |
|-----------|--------|---------|--------|
| tests/service-integration.py | `card_content`: raw address, no DNS answer, plain HTTP, API path, a wiki page the exporter does not publish (scripts/wiki-export.py rules), icon family, placeholder or dated text, machine names, retired services, node facts (sizes, models) against NetBox's record, non-empty and tolerant of wording, machines of the static PENDING table; `members_status`: kinds `urls` and `deployments`, the resolver pair against ansible/roles/internal_resolvers, the stale rule in custom.js | `.venv/bin/python tests/service-integration.py` | PASS; on main's cards the new check reports 14 failures covering every defect above |
| tests/homepage-k3s.py | config digest; cards, widgets and sources agree; now a Validate step | `.venv/bin/python tests/homepage-k3s.py` | PASS |

## Evidence

| Check | Result | Reference (commit / output / doc) | Date |
|-------|--------|-----------------------------------|------|
| offline tests | PASS (service-integration, homepage-k3s, homepage) | cc1cbdc0, d3590384 | 2026-12-08 |
| links and live status lines | not verified (no contact with homelab services) | list above | 2026-12-08 |

## Completion summary

_Not completed: the live check of the links and status lines is the lead's._
