---
title: Proxmox Backup Server on TrueNAS
description: How the PBS VM on TrueNAS is built from the repository (VM file, unattended ISO, role pbs), its clients and their encryption keys, registered on doku-lab as a controlled operation, monitored, capacity-checked, restore-tested with a key-recovery dril…
published: true
tags:
- guide
- current
- pbs
- backup
- truenas
- proxmox
- recovery
editor: markdown
date: '2026-12-07T00:00:00.000Z'
dateCreated: '2026-12-04T00:00:00.000Z'
---

# Proxmox Backup Server on TrueNAS

> **ID:** GUIDE-proxmox-backup-server-on-truenas-install-configure-register · **Type:** guide · **Status:** current · **Updated:** 2026-12-07 · **Source:** Homelab/homelab-iac · commit [2a40df0d0870](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/2a40df0d0870074cd28ad82e0efc24d19a2b8327/docs/guides/proxmox-backup-server-on-truenas-install-configure-register.md) · `docs/guides/proxmox-backup-server-on-truenas-install-configure-register.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/guides/proxmox-backup-server-on-truenas-install-configure-register.md)
>
> **Related:** [TASK-066 — Proxmox Backup Server on TrueNAS through IaC: datastore, retention, verification, Proxmox registration, restore test](/tasks/task-066-proxmox-backup-server-on-truenas-through-iac-datastore-reten) · [TASK-065 — Storage foundation on backup-pool: datasets, zvols and quotas as code, capacity monitoring](/tasks/task-065-storage-foundation-on-backup-pool-datasets-zvols-and-quotas) · [TASK-067 — Shared Proxmox installation media on TrueNAS NFS: storage on every node, audit and consolidation, consumers](/tasks/task-067-shared-proxmox-installation-media-on-truenas-nfs-storage-on) · [TASK-058 — First operational workflow: provision a disposable Linux VM from one CLI](/tasks/task-058-first-operational-workflow-provision-a-disposable-linux-vm-f) · [ADR-024: Proxmox Backup Server on TrueNAS, client-side encryption, the cluster side as a controlled operation](/docs/decisions/adr-024-backups-go-to-proxmox-backup-server-on-truenas-without-clien) · [ADR-004: Secrets — Phase at runtime, SOPS + age for bootstrap](/docs/decisions/adr-004-secrets-phase-runtime-sops-bootstrap) · [ADR-012: External NVMe-backed Kubernetes storage, TrueNAS for backups, Ceph later](/docs/decisions/adr-012-external-nvme-storage-truenas-backups) · [ADR-017: Authentik is the single sign-on of the platform, declared in Git, never a bootstrap dependency](/docs/decisions/adr-017-authentik-is-the-single-sign-on-of-the-platform-declared-in) · [ADR-020: recovery-critical services on their own guests outside k3s, behind an edge proxy pair](/docs/decisions/adr-020-recovery-critical-services-run-on-their-own-guests-outside-k) · [Proxmox Backup Server 4.2: unattended installation, proxmox-backup-manager and the cluster side](/docs/reference/external/proxmox-backup-server-4-2-unattended-installation-proxmox-ba) · [Adding a service](/docs/guides/adding-a-service) · [Disposable VM](/docs/guides/disposable-vm)

The backups of the doku-lab cluster's guests go to Proxmox Backup Server (PBS) 4.2, a VM run by TrueNAS itself
([TASK-066](/tasks/task-066-proxmox-backup-server-on-truenas-through-iac-datastore-reten), decisions in
[ADR-024](/docs/decisions/adr-024-backups-go-to-proxmox-backup-server-on-truenas-without-clien)). Everything that makes
it is in the repository; facts about PBS and its tools, with versions and sources, are in the
[reference](/docs/reference/external/proxmox-backup-server-4-2-unattended-installation-proxmox-ba).

| What | Where |
|---|---|
| Name, address | `pbs.doku-lab.net` (edge pair, LAN only) → `https://192.168.0.15:8007`; the previous PBS's address (NetBox: VM `pbs`, cluster `truenas`, reserved) |
| VM | `services/truenas/vms/pbs.yaml`: 2 vCPU (host CPU), 4 GiB, UEFI, autostart **off until step 5** (on 2026-12-06 the VM started at the NAS's boot and sat in the installer; off live since that day); virtio disks on `fast-pool/vms/pbs-os` (32 GiB, serial `PBS-OS`; `fast-pool` is one NVMe disk, moved from `apps-pool` on 2026-12-06) and `backup-pool/pbs-datastore` (500 GiB, serial `PBS-DATASTORE`, attached after the installation); virtio NIC on `bond0` (macvtap: the API offers no bridge; the NAS itself cannot reach the VM, nothing needs it to); CD-ROM `/mnt/backup-pool/media/template/iso/pbs-installer.iso` |
| Shared values | `services/pbs/pbs.yaml` (address, gateway, DNS, MAC, ISO and checksum, the assistant's container) |
| Installation | `services/pbs/answer.toml.j2` + `services/pbs/first-boot.sh`, prepared by `scripts/pbs-iso.py` |
| Configuration | `ansible/roles/pbs`, `ansible/playbooks/configure-pbs.yml`, `ansible/inventories/pbs.yml` |
| Clients | `services/pbs/pbs.yaml` `clients`: identity, namespace, hosts, secret names (one today: the cluster `doku-lab`) |
| Cluster side | `services/pbs/backup-jobs.yaml`, `scripts/pbs-proxmox.py` |
| Encryption keys | `scripts/pbs-keys.py` (create, check), key custody below |
| Restore test and key drill | `scripts/pbs-restore-test.py` |
| Capacity | `scripts/pbs-capacity.py` (read-only) |
| Secrets | Phase `/pbs` (also in the recovery bundle): `PBS_ROOT_PASSWORD`, `PBS_ROOT_SSH_PUBLIC_KEY`, `PBS_ROOT_SSH_PRIVATE_KEY` (base64), `PBS_DOKU_LAB_TOKEN_SECRET`, `PBS_DOKU_LAB_ENCRYPTION_KEY`, `PBS_MASTER_PUBKEY`; `/authentik`: `SSO_PBS_CLIENT_SECRET`; the master private key only in the bundle's companion and on paper |
| Offline checks | `make pbs-check` (`tests/pbs.py`, `tests/truenas-vms.py`, playbook syntax) |

## The VM as a file

`scripts/truenas-vms.py` (`make truenas-vms-plan|apply|start`) compares `services/truenas/vms/*.yaml` with TrueNAS
through its JSON-RPC API (the client of `services/observability/truenas-exporter.py`, key in `/truenas`) and only calls
methods of the installed API (TrueNAS 25.10.7): `vm.query`, `vm.create`, `vm.update`, `vm.device.create`,
`vm.device.update`, `vm.device.disk_choices`, `vm.device.nic_attach_choices`, `filesystem.stat`, `vm.start`. It creates
a missing VM and missing devices and updates VM settings; it never deletes a VM or a device and leaves a VM without a
file alone. A disk is created with the file's serial (`attributes.serial`). On the first live run TrueNAS 25.10.7 stored
a generated serial (`LvZQ5aZp`) for `pbs-os` all the same, and the answer file selects the installation disk by
`PBS-OS`, so the installer would have found no disk. A disk whose serial differs is therefore set through
`vm.device.update` (the attributes as TrueNAS returns them, with the file's serial; then read back), **only while the VM
is stopped**: the plan says `serial to set ('LvZQ5aZp' -> 'PBS-OS')`; on a running VM it is *manual* (stop it, apply).
Every other device difference is *manual* (change it in the TrueNAS interface: this tool changes no other device
setting); the plan ends with 1 and `apply` changes nothing at all until it matches. From the API's own schema on
25.10.7: `serial` is an attribute of DISK and RAW devices (`null` for auto-generated), and `vm.device.update` exists
(`core.get_methods`); its call shape, read from the live schema on 2026-12-05, is `(id, {attributes, vm, order})`, and
the tool sends `(id, {"attributes": {…}})` with every attribute as read. **Not verified, the lead confirms live**: that
it accepts the zvol keys TrueNAS returns and echoes back (`create_zvol`, `zvol_name`, `zvol_volsize`), that it keeps
the serial (the tool reads it back and stops with the manual way if not; a refused update is reported and stops the
run), and why the serial sent on creation was not kept (the tool sent `serial: PBS-OS` in `vm.device.create` at every
commit; the cause is not known here). TrueNAS starts libvirt on first use: on a NAS that never ran a VM, `vm.create` answered `[EFAULT] Failed to connect to
libvirt`, and the next try outlasted the client's 30 s while creating the VM all the same (seen live). `vm.create` and
`vm.start` therefore wait up to 300 s (the exporter keeps its 30 s); `vm.create` is tried at most 4 times, 30 s apart,
with `vm.query` read before each try, so a VM made by an unanswered call is found and never created twice. A VM in
state `ERROR` right after its creation (`Libvirt Domain for pbs does not exist`; it read `STOPPED` a few minutes later)
gets no device yet: `libvirt not ready yet: run the plan again` (exit 3). A disk is an existing zvol
(TASK-065 creates them), never one another VM uses. `attach: after-install` keeps the datastore disk away from the
installer: it is attached only with `TRUENAS_VMS_INSTALLED=yes`, to an existing, stopped VM.

**Exit codes.** The script exits 0 (nothing to do), 2 (changes to apply: the plan's other success), 3 (a VM not ready
yet: `libvirt not ready yet: run the plan again`, and if it still says so after ten minutes, look at the VM in the
TrueNAS interface) or 1 (an error, a manual difference, a refusal). apply uses 3 for "not ready" too, and 1 when changes
are left after it; start uses 3 when "not ready" is its only reason to refuse, 1 for every other refusal and when
`vm.start` gives no answer (the VM may have started: run the plan, which shows its state, before starting it again).
`make truenas-vms-plan` succeeds on 0 and 2. Every other code, and any non-zero code of apply and start, fails the
target: make exits 2 itself and ends with `make: *** [Makefile:<line>: <target>] Error 1` (or `Error 3`). "exit 1",
"exit 3" below are the script's codes, as make's `Error` line shows them.

A VM this tool manages ends its description with `Managed by scripts/truenas-vms.py` (each file's description carries
it, so a VM it creates has it). A VM of the same name without it is reported and left alone, and the run stops: NetBox
still records an older `pbs` on TrueNAS, and whatever has that name now is not taken over by accident. Rename or remove
it in TrueNAS after checking its disks, or take it over deliberately with `TRUENAS_VMS_ADOPT=yes` (`--adopt`): the
settings and the marker are written, missing devices attached, its own devices left as they are.

The VM has a SPICE display, reached through the TrueNAS interface (*Virtualization → pbs → Display*): the installer's
progress and, after the first boot, the SSH host key fingerprints on the login screen. TrueNAS 25.10.7 requires a
password for a display device (`[EINVAL]` on `attributes.password`, "Password is required for display devices", seen live).
It is `TRUENAS_VM_DISPLAY_PASSWORD_PBS` in the store's `/truenas`, the tool's own path (the VM targets never get
`/pbs`, which holds root's password and SSH key), generated by `make truenas-vms-secrets` when missing (32 hexadecimal
characters: SPICE refuses a ticket over 60; the tool refuses fewer than 16 or more than 60) and never replaced. The
tool reads it from the environment only (`scripts/secrets.py run /truenas -- …`), never from a file, and neither prints
it nor puts it in the plan (`password: set from the environment`) or an error message (a display device's refusal shows
only the method, the error code and the field names). An existing display's password is compared with the store's for
equality only: `password: differs from the store` is a manual line, with neither value. Whether `vm.query` returns
the password itself to an API key is not seen live yet (the schema says `string|null`): a null, empty or masked value
(`*` or `•` repeated) gives `password: not comparable (TrueNAS does not return it)`, a plan line that neither stops
apply nor start. When the display asks for it,
the **operator** reads it in Phase's interface (path `/truenas`), or on the operator's own terminal with
`scripts/secrets.py run /truenas -- sh -c 'printf "%s\n" "$TRUENAS_VM_DISPLAY_PASSWORD_PBS"'`. The lead and any agent
never run that line: the value would enter a transcript. Never from Git, a note or a file. The file binds the display to
`127.0.0.1` (`bind`, also the API's default): the SPICE server listens on the NAS's loopback only, not on its LAN
address, and is reached through the TrueNAS interface (`web: true`, behind the TrueNAS sign-in). Not verified live: that
nothing listens on the LAN for it; check once, with the port `vm.device.query` gives the display (`attributes.port`),
that `nc -zv 192.168.0.13 <port>` from the workstation is refused.

## Unattended installation

The answer file installs on the disk whose serial is `PBS-OS` (ext4 on LVM, 2 GiB swap), sets the static address on
the card whose name is `enx00a098660015` (the fixed MAC), the root password as a SHA-512 hash, root's SSH key, and
powers the VM off when done (`reboot-mode = "power-off"`). There is no size filter in the installer; the serial and the
late attachment are the two guards. The first boot writes the SSH host key fingerprints to the console's login screen,
the second channel for pinning the host key (`make pbs-hostkey`).

Where the ISO lives: `scripts/pbs-iso.py` writes the prepared ISO to `.local/pbs/pbs-installer.iso` on the workstation
(with `.local/pbs/answer.toml`, mode 0600, and the checked official ISO `.local/pbs/proxmox-backup-server_4.2-1.iso`).
The lead copies it to the installation media dataset `backup-pool/media` (TASK-065, a Proxmox NFS storage, hence
`template/iso/`): `/mnt/backup-pool/media/template/iso/pbs-installer.iso` on the NAS, the VM's CD-ROM. The workstation
has no SSH access to TrueNAS at all (no user there accepts its key), so both copies (steps 2 and 4) go through a Proxmox
node's mount of that dataset, as root: `root@192.168.0.10:/mnt/pve/media/template/iso/pbs-installer.iso` (storage
`media`, mounted on all five nodes; the export maps root to root, `services/truenas/storage.yaml`), the checksum read
back there. The lead did exactly this for step 2 on 2026-12-05 and the checksums matched.

**File mode.** `scp` creates a *new* file with the source's mode (`.local/pbs/` files are 0600), but over an existing
file it keeps that file's mode, and step 4 leaves this very name at 0644: a re-installation that repeated step 2 as a
plain copy would leave the prepared ISO (root's password hash) readable by everyone on an export five nodes mount.
Step 2 therefore removes our own installer file at that name first, sets 0600 right after the copy, and stops unless
`stat` prints `600 0` (the export keeps root as root: owner uid 0). Lead, 2026-12-05 16:02Z: the prepared ISO is on the
dataset at mode 600, owner 0, 1481310208 bytes. Whether TrueNAS's VM process (QEMU under libvirt) can open a root-only
file depends on the user libvirt runs QEMU as on TrueNAS 25.10.7, which neither the API schema nor the documentation
read here says: **unverified**. The prepared ISO is **never widened to 0644**: if `make truenas-vms-start` stops with
`pbs: not started: …` naming the ISO's path (permission denied), the lead reads which user the VM process runs as (from
that error or from TrueNAS) and gives the file to that user alone, `chown <uid>:<gid>` and mode 0400 on the node
(numeric ids as on the NAS: NFS passes them through), starts again, and records in TASK-066 which it was. The official
ISO that replaces it (step 4) holds nothing private and stays attached as the CD-ROM, which QEMU opens at every start:
it is made 0644 in any case, so no later boot depends on the answer. The prepared ISO holds the root
password's hash and root's public key, and every Proxmox host mounts that dataset: as soon as the installer has powered the VM off,
the official ISO overwrites it under the same name (the CD-ROM keeps pointing at an existing file; the system disk boots
first), before the VM starts again, and the local prepared ISO and answer file are deleted.

## Configuration (role pbs)

- **Repository**: `pbs-no-subscription`; the enterprise one disabled (`Enabled: false`), not removed.
- **Datastore disk**: `/dev/disk/by-id/virtio-PBS-DATASTORE`, examined by `files/datastore-disk.sh` (changes nothing):
  refused if it is any disk the root filesystem lives on (`lsblk -rnso NAME,TYPE` of the root device, through LVM and
  partitions) or smaller than 400 GiB, or if it cannot be read. It is *empty* only when `blkid -p` exits 2 with nothing
  on standard error **and** `wipefs` lists no signature; only then `mkfs.xfs -L pbs-datastore` (never `-f`: mkfs.xfs
  itself refuses a device with a signature the probes missed). A disk carrying our own XFS label is mounted; anything
  else, or any probe error, stops the run. Mounted by UUID at `/mnt/datastore/main` (fstab,
  `defaults`: garbage collection uses access times); the empty mount point is immutable (`chattr +i`), so a missing disk
  makes backups fail instead of filling the system disk.
  **Why XFS**: inodes are allocated as needed (65,536 chunk directories plus one file per chunk never exhaust them), no
  `lost+found` in the datastore directory, and `mkfs` finishes at once where ext4's lazy initialisation keeps writing to
  the single USB disk for hours; PBS supports ext4, XFS and ZFS alike (ZFS inside a zvol would be copy-on-write twice).
- **Datastore `main`**: garbage collection `sun 05:30`; one namespace per client (`doku-lab`) with its prune job
  (`main-doku-lab`, `daily 04:30`, keep-last 3, daily 7, weekly 4, monthly 3, that namespace only); namespace
  `doku-lab/restore-test` with its own prune (keep-last 1); verify job
  `main-verify` `daily 06:00`, new snapshots and every snapshot older than 30 days. A reinstalled server finding chunks
  on the disk takes the datastore over (`--reuse-datastore`), it never empties it.
- **Identities** (one per client, *Clients* below): `doku-lab@pbs` and its token `doku-lab@pbs!pve`, `DatastoreBackup`
  on `/datastore/main/doku-lab` for both (a token's rights are the intersection; it covers the restore test's namespace
  below it; no right on the rest of the datastore, no prune, no removal). The token's secret is printed once by PBS, written by the role to
  `.local/pbs/new-secrets.env` on the workstation, put into Phase `/pbs` by `make pbs-configure` and the file removed.
  Tokens are generated last (after the jobs and the realm), then granted their rights; if anything fails after
  a token was generated, its secret is still written to that file before the run stops, and `make pbs-configure` stores
  it even when the playbook failed (the file stays if storing fails). Before anything is generated the role checks that
  the run has `/pbs` loaded and that no earlier run left unstored secrets in the file. A token that exists while the
  store holds no secret for it (said explicitly: `stored: false` when `PBS_DOKU_LAB_TOKEN_SECRET` is not in the run's
  environment) is replaced and the plan says so; afterwards the cluster needs the new secret
  (`make pbs-proxmox-apply … PBS_PROXMOX_SET_PASSWORD=yes`).
  `metrics@pbs!exporter` has `Audit` on `/`; its secret stays on the server (`/etc/pbs-exporter/env`), replaced if lost.
  `root@pam` is never touched by the role.
- **Sign-in** (ADR-017): realm `authentik` (OpenID Connect, client `pbs`, `preferred_username`, autocreate); blueprint
  `services/authentik/blueprints/homelab-pbs.yaml`, open to `homelab-admins`. PBS has no group claim: a person signing in
  for the first time has no rights until root grants them (`pbs_admins: [<username>@authentik]` in the role's variables,
  or `proxmox-backup-manager acl update / Admin --auth-id <username>@authentik`). Root keeps its password. Without
  `SSO_PBS_CLIENT_SECRET` in the environment (`/authentik` not loaded, e.g. while the store itself is being recovered)
  the realm is left as it is with a warning, and root@pam (password, SSH key) is the way in.
- **Notifications**: none sent by PBS; its exporter's metrics are the alerts (*Monitoring and alerts*).
- **Exporter**: pbs-exporter 0.11.0 (checksum pinned, Renovate) on port 10019, readable only by
  `infra-observability-01` (nftables table `homelab`).

All PBS objects go through `files/pbs-apply.py` on the server: created when missing, updated when a managed key differs,
never removed; `PBS_ANSIBLE_ARGS=--check` lists the actions without changing anything.

## The cluster side

`services/pbs/backup-jobs.yaml` declares what the cluster has: storage `pbs` (namespace `doku-lab`, all nodes),
`pbs-restore-test` (namespace `doku-lab/restore-test`, pve-lab only) and `pbs-k3s` (namespace `doku-lab/k3s`, all
nodes; under `storages`), all `keep-all=1` (retention is the server's prune job per namespace), encrypted with the same
key, with the same identity, and the three jobs (`pbs-k3s-weekly` writes to `pbs-k3s`, the others to `pbs`). A storage
of `storages` must be below the client's namespace, and the role's `pbs_namespace_prune` must name the same namespace
(`tests/pbs.py`). `scripts/pbs-proxmox.py` compares the cluster with it and reconciles (ADR-024 item 2):

| Command | Identity | What runs | Writes |
|---|---|---|---|
| `make pbs-proxmox-plan-api` | the existing automation token (`/pve-management`) | GET `/access/permissions`, `/storage`, `/cluster/backup` | nothing |
| `make pbs-proxmox-plan` | root on pve-management over the existing SSH access; root on PBS (key from `/pbs`) for the certificate | `pvesh get /storage`, `pvesh get /cluster/backup`; on PBS `proxmox-backup-manager cert info` or `openssl x509` | nothing |
| `make pbs-proxmox-apply` | the same SSH access, as the lead's controlled operation | `pvesm add pbs …`, `pvesm set …`, `pvesh create /cluster/backup …`, `pvesh set /cluster/backup/<id> …` and the reads above | storages, jobs |

No key, user, token or role is created on the cluster for this, and nothing is removed (no `pvesm remove`, no
`pvesh delete`); a job of the cluster not in the file is reported and left alone. `tests/pbs.py` fails if the script
runs anything else as root on the cluster.

**What the read-only plan needs** (read in the PVE 9 source, [reference](/docs/reference/external/proxmox-backup-server-4-2-unattended-installation-proxmox-ba)):
`Sys.Audit` on `/` (`GET /cluster/backup`, pve-manager `PVE/API2/Backup.pm`) and `Datastore.Audit` (or
`Datastore.AllocateSpace`) on `/storage/pbs`, `/storage/pbs-restore-test` and `/storage/pbs-k3s` (`GET /storage` lists only the storages
the caller may audit, pve-storage `PVE/API2/Storage/Config.pm`). The automation token `tofu@pve!mgmt` holds
`Sys.Audit` on `/nodes/pve-management` and `Datastore.Audit` on its image and disk storages only
([pve-management bootstrap](/docs/investigations/pve-management-bootstrap)), so today `make pbs-proxmox-plan-api`
stops and names the missing grants; `make pbs-proxmox-plan` over SSH is the plan until the operator grants them
(the role `PVEAuditor` on `/` would, read-only) or not. Writing jobs needs `Sys.Modify` on `/` (create and update),
which is why no token gets it.

The fingerprint is read on the server over SSH and must equal the certificate the server presents on 8007, otherwise
nothing is written (`plan-api` compares with the presented certificate only and says so). An existing storage of that
name that points at another server, datastore, user or namespace is refused, never repointed; a storage encrypted with
another key is refused (its backups would lose their key on the cluster). Every create or update of a storage writes
the token secret too (it cannot be read back); `PBS_PROXMOX_SET_PASSWORD=yes` writes it when nothing else differs.

**The jobs wait for the key.** Every job is listed as *held*, and nothing creates it, until all three hold:
1. every storage of the file (`pbs`, `pbs-restore-test`, `pbs-k3s`) shows the same key;
2. `.local/pbs/key-copies-verified.json` has, under that key's fingerprint:
   - a restore with the key recovered from a backup by a recovery copy of the master key (`make pbs-restore-test`);
   - the store's and the bundle's copies, whose key bytes equal the recovered key's (`make pbs-key-check`, `phase`
     with the store phase selected, `bundle` with the store recovery selected);
3. `.local/pbs/keys/master-private.pem` is gone: the workstation (VM 100) is backed up nightly by these jobs, so the
   master private key would go into PBS.

The plan also says whether the paper copy has been checked. The jobs are first created without it; from 7 days after
the first job existed (recorded once as `jobs_created_at` in the key's entry), every job change is held and plan and
apply exit 3 until the paper check is recorded. `PBS_PAPER_GATE=yes` holds them from the start (*Encryption and key
custody*). The storages, PBS itself and everything before them do not wait.

Where secrets travel: from the workstation, the token secret, the encryption key and the master public key go to
pve-management on SSH's standard input, one line each, never on a command line. There:
- the remote shell (`set -eu; umask 077`) writes the key and the master public key into a temporary directory only
  root can read, removed when it exits;
- it pipes the token secret to `pvesm … --password`, given last and without a value;
- `pvesm` reads `--encryption-key` and `--master-pubkey` as file names (pve-storage `PVE/CLI/pvesm.pm`), and a bare
  `--password` from standard input when that is not a terminal (pve-common `PVE/JSONSchema.pm` `get_options`,
  `PVE/PTY.pm` `read_password`).

So no value is in `/proc/<pid>/cmdline`, which every local account of a default Proxmox VE host can read (pveproxy runs
as `www-data`). The restore test's temporary storage on pve-lab is added the same way. `tests/pbs.py` runs the remote
command for real against a fake `pvesm` and checks the arguments it receives.

`pvesm` reading the bare `--password` from a pipe has not been seen on a live host yet. If it prompts instead, the
apply fails with nothing written; there is no fallback to an argument. Proxmox VE keeps them under `/etc/pve/priv/storage/` (`pbs.pw`, `pbs.enc`, `pbs.master.pem`, root
only). On PBS, the OpenID client secret reaches `pbs-apply` through its environment and `proxmox-backup-manager openid
create|update` as an argument; generated token secrets are printed by `proxmox-backup-manager` to the helper, which
returns them to Ansible (`no_log`). The secret store's values reach the workstation's commands through
`scripts/secrets.py run` (environment), the root SSH key through a mode-0600 file removed after each run.

### Clients

Each backup client is an entry of `clients` in `services/pbs/pbs.yaml`: user `<name>@pbs`, token `<token>`, a namespace,
the hosts it may be registered from, and the names of its token secret and encryption key in `/pbs`. The role creates,
per entry, the user, the token, the namespace, `DatastoreBackup` on `/datastore/main/<namespace>` for both (back up and
read back its own backups; no prune, no removal) and a prune job for that namespace (`max-depth 0`). Today there is one
entry, `doku-lab`: pve-management is a member of the cluster, so the cluster's identity covers it.

A standalone Proxmox host (not in doku-lab) gets its own identity without code changes:
1. add an entry to `clients` (its `name`, `token`, `namespace`, `hosts: [<its address>]`, `store_as`,
   `encryption_key_as`);
2. copy `services/pbs/backup-jobs.yaml` to `services/pbs/backup-jobs-<name>.yaml` with `client: <name>`, its own storage
   ids and its guests;
3. `make pbs-keys` (its key; the master key is shared), `make pbs-configure`, then
   `.venv/bin/python scripts/pbs-proxmox.py plan|apply --file services/pbs/backup-jobs-<name>.yaml` with
   `PBS_PROXMOX_HOST=<its address>` (the script refuses any other host for that client).

**Not supported yet for a standalone client: the restore test and key drill.** `scripts/pbs-restore-test.py` is the
cluster's (pve-lab, disposable VMs 901-904, storage `pbs-restore-test`). So the jobs of a standalone client's encrypted
storage stay held, with no drill recorded for its key, until the test is made client-aware (follow-up). That stop is
deliberate: an encrypted client whose key recovery was never exercised gets no jobs.

**Which host the operator's "standalone management host" means** is read as pve-management (192.168.0.10), a cluster
member that the cluster's identity covers (ADR-024 item 4). If mgmt-control-01 (VM 100, the workstation) was meant: it
is a guest of the cluster, backed up by `pbs-recovery-daily` under the cluster's identity. A separate identity for it
would need a file-level client (proxmox-backup-client on the VM), which this change does not build.

### Encryption and key custody

Every backup is encrypted on the client (AES-256-GCM) with the client's key, and carries that key encrypted to the
master RSA key (`rsa-encrypted.key` in each snapshot). PBS only stores ciphertext; the server never holds a key.

| Copy | Where | Depends on |
|---|---|---|
| The client's key (in use) | the cluster, `/etc/pve/priv/storage/pbs.enc` and `pbs-restore-test.enc` (root only) | the cluster |
| Store copy | Phase `/pbs`, `PBS_DOKU_LAB_ENCRYPTION_KEY` | Phase, a guest backed up here |
| Bundle copy | the recovery bundle (`/pbs` is a bootstrap path), age-encrypted, off the machine | the age identity only |
| Master private key | the bundle's PBS companion (`make pbs-recovery-export`), passphrase-protected | the age identity and the passphrase |
| Master private key on paper | `proxmox-backup-client key paperkey` printout, kept by the operator | the passphrase |
| Master passphrase | the operator: a long passphrase (for example six or more random words), kept **apart** from the paper copy, never in the same envelope or place; where is the operator's choice (a password manager outside the homelab, not Vaultwarden, which is backed up here) | nothing here |
| Master public key | Phase `/pbs`, `PBS_MASTER_PUBKEY`; on the cluster `pbs.master.pem` | nothing secret |

The paper copy and its passphrase recover the key from any backup, with nothing of Phase, PBS, Garage, the bundle or
the cluster: that is the independent path. Paper and passphrase together *are* the master key, in the same house as
the NAS: keep them apart. The master private key never exists on PBS or on a Proxmox host. It is in `.local/pbs/keys/`
only between `make pbs-keys` and step 11, and the jobs are not created while it is there: the workstation (VM 100) is
in `pbs-recovery-daily`, and its backup would carry the master key into PBS.

`make pbs-keys` makes what `/pbs` lacks (never a second master key, never a replaced key) with proxmox-backup-client in
the assistant's pinned container (`key create --kdf none`, `key create-master-key`, `key paperkey --output-format text`)
and stores the key and the public half under `/pbs`. Its working directories are in `$XDG_RUNTIME_DIR` (memory) when
the session has one; a run killed between the import and the cleanup leaves one, which the next run (or `make
pbs-key-sweep`) removes.

**Printing the paper copy.** `lp` sends the file to the CUPS spool (`/var/spool/cups`, which keeps job files after
printing by default) and over the LAN to the printer. Prefer copying `master-paperkey.txt` to a USB stick and printing
it from the printer's own USB port, or from a machine that is not on the network; then delete it from the stick. If `lp`
is used anyway: `cancel -a -x` afterwards, and check that `/var/spool/cups` holds no `d*` file. The printout has the PEM
lines numbered (`NN: …`) in blocks of five, each block followed by a QR code of its lines.

**The key check.** `make pbs-key-check PBS_KEY_COPY=phase|bundle PBS_RECOVERY_FILE=<companion .tar.age>` decrypts the
companion's master key with the bundle's age identity (`DOKU_SECRETS_AGE_IDENTITY`, else `AGE_IDENTITY_FILE`) into a
directory in memory that is removed when the target ends, also on failure or interrupt. The record names the master
key's source from how it was given, not from a variable: `companion` only from `PBS_RECOVERY_FILE`, `paper` for
`PBS_MASTER_KEY_FILE`; the jobs require a `companion` check. It then fetches `rsa-encrypted.key` from the restore
test's newest backup, decrypts it with that master key (it asks for the passphrase), and requires:
- the recovered key's fingerprint equal to **both** storages' `encryption-key` (Proxmox VE sets it to the key's
  fingerprint);
- the recovered key's **bytes** (`data`, both `--kdf none`) equal to the copy's: the fingerprint is a label stored
  beside the key, which a mangled copy keeps;
- the copy's label matching the active store, read from `.local/secret-store` as `scripts/secrets.py` reads it:
  `phase` with `phase`, `bundle` with `recovery`. Otherwise Phase's copy could be recorded as the bundle's;
- a master key that is not the original in `.local/pbs/keys` (refused, also through a link), so the recovery copy is
  what is exercised.

Only then it records the copy, under the key's fingerprint (other keys' entries are kept), in
`.local/pbs/key-copies-verified.json`.

**The paper path: a hold after a week.** On another machine than the workstation:
1. scan the QR codes or retype the lines;
2. drop the numbering (`sed -E 's/^ *[0-9]+: //'`) and save the result as `master-private.pem`;
3. check it opens with the passphrase: `openssl pkey -in master-private.pem -noout`;
4. copy it to a USB stick and run `make pbs-key-check PBS_KEY_COPY=phase PBS_MASTER_KEY_FILE=/media/<stick>/master-private.pem`
   (recorded as `paper`: a file given as `PBS_MASTER_KEY_FILE` always is);
5. delete the file.

The record then holds `master_key_checks.paper`; until it does, every plan prints "paper copy of the master key: NOT
verified yet" with the date from which job changes are held (7 days after `jobs_created_at`, the first time an apply
saw the jobs on the cluster). From then on the line reads "HOLD: …", job changes are held and plan and apply exit 3:
the jobs already on the cluster keep running, nothing about them can change until the check is recorded.
`PBS_PAPER_GATE=yes` (default off) makes it a gate from the start. A safety fix during the hold (a destroyed guest
dropped from a job, a schedule moved): `PBS_PAPER_HOLD_OVERRIDE="<reason>"` on plan and apply lets job **updates**
through, never creates; the apply prints the reason and records it, with the date and the jobs, under
`paper_hold_overrides` in the key's entry. Record each use in TASK-066. The jobs do not wait for it by default, for three
reasons:
- no guest has had a backup since November;
- the companion check already proves the key can be recovered without the cluster and without Phase;
- retyping some 50 lines can take days, which is no reason to leave the workstation and Phase without backups.

**Until it is done, the paper path is unverified**: a misprint would be found only when the paper is the last copy left.
Do it within the first week and record it in TASK-066 (with the date of the first job, `jobs_created_at`).

**What the client cannot do, and can.** The cluster's token has `DatastoreBackup` on its namespace: back up, and read
its own backups; no prune and no removal. `make pbs-forget-check` asks PBS, as that token, to forget the restore test's
newest snapshot, then a snapshot that cannot exist (`ct/0/2000-01-01T00:00:00Z`) in each other namespace the cluster
writes to (`doku-lab`, `doku-lab/k3s`), and passes only on PBS's 403 for every one. PBS checks the namespace's
`Datastore.Modify` or `Datastore.Prune` before it looks the snapshot up (proxmox-backup `delete_snapshot`, read in the
source, not verified live), so a token with too many rights gets "not found" there and nothing real is at risk. The
k3s namespace has no ACL entry of its own: the client's `DatastoreBackup` on `/datastore/main/doku-lab` propagates to
it, as to the restore test's. Check once, as root on PBS, that `proxmox-backup-manager acl list` shows the token's ACL
at `/datastore/main/doku-lab` with propagate, and nothing more for it on a child namespace or elsewhere. It can still fill the datastore, or back up often enough to push older
snapshots out of the keep-last and daily windows; server-side retention does not stop a compromised client from that.
The real defence is the second copy (follow-up, *Recovery*).

**Key recovery, written out** (what the drill does, by hand on any Debian 13 with `proxmox-backup-client`):
```sh
export PBS_REPOSITORY='doku-lab@pbs!pve@192.168.0.15:main' PBS_PASSWORD=<token secret> PBS_FINGERPRINT=<server fingerprint>
proxmox-backup-client snapshot list --ns doku-lab                     # pick a snapshot, e.g. vm/100/2026-…Z
proxmox-backup-client restore vm/100/<time> rsa-encrypted.key rsa-encrypted.key --ns doku-lab
proxmox-backup-client key import-with-master-key recovered.json --master-keyfile master-private.pem \
  --encrypted-keyfile rsa-encrypted.key --kdf none                   # asks for the master passphrase
proxmox-backup-client key show recovered.json                         # its fingerprint is the storage's encryption-key
# on a (rebuilt) cluster: pvesm reads the key from a file; a root-only temporary one, removed afterwards
ssh root@192.168.0.10 'set -eu; umask 077; d=$(mktemp -d -p /run); trap "rm -rf $d" EXIT; trap "exit 129" HUP INT TERM; cat > "$d/key.json"; pvesm set pbs --encryption-key "$d/key.json"' < recovered.json
```
Without the token secret (Phase and the bundle both lost), root@pam on PBS can read the snapshot instead
(`PBS_REPOSITORY=root@pam@192.168.0.15:main`, the root password from the paper or a rebuilt server's own).

### Coverage

| Job | Schedule | Guests | Provisioned |
|---|---|---|---|
| `pbs-recovery-daily` | daily 01:30 | 100 mgmt-control-01 (holds the only state of pve-management-control), 302 deploy-runner-01, 306/307 ts-router-01/02, 308 mgmt-secrets-01, 309 mgmt-vault-01, 350 storage-01, 354 infra-identity-01, 355 infra-observability-01, 361/362/363 pg-01..03, 370/371 dns-01/02, 372/373 infra-edge-01/02, 390 home-assistant-01 | 841 GiB (17 guests; 421 GiB of boot disks, plus the data disks of pg-01..03 and storage-01) |
| `pbs-media-daily` | daily 03:00 | 381 jellyfin, 382 seerr, 383 radarr, 384 sonarr, 385 prowlarr | 64 GiB, 10.7 GiB used |
| `pbs-k3s-weekly` | Sunday 02:30 | 310/311/312 k3s-server-01..03 (rebuilt from Git and PostgreSQL; a weekly image shortens a full-cluster recovery) | 192 GiB |
| excluded | | 303 ci-runner-01 (rebuilt from code, caches only); 501 w11-game, 502 w11-dev, 700 w10-d2services, 701 w10-d2farmers: stopped Windows VMs, 788 GiB provisioned on a 500 GiB datastore, the operator's own; a one-off `vzdump` when one is needed | 836 GiB |

`tests/pbs.py` fails when a guest of the 30 is missing, listed twice, or excluded without a reason.

### Datastore estimate

`make pbs-capacity` (`scripts/pbs-capacity.py`, read-only, with the automation token, which holds `VM.Audit` and
`VM.GuestAgent.Audit` on `/vms`; store path `/pve-management` holds the token, and the target defaults the endpoint to
pve-management's, `MGMT_ENDPOINT`, unless `PROXMOX_VE_ENDPOINT` is set) reads every guest from `/cluster/resources`, each listed guest's configuration
(`/nodes/<node>/<qemu|lxc>/<vmid>/config`), a running VM's file-system use from its guest agent (`agent/get-fsinfo`),
joins them with `services/pbs/backup-jobs.yaml`, and prints per node and in total the allocated and used disk, per job
the guests, used GiB, retention, snapshots kept and stored GiB at each rate, a first-backup estimate, the retention
arithmetic, its assumptions, and any guest the file does not list.

The model, so the numbers can be checked (the script prints it too):
- **Allocation** is every disk a backup includes, from the configuration: `/cluster/resources` `maxdisk` is a VM's boot
  disk only, and pg-01..03 (40 GiB data disks) and storage-01 (300 GiB) have a second one. CD-ROMs and disks marked
  `backup=0` are left out (and listed); a container's mount points count only with `backup=1`. A guest whose
  configuration cannot be read counts with `maxdisk` and is named.
- **First backup** is at most what vzdump reads (PBS stores a chunk once and skips zero blocks). A VM's agent figure
  counts only when each backed-up data disk is matched in the agent's answer by its serial (`serial=`, or QEMU's
  default `drive-<key>` for SCSI; virtio-blk, IDE and SATA without `serial=` cannot be matched), its file systems cover
  at least 90% of it, and it has `discard=on`. Counting disks proves nothing: the agent lists partitions (`/` and
  `/boot/efi` of one disk), and a mounted disk marked `backup=0` could stand in for a raw one. `discard=on` is
  necessary but not sufficient: the guest must also trim (Debian and Ubuntu enable `fstrim.timer` by default; check
  it on others). Where the use is unknown (a stopped VM, no agent answer, a disk not matched or partly covered, no
  `discard=on`, a container's mount point) it counts at its allocation in the upper bound, with the reason per VM. No
  credit for compression. No verdict either while a guest's configuration could not be read.
- **Retention stacks.** PBS applies keep-last, -hourly, -daily, -weekly, -monthly, -yearly in that order, and "the next
  option does not take care of already covered backups. It will only consider older backups" (PBS documentation,
  *Prune*; the prune simulator shows the same). With keep-last 3, daily 7, weekly 4, monthly 3 a daily job keeps about
  17 snapshots, the oldest about four months old; a weekly job as many (keep-daily keeps seven more weekly snapshots,
  one per day it ran). With the chosen keep-last 3, daily 7, weekly 3, monthly 1: **14 snapshots, the oldest about
  61 days old**. Each job's retention is its namespace's prune job (`--prune` overrides it for a what-if). The script reproduces PBS's selection (`prune_keep`, tested against those rules) on a
  simulated year of each schedule and takes the worst day.
- Each kept snapshot adds the chunks changed since the next older kept one, `min(1, rate × days)` of the guest, and
  garbage collection (weekly, with a one-day grace) leaves up to 8 more days of changes stored.

**Measured (checklist step 0, 2026-12-05).** Every guest's use was known, so the script gave verdicts:

| Node | Guests | Allocated GiB | Used GiB |
|---|---:|---:|---:|
| pve-compute | 6 | 486.0 | 46.2 |
| pve-core | 5 | 148.0 | 36.7 |
| pve-infra | 6 | 70.0 | 11.7 |
| pve-lab | 4 | 156.0 | 33.4 |
| pve-management | 4 | 240.0 | 74.9 |
| **total** | **25** | **1,100.0** | **202.9** |

First backup 202.9 GiB (41 % of 500). With the first retention (keep-last 3, daily 7, weekly 4, monthly 3, the k3s
servers in the cluster's namespace): 527.5 GiB at 1 %/day, 852.2 at 2 %, 1,478.3 at 5 %: **does not fit at any rate**.

**The split by job was derived, not measured.** That measurement printed totals only. With the model's factors (daily
job 2.37, 3.74, 6.25 at 1, 2 and 5 %/day; weekly job 2.97, 4.94, 8.95), the three totals give the same split to
±0.1 GiB: about **77.8 GiB in the weekly k3s job and 125.1 GiB in the daily jobs**. `make pbs-capacity` now prints and
writes (`--json`) the used GiB per job, so the next measurement states it.

**Rule for the default retention.** The longest history whose modelled worst day at 2 %/day stays under the 80 % alert
(400 GiB) for the measured 202.9 GiB, with at least keep-daily 7 and keep-weekly 2; at equal modelled size and history,
**the fewest daily-spaced snapshots** (the lead's decision, 2026-12-05: the model charges only the oldest snapshot's
age, but a block a guest rewrites every day is stored once per daily-spaced snapshot, which the model cannot see; with
1.1 GiB of modelled margin, fewer daily snapshots is the safer side). Both adjustments below apply first (keep-monthly 1; the k3s servers in `doku-lab/k3s` with keep-last 2: 2
snapshots, the oldest 7 days, factors 1.15, 1.30, 1.75). Stored size depends almost only on the oldest snapshot's age:
`125.1 × (1 + 0.02 × (age + 8)) + 77.8 × 1.30 ≤ 400` gives an age of about 61 days. Candidates (daily jobs' retention;
the k3s job keep-last 2 unless said; GiB on the worst day):

| Retention of the daily jobs (last/daily/weekly/monthly) | Snapshots (daily-spaced) | Oldest | 1 %/day | 2 %/day | 5 %/day |
|---|---:|---:|---:|---:|---:|
| 3/7/4/3, k3s in the same namespace (the first) | 17 (10) | 129 d | 527.6 | 852.2 | 1,478.2 |
| 3/7/4/1, k3s in the same namespace (adjustment 1 only) | 15 (10) | 68 d | 402.2 | 601.6 | 1,072.4 |
| 3/7/4/1 (adjustments 1 and 2) | 15 (10) | 68 d | 309.6 | 416.4 | 667.8 |
| 3/14/3/1 | 21 (17) | 68 d | 309.6 | 416.4 | 667.8 |
| **3/7/3/1 (chosen)** | **14 (10)** | **61 d** | **300.9** | **398.9** | **624.0** |
| 3/14/2/1 (the alternative: same size and history, 17 daily-spaced snapshots) | 20 (17) | 61 d | 300.9 | 398.9 | 624.0 |
| 0/7/3/1 | 11 (7) | 58 d | 297.1 | 391.4 | 605.3 |
| 3/7/2/1 | 13 (10) | 54 d | 292.1 | 381.4 | 580.3 |
| 0/7/2/0 (the floor of the rule) | 9 (7) | 20 d | 249.6 | 296.3 | 436.4 |

Searched: keep-last 0 to 3, keep-daily 7, 10 and 14, keep-weekly 2 to 8, keep-monthly 0 to 3; no candidate of that grid
under 400 GiB keeps more than 61 days. A longer keep-daily (21 or more) at the same 61 days was not searched; it would
only add daily-spaced snapshots inside the same history, which the tie-break refuses. 3/14/2/1 was first chosen ("most
snapshots" as the tie-break) and replaced the same day. The role sets **keep-last 3, keep-daily 7, keep-weekly 3, keep-monthly 1**
(`pbs_prune`) and **keep-last 2** for `doku-lab/k3s` (`pbs_namespace_prune`); `tests/pbs.py` recomputes 398.9 GiB.

**The margin is 1.1 GiB under the 80 % alert**, in a model that takes no credit for compression nor for deduplication
across guests (the 25 guests share many identical blocks: the same Debian images, the three k3s servers, the three
PostgreSQL VMs). At 1 %/day it is 300.9 GiB (60 %); at 5 %/day nothing with keep-daily 7 and keep-weekly 2 fits (the
floor is 436.4 GiB). So the 80 % alert is expected to be the first signal if the guests change more than modelled. The
real ratio is measured after two weeks: `pbs_used / pbs_size` in Grafana, and the datastore's deduplication factor
in PBS's summary; with it, rerun the what-if (below) and lengthen or shorten the history.

**What-if without the cluster.** Save a measurement once (`scripts/secrets.py run /pve-management -- make pbs-capacity
PBS_CAPACITY_ARGS=--json > .local/pbs/capacity.json`, after `mkdir -p .local/pbs`: per node and per job with each job's
VMIDs, and per guest only the VMIDs whose use is unknown, the disks left out and any undeclared guest with its size; it
stays in `.local/`, never in Git), then `make pbs-capacity PBS_CAPACITY_JSON=.local/pbs/capacity.json PBS_CAPACITY_ARGS="--prune
keep-last=3,keep-daily=7,keep-weekly=3,keep-monthly=1 --prune pbs-k3s-weekly:keep-last=2"`: `--prune` sets every job's
retention, `<job>:` one job's, `--datastore-gib` the size. The saved file records each job's VMIDs as
declared when measured: once `backup-jobs.yaml` adds, removes or moves a guest or a job, `--from-json` refuses it
("measure again").

**If it stops fitting** (the 80 % alert, or a remeasured ratio worse than modelled), the remaining options, for the
operator to choose:
1. **a shorter history**: the candidates above (keep-weekly 2 and keep-monthly 0: 20 days, 296.3 GiB at 2 %/day);
2. **exclude named guests** (`excluded` in `services/pbs/backup-jobs.yaml`, with the reason): the largest used share is
   pve-management's (74.9 GiB, VM 100 and VM 390 among them);
3. **grow the zvol**: `backup-pool` has 899 GiB, 730 already reserved or capped (TASK-065), so at most about 169 GiB
   more, which leaves the pool without headroom. Since 2026-12-06 Garage's datasets are on `fast-pool`: 600 GiB are
   reserved or capped, about 299 GiB could be added once the kept copy `backup-pool/garage` is removed; the pool was
   SUSPENDED after an I/O fault that day (cleared, scrub clean) and may fail again.

The adjustments applied (2026-12-05):
1. **keep-monthly 3 → 1** (`pbs_prune` in the role): about a third less stored (daily job 3.74 → 2.52 at 2 %/day);
2. **the k3s servers in a namespace of their own** (they are rebuilt from Git and PostgreSQL). A prune job is per
   namespace, so `pbs-k3s-weekly` writing to the cluster's namespace got keep-daily applied to its weekly snapshots (17
   of them, about six months). Now: namespace `doku-lab/k3s` with its own prune job (keep-last 2, `main-k3s`), storage
   `pbs-k3s` and the job pointed at it; the alerts select the k3s servers by that namespace.

The Windows VMs stay excluded whatever the numbers. After two weeks, measure instead of estimating: `pbs_used /
pbs_size` in Grafana, and the deduplication factor PBS shows for the datastore.

## Monitoring and alerts

Nothing posts to Alertmanager from outside the observability VM (ADR-024 item 5): every signal comes through a path
that already exists.

- **PBS itself**: `services/observability/infrastructure.alloy` scrapes the exporter (job `pbs`, allow-listed metrics)
  and `services/observability/alerts.yml` group `backups` raises `PBSDown` (critical, 10 min), `PBSDatastoreAbove80`
  (warning), `PBSDatastoreAbove90` (critical), `PBSJobFailed` (the last run of a garbage collection, prune, verify or
  sync job failed), `PBSBackupMissing` (a daily-job guest without a backup for 36 h; every namespace but
  `doku-lab/restore-test` and `doku-lab/k3s`), `PBSWeeklyBackupMissing` (k3s servers, 8 days, namespace `doku-lab/k3s`)
  and `PBSWeeklyBackupSeriesMissing` (fewer than the 3 declared k3s servers have a series in `doku-lab/k3s` for 8 days:
  the weekly job deleted, disabled or never successful, or the exporter labels the namespace otherwise). The rules
  select by the exporter's `namespace` label, assumed to be the full path (`doku-lab/k3s`): after the first Sunday run,
  confirm it for VMIDs 310 to 312 (checklist step 15).
- **The cluster's backups**: vzdump writes `ERROR: Backup of VM <id> failed - <reason>` (and `ERROR: Backup job failed`)
  to the node's journal (verified in pve-manager and pve-guest-common), which Alloy ships to Loki from every Proxmox host;
  Loki's ruler (`services/observability/log-alerts.yml`) raises `ProxmoxBackupFailed` within about two minutes.
  `PBSBackupMissing` stays the backstop (a job that never ran writes no error).

`make pbs-alert-check` proves both routes end in Discord (checklist step 12). The Homepage card `pbs-service` shows
whether the interface answers.

## Restore test and key-recovery drill

`make pbs-restore-test PBS_RESTORE_TEST_APPROVED=yes PBS_RESTORE_SOURCE=90N PBS_RECOVERY_FILE=<companion .tar.age>`
(or `PBS_MASTER_KEY_FILE=<rebuilt from the paper>`; never the original in `.local/pbs/keys`, which is refused)
(`scripts/pbs-restore-test.py`), with a disposable VM running (`make disposable-vm-up`, [guide](/docs/guides/disposable-vm)).
The cluster's client only (*Clients*):

1. writes a random marker into the disposable VM through its guest agent;
2. backs it up to `pbs-restore-test` (namespace `doku-lab/restore-test`, encrypted);
3. integrity: `proxmox-backup-manager verify main --ns doku-lab/restore-test` on the server, then the snapshot's
   verification state must be `ok` as the cluster lists it;
4. key drill: fetches the backup's `rsa-encrypted.key`, decrypts it with the master key's recovery copy (asks for the
   passphrase), requires its fingerprint to equal the storage's, and adds a temporary storage `pbs-key-drill` (pve-lab
   only, same server, datastore, identity and namespace) holding only that recovered key, added with the key as a file
   and the token secret on standard input (*The cluster side*);
5. restores from `pbs-key-drill` as VMID 999 `pbs-restore-test` on pve-lab (`--unique`, network card `link_down=1`: the
   copy has the source's address), boots it, waits for its agent, reads the marker back and compares;
6. removes the copy (only VMID 999, only if this run created it and it carries the copy's or the source's name) and the
   temporary storage (only `pbs-key-drill`, only if this run added it; its key file goes with it).

It prints one JSON result (checks `backup`, `verify`, `key_recovered`, `restore`, `boot`, `marker`, `cleanup`,
`drill_storage`) to record as the task's evidence, and records the passed drill, with the master key's source
(`companion` or `paper`), under the key's fingerprint in `.local/pbs/key-copies-verified.json`.
Exit 0 passed, 2 refused (source not 901-904 or not running, 999 or `pbs-key-drill` exists, no master key copy or token
secret, the original master key given), 4 a check failed, 1 a tool failed. Root commands on pve-lab: `vzdump`, `qmrestore`, `qm` on 901-904 and 999,
`pvesm add|remove pbs-key-drill`. Run it after every PBS upgrade and at least monthly; a full-size restore of a real
guest is a separate, manual exercise.

## Recovery

What must exist outside PBS, and where it lives:

| Item | Where | Why it is enough |
|---|---|---|
| The way to rebuild the server | Git (this guide's files) | VM file, ISO preparation, role, jobs |
| Root password, root SSH key, the cluster's token secret, the encryption key, the master public key | Phase `/pbs` **and the recovery bundle** (`/pbs` is a bootstrap path, ADR-024 item 4) | Phase is a guest backed up here: rebuilding PBS or reading a backup must not need Phase |
| Master private key (passphrase-protected) and the newest configuration archive | the bundle's PBS companion `pbs-recovery-<date>.tar.age` (`make pbs-recovery-export`, same age recipients, next to the bundle) | the configuration archive holds secrets: never in Git, Plane, CI artifacts, logs or public documentation |
| Master private key on paper, and its passphrase | the operator | independent of every service here |
| Authentik client secret | Phase `/authentik` | not needed to rebuild: without it the sign-in realm is left alone and root@pam is the way in |
| The chunks | the zvol `backup-pool/pbs-datastore` | survives a lost system disk (`fast-pool`, another disk); the single USB disk is the open risk below |

**The bundle change** (decided, ADR-024 item 4): `doku-secrets.toml` lists `/pbs` in `bootstrap_paths`. The same default
in `scripts/secrets.py` and the expected tuple in `tests/secrets.py` (`cli_settings()` compares them with the file) are
the lead's to change in the same commit (this worker's account may not open them); then
`scripts/secrets.py recovery-export` (with `AGE_RECIPIENTS_FILE`) writes a bundle that holds `/pbs`, and
`make pbs-recovery-export` writes its PBS companion. Both are copied off the machine together.

Which case needs what:

- **Phase lost, PBS running**: the cluster keeps its own copies of the token secret and the key
  (`/etc/pve/priv/storage/pbs.pw`, `pbs.enc`): restore `mgmt-secrets-01` (VM 308) from the cluster (*Backup* of the VM,
  or `qmrestore` on its node) without Phase. Nothing here needs the store.
- **PBS system disk lost, Phase running** (the datastore zvol intact): recreate `fast-pool/vms/pbs-os` (TASK-065), then
  checklist steps 2 to 9. The role finds the labelled XFS on the datastore disk, mounts it and takes the datastore over
  without emptying it (`--reuse-datastore`). The tokens are gone with `/etc/proxmox-backup`: the role generates new ones
  and `make pbs-configure` stores them; then `make pbs-proxmox-apply … PBS_PROXMOX_SET_PASSWORD=yes` writes the new
  fingerprint and secret to both storages. The key is unchanged (the cluster and `/pbs` hold it).
- **PBS system disk and Phase both lost**: the same steps with the recovery bundle as the store (`/pbs` from the bundle,
  as the handoff describes for Phase itself; `/truenas` is not in the bundle: do the TrueNAS steps 3 to 5 in its
  interface with the values of `services/truenas/vms/pbs.yaml`). `make pbs-configure` runs without `/authentik` (the
  realm is left alone); the new token secret cannot be stored in the bundle, so it stays in `.local/pbs/new-secrets.env`
  (the target says so and keeps the file). `make pbs-proxmox-apply` takes it from that file while it exists (newer than
  any store), so the cluster gets the new one; restore Phase from the storage `pbs`, then store it:
  ```sh
  scripts/secrets.py run /pbs -- make pbs-proxmox-apply PBS_PROXMOX_APPROVED=yes PBS_PROXMOX_SET_PASSWORD=yes  # recovery store selected
  # restore VM 308 (Phase) from the storage pbs; select Phase again as the store, then:
  scripts/secrets.py set /pbs < .local/pbs/new-secrets.env && rm -f .local/pbs/new-secrets.env
  ```
- **The cluster lost as well (key files gone), Phase and the bundle lost**: rebuild a node, then recover the key with the
  paper master key and its passphrase from any snapshot (*Key recovery, written out* above, as root@pam on PBS), write it
  to the new storage with `pvesm set pbs --encryption-key <file>` (as written out there), and restore Phase first.
- **The key itself replaced or lost on the cluster**: never replace it by hand while backups made with it are kept;
  `pbs-proxmox.py` refuses a storage whose key differs from `/pbs`.

**Open risk**: one USB disk holds every backup (it was SUSPENDED by an I/O fault on 2026-12-06, cleared, scrub clean;
the operator expects it may fail again); a second copy (another disk on the NAS, or a PBS sync job to Garage, the
data already encrypted by the clients) is follow-up work.

## Service integration

| Integration | State |
|---|---|
| Homepage card and health | `pbs-service` (Infrastructure), `HEALTH_CARDS`, `sources.json` check of `https://192.168.0.15:8007/` |
| DNS, TLS, route | `pbs.doku-lab.net` → edge pair (existing answer), route LAN only, backend certificate self-signed (`tls: insecure`); the cluster pins the fingerprint |
| Authentication | blueprint `homelab-pbs`, `PBS` in `AUTHENTIK_CLIENTS`, `tests/authentik.py`, `scripts/sso-check.py pbs`; root@pam kept |
| Credentials | Phase `/pbs`, `/authentik` |
| Data services | none (PBS keeps its own configuration files; no database, cache or object store) |
| NetBox | VM `pbs` on cluster `truenas`, `192.168.0.15/24`: status `offline` → `active` after deployment (checklist step 12) |
| Monitoring and alerting | exporter and seven metric alerts; `ProxmoxBackupFailed` from the hosts' journals (Loki ruler); no inbound port |
| Backup and recovery | the section above |
| Renovate | `pbs_exporter_version` annotated; the ISO and the assistant's version are bumped by hand with their checksums |

## Runbook

- **A backup job failed** (Discord `PBSJobFailed`, or `ProxmoxBackupFailed` for the cluster's `vzdump`): the task log on pve-management
  (*Datacenter → Backup*, or `pvesh get /cluster/tasks`) and on PBS (*Tasks*). Datastore full → run the prune job now
  (*Datastore main → Prune & GC Jobs → Run now*), then `proxmox-backup-manager garbage-collection start main`.
- **PBSDown**: the VM in TrueNAS (*Virtualization*); its console; `systemctl status proxmox-backup-proxy`. If the
  datastore is not mounted, `findmnt /mnt/datastore/main` and the disk in TrueNAS.
- **Verify failed**: the snapshot shows *failed* in the datastore view; the next backup of that guest writes the bad
  chunks again. Run `proxmox-backup-manager verify main` after it; a repeated failure points at the USB disk (TrueNAS pool
  status, scrub).
- **Certificate renewed or server rebuilt**: `make pbs-proxmox-plan` shows the fingerprint change; apply it.
- **Upgrade**: `apt full-upgrade` on PBS within 4.x (the role refuses another major version), then the restore test.

## Deployment checklist (the lead, in order)

Prerequisites: this change merged, with the `scripts/secrets.py` default and `tests/secrets.py` updated for `/pbs`
(*Recovery*). **Right after the merge, step 1's `make pbs-secrets`**: `/pbs` is now a bootstrap path, and
`scripts/secrets.py recovery-export` refuses while it is empty (the bundle already exported stays readable). TASK-065 applied (`make truenas-storage-apply`: zvols `fast-pool/vms/pbs-os` and
`backup-pool/pbs-datastore`, dataset `backup-pool/media` with `template/iso/` in it); no VM named `pbs` on TrueNAS, or
one deliberately adopted (step 3); Docker on the workstation; SSH as root to a Proxmox node (192.168.0.10) for the two copies (the workstation has no SSH access to TrueNAS);
the operator present for step 8 (the master passphrase, kept apart from the paper) with a printer, ideally one that
prints from a USB stick (*Encryption and key custody*); `age` and the bundle's age identity for step 11. The prepared ISO exists from step 2 until
step 4, on the workstation and on the NAS, and nowhere afterwards. Steps 1 to 7 and 10 do not wait for encryption; the
backup jobs (step 11) do.

```sh
# 0. Capacity, read-only (record the numbers in TASK-066; see "Datastore estimate"). The endpoint defaults to
#    pve-management's (MGMT_ENDPOINT); /pve-management holds only the token. Keep the --json result in .local/.
scripts/secrets.py run /pve-management -- make pbs-capacity
mkdir -p .local/pbs
scripts/secrets.py run /pve-management -- make pbs-capacity PBS_CAPACITY_ARGS=--json > .local/pbs/capacity.json
#    prints: a table per node, one line per job ("pbs-recovery-daily (daily, keep-last 3, keep-daily 7, …): 17 guests,
#    N GiB used; up to 14 snapshots, the oldest 61 days; stored … at 1%/day, …"), then (guests, allocated GiB from each guest's disks, used GiB known, use unknown counted at its
#    allocation), "first backup: L to H GiB … of a 500 GiB datastore (N% at most)", one "with retention, R%/day changed"
#    line per rate, then "assumptions:" (retention, factors per job, garbage collection, disks left out) and any guest
#    not declared. The verdict ("fits under the 80% alert" / "fits, above the 80% alert" / "does NOT fit") appears only
#    when every guest's use and disks are known; otherwise "no verdict: the use or the disks of some guests are
#    unknown", one "VM N: use unknown, <reason>" line each (not running, no agent answer, no file system on scsi1,
#    the file systems on scsi1 cover 40 of 100 GiB, virtio1 has no serial, no discard=on on scsi0). Without discard=on on the data disks there is no verdict: decide on the bounds. Above 400 GiB at 2%/day: the options of "Datastore estimate" (what-if with PBS_CAPACITY_JSON and --prune).

# 1. Secrets: root password and SSH key (/pbs), the VM display's password (/truenas), the Authentik client
#    (/authentik), then the blueprint.
make pbs-secrets PBS_SECRETS_APPROVED=yes
#    prints: what ensure-secrets created or kept for PBS_ROOT_PASSWORD, then "/pbs: SSH key pair created" (or
#    "…exists, kept"); "/pbs could not be read (exit N): nothing created" means the store failed: fix that first.
make truenas-vms-secrets TRUENAS_VMS_SECRETS_APPROVED=yes
#    prints: "/truenas: generated TRUENAS_VM_DISPLAY_PASSWORD_PBS; 0 already present" (or "… present, nothing
#    generated"): the VM display's password (step 3), names only
make authentik-secrets AUTHENTIK_SECRETS_APPROVED=yes
scripts/secrets.py run /authentik /postgresql -- make authentik-deploy AUTHENTIK_DEPLOY_APPROVED=yes

# 2. The prepared ISO, in .local/pbs/ (official ISO checked against its SHA-256, answer file 0600, assistant in a
#    pinned container), then onto the media dataset as the VM's CD-ROM.
scripts/secrets.py run /pbs -- make pbs-iso
#    prints: ".local/pbs/pbs-installer.iso: sha256 <hex>" and "next: copy it to the NAS as /mnt/backup-pool/media/…"
#    The copy goes through a Proxmox node's mount of the media dataset (no SSH to TrueNAS); same checksum on both sides.
#    First remove our own installer file of an earlier installation, if there is one: scp over an existing file keeps
#    that file's mode, and step 4 leaves this name at 0644 ("File mode"). Only this installer file is removed.
ssh root@192.168.0.10 rm -f /mnt/pve/media/template/iso/pbs-installer.iso
scp .local/pbs/pbs-installer.iso root@192.168.0.10:/mnt/pve/media/template/iso/pbs-installer.iso
ssh root@192.168.0.10 'chmod 0600 /mnt/pve/media/template/iso/pbs-installer.iso; sha256sum /mnt/pve/media/template/iso/pbs-installer.iso; stat -c "%a %u" /mnt/pve/media/template/iso/pbs-installer.iso'
sha256sum .local/pbs/pbs-installer.iso
#    prints: the same hex twice (the node's line and the workstation's) and "600 0". Anything but "600 0" is a stop:
#    remove the file on the node (the rm -f above), repeat step 2, and never start the VM while it reads otherwise.

# 3. The VM without its datastore disk: plan, apply, start. The installer runs unattended (~10 min; watch it on the
#    VM's display: TrueNAS → Virtualization → pbs → Display) and powers the VM off when done.
scripts/secrets.py run /truenas -- make truenas-vms-plan TRUENAS_VMS=pbs
#    prints (the script's exit 2, changes to apply: the target succeeds), for a NAS without the VM: "pbs: to create (2 vCPU, 4096 MiB)", "device DISK /dev/zvol/fast-pool/vms/pbs-os:
#    to attach (order 1000)", the CD-ROM (1001), the NIC (1002), "device DISPLAY: to attach (order 1004); password: set
#    from the environment", and the datastore disk "attached after the installation (run again with --installed)".
#    For the VM the first live run left (id 2, STOPPED, its disk with serial 'LvZQ5aZp', no display):
#      pbs: exists (id 2, STOPPED)     (autostart already False: set by hand on 2026-12-06, no line for it)
#        device DISK /dev/zvol/fast-pool/vms/pbs-os (id 6): serial to set ('LvZQ5aZp' -> 'PBS-OS')
#        device DISK /dev/zvol/backup-pool/pbs-datastore: attached after the installation (run again with --installed)
#        device DISPLAY: to attach (order 1004); password: set from the environment
#    "manual: … TRUENAS_VM_DISPLAY_PASSWORD_PBS is not set" means make truenas-vms-secrets has not run.
#    "exists … and is not managed here" means another VM has the name: check it, then rename it in TrueNAS or add
#    TRUENAS_VMS_ADOPT=yes to plan and apply.
scripts/secrets.py run /truenas -- make truenas-vms-apply TRUENAS_VMS=pbs TRUENAS_VMS_APPROVED=yes
#    prints the plan, then, on a NAS where libvirt has never run (it starts on first use):
#      pbs: vm.create, try 1 of 4: libvirt is not running yet (TrueNAS starts it on first use); reading vm.query again in 30 s
#      pbs: vm.create, try 2 of 4: no answer within 300 s (the VM may exist all the same); reading vm.query again in 30 s
#      pbs: found (id N): created by an earlier vm.create that gave no answer
#      pbs: created (id N, ERROR)
#      pbs: libvirt not ready yet: run the plan again (if it still says so after ten minutes, look at the VM in
#      the TrueNAS interface: Virtualization → pbs) (its devices are attached then)
#    (exit 3, make: "Error 3": the run stops there; either try may also just succeed). A few minutes later the plan shows
#    "pbs: exists (id N, STOPPED)" and the devices to attach; apply again: "pbs: attached DISK …", "… CDROM …",
#    "… NIC …", "… DISPLAY", and "pbs: set the serial of DISK /dev/zvol/fast-pool/vms/pbs-os to 'PBS-OS'" when TrueNAS
#    stored another serial (as it did live); exit 0. For the VM of the first run: "pbs: set the serial of DISK
#    /dev/zvol/fast-pool/vms/pbs-os to 'PBS-OS'", "pbs: attached DISPLAY"; exit 0. "TrueNAS did not keep serial …"
#    (exit 1): set it in the TrueNAS interface as the line says. Live check: the plan right after the display is
#    attached shows neither `differs from the store` nor `not comparable` for the display's password; record in
#    TASK-066 what it showed (no line: compared and equal; "not comparable": vm.query does not return it).
#    The start below refuses, printing the plan, while
#    the plan shows "serial to set" (the answer file installs only on the disk with serial PBS-OS), anything else to
#    create or update, a manual line or a VM not ready, and while a DISK or RAW device not in the file is attached
#    ("a disk not in the file is attached (… (order N))": the installer could take it; detach it in TrueNAS).
scripts/secrets.py run /truenas -- make truenas-vms-plan TRUENAS_VMS=pbs
#    prints: "pbs: exists (id N, STOPPED)" and only the datastore disk "attached after the installation …"; exit 0
scripts/secrets.py run /truenas -- make truenas-vms-start TRUENAS_VMS=pbs TRUENAS_VMS_APPROVED=yes
#    prints: "pbs: started (console: the VM's display in the TrueNAS interface)". Wait until TrueNAS shows it stopped.
#    "pbs: not started: … pbs-installer.iso … Permission denied" (or similar): the root-only ISO ("File mode"). Never
#    0644 for this file: read the VM process's user from that error or from TrueNAS, then
#    ssh root@192.168.0.10 'chown <uid>:<gid> /mnt/pve/media/template/iso/pbs-installer.iso; chmod 0400 /mnt/pve/media/template/iso/pbs-installer.iso'
#    start again, and record it in TASK-066.

# 4. Installed and powered off: the official ISO replaces the prepared one under the same name before anything starts
#    the VM again (the CD-ROM must point at an existing file; the hash and key leave the shared dataset), and the
#    local prepared ISO and answer file go.
#    Through the node again; the official ISO holds nothing private and is opened at every start: 0644.
scp .local/pbs/proxmox-backup-server_4.2-1.iso root@192.168.0.10:/mnt/pve/media/template/iso/pbs-installer.iso
ssh root@192.168.0.10 'chmod 0644 /mnt/pve/media/template/iso/pbs-installer.iso; sha256sum /mnt/pve/media/template/iso/pbs-installer.iso'
#    prints: 2fb299deac3929253712c9c3dfc9237edbe70af83c8848467616b771a1d5453e (the official ISO, services/pbs/pbs.yaml)
rm -f .local/pbs/pbs-installer.iso .local/pbs/answer.toml

# 5. Attach the datastore disk to the stopped VM, start it again. The system is installed and the official ISO has
#    replaced the prepared one (step 4): set `autostart: true` in services/truenas/vms/pbs.yaml (and its expectation in
#    tests/truenas-vms.py) first, so the VM comes back with the NAS.
scripts/secrets.py run /truenas -- make truenas-vms-plan TRUENAS_VMS=pbs TRUENAS_VMS_INSTALLED=yes
#    prints: "pbs: exists (id N, STOPPED)", "  autostart: False -> True" and
#    "device DISK /dev/zvol/backup-pool/pbs-datastore: to attach (order 1003)"
#    (exit 2, changes to apply: the target succeeds)
scripts/secrets.py run /truenas -- make truenas-vms-apply TRUENAS_VMS=pbs TRUENAS_VMS_INSTALLED=yes TRUENAS_VMS_APPROVED=yes
#    prints: "pbs: updated autostart (a running VM takes it at its next start)", "pbs: attached DISK /dev/zvol/backup-pool/pbs-datastore", and, when TrueNAS stored a serial of its own
#    for it (as it did for pbs-os), "pbs: set the serial of DISK /dev/zvol/backup-pool/pbs-datastore to
#    'PBS-DATASTORE'" (configure-pbs.yml formats the datastore disk only by that serial); exit 0
scripts/secrets.py run /truenas -- make truenas-vms-start TRUENAS_VMS=pbs TRUENAS_VMS_APPROVED=yes

# 6. Pin the host key: compare with the fingerprints the first boot wrote on the VM's login screen (its display).
#    First, a live check (not verifiable offline): the display opens with the stored password (32 hexadecimal
#    characters; SPICE refuses a ticket over 60, which the API does not check). If it rejects the stored value, the
#    installer's result and the fingerprints are not trusted: stop and record what the display said in TASK-066.
make pbs-hostkey
#    prints: the ED25519 fingerprint, asks "Type yes to pin it", then "pinned"

# 7. Record the installed version (evidence), then configure: check mode first, then for real; then the configuration
#    archive for the bundle's companion.
scripts/secrets.py run /pbs -- sh -c 'umask 077; k="$(mktemp)"; printf %s "$PBS_ROOT_SSH_PRIVATE_KEY" | base64 -d > "$k"; ssh -i "$k" root@192.168.0.15 proxmox-backup-manager versions; rm -f "$k"'
#    prints: proxmox-backup-server 4.2.x running version …
scripts/secrets.py run /pbs /authentik -- make pbs-configure PBS_CONFIGURE_APPROVED=yes PBS_ANSIBLE_ARGS=--check
#    prints: the disk examination ("state": "empty"), "No secret in the store for doku-lab@pbs!pve … generated or
#    replaced", and under "Show what changed" the list of actions (create datastore main, create namespace doku-lab
#    and doku-lab/restore-test, create prune-job main-doku-lab, …, generate token …); nothing is changed. A refusal of
#    the disk ("…; nothing formatted") stops here.
scripts/secrets.py run /pbs /authentik -- make pbs-configure PBS_CONFIGURE_APPROVED=yes
#    prints: the same actions done, then "new token secrets stored under /pbs". Run it again: "Show what changed" is [].
scripts/secrets.py run /pbs -- make pbs-config-backup
#    prints: "<sha256>  .local/pbs/config-<date>.tar.gz"

# 8. Encryption keys (the operator types the master passphrase twice), the paper copy, the bundle and its companion.
scripts/secrets.py run /pbs -- make pbs-keys PBS_KEYS_APPROVED=yes
#    prints: "PBS_DOKU_LAB_ENCRYPTION_KEY: encryption key <fingerprint> created", "PBS_MASTER_PUBKEY: master key pair
#    created; private half and paper copy in .local/pbs/keys/ …", then "new keys stored under /pbs"
cp .local/pbs/keys/master-paperkey.txt /media/<stick>/   # print from the stick at the printer, then delete it there
#    (lp works too but leaves a copy in the CUPS spool and sends it over the LAN: "Encryption and key custody")
scripts/secrets.py recovery-export             # the bundle, now with /pbs (AGE_RECIPIENTS_FILE set as usual)
make pbs-recovery-export AGE_RECIPIENTS_FILE=<recipients>
#    prints: "<sha256>  .local/recovery/pbs-recovery-<date>.tar.age" and the reminder to copy it off the machine
#    Copy the companion and the bundle off the workstation AND off TrueNAS (the workstation is backed up to PBS on
#    TrueNAS: a copy only there is lost with the NAS), e.g. to two USB sticks kept apart. Decide and write down in
#    TASK-066 where the age identity that decrypts them lives: not beside them, not only on the workstation (which may
#    be what was lost), and not on TrueNAS. Without that identity the companion and the bundle are unreadable.

# 9. Observability: the Loki ruler and its log alert, the PBS scrape and rules (review the diff first). No new port.
scripts/secrets.py run / /monitoring /postgresql /authentik -- make observability-configure OBSERVABILITY_CONFIGURE_APPROVED=yes OBSERVABILITY_ANSIBLE_ARGS=--check
#    prints: loki.yml with the ruler block, "Copy the log alerts" changed, nothing in firewall.nft
scripts/secrets.py run / /monitoring /postgresql /authentik -- make observability-configure OBSERVABILITY_CONFIGURE_APPROVED=yes

# 10. The cluster, first pass: the storages (encrypted from the start); the jobs are held. Only after step 7 (role pbs):
#     the namespaces, doku-lab/k3s included, exist on PBS before a storage points at them.
scripts/secrets.py run /pve-management /pbs -- make pbs-proxmox-plan-api   # endpoint: MGMT_ENDPOINT unless set
#    prints today: "the API token lacks Datastore.Audit on /storage/pbs; Datastore.Audit on /storage/pbs-restore-test;
#    Datastore.Audit on /storage/pbs-k3s; Sys.Audit on / …" (exit 1) until the operator grants those read-only rights; then the same lines as below.
scripts/secrets.py run /pbs -- make pbs-proxmox-plan
#    prints: "storage pbs: to create on 192.168.0.15 (main, namespace doku-lab), to encrypt with <fingerprint>, master
#    public key to write", the same for pbs-restore-test (namespace doku-lab/restore-test) and pbs-k3s (namespace
#    doku-lab/k3s), and three
#    "job …: to create (…): held until the key's recovery is verified (no record of the key's recovery)"
scripts/secrets.py run /pbs -- make pbs-proxmox-apply PBS_PROXMOX_APPROVED=yes
#    prints: the plan, "storage-create pbs: done", "storage-create pbs-restore-test: done", "storage-create pbs-k3s:
#    done", then "3 job change(s) held
#    until the key's recovery is verified: …"; exit 0
#    Not verified live: pvesm reads a bare `--password` from standard input when that is not a terminal (PVE::PTY
#    read_password); the command pipes it there. If pvesm prompted instead, the add fails and writes nothing: check
#    `ssh root@192.168.0.10 pvesm status` lists pbs and pbs-restore-test as active, and record what it printed.

# 11. The key-recovery drill and the copies, from the companion file (never .local/pbs/keys), then the jobs.
#     PBS_RECOVERY_FILE: the companion of step 8; the target decrypts its master key into memory (XDG_RUNTIME_DIR) with
#     DOKU_SECRETS_AGE_IDENTITY (else AGE_IDENTITY_FILE) and removes it when it ends, also on failure. Every check asks
#     for the master passphrase. SECRET_STORE must be unset in the shell (`unset SECRET_STORE`): it overrides
#     .local/secret-store for scripts/secrets.py, and the key check takes the store from it the same way.
make disposable-vm-up DISPOSABLE_VM_APPROVED=yes DISPOSABLE_OWNER=lead DISPOSABLE_TTL=24h
C=.local/recovery/pbs-recovery-<date>.tar.age
scripts/secrets.py run /pbs -- make pbs-restore-test PBS_RESTORE_TEST_APPROVED=yes PBS_RESTORE_SOURCE=901 PBS_RECOVERY_FILE="$C"
#    prints one JSON result: checks backup, verify, key_recovered, restore, boot, marker "ok", cleanup and
#    drill_storage "removed", "restore test passed with the key recovered by the master key", exit 0
scripts/secrets.py run /pbs -- make pbs-key-check PBS_KEY_COPY=phase PBS_RECOVERY_FILE="$C"     # store: phase
#    prints: the snapshot, the fingerprints (recovered, pbs, pbs-restore-test, pbs-k3s, phase: all equal), "key_data_equal": true,
#    "master_key": "companion", then "phase copy of the encryption key verified with the companion master key; recorded in …"
#    a refusal "the active store is …" means .local/secret-store (or SECRET_STORE) is not phase
#    then select the recovery bundle as the store (.local/secret-store = recovery, the handoff's procedure):
scripts/secrets.py run /pbs -- make pbs-key-check PBS_KEY_COPY=bundle PBS_RECOVERY_FILE="$C"    # store: recovery
#    prints: the same with "bundle"; select phase again as the store afterwards
scripts/secrets.py run /pbs -- make pbs-forget-check
#    prints: "forget vm/901/<time> as doku-lab@pbs!pve: refused by PBS (… 403 …); the client cannot remove backups",
#    then "forget in namespace doku-lab (pbs) …: refused by PBS (403) …" and the same for doku-lab/k3s (pbs-k3s)
#    "PBS REMOVED …", "PBS ACCEPTED the forget …" or "PBS did not refuse the forget for permissions" (exit 1) means
#    the token's rights are too broad: stop, fix the role, nothing else proceeds. "… points elsewhere …: not the
#    declared storage; nothing was asked" means a storage differs from backup-jobs.yaml: make pbs-proxmox-plan says how.
#    Record the exact refusal text in TASK-066: the probes rely on PBS 4.2's delete_snapshot checking the privileges
#    before it looks the snapshot up (read in the source, not yet seen live); an answer other than the permission
#    refusal for a probe is not a pass. The 403 says only that the client cannot remove: that it can write into
#    doku-lab/k3s is shown by step 15.
ssh root@192.168.0.15 proxmox-backup-manager acl list --output-format json-pretty
#    the token doku-lab@pbs!pve: one entry, path /datastore/main/doku-lab, DatastoreBackup, propagate 1; nothing on a
#    child namespace (doku-lab/restore-test and doku-lab/k3s are covered by the propagation only)
rm -r .local/pbs/keys                           # the master key's copies are the companion file and the paper
scripts/secrets.py run /pbs -- make pbs-proxmox-plan
#    prints: "storage …: no change", "paper copy of the master key: NOT verified yet; job changes are held 7 days after
#    the first job (…)" and three "job …: to create (…)"
#    (no longer held). Still held? The line says why: no record for the storages' key, the storages hold different
#    keys, copies not verified, or master-private.pem still in .local/pbs/keys.
scripts/secrets.py run /pbs -- make pbs-proxmox-apply PBS_PROXMOX_APPROVED=yes
#    prints: "job-create pbs-recovery-daily: done" … ; then pbs-proxmox-plan prints "no change" for every line and
#    "job changes are held from <date>": record that date (jobs_created_at) in TASK-066. The k3s servers' first
#    backup is the next Sunday 02:30: PBSWeeklyBackupSeriesMissing fires if that is more than 8 days after step 9
#    (the rules are loaded there), which is correct (no k3s backup for 8 days), not a label problem (step 15).
# 11b. Within the first week, the paper path (guide, "Key custody"): the PEM rebuilt from the printout on another
#     machine, on a USB stick; the record gets master_key_checks.paper and the plan stops printing "NOT verified".
#     Not done 7 days after the first job: "HOLD: …", job changes held, plan and apply exit 3 (PBS_PAPER_GATE=yes: from
#     the start).
scripts/secrets.py run /pbs -- make pbs-key-check PBS_KEY_COPY=phase PBS_MASTER_KEY_FILE=/media/<stick>/master-private.pem
#    prints: as above with "master_key": "paper"; then delete the file from the stick

# 12. Alerts reach Discord: a failed backup (the disposable VM locked on purpose, unlocked and checked after) and the
#     datastore alert's route (a test alert posted from this workstation).
make pbs-alert-check PBS_ALERT_CHECK_APPROVED=yes PBS_RESTORE_SOURCE=901
#    prints: "VM 901 unlocked", "induced: a failed backup of VM 901; expect ProxmoxBackupFailed (instance pve-lab) in
#    Discord within about 2 minutes", then "posted: a test PBSDatastoreAbove80 …". Refused (exit 2) when VM 901 is not
#    lab-disp-01 tagged disposable, already has a lock, or its NetBox lease is another run's (the target reads
#    disposable-vm.py list with /netbox). Exit 3 "VM 901 IS STILL LOCKED …: unlock it by hand: ssh
#    root@192.168.0.16 qm unlock 901": do that before anything else. Check Discord for both, then:
make disposable-vm-down DISPOSABLE_VM_APPROVED=yes DISPOSABLE_NAME=lab-disp-01

# 13. Edge route (LAN only) and Homepage card; the sign-in check; a first real backup by hand (or wait for 01:30).
scripts/secrets.py run /ingress -- make edge-configure EDGE_CONFIGURE_APPROVED=yes
scripts/secrets.py run / /homepage -- make homepage-deploy HOMEPAGE_DEPLOY_APPROVED=yes
scripts/secrets.py run /authentik -- .venv/bin/python scripts/sso-check.py pbs
ssh root@192.168.0.10 pvesh create /nodes/pve-compute/vzdump --vmid 309 --storage pbs --mode snapshot
#    Optional, once that backup exists: the same key check against the newest backup in storage pbs (namespace doku-lab)
scripts/secrets.py run /pbs -- make pbs-key-check PBS_KEY_COPY=phase PBS_KEY_FROM=pbs PBS_RECOVERY_FILE="$C"
#    prints: "storage": "pbs", the snapshot of VM 309, the same fingerprints, "key_data_equal": true

# 14. NetBox: in services/netbox/inventory.yaml set the VM pbs to status active, address_status active and a new
#     description; run `.venv/bin/python scripts/netbox-sync.py doku-config`, update the two lines of tests/netbox.py
#     that expect "offline"/"reserved"; then plan and apply.
scripts/secrets.py run /netbox -- make netbox-plan
scripts/secrets.py run /netbox -- make netbox-apply NETBOX_APPLY_APPROVED=yes

# 15. After the first Sunday (02:30): the weekly job's backups are in doku-lab/k3s, and the exporter labels them so.
ssh root@192.168.0.10 pvesm list pbs-k3s
ssh root@192.168.0.10 pvesm list pbs | grep -E '/31[012]/' || echo 'none in doku-lab'
#    the first lists vm/310, vm/311 and vm/312 from that night; the second prints "none in doku-lab" (the k3s images are
#    not under the daily retention). Then in Grafana (Explore, VictoriaMetrics):
#      pbs_snapshot_vm_last_timestamp{job="pbs",vm_id=~"31[012]"}
#    three series with namespace="doku-lab/k3s" exactly. Another label (only "k3s", or none) means the daily
#    rule PBSBackupMissing takes them (it fires 36 h after each Sunday) and PBSWeeklyBackupSeriesMissing fires after
#    8 days: correct services/observability/alerts.yml and tests/pbs.py to the label seen, and record it in TASK-066.
#    PBSWeeklyBackupSeriesMissing firing while these three series exist with namespace="doku-lab/k3s" is not a label
#    problem: more than 8 days passed between step 9 and the first Sunday backup (step 11), and it clears by itself.
```

After step 13, record in TASK-066: the capacity output (step 0), the PBS version, the plans' outputs, the restore
test's JSON, the key-check outputs, the forget check, the alert check, the first job's duration and `pbs_used` after a
week; the VM tool's live checks (step 2's "600 0" on the node's NFS mount, whether `vm.device.update` accepted
the echoed zvol keys and kept the serial in step 3, what the plan said of the display password in step 3, the display opening with the stored password in step 6, and why
TrueNAS replaced the serial sent on creation, if found; which exception a closed TLS socket raises, if one is seen: the
tool reports any socket error in one line; SPICE's 60-character limit as TrueNAS enforces it; and whether vmalert keeps
`PBSWeeklyBackupSeriesMissing`'s 8-day timer across a restart, through its `-remoteRead.url`); and, when done, the paper check (11b) and step 15 (the k3s namespace's snapshots and the exporter's label).
