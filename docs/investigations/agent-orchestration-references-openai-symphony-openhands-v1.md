---
title: 'Agent orchestration references: OpenAI Symphony, OpenHands V1 and ACP against our harness'
description: 'Symphony, OpenHands V1 and ACP compared with our worker launcher and dispatcher on the problems met in #643; build versus reuse; prioritized recommendations for review'
published: true
tags:
- investigation
- current
- orchestration
- workers
- research
editor: markdown
date: '2026-12-20T00:00:00.000Z'
dateCreated: '2026-12-20T00:00:00.000Z'
---

# Agent orchestration references: OpenAI Symphony, OpenHands V1 and ACP against our harness

> **ID:** INV-agent-orchestration-references-openai-symphony-openhands-v1 · **Type:** investigation · **Status:** current · **Updated:** 2026-12-20 · **Source:** Homelab/homelab-iac · commit [273a701cb8c9](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/273a701cb8c9e61de6ca0788672be1f502b96f6d/docs/investigations/agent-orchestration-references-openai-symphony-openhands-v1.md) · `docs/investigations/agent-orchestration-references-openai-symphony-openhands-v1.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/investigations/agent-orchestration-references-openai-symphony-openhands-v1.md)
>
> **Related:** [Engineering orchestration](/docs/guides/engineering-orchestration) · [Project agent contract](/docs/guides/agent-worker-rules)

Work package #646 (parent #640). Research only: nothing here is decided, and no implementation work package was
created from it. The recommendations in section 13 are for the operator's review.

## Question

Our worker harness met a series of concurrency, lifecycle, workspace and isolation problems in #643. Before more
custom code: what do OpenAI Symphony and OpenHands V1 do about the same problems, what can we reuse or imitate, and
is our own implementation becoming more complex than our scale (one host, four workers) justifies?

## Method

- Specifications, source and tests read at fixed revisions, from shallow clones in a scratch directory. Nothing
  was built, installed or run; no dependency was added.
- Two read-only research agents (one per project) produced source notes with a file and line for every claim; the
  lead compared them with our code and with the #643 record (review rounds 1 and 2, three merge-gate runs, the live
  validation).
- Every statement carries one of three marks: **\[V\]** verified in the code at the cited lines, **\[D\]** documented
  only (specification, README or documentation site), **\[I\]** inference.

| Short | Repository | Revision | Licence |
|---|---|---|---|
| SYM | [openai/symphony](https://github.com/openai/symphony/tree/be10a1b79df723d6d7612b5651c8522704dafb2e) | `be10a1b79df723d6d7612b5651c8522704dafb2e` (2026-09-15) | Apache-2.0 |
| SDK | [OpenHands/software-agent-sdk](https://github.com/OpenHands/software-agent-sdk/tree/63e73d8d4e7512a898eae1ade6e19fb66251e717) | `63e73d8d4e7512a898eae1ade6e19fb66251e717` (2026-12-20) | MIT |
| OH | [OpenHands/OpenHands](https://github.com/OpenHands/OpenHands/tree/eac4f8fd320e716a046b2b8fd8404c81e3239603) | `eac4f8fd320e716a046b2b8fd8404c81e3239603` (2026-12-20) | MIT |
| ACP | [agentclientprotocol/agent-client-protocol](https://github.com/agentclientprotocol/agent-client-protocol/tree/0514d64fa228df0b9def0446829d49046fc2e0f4) | `0514d64fa228df0b9def0446829d49046fc2e0f4` (2026-12-16) | Apache-2.0 |

A citation `SYM:path:line` is the immutable link `https://github.com/<repository>/blob/<revision>/<path>#L<line>`.
Symphony paths are below `elixir/lib/symphony_elixir/` unless they start with `SPEC.md` or `elixir/`; SDK paths
named `conversation_service.py`, `event_service.py`, `conversation_lease.py`, `config.py` are below
`openhands-agent-server/openhands/agent_server/`, `registry.py` below its `docker_runtime/`, `acp_agent.py` below
`openhands-sdk/openhands/sdk/agent/`. Ours: `main` at `2fce3349` (the merge of #643).

Not examined (no source available): the OpenHands Automation Server (`OpenHands/automation`), the OpenHands CLI,
the commercial enterprise server and runtime API, the `claude-agent-acp` adapter.

## 1. Executive summary

1. **Neither project can replace our harness, and neither should be installed.** Symphony is a Codex-only
   engineering preview in Elixir with one workspace and one run per issue, no cross-process exclusion and no
   operating-system isolation. OpenHands V1 can drive Claude Code only through ACP, where it answers every permission
   request with "allow" and runs Claude Code in `bypassPermissions`; that path has no Remote Control conversation.
   Both conflict with requirements we keep (Remote Control visibility, one persistent worker per repository,
   restricted account, permission checks).
2. **Several of our #643 problems are solved in both by structure, not by more checks**: one authority that
   serializes every scheduling decision; ownership carried in data (a lease with process id, start time and
   generation) instead of a lock held across a child's life; "idle" as a conjunction of explicit facts re-checked at
   the moment of the stop; refusing to fork a session on resume.
3. **Some of our problems neither project addresses**: the lead/worker account boundary and permission inheritance
   in a shared work area, organization and repository name collisions, limits across separate launcher processes,
   an independent merge gate with repeated review cycles. Our answers there are our own and are stronger than
   theirs.
4. **Our implementation is too complex in one place only: lifecycle state transitions written in Bash.**
   `scripts/agent-worker.sh` grew from 464 to 876 lines in #643, its test from 900 to 1,380; it took two review
   rounds and three gate runs, and both gate failures were shell and permission-environment sensitivities. The
   privilege crossing (sudo, systemd scope, bundles) is appropriate in Bash; the limit, uniqueness, idle, reap and
   resume logic is not.
5. **Recommended direction, small**: one Python module owns worker lifecycle state under one lock and one state
   file, used by both the lead's commands and the dispatcher; Bash keeps the privilege crossing. No daemon, no
   database, no event bus, no new dependency at our scale. Details and order: section 13.

## 2. Symphony: architecture and implementation

Status: specification "Draft v1", implementation 0.0.3, "low-key engineering preview for testing in trusted
environments"; the command refuses to start without a flag acknowledging it runs "without the usual guardrails"
(SYM:README.md:10, SYM:cli.ex:111) **\[V\]**. Elixir 1.19 on OTP 28. The only agent backend is the Codex app-server
over stdio (SYM:codex/app_server.ex:1) **\[V\]**.

::block-diagram
```mermaid
flowchart LR
  T[(Tracker: Linear, GitHub, Jira...)] -- read only --> O[Orchestrator: one GenServer, state in memory]
  W[WORKFLOW.md: limits, states, hooks, prompt] -- reloaded every second --> O
  O -- one task per issue --> R[AgentRunner]
  R --> WS[workspace root / issue key]
  R -- JSON-RPC over stdio --> C[codex app-server]
  C -- tool calls executed host-side --> T
  C -- events --> O
```
::

- **Tracker-driven loop.** Each tick: reconcile running issues, validate configuration, fetch candidates, sort,
  dispatch (SYM:SPEC.md:733, SYM:orchestrator.ex:256) **\[V\]**. The orchestrator only reads the tracker; the agent
  writes it through tools; ticket and pull-request logic is in the prompt, by design (SYM:SPEC.md:60) **\[D\]**.
- **Eligibility and dependencies.** Active state, required labels, not running or claimed, slots free; blockers are
  folded by the tracker adapter into one `dispatchable` flag, and for Linear they count only while the issue is in
  `Todo` (SYM:orchestrator.ex:816, SYM:linear/client.ex:496) **\[V\]**. **Immediately before each spawn the single
  issue is fetched again and re-checked** (SYM:orchestrator.ex:907) **\[V\]**.
- **Ownership and duplicates.** A claim is an in-memory set entry written in the same callback that spawns the
  task; nothing is written to the tracker (SYM:orchestrator.ex:953) **\[V\]**. There is no lock file, process id file
  or tracker-side claim: two instances on one project would both start the same issue **\[I\]**.
- **Limits.** Global, per tracker state and per SSH host; check and insert happen in one actor callback, so they
  are atomic within the process; only running issues hold a slot (SYM:orchestrator.ex:833, 1369) **\[V\]**. No test
  covers slot exhaustion at dispatch, although the specification requires it **\[V\]**.
- **Reconciliation and stall.** Every tick refreshes running issues: terminal state stops the run and removes the
  workspace; no longer routable stops without removal (SYM:orchestrator.ex:310) **\[V\]**. Stall is "no structured
  agent event for `stall_timeout_ms`" (default 5 min); a request for input or approval is a distinct event that
  **blocks** the issue (held, not retried) until the tracker changes (SYM:orchestrator.ex:581, 615) **\[V\]**.
- **Retry.** Failure: `min(10 s × 2^min(attempt−1, 10), 5 min)`, no maximum count; normal exit: a fixed 1 s
  "continuation" lane that resets the attempt number; timers carry tokens so a stale one cannot act
  (SYM:orchestrator.ex:1232, 1040) **\[V\]**.
- **Restart.** Scheduler state is in memory on purpose; persistence is a listed TODO (SYM:SPEC.md:2239) **\[D\]**.
  After a restart it rebuilds from the tracker and the workspace directories; agent threads are never resumed
  (SYM:codex/app_server.ex:314) **\[V\]**.
- **Workspaces.** Key = sanitized issue identifier, plus a 64-bit hash only when sanitizing changed it; containment
  is checked with symlink resolution at creation, at launch and at removal; hooks `after_create`, `before_run`,
  `after_run`, `before_remove` (SYM:workspace.ex:265, 483) **\[V\]**. No permissions or ownership are set, the
  workspace root is never scanned, so orphans of non-terminal issues are never collected **\[V, by absence\]**.
- **Repository-owned policy.** `WORKFLOW.md` front matter plus prompt, reloaded live, last good version kept on an
  invalid edit (SYM:workflow_store.ex:108) **\[V\]**.
- **Subprocess.** `bash -lc` in the workspace, tracker secrets stripped from the child, turn completion is an
  explicit protocol message, shutdown is `Port.close` with no process-group kill (SYM:codex/app_server.ex:192, 966)
  **\[V\]**; grandchildren can probably outlive a run **\[I\]**.
- **Observability, tokens.** Structured logs, a state snapshot, an optional unauthenticated loopback HTTP API;
  token totals and rate limits are displayed and never throttle dispatch (SYM:orchestrator.ex:1391, 1757) **\[V\]**.

## 3. OpenHands V1: architecture and implementation

The project was split in 2026. `OpenHands/OpenHands` is now only **Agent Canvas**, a React control center that
"does not own execution" (OH:docs/architecture.md:3) **\[V\]**; the **Agent Server** (Python 3.12, FastAPI) and the SDK
live in `software-agent-sdk`; scheduling is the separate **Automation Server** (SQLite by default); the multi-user
server and the sandbox pool became commercial. The old monorepo is archived; the stated V0 to V1 reasons are a
published API contract with a deprecation runway, the server inside the SDK, and enterprise code out of the public
repository (transition FAQ, OH issue 14841) **\[D\]**.

::block-diagram
```mermaid
flowchart LR
  UI[Agent Canvas] -- REST and WebSocket --> AS[Agent Server: one process, many conversations]
  AU[Automation Server: cron and event triggers, SQLite] -- dispatch or continue --> AS
  AS --> ST[(files: events, state, lease per conversation)]
  AS --> N[native agent via LiteLLM]
  AS -- ACP over stdio --> X[claude-agent-acp, Codex, Gemini...]
  AS -. optional .-> D[one hardened container per conversation]
```
::

- **Identity and ownership.** A conversation is a UUID; starting an existing id returns it (idempotent start,
  SDK:conversation_service.py:1737) **\[V\]**. Across processes and hosts, ownership is a **lease file**: owner id,
  host, process id, process start time, generation, 45 s lifetime renewed every 15 s. The file lock is held for
  milliseconds; a dead owner is recognized by a missing or zombie process id or a different start time in `/proc`;
  every event write is checked against the generation, so a stale owner cannot write after a takeover
  (SDK:conversation_lease.py:167, 211, 245) **\[V\]**, with a stress test that concurrent starts yield one winner.
- **Limits.** One process-local semaphore (default 10 running conversations), checked atomically on the event loop,
  refusing with HTTP 429 and telling the caller whether its message was saved (SDK:event_service.py:172, 1101)
  **\[V\]**. No limit across processes.
- **Persistence and recovery.** One JSON file per event, atomic replace, flock per append
  (SDK:openhands-sdk/openhands/sdk/conversation/event_store.py:322) **\[V\]**. A conversation found RUNNING after a
  restart gets an explicit error for each interrupted tool call and becomes ERROR; nothing re-runs by itself
  (SDK:event_service.py:1645) **\[V\]**.
- **Idle.** Eviction and container suspension require all of: no run, no pending re-run, no attached client, no
  running command, a terminal persisted status, and an unchanged generation token at the moment of the stop
  (SDK:registry.py:466, 577) **\[V\]**. Their own notes call a "finished" WebSocket event a hint only **\[D\]**.
- **Workspaces and sandboxes.** One git worktree and branch per conversation, named by its UUID, and deliberately
  no global `git worktree prune` (SDK:conversation_service.py:329) **\[V\]**. Optional Docker mode: one container per
  conversation as the host user, no capabilities, per-conversation mounts and keys; stale containers swept by an
  owner label at start; disk reclaimed by budget and retention (SDK:registry.py:646, 313) **\[V\]**. Without Docker
  the agent has the server user's full access **\[D\]**.
- **Supervision.** Agent subprocesses run in their own process group and are terminated as a group; ACP startup has
  a 90 s deadline with one retry before anything reached the agent, prompts an inactivity timeout
  (SDK:acp_agent.py:3463, 5204, 2083) **\[V\]**. A stuck detector recognizes repetition patterns.
- **Human approval.** Confirmation policies and security analyzers exist for the native agent. **For ACP agents
  they are bypassed**: every permission request is auto-approved and Claude Code runs in `bypassPermissions`
  (SDK:acp_agent.py:1892, SDK:openhands-sdk/openhands/sdk/settings/acp_providers.py:411) **\[V\]**.
- **Resume.** The ACP session id and its working directory are stored; if `session/load` fails, start-up fails and
  no new session is created (SDK:acp_agent.py:3641) **\[V\]**.
- **Subscription.** The native agent supports only an OpenAI subscription. Claude Code through ACP can use the
  host login (documentation only) or `CLAUDE_CODE_OAUTH_TOKEN`; with the token present the SDK removes
  `ANTHROPIC_API_KEY` and `ANTHROPIC_BASE_URL` (SDK:openhands-sdk/openhands/sdk/settings/acp_providers.py:128)
  **\[V\]**.
- **Coordinator and workers.** An experimental, hidden "Projects" feature wakes a coordinator conversation with a
  worker's final message, and saves an update without running it when the coordinator waits for a confirmation
  (SDK:openhands-agent-server/openhands/agent_server/project_wake.py:1) **\[V\]**.

**ACP** (wire version 1, schema 1.26.0) is JSON-RPC over stdio between one client and one agent: `session/new`,
`load`, `resume`, `prompt`, `cancel`, permission requests. It defines no session ownership, scheduling, workspace
lifecycle, limits or supervision **\[I, from the method list\]**. The v2 preview adds an explicit `idle` state with a
list of background work, and prompts that are queued instead of refused **\[D\]**.

## 4. Our current architecture

::block-diagram
```mermaid
flowchart LR
  OP[(OpenProject: work packages, assignments, decisions)]
  L[Lead session, account ubuntu, Remote Control] -- cycle, assign, review --> OP
  L -- agent-worker.sh under one flock --> S[sudo + systemd scope in dokulab-workers.slice]
  S --> W1[Worker - homelab-iac: claude --bg --remote-control, account claude-worker]
  S --> W2[Worker - doku-tofu-modules]
  W1 -- claims, reports, review requests --> OP
  W1 -- bundle --> L
  L -- lead-integrate.sh --> G[merge gate as claude-gate on validation-01]
  G -- pass --> M[(main on Forgejo)]
  DSP[dispatcher, timer disabled] -. same launcher .-> S
```
::

| Part | Where | Size |
|---|---|---|
| Worker launcher: clone, start, send, reap, stop, remove, probe | `scripts/agent-worker.sh` | 876 lines Bash, 36 functions |
| Its test | `tests/agent-worker.py` | 1,380 lines |
| Dispatcher: eligibility, dependencies, wake, deferral, own state file and own lock | `scripts/openproject_dispatch.py` | 942 lines |
| Integration and gate | `scripts/lead-integrate.sh`, `merge-gate.sh`, `merge-gate-remote.sh` | 1,515 + 674 + 259 lines |
| Cleanup of worktrees and clones | `scripts/lead-cleanup.sh` | 892 lines |
| Lead Remote Control start | `scripts/lead-session.py`, user unit, tmux | 84 lines |
| Provisioning | roles `agent_compute`, `agent_worker`; slice `dokulab-workers.slice` | |
| Contract | `docs/guides/agent-worker-rules.md`, registries `services/openproject/{structure,agents}.yaml` | |

State lives in four places: OpenProject (assignments, status), `claude agents --json` (live sessions), the
launcher's lock directory (lock, first-seen-idle record) and the dispatcher's state file with a second lock.

::block-diagram
```mermaid
stateDiagram-v2
  [*] --> NoSession: prepare (clone exists)
  NoSession --> Live: start or send, under the lock, slot free
  Live --> Live: lead's message to the live conversation
  Live --> NoSession: reap after idle grace, make-room, stop
  NoSession --> [*]: remove (not busy)
```
::

## 5. Comparative responsibility matrix

| Responsibility | Ours | Symphony | OpenHands V1 |
|---|---|---|---|
| Source of work | OpenProject work packages; workers claim and report themselves | tracker, read-only for the orchestrator | Automation Server triggers (not examined), or a person |
| Unit of execution | one persistent session per repository, assignments in sequence | one run and one workspace per issue | one conversation (UUID) |
| Scheduling authority | launcher under flock; dispatcher with a second lock | one actor process, in memory | one server process, event loop |
| Limits | global 4 and one per repository, across processes | global, per state, per host, in-process | global semaphore, in-process |
| Ownership record | session row with a process id | in-memory claim | lease file with process id, start time, generation |
| Idle or stall | session status plus last state change, grace period | no structured event for a timeout; "needs input" separate | conjunction of facts plus generation re-check |
| Durable state | files, OpenProject, Claude's own session store | none (by design) | JSON files; SQLite for automations |
| Isolation | separate Linux account, slice, deny rules, probes | none in code; recommended in the specification | none locally; optional container per conversation |
| Human approval | Claude Code auto mode and deny rules; decision work packages | policy in workflow file; sample sets "never ask" | policies for the native agent; bypassed for ACP agents |
| Validation before main | independent merge gate under a third account | none; the agent's own "land" skill loops on checks | none; read-only check badge |
| Human visibility | native Remote Control conversation per worker | terminal dashboard, HTTP snapshot | Agent Canvas |
| Policy location | `AGENTS.md`, worker contract, registries in Git | `WORKFLOW.md` in the repository, hot reload | settings store, skills |

## 6. Source files, functions and tests worth reading

| Topic | Location |
|---|---|
| Dispatch re-check before spawn | SYM:orchestrator.ex:907-1024; tests SYM:elixir/test/symphony_elixir/workspace_and_config_test.exs:810 |
| Slots, global and per key | SYM:orchestrator.ex:833-851, 1369-1375 |
| Stall, blocked on input | SYM:orchestrator.ex:581-666; test SYM:elixir/test/symphony_elixir/orchestrator_status_test.exs:903, 975 |
| Backoff and continuation lane | SYM:orchestrator.ex:1034-1073, 1232-1253; SYM:SPEC.md:797 |
| Workspace key and containment | SYM:workspace.ex:265-287, 483-510; SYM:path_safety.ex:4 |
| Workflow file reload | SYM:workflow_store.ex:108-180 |
| Ownership lease | SDK:conversation_lease.py (whole file, about 340 lines); tests SDK:tests/agent_server/test_conversation_lease.py, SDK:tests/agent_server/stress/test_lease_contention.py:56 |
| Run slot and refusal | SDK:event_service.py:172-232, 1101-1131 |
| Idle eviction conditions | SDK:registry.py:466-539, 577-632; tests SDK:tests/agent_server/test_conversation_eviction.py |
| Crash recovery of a running conversation | SDK:event_service.py:1645-1704 |
| Worktree per conversation, no global prune | SDK:conversation_service.py:157-359 |
| ACP client, resume without fork, process group | SDK:acp_agent.py:3400-3447, 3641-3686, 5204-5240 |
| Coordinator wake | SDK:openhands-agent-server/openhands/agent_server/project_wake.py |
| ACP session methods and v2 idle state | ACP:docs/protocol/v1/session-setup.mdx, ACP:docs/announcements/acp-v2-preview.mdx |
| Ours | `scripts/agent-worker.sh` (`take_lock`, `idle_since`, launch section), `scripts/openproject_dispatch.py` (`Sessions`, `_dispatch`, `locked`), `tests/agent-worker.py`, review records of #643 |

## 7. The #643 problems, one by one

Cost: S = hours, M = a day or two, L = more. "Neither" marks a problem no reference project addresses.

| # | Problem in #643 | Ours today | Symphony | OpenHands | Applies to us? | Recommendation | Cost |
|---|---|---|---|---|---|---|---|
| 1 | Worker name collided with an organization name (`remove <organization>` would have emptied its clones) | address `<organization>/<repository>`, refusals, lead-owned organization directories | sanitized key plus hash when changed | UUID everywhere | partly: they avoid meaningful names; we want them | keep; derive every path from the registry entry in one function, never from a user-typed slug | S |
| 2 | Races between concurrent launches | one flock held until the session is listed | one actor, in-process only | per-id lock, single-flight start, lease | yes | keep the lock; move the critical section to Python (10) | M |
| 3 | Lock descriptor inherited by the background session | descriptor closed explicitly for every worker call (`9>&-`) | no locks | lock held for milliseconds, ownership in a lease | yes | stop holding a lock across a child's life: record "starting" in the state file, release, confirm on the next look | M |
| 4 | Global and per-repository limit, atomic | counted from the session list under the lock | atomic by actor | atomic by event loop | yes, same property | keep; count from one state file reconciled with the session list | with 2 |
| 5 | Shared configuration modified by a change (dispatcher, registry, role in one candidate) | review and gate | hot reload, last good kept | versioned settings and migrations | little | none now; validate the registries on load and keep the last good only if a daemon ever exists | - |
| 6 | Trustworthy idle state | status `idle` plus last state change, else first time seen idle | event stream; "needs input" distinct | conjunction of facts, re-check at stop | yes, strongly | idle = session idle **and** no work package of that repository in Implementation **and** not waiting for an answer; re-check under the lock (done) | S |
| 7 | A worker interfering with other workers' directories | one account for all workers; probes for the lead's files only | none | container per conversation | **neither** fits without containers | accept at our scale; one account per repository is the next step only if a real incident occurs | L |
| 8 | Workspace ownership and permission inheritance (setgid, sticky, umask) | explicit modes in role and launcher; two gate failures came from here | none | host uid, 0700, ACL advice | **neither** | test under the gate's umask and a setgid parent as a standing rule (now in #643's tests); compare permission bits, not strings | S |
| 9 | Cleanup of legacy and active workspaces | `lead-cleanup.sh` prints, `remove` refuses busy sessions; 108 stale worktree registrations remain | terminal issues only; root never scanned | owner label sweep, budget and retention, no global prune | yes | remove per entry, never a global prune while a session is live; reconcile the old registrations once | S |
| 10 | Duplicate session on resume | every resume after a stop is a new local session and a new Remote Control entry | never resumes | refuses to fork when load fails | yes | test resume without `--model`/`--effort` (Claude Code says it then continues the same session); refuse instead of starting fresh when the conversation cannot be resumed | S |
| 11 | Telling an idle worker about a new assignment | fixed one-line notice: lead's message when live, `send --notify` when not | continuation turn, same issue only | message saved first, run when a slot frees | yes | keep; treat "notice delivered" and "work package claimed" as two facts, and re-notify only on the second missing after a delay with backoff | S |
| 12 | Recovery after a process failure | a row without a process is "no live session"; conversation resumable; crashed row not exercised live | retry with backoff, state rebuilt from tracker | lease takeover, RUNNING becomes ERROR, no auto re-run | yes | record process id and start time at launch; a dead owner with a work package in Implementation is reported on the work package, not silently restarted | S |
| 13 | Failed gate and repeated review cycles | lead posts the failure, status back to Implementation, one-line notice; three cycles in #643 | prompt-level rework states; the agent loops on checks | none found | **neither** has an independent gate | keep; let the worker run the gate's conditions before requesting review (umask, clean checkout), count cycles on the work package and raise a decision after three | S |

## 8. Components worth reusing directly

None as running software. As code, only ideas are small enough to re-express: the lease record (about 340 lines of
MIT-licensed Python, of which we need the dead-owner test: process id plus `/proc` start time) and the retry
formula. Re-implementing from the description avoids any licence obligation; copying would be permitted by MIT and
Apache-2.0 with attribution, and is not needed.

## 9. Patterns worth adopting

1. **One authority for lifecycle decisions.** Both projects have exactly one place that checks limits, claims and
   starts. We have two lock holders (launcher and dispatcher) and four sources of state.
2. **Ownership in data, lock held briefly.** Removes descriptor inheritance as a class of defect.
3. **Re-validate against the tracker immediately before acting** (start, notice, stop).
4. **Idle as a conjunction of explicit facts**, with "waiting for a person" a state of its own that is neither
   reaped as idle nor retried.
5. **Refuse instead of fork on resume.**
6. **Separate lanes for continuation and failure**, with bounded exponential backoff for the second.
7. **Per-entry cleanup**, never global pruning beside live work.
8. **Explicit marking of interrupted work** after a crash, visible to the person, no silent re-run.

## 10. Approaches to avoid deliberately

- **Issue-scoped workers** (Symphony): contradicts repository memory and conversation continuity; nothing found
  argues for reconsidering it at four workers.
- **Scheduler state only in memory** with re-dispatch after restart: acceptable for stateless per-issue runs, not
  for persistent conversations.
- **Driving Claude Code through ACP today**: loses the Remote Control conversation and, as OpenHands does it, the
  permission checks.
- **Auto-approval as the default posture** (Symphony's sample workflow, OpenHands' ACP path).
- **Landing by the agent's own loop on checks** in place of an independent gate.
- **A database, an event bus or a web control plane** for four workers on one host.
- **Unbounded retries** (Symphony has no maximum).

## 11. Build versus reuse

| Question | Assessment |
|---|---|
| Is Bash still appropriate? | For the privilege crossing, clone preparation, bundles and probes: yes. For limits, uniqueness, idle, reap, resume and notice: no. The evidence is #643 itself (section 1, item 4). |
| Would a small Python component simplify? | Yes **\[I\]**: the dispatcher already is Python with a session reader and a lock; the launcher's state logic duplicates part of it in a language without data structures. Expected result: the Bash launcher back near its former size, one tested module of a few hundred lines. To be confirmed by experiment 3. |
| One service owning scheduling, reconciliation and lifecycle? | One **module** and one lock, yes. A long-running daemon, not yet: a timer-driven run that reconciles from the session list and OpenProject is restart-safe by construction and needs no supervision. |
| Persistent event-driven architecture? | No. Both references poll their tracker; OpenProject webhooks would add an exposed endpoint and a queue to save seconds. |
| Durable state: files, SQLite or PostgreSQL? | One JSON state file with atomic replace under the one lock. OpenHands does the same for conversations and uses SQLite only for automation history. PostgreSQL would make the orchestrator depend on a service it may have to repair. |
| systemd in place of tmux for the Remote Control servers? | Plausible and simpler to recover (`Restart=on-failure`), but unverified: whether `claude remote-control` runs without a terminal and how `--continue` behaves under restart must be tested (experiment 2). Today nothing restarts the lead if it or tmux dies. |
| Can Git workspace management be simpler? | Yes: one clone per repository is already the stable unit; the old task-named clones and the 108 registrations are legacy to reconcile once. Bundles as the only path from worker to lead stay; they are the isolation boundary. |
| Can open-source components replace parts? | Not at this revision. Worth watching: ACP v2's idle state, and `claude-agent-acp` if Remote Control visibility ever becomes available on that path. |

## 12. Licensing and maintenance

- Symphony: Apache-2.0, preview quality, its README recommends writing one's own implementation from the
  specification; one visible commit (2026-09-15) in the shallow clone, so its cadence is unknown.
- OpenHands: Canvas, SDK and automation MIT; the multi-user server and sandbox pool commercial. Very active
  (releases every few days), with a published deprecation policy, but the public repositories were reorganized
  twice in 2026, which is a cost for anyone depending on them.
- ACP: Apache-2.0, governed outside one vendor, wire version 1 stable, version 2 in preview.
- For us: no dependency is proposed, so there is no licence or upgrade obligation.

## 13. Prioritized recommendations for the homelab (for review; nothing started)

| Priority | Recommendation | Why | Cost | Risk |
|---|---|---|---|---|
| 1 | Freeze new lifecycle features in `agent-worker.sh` | every addition there has cost a review round | none | none |
| 2 | Experiment 1: resume without model and effort flags | may remove duplicate conversations on resume, the one visible defect left for the operator | S | none |
| 3 | Idle as a conjunction (session idle, no work package in Implementation, not waiting for an answer) | a worker waiting for the gate or a decision is not idle work; today only the grace period protects it | S | low |
| 4 | Move limit, uniqueness, idle, reap, resume and notice into one Python module with one lock and one state file, used by the lead's commands and the dispatcher; Bash keeps the privilege crossing | sections 9 and 11 | M | medium: touches a security-relevant path, needs a high-effort review and the gate |
| 5 | Ownership record with process id and start time; dead owner with open work reported on the work package | crash recovery that is visible, not guessed | S, with 4 | low |
| 6 | Experiment 2: systemd-supervised Remote Control server | automatic recovery of the lead, no tmux dependency | S | low on a disposable name |
| 7 | Workers run the gate's conditions before requesting review; cycle count with a decision after three | two of three gate runs in #643 failed on environment differences | S | none |
| 8 | Reconcile the 108 old worktree registrations and the task-named clones once, per entry | removes the legacy the cleanup script must keep understanding | S | needs the operator's word for deletion |
| later | Enable the dispatcher and the timers | only after 3 to 5; activation is the operator's (#644) | | |

Not recommended: any daemon, database, event bus, container runtime for workers, ACP adoption, or a second
orchestration product.

## 14. Lessons for a future dedicated orchestration platform

The standalone handoff is attached to work package #646 as a comment, so that it can be passed on as it is; it is
not part of this repository's architecture. In one paragraph: ACP is the only vendor-neutral session protocol and
covers one client and one agent, nothing above; OpenHands' Agent Server shows the layer above (conversation
identity, lease, event log, run slots, workspaces) and Symphony's specification shows the layer above that
(tracker-driven dispatch, reconciliation, retry, repository-owned policy).

## 15. Minimal experiments proposed

1. **Resume without flags.** Stop an idle disposable worker, resume it with no `--model`/`--effort`; observe the
   local session id and the number of Remote Control entries. Half an hour, no change to main.
2. **Remote Control under systemd.** A user unit running `claude remote-control` with `Restart=on-failure` for a
   disposable name in a scratch directory; kill the process, observe the restart and the conversation. Decides
   recommendation 6.
3. **Lifecycle module spike.** Port `start`, the two limits and `reap` to Python behind the existing test cases in a
   worker's clone; compare lines and the number of permission-sensitive branches. Decides recommendation 4.
4. **Idle facts.** For one day, log what the session list says beside what OpenProject says for each worker; count
   disagreements. Decides how much of recommendation 3 is needed.
5. **Crashed session row.** Kill a disposable worker's process and record what `claude agents --json` shows; the
   one lifecycle case #643 could not exercise.

## Open questions

- How the OpenHands Automation Server deduplicates and retries (source not examined).
- Whether `claude remote-control` runs without a terminal (experiment 2).
- Whether ACP v2's idle state reaches `claude-agent-acp`, and whether Remote Control can coexist with it.
