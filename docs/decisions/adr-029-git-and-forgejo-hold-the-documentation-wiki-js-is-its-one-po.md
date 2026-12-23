---
title: ADR-029 — Git and Forgejo hold the documentation; Wiki.js is its one portal
description: Git and Forgejo are authoritative for documentation, Wiki.js is its one generated portal, OpenProject holds work state; no second publication; Wiki tabs link to the portal
published: true
tags:
- decision
- proposed
- documentation
- wiki
- wikijs
- forgejo
- publication
editor: markdown
date: '2026-12-22T00:00:00.000Z'
dateCreated: '2026-12-07T00:00:00.000Z'
---

# ADR-029 — Git and Forgejo hold the documentation; Wiki.js is its one portal

> **ID:** ADR-029 · **Type:** decision · **Status:** proposed · **Updated:** 2026-12-22 · **Source:** Homelab/homelab-iac · commit [f71dc71a3c8b](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/f71dc71a3c8b0ed1fe410ba5a76eb4443e97bf38/docs/decisions/ADR-029-git-and-forgejo-hold-the-documentation-wiki-js-is-its-one-po.md) · `docs/decisions/ADR-029-git-and-forgejo-hold-the-documentation-wiki-js-is-its-one-po.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/decisions/ADR-029-git-and-forgejo-hold-the-documentation-wiki-js-is-its-one-po.md)
>
> **Related:** [ADR-022 — Plane owns the work state of program tasks; Git keeps their definition (proposal)](/docs/decisions/adr-022-plane-owns-the-work-state-of-program-tasks-git-keeps-their-d) · [ADR-027 — OpenProject Community Edition replaces Plane as the operational project-management system](/docs/decisions/adr-027-openproject-community-edition-replaces-plane-as-the-operatio) · [ADR-005: Windmill over a versioned service catalog](/docs/decisions/adr-005-windmill-service-catalog) · [Wiki.js documentation portal](/docs/guides/wiki) · [DokuLab engineering program](/docs/architecture/dokulab-program) · [Engineering audit 2026-12, part 3: repository presentation, documentation publication and shared conventions](/docs/investigations/engineering-audit-2026-12-part-3-repository-presentation-doc) · [TASK-111 — Documentation publication to Wiki.js from every repository and the Forgejo external wiki links](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-111-documentation-publication-to-wiki-js-from-every-repository-a.md) · [TASK-088 — Wiki.js as the DokuLab documentation portal: domain navigation, provenance, several repositories, publication checks](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-088-wiki-js-as-the-dokulab-documentation-portal-domain-navigatio.md) · [TASK-035 — Documentation maps: hub pages generated from the repository and a wiki with a curated sidebar](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-035-documentation-maps-hub-pages-generated-from-the-repository-a.md) · [TASK-029 — Wiki.js 3 on k3s showing this repository's documentation](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-029-wiki-js-3-on-k3s-showing-this-repository-s-documentation.md) · [M027 — Engineering assurance: verified SDK adoption, shared engineering standards, documentation publication and CI performance](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/milestones/M027-engineering-assurance-verified-sdk-adoption-shared-engineeri.md)

> Note of 2026-12-22 (#781): in force since 2026-12-08: the portal is published from the repository by `scripts/wiki-export.py` and the Forgejo built-in wiki no longer is (TASK-111). Formal acceptance by the operator not recorded; the status stays `proposed` until the operator accepts it on a decision work package.

**Status: proposed** (TASK-111). It writes down the operator's rules of the 2026-12 directive for documentation
("reuse the existing Wiki.js publication", "do not introduce a second competing publication system"); the operator
or the lead accepts it.

## Context

No record said who owns documentation (audit A3-14). Two exporters published homelab-iac's documents from one job:
the agent harness to the public Forgejo built-in wiki (223 pages, exclusion flag `wiki: false`) and
`scripts/wiki-export.py` to Wiki.js (exclusion `visibility: private`), the second only after the first succeeded
(A3-03, A3-04). The portal carried the raw task registry and generated bulk (A3-06). Six SDK repositories had a Wiki
tab leading to an empty wiki (A3-11). Wiki.js answers on the LAN only (A3-17). [ADR-022](/docs/decisions/adr-022-plane-owns-the-work-state-of-program-tasks-git-keeps-their-d)
(proposed) named Wiki.js the reader's portal for Plane's model; [ADR-027](/docs/decisions/adr-027-openproject-community-edition-replaces-plane-as-the-operatio)
replaced Plane with OpenProject.

## Decision

- **Git is authoritative** for technical documentation, decisions, contracts, runbooks, task records and their
  evidence; each repository owns its own (README, CHANGELOG, `docs/`). **Forgejo** is authoritative for what it
  publishes from Git: releases, packages, pull requests and CI results.
- **Wiki.js is the one portal**: a generated, read-only view of Git, written by one exporter
  (`scripts/wiki-export.py`), from homelab-iac's `docs/` and each public SDK repository at the release tag its
  registry row pins. A page is never edited in the wiki. No second publication exists: the Forgejo built-in wiki is
  no longer published, and nothing else may publish documentation without a decision replacing this one.
- **OpenProject** holds the work state of tasks and milestones (ADR-027). Their Git records stay in Git, readable on
  Forgejo, and are not published to the portal; the portal links them there.
- **A repository's Wiki tab** is an external link to its page of the portal, or off
  (`services/forgejo/external-wiki.yaml`, applied by `scripts/forgejo-external-wiki.py`); never the built-in wiki.
  The link discloses nothing; a reader off the LAN does not need it, because **every public repository's README is
  sufficient by itself**: what it is, installation, usage, and links to its own documents on Forgejo. homelab-iac's
  tab leads to the portal; the SDK repositories have none until their READMEs are sufficient (TASK-110) and the
  operator has decided.
- **Wiki.js is never a prerequisite**: not for recovering anything (Wiki.js included: every page is regenerated from
  Git), not for using a public SDK, not for a build. Ordinary validation never holds a Wiki.js or publication
  credential; the publication runs after a merge to `main`, with the job's own token only.

## Alternatives considered

- **Keep both portals** — two exclusion rules for one document set, a public copy of everything the private portal
  holds, and a failure of one blocking the other (A3-03, A3-04).
- **The Forgejo built-in wiki as the one portal** — flat page names, no cross-repository navigation or provenance
  per page, and it is public with the repository: no place for documentation that should stay on the LAN.
- **Publish from every repository's own CI** — six publication jobs, six tokens able to write the portal, and the
  registry's pinned tag no longer the gate of what is shown; one exporter reading public tags needs none of that.
- **Wiki tab pointing at each README on Forgejo** — works off the LAN, but repeats what the repository page already
  shows; the README being sufficient gives the same result without a second link.

## Consequences

- One workflow step publishes; `harness.yaml` gives the vendored harness's publication no token, so its template
  step, taken back by mistake, can neither push nor switch the built-in wiki back on (`tests/wiki.py`).
- The built-in wiki's pages stay in `<repository>.wiki.git` until someone removes them; the Wiki tab no longer shows
  them. Switching a repository's tab is refused while its built-in wiki holds a page that was not generated.
- A release reaches the portal through a reviewed change of its registry row; the export names a newer tag than the
  row (the row is behind).
- The portal is useful on the LAN only. Opening it wider, or a public documentation site, would be a new decision.
