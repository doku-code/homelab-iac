---
title: Security and access
description: 'Domain: Sign-in, secrets, credentials and who may do what.'
published: true
tags:
- domain
editor: markdown
---

# Security and access

> Sign-in, secrets, credentials and who may do what. Documents whose front matter names one of: `age`, `api-token`, `authentication`, `authentik`, `authorization`, `blueprints`, `identity`, `infisical`, `oidc`, `ownership`, `phase`, `secrets`, `security`, `single-sign-on`, `sops`, `sso`. [All domains](/domains)

| Document | Type | Status | Summary |
|----------|------|--------|---------|
| [Identity and secrets map](/docs/hubs/identity-and-secrets-map) | map | current | Who signs in where and through what, and which secret-store path feeds which deployment. |
| [Forgejo 17 Actions: workflows of fork pull requests need approval](/docs/reference/external/forgejo-17-actions-workflows-of-fork-pull-requests-need-appr) | api-reference | current | Which pull requests need approval before their workflows run in Forgejo 17, who approves, trust and its expiry, pull_request_target; the API that lists jobs waiting for a label. |
| [Target homelab platform architecture](/docs/architecture/platform) | architecture | current | Layers and owners of the rebuilt homelab: Proxmox cluster, k3s, Headlamp, external NVMe storage via CSI, PostgreSQL/Patroni, Phase, Argo CD, Windmill, runner; TrueNAS for backups. |
| [ADR-004: Secrets — Phase at runtime, SOPS + age for bootstrap](/docs/decisions/adr-004-secrets-phase-runtime-sops-bootstrap) | decision | accepted | Phase is the confirmed Infisical replacement (deployment gated on validating its self-hosted free edition); SOPS+age protects bootstrap material so recovery never needs Phase, Forgejo or Windmill. |
| [ADR-008: Workstation bootstrap, validation-only CI](/docs/decisions/adr-008-workstation-bootstrap-ct301-validation-only) | decision | accepted | The first OpenTofu applies on pve-management run from the workstation through approval-gated Make targets; CT301 never holds Proxmox credentials nor applies; a trusted runner comes later. |
| [ADR-017: Authentik is the single sign-on of the platform, declared in Git, never a bootstrap dependency](/docs/decisions/adr-017-authentik-is-the-single-sign-on-of-the-platform-declared-in) | decision | accepted | Authentik on k3s signs people in to the web interfaces; applications and groups are blueprints in Git, people live in Authentik, and each service keeps a local administrator. |
| [ADR-020: recovery-critical services on their own guests outside k3s, behind an edge proxy pair](/docs/decisions/adr-020-recovery-critical-services-run-on-their-own-guests-outside-k) | decision | accepted | Phase, observability, Forgejo, Authentik and Vaultwarden move to one guest each on Proxmox; an edge proxy pair with a shared address fronts every name outside k3s; Traefik in k3s keeps the names of k… |
| [ADR-021: autonomous engineering program, standing authorization and repository organizations](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv) | decision | accepted | The lead session runs the DokuLab program under a standing authorization with a short operator decision list; SDKs in doku-automation, platform in doku-platform; homelab-iac stays the consumer. |
| [ADR-022 — Plane owns the work state of program tasks; Git keeps their definition (proposal)](/docs/decisions/adr-022-plane-owns-the-work-state-of-program-tasks-git-keeps-their-d) | decision | proposed | Proposal: Plane owns the work state of program tasks under a guard; tasks/ keeps definition and evidence; work may start in Plane and be promoted; workers act only through the lead's broker. |
| [ADR-025: CI execution architecture](/docs/decisions/adr-025-ci-execution-architecture-one-validation-label-on-a-general) | decision | proposed | Fork-reachable registrations on pool runners; ci-runner-01 trusted, publication off by default; label validation; node by memory preflight; egress rule an open decision. |
| [ADR-028 — Package and image publication credentials live in Phase and are used from the workstation](/docs/decisions/adr-028-package-and-image-publication-credentials-live-in-phase-and) | decision | proposed | No runner configuration and no Forgejo secret holds a package or image publication credential: CI builds and checks, the workstation uploads through a gated Make target (TASK-113). |
| [Charcoal Titanium](/docs/guides/charcoal-titanium-the-shared-design-system-and-each-service) | guide | current | The design tokens, the preview, what each service takes from them and how, how to change, deploy and undo a theme. |
| [OpenProject Community Edition](/docs/guides/openproject) | guide | current | OpenProject 18.0.1 CE on k3s via Argo CD: shared PostgreSQL, Garage attachments, Phase secrets, local accounts only (ADR-017 exception), live checklist, backup scope, rollback (TASK-092) |
| [Plane Community Edition on k3s](/docs/guides/plane) | guide | current | Plane CE in k3s: deployment, sign-in, backups, and the program in Plane: projects, states, ownership, reconciliation, events, the worker broker, messages, promotion, recovery. |
| [Tracing a failed request](/docs/guides/tracing-a-failed-request) | guide | current | From a time and a name to the Traefik or edge access line, the Authentik event and the application's log; what is redacted before Loki; the TASK-103 rollout checklist. |
| [Wiki.js documentation portal](/docs/guides/wiki) | guide | current | How the documentation reaches Wiki.js, its one portal: the export, what stays on Forgejo, navigation, provenance, SDK repositories, Wiki tabs, alerts, the Charcoal Titanium theme, access and backup. |
| [pve-management bootstrap — readiness and implementation plan](/docs/investigations/pve-management-bootstrap) | investigation | current | Readiness, exact API privileges, SSH/TLS/state decisions, proposed VM values and the next step for provisioning mgmt-control-01 on pve-management; nothing applied. |
| [Remote validation capacity for merge candidates and its trust model](/docs/investigations/remote-validation-capacity-for-merge-candidates-and-its-trus) | investigation | current | Can the merge gate's heavy steps run on the Forgejo runners or a dedicated guest with evidence bound to candidate, gate and tools? Options, trust, costs; recommends a guest (TASK-118) |
| [Helm charts and TrueNAS apps: bundled data services and external-service settings](/docs/reference/external/helm-charts-and-truenas-apps-bundled-data-services) | library-reference | current | Chart values that switch on bundled databases, caches, brokers and object stores, their defaults and external settings; what the TrueNAS apps and Phase bundle. |
| [homelab-iac — project vision and overview](/docs/project-overview) | overview | current | Authoritative vision, rolling-rebuild strategy, target stack and roadmap M000-M012, current status, confirmed decisions vs pending technical choices; read first. |
