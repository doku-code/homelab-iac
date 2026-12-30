@AGENTS.md

<!-- harness:managed:start v=0.1.0 -->
## Claude Code notes

- Project instructions are in `AGENTS.md`, imported above. Do not duplicate them here; add Claude-specific notes outside this block.
- Skills: `/project-onboarding`, `/context-retrieval`, `/task-execution`, `/documentation-maintenance`, `/technical-research`, `/implementation-review`.
- Path-scoped rules in `.claude/rules/` apply when editing documents under `docs/`, `milestones/`, `tasks/` or `history/`.
- A `SessionStart` hook injects `harness status --brief` when the `harness` CLI is on PATH; otherwise run it yourself.

### Delegation (native subagents only)

You are the primary agent: you read the documentation path, pick the task, implement, integrate, validate, document. Subagents are optional helpers, not a team.

- Available: `harness-context-retriever` and `harness-code-reviewer` (file tools only, no shell: they cannot write or run anything; pass the reviewer the changed paths or the diff), `harness-test-runner` (has a shell, restricted by instruction to the recorded verification commands), `harness-implementer` (may edit; only with a precise brief listing the files it may touch).
- Limits enforced by `.claude/settings.json`: at most 3 concurrent subagents, spawn depth 1 (subagents cannot delegate). Budget by convention: at most 4 delegations per task; stop delegating once the evidence is sufficient.
- Delegate only genuinely independent work with a defined objective and expected output; SIMPLE and most STANDARD changes run directly here (task policy in `AGENTS.md`). Reuse findings already in `docs/`, tasks and history before researching again. No verification swarms: automated tests are the validation; a review is supplementary.
- Integrate subagent results yourself, run the verification commands, then update the task and documentation with observed outcomes and unresolved blockers.
<!-- harness:managed:end -->

## Project notes (homelab-iac)

- The harness CLI is vendored in `tools/agent-harness` (see its README to update) and installed into the
  repository environment: run `.venv/bin/harness …` (the SessionStart hook does this).
- `harness update` reports `.forgejo/workflows/harness-docs-validate.yml` and `harness-wiki-publish.yml` as
  conflicts on purpose (main-only gate, `homelab-iac` runner, vendored harness, job token only); keep those
  adaptations, and never take the template's publish step back. The documentation is published to the Wiki.js portal
  from the repository (`scripts/wiki-export.py`, ADR-029); the Forgejo built-in wiki is no longer published: edit the
  docs, never the portal.
- Engineering orchestration (operator's mandate, 2026-12-04; supersedes the managed block's "3 concurrent" and
  "primary agent implements" for the lead session): the session started as `lead` in `~/repos/homelab-iac` coordinates
  the program and delegates substantial independent work; at most **4 actively executing** delegated agents
  (subagents plus busy worker sessions, read-only reviews included), depth one. Implementation workers run as
  the unprivileged `claude-worker` account, one clone each (`scripts/agent-worker.sh prepare|start|send|logs|fetch`),
  never in the main checkout; in-process subagents (lead's permissions) get read-only work only. Only the lead
  writes the main checkout, pushes, and runs credentialed or live operations. Backlog: OpenProject (ADR-030): each
  loop iteration starts with `make openproject-cycle`; assign with `make openproject-assign` (without `SESSION`: to a project agent); `tasks/` and
  `milestones/` are history since the cutover (never edited or created by hand), `harness status` shows them as they
  stood then. A new request is an additional workstream unless the
  operator says it replaces one. Scope is the hierarchy declared in services/openproject/structure.yaml: an independent project hosted on the shared services (the operator's own projects) is never selected, assigned, monitored or reviewed, and the cycle leaves its work packages out (operator, 2026-12-11). On resume, follow the recovery procedure: [orchestration guide](docs/guides/engineering-orchestration.md).
- Models and effort (operator, 2026-12-09; [table](docs/guides/engineering-orchestration.md#models)): orchestrator
  (lead) `claude-fable-5-2` at medium (the operator switches it with `/model` and `/effort`); default development agent
  `claude-sonnet-5-5` at medium (routine SDK work, ordinary changes, tests, documentation, small fixes, proportionate
  reviews); heavy `claude-opus-5-5` at medium (complex implementation, infrastructure logic, cross-component changes,
  difficult debugging). `high` only for real complexity or risk (security-sensitive, credential, concurrency,
  ownership, destructive-safeguard, migration or recovery work). Configurable per project and per launch: pass them
  explicitly (`--model`/`--effort`, `AGENT_WORKER_MODEL`/`AGENT_WORKER_EFFORT`; Agent tool `model`/`effort`); never
  switch a running session. Check a session's effective model in its transcript, not by assumption.
- Agent lifecycle (operator, 2026-12-04): the limit of 4 counts every *executing* delegated agent (worker sessions,
  in-process subagents, teammates, reviewers); idle sessions do not count. Before launching, reconcile with
  `ListAgents` and `agent-worker.sh list`. Reuse a persistent worker session (`send`) for follow-ups in its repository,
  and the same reviewer for the next round of the same change; spawn new only for independent work. When a reviewer's
  findings are in a brief or task evidence (copy briefs to `.local/reviews/`), retire it with `TaskStop`; stop a
  superseded worker session with `claude stop <id>` as claude-worker after each `send`. Never stop a session with
  uncommitted work or unresolved findings. Record the session model/effort in the work package's assignment comment.
- Standing authorization and the operator's decision list: ADR-021. Program roadmap, milestones, repository and
  package registry: `docs/architecture/dokulab-program.md`. Workers run as `claude-worker` in clones under
  `/srv/agent-work` via `scripts/agent-worker.sh` (TASK-048); never give a worker a credential, except the OpenProject
  worker account's token (shared by every worker session, role DokuLab Worker; docs/guides/agent-worker-rules.md).
- Continuous loop: when an agent finishes, verify its report and diff, review, reconcile CI, merge, publish,
  integrate, record evidence, assign the next ready task; checkpoints to the operator are not stopping points.
- No review or report ceremony that does not change a decision; never create work only to fill agent slots.
- Primary workstation: `agent-compute-01` (headless Ubuntu VM on `pve-compute`, since 2026-12-20; `mgmt-control-01` was deleted on 2026-12-30; `~/repos/homelab-iac`; [workstation layout](docs/guides/engineering-orchestration.md#workstation-layout)). Read `docs/handoff.md` first; its
  "First steps" section lists what the operator still has to do at the keyboard (logins, tokens).
- OpenTofu state for `pve-management-control` exists only on the workstation; never create a fresh one.
- Backup storage policy (operator, 2026-12-21, #685): durable backups land on TrueNAS, `backup-pool` mandatory
  (`fast-pool` only as an additional copy), never a permanent backup repository on a Proxmox compute node or a volume
  served from one; jobs may run anywhere ([storage policy](docs/architecture/backup-and-recovery.md#storage-policy)).
- TrueNAS storage (operator, 2026-12-21, #741; 2026-12-22, #757): five pools with fixed responsibilities, `boot-pool`, `app-pool`,
  `fast-pool`, `tank`, `backup-pool` ([table](docs/architecture/data-services.md#truenas-storage)); k3s, the Patroni VMs
  and the other Proxmox workloads do not move to TrueNAS; each move to `app-pool` is its own decision.
- Storage placement (operator, 2026-12-22, #749, #757): active data on SSD or NVMe; `backup-pool` holds backups and,
  as one declared exception, the installation and recovery media (`backup-pool/media`); no live application may need
  it, the backup services and approved installation or recovery operations excepted; at most 75 % of it promised
  ([policy, exception and known violations](docs/architecture/data-services.md#placement-policy), [capacity
  budget](docs/architecture/backup-and-recovery.md#storage-policy); `tests/backup-coverage.py`).
