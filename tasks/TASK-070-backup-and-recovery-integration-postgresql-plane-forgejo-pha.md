---
id: TASK-070
title: 'Backup and recovery integration: PostgreSQL, Plane, Forgejo, Phase, Authentik, Vaultwarden, NetBox, state'
summary: Native, application-consistent backups of the critical services into Garage or PBS, each with a verified restore, an independent recovery path for keys, and the shared failure domain documented.
type: task
status: in-progress
priority: high
milestone: M023
created: 2026-12-04
updated: 2026-12-07
tags:
- program
depends_on:
- TASK-066
- TASK-068
related:
- ARCH-dokulab-program
- ADR-021
- ADR-012
related_decisions: []
related_implementations: []
related_tests: []
tests_justification: ''
verification_commands: []
evidence:
- '2026-12-05 first part delivered by the worker (branch worktree-task-070-backups, head 755df1fe4, five commits; report .local/reviews/report-070-backups.md, not in Git): the coverage matrix docs/architecture/backup-and-recovery.md with tests/backup-coverage.py; pgBackRest 2.60.1 backups of the shared PostgreSQL into the Garage bucket doku-pg-backup (role pgbackrest, the WAL-archiving switch in the Patroni settings, a separate approval-gated restart target, bucket quotas in garage-buckets.py, six metric alerts and one log alert, a restore drill into a disposable VM with the read-only key, the guide docs/guides/postgresql-backups.md with a 14-step live checklist); design notes and seven proposed follow-ups. Nothing was run against infrastructure. Not merged: review by review-070 (opus, high: credentials and recovery) running.'
- 'Open for the operator from that delivery: the restart of the shared PostgreSQL that turns WAL archiving on (every application loses its connections for a few seconds); the recovery bundle has no copy outside the homelab yet, so the key-recovery run cannot prove an independent path (blocker of the third acceptance criterion); the members'' Garage key can delete backups (Garage has no object lock).'
- '2026-12-05: review round 1: no blocker, merge after six majors; all nineteen findings fixed (20 commits, head 8a2724249). Round 2: merge after two majors (dropped-WAL detection misses a Garage outage: detect on the member plus a queue warning; the primary goes through a controlled switchover, never an in-place restart by default) and five smaller items; worker on them. The operator approved the controlled maintenance on 2026-12-05 (no simultaneous restart, no major upgrade); not started'
- '2026-12-05 review round 3 (opus, high) on 773ae9ae8: the seven round-2 items fixed; two new majors (a false dropped-WAL alert when the repository is unreadable although no push failed; the restart play reading the cluster view before Patroni publishes a restarted member as streaming), two minors, nits: with the worker (.local/reviews/070-backups-r3-findings.md).'
- '2026-12-05 review round 4 (opus, high) on c19f072b8: merge; the ten round-3 items fixed (a drop by the unreadable-repository sign needs a push failure since the last run; every wait of the rolling restart polls the cluster view until the member streams within the lag bound; the worker''s departure accepted: a refused switchover stops at once). Five follow-ups with the worker to land with the merge (.local/reviews/070-backups-r4-findings.md).'
- '2026-12-07 live, guide steps 1 to 6 (operator''s approval of the PostgreSQL maintenance: 2026-12-05; logs in .local/reviews/rollout-070/): offline checks pass; sizing: about 0.5 GiB of databases per member, WAL of the order of megabytes per day (peak far under 32 GiB, quota unchanged); Garage: bucket doku-pg-backup, keys doku-pg-backup (read, write) and doku-pg-backup-read (read), quota 40 GiB, "Garage matches services/garage/buckets.yaml"; the passphrase generated into /postgresql (never printed); recovery bundle exported with /postgresql (22 keys) to the operator''s age recipient (the copy outside the homelab is still the operator''s); apt simulation on pg-01: only "Inst pgbackrest (2.60.1-1.pgdg13+1 …)"; check mode then the run: failed=0 on pg-01..03, "Create or check the stanza" changed on the primary (pg-03) only; info on each member: stanza doku-pg, "status: error (no valid backups)", cipher aes-256-cbc, as expected before the first backup; the agents'' textfile block was already in place (check mode: 0 changes) and the three members report pgbackrest_info_success 1. Cluster before step 7: leader pg-03, timeline 12, both standbys streaming at lag 0.'
- '2026-12-07 defect found live and corrected: the ten backup alerts selected job="node", but the agent''s series carry job="integrations/unix" (read in VictoriaMetrics): no backup alert could have fired. The rules now select by name, as the other host alerts; tests/postgresql-backup.py asserts it. The check-mode run ends with two ignored "Could not find the requested service" lines for the two timers (units not yet installed in check mode): expected.'
- '2026-12-07 live, guide steps 7 to 12 and 14 (logs .local/reviews/rollout-070/07 to 14a). Step 7: archive_mode, archive_command and the timeout applied through Patroni (three keys, three members pending restart). Step 9, 10:22:52 to 10:23:35Z: the two standbys restarted one after the other, switchover pg-03 to pg-01, the former leader restarted; timeline 12 to 13, lag 0 on both standbys, archive_mode on on the three, first WAL pushes ok, failed_count 0; never two members down together; every routed application answered afterwards, no probe failing, the secret store reads. Step 10: archiving checked end to end (pgbackrest check), the daily timer scheduled. Step 11: first full backup 20261207-102431F in 164 s (databases 491.1 MB, repository 69.1 MB), status ok, marker 1, the JSON fields as the guide''s table. Step 12 on a disposable VM (lab-disp-01, pve-lab): restore drill passed on the full backup (marker 1, 18 databases read, 335 s); a diff backup at 10:42Z (marker 2, 25 s); point-in-time restore to 10:44:31Z passed on the diff (marker 2, 18 databases read, 324 s). Step 14: an induced failure on pg-01 at 11:08Z (''backup FAILED: unknown backup type''); the log alert PostgreSQLBackupFailed fired at 11:08:33Z, Alertmanager held it active for the receiver discord (its counters: 0 failed notifications; the message in Discord itself was not read from the workstation), resolved by 11:40Z. Open: step 13 (a drill that takes the repository key from the recovery bundle: the operator''s, with the bundle''s copy outside the homelab), so the task stays in progress.'
- '2026-12-07 two defects found by the first live drill and corrected (on main since 96fb9fda, tests/postgresql-backup.py): the drill playbook acted as postgres on a guest without the acl package (Ansible''s become to an unprivileged user needs setfacl) and failed in 30 s; and its always block began with a task that failed the same way, so the removal of the repository key and passphrase from the guest was skipped (removed by hand at once, the guest checked). The playbook installs acl first, and a stop that cannot run no longer skips the removal. Not yet proven on a fresh guest. Known and open: postgresql-configure in check mode fails at ''Name what the cluster-wide write lacks'' (the reads it depends on are skipped in check mode); the real run is correct.'
- '2026-12-07 11:13Z, unplanned: the Proxmox node pve-core stopped answering (cause not known from the network; no error in its last journal lines) with pg-01, then the primary, on it. Patroni promoted pg-03 (timeline 13 to 14), pg-02 streams with lag 0, the virtual address is on pg-03; OpenProject, Plane and the secret store answered afterwards without any action. The restore drill run at 11:46Z on a fresh disposable VM failed in 13 s: it asked the first member alone for the primary, and that member was the one that was down. Corrected on the candidate (every member is asked, one that does not answer is passed over, the play no longer ends at it; asserted before any restore; tests/postgresql-backup.py; tried against a stand-in with one unreachable member). The fresh-guest proof of the playbook and of this correction is still open; while pg-01 is down the cluster has one standby.'
- '2026-12-07 review of the backup and restore tooling for assumptions about one member (operator''s request; in-process reviewer, opus high; findings kept by the lead): the corrected drill is member-independent; 1 major elsewhere (a scheduled backup run on a member whose Patroni API does not answer yet, as right after boot, logs a failed backup and raises PostgreSQLBackupFailed although the primary took the backup), 5 minor (the drill exits non-zero after passing when a member answers SSH with Patroni stopped; the backup-now, expire, size and info targets exit 4 with one member unreachable; configure-postgresql-backup cannot run with a member down; the role takes the first leader name in inventory order; no alert when no member reports WAL archiving), 3 nits. In work on the worker''s branch task/task-070-member-independence'
- '2026-12-07 15:02-15:08Z fresh-VM restore drill from main 45aae7f7 (make postgresql-restore-drill into lab-disp-01, all three members up, primary pg-03, which is not the first inventory member: the case that failed in the morning): every member answered the primary lookup and named pg-03; backup 20261207-102431F_20261207-104153D (diff) restored from Garage with the read-only key into a newly installed PostgreSQL 18 on the disposable VM, recovery ended, marker row 2:42d226c8... read back equal to the primary''s, 18 databases read to the end, restored data, key and passphrase removed and the clean-up confirmed; exit 0 in 5 min 53 s (log in the lead''s scratchpad, summary here). Not done in this run: a restore to a chosen point in time (POSTGRESQL_RESTORE_TARGET), the key-recovery run from the recovery bundle, and the operator''s external copy of the bundle (not confirmed)'
- '2026-12-07 member independence (branch task/task-070-member-independence, 13 commits, head 148d6cdd): independent review in three rounds, verdict merge. Round 1: no blocker or major, nine findings fixed (explicit targets fail on ''not the primary'' and on a non-zero exit; the primary rule counts only status-200 answers and one leader per answer; tests a to f; guide). Round 2: one finding, confirmed by the lead on the live leader (read-only): a finished unit shows an empty InvocationID, so a run''s lines could not be found by an ID read after the start and backup-now would have exited 0 on ''not the primary''; fixed: journal position taken before the start, the unit''s lines after it, success only on the script''s own success line. Round 3: closed. Checked live read-only on pg-03 (systemd 257): ''journalctl -q -n 0 --show-cursor'' prints a cursor. Accepted, not fixed: two operators starting the same type within seconds of a switchover (the second can read the first''s success line). Worker''s test runs: tests/postgresql-backup.py three times pass (332, 266, 269 s on a loaded machine). Not done live yet: make postgresql-backup-configure and one diff backup through the new target (after the merge; pg-01 is down with its host)'
- '2026-12-07 17:27-17:31Z, with pg-01 really down (its Proxmox host; cluster on pg-02 and pg-03, leader pg-03): postgresql-backup-configure with --limit pg-02,pg-03 (check first: the run script and its defaults file change on both; applied: changed=2 each, exit 0); make postgresql-backup-now with type diff from main f73eddd7: the primary named by the members that answered, ''pgbackrest-run: backup succeeded (type diff, marker 35, 158 s)'', last line ''Could not reach pg-01: passed over; the other members answered.'', exit 0. First live run of the member-independent target. Open: postgresql-backup-configure once without --limit when pg-01 is back; the fresh-VM restore drill from main (the acceptance criterion) is still to run'
program:
  repo: homelab-iac
  stage: review
  agent: worker session task-070-backups (claude-opus-5-5, medium); reviewer review-070 (opus, high)
  workspace: /srv/agent-work/task-070-backups
  branch: worktree-task-070-backups
  pr: ''
  ci: none
  artifacts: []
  blockers:
  - 'Operator: a copy of the recovery bundle and of the age identity outside the homelab, before independent key recovery can be claimed.'
  authorization: granted 2026-12-04 for backups and restores into disposable targets; no broadening of PostgreSQL access
  workstream: Security and Recovery
---

# Backup and recovery integration: PostgreSQL, Plane, Forgejo, Phase, Authentik, Vaultwarden, NetBox, state

## Goal

Every critical service can be restored, and that has been shown.

## Context

- Program roadmap and conventions: [DokuLab engineering program](../docs/architecture/dokulab-program.md);
  authorization: [ADR-021](../docs/decisions/ADR-021-autonomous-engineering-program-standing-authorization-approv.md).
- Discovery 2026-12-04 (read-only): TrueNAS 25.10.7 (Intel N100, 15.4 GiB, VMs supported, 11.7 GB free for VMs), API over
  WebSocket JSON-RPC (`services/observability/truenas-exporter.py`, key in `/truenas`). Destination: the existing, empty
  pool `backup-pool` on a 1 TB USB Seagate Backup Plus Slim (899 GiB available), confirmed by the operator; a temporary
  single-disk location until a real backup disk is added, explicitly not resilient. SSD pool `apps-pool` (133 GiB free)
  holds an empty leftover `apps-pool/pbs_os`. The Garage app is in the TrueNAS community catalog (app 1.3.0, Garage
  v2.6.0). Proxmox: 30 guests, 1.5 TiB provisioned (788 GiB of it four stopped Windows VMs), no shared storage yet.
- Wiki (requirement from TASK-088, [guide](../docs/guides/wiki.md#backup-and-recovery)): the database `wiki` on the shared
  PostgreSQL holds the wiki's settings, accounts, menus and page history and is covered by the PostgreSQL backup;
  configuration is Git plus Phase `/wiki`; no volume and no uploaded assets. The pages are generated from Git, and
  nothing needs the wiki to be recovered.
- Allocation on `backup-pool`: PBS datastore zvol 500 GiB (fully reserved); installation media dataset quota 100 GiB;
  Garage data quota 120 GiB and metadata quota 10 GiB; about 170 GiB (19 %) kept free. PBS system disk: a 32 GiB zvol on
  `apps-pool`. Retention: keep-last 3, daily 7, weekly 4, monthly 3.

## Acceptance criteria

- [ ] PostgreSQL native backups through the existing authorized path (no new root SSH, no broader access) into Garage, with a verified restore into a disposable instance
- [ ] Plane database and attachments, Forgejo repositories, database and packages, Phase, Authentik, Vaultwarden, NetBox and OpenTofu state: a backup and a restore each, or a recorded blocker
- [ ] encryption keys and bootstrap credentials have a recovery path independent of PBS and Garage
- [ ] documented: PBS and Garage share one disk, so this is not 3-2-1; the data that needs another copy is listed

## Verification

Commands that prove the criteria (also listed in `verification_commands`):

```
```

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
