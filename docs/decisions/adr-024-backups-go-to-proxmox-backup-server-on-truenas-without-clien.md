---
title: 'ADR-024: Proxmox Backup Server on TrueNAS, client-side encryption, the cluster side as a controlled operation'
description: Unencrypted for now (amended 2026-12-26). PBS 4.2 VM on TrueNAS, datastore on backup-pool; client-side encryption with independently recoverable keys (master key on paper and in the bundle's companion) and jobs created only after a verified key-reco…
published: true
tags:
- decision
- accepted
- backup
- pbs
- truenas
- proxmox
- recovery
- encryption
editor: markdown
date: '2026-12-26T00:00:00.000Z'
dateCreated: '2026-12-04T00:00:00.000Z'
---

# ADR-024: Proxmox Backup Server on TrueNAS, client-side encryption, the cluster side as a controlled operation

> **ID:** ADR-024 · **Type:** decision · **Status:** accepted · **Updated:** 2026-12-26 · **Source:** Homelab/homelab-iac · commit [f8fac9863db1](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/f8fac9863db1d85688ca9bee58454b9605b96961/docs/decisions/ADR-024-backups-go-to-proxmox-backup-server-on-truenas-without-clien.md) · `docs/decisions/ADR-024-backups-go-to-proxmox-backup-server-on-truenas-without-clien.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/decisions/ADR-024-backups-go-to-proxmox-backup-server-on-truenas-without-clien.md)
>
> **Related:** [ADR-004: Secrets — Phase at runtime, SOPS + age for bootstrap](/docs/decisions/adr-004-secrets-phase-runtime-sops-bootstrap) · [ADR-012: External NVMe-backed Kubernetes storage, TrueNAS for backups, Ceph later](/docs/decisions/adr-012-external-nvme-storage-truenas-backups) · [ADR-020: recovery-critical services on their own guests outside k3s, behind an edge proxy pair](/docs/decisions/adr-020-recovery-critical-services-run-on-their-own-guests-outside-k) · [ADR-021: autonomous engineering program, standing authorization and repository organizations](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv) · [ADR-017: Authentik is the single sign-on of the platform, declared in Git, never a bootstrap dependency](/docs/decisions/adr-017-authentik-is-the-single-sign-on-of-the-platform-declared-in) · [TASK-066 — Proxmox Backup Server on TrueNAS through IaC: datastore, retention, verification, Proxmox registration, restore test](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-066-proxmox-backup-server-on-truenas-through-iac-datastore-reten.md) · [TASK-065 — Storage foundation on backup-pool: datasets, zvols and quotas as code, capacity monitoring](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-065-storage-foundation-on-backup-pool-datasets-zvols-and-quotas.md) · [M023 — P0 storage: backup-pool, Proxmox Backup Server, shared installation media, Garage and centralized data services](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/milestones/M023-p0-storage-backup-pool-proxmox-backup-server-shared-installa.md)

> **Amendment of 2026-12-26 (#1040): unencrypted for now.** The operator decided, in the lead's session, to run the
> VM backups unencrypted on the NAS until the keys exist (#329): Proxmox Backup Server held 0 snapshots, because the
> jobs wait for keys that were never created. This replaces item 1 (client-side encryption from the first backup) until
> then; everything else stands. `services/pbs/backup-jobs.yaml` declares `encrypted: false` and `scripts/pbs-proxmox.py`
> requires the mode to be declared, true or false (a file without it is refused, so no omission turns encryption off
> or on): unencrypted, no key or master public key is written and the jobs do not wait for a key record; the pinned
> certificate, the identity, the namespaces, the capacity and the refusal to repoint a storage stay. The encrypted mode
> and its checks stay in the code for later. A registered storage that shows a key is refused, never stripped of it.
> Back to encryption is a declared change (`encrypted: true`): the storages get the key and the plan says that the
> backups made before stay unencrypted. Jobs that exist then are only updated, never held back, so they would write
> with a key never recovered: the flip is refused while a job of the file is enabled on the cluster and the key's
> recovery is not verified. The jobs are disabled first, the key's recovery verified, then they are enabled by the
> next apply (item 1 as written). A job is created only when the run says so (`PBS_PROXMOX_JOBS=create`, after the
> restore test), never as a side effect of applying the storages. The members of one etcd cluster (the k3s servers;
> the PostgreSQL VMs, which carry etcd) are each in a job of their own, staggered, so no two are stalled by a backup
> at once.
> **Risk accepted:** whoever can read the NAS, the `backup-pool` datastore or its disk can read the guests' disks,
> those holding secrets included (the secret store `mgmt-secrets-01`, Vaultwarden, the workstation with its `.local/`
> and OpenTofu states, the shared PostgreSQL). The datastore is the NAS's, on the LAN; the token of the cluster's
> client still cannot remove a backup (`make pbs-forget-check`).

> Note of 2026-12-22 (#781): `mgmt-control-01`, named below as the workstation, is stopped since 2026-12-20 and kept (declared parked, #764); the workstation is `agent-compute-01` (VM 300), whose backup line is in `pbs-recovery-daily` (#634). Plane, named below, was destroyed on 2026-12-09 ([decommissioning](/docs/guides/plane-decommissioning), TASK-126).

## Context

The cluster has had no guest backups since the previous PBS's disk failed in November 2026. TASK-066 rebuilds PBS from
the repository as a VM on TrueNAS ([ADR-012](/docs/decisions/adr-012-external-nvme-storage-truenas-backups): TrueNAS is the backup
destination), its datastore a 500 GiB zvol on `backup-pool`, a single USB disk (TASK-065). The worker proposed the
choices on 2026-12-04; the operator decided them on 2026-12-05 (quotes are the operator's). How each is built, and the
deployment checklist: [the guide](/docs/guides/proxmox-backup-server-on-truenas-install-configure-register).

## Decision

1. **Client-side encryption from the first backup.** "I prefer enabling client-side backup encryption from the
   beginning. Establish independently recoverable encryption keys … Do not store the only usable copy of the backup
   encryption key inside Phase, PBS, Garage or another service whose recovery depends on that same key." Built with
   Proxmox VE's supported mechanism: the storage's `encryption-key` (a proxmox-backup-client key, `--kdf none`, kept by
   Proxmox VE in `/etc/pve/priv/storage/<storage>.enc`) and `master-pubkey` (an RSA public key: every backup carries the
   client key encrypted to it, `rsa-encrypted.key`). Key custody:
   - the client key: on the cluster, in Phase `/pbs` and in the recovery bundle;
   - the master private key (passphrase-protected), generated on the workstation: in the bundle's PBS companion and on
     a paper copy (`proxmox-backup-client key paperkey`); never on PBS, on a Proxmox host or in Phase. The paper copy is
     what makes recovery independent of Phase, PBS, the bundle and the cluster. The passphrase is long and kept apart
     from the paper (paper and passphrase together are the master key); where is the operator's choice.
   Order: PBS's installation and configuration and the storages do not wait for encryption; the **backup jobs** do.
   `scripts/pbs-proxmox.py` holds them until:
   - both storages hold the same key;
   - `.local/pbs/key-copies-verified.json` records, under that key's fingerprint, a restore made with the key recovered
     from a backup by a recovery copy of the master key (`make pbs-restore-test`);
   - the same record shows the store's and the bundle's copies with the same key bytes as the recovered key (`make
     pbs-key-check`), each checked while its own store was the active one;
   - the original master private key is gone from the workstation, which is itself backed up by these jobs.

   The check refuses the original master key, so the companion's copy is what is exercised. If that cannot be done, no
   encrypted backup job exists. The paper copy's own check (the key rebuilt from the printout on another machine) is
   recorded and reported by every plan until it is done. It does not hold the first jobs: the companion check
   already proves recovery without the cluster and Phase, and the guests have had no backup since November. From 7
   days after the first job (recorded once in the key's entry) every job change is held, and plan and apply exit 3,
   until it is recorded (`PBS_PAPER_HOLD_OVERRIDE="<reason>"` lets job updates, not creates, through, recorded
   with its date); `PBS_PAPER_GATE=yes` makes it a gate from the start. The record names the master key's
   source from how it was given (`companion` only from the bundle's companion file), and the jobs require the
   companion check.
2. **The cluster side is a declared file applied as a controlled operation.** "Prefer narrowly scoped, controlled
   one-time privileged configuration operations over permanently granting broad Sys.Modify privileges … Use supported
   administration interfaces and existing authorized access paths. Do not establish unrestricted persistent root SSH
   access solely to simplify backup configuration. Define the resulting storage registration and backup jobs
   declaratively." So: `services/pbs/backup-jobs.yaml` declares the storages and jobs; `scripts/pbs-proxmox.py`
   reconciles them. The apply is the lead's operation over the SSH access to pve-management that exists today (the one
   `make proxmox-sso` uses), and runs only `pvesh get`, `pvesm add pbs`, `pvesm set`, `pvesh create /cluster/backup` and
   `pvesh set /cluster/backup/<id>` as root (tested, each command matched whole). Secrets never appear on a command line
   there: `pvesm` reads the key and the master public key from root-only temporary files and the token secret from
   standard input. No new key, user, token or role is created on the cluster, and the
   automation token gets no new right. Privileges, read in the PVE 9 source (pve-manager `PVE/API2/Backup.pm`,
   pve-storage `PVE/API2/Storage/Config.pm`): creating and updating jobs needs `Sys.Modify` on `/`, which is why no token
   writes; a read-only comparison needs only `Sys.Audit` on `/` and `Datastore.Audit` on `/storage/pbs` and
   `/storage/pbs-restore-test`. `make pbs-proxmox-plan-api` does that comparison with the automation token and names the
   grants it lacks; today the token (`tofu@pve!mgmt`) lacks all three, so the plan runs over SSH until the operator
   grants them read-only, if ever.
3. **Retention is the server's**: prune jobs per client namespace (keep-last 3, daily 7, weekly 3, monthly 1 since
   the capacity measurement of 2026-12-05, item 7; at first keep-last 3, daily 7, weekly 4, monthly 3), and per
   namespace below it with a retention of its own (the restore test's keeps its last backup, `doku-lab/k3s` the k3s
   servers' last two; the client's propagating `DatastoreBackup` covers them, no ACL entry of their own), garbage collection weekly, verification daily of new snapshots and
   of every snapshot older than 30 days. The cluster's storage keeps everything (`keep-all=1`); no client can prune or
   remove ("Where practical, keep pruning and retention management on PBS rather than granting backup clients
   unnecessary deletion authority").
4. **One backup identity and namespace per client.** "Use dedicated PBS backup identities for the Proxmox cluster and
   standalone management host, with appropriately scoped datastore or namespace permissions." Each entry of `clients` in
   `services/pbs/pbs.yaml` gets a user `<name>@pbs`, a token, a namespace and `DatastoreBackup` on
   `/datastore/main/<namespace>` only. **Reading of "standalone management host"**: pve-management (192.168.0.10),
   which is a member of doku-lab, so the cluster's identity `doku-lab@pbs!pve` (namespace `doku-lab`) covers it. If
   mgmt-control-01 (VM 100, the workstation) was meant, it is a guest of the cluster and is backed up by
   `pbs-recovery-daily` under the cluster's identity; an identity of its own would need a file-level client on the VM,
   not built here. The operator corrects this reading if it is wrong. A standalone Proxmox VE host is one more entry and
   declaration file, no code change; its restore test and key drill are not built yet, so its encrypted jobs stay held
   until they are. The client cannot remove a backup (checked live: PBS answers 403 to `snapshot forget`), but it can
   fill the datastore; a second copy is the defence. `root@pam` is never used by a client; the exporter's read-only token never leaves the server.
5. **Alerts through the existing paths; no inbound port.** "Approved narrowly … provided the integration genuinely needs
   direct access. Prefer our existing supported monitoring and alert delivery mechanisms where possible." Neither
   needs it: PBS's failed jobs and its fill level are already vmalert rules on the exporter's metrics (`PBSJobFailed`,
   `PBSDatastoreAbove80/90`), and the cluster's failed backups are lines vzdump writes to each node's journal
   (`ERROR: Backup of VM <id> failed`, verified in pve-manager `PVE/VZDump.pm` and pve-guest-common), which Alloy already
   ships to Loki; Loki's ruler raises `ProxmoxBackupFailed`. So no notification endpoint is created on PBS or the
   cluster, and the port 9093 rule proposed earlier is removed: no host posts to Alertmanager. `PBSBackupMissing`
   remains the backstop. The checklist induces a failed backup and a datastore alert and checks both reach Discord.
6. **Rebuilding PBS, and reading its backups, never needs Phase.** Everything a rebuild needs comes from Git, the
   recovery bundle and the paper master key: `/pbs` is a bootstrap path of the bundle ("/pbs secret namespace and PBS
   recovery configuration in our encrypted recovery bundle … Never publish these materials in Git, Plane, CI artifacts,
   logs or public documentation"), and the bundle's PBS companion (`make pbs-recovery-export`, age-encrypted to the same
   recipients) holds the master key pair and the server's configuration archive. The sign-in realm is optional; a token
   generated while the store is unavailable stays in `.local/pbs/new-secrets.env`, from which `make pbs-proxmox-apply`
   registers it until Phase is restored.
7. **Capacity is measured before the first job.** "Validate whether the planned 500 GiB datastore allocation is
   sufficient … Document any necessary adjustments before exhausting the single-disk storage pool." `make pbs-capacity`
   (read-only) prints the guests' allocated disk (every disk a backup includes, from their configurations) and used
   disk per node, the first-backup estimate, and the retention arithmetic with PBS's stacked keep-* selection (about 17
   snapshots per guest, stored size about 3.7 times the first backup at 2 %/day for a daily job); it gives no verdict
   while any guest's use is unknown. The lead records the numbers in TASK-066. The adjustments, in order, are in the
   guide (*Datastore estimate*): keep-monthly 3 → 1 (about a third less), the k3s servers in a namespace of their own
   with their own prune job, and only then the zvol's growth into the pool's last ~169 GiB.
   **Measured 2026-12-05**: 25 guests, 1,100 GiB allocated, 202.9 GiB used; with the first retention 852 GiB at
   2 %/day, which does not fit. Both adjustments applied, and the daily jobs' retention chosen by the guide's rule
   (the longest history under the 80 % alert at 2 %/day, at least keep-daily 7 and keep-weekly 2): keep-last 3, daily
   7, weekly 3, monthly 1, about 61 days, 398.9 GiB modelled, 1.1 GiB under the alert without compression or
   deduplication credit; the real ratio is measured after two weeks.
   **Tie-break (lead, 2026-12-05)**: at equal modelled size and history, the fewest daily-spaced snapshots. 3/14/2/1
   models the same 398.9 GiB and 61 days with 17 daily-spaced snapshots instead of 10; the model charges only the
   oldest snapshot's age, while a block rewritten every day is stored once per daily-spaced snapshot. 3/7/3/1 replaces
   it.

## Alternatives considered

- **No client-side encryption** (the worker's first proposal) — rejected by the operator: encryption from the start,
  with a key recovery path that does not depend on the services backed up.
- **The key only in Phase or only on the cluster** — rejected: Phase is backed up to this server with this key, and
  Proxmox VE's own documentation warns that a key kept only on the system it protects is lost with it.
- **Root over SSH with a standing key, or a standing token with `Sys.Modify` on `/`** — rejected: no new persistent
  access or broad privilege for backup configuration.
- **Retention on the cluster (`prune-backups` on the storage)** — would give the clients prune rights; rejected.
- **PBS and Proxmox VE webhooks to Alertmanager (port 9093 from five hosts)** — rejected: the same signals already
  arrive by metrics and logs, with no inbound port.
- **`/pbs` in Phase only** — a lost PBS system disk together with a lost Phase would leave no way to rebuild the server
  that holds Phase's backups.

## Consequences

- The bundle: `doku-secrets.toml` lists `/pbs` in `bootstrap_paths`. The same default in `scripts/secrets.py` and the
  expected tuple in `tests/secrets.py` change with it (the lead's: the worker's account may not open them); then
  `scripts/secrets.py recovery-export` and `make pbs-recovery-export`, copied off the machine together.
- `/truenas` is not a bootstrap path: without Phase, the TrueNAS steps (zvol, VM, ISO) are done in its interface from
  the values of `services/truenas/vms/pbs.yaml`.
- A lost key and a lost master key together mean every backup is lost: the paper copy and its passphrase are part of
  the system, and the key drill (`make pbs-restore-test`) is repeated monthly with the recovery copy, never the cluster's.
- The datastore is on one USB disk: a disk failure loses every backup. A second copy (another disk, or a sync to Garage,
  the data already encrypted by the clients) is follow-up work.
- Unverified until the first deployment (the guide and the reference list them): the exact output forms of
  `proxmox-backup-client` key commands, `pvesh get /storage` showing `encryption-key` as the fingerprint, the journal
  line of a locked guest's failed backup.
