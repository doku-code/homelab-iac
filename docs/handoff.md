---
title: Current handoff and next steps
description: 'Read first in a new session: what exists, where the state lives, how to work from agent-compute-01, what the operator still has to do.'
published: true
tags:
- guide
- current
- handoff
- workstation
- pve-management
editor: markdown
date: '2027-01-01T00:00:00.000Z'
dateCreated: '2026-11-14T00:00:00.000Z'
---

# Current handoff and next steps

> **ID:** GUIDE-handoff · **Type:** guide · **Status:** current · **Updated:** 2027-01-01 · **Source:** Homelab/homelab-iac · commit [b0b6f5879363](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/b0b6f58793638264b8ab8eb1af6a09b4920bb721/docs/handoff.md) · `docs/handoff.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/handoff.md)
>
> **Related:** [homelab-iac — project vision and overview](/docs/project-overview) · [Target homelab platform architecture](/docs/architecture/platform) · [agent-compute-01: the headless orchestration VM](/docs/guides/agent-compute) · [CI runners: the pool, the publication process, rebuild and capacity expansion](/docs/guides/ci-runners) · [ADR-030 — OpenProject owns the operational backlog after the cutover; Git keeps desired state, decisions and evidence](/docs/decisions/adr-030-openproject-owns-the-operational-backlog-after-the-cutover-g) · [OpenProject cutover runbook](/docs/guides/openproject-cutover-runbook) · [ADR-009: Management VM as a GNOME admin workstation](/docs/decisions/adr-009-management-vm-gnome-admin-workstation) · [ADR-010: New Proxmox cluster founded on pve-management](/docs/decisions/adr-010-new-proxmox-cluster-on-pve-management) · [ADR-012: External NVMe-backed Kubernetes storage, TrueNAS for backups, Ceph later](/docs/decisions/adr-012-external-nvme-storage-truenas-backups) · [ADR-014: Dedicated Forgejo deployment runner](/docs/decisions/adr-014-dedicated-forgejo-deployment-runner) · [New Proxmox cluster inventory](/docs/investigations/new-proxmox-cluster-inventory) · [Legacy homelab inventory](/docs/investigations/legacy-inventory) · [pve-management bootstrap — readiness and implementation plan](/docs/investigations/pve-management-bootstrap) · [M001 — Management workstation](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/milestones/M001-bootstrap-pve-management.md) · [M003 — Dedicated Forgejo deployment runner](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/milestones/M003-deployment-runner.md)

Short, current state for a new session. Vision and decisions: [project overview](/docs/project-overview).
Update this page when the current work changes; Git keeps the history.

**The backlog is OpenProject** since the cutover
([ADR-030](/docs/decisions/adr-030-openproject-owns-the-operational-backlog-after-the-cutover-g),
[runbook](/docs/guides/openproject-cutover-runbook)): the lead starts from `make openproject-cycle`
([orchestration guide](/docs/guides/engineering-orchestration#the-cycle-on-openproject)). The records in `tasks/` and
`milestones/` are history: `harness status`, injected at session start, shows them as they stood at the cutover.
Plane is decommissioned ([TASK-126](/docs/guides/plane-decommissioning)).

## How we work (operator preference)

Build the new homelab incrementally with the infrastructure we have: deploy, migrate, reclaim the
hardware, repeat. Deliver working infrastructure in small, tested, reviewable steps; reuse existing
modules, roles and Compose files; no abstraction before it is needed. **Deliberately postponed** until
the rebuild has matured: remote OpenTofu state and locking, automated or off-site backups, a disaster
recovery design, PKI, advanced secret lifecycle. Use what exists (local state, Phase today, TrueNAS
and PBS when a migration needs a copy). Target stack and roadmap: [project overview](/docs/project-overview)
(k3s first, external NVMe-backed storage, TrueNAS for backups only). Basic safety stays: plan before apply, operator approval for mutations, no
secrets or state in Git, never destroy a workload before its replacement works.

## Current work: installing physical hosts

Order set by the operator on 2027-01-01. Decisions: [ADR-036](/docs/decisions/adr-036-bare-metal-provisioning-uses-the-official-proxmox-network-in)
(installation) and [ADR-037](/docs/decisions/adr-037-physical-identity-and-hardware-inventory-in-netbox) (identity and inventory);
procedure: [network provisioning](/docs/guides/network-provisioning). The state of each item is on its work package.

1. **First:** `pve-rack` over the network (#1108, #1107, #1237): a full installation on a disposable VM, then the plan, then
   the operator's approval. **No physical disk is erased without that approval.**
2. **Then:** hardware identity records and reports in NetBox (#1296), components as Modules (#1295).
3. **After that:** one collector with wider coverage (#1297). `pve-k3s-01` to `03` follow `pve-rack`.

## Infrastructure now

| Item | State |
|------|-------|
| New cluster `doku-lab` | Proxmox VE 9.3.1 on all four nodes (the lead read it on 2026-12-31), quorate, 4 nodes since 2026-12-30: `pve-management` .10, `pve-core` .11, `pve-lab` .16, `pve-compute` .14 ([inventory](/docs/investigations/new-proxmox-cluster-inventory)); four votes, quorum 3, so one node may fail until `pve-k3s-01` joins. `pve-infra` .12 left the cluster on 2026-12-30 21:34Z (#1100, #1115): renamed `pve-rack` in NetBox on 2027-01-01 (same machine, same record, status planned; #1104), standalone permanently, a non-critical rack utility host (#1189), waiting for its network installation; parked for the host alerts (`services/parked-hosts.yaml`). Below, as read before that. Read from the cluster on 2026-12-04 (`pvesh get /cluster/resources`): memory used/total `pve-compute` 24/30 GiB, `pve-core` 14/31, `pve-infra` 3/8, `pve-lab` 17/28, `pve-management` 23/31; guests per node: `pve-compute` deploy-runner-01 (302), ci-runner-01 (303), mgmt-secrets-01 (308), mgmt-vault-01 (309), k3s-server-01 (310), storage-01 (350), pg-03 (363), the operator's stopped Windows VMs 501, 502, 503, 700, 701 (on `pve-compute` as of 2026-12-06); `pve-core` ts-router-01 (306), k3s-server-02 (311), pg-01 (361), dns-01 (370), infra-edge-02 (373); `pve-lab` k3s-server-03 (312), infra-identity-01 (354), pg-02 (362), dns-02 (371); `pve-infra` infra-edge-01 (372), media containers 381–385; `pve-management` mgmt-control-01 (100), ts-router-02 (307), infra-observability-01 (355), home-assistant-01 (390). **Moved since (Proxmox migrations, WP #594):** on 2026-12-14 ts-router-02 (307), infra-observability-01 (355) and home-assistant-01 (390) from `pve-management` to `pve-infra` (`local-lvm`), mgmt-vault-01 (309) from `pve-compute` to `pve-management` (`mgmt-vms`, the thin pool on `vg_mgmt_vms`, on that node only); on 2026-12-15 mgmt-secrets-01 (308) and k3s-server-01 (310) from `pve-compute` to `pve-management` (`mgmt-vms`, through `pve-infra`). On 2026-12-30 `pve-infra` was emptied before it leaves the cluster (#1100, #1101): infra-observability-01 (355) to `pve-management` (`mgmt-vms`), home-assistant-01 (390) and the media containers 381–386 (parked, stopped) to `pve-core` (`core-vms`), infra-edge-01 (372) and ts-router-02 (307) to `pve-compute` (`lab-vms`). The two VM roots follow by their plans; the edge and media states still name `pve-infra` for the seven moved containers, and since it left the cluster their plans fail (HTTP 595) until those entries are dropped (`make edge-state-drop`, `make media-state-drop`) and the containers adopted at their nodes, a step the operator decides (#1118; [a container moved by hand](/docs/guides/proxmox-hosts#a-container-moved-by-hand)). k3s: three servers v1.35.8+k3s1, 12.6 of 22 GiB memory in use, storage classes `local-path` and `nvme-shared` (NFS CSI) |
| `agent-compute-01` VM 300, 192.168.0.30 on `pve-compute` | **The operator workstation and the only OpenTofu executor** since 2026-12-20: the lead session, the worker sessions (`/srv/agents/workers/`) and the timers (ci-collector, netbox-autosync, os-patching-report; runbook row 11, 2026-12-22) run here. Headless: reached from the Mac over SSH, Zed and Claude Code's Remote Control ([guide](/docs/guides/agent-compute)) |
| `mgmt-control-01`, VM 100, 192.168.0.39 | The former workstation: **deleted on 2026-12-29** (operator's decision, #764), with its disks. Its last backup (2026-12-28) stays on the backup server under the ordinary retention. The address is free; VMID 100 stays unused while that copy is kept (the backup rules leave 100 out) |
| Forgejo | Forgejo 17.0.1 as a TrueNAS application (data on `fast-pool/apps/forgejo`, repositories on `tank/forgejo_repos`); `git.doku-lab.net` through the edge pair. Its migration off TrueNAS is a separate, later plan; its backup to backup-pool: #761, under review |
| `pve-compute` **192.168.0.14** | Ryzen 9 9950X3D. The old environment until 2026-11-24: emptied, separated from its one-node cluster `homelab`, renamed from `pve-lab`, upgraded and joined to `doku-lab` as its fifth node (in place, no reinstall; `.local/legacy-reset-2026-11-24.log`). Disks since 2026-12-06: boot disk Samsung PM981a 256 GB (VG `pve`: root 64 GiB, swap 8 GiB, thin pool `data` 144 GiB = `local-lvm`, empty); guests on the Samsung 990 PRO 2 TB (VG `vg_lab_vms`, storage `lab-vms`), every volume including the cloud-init drives. Its former boot disk, the 970 EVO 1 TB, is now `pve-core`'s service disk. Since 2026-11-24 it hosts both runners (VM 302 with 4 GiB, VM 303), `k3s-server-01` (until 2026-12-15, now on `pve-management`) and `pg-03`, moved there live (`qm migrate --online --with-local-disks`, `.local/rebalance-2026-11-24.log`); `dns-01` moved from `pve-infra` to `pve-core`, so `pve-infra` hosts nothing. `storage-01` followed the same day, its disks on `lab-vms`. The token of OpenTofu has its role on `/storage/lab-vms` too (operator's word, 2026-11-25) and the root `terraform/stacks/storage` is applied: no drift. Its limit is memory: 26 of 30 GiB assigned. The token of OpenTofu has its role on `/nodes/pve-compute` (operator's word); it may not delete files, so the image copies the moved VMs came from stay on their old nodes |
| `pve-core` **192.168.0.11** disks (since 2026-12-06) | Lenovo ThinkStation P350 Tiny. Boot disk Samsung PM981a 256 GB (VG `pve`: root 40 GiB, swap 8 GiB, thin pool `data` 168 GiB = `local-lvm`, no guest volume). Service disk Samsung 970 EVO 1 TB (whole-disk PV, VG `vg_core_vms`, thin pool `data` 907 GiB) = storage `core-vms` (lvmthin, images and rootdir, `nodes pve-core`): every volume of VM 311, 361, 370 and CT 306, 373, cloud-init drives included. The Kingston NV1 (SNVS1000G) 1 TB that was its only disk is out of the machine, not reused yet. GRUB waits for a key without a keyboard on this firmware: `/etc/default/grub.d/headless.cfg` (countdown style, 5 s), placed by hand ([Proxmox host guide](/docs/guides/proxmox-hosts#headless-boot-on-pve-core)). Which storage a new guest uses: [same guide](/docs/guides/proxmox-hosts#which-storage-a-new-guest-uses-on-each-node) |
| NetBox follows the cluster | A user timer on the workstation (`netbox-autosync.timer`, every 15 minutes, `make netbox-autosync-install`) reads the cluster and the hosts' own hardware and switch port and writes what changed (also whether a guest starts with its host), with the rules of `netbox-apply` (never deletes). A guest that is gone is flagged `Not on Proxmox`; removing a record stays `make netbox-prune`. Log: `journalctl --user -u netbox-autosync`. A successful run pushes its time to VictoriaMetrics (`AutomationJobStale`, job `netbox-autosync`, after 30 minutes without one). A root that was never applied is marked `unapplied: true` under `iac_roots` ([checklist](/docs/guides/adding-a-service)) |
| Legacy services | On the old host and TrueNAS (as of 2026-11-24): Nextcloud, Plex, qBittorrent, Vaultwarden, Caddy (CT204, only `git`, `cloud` and the public tunnel). The validation runner moved on 2026-11-24 to `ci-runner-01` (VM 303, 192.168.0.33, on `pve-compute` since 2026-11-24, root `terraform/stacks/ci-runner`, TASK-033; CT301 still exists with its runner service stopped and disabled); Vaultwarden moved to k3s on 2026-11-24 (TASK-032; the operator signed in, the old container CT206 was deleted the same day); **since 2026-11-24 the old host holds only CT301 and the stopped originals of VM 501 and 502**: the operator removed the other stopped guests (Caddy CT204, print server CT203, Garage CT209, tfstate CT300, desktop VMs, templates) before reinstalling the host to join `doku-lab`; NetBox still lists them for review. **Deleted from the old host on 2026-11-21 on the operator's word, after their replacements ran: AdGuard (CT200), Homepage (CT201), Wiki.js (CT202), Windmill (CT210), Infisical (VM 207), monitoring (VM 208), the Stage A k3s VMs (303 to 305).** Their Terraform roots (`deb13-monitoring`, `pve-lab-k3s`, `pve-core-windmill`) describe guests that no longer exist: never apply them |
| Runners | By trust ([ADR-025](/docs/decisions/adr-025-ci-execution-architecture-one-validation-label-on-a-general), proposed; [guide](/docs/guides/ci-runners), as it stood on 2026-12-10): `ci-runner-01` (VM 303, pve-compute, 4 GiB, one job slot) serves **every** registration, the public ones included, through `ansible/vars/ci-runner-01-interim.yml` (`make ci-runner-configure` passes it by default; without it homelab-iac, doku-ci and doku-platform-ci lose their runner). The pool runner `ci-runner-02` (TASK-078, merged 2026-12-05) does not exist: no node passed its capacity check (read 2026-12-09) and the operator's decisions (egress filter, node) are open. Once it exists, `ci-runner-01` becomes the trusted runner with the publication process `publish`, **off by default**. `deploy-runner-01` (VM 302) runs the gated deployments; the merge gate runs on the validation guest. Adding a repository: one entry in `ci_runner_connections` (`ansible/playbooks/configure-ci-runner.yml`) and one UUID/token pair per runner in the store |
| `home-assistant-01` VM 390, 192.168.0.91 on `pve-core` (`core-vms`) since 2026-12-30 (#1101; `pve-infra` from 2026-12-14, `pve-management` before; TASK-040, 2026-11-30) | Home Assistant OS, 2 vCPU, 4 GiB, 64 GiB, outside k3s; <https://homeassistant.doku-lab.net>, and <http://homeassistant.home.arpa> straight to the VM. Owner account done. Matter first (2026-12-02): the official Matter Server app is installed and running; the bulbs go in by native Matter from the Home Assistant app on a phone (the household's devices: kept in the private notes), Home Assistant is the only controller (no Apple Home, 2026-12-03), nothing Govee-specific deployed. Lighting from Git since 2026-12-03 (`services/home-assistant/packages`, `make home-assistant-config`): looks per room, welcome home, nobody home, evening, movie. A Core restart hung the VM's kernel once (io_uring, reset needed: guide). The API token at `/home-assistant`, the last bulbs and backups are the operator's steps; WLED once its controller is built: [guide](/docs/guides/home-assistant-the-vm-first-sign-in-devices-backups-and-rest). No backup exists yet |
| Moved from the old host, 2026-11-21 | The two Tailscale routers are the same containers on doku-lab: CT306 `ts-router-01` on `pve-core`, CT307 `ts-router-02` on `pve-compute` (`lab-vms`) since 2026-12-30 (#1101; `pve-infra` from 2026-12-14, WP #594, `pve-management` before), same addresses and Tailscale identities; their copies on the old host were deleted. No root defines them yet, and the legacy root `pve-tailscale-routers` describes where they used to be: never apply it. Two stopped Windows VMs (old 400 and 401) were copied to `pve-core` as VM 700 and 701 and stay off; the originals were deleted from the old host on 2026-11-24 on the operator's word. Two more stopped desktop VMs, 501 and 502, were copied to `pve-core` on 2026-11-24 with the same VMIDs (`vzdump` to `qmrestore`, both `exit 0`) and stay off; their originals remain on the old host until the operator says otherwise. NetBox: tunnel `tailscale-lan` with both routers, `make netbox-discover-tailscale` |
| Switch | QNAP QSW-M3216R-8S8T at 192.168.0.3. Alloy on `infra-observability-01` reads its port counters over SNMPv3 every 60 s (#319; its 32-bit byte counters then read low above about 570 Mbit/s on a port; `services/observability/infrastructure.alloy` and `snmp.yml`; sign-in in the secret store, path `/switch`, written to `/etc/alloy-snmp/auth.yml` by `make observability-agents`); Grafana dashboard "Switch", alert group `network` (TASK-031). The switch only has the classic interface table: no port names, no address table |
| Access point | TP-Link EAP720 at 192.168.0.2 (switch port 3, 2.5 Gbit/s). Alloy on `infra-observability-01` reads it over SNMP v2c every 60 s (#1044; it answers that VM only): state, bytes, frames, errors and discards of `eth0`, `br0` and the radios `wifi0` and `wifi1` (band not confirmed), and the number of connected clients, never the client table (`snmp.yml` module `eap_if`; community in the secret store, path `/access-point`, written to `/etc/alloy-snmp/access-point.yml` by `make observability-agents`); Grafana dashboard "Access point" (Network), alerts `AccessPointSilent` and `AccessPointTransmitErrors`. 32-bit counters only: rates read low above about 570 Mbit/s a minute. No processor, memory or signal strength over SNMP |

One host is named `pve-lab` (.16) since the old one was renamed `pve-compute` (.14) on 2026-11-24. **Always use
IPs**: what `pve-lab.doku-lab.net` and the other node names answer on the LAN resolver has not been read since then
(before, the name went to the old side's proxy, .24, and the new nodes had no records); the lead reads it
(`dig +short pve-lab.doku-lab.net @192.168.0.20`) before relying on a node's name.

## Working from agent-compute-01

- Access: from the Mac over SSH (`ubuntu@192.168.0.30`), Zed's remote development and Claude Code's Remote Control;
  no desktop, no RDP ([access](/docs/guides/agent-compute#access-from-the-mac)). The lead's session after a reboot:
  [#642](/docs/guides/agent-compute#the-orchestrators-session-after-a-reboot-642).
- Layout: the lead's checkout `~/repos/homelab-iac` (branch `main`, `origin` = Forgejo
  `https://git.doku-lab.net/Homelab/homelab-iac.git`, `github` = push mirror), with its `.local/`; one clone per worker
  under `/srv/agents/workers/` (`scripts/agent-worker.sh`); every path and its variable:
  [layout](/docs/guides/agent-compute#layout), [workstation layout](/docs/guides/engineering-orchestration#workstation-layout).
  Tools: [toolchain inventory](/docs/guides/agent-compute#toolchain-inventory).
- Documentation: published by `harness-wiki-publish.yml` on each push to `main` to one portal, Wiki.js
  (`scripts/wiki-export.py`, [guide](/docs/guides/wiki), ADR-029); the Forgejo built-in wiki is no longer published
  (TASK-111), homelab-iac's Wiki tab links to the portal (`make forgejo-external-wiki-plan`). The maps' tables and
  diagrams are written by `make docs-maps`; run it after changing what a map shows or `make wiki-check` fails. Never
  edit wiki pages by hand.
- The OpenTofu states live **only** in the lead's checkout, beside the code (`terraform.tfstate`, `terraform.tfvars`,
  0600, git-ignored; ADR-008): never create a fresh one. The root of VM 100 (`pve-management-control`) was removed with
  the VM on 2026-12-29, its state emptied first.
- Legacy roots: their local states are archived, inactive, in `.local/legacy-state-archive-2026-11-16.tar` (0600).
  To work on one root (M010), extract only that root's files into the checkout; Make refuses any legacy root whose
  endpoint is a new-cluster address.
- Credentials: from the secret store, Phase since 2026-11-18 (`.local/secret-store`, the Phase CLI against
  `https://phase.doku-lab.net`): prefix Make targets with `scripts/secrets.py run /<path> --` (Proxmox:
  `/pve-management`). That token's role is granted on `/vms` (every VM in the cluster),
  `/storage/local`, `/storage/local-lvm`, `/nodes/pve-management`, `/nodes/pve-core` and vmbr0, plus `/storage/lab-vms`
  (2026-11-25); a role on `/storage/core-vms` is not recorded. Read-only cluster audit outputs: `.local/audit/2026-11-16/`.
  SSH: the lead's key `~/.ssh/id_ed25519` (public part `keys/mgmt-control-01.pub`, named after the former
  workstation) logs in as `root` on the four new nodes; not on `.14`. Forgejo push access: the lead's personal access
  token in Git's credential store (0600, moved with the home), reused by Make and the lead for pushes and Forgejo API
  calls (runner registration, dispatches); workers hold no Forgejo credential.
- The lead session runs in Claude Code's Auto Mode with an operator-approved configuration in the account's user
  settings (2026-12-07; private, outside Git): [orchestration guide](/docs/guides/engineering-orchestration#the-leads-auto-mode-configuration).

## What the operator still has to do

Open items that need the operator, as the guides record them; each becomes a decision work package in OpenProject
when it is acted on:

- Open the secret store's recovery bundle once and keep a copy outside the homelab (Phase, PostgreSQL backups).
- NetBox: where each device sits in the rack and the switch ports of the NAS, pfSense, the access point and the old
  host (NetBox below).
- Authentik: link the Phase account; the personal account with a second factor (Authentik below).
- CI: the decisions that block `ci-runner-02` (egress filter, node); the revocation of the old package token
  ([SDK releases](/docs/guides/ci-runners#sdk-releases-first-setup-task-113)), if not done.
- Media: indexers in Prowlarr (the operator's accounts).

## Current and next work

- **M025, the cutover to OpenProject** ([TASK-097](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-097-cutover-to-openproject-as-the-one-operational-backlog-lead-s.md)):
  the work packages, their state and the next work are in OpenProject. Still to do there: the demonstration with two
  workers ([checklist](/docs/guides/openproject-cutover-runbook#the-demonstration-checklist-acceptance-criterion-3)); Plane is
  decommissioned (2026-12-09, [record](/docs/guides/plane-decommissioning), TASK-126).

- **M001 completed** 2026-11-17: Thincast two-stage login confirmed by the operator (TASK-009).
- **M002 completed**: cluster formed by the operator, audited read-only.
- **M003 completed** 2026-11-17 ([ADR-014](/docs/decisions/adr-014-dedicated-forgejo-deployment-runner),
  [TASK-014](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-014-bootstrap-deployment-runner-vm.md)): `deploy-runner-01`, VM 302, 192.168.0.32 on
  `pve-compute` since 2026-11-24, `pve-core` before (6 vCPU / 8 GiB), Forgejo runner 10, label `homelab-deploy`; state on this workstation only, secrets
  in the secret store at `/deploy-runner` (Phase; Infisical `dev:/deploy-runner` until 2026-11-18). Deploy flow: Forgejo → Actions → Deploy (root, `plan`) →
  `make deploy-runner-review DEPLOY_ROOT=<root>` → `make deploy-runner-approve …` → Deploy (`apply`, SHA256)
  ([runbook](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/terraform/stacks/deploy-runner/README.md)). `main` is protected in Forgejo (push/merge only `doku-code`, no force-push, 2026-11-17).
- **M004 completed** 2026-11-17 ([TASK-015](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-015-k3s-cluster-on-doku-lab-first-server-on-pve-lab.md)):
  k3s `k3s-server-01`, VM 310, 192.168.0.40, on `pve-management` since 2026-12-15 (storage `mgmt-vms`; `pve-compute` from 2026-11-24, `pve-lab` before), embedded etcd, Traefik + ServiceLB; `kubectl` works
  here (`~/.kube/config`, context `doku-lab`); token in the secret store at `/k3s`; state on this workstation only.
  Rebuild a node: `make k3s-cluster-plan K3S_CLUSTER_REPLACE=<name>` → apply → `k3s-cluster-hostkeys` →
  configure (commands in TASK-015). Add servers as tfvars entries in `terraform/stacks/k3s`.
  **Never rebuild `k3s-server-01` this way while the others run:** it is the init node (first server by name,
  `k3s_init_node`), and `ansible/roles/k3s/templates/config.yaml.j2` gives it `cluster-init: true` instead of
  `server:`; on the empty data directory of a rebuilt VM that starts a second, empty cluster instead of rejoining
  etcd (finding of WP #594; a guard is proposed as a separate work package). Until that guard exists, a rebuilt
  init node must first leave etcd and rejoin as a joining server, by hand.
  **Three servers since 2026-11-18** ([TASK-021](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-021-k3s-servers-on-pve-core-and-pve-lab-three-etcd-members.md)):
  `k3s-server-02` (VM 311, .41, pve-core) and `k3s-server-03` (VM 312, .42, pve-lab), three etcd members,
  Traefik on every node. Since 2026-11-24 each server is on its own host (`k3s-server-01` on pve-management since 2026-12-15, pve-compute before): the cluster survives the loss
  of any one. **Since 2026-11-25 the kubeconfig and every published name use the shared address `192.168.0.45`**,
  held by one server at a time (kube-vip v1.3.2, ARP, manifest from `ansible/roles/k3s`; the Traefik Service has
  it as an external IP so the client address survives). Takeover measured without a failed request. Still on
  `.40`: the `*.192.168.0.40.sslip.io` names the VMs push metrics and logs to (their certificate names that address).
  **Since 2026-12-01 the pod network is Cilium 1.20.5** ([TASK-041](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-041-cilium-replaces-flannel-and-kube-proxy-on-the-k3s-cluster-wi.md),
  [ADR-019](/docs/decisions/adr-019-cilium-is-the-pod-network-of-the-k3s-cluster-native-routing)): native routing, no
  Flannel, no kube-proxy, Hubble for flows; the chart is a manifest written by `ansible/roles/k3s` and installed by
  k3s itself, never by Argo CD. Inspect with `kubectl -n kube-system exec ds/cilium -c cilium-agent -- cilium-dbg status`
  (`service list` for Services). Never change the pod network node by node: the stop–write–reboot procedure and
  the way back are in TASK-041 (the `pre_cilium` VM snapshots were deleted on 2026-12-01). Hubble's interface: <https://hubble.doku-lab.net> (LAN, Authentik).
- **M005 completed** 2026-11-17: Headlamp at `https://headlamp.doku-lab.net/` (LAN only); sign in through Authentik, or with `HEADLAMP_ADMIN_TOKEN` (store path `/headlamp`) when Authentik is down. Redeploy: `scripts/secrets.py run /authentik -- make headlamp-deploy HEADLAMP_DEPLOY_APPROVED=yes`.
- **M006 completed** 2026-11-17 ([TASK-017](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-017-shared-nfs-storage-vm-on-pve-core-and-nvme-shared-storagecla.md)):
  `storage-01` (VM 350, 192.168.0.50; on `pve-compute` since 2026-11-24, both disks on its storage `lab-vms`, the 2 TB
  NVMe; moved live, operator's order) exports NFS to the k3s nodes; **user data uses
  `storageClassName: nvme-shared`** (Retain), app data may use the default `local-path`. One host, one disk,
  no backup yet. After a k3s rebuild: `make storage-csi-deploy` and `make headlamp-deploy`.
- **M007 completed** 2026-11-17 ([TASK-018](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-018-postgresql-platform-three-patroni-vms-outside-k3s-with-a-vir.md),
  [ADR-015](/docs/decisions/adr-015-postgresql-runs-on-three-patroni-vms-outside-k3s)): shared PostgreSQL 18 (17 until 2026-11-27, [upgrade guide](/docs/guides/postgresql-major-version-upgrade-how-the-shared-cluster-move)) on
  `pg-01` (VM 361, .61, pve-core), `pg-02` (VM 362, .62, pve-compute since 2026-12-12), `pg-03` (VM 363, .63, pve-lab since 2026-12-12, the lowest failover priority: pve-lab is a buffer; on pve-compute from 2026-11-24;
  it was leader when its host rebooted that day and could not rejoin until the role allowed Patroni its own replication
  connection on localhost: it then rewound by itself, 2026-11-25) under
  Patroni with automatic failover. **Applications connect to `192.168.0.60:5432` with `sslmode=require`**,
  from the k3s nodes only. New application database: add the name to `ansible/vars/postgresql-apps.yml`,
  store `PG_APP_<NAME>_PASSWORD` in the secret store path `/postgresql`, run `make postgresql-configure`.
  State of the cluster: `make postgresql-status`. Backups since 2026-12-07 (TASK-070, in progress;
  [guide](/docs/guides/postgresql-backups)): pgBackRest with WAL archiving into the Garage bucket `doku-pg-backup`, a daily
  timer, the first full backup and a restore drill on a fresh disposable VM passed. Still open: a restore to a chosen
  point in time, the key-recovery run from the recovery bundle, and the bundle's copy outside the homelab.
- **M008 in progress** ([TASK-019](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-019-phase-on-k3s-with-the-shared-postgresql-and-migration-from-i.md)):
  Phase Console v2.79.0 runs at `https://phase.doku-lab.net/` (LAN only), **since 2026-12-02 on its own VM**
  `mgmt-secrets-01` (VM 308, `192.168.0.38`, `pve-management` since 2026-12-15, storage `mgmt-vms`; `pve-compute` before;
  [TASK-043](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-043-phase-on-its-own-vm-mgmt-secrets-01-under-docker-compose-beh.md)): Docker Compose
  project in `/opt/phase` from `ansible/roles/phase_console`, served by the edge pair, database on the shared
  PostgreSQL, so the store is up while k3s is down. Redeploy:
  `scripts/secrets.py run /phase /postgresql -- make phase-configure PHASE_CONFIGURE_APPROVED=yes` (with the store
  down: the same four values from the recovery bundle). The chart in k3s was removed on 2026-12-02 (operator's
  word). Minimum password length 10, rewritten at the frontend's start (review it at every Console upgrade). **Phase is the active
  secret store** since 2026-11-18 (`.local/secret-store`; 42 keys migrated and verified):
  `scripts/secrets.py run /path… -- command`, `set /path`, `recovery-export`. Open: the operator opens the
  recovery bundle once and keeps a copy outside the homelab. Infisical (VM 207, old host) was shut down
  on 2026-11-18 and deleted on 2026-11-21 (Legacy services above).
- **Observability deployed** 2026-11-17 ([TASK-020](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-020-lean-observability-prometheus-loki-grafana-and-alloy.md)):
  Grafana at `https://grafana.doku-lab.net/` (LAN only; `admin` with `GRAFANA_ADMIN_PASSWORD` from
  store path `/monitoring`), dashboard "Overview". VictoriaMetrics (since 2026-11-24, [TASK-034](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-034-victoriametrics-replaces-prometheus-vmalert-evaluates-the-ru.md); 90 days), vmalert and Loki on `infra-observability-01` since 2026-12-02 (see the edge paragraph); Alloy in the
  cluster and on every VM, allow-listed metrics only. Redeploy: `make observability-configure` (the VM) and
  `make observability-deploy` (the cluster's collectors); new VM: `make observability-agents`. Grafana has one dashboard per platform since 2026-11-27, in six folders since 2026-12-09 (one subdirectory of `services/observability/dashboards` each, `foldersFromFilesStructure`; uids unchanged): Overview (`Overview`), Network (`Internet`, `Switch`, `Access point`), Infrastructure (`Proxmox hosts`, `Virtual machines`, `Kubernetes`, `PostgreSQL`, `TrueNAS`), Applications (`Service health`, `Accessibility`), Engineering (`CI`, `Versions`), Maintenance (`Backups`, `OS patching`); all but Overview, Switch, TrueNAS and Proxmox hosts are written by `scripts/grafana-dashboards.py` (a panel is one line there, `FOLDERS` places each). Since 2026-12-02 what needs no Kubernetes is collected on `infra-observability-01` itself (`services/observability/infrastructure.alloy`, appended to its agent, written locally): the switch, pfSense, the edge pair, probes of the Internet, pfSense, each DNS server and the edge every 15 s, and of 15 services' own addresses every minute. `cluster.alloy` keeps the Kubernetes jobs, TrueNAS's exporters and the probes of what admits only the cluster (four Services, Radarr, Sonarr, Prowlarr). Proven by stopping the three k3s servers for twelve minutes (M015): every service outside k3s answered, and the alerts reached Discord. The agent with hardware sensors runs on the five Proxmox hosts (`make observability-hosts`). Alerts are posted to the operator's Discord channel by Alertmanager (webhook from the store, `DISCORD_ALERT_WEBHOOK`).
- **Edge migration in progress** 2026-11-18 ([TASK-022](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-022-edge-migration-certificates-caddy-sites-on-traefik-adguard-a.md)):
  Traefik serves a Let's Encrypt wildcard for `*.doku-lab.net` (cert-manager, Cloudflare DNS-01:
  `make ingress-certs-deploy`). **LAN DNS is `dns-01`** (VM 370, `192.168.0.70`, pve-core) **with the standby `dns-02`** (VM 371, `192.168.0.71`, pve-lab,
  since 2026-11-27 after `pve-core` froze and took the LAN's only DNS with it): AdGuard Home from
  `ansible/vars/dns.yml` on both; keepalived gives `192.168.0.20` to the one that answers DNS (the primary when both do)
  and moves it in about five seconds: change a name there, then
  `scripts/secrets.py run /dns -- make dns-configure DNS_CONFIGURE_APPROVED=yes`. The legacy AdGuard (CT200),
  Caddy (CT204) and monitoring VM (208) no longer exist. Operator rule: one replica per k3s service for now.
- **Edge proxy pair** since 2026-12-01 ([ADR-020](/docs/decisions/adr-020-recovery-critical-services-run-on-their-own-guests-outside-k),
  [TASK-042](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-042-edge-proxy-pair-outside-k3s-infra-edge-01-and-infra-edge-02.md),
  [M015](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/milestones/M015-recovery-critical-services-outside-k3s.md)): **every name has one front door**. A name
  whose application runs in k3s answers `192.168.0.45` (Traefik in the cluster); a name whose backend is outside
  k3s answers `192.168.0.21`, the shared address of `infra-edge-01` (CT 372, `pve-compute` since 2026-12-30, `.72`) and
  `infra-edge-02` (CT 373, `pve-core`, `.73`): Traefik 3.7 as a binary, its own wildcard certificate on each,
  keepalived. Git, cloud, TrueNAS, Plex, qBittorrent, PBS, dropper, pfSense, the switch, the four Proxmox hosts,
  Jellyfin, Seerr, Home Assistant and Phase are there: they answer while the cluster is down. Routes:
  `ansible/vars/edge.yml`, then `scripts/secrets.py run /ingress -- make edge-configure EDGE_CONFIGURE_APPROVED=yes`
  (no restart); state: `make edge-status`. The root's state is on this workstation only, like the others.
  Home Assistant, Phase, Vaultwarden and Authentik joined on 2026-12-02 (20 names). **Authentik** runs on its
  own VM `infra-identity-01` (VM 354, `192.168.0.54`, `pve-core` since 2026-12-12; Docker Compose in `/opt/authentik`, database on
  the shared PostgreSQL; [TASK-045](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-045-authentik-on-its-own-vm-infra-identity-01-under-docker-compo.md)).
  `scripts/secrets.py run /authentik /postgresql -- make authentik-deploy AUTHENTIK_DEPLOY_APPROVED=yes` configures
  the VM and applies the blueprints, without the cluster. In k3s only the Service `authentik-server` (it names the
  VM) and the sign-in paths of the cluster's names remain (`services/authentik/access.yaml`). **Observability** runs on its own VM
  `infra-observability-01` (VM 355, `192.168.0.55`, `pve-management` since 2026-12-30, see below; VictoriaMetrics, vmalert, Alertmanager, Loki
  and Grafana under Compose in `/opt/observability`;
  [TASK-046](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-046-observability-on-its-own-vm-infra-observability-01-with-vict.md)). Its place on
  `pve-management` is temporary (#1101): that node holds the secret store, the password manager and a k3s server, so
  monitoring moves a second time, to `pve-core`, once `k3s-server-02` and `pg-01` have left it for the new hardware
  (#1099); until then a fault of `pve-management` takes monitoring with it. Rules:
  `services/observability/alerts.yml`; dashboards: `services/observability/dashboards`; apply either with
  `scripts/secrets.py run / /monitoring /postgresql /authentik -- make observability-configure OBSERVABILITY_CONFIGURE_APPROVED=yes`.
  Agents push to `metrics.doku-lab.net` / `logs.doku-lab.net` on the edge (write paths, managed hosts only). In k3s
  only the collectors remain, with Services `victoria-metrics` and `loki` that lead to the VM. **Vaultwarden** runs in its own
  container `mgmt-vault-01` (CT 309, `192.168.0.31`, `pve-management` since 2026-12-14, storage `mgmt-vms`; Podman, vault in the shared PostgreSQL;
  [TASK-044](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-044-vaultwarden-in-its-own-container-mgmt-vault-01-behind-the-ed.md)): redeploy with
  `scripts/secrets.py run /postgresql -- make vaultwarden-configure VAULTWARDEN_CONFIGURE_APPROVED=yes`. The old routes in `services/ingress` are removed.
  **The public tunnel's connector (cloudflared) runs on both edge containers** since 2026-12-02, with the token
  of the store path `/ingress`: public Git and cloud no longer pass through k3s.
- **NetBox deployed** 2026-11-18 ([TASK-023](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-023-netbox-on-k3s-initial-inventory-reconciliation-and-ansible-i.md),
  [ADR-016](/docs/decisions/adr-016-netbox-is-the-inventory-and-ipam-source-of-truth-populated-f)):
  `https://netbox.doku-lab.net` (LAN only; user `admin`, password at `/netbox` in the secret store), NetBox
  4.7.5 on k3s with the shared PostgreSQL. Keep it current after a root changes: `netbox-discover` →
  `netbox-plan` → `netbox-apply` (commands below); next steps in ADR-016.
- **NetBox filled in** 2026-11-20/21 ([TASK-030](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-030-netbox-as-the-full-inventory-real-hardware-ports-cables-gues.md),
  [ADR-018](/docs/decisions/adr-018-netbox-holds-the-physical-inventory-git-says-what-a-device-i)): real device
  types and ports, the switch (QNAP QSW-M3216R-8S8T at 192.168.0.3 since 2026-11-22) and the access point
  (192.168.0.2), hardware of the four doku-lab hosts read by `make netbox-discover-hardware`, their cables to
  the switch as the switch announces them, roles for the old guests. **What a device is lives in
  `services/netbox/inventory.yaml`; where it sits (rack, position), asset tags and comments live in
  NetBox.** Diagrams: Topology Views and Floorplan in NetBox's menu (plugins pinned in
  `services/netbox/access.yaml`, installed on the volume `netbox-plugins`). Every root's `*-plan` target now
  checks its VMIDs and addresses against NetBox (skips itself when NetBox is away). The
  [inventory page](/docs/reference/infrastructure-inventory) is rewritten by `scripts/secrets.py run /netbox --
  make netbox-docs`. The rack (`rack-01`, 27 U Sysracks cabinet), pfSense's hardware (Lenovo M75q Gen 2)
  and the switch's port layout are as the operator stated them on 2026-11-21. **Open, needs the operator:**
  where each device sits in the rack (drag it in NetBox's rack view, or `position` in the file), the switch
  ports of the NAS, pfSense, the access point and the old host (`cables` in the file; automation has no
  login on the switch and only hears what the switch announces to the Proxmox hosts). 5 records still flagged
  `needs-review`: the old host, three stopped containers (print server, Garage, tfstate), the DHCP range.
- **Argo CD deployed** 2026-11-18 ([TASK-024](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-024-argo-cd-on-k3s-and-netbox-as-its-first-application.md)):
  `https://argocd.doku-lab.net` (LAN only; user `admin`, password at `/argocd` in the secret store). It keeps
  the applications of `services/argocd/apps/` in sync with `main` on Forgejo (about three minutes after
  a push; it never deletes on its own): `netbox`, `headlamp`, `monitoring`, `phase`, `ingress` (cert-manager,
  certificates, routes), `storage` (NFS CSI driver), `windmill`. **A service is changed by a commit, not by `helm` or
  `kubectl apply`**: manual changes are reverted. The `<name>-deploy` Make targets now only write the Secrets
  that are not in Git and register the Application; they are needed on a rebuilt cluster or when a secret
  changes. Argo CD itself: `make argocd-deploy`. Traefik stays managed by k3s.
- **Windmill deployed** 2026-11-18 ([TASK-025](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-025-windmill-on-k3s-reading-its-data-from-netbox.md)):
  `https://windmill.doku-lab.net` (LAN only; user `admin@windmill.dev`, password at `/windmill` in the secret
  store), workspace `homelab`. Scripts live in `windmill/` and are published with
  `scripts/secrets.py run /windmill -- make windmill-push`. **Automation reads infrastructure data from
  NetBox**: configuration contexts, ranges and services are defined in `services/netbox/inventory.yaml`,
  written by `netbox-apply`, and read by the scripts `f/netbox/*`. Open: a private Forgejo repository and a
  token for the scheduled NetBox export (`make netbox-export` works locally); a flow that reserves an address
  and triggers the deployment runner.
- **Authentik deployed** 2026-11-18 ([TASK-026](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-026-authentik-on-k3s-and-single-sign-on-for-argo-cd-grafana-netb.md),
  [ADR-017](/docs/decisions/adr-017-authentik-is-the-single-sign-on-of-the-platform-declared-in)):
  `https://auth.doku-lab.net` (LAN only; user `akadmin`, password `AUTHENTIK_BOOTSTRAP_PASSWORD` at
  `/authentik` in the secret store). Argo CD, Grafana, NetBox and Windmill sign in through it; members of
  its group `homelab-admins` are administrators everywhere; every local administrator still works.
  Applications are the blueprints of `services/authentik/blueprints`; `scripts/secrets.py run /authentik --
  make sso-check` signs in to each one and reports. The Proxmox hosts sign in through the realm
  `authentik` since 2026-11-20 (`make proxmox-sso`; `root@pam` and the tokens unchanged). Headlamp signs in
  through it since 2026-11-20: the three k3s API servers accept Authentik's identity tokens of the client
  `headlamp` (`ansible/roles/k3s/defaults`, names and groups prefixed `oidc:`), and `oidc:homelab-admins` is
  bound to cluster-admin (`services/headlamp/access.yaml`); the token login still works without Authentik.
  Open: Forgejo (left alone on the operator's word, 2026-11-20; sources
  are declared only in its administration pages or its command line), Phase (the operator links the account),
  the operator's personal account with a second factor.
- **Homepage moved to k3s** 2026-11-19 ([TASK-027](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-027-homepage-on-k3s-behind-authentik-rearranged-for-the-doku-lab.md),
  completed): `https://home.doku-lab.net` is `services/homepage` (Homepage and a widget data API), behind
  Authentik forward authentication (first use: `AUTHENTIK_FORWARD_AUTH`, embedded outpost, one outpost route
  for every name). Redeploy: `scripts/secrets.py run / /homepage -- make homepage-deploy
  HOMEPAGE_DEPLOY_APPROVED=yes`; after a change under `config/` or `metrics/`, `make homepage-k3s-check` gives
  the digest to put in `deployment.yaml`. Completed 2026-11-20: read-only Proxmox token `homepage@pve`,
  credentials of the old dashboard copied from CT201 to the store, CT201 stopped. qBittorrent shows offline
  because its application is stopped on TrueNAS.
- **Wiki on k3s** 2026-11-20 ([TASK-029](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-029-wiki-js-3-on-k3s-showing-this-repository-s-documentation.md),
  completed): `https://wiki.doku-lab.net` is Wiki.js 3.5 (`services/wiki`, official chart, shared PostgreSQL,
  no volume). Its pages are this repository's documentation: `scripts/wiki-export.py` writes the page tree to
  the branch `wiki` (CI does it on every change of `main`), the wiki pulls that branch every five minutes.
  Since TASK-088 it is the DokuLab portal: domain pages, provenance on every page, the SDK repositories' released
  documentation, freshness alerts ([guide](/docs/guides/wiki)).
  **Edit the repository, never the wiki**: a page changed in the wiki is overwritten. Redeploy:
  `scripts/secrets.py run /wiki /postgresql -- make wiki-deploy WIKI_DEPLOY_APPROVED=yes`, then
  `scripts/secrets.py run /wiki /authentik -- make wiki-configure WIKI_CONFIGURE_APPROVED=yes` (site, proxy
  trust, Git storage, Authentik sign-in, through the wiki's API). Local administrator: `admin@doku-lab.net`,
  password at `/wiki` in the store.
- **Workstation graphics** 2026-11-20 ([TASK-028](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-028-workstation-vm-renders-on-the-host-s-graphics-adapter.md),
  completed): VM 100 (`mgmt-control-01`, deleted 2026-12-29) had the host's Intel adapter
  (`profile.gpu_mapping`), 12 cores and Proxmox protection; its desktop's pitfalls are in TASK-028.
- **Media services (test), parked since 2026-12-30** (#1101: stopped on `pve-core`, `onboot` 0, until the operator
  chooses their node, #1099; [un-parking](/docs/guides/media-stack#parked-since-2026-12-30)) 2026-11-27 ([TASK-036](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-036-media-stack-on-pve-infra-jellyfin-seerr-radarr-sonarr-prowla.md),
  [guide](/docs/guides/media-stack)): one unprivileged container per service on `pve-infra` (operator's choice of
  2026-11-26, instead of the first Compose VM): `jellyfin` 381 `.81`, `seerr` 382 `.82`, `radarr` 383 `.83`, `sonarr` 384
  `.84`, `prowlarr` 385 `.85` (root `terraform/stacks/media`, role `media_service`, native installs pinned by
  checksum). qBittorrent is the NAS's own app (`qbit-vpn`). Seerr and the three Arr tools use the shared PostgreSQL.
  The NAS's Plex library and downloads are NFS shares for `192.168.0.12`: Jellyfin reads the library; since 2026-12-09 Radarr writes its `Movies`, Sonarr its `Series` and `Animes`, both read `downloads/complete` read-only (`make media-mounts`, guide "Storage"); Jellyfin uses the node's graphics device. Names: `jellyfin`, `seerr` (their
  own sign-in) and `media.doku-lab.net` (the tools, behind Authentik). The first version, the VM `media-01` (380, `.80`), was deleted on 2026-11-27 on the
  operator's word. **Open:** no indexer in Prowlarr (operator's accounts). State: `make media-status`.
- **TrueNAS** 2026-11-27 ([TASK-037](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-037-truenas-under-management-metrics-in-grafana-apps-as-code-hou.md),
  [guide](/docs/guides/truenas-metrics-alerts-and-apps-as-files)): metrics, a Grafana dashboard and alerts; the apps
  `qbit-vpn` and `plex` as files with `make truenas-plan` / `truenas-apply`. API key in the store path `/truenas`.
- **Operator roadmap (2026-11-17):** all items are deployed.

## Commands

| Purpose | Command |
|---------|---------|
| The backlog: ready work, assignments, unread notifications | `make openproject-cycle` |
| A readable copy of the backlog (`.local/openproject-export/`) | `make openproject-export` |
| Task records as they stood at the cutover (history) | `.venv/bin/harness status` |
| Offline checks | `make mgmt-check` (all checks: `harness.yaml` verification commands) |
| Re-apply the workstation's configuration (agent-compute-01, idempotent) | `make agent-compute-configure AGENT_COMPUTE_CONFIGURE_APPROVED=yes` ([guide](/docs/guides/agent-compute#plan-apply-configure-the-leads-steps)) |
| Add a workstation tool | the role `ansible/roles/agent_compute` ([toolchain inventory](/docs/guides/agent-compute#toolchain-inventory)), then re-apply |
| Read a node | `ssh root@192.168.0.1x` (IPs only) |
| Inventory: snapshot Proxmox (read-only) | `scripts/secrets.py run /pve-management -- make netbox-discover NETBOX_SOURCE=doku-lab`; `scripts/secrets.py run / -- make netbox-discover NETBOX_SOURCE=legacy` |
| Inventory: show, then write the difference | `scripts/secrets.py run /netbox -- make netbox-plan` (saves the plan, prints its digest), then `… make netbox-apply NETBOX_APPLY_APPROVED=yes NETBOX_PLAN_DIGEST=sha256:…` |
| Ansible inventory from NetBox | `scripts/secrets.py run /netbox -- make netbox-inventory` |

## Appearance (Charcoal Titanium, prepared 2026-11-27)

[TASK-039](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-039-charcoal-titanium-one-design-system-for-the-services-interfa.md),
[guide](/docs/guides/charcoal-titanium-the-shared-design-system-and-each-service): shared design tokens
(`services/_shared/theme/tokens.json`, `make theme`, `make theme-check`), a static preview, and adapters for Homepage,
Authentik, Argo CD, Forgejo (file only) and AdGuard Home. **Committed, not pushed and not deployed**: the push itself
deploys Homepage and Authentik.

## pfSense (read, and one change by hand)

Since 2026-11-27 the operator lets the workstation read pfSense: its `node_exporter` package is scraped (job
`pfsense`), and the key `~/.ssh/pfsense_ed25519` opens SSH as `admin`. **Nothing on pfSense is changed without the
operator's go for that change.** One change so far, on the operator's go: an upload limiter of 46 Mbit/s with
FQ-CoDel (the line is 400/50) and a floating match rule on WAN out, so that a saturated upload (qBittorrent on
the NAS) queues in pfSense, which lets small flows pass first, instead of in the modem. Record and way to put it
back: `services/pfsense/upload-limiter.php`. Backup of the configuration before it: `/root/config-before-upload-limiter.xml`
on pfSense. Verified: rule and FQ-CoDel scheduler loaded, traffic counted, download untouched. **Not verified:** the
latency while qBittorrent really fills the upload (no torrent was uploading at the time).

## Known issues

- DNS: two servers since 2026-11-27 (`dns-01` on `pve-core`, `dns-02` on `pve-lab`) share `192.168.0.20`; each keeps its own
  statistics and query log. With both down, internal names and package downloads fail.
- `pve-management` loses 3 to 7 % of the full-size frames it receives in bursts (Intel I219 port on switch port 5;
  the switch's counters show it sends them all; `pve-core` had the same until it moved to SFP+): transfers into it
  from faster hosts run at 20 to 60 Mbit/s. A new patch cable changed nothing (2026-12-02); next step: another
  network adapter. Measurements, workaround and what is left to try:
  [known issue](/docs/issues/bursts-of-full-size-frames-are-lost-on-the-way-into-the-inte).
- The internet link drops for one to two minutes at a time on most days (seen in the tunnel and Tailscale
  logs since October 2026); cause not identified, pfSense is out of scope. The `netprobe` user service logged each
  dropout per hop to `.local/netprobe.log` on mgmt-control-01; it was not moved to agent-compute-01.
- `pve-management` runs kernel 7.0.14-28, the other nodes -29: reboot it during approved maintenance.
- One corosync link on the shared 1 GbE LAN, one SSD per node: no physical HA yet.
- Docker-published ports bypass `ufw`; bind development containers to `127.0.0.1`.
- mgmt-control-01's desktop (RDP from Wi-Fi clients, GDM after a cold boot, one session per user, the GPU as primary
  display and its udev rule, `make mgmt-gpu-switch` and `gpu_mapping`): the VM is parked; these are in TASK-028 and
  this page's history.
- Debian generic cloud images ship without `qemu-guest-agent`, while `headless-vm` enables the agent: the
  first apply of such a VM waits the full 15-minute agent timeout and only warns. `doku.infra.headless_baseline` installs
  the agent; until then, refreshes of that VM wait as well.
