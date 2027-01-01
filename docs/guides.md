---
title: Guides
description: 'Guides: index of docs/guides/ in the homelab-iac repository'
published: true
tags:
- index
editor: markdown
---

# Guides

> Generated from the repository: [docs/guides/](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/guides/)

## Documents

| Document | Status | Summary |
|----------|--------|---------|
| [Adding a service](/docs/guides/adding-a-service) | current | Where a new service's deployment goes, and the service integration contract as the checklist its change and its task must meet |
| [agent-compute-01: the headless orchestration VM](/docs/guides/agent-compute) | draft | agent-compute-01, the headless orchestration VM on pve-compute: deployment, /srv/agents layout, toolchain inventory, access from the Mac, and the migration runbook from mgmt-control-01 |
| [Project agent contract](/docs/guides/agent-worker-rules) | current | The provider-neutral contract every project agent and delegated worker follows: discovery, claim, report, block, resume, recovery and security rules. |
| [Alerts: what fires, what to read first](/docs/guides/alerts) | current | What the alerts added after the 2026-12-07 outage mean and what to read first, the inhibitions, Kubernetes rules without kube-state-metrics, the safe delivery test, the platform's own metrics. |
| [Charcoal Titanium](/docs/guides/charcoal-titanium-the-shared-design-system-and-each-service) | current | The design tokens, the preview, what each service takes from them and how, how to change, deploy and undo a theme. |
| [CI runners: the pool, the publication process, rebuild and capacity expansion](/docs/guides/ci-runners) | current | Which runner serves whom, what a job can reach, how to deploy or add a runner, run a publication, an SDK release or a new ci-base version, and verify the boundaries. |
| [Agent conversations that come back by themselves](/docs/guides/claude-rc) | current | claude-rc@<project>: an agent conversation that comes back by itself after a crash or a reboot; project file, recovery, readiness, limits, alerts, hand-over from a session started by hand |
| [Disposable VM](/docs/guides/disposable-vm) | current | How make disposable-vm-up\|down\|list\|check claim a NetBox slot, plan and guard one VM, apply, configure and verify it, and remove it again; exit codes, state, guards and recovery. |
| [Engineering orchestration](/docs/guides/engineering-orchestration) | current | How the lead Claude Code session delegates, isolates and tracks work across repositories, how many agents run at once, what a worker may touch, and how a resumed session reconciles state. |
| [Firewall log pipeline](/docs/guides/firewall-log-pipeline) | current | pfSense logs into Loki via the observability VM's Alloy: firewall events (contract, DB-IP Lite GeoIP, alerts, the per-minute metrics Loki records) and other programs' lines as a second stream; pfSens… |
| [Forgejo backup](/docs/guides/forgejo-backup) | current | What of Forgejo is copied to backup-pool and how (three replications, a daily pg_dump), its budget and alerts, the inventory, and make forgejo-restore-exercise |
| [Garage](/docs/guides/garage) | current | The central S3 service on TrueNAS: administration interface behind Authentik, deployment, consumers, ZFS snapshots and replica, restore exercise, recovery, addressing style |
| [Home Assistant](/docs/guides/home-assistant-the-vm-first-sign-in-devices-backups-and-rest) | current | Operate home-assistant-01: how it was built, the owner's steps, the Matter-first smart home (Govee bulbs by native Matter, Home Assistant the only controller), backups and restore |
| [k3s node preferences and the return to the preferred node](/docs/guides/k3s-node-preferences-and-the-return-to-the-preferred-node) | current | Where each application workload prefers to run, how to read and change a preference, how to pause the descheduler, and what the lead checks at rollout. |
| [Kiosk VM: migration and recovery runbook](/docs/guides/kiosk-vm) | current | The kiosk VM's runbook: first deployment, host requirements, mappings, the cable, cold migration, backup, recovery without the display, the console back, no HA |
| [Media services (parked)](/docs/guides/media-stack) | current | Parked since 2026-12-30 and how to un-park; what runs where, how a request travels from Seerr to the real library, what of the NAS is writable and why, the recycling bin, and how to operate, test, ba… |
| [Name resolution on guests](/docs/guides/name-resolution-on-guests) | current | Which resolver list each guest gets, why systemd-resolved stuck on a public resolver, the internal pair as the VMs' only resolvers, the alert, the runbook and the live checklist. |
| [OpenProject cutover runbook](/docs/guides/openproject-cutover-runbook) | current | TASK-097: the operator's ten cutover steps as lead commands with the expected last lines, stop conditions, the rollback to Plane and the proof that no write reaches Plane |
| [Migrating the task records into OpenProject](/docs/guides/openproject-migration) | archived | scripts/openproject-migrate.py plan\|apply\|verify: the task records and the last Plane export into OpenProject, scratch run first, then the real run, rerun, verify, and the cutover freeze. |
| [OpenProject structure as code](/docs/guides/openproject-structure) | current | The DokuLab structure in OpenProject 18.0.1 CE: structure.yaml, the administration checklist, plan/apply through API v3, queries, boards, roles, live checks. |
| [OpenProject Community Edition](/docs/guides/openproject) | current | OpenProject 18.0.1 CE on k3s via Argo CD: shared PostgreSQL, Garage, Phase secrets, Authentik identity over LDAPS (ADR-017 exception), live checklist, backup, rollback (TASK-092) |
| [Operating-system patching: how each class of host is patched, read and restarted](/docs/guides/operating-system-patching) | current | Per class of host: patch mechanism, owner, restarts, window, pending reboot and last patch; the read-only daily report, its metrics, alerts and dashboard, and what is not managed |
| [Discovery and installation USB sticks: preparation on the Mac](/docs/guides/operator-media-preparation-mac) | current | Preparing the discovery sticks and the per-machine installer stick from a Mac: what each stick holds, the commands, what is not ready yet. |
| [ThinkStation P340 Tiny with Intel AMT: operator procedure, phases A to M](/docs/guides/operator-procedure-p340-amt) | current | The operator's procedure for the three P340 Tiny with Intel AMT, phases A to M: what is verified and what is still to validate on our hardware. |
| [Beelink mini PC (`pve-rack`, former `pve-infra`): operator procedure, phases A to M](/docs/guides/operator-procedure-pve-rack) | current | The operator's procedure for the Beelink mini PC reinstalled as the standalone pve-rack (the former pve-infra), phases A to M, G to J not applicable. |
| [Penpot agent sessions](/docs/guides/penpot-agent-sessions) | current | Unattended Penpot MCP for a project's agents: a headless Chromium per project as its own account, a tab per file, verified readiness, leases, idle stop, a prototype viewer, limits, recovery |
| [Penpot project onboarding](/docs/guides/penpot-project-onboarding) | current | How an independent project uses the shared Penpot over MCP: team, automation identity, key in its own Phase application, Claude Code entry, validation, rotation |
| [Penpot](/docs/guides/penpot) | current | Penpot 2.20.0 on k3s (chart 1.17.0): shared PostgreSQL, Garage, own Valkey, Authentik OIDC, no SMTP; runbook with the compatibility check (#683) |
| [Plane decommissioning: what was removed, the recovery archive, how to restore](/docs/guides/plane-decommissioning) | current | TASK-126: Plane destroyed live on 2026-12-09; the age-encrypted final archive (where, checksum, contents), how to restore its database, what stays on purpose and the five live steps after the removal… |
| [Plane Community Edition on k3s](/docs/guides/plane) | archived | Plane CE in k3s: deployment, sign-in, backups, and the program in Plane: projects, states, ownership, reconciliation, events, the worker broker, messages, promotion, recovery. |
| [PostgreSQL backups](/docs/guides/postgresql-backups) | current | Native backups of doku-pg with pgBackRest into the Garage bucket doku-pg-backup: design, sizing, key custody and recovery, alerts, the restore drill and the lead's live checklist |
| [PostgreSQL major-version upgrade](/docs/guides/postgresql-major-version-upgrade-how-the-shared-cluster-move) | current | What make postgresql-upgrade does, what it leaves behind, how to go back, and what the move from 17 to 18 on 2026-11-27 showed. |
| [Provisioning data contracts](/docs/guides/provisioning-data-contracts) | current | The provisioning documents (observation, host intent, input, plan, envelope, installation result): ids, producers, consumers, schemas, compatibility policy, how to change one. |
| [Proxmox Backup Server on TrueNAS](/docs/guides/proxmox-backup-server-on-truenas-install-configure-register) | current | How the PBS VM on TrueNAS is built from the repository (VM file, unattended ISO, role pbs), its clients and their encryption keys, registered on doku-lab as a controlled operation, monitored, capacit… |
| [Proxmox hosts](/docs/guides/proxmox-hosts) | current | Which storage a new guest uses on each node of doku-lab, the disks behind them, and the headless boot setting of pve-core |
| [Proxmox installation media on the shared storage `media`](/docs/guides/proxmox-installation-media) | current | The NFS storage media on the NAS holds every ISO, template and import image once; registration, privileges, adding and retiring images, audit, NAS outages, the lead's checklist |
| [Proxmox VE automated installation](/docs/guides/proxmox-ve-automated-installation) | current | From a validated deployment input to a host-specific Proxmox VE installer ISO: stages, plan digest, refusals, what the installer checks and what the tooling adds, artifact disposal. |
| [Rack display kiosk](/docs/guides/rack-display-kiosk) | current | The rack display's kiosk: Cage and Chromium on Debian 13, a Grafana playlist through a loopback proxy holding a read-only token; recovery, display hours, health, what is unverified |
| [Rack Display](/docs/guides/rack-display) | current | The Grafana folder Rack Display: six pages for a 2560x720 kiosk, the playlist Git owns, the kiosk's read-only service account and token, what that identity can still reach, and what no series gives |
| [Security dashboards](/docs/guides/security-dashboards) | current | The Grafana folder Security: Security Operations (the event-driven live map wall) and Firewall Analytics, what they query and cost, how the live map draws and its delay, what to check after deployment |
| [Shared building blocks: modules, the collection and the packages](/docs/guides/shared-building-blocks) | current | What homelab-iac takes from shared repositories, where it is pinned, and how to add a guest or a role the modular way |
| [Suricata IDS on pfSense: baseline, staged activation, acceptance and rollback](/docs/guides/suricata-ids-activation) | draft | Switching on the passive IDS of ADR-033: resource baseline and thresholds, four stages with non-disruptive validation, rollback, and the text of the operator's decision work package. |
| [Topology views](/docs/guides/topology-views) | current | The Grafana folder Topology: five views drawn from the topology model (overview, L2, L3, workloads, applications), what each shows and lacks, the encodings of kind, confidence and state, the stable l… |
| [Tracing a failed request](/docs/guides/tracing-a-failed-request) | current | How every name is checked as a person meets it (TASK-104); from a time and a name to the access line, the Authentik event and the application's log; what is redacted before Loki. |
| [TrueNAS: metrics, alerts, apps and storage as files](/docs/guides/truenas-metrics-alerts-and-apps-as-files) | current | How the NAS is watched, and how its apps and its datasets, zvols and NFS shares are described, compared and applied from the repository |
| [Validation guest: the merge gate's steps units on pve-compute](/docs/guides/validation-guest) | draft | Plan, apply and configure validation-01 (VM 305), the credential-free guest where the lead runs the gate's steps units over SSH; first run, rebuild, removal and the packet filter's rules. |
| [Vulnerability-Lookup](/docs/guides/vulnerability-lookup) | draft | Vulnerability-Lookup 7.3.0 on k3s (#543): placement, image, feeders, sizes, deployment, feed-freshness alerts, backup, CVE resolution for enrichment (unknown is never zero) |
| [Wiki.js documentation portal](/docs/guides/wiki) | current | How the documentation reaches Wiki.js, its one portal: the export, what stays on Forgejo, navigation, provenance, SDK repositories, Wiki tabs, alerts, the Charcoal Titanium theme, access and backup. |
