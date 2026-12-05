---
id: ADR-024
title: Backups go to Proxmox Backup Server on TrueNAS without client-side encryption; the cluster side is applied as root over SSH
summary: PBS 4.2 VM on TrueNAS with its datastore on backup-pool; no client-side encryption key (trusted LAN target, no circular recovery dependency); registration and jobs as root over SSH like proxmox-sso, or a dedicated token with the listed privileges
type: decision
status: proposed
importance: 4
created: 2026-12-04
updated: 2026-12-05
tags: [decision, backup, pbs, truenas, proxmox, recovery]
component: backup
topics: [pbs, backup, encryption, proxmox-privileges, recovery-bundle]
related: [ADR-004, ADR-012, ADR-020, ADR-021, ADR-017]
related_tasks: [TASK-066, TASK-065]
related_milestones: [M023]
supersedes: []
superseded_by: []
---

# ADR-024: Proxmox Backup Server on TrueNAS, no client-side encryption, cluster side as root over SSH

## Context

The cluster has had no guest backups since the previous PBS's disk failed in November 2026. TASK-066 rebuilds PBS from
the repository as a VM on TrueNAS ([ADR-012](ADR-012-external-nvme-storage-truenas-backups.md): TrueNAS is the backup
destination), its datastore a 500 GiB zvol on `backup-pool`, a single USB disk (TASK-065). Three choices shape it: whether
backups are encrypted by the client, which identity changes the cluster (storage and jobs), and where retention lives.

## Decision

Proposed by the TASK-066 worker; the operator decides.

1. **No client-side encryption.** The datastore is on the homelab's own NAS, on the LAN, behind the same physical
   access as the hosts it backs up. A client key would be one more secret whose loss destroys every backup, and it would
   be needed to restore the secret store itself (Phase is one of the guests backed up): it could only live in the
   recovery bundle, never in Phase. Revisit when backups leave the house (a sync to Garage or another remote): PBS 4.2
   encrypts on the server for sync jobs, which keeps the key off the clients.
2. **The cluster side (storage `pbs`, `pbs-restore-test`, the three jobs, the failure notification) is applied as
   root over SSH on pve-management** by `scripts/pbs-proxmox.py`, the way `make proxmox-sso` writes the sign-in realm.
   The automation token stays as it is. If the operator prefers a token, it needs a role with exactly:
   `Sys.Audit` and `Sys.Modify` on `/` (read, create and update `/cluster/backup`, and the notification objects),
   `Datastore.Allocate` and `Datastore.Audit` on `/storage` (add the storage, name it in jobs), `VM.Audit` on `/vms`
   (resolve the guests), and `VM.Backup` on `/vms` only if jobs select by pool. `Sys.Modify` on `/` is close to
   administrator rights on the cluster; that is why SSH as root, used once per change from the workstation, is
   proposed instead of a standing token holding it.
3. **Retention is the server's** (prune job keep-last 3, daily 7, weekly 4, monthly 3; garbage collection weekly;
   verification daily of new snapshots and of every snapshot older than 30 days): the cluster's storage keeps everything
   (`keep-all=1`), so one place owns deletion, and each client's token has `DatastoreBackup` on the datastore only (it
   cannot prune or delete).
4. **One backup identity per client** (`doku-lab@pbs!pve` for the cluster), its secret in Phase `/pbs`; `root@pam` is
   never used by a client; the exporter's read-only token never leaves the server.
5. **Failures go to Alertmanager** (PBS's own webhook target and the cluster's), like every other alert; fill level,
   silence and stale backups are vmalert rules on the exporter's metrics.
6. **Rebuilding PBS never needs Phase.** Phase (`mgmt-secrets-01`) is backed up only to this server, so everything a
   rebuild needs comes from Git and the recovery bundle: the four `/pbs` values (root password, root SSH key pair, the
   cluster's token secret) become a bootstrap path of the bundle; the sign-in realm is optional (the role leaves it
   alone without `SSO_PBS_CLIENT_SECRET`, root@pam stays the way in); a token generated while the store is unavailable
   stays in `.local/pbs/new-secrets.env`, from which `make pbs-proxmox-apply` registers it, until Phase is restored and
   it is stored. Steps: the guide's *Recovery* section.

## Alternatives considered

- **Client-side encryption with a key in the recovery bundle** — protects against a stolen NAS disk; rejected for now:
  a lost key loses all backups, and the threat (physical theft inside the house) is the same for the hosts' own disks.
- **A dedicated token with the privileges above** — works without SSH; rejected as the default because it is a
  standing credential with `Sys.Modify` on `/`.
- **Retention on the cluster (`prune-backups` on the storage)** — would give the cluster's token prune rights on the
  datastore; rejected for the single-owner rule.
- **`/pbs` in Phase only** — simpler, but a lost PBS system disk together with a lost Phase would leave no way to
  rebuild the server that holds Phase's backups.

## Consequences

- `/pbs` must be in the recovery bundle. **Proposed change, the lead's to apply** (secret architecture): add `"/pbs"`
  to `bootstrap_paths` in `doku-secrets.toml` line 12, to the same default in `scripts/secrets.py` (compared with the
  file by `tests/secrets.py` `cli_settings()`), and to the expected tuple in `tests/secrets.py` line 218; then run
  `scripts/secrets.py recovery-export`. Until then, a rebuild of PBS with Phase lost is not possible from the bundle.
- `/truenas` is not a bootstrap path: without Phase, the TrueNAS steps (zvol, VM, ISO) are done in its interface from
  the values of `services/truenas/vms/pbs.yaml`.
- The datastore is on one USB disk: a disk failure loses every backup. The second copy (another disk, or a sync to
  Garage with server-side encryption) is follow-up work, recorded in the guide.
- Until the operator decides, item 2 is what the Make targets do.
