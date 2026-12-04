---
title: 'TASK-055 — Plane Community Edition on k3s: deployment, data services, authentication and backups'
description: 'Plane CE in k3s via Argo CD: shared PostgreSQL if supported, cache, RabbitMQ and S3 placed and sized, Traefik route, CE sign-in, verified backup.'
published: true
tags:
- task
- in-progress
- program
editor: markdown
date: '2026-12-04T00:00:00.000Z'
dateCreated: '2026-12-04T00:00:00.000Z'
---

# TASK-055 — Plane Community Edition on k3s: deployment, data services, authentication and backups

> **ID:** TASK-055 · **Type:** task · **Status:** in-progress · **Updated:** 2026-12-04 · [Source](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-055-plane-community-edition-on-k3s-deployment-data-services-auth.md)

## Goal

The operator and the agents have a working Plane instance that survives restarts and can be restored.

## Context

- Program roadmap and conventions: [DokuLab engineering program](/docs/architecture/dokulab-program);
  authorization: [ADR-021](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv).

## Acceptance criteria

- [ ] Chart and versions pinned; components and resources fit the cluster's memory headroom (measured before and after)
- [ ] Database on the shared PostgreSQL (role, database, TLS) or the documented reason it cannot be
- [ ] Cache, RabbitMQ and object storage placement decided and recorded with persistence
- [ ] Name and route through Traefik; supported CE sign-in; Authentik entry only if CE supports it (ADR-017 exception otherwise)
- [ ] Backup of database and object storage taken and a restore test recorded
- [ ] Offline test for the manifests

## Verification

Commands are fixed when the work is assigned; the release and consumer checks are run by the lead.

## Tests

| Test file | Covers | Command | Result |
|-----------|--------|---------|--------|
| | | | not run |

## Evidence

| Check | Result | Reference (commit / output / doc) | Date |
|-------|--------|-----------------------------------|------|
| | not verified | | |

## Completion summary

_Not completed._
