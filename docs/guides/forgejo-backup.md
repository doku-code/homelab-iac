---
title: Forgejo backup
description: What of Forgejo is copied to backup-pool and how (three replications, a daily pg_dump), its budget and alerts, the inventory, and make forgejo-restore-exercise
published: true
tags:
- guide
- current
- forgejo
- backup
- truenas
editor: markdown
date: '2026-12-24T00:00:00.000Z'
dateCreated: '2026-12-22T00:00:00.000Z'
---

# Forgejo backup

> **ID:** GUIDE-forgejo-backup · **Type:** guide · **Status:** current · **Updated:** 2026-12-24 · **Source:** Homelab/homelab-iac · commit [3e3c2ece5366](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/3e3c2ece536677202c61836a398b30a414b881b9/docs/guides/forgejo-backup.md) · `docs/guides/forgejo-backup.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/guides/forgejo-backup.md)
>
> **Related:** [Backup and recovery](/docs/architecture/backup-and-recovery) · [Garage](/docs/guides/garage) · [TrueNAS: metrics, alerts, apps and storage as files](/docs/guides/truenas-metrics-alerts-and-apps-as-files) · [TrueNAS 25.10 periodic snapshot and replication tasks](/docs/reference/external/truenas-25-10-periodic-snapshot-and-replication-tasks) · [TASK-073 — Forgejo's database moves from the TrueNAS app's bundled PostgreSQL to the shared cluster](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-073-forgejo-s-database-moves-from-the-truenas-app-s-bundled-post.md) · [TASK-070 — Backup and recovery integration: PostgreSQL, Plane, Forgejo, Phase, Authentik, Vaultwarden, NetBox, state](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-070-backup-and-recovery-integration-postgresql-plane-forgejo-pha.md)

Forgejo is a TrueNAS app. It is the repository's own source of truth, so its copy cannot depend on anything that
Forgejo itself serves. This guide covers what #761 declares, following the operator's decisions on #738 (a complete
backup, `oss-archive` included, no live migration) and #743 (80 GiB on `backup-pool`; 95 since #792).
[Backup and recovery](/docs/architecture/backup-and-recovery) places it among the other services.

**State (2026-12-22): declared, not applied.** Nothing below exists on TrueNAS until the lead has read
`make truenas-storage-plan` and applied the file. The restore exercise has not run.

## What is copied

| Source | Holds | Copy on `backup-pool/backups/forgejo` (quota 95 GiB) | Consistency |
|---|---|---|---|
| `fast-pool/apps/forgejo/data` | the app's data: `app.ini` (its secrets), SSH host keys, LFS objects, attachments and release assets, packages, avatars | replication `forgejo-data-to-backup-pool`, after the hourly and daily snapshot tasks | crash, per dataset |
| `fast-pool/apps/forgejo/postgres` | the bundled PostgreSQL's files | replication `forgejo-postgres-to-backup-pool` | crash (a fallback) |
| `tank/forgejo_repos` | every Git repository, `oss-archive`'s mirrors included | replication `forgejo-repos-to-backup-pool` | crash, per dataset |
| the database, logically | accounts, issues, pull requests, releases and the repository metadata | the daily dump `database-dump/forgejo.dump` (`pg_dump -Fc`), with its own daily snapshot | application-consistent |

- **Replicas.** Each replication follows the source's own snapshot tasks: hourly snapshots are kept 48 hours and
  daily ones (00:30) 14 days. They use the tool's fixed safe options (a local incremental push, a read-only
  destination, never from scratch) and get Garage's guard, a hold on the newest copy
  ([Garage guide](/docs/guides/garage#backup-and-recovery)). The data and repositories are on two pools, so their snapshots
  are not taken at one instant. The restore exercise checks the database against the repositories.
- **Database dump.** `dumps` in `services/truenas/storage.yaml` declares a root cron job on TrueNAS, created and
  corrected by `scripts/truenas-storage.py`. At 00:15 it runs `pg_dump -Fc` inside the app's one running PostgreSQL
  container (`docker exec`, the way `install-theme.py` reaches Forgejo's container). The user and database come from
  the container's environment, so no credential appears on the command line or in Git. The dump goes to
  `forgejo.dump.partial` and replaces `forgejo.dump` only after a successful, non-empty run. A failure keeps the
  previous dump and mails its reason. A busy lock or an unavailable pool ends quietly. `scripts/truenas-storage.py
  dump-command forgejo` prints the exact command. It contains no `%`: cron reads an unescaped `%` as a newline, and
  what TrueNAS writes to the cron file was not read, so the test refuses one. It is 971 characters: TrueNAS refuses a
  cron command over 1024, so the tool writes each name once and refuses a file whose command would be longer (#797,
  [storage as files](/docs/guides/truenas-metrics-alerts-and-apps-as-files#storage-as-files)). A `.partial` left by a crash (power
  loss, a killed job) stays until the next run removes it, and the snapshots taken meanwhile hold it. The dataset
  belongs to root, mode 0700, and has no NFS share: the dump holds password hashes and tokens. Its snapshot at 00:45
  keeps each night's file for 14 days.
- **Why a dump and not `forgejo dump` or Garage.** `forgejo dump` zips the repositories too. That is 48.7 GiB on each
  run (the size of `tank/forgejo_repos`, #738), so the 95 GiB quota would not hold two runs, whereas a replication
  sends only changed blocks. Garage's data is on `fast-pool`, the same NVMe disk as Forgejo's data: a copy there
  survives no disk loss. A copy on `backup-pool`, the other disk, does.
- **Retention by class.** ZFS keeps snapshots per dataset, and every repository class (source, fork, mirror,
  `oss-archive`) is in the one dataset `tank/forgejo_repos`. One retention therefore applies to all classes: 48 hours
  hourly and 14 days daily. Differentiated retention would need the classes in separate datasets, which is a change to
  the live app (#738 excludes live migration).

## Budget and alerts

- **Quota**: 95 GiB on `backup-pool/backups/forgejo` (#792; 80 by #743). The 15 GiB came from Penpot's assets copy. With it, the storage file promises 655 GiB of the pool's
  899 GiB usable (73 %). Each restore exercise adds 2 GiB (Garage) and 4 GiB (Forgejo) while it runs, 661 GiB in all.
  The ceiling is 75 % (#726, #757); `tests/truenas-storage.py` holds the sums.
- **Measured on 2026-12-26 (#792)**: 69.0 GiB used, growing about 2.2 GiB a day since 2026-12-23, plus one step of
  4.2 GiB in the repositories. If that rate held, 95 GiB would be full about 12 days later.
- **Projection before the first copy.** Only the repositories were measured (48.7 GiB). The same quota must also hold the data dataset
  (packages, LFS objects, attachments), PostgreSQL's files, 14 whole nightly dumps and 14 days of changes on all
  three. None of those was known then. `make forgejo-inventory`'s TrueNAS part measures them, and the apply waits for
  it (see "Applying"). If the sum does not fit under 80 % of the quota (76 GiB), a sizing decision comes first: no
  quota is raised without one.
- **Alerts** (`services/observability/alerts.yml`, group `truenas`):
  - capacity: `TrueNASQuotaFilling` at 80 % and `TrueNASQuotaNearlyFull` at 90 % of the 95 GiB;
  - replicas: `TrueNASReplicationMissing` names the three replications; `TrueNASSnapshotTasksMissing` counts the
    file's 9 tasks; stale, failed, unguarded and endlessly running replications as for Garage;
  - dump: `TrueNASDatabaseDumpStale` (no new dump for 26 hours, or none at all 26 hours after its job appeared),
    `TrueNASDatabaseDumpMissing` (the declared job is not on TrueNAS) and `TrueNASDatabaseDumpUnread`;
  - the exporter reads each dump's time and size through `cronjob.query`, `filesystem.listdir` and `filesystem.stat`.
- **Sensitive material.** The replicas and the dump contain `app.ini`'s secrets, SSH host keys, any signing key and
  the accounts' password hashes and tokens. On `backup-pool` they are **not encrypted**: ZFS replication of an
  unencrypted dataset. Encryption on the NAS means an encrypted target dataset. That is an open decision (below), not
  part of #761.

## Inventory

`make forgejo-inventory` is read-only and prints sizes and counts. It has two parts.

**The TrueNAS part** needs only the TrueNAS key, which the store already holds. It is the part the apply waits for:

```
scripts/secrets.py run /truenas -- make forgejo-inventory FORGEJO_INVENTORY_PARTS=truenas
```

It reports:

- the datasets named Forgejo: used, data, snapshots, snapshot count, compression;
- the app's containers and host mounts;
- the dump's size.

**The Forgejo part** needs `FORGEJO_TOKEN`: a site administrator's token with `read:admin`, `read:organization`,
`read:repository` and `read:user`. It reports:

- the repositories by owner (public owners by name, the others together), kind (source, fork, mirror) and
  visibility: count, archived, empty, template, Git size and releases;
- each owner's LFS, release and issue attachment, package and artifact storage, from Forgejo's quota accounting.

That token is a **new credential**, so creating it is the operator's decision: the lead opens the decision work
package. Once created, it is kept in the store under `/forgejo-backup` (key `FORGEJO_TOKEN`) and reaches the tool only
through the store's client, never typed on a command line:

```
scripts/secrets.py run /truenas /forgejo-backup -- make forgejo-inventory
```

Without the token, the Forgejo part refuses (an anonymous read sees neither the private repositories nor the quota)
and the TrueNAS part still prints. No private repository or non-public owner is ever named: an owner whose visibility
Forgejo does not report as public is counted with the others.

## Applying

The lead applies it, with approval. The worker applies nothing. In this order:

1. **Measure first.** Run the TrueNAS part of the inventory (above) and record its figures on the work package: used
   and snapshot space of `fast-pool/apps/forgejo/data`, `fast-pool/apps/forgejo/postgres` and `tank/forgejo_repos`.
2. **Check the fit.** The sum must stay under 76 GiB (80 % of the quota): the three datasets, plus 14 nightly
   dumps (estimated, before the first dump exists, from the database's size), plus 14 days of changes. If it does not
   fit, stop: the sizing is the operator's decision (a decision work package), not a quota raised here.
3. **Plan and apply** only then:

```
scripts/secrets.py run /truenas -- make truenas-storage-plan
scripts/secrets.py run /truenas -- make truenas-storage-apply TRUENAS_STORAGE_APPROVED=yes
```

The plan should show:

- two datasets (`backup-pool/backups/forgejo` with its 95 GiB quota, `…/database-dump` with root's owner);
- the dump's snapshot task;
- three replications and their three guards;
- the dump job `homelab-iac database dump: forgejo -> backup-pool/backups/forgejo/database-dump`.

The first replication runs send the full datasets (about 49 GiB for the repositories). After the next night, the dump
alert and the replication alerts should be quiet.

## Restore exercise

```
make disposable-vm-up DISPOSABLE_NAME=lab-disp-0N DISPOSABLE_SIZE=medium
scripts/secrets.py run /truenas /forgejo-backup -- make forgejo-restore-exercise FORGEJO_RESTORE_APPROVED=yes \
  DISPOSABLE_NAME=lab-disp-0N [FORGEJO_RESTORE_DATE=YYYY-MM-DD]
```

The live comparison (step 4) reads with `FORGEJO_TOKEN` from `/forgejo-backup`, the same token as the inventory's
Forgejo part. It exists only after the operator's decision. `FORGEJO_RESTORE_DATE` is checked by Make itself, digits
only, before any line runs.

**Without the token** (#819), recovery from `backup-pool` alone is still proven, without the live comparison:

```
scripts/secrets.py run /truenas -- make forgejo-restore-exercise FORGEJO_RESTORE_APPROVED=yes \
  DISPOSABLE_NAME=lab-disp-0N FORGEJO_RESTORE_COMPARE=no [FORGEJO_RESTORE_DATE=YYYY-MM-DD]
```

Steps 1 to 3 below and the removal run; step 4 does not, and make prints `3/3 NOT RUN` (make counts the steps 1/3 to 3/3: clones, throwaway Forgejo with its check, comparison). Only an explicit `FORGEJO_RESTORE_COMPARE=no` (surrounding blanks ignored) does
this: without it (default `yes`) the token is required as before, and any other value is refused by Make before
any line runs. The last line is the outcome, printed only once the removal has succeeded too:

| Run | Last line | Exit |
|---|---|---|
| full | `forgejo-restore: PASS (record …)` | 0 |
| `FORGEJO_RESTORE_COMPARE=no` | `forgejo-restore: PASS without comparison: steps 1 and 2 passed, step 3 (the live comparison) not run; not a full pass (…)` | 0 |
| any failure, the removal's included | no `PASS` line | non-zero (make: 2) |

Make exits 0 or 2 whatever the recipe's code, so the two passes share exit 0 and the last line tells them apart: a run
without the comparison is never recorded as a full pass.

1. **Clones on TrueNAS** (`scripts/forgejo-restore.py prepare`).
   - It takes one night D: the newest night all three copies hold, or the one asked for. It clones
     `forgejo-daily-D_00-30` of the data and repository replicas and `forgejo-dump-daily-D_00-45` of the dump under
     `backup-pool/forgejo-restore` (quota 4 GiB).
   - Only the dump's clone is given to uid 568, so root squashing stays on everywhere.
   - Each clone takes its origin replica's `acltype` and `aclmode`, read when the exercise starts (#819, third run). A
     clone otherwise inherits from `backup-pool/forgejo-restore` (POSIX), not its origin's received properties, and the
     repositories' NFSv4 ACL, which is what lets uid 568 into their root-owned 0770 root, would not be evaluated. So the
     clone behaves as the copy would after a restore. A value ZFS does not know is refused before anything is created.
   - The data clone is the exception (#819, ninth run). Its replica does not carry the live dataset's ACL type: it
     inherits POSIX from `backup-pool`, so the copy's NFSv4 entries are not evaluated, and the data root (root's, 0755)
     is not writable by uid 568. The exercise reads the live dataset's `acltype` and `aclmode` (`fast-pool/apps/forgejo/data`,
     read only) and, when the replica's differ, creates the data clone with the live dataset's, as a real restore must
     set them by hand. A `NOTE` says which every run. Nothing is chowned or given a mode: the run then shows whether the
     copy's ACL entries survived and are honoured (see "permissions of the data root" below).
   - Each clone is exported by NFS to the disposable VM alone. The share maps the VM's root to the files' owner
     (`maproot`: TrueNAS's account and group of uid 568, read when the exercise starts; the export becomes
     `anonuid=568,anongid=568` and keeps root squashing), never to root and never everyone (#819, fifth run). The
     container runtime resolves the repositories' mount, nested inside the data clone, as root: squashed to nobody,
     it could not enter the data clone's `git` directory (uid 568, not world-searchable). Root on that VM therefore
     gets on the three throwaway clones what Forgejo gets, nothing more; group 0 stays squashed, and no production
     share or dataset is touched. An account missing, ambiguous or in group 0 is refused before anything is created.
   - The live app's two images and its container's mount table are read (`app.query`): the exercise runs the same
     versions with the same layout. A host path under `/mnt` that the copies do not hold (an ix-volume with
     configuration or custom files, for example) is refused, PostgreSQL's files excepted: the backup would not
     restore it either. Nothing else live is read.
   - One exception (#819): the catalog app's **temporary volume**, a Docker volume of the app
     (`/mnt/.ix-apps/docker/volumes/ix-forgejo_tmp-forgejo/_data`) that the Forgejo container mounts at `/tmp/gitea`
     and `/tmp/forgejo`. It holds temporary files only and is not part of the copies. The throwaway Forgejo gets an
     empty temporary space (a tmpfs) at the same paths instead. The exception is read from the mount list of the
     Forgejo container (`container_details[].volume_mounts`, type `volume`, every path under `/tmp/`). The exited
     `permissions` container may mount the same volume to set its owner; the `postgres` container may not. A volume
     anywhere else, a bind under `/tmp/` from an unmapped path, or an app that lists no mounts per container stays
     refused.
   - The dump in night D's clone must have been written between 00:15 and 00:45 that night (TrueNAS's time zone,
     `system.general.config`; the file's time, `filesystem.stat`). A dump that ran past 00:45, or failed, leaves an
     older night's file there, which would pair a database with Git data of another day. Then the run is refused and
     the clones are removed: choose another night. The same refusal for a copy that holds no dump at all (the first
     night after the dump's apply, a dump that never succeeded) and for a time zone TrueNAS does not name (#791).
2. **The throwaway Forgejo** (`ansible/playbooks/restore-exercise-forgejo.yml`).
   - Docker on the VM, on an **internal network**: no route out and no published port. The restored Forgejo cannot
     reach a webhook target, a mirror origin, a mail server, a sign-in provider or the live platform's cache.
   - PostgreSQL gets a throwaway password and the dump (`pg_restore --no-owner --no-acl --exit-on-error`).
   - The files' owner is read where the application's files are: the entries directly below each clone's root (#819,
     second run). The roots are root's on the live datasets too (data 0755, repositories 0770); the files below are
     the app's (uid 568, group 0). Every entry of both clones must have the same owner, never uid 0, and that uid
     must be the dump clone's; otherwise the exercise stops there. Group 0 is accepted: it is the app's own group.
   - The repositories' clone is listed as Forgejo's user (568:568), as Forgejo reads it. The NAS squashes gid 0 to 568,
     so group 0 opens nothing. Only an ACL entry of the copy for uid
     568 opens the root-owned 0770 root. Without one, the exercise stops with "the files' owner … cannot enter the
     repositories' clone", before Forgejo starts. Nothing on the replicas is changed for it. Every command run as
     that owner starts in `/`: the task's default working directory, the connecting account's home, is closed to it,
     and `find` failing to return there read as a refusal in the fourth run.
   - Forgejo starts from the clones as the live app runs: the files' owner and its account's group, 568:568
     (`run_as` in the exercise's inventory; #819, seventh run). pg_restore and the reads as the owner run the same
     way. Group 0, the files' own group, would add nothing: the shares squash gid 0 to 568, so over NFS the NAS sees
     568:568 either way.
   - The container's `USER` is the restored app.ini's `RUN_USER` (none when it sets none). With SSH turned off,
     Forgejo checks that `RUN_USER` is its user's name. Uid 568 has no passwd entry in the image, so the name comes
     only from `USER`. The live app skips that check because its built-in SSH server runs. The app.ini's `RUN_USER`
     itself is not changed (#819, seventh run: "Expect user 'git' but current user is:" with an empty name).
   - Environment overrides point the database, cache, sessions, queues, indexers and storage at the throwaway stack,
     and turn off mail, cron, mirrors, Actions and SSH.
   - The overrides are written into the clone's `app.ini` only.
3. **The check, on the VM**:
   - the database restored from the dump, read in PostgreSQL before Forgejo is asked anything (tables, accounts,
     repositories): a fact of its own (#819, sixth run);
   - started (healthz) and `forgejo doctor check`. The health check is waited for (at most 15 minutes) only while the
     container runs: an exited container ends the wait at once. When Forgejo does not answer, the line names the
     container's state, its exit code and its restarts, and the check keeps the tail of its log beside the results
     (`forgejo-start.log`, mode 0600), fetched to the workstation as `.local/forgejo-restore/forgejo-start-<stamp>.log`
     and printed nowhere. Before it is written, the values of Forgejo's environment file (3 characters or more, `true`
     and `false` excepted, and `USER`, an account name found in every path), credentials in URLs, Basic, Bearer and token values, the value of any key naming a
     password, secret, token, JWT, credential or key, and every opaque run of 32 letters and digits or more are
     replaced; then it is cut to its last 200 lines, 300 characters each, 32 KiB in all. Without a readable environment
     file nothing is kept. The `RECOVERY` lines then say what was observed: `database (dump)` is `restored in
     PostgreSQL; NOT shown that Forgejo reads it`, every other kind `NOT shown (Forgejo did not start)`. What does not
     need Forgejo to answer is still checked and printed (#989): the local administrator, from the database, always; the
     data root probe, the database against the repositories' copy and the SSH host keys while the container still
     runs (`docker exec` answers). Their lines help the diagnosis; the `RECOVERY` lines stay `NOT shown`;
   - `forgejo doctor check` is judged by its own report, not by its exit code alone (#819, eighth run): only a check that
     aborts the rest (`FAIL`, among the default ones the paths check) changes the exit code, and a check that reports
     `ERROR` still exits 0. The line names Forgejo's titles of the checks that did not pass, with `ERROR` or `FAIL`,
     and whether the doctor ran to its end. Their own lines and its standard error are kept beside the results
     (`forgejo-doctor.log`, 0600, fetched as `.local/forgejo-restore/forgejo-doctor-<stamp>.log`, printed nowhere),
     redacted and bounded as the start log. With them a finding of the copy, one the live instance shares, and an effect
     of the exercise itself (SSH disabled, the queue override, paths under the temporary space) can be told apart.
     One check under one condition is not counted (#819, tenth run): `Check if OpenSSH authorized_keys file is
     up-to-date` at `ERROR` with "authorized_keys file is missing", when the restored app.ini's `[server]` starts
     Forgejo's built-in SSH server (`START_SSH_SERVER` true, `DISABLE_SSH` false or absent). Forgejo then never writes
     that file (`models/asymkey`), so the live instance has none by design. The exercise disables SSH, which turns the
     built-in server off, so its doctor asks for the file. A `NOTE` gives the reason, and the check's lines are kept with
     the others. The settings are read before Forgejo starts, as the files' owner (`forgejo-restore.py ssh-settings`,
     names and booleans only, kept as `check/restored-ssh.json`): the start writes the exercise's overrides into the
     clone's app.ini. The same check still fails under any other configuration or finding, and so does every other check
     that does not pass. The exercise neither regenerates the file nor enables SSH. Of the default checks of Forgejo
     17.0.1 (paths, database version, authorized_keys, repository HEADs, user types), only this one depends on the SSH
     settings; the other four read the paths, the database and Git;
   - the data root writable by the application's user: an entry created and removed directly under the data clone's
     root, inside the container (#819, ninth run: the doctor's paths check had refused it);
   - an active local administrator restored;
   - a throwaway local account signs in (the restored password hashing and secrets work);
   - every repository of the database answers: a repository with commits with its default branch's head and commit
     count, read from Git; an empty one (`is_empty`) has nothing to read, and Forgejo answers its row from the database
     alone, without opening Git. The line counts the two apart (#819, eighth run: a row without its directory passed
     here as an empty repository while the comparison below named it); whether an empty repository's directory exists
     is the comparison's;
   - up to three repositories cloned over HTTP, `git fsck` clean, counts equal;
   - LFS objects (sha256 and size), release assets and issue attachments downloaded;
   - SSH host keys present in the restored data: searched under the data clone's own mount points in the container
     (NFS mounts, so the search crosses into them), the repositories left out, nothing the image ships; a mount of a
     part another searched mount already holds (`config` under the data root) is left out, so each key counts once;
   - the dump against the file copies of the same night (#819): every repository row of the restored database
     has its bare repository in the repositories' clone under the lower-cased name Forgejo opens (`<owner>/<name>.git`;
     a directory under another case, `Alice/Repo.git`, is not the row's: Forgejo cannot open it), found under the
     clone's mount whether the repository root is the mount or a directory in it, and every bare repository there has
     its row; a wiki (`<name>.wiki.git`) counts with its repository's row. Rows without their repository are named by id,
     repositories without a row only counted (a repository created between the dump at 00:15 and the snapshots at
     00:30 would be one: look before calling it a loss). For each row without its repository, a `NOTE` gives its flags
     (empty, mirror, fork, archived), its status, its creation and last update against the dump's start and the
     snapshots (UTC), whether a directory of that name lies elsewhere (another case, a former repository or owner name
     from `repo_redirect` and `user_redirect`) or is absent, and nothing of its names. Owner and name with those facts
     are kept beside the results (`forgejo-rows.json`, 0600, fetched as `.local/forgejo-restore/forgejo-rows-<stamp>.json`):
     names may be private, so they go into no work package. A row whose directory is absent was never created or was
     removed on the live instance: a finding about it, not about the backup. One such row does not fail the
     comparison (#819, ninth run): a migration the live instance never completed, that is a row in status `being
     migrated`, empty, created and last updated before the night's dump started, with no directory of its name
     anywhere in the copy. Forgejo writes that row before it clones, and keeps it when the migration fails so that the
     error can be read: it never had a directory, live or in the copy. Its `NOTE` says so, and the comparison line
     counts it apart. Only that status: `broken` can be set by the running Forgejo itself, so in the restored copy it
     may be the exercise's own doing; a repository `pending transfer` keeps its directory under its current owner; a
     `ready` row without its directory is a loss. Any condition missing (or an inventory without the night's times)
     and the row fails the comparison as before. For LFS objects, release assets and issue attachments the
     comparison goes as far as the downloads above: the sampled rows have their files, sha256 and size equal; files
     without a row are not looked for;
   - one `RECOVERY` line per kind of data, and `RECOVERY database and files of the night (repositories both ways; LFS
     objects and attachments: the sampled ones)` for the consistency: `restored` only when the repository comparison
     and the three download checks pass. `RECOVERY permissions of the data root` is `restored` only when the data root
     is writable and the replica itself carries the live ACL type. When the type was set by hand it reads `as live only
     after setting the ACL type by hand (the replica does not carry it)` if writable, or `lost: not writable even with
     the live dataset's ACL type (the copy's ACL entries are missing or not honoured)` if not. Either way step 2 does
     not count, so the gap stays visible after the rest passes, until the replica carries the type.

   The play fetches the check's results (repository ids, heads and counts, and the state of each `RECOVERY` line) to
   the controller, and step 2 counts only when that file names at least one restored repository and all nine
   `RECOVERY` lines `restored` (`forgejo-restore.py results`, before step 3 or its `NOT RUN` line): a play that exits
   0 without reaching the VM (an inventory with no host) never ends in a pass. After a pass the results file is
   removed with the inventory; after a failure it stays (`.local/forgejo-restore/results-<stamp>.json`, 0600), so the
   failed run can be read afterwards.

   Branch-table entries behind Git are counted apart: a push between the dump at 00:15 and the snapshots at 00:30 is
   expected to be in Git only.
4. **The live comparison** (`compare`, controller, read-only). Each restored head must exist in the live repository of
   the same id with the same commit count up to it. A head gone live (the repository deleted, or force-pushed since)
   is noted; a different count fails.
5. **Always**: the containers, volumes and network removed from the VM, then the clones and shares removed on TrueNAS.
   That removal only touches the exercise's own shares and clones, never recursively. If it fails:
   `make forgejo-restore-cleanup FORGEJO_RESTORE_APPROVED=yes`.

Output names repositories by id, never by name. Record the night, the lines and the times on the work package.

**One run reports every independent check** (#989). A check that fails does not hide the checks that do not depend
on it:

- a throwaway account that cannot be created or cannot sign in fails `accounts and sign-in` ("no local account signs
  in"). Only what needs the API is skipped, and shows `NOT shown`: each repository's answer, the clones, LFS, release
  assets, attachments. The database against the repositories' copy and the SSH host keys still run. Repository rows
  that cannot be read skip only the repositories' answers and the clones: the LFS and attachment samples run on their
  own queries;
- an error inside one check (PostgreSQL failing a query, a download reset, a command over its timeout) is that check's
  own `FAIL … not completed (<error>)` line, and the run goes on to the next;
- acceptance is as strict as before: any such run fails, and a check that did not run is never `restored`. Nor is a
  kind that names it: "database and files of the night" needs the comparison and every sample, otherwise it reads
  `NOT shown (not every check of this kind ran)`.

### Survey

`make forgejo-restore-survey` (`forgejo-restore.py survey`, #989) reads, and never writes, the facts `prepare` and
the playbook depend on. It prints them as JSON:

- for the live data and repositories, the three replicas and `backup-pool` (what the restore parent inherits):
  `acltype`, `aclmode` and `aclinherit`, each with its source;
- for each of those mountpoints but `backup-pool`: its owner, group and mode, its ACL type, whether the ACL is
  trivial and how many entries it has. Its first level is counted by type, owner, group, mode and ACL, never named:
  the repositories' first level is the owners' names;
- the app's containers, images and mounts, and only the `run_as` values of its configuration (the rest holds the
  database's password);
- TrueNAS's account of uid 568, the newest night all three copies hold, the time zone, leftovers of an earlier run;
- every refusal `prepare` would raise on those reads, in its own words.

Every key passes an allow-list (`SURVEY_KEYS` in the script). An unknown key, or a value of another kind, is dropped,
and a string holding an IPv4 address is replaced. No serial number, credential or file content is read into it.

**When.** The lead runs it when recovery work is assigned, before the first review round, reads it, and keeps it as
`.local/forgejo-restore/survey.json`:

```
scripts/secrets.py run /truenas -- make forgejo-restore-survey > .local/forgejo-restore/survey.json
```

The exercise's tests replay a survey document through their fake TrueNAS. Until the operator decides whether the real
one may be published, the tests' document is written by hand, and the real one stays in `.local/`.

**Drift.** `prepare` compares the live facts with the kept survey (`FORGEJO_RESTORE_SURVEY` names another file) before
it creates anything. It prints one line per difference, then a summary:

```
NOTE survey drift: datasets.live-repos.root.mode: recorded "0770", live "0750"
NOTE survey: the live facts against the survey of 2026-12-24: 1 differences (above): the exercise was written for the recorded ones
```

The date of the survey and the newest night are not compared. With no survey kept it says `NOTE survey: none
recorded`. A drift is a note, never a refusal: `prepare`'s own checks refuse what they refuse. A drift on a fact the
change relied on means the change was written for other facts: survey again and read the difference before the run.

**Not rehearsed**:

- starting from the replica of PostgreSQL's files: the crash-consistent fallback;
- an image as old as the night: the exercise uses the live app's current images, so Forgejo migrates an older
  database forward;
- packages and avatars beyond their presence in the copied data.

## Recovery outline

After the loss of `fast-pool`, `tank` or both:

1. Recreate the lost datasets from the replicas with a local replication back, or a clone and promotion. The
   owners of the files (uid 568, group 0) come back with the data. The ACL properties do not always:
   - The replications send a dataset's own properties, not those it inherits. `tank/forgejo_repos` sets
     `acltype=nfsv4` and `aclmode=passthrough` itself, so its replica has them (received) and its NFSv4 ACL, which
     gives uid 568 its root, comes back with it.
   - `fast-pool/apps/forgejo/data` inherits both from `fast-pool/apps` (the APPS share preset), so its replica is
     POSIX with `aclmode=discard`: its NFSv4 ACL is stored but not evaluated there. Its root is root's (0:0, 0755):
     only that ACL lets uid 568 write directly under it, which Forgejo needs (#819, ninth run: the doctor refused the
     data root of a copy left POSIX).
   - A restored data dataset must therefore be NFSv4 again. Restored below `fast-pool/apps`, it inherits the preset;
     anywhere else, set `acltype=nfsv4` and `aclmode=passthrough` on it before the app starts, and check the ACL of
     its root (`filesystem.getacl`) against the live one. A clone or replica made for the restore takes the same two
     properties, as the exercise does.
2. Restore the database from the night's dump into the app's PostgreSQL (`pg_restore --no-owner`), or start it from the
   replica of its files when the dump is older than acceptable.
3. Start the app.

**Recovery point.** The repositories and the data come back to their newest replicated hourly snapshot: about an hour
behind at most, while the replications run. The database comes back to the last dump, taken at 00:15: up to about 24
hours behind Git. Issues, pull requests, comments, releases and accounts changed since then are lost; their Git
commits stay.

**The pairing rule.** Restore night D's dump (`forgejo-dump-daily-D_00-45`) with night D's replica snapshots
(`forgejo-daily-D_00-30`), the pair the exercise rehearses. Another pairing goes wrong:

- a dump newer than the repositories: rows for repositories, branches, releases and LFS objects that Git or the data
  do not hold (missing repositories, broken downloads);
- a dump older than the repositories: repositories on disk that the database does not know (unadopted), and
  attachments without their rows.

Pairing the dump with an hourly snapshot newer than D's daily one is safe in one direction only (Git ahead of the
database, as in the exercise): repositories created after the dump appear unadopted and must be adopted by hand.

Run the exercise first: it shows the copies are sufficient before they are needed.

## Open items

- **Encryption at rest** of the copies on `backup-pool`: an encrypted target dataset. The operator's rule asks for
  client-side encryption of backups. Decision pending.
- **TASK-073** moves the database to doku-pg: the dump and the PostgreSQL replica then give way to pgBackRest.
- **A copy outside the NAS chassis** (follow-up 3 of [backup and recovery](/docs/architecture/backup-and-recovery)).
