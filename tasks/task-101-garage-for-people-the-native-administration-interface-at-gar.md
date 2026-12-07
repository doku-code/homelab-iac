---
title: 'TASK-101 — Garage for people: the native administration interface at garage.doku-lab.net and an S3 object browser at storage.doku-lab.net behind Authentik'
description: Garage 2.6.0's own web interface routed LAN-only behind Authentik, StorageUI evaluated against Garage and deployed on k3s if it passes, read-only keys for backup buckets, S3 endpoint unchanged
published: true
tags:
- task
- in-progress
- garage
- s3
- authentik
- homepage
- k3s
editor: markdown
date: '2026-12-05T00:00:00.000Z'
dateCreated: '2026-12-05T00:00:00.000Z'
---

# TASK-101 — Garage for people: the native administration interface at garage.doku-lab.net and an S3 object browser at storage.doku-lab.net behind Authentik

> **ID:** TASK-101 · **Type:** task · **Status:** in-progress · **Updated:** 2026-12-05 · **Source:** Homelab/homelab-iac · commit [2f929fe6d19b](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/2f929fe6d19bf0c8d5a181578d5e8cc933a4f3d3/tasks/TASK-101-garage-for-people-the-native-administration-interface-at-gar.md) · `tasks/TASK-101-garage-for-people-the-native-administration-interface-at-gar.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-101-garage-for-people-the-native-administration-interface-at-gar.md)
>
> **Related:** [M026 — Platform accessibility and authentication: every service reachable, signed in and verified as a person uses it](/milestones/m026-platform-accessibility-and-authentication-every-service-reac) · [M023 — P0 storage: backup-pool, Proxmox Backup Server, shared installation media, Garage and centralized data services](/milestones/m023-p0-storage-backup-pool-proxmox-backup-server-shared-installa) · [ADR-017: Authentik is the single sign-on of the platform, declared in Git, never a bootstrap dependency](/docs/decisions/adr-017-authentik-is-the-single-sign-on-of-the-platform-declared-in) · [ADR-020: recovery-critical services on their own guests outside k3s, behind an edge proxy pair](/docs/decisions/adr-020-recovery-critical-services-run-on-their-own-guests-outside-k) · [TASK-099 — Platform service inventory and remediation matrix: every deployed service against Homepage, DNS, routes, Authentik, NetBox and monitoring](/tasks/task-099-platform-service-inventory-and-remediation-matrix-every-depl)

## Goal

Garage has interfaces for people: its own administration web interface (Garage 2.6.0 serves it on the administration port under /ui/) at `https://garage.doku-lab.net`, LAN-only behind Authentik, and an S3 object browser at `https://storage.doku-lab.net` (StorageUI, if it proves compatible with Garage) on k3s through Argo CD, with read-only keys for backup and recovery buckets; the S3 endpoint `s3.doku-lab.net` and every existing consumer stay as they are.

## Context

Relevant documents, prior decisions and existing implementations to reuse:

- Operator's directive of 2026-12-05: several services are healthy internally but not usable from a person's browser (the Hubble and Garage cards do not respond, the Plane card is still shown as an active application, authentication is inconsistent). A healthy pod, a readiness probe, a metrics scrape or an internal API call is not evidence of accessibility: the evidence is the request path a person or a machine consumer really takes (device, DNS, TLS, edge proxy, authentication middleware, ingress, application).
- Human sign-in and machine authentication are separate: no interactive redirect is put in front of an endpoint a machine uses (OpenProject MCP and API, Forgejo Git, Actions, package and OCI registries, Renovate, Garage S3, Windmill, NetBox and Argo CD APIs, metrics scrapes, webhooks, PostgreSQL backups, Proxmox APIs, SDK consumers, backup tools). Credentials are scoped, in Phase, never given to workers.
- Read on 2026-12-05: the installed Garage is v2.6.0 (TrueNAS catalog 1.3.0, `services/truenas/apps/garage.yaml`); its administration port (LAN address of the NAS, not routed) answers `/` with a redirect to `/ui/` and serves an HTML page there without a token, while every API call needs the administrator token. No upgrade is needed for the interface; if one becomes necessary it follows the guide's upgrade procedure (backup, release notes, review).
- The administration interface needs the administrator token in the browser: the token stays the operator's and the lead's (Phase `/garage`), is never given to a consumer or a worker, and the name is never reachable from the Internet. Authentik in front of it is an additional gate for people (forward authentication at the front door that applies: the edge pair or Traefik); `scripts/garage-buckets.py` and the metrics scrape keep using the direct address with their tokens and never meet a redirect. Whether the route should pass the whole administration API or only what the interface calls is decided from its requests, with the reasoning written down.
- StorageUI (github.com/hahahumble/storageui) is evaluated before anything is deployed: licence, maintenance, release and image pins, how it stores connections and credentials (browser only, or a server side with its own database), whether it needs another database or object store (not accepted unless technically necessary), its own authentication, and real compatibility with Garage: bucket listing, prefix navigation, previews, upload, download, path-style addressing, region, CORS on the buckets it reads. If it does not pass, the alternatives are compared and the object-browsing card waits; a third-party privileged management application is not deployed in its place.
- Keys: the browser gets its own keys from `services/garage/buckets.yaml` (never the administrator's), read-only on backup and recovery buckets (`doku-pg-backup` and later ones), and enforcement is proven by refused writes and deletes with those keys, not by the interface hiding a button.
- Service integration contract for both names: DNS, TLS, route, Authentik (blueprint and its test entry), Phase, pinned images, Argo CD, Renovate, Homepage cards (administration, object browsing), NetBox, monitoring, guide in the wiki. Part of the accessibility initiative and of the storage workstream (M023), not a new initiative.

## Acceptance criteria

- [ ] `https://garage.doku-lab.net` shows Garage's administration interface from the LAN after a sign-in through Authentik; without a session it redirects to Authentik; from outside the LAN it is not reachable; the administration API is not exposed on any public name.
- [ ] `scripts/garage-buckets.py`, the metrics scrape and every S3 consumer (Plane, OpenProject, PostgreSQL backups when live) work unchanged; `s3.doku-lab.net` carries no authentication middleware; presigned URLs still work.
- [ ] StorageUI's evaluation is recorded with the evidence for each compatibility point; if deployed: pinned image by digest, no extra database or object store, credentials from Phase, behind Authentik, Argo CD application, Renovate.
- [ ] With the browser's keys: listing, prefix navigation, preview, upload and download work on a test bucket; a write and a delete on a backup bucket are refused by Garage itself.
- [ ] Homepage cards for administration and object browsing open working pages; NetBox, monitoring (probe and alert), the guide and the catalog are updated; the operator's own sign-in is the last acceptance step.

## Verification

Commands that prove the criteria (also listed in `verification_commands`):

```
```

## Tests

Tests added or updated for this change (paths also listed in `related_tests`):

| Test file | Covers | Command | Result |
|-----------|--------|---------|--------|
| | | | not run |

## Evidence

| Check | Result | Reference (commit / output / doc) | Date |
|-------|--------|-----------------------------------|------|
| | not verified | | |

## Completion summary

_Not completed._
