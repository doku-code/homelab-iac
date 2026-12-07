---
title: Forgejo and CI/CD
description: 'Domain: The source of truth, its workflows, runners and checks.'
published: true
tags:
- domain
editor: markdown
---

# Forgejo and CI/CD

> The source of truth, its workflows, runners and checks. Documents whose front matter names one of: `ci`, `deployment`, `forgejo`, `merge-gate`, `renovate`, `runner`, `runners`. [All domains](/domains)

| Document | Type | Status | Summary |
|----------|------|--------|---------|
| [CI/CD map](/docs/hubs/ci-cd-map) | map | current | The Forgejo workflows, what starts them, which runner executes them and the checks they run. |
| [Deployment map](/docs/hubs/deployment-map) | map | current | What deploys what: the OpenTofu root of each guest, the playbook that configures it and the Argo CD application of each service. |
| [Forgejo 17 Actions: workflows of fork pull requests need approval](/docs/reference/external/forgejo-17-actions-workflows-of-fork-pull-requests-need-appr) | api-reference | current | Which pull requests need approval before their workflows run in Forgejo 17, who approves, trust and its expiry, pull_request_target; the API that lists jobs waiting for a label. |
| [Forgejo 17.0.1: which workflow files Actions reads](/docs/reference/external/forgejo-17-0-1-which-workflow-files-actions-reads) | api-reference | current | Forgejo runs every *.yml/*.yaml found recursively in the first existing of .forgejo/workflows, .gitea/workflows, .github/workflows; IsWorkflow matches by plain path prefix |
| [Forgejo Actions 17.0: artifact actions and job logs](/docs/reference/external/forgejo-actions-17-0-artifact-actions-and-job-logs) | api-reference | current | On Forgejo 17.0.1 upstream upload/download-artifact v4 stop with GHESNotSupportedError; pin the Forgejo fork's GHES-check-disabled commits; job logs come from the jobs API by job id |
| [DokuLab engineering program](/docs/architecture/dokulab-program) | architecture | current | Roadmap, repositories, package contracts, milestones, acceptance scenarios and the registry of actual repositories, packages, versions and consumers of the DokuLab program. |
| [Target homelab platform architecture](/docs/architecture/platform) | architecture | current | Layers and owners of the rebuilt homelab: Proxmox cluster, k3s, Headlamp, external NVMe storage via CSI, PostgreSQL/Patroni, Phase, Argo CD, Windmill, runner; TrueNAS for backups. |
| [forgejo-runner 13.0.0 configuration: capacity, timeouts, container options and limits, valid volumes, cache](/docs/reference/external/forgejo-runner-13-0-0-configuration-capacity-timeouts-contai) | cli-reference | current | What config.yml of forgejo-runner 13.0.0 offers for capacity, job and shutdown timeouts, container resource limits, valid_volumes, docker_host and the cache server, verified in the v13.0.0 source. |
| [ADR-008: Workstation bootstrap, validation-only CI](/docs/decisions/adr-008-workstation-bootstrap-ct301-validation-only) | decision | accepted | The first OpenTofu applies on pve-management run from the workstation through approval-gated Make targets; CT301 never holds Proxmox credentials nor applies; a trusted runner comes later. |
| [ADR-014: Dedicated Forgejo deployment runner](/docs/decisions/adr-014-dedicated-forgejo-deployment-runner) | decision | accepted | A runner VM created with OpenTofu and configured with Ansible runs approved OpenTofu, Ansible, k3s and Helm jobs with scoped credentials; CT301 stays validation-only. Amends ADR-008. |
| [ADR-020: recovery-critical services on their own guests outside k3s, behind an edge proxy pair](/docs/decisions/adr-020-recovery-critical-services-run-on-their-own-guests-outside-k) | decision | accepted | Phase, observability, Forgejo, Authentik and Vaultwarden move to one guest each on Proxmox; an edge proxy pair with a shared address fronts every name outside k3s; Traefik in k3s keeps the names of k… |
| [ADR-021: autonomous engineering program, standing authorization and repository organizations](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv) | decision | accepted | The lead session runs the DokuLab program under a standing authorization with a short operator decision list; SDKs in doku-automation, platform in doku-platform; homelab-iac stays the consumer. |
| [ADR-025: CI execution architecture](/docs/decisions/adr-025-ci-execution-architecture-one-validation-label-on-a-general) | decision | proposed | Fork-reachable registrations on pool runners; ci-runner-01 trusted, publication off by default; label validation; node by memory preflight; egress rule an open decision. |
| [Charcoal Titanium](/docs/guides/charcoal-titanium-the-shared-design-system-and-each-service) | guide | current | The design tokens, the preview, what each service takes from them and how, how to change, deploy and undo a theme. |
| [CI runners: the pool, the publication process, rebuild and capacity expansion](/docs/guides/ci-runners) | guide | current | Which runner serves whom, how to deploy, rebuild or add a runner, how to run a publication, and how to verify parallel jobs, the volume boundary and the fork pull-request gate. |
| [Engineering orchestration](/docs/guides/engineering-orchestration) | guide | current | How the lead Claude Code session delegates, isolates and tracks work across repositories, how many agents run at once, what a worker may touch, and how a resumed session reconciles state. |
| [Wiki.js documentation portal](/docs/guides/wiki) | guide | current | How the DokuLab documentation reaches Wiki.js from Git: the export, the portal and domain pages, provenance, removed pages, the SDK repositories, the alerts, who can read it and what to back up. |
| [CI/CD baseline and runner topology (2026-12-04)](/docs/investigations/ci-cd-baseline-and-runner-topology-2026-12-04) | investigation | current | Measured runner topology, run durations and where a Validate run spends its time, before the M024 optimisations; the numbers TASK-082 compares against. |
| [Engineering audit 2026-12, part 2: packaging, releases, CI/CD performance and supply chain](/docs/investigations/engineering-audit-2026-12-part-2-packaging-releases-ci-cd-pe) | investigation | current | Read-only audit of published packages, releases, CI/CD durations, workflow structure and supply chain across homelab-iac and the doku SDKs (TASK-107, findings A2). |
| [Engineering audit 2026-12, part 3: repository presentation, documentation publication and shared conventions](/docs/investigations/engineering-audit-2026-12-part-3-repository-presentation-doc) | investigation | current | READMEs, conventions, reusable tooling, documentation publication (Forgejo wiki, Wiki.js), external wiki and PR descriptions of the seven DokuLab repositories; findings A3-01 to A3-19. |
| [Engineering audit 2026-12: executive assessment and remediation backlog](/docs/investigations/engineering-audit-2026-12-executive-assessment-and-remediati) | investigation | current | What the four audit parts of 2026-12-07 establish, what the lead verified live, and the remediation order with its tasks |
| [New Proxmox cluster inventory](/docs/investigations/new-proxmox-cluster-inventory) | investigation | current | Authoritative read-only audit of the new doku-lab cluster (pve-management, pve-core, pve-infra, new pve-lab .16): membership, hardware, NVMe, network, guests, capacity, placement. |
