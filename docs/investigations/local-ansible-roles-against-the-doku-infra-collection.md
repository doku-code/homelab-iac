---
title: Local Ansible roles against the doku.infra collection
description: 'The 25 local roles against doku.infra: generic or one service''s own, and the interface requested for the first two to move.'
published: true
tags:
- investigation
- current
- ansible
- collection
editor: markdown
date: '2026-12-09T00:00:00.000Z'
dateCreated: '2026-12-09T00:00:00.000Z'
---

# Local Ansible roles against the doku.infra collection

> **ID:** INV-local-ansible-roles-against-the-doku-infra-collection · **Type:** investigation · **Status:** current · **Updated:** 2026-12-09 · **Source:** Homelab/homelab-iac · commit [4cb98f4f6355](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/4cb98f4f635562909c2f841d78f849d5e4020c44/docs/investigations/local-ansible-roles-against-the-doku-infra-collection.md) · `docs/investigations/local-ansible-roles-against-the-doku-infra-collection.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/investigations/local-ansible-roles-against-the-doku-infra-collection.md)
>
> **Related:** [DokuLab engineering program](/docs/architecture/dokulab-program) · [TASK-060 — Ansible collection doku.infra: generic roles as a versioned collection](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-060-ansible-collection-doku-infra-generic-roles-as-a-versioned-c.md)

## Question

Which of the roles in `ansible/roles/` are not about one service of this repository and belong in the collection
`doku.infra` (work package 355)? The collection at v0.1.0 holds `headless_baseline`, `guest_base` and `nfs_server`.

## Method

Read at commit bec92b7f: each role's tasks, defaults and templates (grouped reading for the single-service roles:
task names, defaults head, lookups), the `roles:` and `include_role` entries of every playbook, and the tests that
read a role. Nothing was run against a host. The work package counts 26 roles; the tree holds **25**.

## Findings

A role moves when its tasks hold no decision of this repository, every homelab value can be a variable, it has a
live consumer, and the move leaves the same tasks and the same result. "Stays" names the condition it fails.

`no_log` marks roles that handle a secret; a move keeps it.

| Role | Configures | Used by (playbook) | Verdict and reason | Tied to this repository by | Collection overlap |
|---|---|---|---|---|---|
| `internal_resolvers` | systemd-networkd drop-in: only the internal DNS pair as a link's resolvers | `configure-resolver`, `-authentik`, `-observability`, `-phase`, `-disposable-vm` | **Generic, moves first** | default addresses, group name `dns`, task ids in the file header | none |
| `forgejo_runner` | Forgejo Actions runner instances on rootful Podman (`no_log`) | `configure-ci-runner`, `-forgejo-runner-migration`, `bootstrap-forgejo-runner-migration` | **Generic, moves first** | default instances (three repositories' connections and image labels), registry host | none; `deploy_runner` installs the same binary |
| `tailscale_subnet_router` | Tailscale package, forwarding, subnet routing, first registration (`no_log`) | `configure-tailscale-routers` | Generic, **not in the first move**: the registration reads this homelab's Infisical project inside the role, a store being replaced; moving it means restructuring the secret hand-over, not renaming | advertised route in the tasks, `.infisical.json`, `/tailscale/` path | none |
| `k3s` | k3s servers and agents, Cilium, kube-vip, Traefik settings, API sign-in (`no_log`) | `configure-k3s` | Stays: the role is this cluster's definition (ADR-019 choices fixed in its templates), one consumer; revisit with a second cluster | VIP, cluster name, OIDC issuer, `K3S_TOKEN` path; read by several tests | none |
| `k3s_server` | the Stage A lab's servers with their own firewall (`no_log`) | `bootstrap-k3s` | Stays: legacy lab with its own ownership marker | `k3s_lab` group, task110 marker | none |
| `alloy_agent` | Grafana Alloy: host metrics, journal, observability probes (`no_log`) | `configure-observability-agents`, `-disposable-vm` | Stays: the client half of this repository's observability service | reads `services/observability/*.alloy` and `scripts/switch-snmp-auth.py`, five group names, cluster label | none |
| `node_exporter` | Debian's node exporter | `deploy-node-exporter` | Stays, **no live consumer**: the playbook's `proxmox` group has no hosts (TASK-132). Its task file also holds a stray monitoring Compose deployment | `/opt/monitoring`, Grafana and PVE exporter variables | none; `configure-ci-runner` installs the exporter inline |
| `workstation` | `btop`, `htop`; Windows power plan | `configure-guests` | Generic, stays: that playbook's hosts are legacy guests that no longer exist | nothing | next to `guest_base`, no repeated task |
| `dev` | compiler and Git tools (Debian, RedHat, Windows) | `configure-guests` | Generic, stays: same | nothing | repeats `git`, `curl`, `unzip` of `guest_base` |
| `gaming` | Windows game clients | `configure-guests` | Generic, stays: same | nothing | none |
| `admin_workstation` | the operator's desktop catalog, mise tools, RDP (`no_log`) | `configure-mgmt-control` (`include_role`) | Stays: this operator's catalog (ADR-009) | package and tool lists, LAN | none |
| `agent_worker` | worker account, merge gate, execution budget | `configure-agent-worker`, `-mgmt-control`; tasks reused by `validation_guest` | Stays: this program's orchestration | repository scripts and guides | none |
| `validation_guest` | the merge gate's validation guest | `configure-validation-guest` | Stays: one internal mechanism | `agent_worker` merge-gate tasks | none |
| `deploy_runner` | bootstrap deployment runner (`no_log`) | `configure-deploy-runner` | Stays: one service (ADR-014) | wrapper, root inputs, Proxmox token | none |
| `adguard_home` | the LAN's DNS pair (`no_log`) | `configure-dns` | Stays: one service | addresses, `/dns` secrets | none |
| `authentik` | Authentik under Compose (`no_log`) | `configure-authentik` | Stays: one service | blueprints, shared PostgreSQL | none |
| `edge_proxy` | Traefik, keepalived, cloudflared on the edge pair (`no_log`) | `configure-edge` | Stays: one service | domain, routes | none |
| `media_service` | one media application per container (`no_log`) | `configure-media` | Stays: one service group | `ansible/vars/media.yml` | none |
| `observability` | metrics, logs, alerts, dashboards (`no_log`) | `configure-observability` | Stays: one service | `services/observability` | none |
| `patroni_postgresql` | the shared PostgreSQL (`no_log`) | `configure-postgresql`, `upgrade-postgresql`; `packages.yml` by the restore drill | Stays: one service | member groups, application list | none |
| `pgbackrest` | that cluster's backups (`no_log`) | `configure-postgresql-backup` | Stays: part of the same service | stanza, Garage bucket | none |
| `pbs` | Proxmox Backup Server on TrueNAS (`no_log`) | `configure-pbs` | Stays: one service | `services/pbs`, `services/truenas` | none |
| `phase_console` | Phase under Compose (`no_log`) | `configure-phase` | Stays: one service | host name, PostgreSQL | none |
| `vaultwarden` | Vaultwarden under Podman (`no_log`) | `configure-vaultwarden` | Stays: one service | domain, PostgreSQL | none |
| `pve_workstation_host` | retires one host's GPU binding | `configure-workstation-host` | Stays: a one-off for one host | hostname `pve-lab`, `headless-vms.py` | none |

## Interface requested from the collection

Both roles keep their task list, task names, templates, handlers and file modes. Only what is listed changes. The
source is `ansible/roles/<name>/` at bec92b7f.

### `doku.infra.internal_resolvers`

| Variable | Collection default | Note |
|---|---|---|
| `internal_resolvers_servers` | `[]` | required; the existing assert already refuses an empty list and any non-private address |
| `internal_resolvers_excluded_groups` | `[]` | new; the first assert refuses a host in any of these groups (replaces the literal group `dns`) |
| `internal_resolvers_header` | `Managed by Ansible (role internal_resolvers).` | new; written as `# ` comment lines at the top of the drop-in, one per line of the value, so an adopter keeps its file byte-identical and no link is reloaded |
| `internal_resolvers_network_dir`, `_dropin`, `_owner`, `_wait_retries`, `_wait_delay` | as today | |

The assert's message loses the words about this homelab: "never on a host of an excluded group or one of the
servers, and only private addresses as the servers". Handler `Reload systemd-networkd` stays.

### `doku.infra.forgejo_runner`

| Variable | Collection default | Note |
|---|---|---|
| `forgejo_runner_instances` | `[]` | required; the existing assert refuses an empty selection. Document an example instance with placeholder URL, UUID and label |
| `forgejo_runner_registry_url` | `""` | the existing credential assert also requires it when `forgejo_runner_registry_auth_required` |
| `forgejo_runner_version`, `_checksum` | 13.0.0 and its SHA-256, as today | an adopter overrides both together |
| every other `forgejo_runner_*` default | as today | |

`no_log` stays on every task that has it. The templates read each instance's optional keys `capacity`, `timeout`,
`shutdown_timeout`, `cache_enabled`, `oom_score_adjust`, `enabled` and `state`; the README lists them. The user and
group name `runner` in the two directory tasks and the registry directory stay as they are.

## Consumer side

Prepared on branch `wp/355-consumer-switch`, not to be merged before the release exists: both playbook groups name
`doku.infra.<role>`, the homelab values move to `ansible/vars/`, the local roles are deleted and the pin in
`ansible/requirements.yml` names the next release with checksums to fill in (the Make step refuses the placeholders).

## Inferences

- `tailscale_subnet_router` can follow once the registration key comes from the current secret store: the role would
  take the routes as a list and the key through a consumer-supplied tasks file included only when the daemon needs a
  login.
- Collection variables of the same name and default as today keep the tests' behaviour; not proven until the
  released archive is installed.

## Open questions

- Whether `node_exporter`, `deploy-node-exporter.yml` and the legacy `workstation`, `dev` and `gaming` path should be
  deleted rather than kept: not decided here.
