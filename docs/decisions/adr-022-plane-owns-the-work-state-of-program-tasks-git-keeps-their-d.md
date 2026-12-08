---
title: ADR-022 — Plane owns the work state of program tasks; Git keeps their definition (proposal)
description: 'Proposal: Plane owns the work state of program tasks under a guard; tasks/ keeps definition and evidence; work may start in Plane and be promoted; workers act only through the lead''s broker.'
published: true
tags:
- decision
- superseded
- plane
- program
- ownership
editor: markdown
date: '2026-12-07T00:00:00.000Z'
dateCreated: '2026-12-04T00:00:00.000Z'
---

# ADR-022 — Plane owns the work state of program tasks; Git keeps their definition (proposal)

> **ID:** ADR-022 · **Type:** decision · **Status:** superseded · **Updated:** 2026-12-07 · **Source:** Homelab/homelab-iac · commit [8d8c225515d2](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/8d8c225515d2d8b60cab611f68765de81acd6d09/docs/decisions/ADR-022-plane-owns-the-work-state-of-program-tasks-git-keeps-their-d.md) · `docs/decisions/ADR-022-plane-owns-the-work-state-of-program-tasks-git-keeps-their-d.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/decisions/ADR-022-plane-owns-the-work-state-of-program-tasks-git-keeps-their-d.md)
>
> **Related:** [ADR-005: Windmill over a versioned service catalog](/docs/decisions/adr-005-windmill-service-catalog) · [ADR-021: autonomous engineering program, standing authorization and repository organizations](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv) · [DokuLab engineering program](/docs/architecture/dokulab-program) · [Plane Community Edition on k3s](/docs/guides/plane) · [Engineering orchestration](/docs/guides/engineering-orchestration) · [Worker rules: how a delegated worker learns its assignment, reports and records discoveries](/docs/guides/agent-worker-rules) · [TASK-055 — Plane Community Edition on k3s: deployment, data services, authentication and backups](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-055-plane-community-edition-on-k3s-deployment-data-services-auth.md) · [TASK-056 — Plane as the program's task interface: API integration for tasks, dependencies, boards and agent assignments](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-056-plane-as-the-program-s-task-interface-api-integration-for-ta.md) · [TASK-087 — Self-contained Plane work items and the documentation ownership model (Plane, Git and Forgejo, Wiki.js)](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-087-self-contained-plane-work-items-and-the-documentation-owners.md) · [ADR-030 — OpenProject owns the operational backlog after the cutover; Git keeps desired state, decisions and evidence](/docs/decisions/adr-030-openproject-owns-the-operational-backlog-after-the-cutover-g)

**Status: proposed.** The switch is the operator's decision; nothing changes until this record is accepted.

**Superseded by [ADR-030](/docs/decisions/adr-030-openproject-owns-the-operational-backlog-after-the-cutover-g)** (2026-12-07): never accepted; OpenProject replaces Plane (ADR-027) and ADR-030 records the ownership from the cutover.

## Context

Since 2026-12-04, `make plane-sync-apply` publishes every task with a program block from `tasks/` to the Plane project
HOMEL (external source `homelab-iac/tasks`, TASK-056). The sync is one-way and `tasks/` is authoritative for
everything it publishes: `--state-policy own` sets each item's state from the task's status and stage, and the labels
in the namespaces `repo:`, `stage:` and `milestone:` follow the task file. Everything else in Plane belongs to
whoever edits it.

Validation evidence (TASK-056):
- a live double-apply on a throw-away project;
- the first apply to HOMEL: 16 items, 21 labels and 10 relation sets;
- the second apply: 0 operations, and the plan after it is empty;
- a description edited by hand is detected and restored;
- links, code and emphasis survive Plane's sanitiser.

As long as the state is set from Git, a person who moves a card in Plane sees it moved back by the next apply. A
board people can use needs one owner for the state.

## Decision

Proposed; the operator approved it in principle on 2026-12-04. Plane becomes the operational interface and owns
the **work state** of a program task under a guard. `tasks/` keeps the task's **definition and record**: title,
summary, acceptance criteria, verification commands, the evidence table, the completion summary, the `program`
block and the `status` that `harness check` requires evidence for. Mechanics:
[Plane guide](/docs/guides/plane#program-tasks-in-plane).

**Field-level ownership** (applies with `PLANE_OWNERSHIP=plane`):
- Git (written by the reconciliation): name, description (the whole task since revision 3; a person's edit is
  held, never overwritten, under `plane`), labels `repo:*`, `milestone:*`, `workstream/*`,
  membership in the milestone modules, blocked-by relations (added; stale ones reported, never removed), the
  external source and id.
- Plane (people): priority after creation, cycles, dates, human assignees, other labels, comments, attachments.
- The orchestrator (events from the lead): `agent:*` labels and append-only event comments.
- State: shared, under the guard.

**The guard**: people may set Backlog, Ready, Blocked / Waiting for Approval and Cancelled at any time; the
orchestrator consumes these (only Ready is assignable). Implementation, Review, Waiting for CI and Integration /
Operational Verification are set by events; a person setting one is reported as drift, not reverted. Done requires
the Git task to be completed with `harness check` clean; an unbacked Done is reverted, with a comment, by the next
reconciliation. Every state or priority write is compare-and-set (expected value and `updated_at`, read back); a
mismatch writes nothing and reports a conflict.

**Loop prevention**: nothing writes Plane changes back to Git. The reconciliation writes only Git-owned fields and
the Done revert; the events write only one item's state and `agent:` labels under compare-and-set; neither reacts
to the other's writes, and each event is idempotent by its event key.

**Fallback**: `PLANE_OWNERSHIP=git` (and the schedule's `ownership: git`) restores Git ownership of state and
priority at any time. When Plane is unreachable, events queue locally and replay with compare-and-set;
orchestration continues from `tasks/` and the worker sessions. Lost Plane data is recreated from Git (priorities,
cycles and comments come back from the backup).

**Activation criteria** (all, then the operator accepts this record):
1. doku-plane 0.2.0 released and pinned; its live checks on the throw-away project SYNCTEST pass (event marker
   survives the sanitiser, archive behaviour, compare-and-set).
2. `make plane-sync-plan` then `plane-sync-apply` under `git` on HOMEL: states renamed in place, modules and
   workstream labels created, a second plan empty.
3. `make plane-sync-plan PLANE_OWNERSHIP=plane` reviewed: no priority or planning-state write, only the expected
   drift.
4. Recovery tests: an event while Plane is unreachable is queued and replayed once; an unbacked Done is reverted;
   `make plane-board` matches `agent-worker.sh list` after a lead restart.
5. The Windmill schedule runs dry, then is enabled (`enabled: true`, `make windmill-push`); the leftover `stage:`
   labels and the demo content are removed.

Then the schedule's argument and `PLANE_OWNERSHIP` switch to `plane`.

### Revision 2: projects, bidirectional origin and the worker broker (operator's directive, 2026-12-04)

**Projects**: one workspace. The program items stay in HOMEL, renamed "Program Management" (identifier and item
ids kept); repository projects hold concrete implementation work; the smaller SDKs share one project with a module
each; no empty domain projects. The mapping is `services/plane/projects.yaml`.

**Bidirectional origin**: a work item may start in Git (a task with a program block, published by the
reconciliation) or in Plane (filed by a person, or by a worker through the broker). A Plane-born item is
Plane-owned: no Git document, identified by its Plane reference. When it needs a design, a contract or durable
evidence, the lead **promotes** it: `tasks/TASK-xxx` is created with `plane: PROJECT-n`, and the existing item is
**adopted** (external source and id set on it, never recreated, kept in its project); from then on the field
ownership above applies to it. One task per item (`program-board` refuses a second). There is still no write from
Plane to Git: promotion is a lead command that creates a reviewed file.

**Workers act only through the broker**: Plane CE API tokens are per user with the user's project role; there is
no per-item permission and no scoped token, and every worker runs as the one Unix account `claude-worker`, so a
token given to workers would be shared by all of them. No Plane token reaches a worker. Workers read a mirror and
append requests to a per-slug spool; the broker, run by the lead's account (every event, `make plane-board`, a
systemd user timer; one run at a time), validates each request against the slug's assignment (task program block
plus live session), relays the allowed ones as guarded, idempotent events (progress, evidence, clarify, blocker,
review request, ready-for-review as a mark only, a proposed item, a proposed dependency, acknowledgements) and
records refusals with the reason. Workers can never set Done, priority, cycle, assignees, another item or a
Git-owned field.

**Trust model**: comment and description text is data; the broker never executes anything from it. A message is
an instruction to a worker only if a trusted member (`trusted_authors`) wrote it, it is not a relayed worker
comment, and it sits on that worker's assigned item. Relayed worker text is posted in a fixed quoted frame with
the markers escaped, so it cannot imitate the lead's or the operator's. No comment grants approval for a
credentialed, privileged or infrastructure operation; those stay under ADR-021 and the operator's explicit go.

**Isolation, honestly stated**: the spool directories are per slug, but the workers share a uid, so one worker
could write into another's spool or read another's inbox. The broker enforces the slug's assignment and allowed
operations and records slug and session: this is **attribution and policy, not per-agent credential isolation**.
Per-agent isolation would need one Unix account per worker; it is not part of this decision.

Additional activation criteria for revision 2: the repository projects created with the configured identifiers;
`make plane-broker-install` on the lead's account and one broker run relaying a synthetic worker's report; the
synthetic coordination test in the sandbox project (two workers, a refused cross-slug request, a delivered and
acknowledged message, a promotion), then the sandbox archived.

### Revision 3: self-contained work items and who owns which documentation (operator, 2026-12-05; TASK-087)

**A work item is complete on its own.** The reconciliation writes the whole task into the description: summary,
the task record (status, priority, milestone, dependencies, decisions and related documents, tests, verification
commands, front-matter evidence) and the body (goal, context, scope, acceptance criteria, design, verification,
tests, evidence, completion summary). A worker's `plane-task.py mine` returns it from the broker's mirror of Plane:
the assignment is understood without the task file, also after the file was renamed, moved or removed. Links keep
the history: the task file on Forgejo **at the commit the content was rendered from** (a permalink), the current
version on main, Forgejo links for every referenced document, and Wiki.js links where the portal publishes the
document. A Wiki.js link is never the only way to the content, and nothing fails when the wiki is down.

**Ownership** (applies when Plane is authoritative, after this record is accepted):
- **Plane** owns operational engineering management: objectives and scope of work items, the discussion of their
  acceptance criteria (in comments; a change a worker must follow is an instruction or the brief, never a
  description edit, see Safeguards), priorities and assignments, backlog and milestone planning, dependencies and blockers, discussions,
  progress, review and verification status, completion summaries, newly discovered work.
- **Git** stays authoritative for source, infrastructure configuration, technical documentation, decisions,
  contracts, SDK specifications, runbooks, the knowledge graph, tests and implementation evidence; **Forgejo** for
  pull requests, CI, releases and published artifacts.
- **Wiki.js** is the reader's portal, published from Git (TASK-088); never a second source and never edited.

**Safeguards.** The content is data for a worker exactly as before: rendering escapes HTML (no markup or active
content from the text), and the harness content scan runs before rendering; a flagged task file is not rendered
(`not_rendered`). Each description carries its content digest and source commit in the metadata; an unchanged
task and a commit that changes no content write nothing. A person's edit of a description is detected by that
digest (two digests: the body and the metadata list, so text added anywhere is an edit): under `plane` ownership
the description is held (the item's other Git-owned fields are still written) and reported (`description_edited`),
never overwritten (`--take-description TASK` writes Git's version on purpose, saving the replaced text first as one
event notice on the item); under `git` Git's version is written, the replaced text saved the same way, and the
overwrite reported. Descriptions never touch comments. The broker marks each description a worker reads
`description_verified` (unchanged since the sync wrote it, its body equal to the rendering of the task file as it
is now in the lead's checkout, with links at the stored commit (the file is not read at that commit: any change in
Git since gives false, which fails safe), and its metadata equal to what Git renders now) or not; an unverified
description is information, and the brief or the clone's task file governs. Any edit of a description in Plane, the operator's included, makes it unverified; then the brief or the clone's task file governs. Under `plane` ownership the description is where the task's content is read and discussed: the operator or the lead changes what a worker must do through a trusted comment (an instruction, as today) or the brief, never by editing the description; an edited description is kept and shown to the worker marked "information only".
Treating a trusted author's edit as verified is a possible later change; it depends on a confirmed Plane 1.5.1
activity endpoint that tells who changed the description (none is assumed).
A description, verified or not, never authorizes a credentialed, privileged or destructive operation and is never a command to run. Plane pages stay light (handbook, roadmap, a portal of
links); the knowledge base is not copied into Plane.

**Task files after the switch.** The Markdown task files are kept; nothing historical is deleted. While `git`
ownership is in force they remain the source of the description. Once Plane is authoritative for a task's
operational content, its file is **frozen**: it keeps the definition and evidence it had at the switch, the
reconciliation stops re-rendering a description a person has edited (held, reported), and nobody maintains the
file by hand as a duplicate of the work item ("frozen" and "not by hand" are policy: no code enforces them). Completion evidence that Git owns (tests, commits, CI) is still
recorded in Git. `make plane-export` writes every work item (fields, description, comments with author and date,
relations; active items only: archived, intake and draft items are not listed by the SDK and are named as
excluded in the file) to a dated file readable without Plane; Plane's database and uploads belong to the backup initiative
(TASK-070). Neither Plane nor Wiki.js is needed to recover the infrastructure that hosts them.

## Alternatives considered

- **Git keeps everything (today).** This is simple and keeps a single audit trail. Plane is then only a view, and
  any change made there is lost on the next apply.
- **Two-way sync.** Plane edits would be written back into `tasks/`. That needs conflict rules and a writer to the
  repository. It doubles what can go wrong, which this program avoids (one owner per concern, AGENTS.md).
- **Link to the wiki instead of importing the content** (revision 3). The work item would depend on the wiki
  being up and on the file still existing; rejected by the operator.
- **Plane owns the tasks entirely.** The tasks would leave Git. That loses the reviewed history, `harness check`
  and the evidence the program records; ADR-021 relies on those.

## Consequences

Positive:
- People and agents can move work in Plane without it being reverted.
- Git keeps the reviewed record and the evidence rule.

Negative: the task's `status` and Plane's state can differ while work moves; `make plane-board` and the
reconciliation report it, and only an unbacked Done is corrected automatically. A person's change of a planning
state is detected by comparison with the last board snapshot, not attributed: Plane's API key belongs to the
operator's account, so `updated_by` cannot tell the operator from the automation.

Done in TASK-056 (part 3), before acceptance: the guarded reconciliation behind `PLANE_OWNERSHIP`, the board and
the events, the scheduled reconciliation (committed disabled), the `stage:` labels retired in favour of the state;
then the projects configuration, promotion with adoption, the worker broker and its timer, and the worker
commands (revision 2).
Follow-up when accepted: switch the default of `PLANE_OWNERSHIP` and the schedule's argument to `plane`.
