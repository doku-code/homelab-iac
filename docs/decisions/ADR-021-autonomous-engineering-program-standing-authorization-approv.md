---
id: ADR-021
title: "Autonomous engineering program: standing authorization, approval boundaries and repository organizations"
summary: "The lead session runs the DokuLab program under a standing authorization with a short operator decision list; SDKs in doku-automation, platform in doku-platform; homelab-iac stays the consumer."
type: decision
status: accepted
importance: 5
created: 2026-12-04
updated: 2026-12-29
tags: [decision, agents, orchestration, authorization, forgejo, packages]
component: program
related: [GUIDE-engineering-orchestration, ADR-005, ADR-008, ADR-004]
related_tasks: [TASK-047, TASK-048]
related_milestones: [M016]
supersedes: []
superseded_by: []
---

# ADR-021: autonomous engineering program, standing authorization and repository organizations

> Note of 2026-12-22 (#781): item 6 "Backlog" and the Plane clauses below are superseded by [ADR-027](ADR-027-openproject-community-edition-replaces-plane-as-the-operatio.md) and [ADR-030](ADR-030-openproject-owns-the-operational-backlog-after-the-cutover-g.md): OpenProject is the backlog since the cutover of 2026-12-08, and Plane was destroyed on 2026-12-09 ([decommissioning](../guides/plane-decommissioning.md), TASK-126).

> Note of 2026-12-29: the operator stated an autonomy policy, what the lead does without asking and what is always asked first. Its text is in `AGENTS.md`, "Safety"; the decision below is unchanged.

## Context

On 2026-12-04 the operator made the lead Claude Code session on `mgmt-control-01` the engineering lead of a
multi-repository program: homelab-iac is split into independently versioned SDKs, published through Forgejo,
maintained by Renovate, tracked in Plane, and consumed by homelab-iac and an independent sandbox repository.
The earlier rule, operator approval for every push and for most operations (`AGENTS.md`, "Safety"), does not fit
continuous delegated work. The operator's mandate also lists the decisions that stay with them.

## Decision

1. **Standing authorization** for the lead session, without asking again: create private repositories and the
   organizations of this ADR; branch, worktree, commit, push; open, review, approve and merge pull requests
   whose required checks and independent review passed; tag, release, build and publish packages and images;
   update dependency pins in consumers; fix CI; manage tasks, milestones and documentation; non-destructive
   discovery; disposable sandbox resources; deploying the approved Plane and Renovate services after
   validation; routine, reversible configuration within the existing boundaries (a new DNS name and route for
   a new service, an Argo CD application, a database and role on the shared PostgreSQL, a Phase path for a new
   service, a bot account and token for an approved service, a CI runner registration for a new organization).
2. **Operator decisions** (asked with the exact decision, consequences, alternatives and a recommendation,
   while unrelated work continues): destroying or replacing live infrastructure; possible data loss;
   significant firewall, routing, management-connectivity or authentication changes; privileged identities
   beyond what is established; anything that weakens security or recovery; architecture outside the program;
   purchases and commercial licences; irreversible migrations or major changes to critical stateful services
   (Forgejo, PostgreSQL, Phase, Authentik, DNS). `tofu apply` that replaces or destroys a resource stays here;
   additive applies of new roots and sandbox resources are routine.
3. **Controls stay**: branch protection, review requirements, CI gates, the deploy runner's approval files, the
   Make approval variables (the lead sets them for authorized operations), the worker identity (TASK-048).
   Only the lead pushes, merges, publishes, holds credentials and touches live infrastructure; workers commit in
   their clones under `/srv/agent-work`. An agent's claim is never evidence: the lead verifies the merged
   commit, the release job, the installed package and the deployed outcome, and records it in the task.
4. **Organizations**: `doku-automation` holds the SDKs (one repository per independently versioned capability:
   `doku-secrets-sdk`, `doku-netbox-sdk`, then provisioning modules, the Ansible collection, runtime and
   deployment engine); `doku-platform` holds engineering-platform repositories (`renovate-config`, shared CI,
   project-management integration, the sandbox consumer). Repositories are private. homelab-iac (`Homelab`
   organization, public) stays the authoritative infrastructure consumer and keeps the deployment of every
   service, Renovate and Plane included.
5. **Packages and versions**: Semantic Versioning, one `vX.Y.Z` tag per release, release CI publishes to the
   owning organization's Forgejo registry (Python: PyPI registry; images: OCI; OpenTofu modules: Git tags;
   Ansible collection: chosen in its task). Consumers pin exact versions; Renovate proposes updates; no
   automerge of infrastructure changes.
6. **Backlog**: `tasks/` stays authoritative until Plane is operational and its integration validated; then a
   decision moves operational task management to Plane with explicit ownership. Forgejo stays authoritative for
   source, pull requests, CI and artifacts.

## Alternatives considered

- **Per-operation approval kept**: safe but stalls a four-agent program on the operator; rejected by the
  operator.
- **One monorepo with internal packages**: no independent versions or consumers; contradicts the mandate.
- **Public SDK repositories**: simpler consumption, but the operator chose private repositories.

## Consequences

- Consumers and CI need a package read credential for private registries; bot accounts need an admin-scoped
  Forgejo token, which the lead does not have yet (the operator provides one).
- `AGENTS.md` and `CLAUDE.md` point here instead of requiring approval per push.
- The program roadmap and registry: [DokuLab engineering program](../architecture/dokulab-program.md).
