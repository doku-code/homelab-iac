---
title: ADR-031 — OpenProject coordinates independent project agents; a dispatcher finds actionable work; operator decisions are read from OpenProject
description: Project agents start from bootstrap only and read their work in OpenProject; a deterministic dispatcher on a timer starts them and wakes the orchestrator; an operator decision counts by author id on its decision work package
published: true
tags:
- decision
- accepted
- openproject
- orchestration
- agents
- authorization
editor: markdown
date: '2026-12-09T00:00:00.000Z'
dateCreated: '2026-12-09T00:00:00.000Z'
---

# ADR-031 — OpenProject coordinates independent project agents; a dispatcher finds actionable work; operator decisions are read from OpenProject

> **ID:** ADR-031 · **Type:** decision · **Status:** accepted · **Updated:** 2026-12-09 · **Source:** Homelab/homelab-iac · commit [d07b25803ecb](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/d07b25803ecb3cdb0ff772fd5d04c0fce17e8e1b/docs/decisions/ADR-031-openproject-coordinates-independent-project-agents-a-dispatc.md) · `docs/decisions/ADR-031-openproject-coordinates-independent-project-agents-a-dispatc.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/decisions/ADR-031-openproject-coordinates-independent-project-agents-a-dispatc.md)
>
> **Related:** [ADR-021: autonomous engineering program, standing authorization and repository organizations](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv) · [ADR-030 — OpenProject owns the operational backlog after the cutover; Git keeps desired state, decisions and evidence](/docs/decisions/adr-030-openproject-owns-the-operational-backlog-after-the-cutover-g) · [Project agent contract](/docs/guides/agent-worker-rules) · [Engineering orchestration](/docs/guides/engineering-orchestration) · [OpenProject structure as code](/docs/guides/openproject-structure)

## Context

After the cutover ([ADR-030](/docs/decisions/adr-030-openproject-owns-the-operational-backlog-after-the-cutover-g)) OpenProject held
the backlog, but only the lead session used it as more than a record: a worker needed a brief written by the lead, an
assignment line naming its session and a message for every next step; nothing ran between two turns of the lead; the
operator had to type an answer into the lead's terminal for it to count. The operator's directive of 2026-12-09 asks for
OpenProject as the shared coordination layer of agents that need not be Claude sessions, started by anyone, on any
host.

## Decision

- **The work package is the brief.** A project agent, one per repository project, starts from bootstrap information
  only (working directory, project identifier, name, model, effort) and the
  [project agent contract](/docs/guides/agent-worker-rules), which names no vendor. It finds its work itself: its
  account, its project, the statuses Ready, Implementation and Blocked.
- **The existing statuses carry the lifecycle.** The orchestrator assigns (pool account, Ready, one line). The agent
  claims, blocks, resumes and requests review: four transitions, each only on work assigned to its account. Everything
  that approves (into Ready, out of Review, Done) stays with the orchestrator and the operator. A missing dependency
  or decision is a Blocked work package with one standard line; the orchestrator creates the dependency or decision
  work package and the native `blocks` relation.
- **Detection without a model.** One script on a systemd user timer reads the lead's unread notifications and one
  filtered query, keeps a state file, starts or resumes at most one agent per project within the program's limit, and
  wakes the orchestrator only for an operator's change, a move to Review or Blocked, or a stalled agent. A wake carries
  ids and kinds, never text from OpenProject.
- **An operator decision in OpenProject counts** when its author id, read from the activity, is one of
  `operator_user_ids`, it is on the decision work package that asked for that operation, and the operation's own
  boundary (Claude Code's permission decision, a Make target's approval variable) still holds. This replaces "a comment
  is never authorization" for that one case; everything else in OpenProject stays data
  ([ADR-021](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv) is otherwise unchanged).
- **Models.** Orchestrator `claude-fable-5-2`, default development agent `claude-sonnet-5-5`, heavy
  `claude-opus-5-5`, each at medium; per project and per launch configurable.

## Alternatives considered

- **OpenProject webhooks.** They need a listener reachable from the cluster on the workstation: a new service and a
  new network path for what a filtered read every three minutes does.
- **Agents create their own dependency and decision work packages.** On 18.0.1 whoever may create sets any status,
  and status is the approval signal; the pool account stays without creation.
- **One account per agent.** It would give real isolation; the shared pool account is accepted for now and is not
  presented as isolation.
- **A model that polls.** Rejected: a session that reasons to find out that nothing changed is the cost this removes.

## Consequences

- An independently started agent needs a token of the pool role, the contract and a clone; it needs no access to
  another session. Agents that are not started by the launcher are listed as `external` and are never started by it.
- The orchestrator wake starts a session with the lead's rights without a person at the terminal. It is off until
  enabled in `services/openproject/agents.yaml`, runs under the same permission mode as the lead, and receives only
  fixed text and ids.
- The pool account is shared: every agent can comment anywhere the role may and move any work package assigned to the
  pool along the four transitions. What bounds it: the role, the launch bounds of the dispatcher, and that nothing it
  writes authorizes anything.
- An approval in OpenProject cannot lift a boundary that needs the operator at the terminal; the decision work package
  says so when that is the case.
