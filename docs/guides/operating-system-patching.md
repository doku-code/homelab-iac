---
title: 'Operating-system patching: how each class of host is patched, read and restarted'
description: 'Per class of host: patch mechanism, owner, restarts, window, pending reboot and last patch; the read-only daily report, its metrics, alerts and dashboard, and what is not managed'
published: true
tags:
- guide
- current
- patching
- operations
- observability
editor: markdown
date: '2026-12-23T00:00:00.000Z'
dateCreated: '2026-12-08T00:00:00.000Z'
---

# Operating-system patching: how each class of host is patched, read and restarted

> **ID:** GUIDE-operating-system-patching · **Type:** guide · **Status:** current · **Updated:** 2026-12-23 · **Source:** Homelab/homelab-iac · commit [abfaeb7aa211](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/abfaeb7aa211d763f7470e52f4ff7f5cd8bca94b/docs/guides/operating-system-patching.md) · `docs/guides/operating-system-patching.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/guides/operating-system-patching.md)
>
> **Related:** [TASK-132 — Operating-system patch management: inventory of how guests, Proxmox, PBS and TrueNAS are updated, with maintenance windows](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-132-operating-system-patch-management-inventory-of-how-guests-pr.md) · [ansible-core 2.21: inventory sources that fail to parse](/docs/reference/external/ansible-core-2-21-inventory-sources-that-fail-to-parse) · [TASK-131 — Software lifecycle visibility: live, desired and upstream versions on one Grafana dashboard, with proportionate alerts](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-131-software-lifecycle-visibility-live-desired-and-upstream-vers.md) · [TASK-130 — Renovate in operation: audit of runs and limits, dependency coverage inventory, custom managers and the risk-based policy](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-130-renovate-in-operation-audit-of-runs-and-limits-dependency-co.md) · [Proxmox hosts](/docs/guides/proxmox-hosts) · [ADR-016: NetBox is the inventory and IPAM source of truth, populated from Git and read-only discovery](/docs/decisions/adr-016-netbox-is-the-inventory-and-ipam-source-of-truth-populated-f) · [ADR-020: recovery-critical services on their own guests outside k3s, behind an edge proxy pair](/docs/decisions/adr-020-recovery-critical-services-run-on-their-own-guests-outside-k)

Renovate updates what the repository pins: charts, images, and the packages a role installs at a version (Alloy,
Jellyfin). It does not patch operating systems, and nothing here declares an operating system to Renovate as a
dependency: kernel, libc and OpenSSL updates come from each system's own channel. This page records, per class of host,
what that channel is today, who applies it, what restarts, and how to read the state.

Source of the table: [`services/os-patching/inventory.yaml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/os-patching/inventory.yaml). Every host and
group of the Ansible inventories, of the OpenTofu roots, of NetBox's devices and guests, and every group a playbook
targets is in exactly one class or listed as stale (`tests/os-patching.py`). The table is generated:
`scripts/os-patching.py table` after a change of the file (`--check` verifies it).

## What is true today (2026-12-08: the repository, and the lead's first report)

- **No role in this repository configures operating-system updates.** No `unattended-upgrades` configuration, no
  reboot policy, no maintenance window exists in Git; `doku.infra.headless_baseline` refreshes the apt cache and
  installs a few packages, nothing more. Where a host patches itself, it is because its image or appliance does so
  by default. Every "unattended-upgrades" in the table is therefore **assumed** until the report below has read it.
- The roles hold what they pin (`dpkg --set-selections hold`: Alloy everywhere, Jellyfin on the media container), so
  automatic updates never move those packages; their versions are the repository's and Renovate's.
- Nothing reboots automatically anywhere. Reboots are the operator's, by hand.
- The lead's first full report (2026-12-08, without push): every collected Debian VM had unattended-upgrades enabled
  and had upgraded that day; ten VMs needed a reboot for a newer kernel; the four reachable Proxmox nodes had 18 or
  19 upgrades pending (3 or 4 for security), no unattended-upgrades, and their last upgrade 11 to 12 days before;
  the workstation had 63 pending, none for security. The PBS VM (stopped), `pve-core` (down, hardware) and its three
  guests gave no result. The enabled state is the image's default, observed, not configured from Git (open item 1).

## Classes

<!-- os-patching:table:start -->
| Class | Members | Mechanism (set by) | Owner | Restarts | Window | Pending reboot | Last patch | Collected |
|---|---|---|---|---|---|---|---|---|
| Proxmox VE nodes (Proxmox VE 9 (Debian 13 base)) | `proxmox_hosts` | **none, manual** (assumed): nothing; no role configures the hosts' packages (ansible/inventories/proxmox-hosts.yml is for the monitoring agent only) | operator | apt full-upgrade restarts the Proxmox services it updates (pveproxy, pvedaemon, pve-cluster, corosync); a new proxmox-kernel needs a reboot of the node, and its guests stop or move first (local disks: online migration with local disks). Five nodes: one down keeps quorum. | none defined; proposed: one node at a time, monthly and after a security advisory for the kernel or QEMU; guests moved first | running kernel (uname -r, already in VictoriaMetrics as node_uname_info) against the newest installed kernel image; /run/reboot-required is not reliable on Proxmox | last `upgrade` line of /var/log/dpkg.log (apt history in /var/log/apt/history.log) | yes |
| Proxmox Backup Server (Proxmox Backup Server 4 (Debian 13 base), a VM on TrueNAS) | `pbs_servers`, `pbs` | **none, manual** (assumed): role pbs sets the pbs-no-subscription repository and disables the enterprise one; it upgrades nothing | operator | apt full-upgrade within 4.x (role pbs refuses another major version) restarts the PBS services; a kernel needs a VM reboot, during which no backup runs | none defined; proposed: outside the backup jobs' schedule (services/pbs/backup-jobs.yaml), then the restore test of the PBS guide | running against newest installed kernel | last `upgrade` line of /var/log/dpkg.log | yes |
| k3s servers (Debian 13 (cloud image), VMs) | `k3s_cluster` | **unattended-upgrades** (assumed): the Debian cloud image's default, if it ships and enables it; no role configures it (doku.infra headless_baseline only refreshes the apt cache) | image default; operator for reboots | unattended-upgrades never reboots by default (Automatic-Reboot false); package scripts restart their own services. k3s itself is not an apt package: its version is the k3s role's and Renovate's. A reboot is one server at a time, drained, etcd quorum kept (three servers). | none defined; proposed: one server at a time after `kubectl drain`, never two in a day; the shared address moves with kube-vip | /run/reboot-required and its age; running against newest installed kernel | /var/lib/apt/periodic/upgrade-stamp (last successful unattended-upgrades run); dpkg.log | yes |
| PostgreSQL members (Patroni) (Debian 13 (cloud image), VMs; PostgreSQL from the PostgreSQL project's repository) | `postgresql` | **unattended-upgrades** (assumed): the Debian cloud image's default, if it ships and enables it; no role configures it | image default; operator for restarts | PostgreSQL binaries are not held: a minor update installed under Patroni keeps the old binary running until the member restarts, and nothing reports that. Restart standbys first, the primary by switchover, as ansible/playbooks/restart-postgresql-pending.yml does for configuration. | none defined; proposed: the rolling procedure of restart-postgresql-pending.yml (standbys, then switchover), monthly | /run/reboot-required; running against newest installed kernel | /var/lib/apt/periodic/upgrade-stamp; dpkg.log | yes |
| Debian service VMs outside k3s (Debian 13 (cloud image), VMs) | `deploy_runner`, `ci_runner`, `storage`, `dns`, `phase`, `authentik`, `observability`, `kiosk` | **unattended-upgrades** (assumed): the Debian cloud image's default, if it ships and enables it; no role configures it | image default; operator for reboots | Service by service: dns is a keepalived pair (one at a time); storage serves NFS to k3s volumes (their pods stall during its reboot); observability goes blind while it reboots; authentik and phase take sign-in and secrets with them; a ci_runner reboot fails the running jobs; the kiosk's display goes dark (a guest's own reboot may leave the passed-through adapter black: stop and start it, kiosk runbook). | none defined; proposed: weekly for the pairs (one member a day), monthly for the single VMs, announced for storage and observability | /run/reboot-required; running against newest installed kernel | /var/lib/apt/periodic/upgrade-stamp; dpkg.log | yes |
| The merge gate's validation guest (Debian 13 (cloud image), VM) | `validation_guest` | **unattended-upgrades** (assumed): role validation_guest installs and enables it (20auto-upgrades, Debian's security origins as packaged) and turns the automatic reboot off (52validation-guest-no-reboot) | role validation_guest; operator for reboots | A reboot kills a running gate unit: the lead's integration fails with its own message and the lead runs it again (or locally); nothing else depends on the guest. An upgrade of git, python3 or bash under a running gate is not covered by the tools check, which verifies /opt/merge-gate-tools only. | none defined; proposed: weekly, when no integration runs (the integration lock on the workstation is free) | /run/reboot-required; running against newest installed kernel | /var/lib/apt/periodic/upgrade-stamp; dpkg.log | yes |
| Debian service containers (LXC) (Debian 13 (Proxmox debian-13-standard template), containers) | `edge`, `vaultwarden`, `media`, `tailscale_routers`, `guests 306-307` | **none, manual** (assumed): nothing; the Proxmox template is not known to ship unattended-upgrades and no role installs it | operator | The kernel is the Proxmox node's: a container never needs a reboot for a kernel, only a restart (pct reboot) for its own libraries. edge and the Tailscale routers are pairs (one at a time); media holds Jellyfin at the role's version (dpkg hold). | none defined; proposed: weekly, one member of each pair a day | /run/reboot-required (set by some packages); the kernel check does not apply | dpkg.log | no: their roots reach them as root (the edge, media and vaultwarden roots' inventory outputs), while netbox.yml gives every VM and container the image's user (debian), and no inventory of the report lists the Tailscale routers; the report adds no access path of its own. Read by hand on the container, or once netbox.yml sets the containers' user |
| Operator workstation (Ubuntu Desktop 26.04, VM) | `mgmt_control` | **unattended-upgrades** (assumed): Ubuntu's default (security origin); role admin_workstation does not change it | operator | No automatic reboot. The lead, the workers, the merge gate and the runners' timers run here: a reboot stops every session; reboot between sessions, never during a gate run. | none defined; proposed: when no session is active, at least monthly | /run/reboot-required (Ubuntu sets it); running against newest installed kernel | /var/lib/apt/periodic/upgrade-stamp; dpkg.log | yes |
| Headless orchestration VM (Ubuntu Server 26.04, VM) | `agent_compute` | **unattended-upgrades** (assumed): Ubuntu's default (security origin) of the cloud image; role agent_compute does not change it | operator | No automatic reboot. agent-compute-01 (#595, applied 2026-12-16) takes over the lead, the workers, the merge gate's local runs and the orchestration's timers from mgmt-control-01: a reboot stops every session; reboot between sessions, never during a gate run. | none defined; proposed: when no session is active, at least monthly | /run/reboot-required (Ubuntu sets it); running against newest installed kernel | /var/lib/apt/periodic/upgrade-stamp; dpkg.log | yes |
| Disposable and recovery VMs (Debian 13 (cloud image), short-lived) | `disposable`, `recovery_controller` | **rebuild** (assumed): a lease or a drill creates the VM from the dated image in its root and destroys it after | the workflow (TASK-058); operator for the image date | none; the VM is destroyed at the end of the lease | not applicable; proposed: move the pinned image date forward (the roots refuse an undated image) | not applicable | the image date in the root's variables | no: destroyed after their lease; their image date is their patch level |
| Home Assistant OS (Home Assistant OS, VM) | `home_assistant` | **appliance-updater** (assumed): the Supervisor offers OS, Core and app updates in the web interface; the operator applies them | operator | an OS update reboots the VM; a Core update restarts Core (once hung the VM's kernel, see the Home Assistant guide) | none defined; proposed: after a backup, when nobody depends on the lights | the web interface (Settings, Updates); no SSH, not collected | the web interface's update history | no: no SSH and no apt; the Supervisor's web interface |
| TrueNAS (TrueNAS 25.10) | `truenas` | **appliance-updater** (assumed): TrueNAS's own update train, applied by the operator from the web interface | operator | An update reboots the NAS: Forgejo, Nextcloud, Plex, qBittorrent, Garage and the PBS VM stop with it. The largest blast radius of any host. | none defined; proposed: announced, after a configuration backup, with Forgejo's dependants (CI, Argo CD) idle | the web interface; the TrueNAS exporter reports `truenas_info{version}` only | the web interface's update history; truenas_info's version change in VictoriaMetrics | no: an appliance outside the Ansible inventories; its web interface |
| pfSense (pfSense) | `pfsense` | **appliance-updater** (assumed): pfSense's own updater, applied by the operator; automation never signs in to pfSense | operator | an update reboots the gateway; LAN routing, DHCP and the way out stop for its duration | none defined; proposed: announced, with console access at hand | the web interface's dashboard | the web interface | no: automation never signs in to pfSense |
| Switch and access point (QNAP QSS; TP-Link Omada firmware) | `switch`, `access-point` | **none, manual** (assumed): nothing; the vendor's web interface, by the operator | operator | a firmware update reboots the device; the switch carries every Proxmox host, so the whole site stops | none defined; proposed: with the cluster idle; the switch never with a node in maintenance | the device's web interface | the device's web interface | no: no Ansible access; the devices' web interfaces |
| Windows guests (Windows 11, VMs kept off) | `windows`, `guests 500-599`, `guests 700-799` | **windows-update** (assumed): Windows' own defaults; role doku.infra guest_base sets the host name only | operator | Windows Update reboots on its own schedule while a VM runs; the VMs are kept off and receive nothing | none defined; proposed: patch before a VM is used again (it will be months behind) | Windows Update in the guest; not collected | Windows Update history in the guest | no: no apt; Windows Update in the guest, and the VMs are kept off |
| Linux desktop guests (Ubuntu 26.04 and Fedora 44 desktops, VMs) | `linux` | **none, manual** (assumed): nothing in the repository; whatever the distribution's installer left (Ubuntu may apply security updates, Fedora does not by default) | operator | the operator's | none defined; proposed: before use, like the Windows guests | in the guest | in the guest | no: kept off and only in the Proxmox tag inventory, which the report does not use |

Not managed, per class:

- **Proxmox VE nodes**: which repository a node uses (no-subscription or enterprise) is not recorded in Git; firmware (BIOS, NVMe, the ConnectX-4 card) and CPU microcode packages; major upgrades (pve8to9-style), a separate procedure.
- **Proxmox Backup Server**: a major release upgrade (role pbs refuses another major version; the PBS guide's "Upgrade" section).
- **k3s servers**: origins (security only, or updates too) are whatever the image sets; not in Git; no reboot is ever scheduled; kernels accumulate until someone reboots.
- **PostgreSQL members (Patroni)**: whether unattended-upgrades' origins include the PostgreSQL repository (by default they do not); a PostgreSQL minor version waiting for a restart.
- **Debian service VMs outside k3s**: origins and the reboot policy are the image's; packages a role pins (Alloy is held) stay at the role's version.
- **The merge gate's validation guest**: when the daily upgrade runs relative to a gate run (apt's timers, not the integration lock).
- **Debian service containers (LXC)**: security updates, entirely, until a mechanism is chosen; the Tailscale routers are defined by no applied root (the legacy root describes where they used to be).
- **Operator workstation**: snaps refresh on their own schedule (snapd), outside apt and this report; mgmt-control-01 is parked since 2026-12-20 (services/parked-hosts.yaml): the report does not contact it.
- **Headless orchestration VM**: snaps refresh on their own schedule (snapd), outside apt and this report.
- **Disposable and recovery VMs**: a lease of up to 7 days runs with the image's packages plus whatever unattended-upgrades applies.
- **Home Assistant OS**: nothing in the repository reads the version or pending updates (the API token is an operator step).
- **TrueNAS**: an available TrueNAS update is not exported (apps' upgrades are, as truenas_app_upgrade_available).
- **pfSense**: nothing in the repository reads pfSense's version or pending updates.
- **Switch and access point**: firmware versions are not read by anything (the switch's SNMP view has no firmware field in snmp.yml).
- **Windows guests**: every update while the VMs are off.
- **Linux desktop guests**: which of these VMs still exist is not recorded since the move to doku-lab.
<!-- os-patching:table:end -->

## Reading the state: the read-only report

`ansible/playbooks/report-os-patching.yml` reads, on every apt-based host it reaches, with a probe
(`ansible/playbooks/files/os-patching-probe.py`) that changes nothing: apt is only simulated (`apt-get -s`, no lock,
no cache file, no `apt-get update`: the package lists are read as they are and their age is reported), everything
else is a file's existence or time. No become: every read works as the login user, so on a host whose login is root
(the Proxmox nodes, PBS) nothing more happens than elsewhere. Ansible's own module files under the login user's
`~/.ansible/tmp`, removed after each task, are the only trace. Per host:

| Field | Read from |
|---|---|
| upgrades pending, security upgrades pending | `apt-get -s dist-upgrade`: `Inst` lines, and those whose origin is a `-security` suite (held packages are left out by apt) |
| package lists age | `/var/lib/apt/periodic/update-success-stamp` (the last successful `apt update` of apt's daily job), else the newest `*InRelease` file's time, which is the archive's publication time (apt keeps the server's Last-Modified), not when the host last refreshed: lists refreshed today from an archive unchanged for a week read a week old |
| unattended-upgrades installed, enabled | `dpkg-query`; `APT::Periodic::Unattended-Upgrade` from `apt-config` |
| last successful unattended-upgrades run | `/var/lib/apt/periodic/upgrade-stamp` (apt.systemd.daily touches it only after a successful run) |
| last upgrade of any package | last `upgrade` line of `/var/log/dpkg.log` (or the rotated `.1`) |
| reboot required | `/run/reboot-required` (and its time), or the running kernel older than the newest installed one (not in containers: their kernel is the node's) |
| reboot required since | the earlier of `/run/reboot-required`'s time and the newest kernel image's inode change time (`st_ctime`, when it was unpacked here; its mtime is the package's build time) |
| running and newest installed kernel | `uname -r`; `/boot/vmlinuz-*` |

Counts and timestamps only: no package name leaves a host. The lead runs it from the workstation:

```bash
# Read-only; the NetBox inventory reaches every VM Git defines, proxmox-hosts.yml the five nodes, pbs.yml the PBS VM.
scripts/secrets.py run /netbox -- make os-patching-report
# One host first: the limit names localhost too, because the play that writes the report runs on the controller.
scripts/secrets.py run /netbox -- make os-patching-report OS_PATCHING_ARGS='--limit pve-lab:localhost'
# Same as the first, and send the metrics to VictoriaMetrics (import API, as the workstation's other jobs do):
scripts/secrets.py run /netbox -- make os-patching-report OS_PATCHING_PUSH=yes
```

Result: `.local/os-patching/report.json` (0600; per host its groups, OS and the fields above; `not_collected`:
every inventory host that gave no result, with its groups in `not_collected_groups`, so its class says whether a
result was expected; `limit`: the run's `--limit`) and `.local/os-patching/metrics.prom`. `--check` is safe: the probe runs
in check mode too, since it only reads.

A host that fails or does not answer makes `ansible-playbook` exit 2 or 4: the target
still writes, and with `OS_PATCHING_PUSH=yes` pushes, the metrics of the hosts that answered. By hand it then fails
with Ansible's exit code. The previous report is removed before each run, so an old report never becomes metrics; when
no host answered, no report is written and nothing is pushed. A failed push exits 1 with the reason.

### The daily timer

`os-patching-report.timer` (`services/os-patching/`, a user timer on the orchestration host, agent-compute-01, on the
pattern of `netbox-autosync`; [what it writes](/docs/guides/agent-compute#user-timers)) runs the report every day at 09:00 (up
to 15 minutes later; `Persistent=true` catches up a day the host was off), after the hosts' own `apt-daily-upgrade` (06:00 plus up to an hour). The unit reads the
read-only NetBox token from the secret store when it runs (`scripts/secrets.py run /netbox`); no credential is in the
unit or in Git. It runs `make os-patching-report OS_PATCHING_ARGS= OS_PATCHING_PUSH=yes OS_PATCHING_PARTIAL_OK=yes`
and clears what make could otherwise take from the user manager's environment (`UnsetEnvironment`: the inventory,
the output directory, the import address, make's flags), so make's command is exact; Ansible's configuration file
and its become switch are cleared too. Other `ANSIBLE_*` and `PYTHON*` variables of the user manager's environment and
the keys stored under `/netbox` still reach `ansible-playbook`: only the same user can set them. With
`OS_PATCHING_PARTIAL_OK=yes` the exit code means:

| `ansible-playbook` | report written | push | unit |
|---|---|---|---|
| 0 | yes | succeeded | succeeds |
| 2 (a host failed) or 4 (a host did not answer) | yes | succeeded | succeeds: a partial report, normal (`not_collected`) |
| any | no | none | fails: nothing to read |
| any | yes | failed | fails, with the push's error (never hidden behind a partial report) |
| 1, 3, 5, 99, 250 (error, interrupted, options, internal) | yes | succeeded | fails with that code |
| 1: an inventory source could not be parsed (NetBox down, a wrong token) | no | none | fails |
| 2 or 4 | yes, but no host collected | not a report | fails (3) |
| any | yes, netbox.yml a source, but no host of a class NetBox supplies collected | not a report | fails (3) |

Three ways a broken run could otherwise look healthy, each a failure now:

- **An unparsable source** only warns by default, and the run goes on with the static sources: every VM drops out
  without a trace. The target sets `ANSIBLE_INVENTORY_ANY_UNPARSED_IS_FAILED=True`, so ansible-core 2.21 stops with
  exit 1 ([reference](/docs/reference/external/ansible-core-2-21-inventory-sources-that-fail-to-parse)).
- **No host collected** (SSH not working in the unit: every host unreachable, exit 4).
- **NetBox answered with no host** while the Proxmox nodes and PBS (the static sources) answered. The floor is one
  collected host of a class NetBox supplies (every class but proxmox-ve and proxmox-backup-server): it catches an
  empty answer without failing a day on which most VMs are down, which `OsPatchHostNotCollected` reports per host.
  It does not catch a partial answer: a VM that NetBox stops returning leaves the report without a zero and without
  an alert, and its row leaves the dashboard after a week (the inventory's own check is `make netbox-inventory`).

Below the floor, `scripts/os-patching.py metrics` exits 3 after writing the series of the hosts that answered, without
the run's series (so `OsPatchReportStale` counts it as no report) and without marking any host missing.

The job's freshness is its own series, `homelab_os_patch_report_timestamp_seconds`, not
`scripts/job-success-metric.py`: `AutomationJobStale` wants a success every 30 minutes and would fire after each
daily run.

Deployment order (the lead), so that no rule fires on a report that does not exist yet:

1. `make os-patching-report-install OS_PATCHING_TIMER_APPROVED=yes` (installs and enables the timer).
2. `systemctl --user start os-patching-report.service` once, then `systemctl --user status os-patching-report`
   (succeeded) and `journalctl --user -u os-patching-report`: no "Failed to parse inventory" line, "Partial report"
   at most, and `grep 'state="collected"' .local/os-patching/metrics.prom` about 16. This proves SSH and the secret
   store work inside the unit.
3. Only then the rules, the route and the dashboard: `make observability-configure OBSERVABILITY_CONFIGURE_APPROVED=yes`.
   Deployed before a first pushed report, `OsPatchReportStale` fires at once.

Later: `systemctl --user list-timers os-patching-report.timer`.

### Parked hosts

A host stopped on purpose and kept (`services/parked-hosts.yaml`, #764; today `mgmt-control-01`, since 2026-12-20) is
not contacted: the play ends it before its first task (`meta: end_host`), so it no longer shows as unreachable. It is
among the hosts that gave no result, and `scripts/os-patching.py` writes `homelab_os_patch_host_parked` 1 for it, and
no `host_collected` 0: `OsPatchHostNotCollected` stays quiet for it, from the first report that marks it parked
on. A parked host that answers anyway (in a run that reached it) is reported like any host, also marked parked, and
named on stderr: end its entry. The monitoring honours the same file ([alerts](/docs/guides/alerts)).

### PBS: the report's own login

The report reached every host but PBS (`OsPatchHostNotCollected` for `pbs` since 2026-12-10): `ansible/inventories/pbs.yml`
logs in as root, and root on PBS accepts only the key in the secret store (`/pbs`), which only `make pbs-configure`
hands over; the report runs with the workstation's own key and the NetBox token only, so the login was refused, which
Ansible reports as unreachable. Root is more than the probe needs (it reads as any user), so the role `pbs` declares a
login of its own for the report (#764); the report's play sets `pbs_ansible_user: os-patching`, and every other use of
`pbs.yml` stays root (`default('root')`).

What it is: an **unprivileged shell account**, `os-patching`. It has no password, no sudo and no group; its home is
`/var/lib/os-patching`; its `authorized_keys` belongs to root, so it cannot add a key. One key may log in, from one
address, without a terminal or forwarding (`from=`, `restrict`). It can run **any command as itself**, not only the
probe: a forced command does not work with Ansible, which sends its own modules. Residual risk: whoever holds that key
on the workstation can read on PBS what any unprivileged user can (packages, world-readable logs, the process list),
and nothing more.

- **The key**: `keys/mgmt-control-01.pub`, the lead's workstation key pair, named after the former workstation (now
  parked). Its private part is the lead's `~/.ssh/id_ed25519`, copied to agent-compute-01 with `~/.ssh`
  ([agent-compute](/docs/guides/agent-compute), migration item 6), where the report runs. A copy stays on the stopped
  mgmt-control-01 until its retirement.
- **The address**: the workstation's, derived from its declared range (role `agent-compute` in
  `services/netbox/inventory.yaml`), not written in the role.

**It needs the operator's decision**: `make pbs-configure` creates the account and authorizes the key on the PBS
guest, a new login. The lead applies it only after the operator decides, on the decision work package the lead opens.
Then:

1. `make pbs-configure PBS_CONFIGURE_APPROVED=yes` under the store's paths `/pbs` and `/authentik`, as in the PBS
   guide. It creates the login; nothing else changes on a second run.
2. `make os-patching-report OS_PATCHING_ARGS='--limit pbs:localhost'` under `/netbox`. Check: `pbs` is among the
   collected hosts.

The next daily report clears the alert. Without the decision, `pbs` stays not collected, and its alert is the known
state.

Not reached, by design (each class says why, `not_collected_because`): the LXC containers (their roots sign in as
root, `netbox.yml` gives every guest the image's user, and the report adds no access path), the Tailscale routers (in
none of the report's inventories), Home Assistant OS, the Windows and Linux desktop guests, the disposable VMs and the
appliances.

### Metrics

Pushed by `scripts/os-patching.py metrics … --push` through `scripts/job_metrics.py` (the address the workstation's
jobs use; `OS_PATCHING_METRICS_URL=off` disables it). Labels `job="os-patching"`, `instance` (the inventory name, the
same as Alloy's) and `class` (the inventory class) only, one series per host and measure:

`homelab_os_patch_upgrades_pending`, `homelab_os_patch_security_upgrades_pending`, `homelab_os_patch_reboot_required`,
`homelab_os_patch_reboot_required_since_timestamp_seconds`, `homelab_os_patch_unattended_upgrades_enabled`,
`homelab_os_patch_unattended_upgrades_last_success_timestamp_seconds`, `homelab_os_patch_last_upgrade_timestamp_seconds`,
`homelab_os_patch_package_lists_timestamp_seconds`, `homelab_os_patch_kernel_running_is_newest` (not in containers),
`homelab_os_patch_collected_timestamp_seconds`. A measure the host cannot give is left out, not sent as 0.

Per host also `homelab_os_patch_os_info` (label `os`) and `homelab_os_patch_kernel_info` (labels `running` and
`newest`), value 1, and `homelab_os_patch_host_collected`: 1 for a host that answered, 0 for a host whose class
expects a result (`collected: true`, or unclassified) and that gave none; nothing for a host left out by design. The
run's own series: `homelab_os_patch_report_timestamp_seconds{job="os-patching"}` and
`homelab_os_patch_report_hosts{job="os-patching",state="collected|not_collected_expected|not_collected_by_design|not_collected_parked"}`,
and `homelab_os_patch_host_parked` (1) for a host of `services/parked-hosts.yaml`.
A run with `--limit` reached part of the inventory on purpose: it pushes its hosts' series only, no 0 and no run series.

Why the import API and not each host's textfile collector: a textfile on every host is a change on every host (a
directory, a timer, and Alloy's textfile collector, today only on the PostgreSQL members for pgBackRest), which this
read-only report must not make. The samples arrive once a day: query them through a window of a day or more
(`max_over_time(…[1d])`, `last_over_time(…[3d])`), never with an instant selector (VictoriaMetrics finds a sample only
within minutes of it).

## Alerts and dashboard

Four warnings in `services/observability/alerts.yml` (group `os-patching`), on the default receiver, repeated once a
day (their route in `alertmanager.yml.j2`, as the CI regression warnings; warning is the lowest severity there is).
Alerts of one name go out as one message. A host's current value is the last sample of 60 hours: a day without a
report puts 48 hours between two, the timer adds up to 15 minutes, and a margin; the week-old value is the same window
7 days earlier. So neither the timer's delay nor one missed day makes a rule resolve and fire again; after two or
more missed days in a row (72 hours without a report) the per-host rules resolve and fire again at the next report,
on top of `OsPatchReportStale`. Each rule has `for: 1h`.

| Alert | Fires when | Today's state, unchanged (`tests/os-patching.py`) |
|---|---|---|
| `OsPatchReportStale` | no full report for 36 hours (a missed day fires it once, until the next report: that is its purpose), or none in 7 days (also: timer never installed) | 0 |
| `OsPatchHostNotCollected` | a host whose class expects a result is missing at its last report and at a report at least 2 days earlier, and gave no result for 3 days; manual runs with push hours apart cannot fire it | day 1: 0; day 3: 5 (pbs, pve-core and its three guests) |
| `OsPatchSecurityPendingWithoutAutomaticUpdates` | security upgrades pending at the last report and at the last report of 7 to 9.5 days ago, on a host with automatic updates off | day 8: the 4 reachable Proxmox nodes |
| `OsPatchRebootPendingLong` | one alert per class: its hosts whose last report still needs a reboot, needed for more than 14 days | day 15: 3 (debian-service-vms, k3s-servers, postgresql-members) for the ten VMs |

Today's state left as it is: 0 alerts on day 1, 5 on day 3 (one message a day), 9 on day 8 (two), 12 on day 15
(three), on the assumption that the ten VMs' reboot need began on the day of the lead's report. `tests/os-patching.py`
evaluates the rules every 5 minutes over 16 days of reports at 09:00 plus the timer's delay (alternating 09:01 and
09:14), with and without a missed day: none resolves and fires again (the round-1 windows of one day did, 70 times).
The probe cannot say when a pending security update appeared (apt's simulation has no date), so the security rule is
"pending a week apart", not "one update pending for a week": two different updates a week apart also fire it. A host
that answers again leaves `OsPatchHostNotCollected` at that report; a rebooted host leaves its class's count at its
next report. `tests/observability.py` checks that the rules and the dashboard ask only for the report's series.

Dashboard: Grafana `os-patching` (generated by `scripts/grafana-dashboards.py`): the report's age and host counts,
one row per host (OS, pending, security pending, reboot required and for how long, running and newest kernel,
automatic updates, last upgrade, last collected), and the counts over time. Values are shown only for a host its
last report collected: a host that stopped answering reads "not collected", its value cells are empty (never its old
values, never 0) except Last collected, which says when it last answered. "Reboot pending for" is empty once "Reboot
required" is no. No Homepage card is added; the natural place for a link is the existing Grafana card
(`grafana-service` in `services/homepage/config/services.yaml`): the lead decides.

## Open list: unmanaged or inconsistent, with the smallest correction

Done in TASK-132 (changes no host): the inventory, this page, the report, the tests, and item 7.

1. **Nothing in Git configures automatic updates** on the Debian VMs. The lead's report of 2026-12-08 observed
   unattended-upgrades enabled on every collected Debian VM: the cloud image's default, not Git's. Proposed, not
   done: one small role (or a task in `doku.infra.headless_baseline`) that states the origins (security only),
   `Automatic-Reboot "false"` and the timers explicitly, so the behaviour is Git's and not the image's.
2. **The daily report**: the lead applies the timer on the orchestration host, then the rules, in the order of "Deployment
   order" above. Until then the report runs by hand. Alternative not taken: the probe as a timer on each host
   writing a textfile for Alloy (a change on every host).
3. **The LXC containers** (edge pair, Vaultwarden, media, the Tailscale routers) have no update mechanism at all, as
   far as the repository says. Smallest correction: the same role as item 1, applied to containers too.
4. **No maintenance window is defined** for any class. Smallest correction: the operator picks the windows; the
   proposals are in the table.
5. **Proxmox nodes**: the repository does not record which apt repository each node uses, and `pve-management` ran
   an older kernel than the others when the handoff was last written (reboot pending). Smallest correction: the report
   on `proxmox-hosts.yml` reads the kernels; the repository of each node is one read-only line to add to the
   inventory once read.
6. **PostgreSQL minor updates** are not held: unattended-upgrades does not take them by default (its origins exclude
   the PostgreSQL repository), and a manual `apt upgrade` would leave the old binary running under Patroni with
   nothing reporting it. Smallest correction: hold the PostgreSQL packages in role `patroni_postgresql` (as Alloy and
   Jellyfin are held) and move the minor version through the rolling procedure of
   `restart-postgresql-pending.yml`; a decision for the PostgreSQL owner.
7. **Stale inventories that reached other machines. Corrected**: each file is kept, lists no host and says why
   (`runner.yml`'s form), so the targets that read it match nothing: those that pass `--limit` stop at "no hosts
   matched"; a playbook that only names the host in `hosts:` (`make workstations-check`, `workstations-verify`)
   warns, skips the play and ends with exit 0 after doing nothing.
   - `runner-migration.yml`: `forgejo-runner-migration` at 192.168.0.31, which is `mgmt-vault-01` (CT 309). Through
     it, `make runner-configure`, `runner-live-check`, `runner-migration-bootstrap` and `runner-migration-configure`
     (none with an approval variable) reached the Vaultwarden container as a runner.
   - `homelab.yml` (the default inventory of `ansible.cfg`): its `proxmox` group's `pve-lab` at 192.168.0.14, which
     is `pve-compute`. Through it, `make workstations-check` and `workstations-verify` (no approval variable; the
     latter's guard reads only tfvars) ran `configure-workstation-host.yml` in check mode as root against
     `pve-compute`. `workstations-bootstrap` and `workstations-apply` need `WORKSTATIONS_HEADLESS_APPROVED`.
     `start-k3s-lab.yml` (`stage-a-start`, approval variable) now refuses, since its node is in no `proxmox` group.
   - `runner-bootstrap.yml`: VMID 300 through `pve-infra` (192.168.0.12) as root with `pct_remote`, which
     `make runner-bootstrap-access` (no approval variable) used. No current root defines VMID 300.
   Still listing a host: `homelab.yml`'s `monitoring` group, `deb13-monitoring` at 192.168.0.28 (deleted
   2026-11-21), used by `make deploy-monitoring`. That target asks for Infisical credentials interactively and no
   current root assigns .28. Smallest correction: the same, once TASK-075 retires the monitoring Compose files.
8. **Appliances report nothing**: TrueNAS's available system update is not exported (its exporter reports the
   version and apps' upgrades only), pfSense, the switch, the access point and Home Assistant OS report no version or
   pending update to the repository. Smallest correction: a `truenas_update_available` gauge in
   `services/observability/truenas-exporter.py` (the API has `update.check_available`, not verified on 25.10); the
   others stay manual, read in their web interfaces.
9. **Guests kept off** (Windows, Linux desktops) receive nothing while off. Smallest correction: patch before use;
   which Linux desktops still exist is not recorded.

## Not verified

Nothing on this page was read from a host by TASK-132: the worker that wrote it has no credentials. The probe was run
once, read-only and unprivileged, on the machine it was written on, to check that it runs and what it prints. The
mechanisms marked assumed, the stale entries (taken from `docs/handoff.md` and NetBox's `retired` list) and the
alerts are unverified on live data: their expressions were evaluated offline only (tests/observability.py's
evaluator, not vmalert or VictoriaMetrics), the dashboard was not opened in Grafana, and the timer unit was not
installed or started. The lead's observations above are the lead's, recorded as reported.
