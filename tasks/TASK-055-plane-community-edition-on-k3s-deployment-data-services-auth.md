---
id: TASK-055
title: 'Plane Community Edition on k3s: deployment, data services, authentication and backups'
summary: 'Plane CE in k3s via Argo CD: shared PostgreSQL if supported, cache, RabbitMQ and S3 placed and sized, Traefik route, CE sign-in, verified backup.'
type: task
status: cancelled
superseded_by: [TASK-098]
priority: high
milestone: M017
created: 2026-12-04
updated: 2026-12-07
tags:
- program
depends_on: []
related:
- ARCH-dokulab-program
- ADR-021
related_decisions:
- ADR-011
- ADR-012
- ADR-015
- ADR-017
- ADR-020
related_implementations:
- services/plane
- services/argocd/apps/plane.yaml
- ansible/vars/postgresql-apps.yml
- ansible/vars/dns.yml
- Makefile
- docs/guides/plane.md
related_tests:
- tests/plane.py
- tests/argocd.py
tests_justification: ''
verification_commands:
- .venv/bin/python tests/plane.py
- .venv/bin/python tests/argocd.py
evidence: []
program:
  repo: Homelab/homelab-iac
  stage: operational-verification
  agent: none
  workspace: ''
  branch: ''
  pr: direct merge to main (homelab-iac has no pull-request CI)
  ci: passed
  artifacts: []
  blockers:
  - 'database restore test: the workstation is not a patroni client and root SSH to the database hosts needs the operator''s go (dump on a host, or an allowed client)'
  - 'uploads restore re-run once the bucket holds objects (empty on 2026-12-04)'
  authorization: 'granted (ADR-021): the approved Plane deployment'
  workstream: Engineering Platform
---

# Plane Community Edition on k3s: deployment, data services, authentication and backups

## Goal

The operator and the agents have a working Plane instance that survives restarts and can be restored.

## Context

- Program roadmap and conventions: [DokuLab engineering program](../docs/architecture/dokulab-program.md);
  authorization: [ADR-021](../docs/decisions/ADR-021-autonomous-engineering-program-standing-authorization-approv.md).

## Operational finding (2026-12-04)

The operator could not register the first administrator although the pods were healthy. Lead checks from the LAN
(workstation 192.168.0.39, where the operator's browser runs): DNS answers 192.168.0.45, the wildcard certificate is
trusted, `/api/instances/` and the CSRF endpoint answer, and the admin sign-up endpoint accepts a CSRF-protected POST
(empty fields → `REQUIRED_ADMIN_EMAIL_PASSWORD_FIRST_NAME`, nothing created). Headless Firefox renders the setup form at
`/god-mode/`. The web welcome page's **Get started** link points to `/god-mode` without the trailing slash, and that
URL renders an **empty page**: root cause. Fix assigned (task-055-godmode): a redirect to `/god-mode/`, and open
sign-up turned off before the admin exists if Plane's source confirms the admin setup and invitations do not
depend on it. Operational acceptance (operator's criteria) now also requires the Homepage entry (TASK-062),
monitoring, backup and a recorded admin registration by the operator.

## Acceptance criteria

- [ ] Chart and versions pinned; components and resources fit the cluster's memory headroom (measured before and after)
  — pinned and sized (1.6 GiB requested); the measurement on the cluster is still to be done
- [x] Database on the shared PostgreSQL (role, database, TLS) or the documented reason it cannot be
- [x] Cache, RabbitMQ and object storage placement decided and recorded with persistence
- [x] Name and route through Traefik; supported CE sign-in; Authentik entry only if CE supports it (ADR-017 exception otherwise)
- [ ] Backup of database and object storage taken and a restore test recorded — procedure in the guide, not run
- [x] Offline test for the manifests

## Design (implementation 2026-12-04)

Guide: [Plane](../docs/guides/plane.md).

- `services/argocd/apps/plane.yaml` has one source, `services/plane`: its kustomization renders chart `plane-ce`
  1.9.2 (`planeVersion: v1.5.1`) and applies patches, as Phase did before TASK-043. Mechanism for the migrator:
  kustomize patches give the chart's two Jobs (`plane-api-migrate-1`, `plane-minio-bucket-1`) the annotations
  `argocd.argoproj.io/hook: Sync` and `hook-delete-policy: BeforeHookCreation`; the chart's `api.annotations` would
  also mark the api Deployment, so a values-only route was not possible.
- Shared PostgreSQL: `plane` in `ansible/vars/postgresql-apps.yml`; `DATABASE_URL` with `sslmode=require`, built by
  `make plane-secrets` into the Secret `plane-app-env` (`app_env_existingSecret`). All five Secrets are existing
  Secrets; `env.requireExplicitSecrets: true` with empty keys in Git; the chart renders no Secret.
- Valkey and RabbitMQ bundled on `local-path` (transient), MinIO bundled on `nvme-shared` (10 GiB). No Garage.
- Review round 1: the bucket Job's script is replaced (waits for MinIO, `mc mb --ignore-existing`,
  `mc anonymous set none`, fails on error; the chart granted anonymous download and always exited 0); both hook
  Jobs are bounded (`activeDeadlineSeconds: 900`); network policies deny ingress except within the namespace and
  from Traefik to web/space/admin/live:3000, api:8000, MinIO:9000. Celery concurrency is not configurable in Plane or
  the chart: checked after deployment (guide).
- Route: the chart's IngressRoute on `websecure`, patched with `tls: {}` and the `admin-lan` middleware on every
  path; DNS `plane.doku-lab.net` answers 192.168.0.45.
- **Exception to ADR-017**: Plane CE has no OIDC or SAML (paid plans), so local Plane accounts only, no blueprint,
  no forward-auth; LAN-only route instead. The first administrator signs up at `/god-mode/` (operator's step).
- Not added: a Homepage card (no test or rule requires it for a new service).

## Verification

Commands are fixed when the work is assigned; the release and consumer checks are run by the lead.

## Tests

| Test file | Covers | Command | Result |
|-----------|--------|---------|--------|
| tests/plane.py | pins, replicas, resources (≤ 2 GiB requested), no Secret or public default key, Secrets by reference, Sync hooks, route (websecure, TLS store, LAN only), storage classes, `make plane-secrets` against a stand-in kubectl (database URL with sslmode=require, nothing printed), guards | `.venv/bin/python tests/plane.py` | PASS 2026-12-04 |
| tests/argocd.py | application, project namespace, chart pin in the Makefile | `.venv/bin/python tests/argocd.py` | PASS 2026-12-04 |

## Evidence

| Check | Result | Reference (commit / output / doc) | Date |
|-------|--------|-----------------------------------|------|
| Deployment | `make plane-secrets-init` (5 values generated in the store, none printed); `postgresql-configure` check mode first (no member configuration change), then applied: role and database `plane` only; the AppProject lacked the `plane` destination: `kubectl apply -f services/argocd/access.yaml` (diff: plane and renovate destinations only); `make plane-deploy`: migrator applied every migration on PostgreSQL 18, bucket Job complete, application Synced/Healthy, 0 restarts | `.local/postgresql-configure-plane.log`, `.local/plane-deploy.log` | 2026-12-04 |
| DNS | 35 rewrites compared with both servers: only plane.doku-lab.net missing; configure-dns.yml applied with `--limit dns-01` then `dns-02` (never both restarting at once); both answer 192.168.0.45 | `.local/dns-configure-plane-dns-0{1,2}.log` | 2026-12-04 |
| Service checks | `/` 200, `/god-mode/` 200, `/api/instances/` 200 (version 1.5.1, setup not done), `/uploads/` without signature 403 | curl | 2026-12-04 |
| Memory | nodes before 4440/3781/4368 Mi, after 4715/4621/3509 Mi; Plane pods ≈ 1.1 GiB in total, worker 374 Mi of its 1 GiB limit | `kubectl top` | 2026-12-04 |
| Independent review (review-055) | no blocking; 4 should-fix (anonymous bucket listing, unbounded hook Jobs, bucket Job succeeding on failure, Valkey reachable from any pod) and 4 nits; fixed in 39fdcdb..882f8f8 (bucket without anonymous policy, activeDeadlineSeconds, NetworkPolicies, guide) | review report | 2026-12-04 |
| Lead verification (integration with main, as claude-worker) | 18 offline tests pass (plane, renovate, argocd, postgresql, dns, edge, authentik, …); check-quality PASS; harness check 0 errors; docs maps not stale; Ansible syntax OK; Traefik runs in kube-system on the pod network and Cilium enforces NetworkPolicy (read-only check) | integrate/task-055 | 2026-12-04 |
| Offline render and Make targets | PASS | `tests/plane.py` (worker, 2026-12-04) | 2026-12-04 |
| Deployment, memory measured before and after | not verified | lead: `make plane-deploy` | |
| First administrator | not verified | operator's step | |
| Backup and restore test | not verified | procedure in docs/guides/plane.md | |
| Admin registration (user-facing) | root cause: welcome page links `/god-mode` (no slash) which renders blank; fix 7a7ed78 (Traefik redirectRegex for bare /god-mode and /spaces, tests/plane.py), reviewed (review-055g: ship), verified as claude-worker; live: open sign-up turned off in the instance configuration before the admin existed (ENABLE_SIGNUP row 1 → 0, cache cleared), uninvited sign-up refused; the operator registered the first administrator through /god-mode/ | `/api/instances/`: is_setup_done true, enable_signup false | 2026-12-04 |
| Backup and restore (uploads) | bucket `uploads` copied out through a port-forward with rclone (S3 settings in the environment only), restored into a throw-away local server of the live image (pgsty/silo RELEASE.2026-09-16) and copied back: 0 objects on both sides, SHA256 lists equal; Plane has no attachment yet, so this proves the path, not content. Guide corrected: minio/mc is gone from Docker Hub, rclone instead | docs/guides/plane.md, .local/plane-backups/2026-12-04-restore-test | 2026-12-04 |
| Backup (database) | not taken: `pg_dump` against 192.168.0.60 from the workstation times out (192.168.0.39 is not in `patroni_clients`); the guide's command was wrong and now says so. A dump on a database host needs root SSH there, not done without the operator's go | docs/guides/plane.md | 2026-12-04 |
| Superseded by TASK-098 (records pass, TASK-114) | Delivered and kept until Plane is retired: Plane CE on k3s through Argo CD, its database on the shared PostgreSQL, cache, RabbitMQ and object storage placed, the Traefik route and CE sign-in, the offline manifest test. Stops here: the memory measurement and the backup and restore test of Plane; Plane's restore moves to TASK-098 (criterion 3, with TASK-093's backup: dump restored into a disposable PostgreSQL, 2026-12-05) | TASK-098 Context 'Plane-only work stops now'; TASK-093 evidence 2026-12-05 | 2026-12-07 |

## Completion summary

_Not completed._
