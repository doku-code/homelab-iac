---
id: TASK-045
title: "Authentik on its own VM: infra-identity-01 under Docker Compose behind the edge pair"
summary: "Single sign-on leaves k3s: same release, keys, database and blueprints on a VM, served by the edge proxy pair; the cluster keeps a Service that names the VM for forward authentication (ADR-020)."
type: task
status: completed
priority: high
milestone: M015
created: 2026-12-02
updated: 2026-12-07
tags: [authentik, sso, docker-compose, edge, recovery]
depends_on: [TASK-042]
related: []
related_decisions: [ADR-020, ADR-017, ADR-015]
related_implementations: [terraform/stacks/authentik/main.tf, terraform/stacks/authentik/variables.tf, ansible/roles/authentik/tasks/main.yml, ansible/roles/authentik/templates/compose.yml.j2, ansible/roles/authentik/templates/authentik.env.j2, ansible/roles/authentik/templates/firewall.nft.j2, ansible/playbooks/configure-authentik.yml, services/authentik/access.yaml, services/argocd/apps/authentik.yaml, ansible/vars/edge.yml, ansible/vars/dns.yml, Makefile]
related_tests: [tests/authentik.py, terraform/stacks/authentik/tests/authentik.tftest.hcl, tests/edge.py, tests/argocd.py]
tests_justification: ""
verification_commands: [make authentik-check, make edge-check, make dns-check, make argocd-check]
evidence: []
program:
  repo: Homelab/homelab-iac
  stage: done
  agent: none
  ci: none
  blockers: []
  authorization: none
  workstream: Security and Recovery
---

# Authentik on its own VM: infra-identity-01 under Docker Compose behind the edge pair

## Goal

People and applications can sign in while the k3s cluster is down
([ADR-020](../docs/decisions/ADR-020-recovery-critical-services-run-on-their-own-guests-outside-k.md),
[M015](../milestones/M015-recovery-critical-services-outside-k3s.md)). Git still owns applications, clients and
groups ([ADR-017](../docs/decisions/ADR-017-authentik-is-the-single-sign-on-of-the-platform-declared-in.md)).

## Context

- Operator's word, 2026-12-02: "move grafana, authentik and vaultwarden outside".
- What exists:

  | | |
  | --- | --- |
  | VM | `infra-identity-01`, VM 354, `192.168.0.54`, 2 cores, 4 GiB, on `pve-lab` |
  | Authentik | 2026.8.5, the release of the chart: `server` and `worker`, Docker Compose project in `/opt/authentik`; no Docker socket for the worker |
  | Data | none on the VM: database `authentik` on the shared PostgreSQL (sessions included, so nobody was signed out) |
  | Blueprints | copied from `services/authentik/blueprints` to the path the chart mounted them at, so Authentik kept its 13 blueprint instances |
  | Secrets | the values of the store paths `/authentik` and `/postgresql`, unchanged, in one root-only file on the VM |
  | Network | Docker's own bridge; the VM's nftables table lets only the edge pair, the k3s servers and the workstation reach the published port 9000 |
  | Name | `https://auth.doku-lab.net` on the edge (`192.168.0.21`), LAN only |
  | In k3s | namespace `authentik` with a Service `authentik-server` without selector and an EndpointSlice to the VM, and the sign-in paths (`/outpost.goauthentik.io/`) of the names the cluster serves |

- The forward-authentication middlewares of Homepage, Hubble and the media tools did not change: they call the
  same Service name, which now leads to the VM.
- `make authentik-deploy` no longer needs the cluster: Ansible on the VM, then the blueprints through the API.
- `media.doku-lab.net` is still routed by the cluster (its backends are outside k3s): moving it needs forward
  authentication on the edge proxy, not built yet.

## Acceptance criteria

- [x] VM from an OpenTofu root, configured by one Ansible role; every secret from the environment.
- [x] Same database, keys and blueprints: 13 blueprints successful, ten applications, nobody signed out.
- [x] `auth.doku-lab.net` served by the edge from the VM.
- [x] The chart, its Deployments, ConfigMap and Secret removed from k3s; the Argo CD application reduced to the
      Service and the sign-in paths, Synced and Healthy.
- [x] Every sign-in check passes with Authentik only on the VM.
- [x] The VM's firewall refuses a LAN host that is not the edge, a k3s server or the workstation.
- [x] Host metrics and logs of the VM collected.
- [x] VM in NetBox.
- [ ] `media.doku-lab.net` on the edge with forward authentication there. — moved to TASK-042 (the same item, forward authentication on the edge)
- [x] Proof by outage: sign in to Proxmox and Grafana with the cluster down (2026-12-02).

## Verification

```
make authentik-check && make edge-check && make dns-check && make argocd-check
scripts/secrets.py run /authentik -- make sso-check
```

## Tests

| Test file | Covers | Command | Result |
|-----------|--------|---------|--------|
| `terraform/stacks/authentik/tests/authentik.tftest.hcl` | VM 354 at `.54` without the Proxmox firewall bridge, own image copy, refusals | `make authentik-check` | PASS 2026-12-02, 3 runs |
| `tests/authentik.py` | pinned release, no Docker socket, PostgreSQL over TLS, secrets only from the environment and root-only, firewall table that leaves Docker's rules, blueprints at the chart's path, selector-less Service to the VM, sign-in paths, edge route and DNS answer, client wiring, forward authentication, Make guards | `make authentik-check` | PASS 2026-12-02 |
| `tests/argocd.py` | the application without a chart, the project without the chart repository | `make argocd-check` | PASS 2026-12-02 |

## Evidence

| Check | Result | Reference (commit / output / doc) | Date |
|-------|--------|-----------------------------------|------|
| Plan and apply | `Plan: 2 to add, 0 to change, 0 to destroy`; NetBox: VMID 354 and `192.168.0.54/24` free; `Apply complete! Resources: 2 added` | `make authentik-plan`, `authentik-apply`, `authentik-hostkeys` | 2026-12-02 |
| Deployment | `changed=15`, server and worker healthy, 1.2 of 3.9 GiB used; every blueprint successful | `make authentik-deploy` | 2026-12-02 |
| Firewall | HTTP 200 from the workstation, a k3s server and an edge container; no answer from `pve-core` | `curl` from four places | 2026-12-02 |
| Same answers | readiness 200, OpenID discovery with the public issuer, login flow 200 and one signing key through the cluster and through the edge | `curl --resolve` | 2026-12-02 |
| Switch | `changed=4` on both resolvers; the name answers from `192.168.0.21`; ten of ten sign-in checks pass (Argo CD answered 500 once while CoreDNS restarted, then passed) | `make dns-configure`, `make sso-check` | 2026-12-02 |
| Cluster | Deployments, ConfigMap, Secret and the stale endpoint objects removed; `authentik-server` has one endpoint, `192.168.0.54:9000`; application Synced and Healthy with server-side apply; ten of ten sign-in checks pass again, 13 blueprints successful | `kubectl`, `make sso-check`, `make authentik-status` | 2026-12-02 |
| Monitoring agent | Alloy installed on the VM, `changed=9`, active, no write error | `make observability-agents` (limited to the VM) | 2026-12-02 |
| NetBox | `infra-identity-01` active with `192.168.0.54/24`; sync plan 0 to create, 0 to update | `make netbox-plan` | 2026-12-02 |
| Outage proof | first stop: health 200, login page 200, Grafana's sign-in redirects to Authentik. Second stop, cluster down: real sign-ins through Authentik, `grafana` "signed in as akadmin, server administrator", `proxmox` "signed in as akadmin@authentik, 47 privileges on /". After each start, 10 of 10 checks pass | `qm shutdown` of the three k3s servers 22:37-22:49 (M015); second stop 23:22-23:35 (M015); `scripts/sso-check.py grafana proxmox` | 2026-12-02 |
| Records pass (TASK-114) | Completed: 9 of 10 criteria evidenced above; the media name moves to TASK-042, which carries the same criterion | TASK-042 criterion 11 | 2026-12-07 |

## Completion summary

Completed 2026-12-07 (records pass, TASK-114): the remaining item below moved to TASK-042. Earlier note:

Remaining: `media.doku-lab.net` on the edge once the edge proxy can ask Authentik.
