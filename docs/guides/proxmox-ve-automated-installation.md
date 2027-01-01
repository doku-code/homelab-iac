---
title: Proxmox VE automated installation
description: 'From a validated deployment input to a host-specific Proxmox VE installer ISO: stages, plan digest, refusals, what the installer checks and what the tooling adds, artifact disposal.'
published: true
tags:
- guide
- current
- proxmox
- installation
- bare-metal
editor: markdown
date: '2027-01-01T00:00:00.000Z'
dateCreated: '2026-12-30T00:00:00.000Z'
---

# Proxmox VE automated installation

> **ID:** GUIDE-proxmox-ve-automated-installation · **Type:** guide · **Status:** current · **Updated:** 2027-01-01 · **Source:** Homelab/homelab-iac · commit [0dd80e08f2a5](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/0dd80e08f2a50254879122330d3e516a5cd6828b/docs/guides/proxmox-ve-automated-installation.md) · `docs/guides/proxmox-ve-automated-installation.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/guides/proxmox-ve-automated-installation.md)
>
> **Related:** [Proxmox VE 9.3: automated installation (pins and the behaviour the generator relies on)](/docs/reference/external/proxmox-ve-9-3-automated-installation) · [Proxmox Backup Server 4.2: unattended installation, proxmox-backup-manager and the cluster side](/docs/reference/external/proxmox-backup-server-4-2-unattended-installation-proxmox-ba) · [ThinkStation P340 Tiny with Intel AMT: operator procedure, phases A to M](/docs/guides/operator-procedure-p340-amt) · [Beelink mini PC (`pve-rack`, former `pve-infra`): operator procedure, phases A to M](/docs/guides/operator-procedure-pve-rack) · [Discovery and installation USB sticks: preparation on the Mac](/docs/guides/operator-media-preparation-mac)

Steps 1 and 2 of #1107: the discovery collector and its observation (#1105), and from a validated deployment input
to a host-specific installer ISO, offline. It covers the reusable package `tools/doku_proxmox_bootstrap/` (incubated here
until it gets a repository of its own; no site value inside it), the site's settings
`services/proxmox-install/settings.yaml` and the entry point `scripts/proxmox-install.py`; and step 3's two runs on a
disposable VM, `scripts/proxmox-install-validate.py` (the live-stick discovery route and the installation itself).
Not here yet: the resolve, secrets and reconcile stages and the input stage's derivation from NetBox (doku-netbox-sdk
#1137, doku-secrets-sdk #1136), a prepared probe stick, the target-side gate, and the profile and operator guide for
the first physical candidate (#1108): the former `pve-infra`, reinstalled as `pve-rack`: same machine, same NetBox
device, 16 GiB, standalone permanently (#1099 comment 5007, #1189); its device directory is
`.local/proxmox-install/pve-rack/` (#1148). NetBox still names the device `pve-infra`: the observation stage needs no
NetBox name, and the device is renamed through the lifecycle before its deployment input is built: `make netbox-repurpose`
with that observation, then `make netbox-apply` with its plan (doku-netbox 0.5.0, #1104), so the input's `target.name` is `pve-rack` when the later stages run. Nothing in this tooling wipes or installs a physical machine: that needs
the operator's confirmation on a decision work package.

## Stages

Each stage is its own command, idempotent, and stops at the first refusal (exit 1, with every reason found).

| Stage | Command | Reads | Writes (`.local/proxmox-install/<device>/`, mode 0700) |
|---|---|---|---|
| discover | `make proxmox-install-observe PROXMOX_DEVICE=<device> PROXMOX_HOST=<address>` | the machine (root SSH, read-only) | `observation.json` (0600) |
| discover | `make proxmox-install-check-observation PROXMOX_DEVICE=<device>` | `observation.json` | nothing |
| input | `make proxmox-install-check-input PROXMOX_DEVICE=<device>` | `deployment-input.json` | nothing |
| plan | `scripts/secrets.py run <path> -- make proxmox-install-plan PROXMOX_DEVICE=<device>` | the input, the settings, the root password (environment) | `plan.json`, `plan.txt` |
| iso | `scripts/secrets.py run <path> -- make proxmox-install-iso PROXMOX_DEVICE=<device> PROXMOX_PLAN_DIGEST=<digest>` | the same, `plan.json`, the authorized digest, the official ISO | `answer.toml`, `first-boot.sh`, `<device>-installer.iso`, `manifest.json` |

`<device>` is the NetBox device name; `<path>` is the Phase path the input's `secrets.root_password` names (the
secrets stage creates the password there, #1136). The official ISO is cached once in `.local/proxmox-install/iso/`;
`PROXMOX_ISO_DOWNLOAD=yes` fetches it when it is missing, and every use checks its SHA-256 against the settings.

The deployment input (`doku.deployment-input/1`, schema in the package's `schemas/`) is what the input stage builds from
the NetBox package's `doku.netbox-host-intent/1` (doku-netbox-sdk #1137) and the discovery observation (stage E of the
mandate's extension; a later step, not #1105); until then it is written by hand from them. It holds no secret: the password is a reference. Every disk the observation saw is in it,
each a `target` or `excluded`, with its udev identities and its storage signatures (fingerprints, not contents).

## Discovery

The package's collector (`collector.py`, one file, standard library only) prints a `doku.hardware-observation/1`
(schema in the package's `schemas/`): the system (`identity.system.version` included: some makers, Lenovo for one,
put the model's name there; the NetBox package reads it, #1137), board, chassis and firmware identities, boot mode,
Secure Boot and TPM, CPU, memory and its modules, every disk with its udev properties (the exact values an installer
filter matches), size, bus, removability, negotiated PCIe link and storage signatures, every physical network card with
its permanent MAC, link and udev names, the management devices (IPMI, Intel ME), and what could not be read
(`anomalies`). It reads `/sys`, `/proc` and udev's database and runs four programs, each in one exact form:
`dmidecode -t 17`, `ethtool -P <card>`, `wipefs --no-act --json /dev/<device>` (`--no-act` never erases), and its own
interpreter with a constant reader (`python3 -I -B -c <reader> /dev/<device> <size>`) that opens every disk and
partition read-only and reads its first and last MiB: what `wipefs` reported, or did not, is believed only when both ends
read in full (the exact byte count). A constant that differs, or an argument too many, is refused in the code; a device
or card name outside the names a program is given is noted and that device left unread. The tests run a whole
collection under an audit hook that fails on any write-mode open, mutating `os` call or started program. Each program
runs in a child process with 60 seconds; one that does not die when killed (a device in uninterruptible I/O) is
abandoned, not waited for, and none starts after the collection's 15 minutes.

What a failure reads as (rule: failure is not absence, nothing fabricated):

- a value that could not be read is `null` (removable, rotational, carrier, IPMI, Intel ME, TPM, CPU sockets, threads
  and virtualization, memory modules when `dmidecode` failed), never `false` or empty; a disk whose `removable` is
  unknown is never a target, and the plan says "removable unknown" for an excluded one;
- a firmware placeholder (`Default string`, `0123456789`, an all-zero or all-F UUID in either byte order, the
  defaults some firmware ships) is never an identity: dropped and noted in the collector, and dropped again when the
  deployment input's identity is made. The list is a copy of doku-netbox's (`hardware.py`), kept equal by hand;
- a disk seen but not described (size unreadable or 0, a name outside printable ASCII), a partition list or block
  device list that cannot be read, a disk whose signatures or ends could not be read: the observation is kept and says
  so, and no deployment input is made from it. A removable device of size 0 (a card reader without a card, a BMC's
  virtual media) is `no-medium`: noted, and planning goes on;
- a disk behind USB is `usb` even when its bridge reports ATA (the sysfs path runs through a USB controller); an SD card
  in a built-in reader is removable;
- a card's permanent MAC comes from `ethtool`, or from the kernel when it marks the current address as the card's own;
  otherwise it is unknown and the card cannot be the management card, whose udev name must be `enx` and that MAC (the
  installer's filter).

Storage signatures leave as fingerprints: the first 32 hex digits of SHA-256 over type, offset, UUID, label, the disk's
first filter identity and the partition number (0 for the disk). A GPT header or an unlabelled filesystem looks the same
on every disk; with the disk's identity in the seed, an approval for one disk never covers another.

- On a running system: `make proxmox-install-observe` pipes the collector to `python3 -I -B -` over root SSH (strict
  host key checking, no agent or forwarding, 17 minutes and 16 MiB at most). Nothing is installed or left by the
  collector; the login itself writes the host's own journal and login records, as any SSH login does. The result is
  checked and kept (0600) in the device's directory with the SHA-256 of the bytes sent. It prints the end of the system
  serial and UUID with "not proven to be `<device>`: compare with the label": an address is not an identity. An
  existing observation of another machine (another serial or UUID, or none to compare) is never overwritten.
- On a machine not installed yet: boot a stock live system (for example Debian live) from a stick, copy `collector.py`
  to it, run `sudo python3 -I -B collector.py > observation.json` and copy the file into the device's directory, then
  `make proxmox-install-check-observation`. The collector writes nothing to the machine's disks; the redirection is the
  operator's, onto the stick. Booting the stick changes the firmware's boot order on some machines.

### The live-stick route, proven on a VM

Before a physical machine, `make proxmox-install-live-discovery PROXMOX_VALIDATION_APPROVED=yes DISPOSABLE_OWNER=<who>`
(`scripts/proxmox-install-validate.py live-discovery`; #1107 step 3, comment 4769) shows on a disposable VM that this
route leaves an old installation untouched. It takes a `live-discovery` slot of the [disposable workflow](/docs/guides/disposable-vm)
(UEFI, an 8 GB disk on scsi1, a 1 GB disk on scsi2); from its Debian system it makes scsi1 look like an old Proxmox VE
disk (GPT, an EFI partition, the `pve` volume group with `swap`, `root` holding one file, the `data` thin pool, left
inactive) and scsi2 a FAT stick labelled `DOKUSTICK` carrying `collector.py`. With the VM stopped it reads the
SHA-256 of the whole old disk through the host (root SSH to `pve-lab`, as `scripts/pin-guest-hostkey.sh`), puts the
stock Debian live image pinned in `services/proxmox-install/settings.yaml` (`live`: URL, published SHA-256, the first
menu entry's kernel, initrd and parameters) on `media` (the host downloads and checks it), attaches it as CD-ROM on
`sata0` (`ide2` is the VM's cloud-init drive; a taken `sata0` is refused) and boots it. The slot's lease is checked to be
this run's right after the slot lock, before the host writes to the VM and before the teardown. The image has no guest agent, so the run uses the serial console: its GRUB menu has no timeout and draws
only on the screen, so the run opens GRUB's command line, sends its output to the EFI console (which OVMF copies to
the serial port) and boots the stock kernel with the stock parameters less `quiet splash`, plus the serial console and
`PROXMOX_EXTRA_PARAMETERS` (plain words, to find a parameter that keeps the disk untouched if it changes). Then it
types the operator's lines (below), reads the live system's state before and after them (the `pve` volumes, swap in
use, block devices mounted, the collector's tools, the kernel's command line) and reads the observation back. After
the power-off it reads the SHA-256 again and detaches the CD-ROM. Every end (a failure, Ctrl-C, SIGTERM, SIGHUP) then
stops the VM at once (a fixed host script, this lease's VM only: the live system has no guest agent and GRUB ignores a shutdown),
removes the CD-ROM and destroys the VM with the guarded `down`; the image leaves `media` only if this run put it there
and the VM is gone. What could not be removed is listed in the result's `leftovers`, with the command.
`DISPOSABLE_KEEP_ON_FAILURE=yes` keeps everything after a failure. The run passes on the old disk's hash unchanged, no
swap from it and nothing of it mounted, the tools present, the kernel's command line holding every word typed, and the
observation read back and valid. What the live system does with the `pve` group is recorded, not decided on
(`live.boot.pve_volumes`, `live.end.pve_volumes`: activated, not activated or not read, with the `lvs` lines). Result in
`.local/proxmox-install/validation/live-discovery-<time>/`: `result.json` (each check and observation), `report.md`
(for the work package), `console.txt` (the serial console).

Measured (two runs on `pve-lab`, 2026-12-31, #1107 comment 4798): the stock live system activates the old disk's `pve`
group (the thin pool, `root`, `swap` and the thin volume) and writes nothing to the disk: its SHA-256 is the same
before and after, no swap comes from it and nothing of it is mounted. `nolvm` changes nothing (the group is activated
all the same), so the operator adds no boot parameter. GRUB answers on the serial port, the live system logs in by
itself and its power-off asks nothing. Not tested: a thin pool that was not shut down cleanly.

At the live console the operator picks the first menu entry, `Live system (amd64)`, and types, exactly as the run
does (`doku_proxmox_bootstrap.live.OPERATOR`):

```sh
sudo mount -o uid=$(id -u),gid=$(id -g) LABEL=DOKUSTICK /mnt
sudo python3 -I -B /mnt/collector.py > /mnt/observation.json; echo collector exit $?
sync; sudo umount /mnt
sudo poweroff
```

If the power-off asks to remove the medium and press Enter, Enter (the run does the same, and its report says so).

Not provable on the VM: the live medium is a CD-ROM there (the collector leaves it out by design; a stick must show
as `usb` and removable), the stick is a SCSI disk, and a machine's firmware (its boot order, Secure Boot keys) is its own.

`check-observation` prints what the operator chooses the target from (unknowns and unread signatures in capitals; every
value from the machine cleaned of control, format and line-separator characters before it is formatted, here, in its
refusals and in `observe`) and exits 1 when no deployment input may be made from the observation. An observation
holds serials and MACs: it stays in `.local/`, never in Git or on a work package. The committed
`tests/fixtures/hardware-observation.json` of the package is the collector's output for a synthetic machine, checked to
stay current: doku-netbox copies it as its contract fixture (#1137). The package's `observation` module turns an
observation into the deployment input's parts (the identity, every disk as target or excluded, the cards); which disk
is the target and which signatures may be destroyed stay the operator's choice and NetBox's intent. Reconciling an
observation with NetBox (fill what is empty, report conflicts, never delete) is doku-netbox-sdk's (#1137).

## The plan and its digest

`plan.txt` is the operator's plan: the intended machine and its observed identity, the target disk and its selecting
identity, the excluded disks, the existing signatures and which are approved for destruction, the network, the
hostname, the release and profile, the credentials (references only), the NetBox changes (none from this stage), the
expected changes, the known limitations and the operator's actions.

`plan.json` carries the digest the destructive authorization is bound to. It covers the asset (NetBox id, asset tag,
system serial or UUID), the target and excluded disks' identities, the management card's MAC, the digests of the
deployment input, the answer file, the first-boot script and the source ISO, every pin of the assistant with the
commands its container runs, and the expiry. The expiry is the observation's time plus `plan_validity_days`: planning
again gives the same digest and the same expiry, never new days, and an observation older than that gives no plan
(observe again). The time the plan was made is not covered.

The iso stage needs the digest the operator authorized (`PROXMOX_PLAN_DIGEST`). It recomputes the plan from the same
inputs and refuses when the authorized digest is not that plan's, when `plan.json` differs from it (with the parts that
changed), when `plan.json` was altered (its digest no longer matches its content, its expiry included), or when the plan
expired. An authorization covers one digest: re-planning after a change gives a new digest, which needs a new
authorization; the iso stage never builds from a plan nobody authorized.

The answer file is reproducible: the root password's SHA-512 crypt uses a salt derived from the asset (unique per host,
stable across runs), so the same password on the same host gives the same file.

The host's timezone is a zone of the zone table (`Area/Location`, such as `Europe/Zurich`), not every name the zoneinfo
database knows: the assistant refuses `Etc/UTC` at the iso stage ("timezone 'Etc/UTC' is not valid", the installation
run on pve-lab, comment 4849 on #1107). The schema checks the form only; the assistant checks the zone.

## What the installer checks, and what this tooling adds

What the installer checks itself (Proxmox's automated installer, read in its source through a summary, design
comment 4616 on #1107; not yet observed):

- a disk filter that matches **no** disk stops the installation, and with `reboot-on-error = false` the machine stays
  on the error: a stick made for another machine (another disk serial) installs nothing;
- a filter that matches **several** disks does not stop it: ext4 and xfs take the first match, ZFS takes them all;
- nothing in the documentation says it refuses a disk with existing partitions, LVM or a ZFS label: assume it
  overwrites;
- a card filter that matches nothing makes the network setup fail; whether before or after partitioning is not
  known.

What this tooling adds before an ISO exists:

- the disk is selected by one exact udev identity (`ID_SERIAL`, else `ID_SERIAL_SHORT`, else `ID_WWN`), never by a
  device name, never a glob; an identity another observed disk shares is refused (the installer would take either);
- the card by its MAC (`ID_NET_NAME_MAC`), one management card, no duplicate;
- exactly the profile's number of target disks; no removable or USB target; a target smaller than the profile's minimum
  refused;
- every signature on a target must be approved for destruction by its fingerprint, and an approval must name a
  signature the observation saw; an excluded disk approves nothing; an excluded disk holding what the new installation
  would meet is refused: a ZFS pool beside a ZFS profile (it could be imported in place of the new root pool), an LVM
  physical volume beside ext4 or xfs (the installer renames an existing `pve` volume group, a write to a disk the plan
  says it keeps; from memory, to be observed in step 3); signature kinds are a closed list;
- only a NetBox device in `planned` or `staged`, outside any cluster, is installed; a repurposed or replacement device
  names the identity it replaces, recorded as retired; discrepancies between NetBox and the observation are resolved
  first;
- the official ISO's SHA-256 and the assistant's pinned version and image; the answer validated by the assistant, and
  the answer embedded in the ISO read back (`inspect-iso`) and compared with the planned one. Each run gives the
  container a fresh directory of its own as `/work` (the answer and the first-boot script only, never the plan or the
  input), removed when the run ends, so a container left running by an interrupted build writes nowhere that is used;
  the official ISO is mounted read-only as `/source`, and `prepare-iso` stages its copy of it in `/work`
  (`--tmp /work`: by default it stages beside its input, which a read-only mount refuses); `/work` needs room
  for that copy and the new ISO, about twice the official ISO's size;
  the ISO gets its final name only after the comparison and is removed again if its manifest cannot be written. A
  failed run leaves no ISO, read-back or manifest; a plan with another digest removes the ISO and manifest of the
  previous one;
- a refusal never repeats a value under `ssh_public_keys` or `secrets` (a private key or a password pasted by mistake
  stays out of logs), and the container client's environment holds no password;
- the device name given on the command line must be the input's `target.name`.

The media itself never checks the system serial or UUID: if the pinned disk were moved to another machine, only the
card's MAC filter would stand between it and an installation there. The asset check is the operator's until the gate of
step 3.

What neither covers yet: a disk added or swapped **after** the observation. The answer file still selects only the
pinned identity, so another disk is not selected, but a second disk with the same identity would be. The target-side
gate of #1107 step 3 re-checks the observation on the machine before the installer runs.

## The installation, proven on a VM

`make proxmox-install-validate-install PROXMOX_VALIDATION_APPROVED=yes DISPOSABLE_OWNER=<who>` (optionally
`PROXMOX_ISO_DOWNLOAD=yes`, `DISPOSABLE_KEEP_ON_FAILURE=yes`; `scripts/proxmox-install-validate.py install`; #1107
step 3, comment 4727, decisions in comment 4779) takes an `installer` slot of the [disposable workflow](/docs/guides/disposable-vm)
(UEFI, 2 cores, 4 GiB, the Debian disk, an empty 32 GB target on scsi1, a 4 GB disk on scsi2) through the whole route,
in about an hour, with docker or podman for the assistant:

1. From the VM's Debian system: scsi2 gets ext4 with one file; the package's collector observes the VM as it would a
   machine; the VM powers off. Through the host, with the VM stopped: the SHA-256 of the whole Debian disk (scsi0), of
   the target's first 64 MiB (which must be zeros: the target starts blank) and of the whole scsi2.
2. The deployment input from that observation (`validation.vm_input`: the target scsi1 by its identity, every other
   disk excluded, the slot's address, the controller's public key, the domain `validation.invalid`), then
   `check-input`, `plan` and `iso` as an operator runs them; the run authorizes its own plan's digest (its target is a
   disposable VM; the operator's approval is the Make target's). The root password is generated in the process and
   handed to the stages' environment only: it is never stored or printed, and the run checks it is in no file it keeps
   and not in the answer.
3. Two negative installers from the validated answer (`validation.negative_answer`, marked as such on its first line,
   with a plan whose digest no operator could authorize; built by the package's `iso.build`, which the `iso` stage would
   refuse): a disk serial no disk has, another card's MAC. Each is booted from its CD-ROM alone (`order=sata0`: when it
   does not boot, nothing does, so Debian cannot stand in for it). The CD-ROM and the boot order are two `qm set` calls,
   and the VM starts only when its configuration reads back exactly the order asked for: in one call, qemu-server
   appends the new CD drive to the order the VM had before and may write that over the `--boot` given with it (run 4
   of #1107: `order=scsi0;sata0`, and the VM booted Debian). The VM must stay on for 15 minutes with the Debian address
   silent on port 22 the whole time (`negative.<case>.debian_silent`), and scsi0, the target's first 64 MiB and scsi2
   must be unchanged afterwards (beyond those 64 MiB the target is not compared). A picture of its screen is taken (a
   screen not taken, or of one colour, fails its case) and named in `report.md`: that it shows the installer's own
   error for its case is read by a person, so assumptions 1 and 2 read "to be confirmed on the screenshots". Each
   installer leaves `local` right after its run.
4. The installer: the VM must power off within 30 minutes, the target must be written, scsi0 and scsi2 left alone
   (scsi0 is compared for the last time here: Debian boots next). The wait stops at once, with the reason, when the
   Debian address answers on port 22: the installer opens no SSH, so the VM booted Debian. The negative runs' 15
   minutes prove something only if the installation took less, which is checked. While it installs, the installer environment takes a
   DHCP lease on the LAN (seen in runs 4 and 5 of #1107); the answer's static address is the installed system's.
5. The installed system's first boot: the host key it shows on the network (`ssh-keyscan`), then the ACPI power button.
   Debian again from scsi0: it must boot as itself and be `running` (`degraded` fails), and it reads the installed system with that system off
   (`validation.READ_INSTALLED`: its host keys, the first-boot report, the login screen's file). Only if the two
   channels show the same Ed25519 key is it pinned, in the run's own `known_hosts`.
6. The second boot, as root over SSH with that key: the pinned release, the hostname and address of the input (the
   first-boot report's hostname and proxmox-ve the same as the live system's), the machine the plan was bound to (its
   management card's MAC on an interface, the firmware's UUID and serial the plan's: `installed.identity`), the
   first-boot report with every fact recorded with exit status 0 and the pinned key's fingerprint (and its `done` mark
   a UTC time, not before the plan, and the same as after the first boot: it ran once), standalone, root login by key only (set by the first-boot script), no plain password and no private key but those an installation generates
   (each scan must prove it ran). Then the power-off, and scsi2 checked once more.

The generated installers go on `pve-lab`'s own `local` storage only (`doku-validation-<vmid>-<case>.iso`, never shared
storage), one at a time, through fixed host scripts that refuse any other VM, name or storage, refuse an upload unless
`local` has room for it and 2 GiB more, check its size and SHA-256, and boot, stop or power down only this lease's VM
(each checks the lease and the tag itself). At every end they leave `local` and the work directory, with the answers
(they hold the password's hash) and any `run-*` directory an interrupted build left (its container is removed first);
an interruption or an error during that cleanup is recorded, and the result, the report and what is left are still
written. A slot that holds another lease by then is not touched: the result says what is left, with the command.
`DISPOSABLE_KEEP_ON_FAILURE=yes` keeps the VM, never the installers; the output then says its CD-ROM may still name a
removed installer (`qm set <vmid> --delete sata0`). The assistant's output goes to the log, never to standard output. Result in
`.local/proxmox-install/validation/install-<time>/`: `result.json` (each check and the ten assumptions of the step 1
review, each proven, failed, "to be confirmed on the screenshots" or "not provable on a VM"), `report.md` (for the work package), the observation, input, plan
and manifests, what the installed system printed, the negative runs' screens, and `installation-result.json`, the
installation's `doku.installation-result/1` from the package's producer, written after the last check with every
check of the installation (`install.*`, `installed.*`, `excluded.*`; [provisioning data
contracts](provisioning-data-contracts.md)), which `report.md` reads back. Not provable on a VM: the installation
stick as a candidate disk (the ISO is a CD-ROM there), a target with existing signatures, and the login screen itself
(its file is read).

## Profiles

Two sections of `services/proxmox-install/settings.yaml`, checked by the package (`cli.check_settings`; operator,
#1176 section 15 and #1099 comment 5007; #1189). The operator: "Hardware management capabilities and cluster membership
must remain independent configuration decisions." So the management interface is the hardware profile's and standalone
or member is the deployment profile's; each of the four combinations validates (`test_hardware.py`).

**Hardware profiles** describe a machine model: the NetBox device types they cover, the inventory (`netbox`), the
discovery method (`live-stick`), the management interface (`none`, `amt`, later `ipmi` and `redfish`), the capabilities
known (none listed before they are observed) and the deployment profiles the model may receive. That pairing is
declared, not yet enforced: the input carries no device type, so a P340 input naming `rack-utility` would pass; the
input stage checks it when it builds the input from NetBox (#1104). A device type has one
hardware profile; machines of one model share it and keep their own identities from NetBox and their observation, never
from Git. `lenovo-p340-tiny` covers the three P340 (AMT as planned, to be confirmed by discovery); `beelink-mini-s`
covers `pve-rack`, the former `pve-infra` (no out-of-band management: AMT is treated as unavailable unless discovery
shows it).

**Deployment profiles** describe what is installed and for what: the role, `cluster: standalone | member`, the storage
and the end of the installation. The deployment input names one (its `profile`), and its `intended_cluster` must agree:
none for a standalone profile, a cluster's name for a member's.

| Profile | For | Cluster | Storage |
|---|---|---|---|
| `rack-utility` | `pve-rack`: a non-critical rack utility host | standalone, permanently | one disk, LVM on ext4 |
| `cluster-member` | the three P340, one profile shared | member | one disk, LVM on ext4; a second disk stays untouched |
| `validation` | the disposable validation machines | standalone | one disk, LVM on ext4 |

`validation` equals `rack-utility` on every key but its description and role (`tests/proxmox-install.py`), so the VM run
proves what `pve-rack` installs, and the P340's storage with it: one NVMe for Proxmox, LVM on ext4, never a mirror; a
second NVMe is optional, holds guests, and the installation never touches it (operator, 2027-01-01, #1099 comment 5545).

Each installs on one disk of at least 32 GB and powers off when done: the stick would otherwise boot the automatic
installer again. The package also installs one multi-disk shape, a two-disk ZFS mirror (`disks: 2`, `zfs.raid: raid1`;
#1236): an answer file holds one value per filter key, so the first target is named by its first identity key
(`ID_SERIAL`) and the second by the next key it has that the first does not use (`ID_SERIAL_SHORT`, else `ID_WWN`),
with `filter-match = "any"`; the input is refused unless each filter matches exactly one disk of the input, and when the
second target has no such key. That the installer then takes exactly these two disks is an assumption until a
validation run shows it, and the plan says so. The mirror is a validation profile only (`validation-mirror-zfs`, made by
`validation.validation_profiles`), not one of the site's, until a machine's plan confirms a layout (the lead, #1236
comment 5322). So is `validation-nvme-ext4`, the storage-protection NVMe cases' profile: `validation` with a 16 GB
minimum, because `validation` keeps rack-utility's 32 GB and an NVMe image of that size does not fit the validation
host's `local` (the installer itself only needs the swap to be at most half the disk). Whatever settings file a stage
is given, it refuses a profile on two disks that is not the validation mirror, and a profile of either name that is not
exactly what that name makes from `validation` (`validation.check_validation_only`); an input naming either is
refused unless its domain is `validation.invalid`, the validation machines' own.

**`member` joins nothing.** A member profile installs the same standalone system as a standalone one: joining the
cluster stays a separate, approved operation. The answer file and the first-boot script contain no cluster command
(`pvecm`, `pvesh`, the cluster API, starting corosync or writing its configuration); the one mention of corosync is the
first boot's read of whether the host is a member. `test_hardware.py` proves it for both values, and that the answer
file is the same for both; the plan report says the profile's role and membership beside "no cluster join".

## Credentials

The root password is generated by the secrets stage in Phase (#1136), injected by `scripts/secrets.py run`, hashed with
`openssl passwd -6` (the password on standard input only); only the hash enters the ISO. SSH: public keys only (the
controller identity's, decision 4 on #1107); no private key on the media; the host keys are generated on the installed
system, and the first-boot script writes their fingerprints to the console's login screen as the second channel. Over
SSH, root logs in with a key only (the first-boot script's one setting); the password stays for the console and the
web interface.

## First boot

`first-boot.sh` runs once on the installed system (`ordering = fully-up`): the host key fingerprints on the console
first, then a read-only report under `/root/doku-install-report/` (versions, disks, addresses, standalone or member),
one file per fact, each recorded with its exit status. It configures one thing: root logs in over SSH with a key only
(Proxmox VE sets `PermitRootLogin yes`), through the drop-in `/etc/ssh/sshd_config.d/10-doku-root-key-only.conf`
(`PermitRootLogin prohibit-password`), checked with `sshd -t` before ssh reloads and removed again when the check
fails (#1107, review 2, decision 3); the console and the web interface keep the password. It joins nothing and sends
nothing: the post-installation verification and the Ansible handoff read it over SSH (later steps).

Its last step writes the report onto the provisioning stick, when exactly one is attached (#1236, comments 5488, 5493 and 5510): a whole disk that is removable and on USB, with one partition labelled PROVBOOT and one PROVDATA, whose PROVDATA holds the stick's manifest (`stick.json`, contract `doku.provisioning-stick/1`). PROVDATA is first mounted `ro,noload` to read the manifest, then unmounted; only a disk whose manifest is a provisioning stick's is mounted read-write, for the write only. Both mounts are `nosuid,nodev,noexec,nosymfollow` with `errors=remount-ro`, whatever the file system's own error behaviour. The report goes to `results/<host>-<time>.json` (`doku.first-boot-report/1`), created exclusively (an existing file is never overwritten). It runs once (its log, `/root/doku-install-report/stick`, written before it starts, marks it), detached from the first-boot script (`systemd-run --no-block`, at most 300 s), each command bounded to 20 s with a kill 5 s later, the mount point unmounted whenever it is mounted; every error is logged and ignored: it can neither fail nor hold up the first boot. Two such disks: none is used; none: nothing changes. Nothing on the stick is executed, and only its manifest is read. The file is a claim, not a proof: the controller compares it with what the verification reads over SSH and never marks a host installed from it alone.

## The single stick (#1236, to be proven on a VM)

One USB stick for discovery and the installation, instead of a live stick and a host-specific installer ISO (the
[feasibility assessment](/docs/investigations/single-provisioning-stick-feasibility-of-one-usb-medium-for), #1234). It
is built in files, without root, in the pinned assistant container (`stick.py`):

- `release` (once per Proxmox release and first-boot script; no secret):
  `python -m doku_proxmox_bootstrap release --settings S --workdir R --source-iso ISO` runs `prepare-iso --fetch-from
  partition --on-first-boot <script> --pxe` on the official ISO, reads it back with the container's xorriso (the mode
  and label, the product and release, the first-boot script's digest, no answer file; `inspect-iso` cannot read a `--pxe`
  output), takes Proxmox's own signed shim and GRUB from it, and writes `R/release/` with its `SHA256SUMS` and `release.json`.
- `stick` (per approved plan): `... stick --settings S --input I --workdir W --release R/release --live-iso L
  --authorized-digest D [--serial-console]` passes the iso stage's gate (the saved plan, unaltered, not expired, its
  digest the authorized one) and writes `W/<target>-stick.img` (mode 0600) and its manifest: GPT with `PROVBOOT`
  (Debian 13's signed shim and GRUB, pinned in `settings.stick` by their snapshot.debian.org address and SHA-256, our
  menu and its `grubenv`, Proxmox's shim and GRUB), `PVEREL` (the release), `PROVLIVE` (the pinned live image),
  `PROXMOX-AIS` (the plan's answer) and `PROVDATA`, each sized to its content. The manifest names the shim and GRUB
  versions, the partitions, the plan digest and its validity. `mkfs.fat` prints "Warning: block count mismatch: found
  … but assuming …" once per FAT partition (`PROVBOOT`, `PVEREL`, `PROXMOX-AIS`): with `--offset` it counts from the
  partition's start to the end of the image file, and the recipe gives it the partition's own size, which it uses
  (dosfstools 4.2, `src/mkfs.fat.c`). The warning is harmless. Giving the size it "found" instead would run the file
  system past its partition.

The menu boots discovery by default; the installer entry exists only after its one-time flag was found, cleared and
read back cleared, and it chainloads Proxmox's shim, whose GRUB adds the ISO to the installer's initial RAM disk
(`newc:proxmox.iso:/pve.iso`, after `rmmod tpm`). The image holds the answer once built: it is sensitive, never
committed, published or copied to the installation media share, and deleted with the plan as the ISO is.

`make proxmox-install-validate-single-stick PROXMOX_VALIDATION_APPROVED=yes DISPOSABLE_OWNER=<who>` (optionally
`PROXMOX_ISO_DOWNLOAD=yes`, which also fetches the pinned live image, and `DISPOSABLE_KEEP_ON_FAILURE=yes`) proves it on
a `single-stick` slot (the installer machine with 6 GiB; Secure Boot off, no TPM), as the installation run does up to
the plan and the release, then with four sticks on the same VM, each attached as a USB disk by one fixed QEMU `args` line whose only
variable is the image's path (derived and checked by pattern on the host) and booted ahead of the blank target:

- (a) the installer entry without the ISO in its initial RAM disk: its init must say "no device with valid ISO found";
- (b) the ISO in its initial RAM disk and no answer: "found proxmox ISO image inside initrd image" (experiment 1), and
  the installer stays on its error for 15 minutes;
- (c) the stick of the run's plan: experiment 1's line, then the installation from the answer partition (experiment 2)
  and every check of the installation run's steps 5 and 6;
- (d) the same stick again, its flag cleared by its own first boot: the live system's prompt and no line of the
  installer.

After each, the Debian disk, the target's first 64 MiB and the kept disk are compared as in the installation run. Each
stick is made just before its control and deleted from the work directory after it: the workstation holds the release
and one image at most (run 2 built all three first, about 4 GiB each, and filled the workstation's disk). Before the
lease the run is refused when the work directory's file system has less free than the release (the cached ISO and
512 MiB), one stick (its size from the layout) and 4 GiB left for the other sessions; an image still to fetch is counted
at its estimate (ISO 2 GiB, live image 4 GiB). Every
stop removes exactly the stick's `args` (and refuses any other), each image leaves `local` after its control (also when
removing the `args` failed), and the host is read before the run and after the destroy: no `args` on any VM of the
disposable range, no stick image. That read fails rather than answer "none" when `/etc/pve` is not mounted or `local`'s
directory cannot be named; a run that finds leftovers (of a killed run) refuses to start. SIGHUP (a closed terminal) is
handled as SIGTERM and Ctrl-C; only SIGKILL leaves things, which the next run's first read finds. `report.md` adds the
stick's size, its loaders' versions and the console lines each control showed; the kept console transcripts drop every
line naming a password or holding a crypt hash, as those lines do. The run is the lead's, on `pve-lab`,
after a security review of its host scripts. Not proven by it: Secure Boot and a TPM, power cuts around the flag, the
RAM minimum, removing the stick early, a real machine (the assessment's experiments 3 to 9).

The storage-protection cases (#1236 increment 2, built, not run yet) use the `storage-protection` machine (two 32 GB
targets, two 4 GB disks to keep) and two NVMe disks, which Proxmox cannot give a VM: each is a sparse raw image on
`local` (15 GiB, 16.1 GB, the NVMe cases' target, at or above their profile's 16 GB minimum; 2 GiB, a disk to keep, with an ext4 file system; before the lease the run asks for both images, a stick and 2 GiB free on `local`, about 23.4 GiB), root's only, named for the VM, attached by one fixed
QEMU `args` template per slot with a synthetic serial. The host scripts attach them only to a machine with those disks,
refuse to make them when either exists or `local` has less free than both images' whole size and 2 GiB, read the
`args` back before every start, and accept at every stop exactly one of six combinations (the stick, the stick with
both disks, both disks, both with the first booting first, both with the second given first for the "order" case, both
with the second reporting the short serial QEMU gives `scsi2` for the "ambiguous" case), refusing any other; the
leftovers read names the images too.

`make proxmox-install-validate-storage-protection PROXMOX_PROTECTION_GROUP=<group>` (`PROXMOX_VALIDATION_APPROVED=yes`)
runs one group of the cases on one VM at a time: `refusals` (a pool `rpool` or `dokuforeign` beside the mirror, a
volume group `pve` beside ext4: each refused at the input stage for the signature of the disk kept out, nothing made
after the input), `mirror`, `rpool-beside-ext4` and `pve-beside-zfs` (each on its own VM, so on blank targets), and
`nvme` (the NVMe target, the "order" case observed with the NVMe disks in the other order and installed with them in
the first, and the "ambiguous" case: a mirror whose second target's `ID_SERIAL_SHORT` an NVMe disk also reports,
refused at the input stage; when the VM's observation shows no such collision, the report says "not provable on this
VM" with what was seen). From the VM's Debian system the run installs lvm2 and, where a pool is made or listed, ZFS
built by DKMS from contrib of the VM's own release (its time in the report), so that Debian's own boots activate no
volume group and import no pool. ZFS is built for every kernel image in `/boot`, not only the one that runs: the first
refusals run lost it at the first restart, where cloud-init's package upgrade had installed a newer kernel that booted
then (#1236, comment 5409); apt's daily timers are masked so that no kernel arrives during the run, each boot of the
Debian system must then load the module or the run stops there, naming the kernel, and the report and every listing
record the kernel that runs and DKMS's state. It makes the foreign metadata, observes, and lists every disk's partition table,
signatures (`blkid -p`), importable pools (listed, never imported) and volume groups (read-only) before and after each
case. A refused case shows both that the refusing stage ran and that the protected disks are unchanged: every disk's
SHA-256 with the VM stopped before and after the refusal, every disk's listing (the kernel's device name and number
aside, which follow the enumeration from one boot to the next: #1236 comment 5433) and the kept pool or volume group
compared after it (the operator's requirement of negative tests). An installed case compares every disk that is no
target (the Debian disk and the 4 GiB ones whole, a larger one by its first 64 MiB) and its listing, and checks the mirror (one `rpool`, a mirror on exactly the two targets), the
kept pool or volume group (same name, same disk); the report gives the kept disk's listing in full for
`rpool-beside-ext4` and `pve-beside-zfs`. Not run yet: the host scripts and this run get a security review first.

### The single-media flow (#1236 increment 3, built, not run yet)

`... media-stick --settings S --workdir W --release R/release --live-iso L [--bundle W/bundle/<host>]...` writes a
stick with no answer, no flag and no plan: its live entry starts the flow on the console (`media.py`), and each bundle
(the `bundle` stage's directory: the input, the envelope, the settings and the root password's crypt, never the password)
lies on `PROVDATA`. Without a bundle it is the universal stick: it discovers and reports, nothing can be installed. At
each boot the flow identifies its own stick, clears what a live boot must not find in force (an answer file first, then
the flag), runs the boot step when a handoff waits, then discovery and the console; a confirmed handoff restarts the
machine into the boot step, which reads everything again and either arms the installer once or refuses.

- The live entry passes `live-media=removable-usb`: live-boot looks for its image on removable USB disks only, and
  mounts no other disk, not even read-only (which would replay an unclean ext4 journal). Its cost: a provisioning medium
  that does not present itself as removable USB (an SSD in a USB enclosure) does not start the live system. The flow
  refuses before any mount of its own when its disk is not removable USB, when the partition it started from is not the
  one GRUB passed (`doku.partuuid=`), or when another disk carries one of the stick's labels or identities.
- It also passes `nonetworking`: otherwise live-boot configures every wired card for DHCP, and the machine is on the
  network before discovery. Cards stay down; the flow raises each one briefly, without an address, to read its link.
- The launcher checks itself and the package against `SHA256SUMS`. That protects against an incomplete or corrupted
  copy, not against someone who can write the stick. Physical custody of the stick is the operator's.
- A stick is sensitive from the confirmation until its next live boot (the answer with its crypt is on it). Removing the
  crypt is an unlink: the password's strength is what protects it afterwards.
- The boot step refuses a confirmation more than 15 minutes old or from the future, and the envelope keeps its own
  window. Both times are measured by the machine's clock. An RTC kept in local time shifts the windows by its offset,
  and the confirmation's refusal shows both times. It compares the two boots without the kernel's device names, which
  follow the enumeration, and inside one boot exactly.
- From `h` on, while the handoff is in force, every screen shows a line saying that `q` restarts into the installation
  and `x` cancels the handoff; `x` works on every screen. Any other end of the console (an error, a termination, the
  terminal gone) clears the handoff and says so; Ctrl-C is ignored while the flow runs. A refusal's reasons stay on the
  screen until a key is pressed, and beside the refused handoff (`PROVDATA/refused/<time>-<digest>/refusal.txt`). Only a
  key pressed once its prompt shows counts: keys typed before it are dropped, as is a line typed before the question
  that picks one of several bundles.
- No network is configured. Each wired card that is down is set up for a moment to read its link (#1236, comment
  5510): IPv6 disabled on it first (no link-local address, so no router or neighbour solicitation and no duplicate
  address detection), no address, no DHCP; every such card set up first, then one wait of at most 20 s for all of them (a slow port is not read as without a link); its carrier and speed read; the card set down again. Whether a card is up is read from IFF_UP in its flags, not its operstate. A card already up, or
  whose IPv6 could not be disabled, stays "not read", and then only the base plan's card can be chosen. The console
  shows the link; the boot step leaves it out of its comparison across boots. A card whose own firmware sends frames
  (LLDP) does so outside what the flow controls. The run proves the silence on the VM by the frames its card sent.
- At each live boot the console names every first-boot report found on the stick (`results/`): its host, its time and
  its SHA-256, read bounded and never trusted.

`make proxmox-install-validate-single-media PROXMOX_MEDIA_GROUP=ext4|mirror|onsite` (`PROXMOX_VALIDATION_APPROVED=yes`, the
storage-protection runs' gates; built, not run yet: its host scripts get a security review first) proves the twelve
points of #1236 on one `storage-protection` VM with one reusable stick, the console driven over the serial port with
keys as an operator would. `ext4` changes the target on the console to the envelope's other candidate (the installation
result names the plan the console handed off); `mirror` installs the two-disk ZFS whose set the envelope fixes, and shows
point 4 as the refused exchange, a target kept out and the undo; `onsite` is the on-site selection below (the next
paragraph after the list). In order:

1. The kept disks (comment 5499 (c)): an old stick image on a 4 GB disk (the stick's labels, the flag set, an answer, a
   handoff) and an ext4 left unclean on the other (the VM stopped hard, its journal not replayed). A live boot of the
   universal stick must refuse before any mount; every disk and the stick are compared. The old stick is wiped from
   Debian before the rest (the flow refuses any copy of a stick).
2. Debian with the stick attached, under Debian's generic kernel (the tools step installs `linux-image-amd64` and makes
   it GRUB's default: the genericcloud kernel is built without USB, so the stick would not exist there; the first run,
   2027-01-01). `media.usb_ready` refuses before the wipe and the observation unless the kernel that booted is not a
   `-cloud-` one and exactly one removable USB disk is there. Then the observation, the input (the stick one more
   excluded disk), the plan, the envelope
   (for `ext4` the second 32 GB disk one more candidate, authorized in its second step), the bundle, the machine's stick.
3. Point 12: a stale plan and an expired envelope, each on a stick of its own built offline with a handoff already on it;
   the boot step itself must refuse each (its reasons in the report), nothing installed, the crypt removed, every disk
   as it was. After the key the run waits for the case's own line (the stale bundle offered without its credential,
   the expired one refused with no crypt left), never for a line of the refusal, and only then types `q`.
4. Points 1 to 7: the launcher's lines, screens 1 to 7, point 4, the host name, the handoff, `q`; the next boot's step
   arms; the installation powers off; only the targets written. The VM's card is counted on the host (its tap): the
   guest must have sent no frame over both live boots, or `media.network_silent` fails.
5. Points 8 and 9: the first boot with the stick attached (its report onto the stick), the installed system read with it
   off (`READ_INSTALLED`, or `READ_INSTALLED_ZFS` for the mirror: the pool imported read-only under an alternate root),
   the key pinned, the checks over SSH, and what waits for Proxmox's first-boot units (evidence).
6. Points 10 and 11: a live boot of the stick reads the report back, its SHA-256 the one the system's files give, names
   the machine's `used/` handoff and offers no bundle (review only; its crypt already removed), installs nothing and
   writes no disk.

`onsite` runs the same steps with an on-site selection's bundle: before the observation, Debian makes the first 32 GB
disk an existing installation (an LVM physical volume, `OLD_INSTALL`); the controller's stage makes the authorization in
its two steps from the intent (the input without its hardware), the run authorizing it as it does the ext4 group's
envelope; no control of point 12 (the ext4 group's). On the console nothing is preselected (no disk marked ERASE); the
disk is found by its serial line and chosen with Space, its one `lvm2_member` acknowledged with `a`, the card chosen on
screen 3; the host name alone must be refused, then the host name, a space and the disk's short identity confirm. The
second 32 GB disk and the kept disks must stay unchanged. Debian with the stick attached reads the handoff back from
`used/` (`READ_USED`, read-only, the journal not replayed): the plan the boot step armed, bound to that disk alone, whose
input the installation result and the verification use.

The stick's `args` are two fixed templates of their own with `removable=on` (ahead of the boot order for a live boot,
without a boot index when attached), in the list every stop compares exactly. `report.md` gives each point with the
checks that show it; the screens are kept as text. Each live boot's console is written to `console-<boot>.txt` as it
arrives (whole lines, through the same filter as the report), so it can be read while the run goes on and survives a
failure; a control stops at the first awaited line that does not come, naming it and the console's last line, and never
types a key blind (the second ext4 run, 2027-01-01).

### On-site selection (#1236, the operator's reprioritization of 2027-01-01; built, offline tests only)

For a machine the controller has not observed, in one visit: boot the stick, read the hardware summary, choose the
disk and the network card, review the host name and the network values, read the final summary, type the host name,
install. The controller makes the machine's bundle with no hardware identity (`... onsite-bundle --settings S --intent
N --workdir W --decision REF [--valid-hours H]`): the intent of one named host (host name, domain, address and prefix,
gateway, DNS, profile, public keys, the secret reference), in two steps, the authorization's digest authorized between
them, valid 24 hours by default and at most 72 (several machines racked over more than one day). Its contract:
[`doku.onsite-authorization/1`](/docs/guides/provisioning-data-contracts).

- One target disk exactly, a profile of one disk (ext4 on LVM for the P340; a second NVMe may be absent or an identical
  model and stays untouched). Nothing is preselected: no disk is the target and no card the management card until the
  operator chooses them.
- The storage screen lists each disk's kernel name, model, size, serial and existing signatures. The stick, a
  removable or a USB disk and two disks that no stable identity tells apart are never offered (`never`). The target's
  signatures are acknowledged one at a time (`a`); until each is, the plan is refused. Every other disk is excluded and
  never written: the answer file selects the target by its identity alone.
- The card is chosen among the wired cards with a link (read as the flow reads links). The host name, addresses and
  DNS are the intent's and shown for review only: a different value is a change for the controller (a new bundle),
  not typed here.
- A known machine is never offered an on-site bundle (review 5559, finding 1): when a bundle's input names this
  machine, usable or not, only that bundle is offered (an unusable one: review only), without a question. A machine a
  `used/` handoff names was installed from this stick already: no bundle at all, review only. For both, one value of
  the identity (the serial or the UUID) is enough; a bundle whose input cannot be read may name the machine, so no
  on-site bundle is offered either (review 5565). The console says which applies. With more than one on-site bundle and none naming the machine, the launcher asks for the host name of the
  one to use; anything else, or no bundle, is review and report only.
- The approval screen shows every signature kind of the target in full, the machine's serial and UUID, and, for an
  LVM, ZFS or RAID member, `THIS DISK HOLDS AN EXISTING INSTALLATION`. On site such a disk is confirmed with the host
  name, a space and the disk's short identity (the last six characters of its serial, shown in the prompt): the host
  name is the new host's and would not show the mistake on the wrong machine (finding 2).
- From the plan on nothing differs from a known machine: the typed confirmation bound to the plan's digest, the 15
  minutes, the boot step's rechecks (the authorization's digest and window, the settings and first-boot script it
  binds, every field of the intent), the one-time flag, the crypt removed after use or refusal. A refused handoff that
  is unreadable or does not name this machine removes every on-site crypt (which one it came from is unknown). An
  authorization expired by the stick's clock is reported and not offered; its crypt stays (a clock that runs ahead
  must not cost the next machines theirs): it goes with the image at the workstation. The stick keeps each reading
  the console uses (`observations/*-console.json`: the start reading and each re-read), so the input's observation
  digest names a kept file.
- The site's stick, for the three P340 first (pve-rack is installed from the official stick, and the wrapper refuses
  it until its repurpose plan is applied): `make proxmox-install-onsite-stick PROXMOX_DEVICES="pve-k3s-01 pve-k3s-02
  pve-k3s-03" PROXMOX_DECISION='<work package and comment>' PROXMOX_COUNTRY=.. PROXMOX_TIMEZONE=..
  PROXMOX_KEYBOARD=..` (the keyboard the operator types on; the three are required, the repository declares none)
  (`scripts/proxmox-install-onsite.py`) makes each host's intent from what the repository declares (the site's network
  context, the device's primary port or the address whose `reserved_for` names it, the one deployment profile of its
  type's hardware profile, the keys the workstation trusts, `retired_in` for a repurposed device) and the device's
  NetBox record (read-only token: id, last change, status planned or staged, asset tag). It refuses a device the
  inventory declares in use, one NetBox records as active or in a cluster, one without an asset tag in NetBox, a
  management address another inventory entry or NetBox IP record holds, and one that answers (ping, SSH, the Proxmox
  port; a ping that ends with an error refuses too). The first run prints each authorization and its digest; with
  `PROXMOX_ONSITE_DIGESTS='<device>=<digest> ...'`, once the operator has authorized them, it removes an earlier image
  of its own, checks the free space, builds the release first, makes each bundle (the crypt under the secret store's
  runner for `/hosts/<device>`, key `PROXMOX_ROOT_PASSWORD`, the password reaching openssl on standard input only) and
  one image, `.local/proxmox-install/onsite/onsite-stick.img` (0600), with its SHA-256, size and earliest expiry; the
  bundles' directories are then removed, and the pending authorizations only once the image exists (a failure on the
  way: the same digests work again). One stick per set of machines: a second stick from the same authorization within
  its window needs its own confirmation at a machine, nothing more (the lead's decision, #1236 comment 5559).
- To the Mac and onto the stick, with the manual guide's checks of the stick's device: `scp
  ubuntu@<workstation>:repos/homelab-iac/.local/proxmox-install/onsite/onsite-stick.img .`, compare `shasum -a 256` with
  the printed SHA-256, then `diskutil unmountDisk /dev/diskN` and `sudo dd if=onsite-stick.img of=/dev/rdiskN bs=4m`.
- Open: a run on a disposable VM; the P340 itself (to validate on our hardware).

## The console on the machine (#1235, to be proven on a VM)

`... tui --settings S --observation O --input I --envelope E --answer A --stick ID --out D` is the provisioning
stick's console (`tui/`; its boot wiring onto the stick is the proof of concept's, open): seven screens, keys 1 to 7,
keyboard only and without colour, at least 80x24 (below it says so), usable over a remote KVM or a serial console. It
shows the machine as observed (memory modules per slot, the management engine's state where seen, each disk's
existing filesystems on the details view), the approved intent (the `[controller]` fields: a change there is a
request written into the session report, and offline the screen says plainly that this installation needs a new
bundle), and the local choices the envelope opens: the target among its candidate disks (for a mirror, the set the
plan authorized: a member is kept out or the keeping undone, never exchanged, #1236 comment 5526), a candidate kept out, the
management card among those allowed (NetBox records which card holds the address: the installation result carries it
and the reconciliation shows it as a line to review). Each change recomputes the plan and its digest and voids an
earlier confirmation; typing the host name confirms that one digest; the handoff reads the hardware again (the
collector with `--collect`) and refuses when anything differs, the envelope has expired or the plan no longer holds.
Any difference in a re-read (identity, disks, cards, a link lost) voids the confirmation, and so does a refused
handoff: read the hardware again (`r` on screen 1) and type the host name again. What changes by itself and identifies
nothing is left out of that comparison: the negotiated PCIe link speed of a disk or a card, and a network card's
negotiated speed. The handoff directory (`D/handoff`) exists only complete and only for the confirmation in force: it
is written into a private sibling renamed last, and removed first thing when the console starts (before any file is
read, so a refused start leaves none) and at every voided confirmation; when it cannot be removed, the console stops
and says that an old handoff remains. Below 80x24 every key but `q` is ignored. It runs only with a terminal on both standard
input and output (no keys piped in). The stick is recognised as the observed disk `--stick` names, by any of its
identities, and compared by identity and size only: writing it again may change its file systems' fingerprints
(whether it does is measured in the next single-stick run, #1236). Every character drawn is printable ASCII (anything
else is `?`), so a wide or bidirectional character in an observed value cannot move a marker.
The console creates, widens or extends no envelope: only the envelope stage does, from the operator's decision
(`make proxmox-install-envelope`, behind the plan's authorized digest). The envelope carries that plan's digest, and the
console makes the base input's plan again and refuses when it differs (a changed profile, pin or first-boot script).
An envelope that opens more than the plan (a candidate disk the plan keeps, another card) needs its own authorization:
the stage first prints one `MAY BE ERASED` line per such disk and one per extra card with the envelope's digest, writes
nothing usable, and writes the envelope only when run again with that digest as the operator authorized it
(`PROXMOX_ENVELOPE_DIGEST`). The operator gives both digests, at the terminal or on the decision work package.

Offline, the envelope's expiry is only as good as the machine's clock: the approval screen shows the envelope's
creation and expiry and the clock's reading, and a clock before the creation or after the expiry refuses. Connected,
the controller's clock decides (ADR-035, proposed). The screens may show the machine's own serials and hardware
addresses (it is its own console); captures, fixtures and documents stay synthetic. No secret value is shown, nor
its length or a part.

## The ISO: validity and disposal

The ISO holds the password's hash and the public keys: it is sensitive. It stays in the device's directory or on the
USB stick, is never copied to the installation media share, a registry or a release, and is deleted (and the stick
wiped) once the installation is accepted or the plan expires. `manifest.json` is the sanitized record: the plan digest,
the ISO's SHA-256 and size, the source ISO and assistant pins, the validity and this disposal rule. It holds no
secret, serial, MAC or address, hashed or not (a hash of a MAC or a short serial is reversed by trying them all; the plan
digest binds the identities), so it can be quoted on the work package as evidence.

## Tests

`make proxmox-install-check` (offline, in CI): the package's own tests (synthetic inputs only: the collector on a
synthetic `/sys`, `/proc` and udev tree with fake tools, the observation's refusals and its derivation into an input
the generator accepts, the input's refusals, the answer
file's exact structure, the digest's sensitivity, the iso stage on a fake container engine, the console's rules
without a terminal, its screens as text at 80x24 and 132x43 and its loop on a pseudo-terminal) and the site's
(`tests/proxmox-install.py`: settings and pins, the seam, the recipe shared with the PBS installer, the wrapper, the Make
targets; `tests/proxmox-install-validate.py`: the VM runs against fakes of the workflow, the host, the VM and, for the
installation runs, the package's own stages on its fake engine; for the single-media run the package's own launcher and
console on the fake VM's serial port; the host scripts against fake `qm`, `pvesm` and `pvesh`).

## Operator procedures

What the operator does at the machines, phase by phase, with what is verified and what is still to validate on our
hardware: [ThinkStation P340 Tiny with Intel AMT](/docs/guides/operator-procedure-p340-amt) (`pve-k3s-01` to `03`),
[`pve-rack`, the former `pve-infra`](/docs/guides/operator-procedure-pve-rack), and [the USB sticks from a
Mac](operator-media-preparation-mac.md) (#1191).
