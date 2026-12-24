---
title: 'Pre-merge validation of integration and recovery scripts against realistic environments (lesson of #819)'
description: 'Why #819 took eleven live runs, what each pre-merge validation option would have caught and what it costs the four boundaries; recommends a read-only survey and fixture first'
published: true
tags:
- investigation
- current
- merge-gate
- recovery
- forgejo
- truenas
- disposable-vm
- security
editor: markdown
date: '2026-12-24T00:00:00.000Z'
dateCreated: '2026-12-24T00:00:00.000Z'
---

# Pre-merge validation of integration and recovery scripts against realistic environments (lesson of #819)

> **ID:** INV-pre-merge-validation-of-integration-and-recovery-scripts-aga · **Type:** investigation · **Status:** current · **Updated:** 2026-12-24 · **Source:** Homelab/homelab-iac · commit [82dc5c87e25e](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/82dc5c87e25e988f1b9e1ccea72c059b2e89d67c/docs/investigations/pre-merge-validation-of-integration-and-recovery-scripts-aga.md) · `docs/investigations/pre-merge-validation-of-integration-and-recovery-scripts-aga.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/investigations/pre-merge-validation-of-integration-and-recovery-scripts-aga.md)
>
> **Related:** [Forgejo backup](/docs/guides/forgejo-backup) · [Disposable VM](/docs/guides/disposable-vm) · [Engineering orchestration](/docs/guides/engineering-orchestration) · [Project agent contract](/docs/guides/agent-worker-rules) · [ADR-021: autonomous engineering program, standing authorization and repository organizations](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv) · [ADR-008: Workstation bootstrap, validation-only CI](/docs/decisions/adr-008-workstation-bootstrap-ct301-validation-only) · [Remote validation capacity for merge candidates and its trust model](/docs/investigations/remote-validation-capacity-for-merge-candidates-and-its-trus)

## Question

The operator, 2026-12-24 (work package 984): how can candidate integration and recovery scripts be validated safely
against isolated, disposable environments before their definitive merge, while preserving **privilege separation**,
**independent review**, **secret isolation** and the **final merge gate**? The case is #819, the Forgejo restore
exercise ([Forgejo backup](/docs/guides/forgejo-backup#restore-exercise)): twelve rounds and eleven live runs in one
day. Each round went: the agent writes and tests offline, the lead reads, the gate runs (about six minutes), main
moves, the lead runs the exercise from main with the NAS credential, it fails, the facts are written back.

This page compares options and recommends one. It changes nothing: no credential, account, runner or gate change.

## Method

Read, not run:

- the Git history of `scripts/forgejo-restore.py` and `ansible/playbooks/restore-exercise-forgejo.yml` on main
  `86286728` (the #819 commits, their messages and times);
- the exercise as documented ([Forgejo backup](/docs/guides/forgejo-backup#restore-exercise)), which names the run
  that found several of the facts;
- the [disposable VM guide](/docs/guides/disposable-vm) (lifecycle, conventions and isolation, #816);
- the [orchestration guide](/docs/guides/engineering-orchestration#integrating-a-change) (the gate's steps unit as
  `claude-gate`, its network limit), the [project agent contract](/docs/guides/agent-worker-rules), ADR-021 and ADR-008;
- the [remote validation investigation](/docs/investigations/remote-validation-capacity-for-merge-candidates-and-its-trus) (how candidate
  code already runs without credentials);
- TrueNAS 25.10.7's middleware source, `plugins/pool_/dataset.py` (public), for how API roles are attached.

Nothing live was read. Run numbers are the guide's where it names them, otherwise the commits' order.

## Findings

### 1. The eleven runs, and where each failing fact lives

Ten fix commits between the first and the last live run, about seven and a half hours apart (commit times). Every stop
was a fact the offline tests could not know. The fact sits in one of five places:

- **NAS layout**: readable by a query or a stat, with no write;
- **ZFS/NFS behaviour**: the same on any ZFS host or NFS server;
- **runtime**: the VM, the container image, Forgejo;
- **TrueNAS-specific behaviour**: the middleware, the catalog app;
- **diagnosis**: the run failed without saying why.

| Run | Commit | The assumption that broke | Where the fact lives |
|---|---|---|---|
| 1 | `80f2a1b04` | every host path of the app is a copy; but the catalog app mounts a Docker volume at `/tmp/gitea`, `/tmp/forgejo` | NAS layout (the app's mount list) |
| 2 | `f7874d7c5` | the clones' roots carry the files' owner; they are root's, the files below are uid 568's | NAS layout (owners, modes of the first levels) |
| 3 | `2090ec758` | a clone keeps its origin's ACL type; it inherits from its new parent | ZFS behaviour, plus the replicas' properties (NAS layout) |
| 4 | `1a447807b` | a command run as the owner can return to the connecting account's home | runtime (the VM) |
| 5 | `7ad1c7d01` | the container runtime reads the nested mount as the owner; it reads it as root, squashed | NFS behaviour, plus TrueNAS's `maproot` mapping (TrueNAS-specific) |
| 6 | `7e77c8b11` | a Forgejo that does not start shows why | diagnosis |
| 7 | `e4125e60a` | the run user's name does not matter; with SSH off Forgejo checks it, uid 568 has no passwd entry | runtime (image, Forgejo), plus the restored `app.ini` (NAS layout) |
| 8 | `2b1b3c0ce` | the doctor's failure names its check | diagnosis |
| 9 | `3fa889a41` | the replica carries the live ACL type; inherited properties are not sent | ZFS behaviour, plus the live properties' sources (NAS layout) |
| 10–11 | `3fa889a41`, `b7056df7d` | the doctor's checks all apply; `authorized_keys` does not with the built-in SSH server | runtime (Forgejo doctor), plus the restored `app.ini` |

Two later live facts surfaced only through #982, after the exercise: the default dataset query answers `aclinherit`
null, and the middleware adds `aclinherit` to an ACL type update. Both are TrueNAS-specific.

### 2. TrueNAS API roles are per method family, not per object

The middleware attaches roles to methods: `role_prefix = 'DATASET'` with `role_separate_delete = True` (so
`DATASET_WRITE` and `DATASET_DELETE` are distinct), `roles=['SNAPSHOT_WRITE']` on the clone method,
`roles=['DATASET_WRITE']` on promote (`plugins/pool_/dataset.py`, 25.10.7). No argument narrows a role to a dataset or
a path.

The exercise calls `pool.snapshot.clone`, `pool.dataset.create`/`delete`, `sharing.nfs.create`/`delete`,
`filesystem.setperm`, `app.query`, `user.query`, `filesystem.stat` and the queries. A key that may do that under
`backup-pool/forgejo-restore` may delete any dataset and export any path to any host. A credential "scoped to the
restore parent" therefore does not exist in TrueNAS itself (inferred from the role model; not tested on a NAS).

### 3. What already exists

- **Candidate code runs without credentials today:** the gate's steps unit runs it as `claude-gate`, in a systemd
  sandbox, before main moves. Its network reach is limited, but one address is allowed, and through it every port of the
  edge pair is reachable, as a LAN client (the orchestration guide).
- **Disposable VMs:**
  - four slots on `pve-lab`, leases in NetBox, created and removed only by the lead (`make disposable-vm-up|down`,
    with Proxmox and NetBox credentials);
  - on the production LAN, with no separate network (the guide's "Isolation" names it a gap).
- **Workers** hold one credential, the OpenProject token. By rule they contact no homelab service. They have no SSH
  key to any guest.
- **The exercise's playbook runs on the lead's workstation as the lead.** Ansible evaluates lookups, filters, vars
  plugins and `delegate_to: localhost` tasks on the controller. So a candidate playbook is candidate code in the
  credentialed session even when its targets are a disposable VM: the VM alone does not isolate it.

## Options

The four to preserve: privilege separation (P), independent review (R), secret isolation (S), the final gate (G).

### Option 1: a recorded-layout fixture

**What it is.** The lead captures, once per task, the read-only facts a script depends on. For the exercise:

- the app's container mount list (types and destinations);
- the properties and their sources of the live datasets, the replicas and the restore parent;
- owners as uids and modes of the roots and the first level;
- the roots' ACL type and whether entries exist;
- the non-secret `app.ini` settings that steer behaviour (`RUN_USER`, `START_SSH_SERVER`, `DISABLE_SSH`).

The agent's tests replay it through the existing fake session.

**Would have caught** runs 1, 2 and 9, and the layout half of 3, 5, 7 and 10–11 (if the tests model ZFS's clone
inheritance and replication). Not 4, 6 or 8.

**Cost.**
- A capture command that prints only allow-listed fields (no repository or user names: the repositories' first level
  is owner directories, so it is counted, not listed), read by the lead before use.
- Staleness: the capture date goes into the fixture, and the exercise prints a note when the live layout differs from
  it.

**Preserves** P, R, S and G: read-only queries, run by the lead from main's code with the credential it already holds.
The fixture is data the reviewer reads.

**Changes.**
- Worker rules: none. The fixture arrives with the base like any file.
- Gate: none. The tests are offline.
- VM lifecycle: none.

**Decision needed:** whether sanitized layout facts of the NAS may be public. The repository is public, and dataset
names already are. The alternative is a fixture kept outside Git: then the gate cannot replay it, only the worker's
clone can.

### Option 2: a rehearsal environment on a disposable VM

**What it is.** A disposable VM with ZFS, an NFS export with root squashing, the uid 568 account, and the same Forgejo
images with synthetic data. The script's TrueNAS calls are answered by a fake middleware that performs real `zfs` and
`exportfs` operations. No production credential is on the VM.

**Would have caught** runs 3, 4, 5 (the NFS half), 6, 7, 8, 9 and 10–11. With option 1's layout it would also catch
1 and 2.

**Cannot reproduce** the TrueNAS-specific behaviour:
- the middleware's own additions (`aclinherit`) and answer shapes (`aclinherit` null);
- `maproot` resolved through TrueNAS's account database;
- the catalog app's layout;
- the NAS's account set.

**Cost.**
- The largest of the options: a NAS stand-in role and a fake middleware server (the tests' fake session turned into a
  network service over real ZFS). The stand-in has to be kept faithful.
- On `pve-lab`, a medium slot for the duration of a task.

**Preserves.**
- S, if no credential ever reaches the VM.
- G, unchanged.
- R holds only if the code driving the VM runs outside the lead's session: the playbook point in finding 3. Who
  drives it:
  - **the worker:** needs an SSH key of `claude-worker` to the leased VM, a new identity on a guest on the production
    LAN. The worker rules would have to grant reach to one leased address.
  - **a credential-free trial account** (like `claude-gate`, with only that VM's key): keeps the worker rules as they
    are.
  - **the lead:** only after review, because the playbook runs locally.
- P: the lifecycle stays the lead's (`up`/`down`; owner string `<who>-<wp>-rehearsal`, a short TTL).

**Decisions needed:** the trial identity (worker or a new account; a new identity under ADR-021), and a separate
network for disposable VMs before an agent drives root on one (the disposable guide's open gap).

### Option 3: a lead-run trial before the merge, with the real credential

**What it is.** The lead runs the candidate's script from a worktree against the real system before main moves.

**Unreviewed, not acceptable.** The candidate is Python and a playbook, run in the session that holds the NAS key and
the Forgejo token. It can do whatever the key can (finding 2), and the playbook runs on the lead's workstation
(finding 3). "Against the read-only side" does not hold either: `prepare` creates clones and shares.

**Acceptable in one form:** after the independent review and a gate pass, from the gate's own integration worktree,
before main moves. That is exactly the code main would hold a minute later, so the risk is the merge's. P, R, S and G
are unchanged.

**Gains and limits.**
- Gains: a failed trial puts no commit on main, and the next round starts from the same candidate.
- Does not save rounds, reviews or gate runs. The loop's time went into discovering the facts one run at a time, and
  this option discovers them just as slowly.

**Changes.**
- Gate: a pause between pass and merge in `lead-integrate.sh` for these scripts, or the trial run from the kept
  integration worktree. Lead-side only.
- Worker rules and VM lifecycle: none.

**Decision needed:** the operator's agreement that a credentialed exercise may run from a reviewed, gated candidate
rather than from main. ADR-021 authorizes routine operations, but says nothing of running them from code main does not
yet hold.

A read-only variant, a candidate *survey* run with a read-only key, would need a new key. Whether TrueNAS's read-only
role exposes secrets through the API was not checked.

### Option 4: a trial runner with a scoped credential

**What it is.** The candidate runs as an unprivileged account on a disposable VM, with a NAS credential that can act
only on the restore parent and its shares.

**Not available as asked.** TrueNAS's roles are per method family (finding 2), so the scope would have to come from a
**broker**:
- a small service run from main's code in the lead's session, holding the key;
- it refuses every call whose method and arguments fall outside an allow-list: datasets under
  `backup-pool/forgejo-restore`, shares of those paths to the lease's address only, reads of the named live objects;
- the candidate talks to it from the trial account, without ever seeing the key.

**Would catch** everything a live run catches, before the merge, with unreviewed code.

**Cost.** A new component on the credential path, its own review, tests and threat model, plus the trial account. It
also needs `app.query` on the live app, which the broker would allow by name.

**Preserves** S and P by construction if the broker is right. R moves to the broker, reviewed once. G is unchanged.

**Changes.**
- Worker rules: none (the trial account is not the worker).
- Gate: none.
- VM lifecycle: the lease is bound to the broker's allowed host.

**Decisions needed:** the broker (a new privileged component), the trial account, and the separate network.

### Option 5: a read-only survey before the first round

**What it is.** The script gets a `survey` subcommand on main: it performs every read `prepare` and the playbook
depend on and prints the result, allow-listed as in option 1, with each refusal `prepare` would raise. The lead runs it
from main when the work package is assigned, before the first review round, and its output becomes option 1's fixture.

**Would have caught** run 1 (`prepare`'s mount refusal already lives in the reads), 2 (if the survey stats the
replicas' first level), 9, and the layout half of 3, 5, 7 and 10–11.

**Cost.** One subcommand per script, reviewed and merged once. One lead step per task.

**Preserves** P, R, S and G: it is main's reviewed code, it only reads, and it runs in the lead's session as the
exercise does today.

**Changes.** None to worker rules, the gate or the VM lifecycle. A convention: a script that acts on live layout ships
a survey of what it depends on.

**Decisions needed:** none beyond option 1's question on publishing.

### Option 6: one run reports every independent check

**What it is.** Runs 6 and 8 were spent on diagnosis. An exercise run that keeps going through independent checks
after the first failure, and leaves the throwaway stack on the VM for the lead to read (nothing removes the VM but the
lead's `disposable-vm-down`), turns several sequential rounds into one.

**Limit.** A Forgejo that does not start still blocks the checks after it.

**Cost.** A coding convention for exercise scripts, reviewed per change.

**Preserves** all four. No decision needed.

### Comparison

| | Runs it would have caught | P | R | S | G | Build cost | Operator decisions |
|---|---|---|---|---|---|---|---|
| 1 fixture | 1, 2, 9; part of 3, 5, 7, 10–11 | yes | yes | yes | yes | small | publish sanitized layout facts |
| 2 rehearsal VM | 3–11 (1, 2 with the fixture) | yes | if driven outside the lead's session | yes | yes | large | trial identity; separate network |
| 3 trial before merge | same as today, off main | yes | only after review | yes | yes | small, lead-side | run from a gated candidate |
| 4 broker | all, unreviewed | by the broker | broker reviewed once | by the broker | yes | large, on the credential path | broker, trial account, network |
| 5 survey | 1, 2, 9; part of 3, 5, 7, 10–11 | yes | yes | yes | yes | small | as 1 |
| 6 report all checks | 6, 8 folded into neighbours | yes | yes | yes | yes | small | none |

## Inferences

- The loop's cost was facts arriving one per run, not the gate (about six minutes of each round of about 45). An
  option that brings the facts forward saves rounds. An option that only moves the run before the merge (3) saves
  commits on main, not time.
- Options 5 and 1 together address the NAS-layout half of the stops at almost no cost, and keep every boundary as it
  is. Option 6 folds the diagnosis rounds. Together they would plausibly have left four to six live runs of eleven:
  the runtime and ZFS/NFS-behaviour stops (3, 4, 5, 7, 10–11). That is an estimate from the table, not a measurement.
- The remaining stops need a real runtime: option 2. Its value depends on how often recovery scripts are written.
  #819 is one case.
- A scoped NAS credential is not something TrueNAS offers (finding 2). Asking for one would mean building a broker
  (option 4), which is the most expensive way to the same coverage as option 2 plus option 5.

## Recommendation

1. **Now: options 5, 1 and 6, with no new credential, account, runner or gate change.**
   - A script that acts on live layout gets a read-only `survey` subcommand on main, with allow-listed output.
   - The lead runs it at assignment, reads it, and commits it as the task's test fixture.
   - The script prints a note when the live layout has drifted from the fixture, and exercise scripts report every
     independent check in one run.
2. **Optional, lead-side:** option 3 in its gated form, for credentialed exercise scripts only, if the operator agrees.
   It keeps failed rounds off main; it does not make them fewer.
3. **Only if recovery-script work recurs:** option 2, driven by a credential-free trial account (not the worker), after
   a separate network for disposable VMs exists. Option 4 is not recommended.

**Smallest first step:** one work package, "`forgejo-restore.py survey`".
- Read only, every read `prepare` and the playbook depend on, allow-listed output, the refusals `prepare` would raise.
- A fixture captured by the lead from it.
- The exercise's tests replaying that fixture, and a drift note in `prepare`.
- It needs nothing from the operator if the fixture stays out of Git, and only decision 1 below if it goes in.

### Decisions for the operator

1. May sanitized layout facts of the NAS be committed to the public repository as test fixtures? These are dataset
   names (already public), properties and their sources, owners as uids, modes, ACL types, and the catalog app's mount
   destinations; no repository, user or host names, and no values.
2. (Option 3) May the lead run a credentialed exercise from a candidate that passed the independent review and the
   gate, before main moves?
3. (Option 2, later) A credential-free trial account with SSH access to one leased disposable VM, and a separate
   network for disposable VMs.
4. (Option 4, not recommended) A broker holding the NAS key with a method and argument allow-list.

## Open questions

- Whether TrueNAS's read-only role can read secrets through the API (it would decide whether a candidate survey may
  run with a read-only key). Not read.
- How faithful a fake middleware over real ZFS can stay as TrueNAS changes (option 2's main maintenance cost).
- Whether other scripts than the exercise (the recovery runbooks of PostgreSQL and Garage, the storage apply) would use
  a survey. This page reads only #819.
