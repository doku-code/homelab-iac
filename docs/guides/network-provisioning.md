---
title: Network boot for Proxmox installations
description: 'The network boot service (TFTP and HTTP, no DHCP): deployment, publishing a Proxmox VE release, the DHCP entry of one machine, the authorized network installation (one answer released once, the approved disks to clear, the finish without anyone at t…'
published: true
tags:
- guide
- current
- proxmox
- bare-metal
- pxe
editor: markdown
date: '2027-01-02T00:00:00.000Z'
dateCreated: '2027-01-01T00:00:00.000Z'
---

# Network boot for Proxmox installations

> **ID:** GUIDE-network-provisioning · **Type:** guide · **Status:** current · **Updated:** 2027-01-02 · **Source:** Homelab/homelab-iac · commit [b4c258e71f01](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/b4c258e71f012341baa697a8cc1963813494f9cf/docs/guides/network-provisioning.md) · `docs/guides/network-provisioning.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/guides/network-provisioning.md)
>
> **Related:** [Install Proxmox VE by hand from the official ISO](/docs/guides/operator-manual-proxmox-install) · [Proxmox VE automated installation](/docs/guides/proxmox-ve-automated-installation) · [`pve-rack`: first physical installation](/docs/guides/operator-procedure-pve-rack) · [ThinkStation P340 Tiny with Intel AMT: operator procedure, phases A to M](/docs/guides/operator-procedure-p340-amt)

A machine's UEFI firmware asks DHCP for an address, loads iPXE over TFTP, and iPXE shows a menu with the official
Proxmox VE installer. **No entry starts alone.** One entry installs without asking, and only for one machine at a time:
"Install Proxmox VE as authorized" appears while the operator's authorization names the card the machine booted from
([the network installation](#the-authorized-network-installation)); without one, nothing in the menu erases anything by
itself.

```text
firmware -> DHCP (pfSense: address, next server, file) -> TFTP snponly.efi, autoexec.ipxe
         -> HTTP boot.ipxe (the menu, on the VM) -> HTTP /catalog (kernel, initrd, image: Garage, read-only key)
```

| Part | Where | Owner |
|---|---|---|
| VM `infra-provisioning-01` | pve-core, outside k3s | `terraform/stacks/provisioning` |
| TFTP, HTTP, menu, firewall | the VM | `ansible/roles/provisioning` |
| Images | Garage's bucket `boot-images`; the VM's key only reads it | `services/garage/buckets.yaml` |
| Boot files | the official ISO prepared by Proxmox's own tool (`prepare-iso --pxe`) | the `release` stage of `doku_proxmox_bootstrap` |
| DHCP | pfSense; this VM never answers DHCP | the operator |

Everything served over plain HTTP is public on the LAN: no answer file, password or key goes there. The one answer of
an authorized installation goes over HTTPS, pinned to the VM's certificate.

## Deploy

```sh
scripts/secrets.py run /garage -- make garage-buckets-plan       # the bucket boot-images and its two keys
scripts/secrets.py run /garage -- make garage-buckets-apply GARAGE_APPLY_APPROVED=yes
make provisioning-plan PROVISIONING_ALLOCATION_REVIEWED=yes PROVISIONING_NEW_STATE=yes MGMT_INPUT_SOURCE=...
make provisioning-apply PROVISIONING_APPLY_APPROVED=yes PROVISIONING_PLAN_SHA256=... MGMT_INPUT_SOURCE=...
make provisioning-hostkeys
scripts/secrets.py run /provisioning -- make provisioning-configure PROVISIONING_CONFIGURE_APPROVED=yes
```

## Publish a Proxmox VE release

Prepare it once per release, then copy it. Both sides check the SHA-256; a published release is never changed.

```sh
PYTHONPATH=tools/doku_proxmox_bootstrap/src .venv/bin/python -m doku_proxmox_bootstrap release \
  --settings services/proxmox-install/settings.yaml --workdir .local/proxmox-install/pxe --source-iso <official ISO>
scripts/secrets.py run /provisioning -- make provisioning-publish PROVISIONING_PUBLISH_APPROVED=yes
make provisioning-status
```

If publishing stops partway, run it again to the end, then `make provisioning-status`, before starting any machine.
The menu's release is `provisioning_proxmox_release` in the role's defaults.

## DHCP: one machine at a time

pfSense (ISC DHCP) offers network boot in a **static mapping**, so only the named machine gets it. Services > DHCP Server
> LAN > DHCP Static Mappings > Add:

| Field | Value |
|---|---|
| MAC Address | the machine's onboard card |
| IP Address | the machine's own reserved address |
| Hostname | its name |
| Network Booting > Enable | checked |
| Next Server | the VM's address |
| UEFI 64 bit File Name | `snponly.efi` |

Leave the other fields empty, save, apply. Nobody else's DHCP answer changes. iPXE runs `autoexec.ipxe` from the TFTP
server before it looks at the file name again, so it does not load itself in a loop. **Rollback:** delete the mapping,
apply. Remove it after the installation too.

Changing pfSense is the operator's decision, each time.

## The machine

- UEFI only, **Secure Boot off**, IPv4 network boot on, at least 10 GB of memory: the whole image is held in
  memory. "Initramfs unpacking failed: write error" means its space there is too small (`provisioning_installer_parameters`);
  16 GB was not enough on real hardware with Linux's default.
- After every installation the installed disk goes first in the boot order: `make provisioning-finish` does it (or, the
  manual way, `make proxmox-install-root-password`), restarts the host once and checks it. Some firmware puts back its own
  order (the Beelink's does); the command then says so, and the disk is put first by hand in the firmware's setup.
- **Another disk with a system on it** (a factory Windows): the firmware may keep that system first even after the
  installer added its own entry (the first P340: `BootOrder` 0000 Windows Boot Manager, 0001 proxmox), so the installed
  system's first start was Windows. List such a disk to clear in the input (below); the live system clears it just before
  the installer starts.
- **A machine whose old disk must not start on this network:** the firmware starts the next boot entry when network boot
  fails, which can be that disk. Before connecting the cable, turn the disk's entry off in the firmware and restart once
  without the cable: the old system must not start. If it does, disconnect the disk for the first test. In the menu, do
  not choose **Leave**.

## How an authorized installation loads

The firmware only loads the discovery system's kernel. That Linux, in memory, fetches the official installer, checks its
checksums and starts it (`kexec`); the installer then asks for its answer as usual. It needs Internet access for two Debian
packages. The firmware does not fetch the image itself: on real hardware its network driver stopped answering within that file,
each time at another point. A step that fails says so on the screen, and nothing was written to a disk.

Once the installer is loaded, and before it starts, the live system asks the answer service which excluded disks the
authorization clears (`clear.py`, `POST /clear`: HTTPS pinned to the same certificate as the answer, the same rule of
exactly one open authorization naming the machine, the list made on the workstation from the authorized plan, never from
the machine). Each listed disk must be found exactly once by its pin, with its size, fixed, with nothing mounted, used as
swap or built on it (LVM, RAID, encryption); one failed check and nothing is written ("NOTHING CLEARED", then "NOT
INSTALLED"). Then only its signatures and partition tables go (`wipefs --all`, each partition, then the disk). A disk the
list does not name is never opened for writing; an empty list writes nothing. If clearing stops after a write, the screen
says what was cleared, and the installer does not start.

Both systems keep the firmware's display (`i915.modeset=0`): on a ThinkStation P340, Intel graphics set up by the first left
the installer with a black screen, stopped before it asked for its answer. An authorization that is still `open` after such
a stop means that no disk was touched: turn the machine off and start again. The VM sends its files evenly
(`provisioning_send_rate`), because the built-in port of the Lenovo Tiny machines loses part of what arrives in bursts.

## A test machine

While a machine is only for tests, it can run without a person at each step. Put its network card's address in a private file
and configure the VM with it:

```sh
# .local/provisioning-sandbox.yml:  provisioning_sandbox_card: "<address>"
scripts/secrets.py run /provisioning -- make provisioning-configure PROVISIONING_CONFIGURE_APPROVED=yes \
  PROVISIONING_ANSIBLE_ARGS='-e @.local/provisioning-sandbox.yml'
```

For that machine only, an open authorization starts after 15 seconds, otherwise discovery does, and the discovery system
accepts the workstation's SSH key as root. Everything else holds: an installation needs its authorization, once. It needs
the network first in the firmware's boot order, so after an installation it comes back to discovery: start the installed
system by putting the disk first. Configure again without the file when the tests end.

## Hardware discovery

The menu's first entry loads the stock Debian live system whole into memory (tested with 6 GB), runs the project's collector
and sends the observation to the VM. It writes to no disk. The screen shows `DISCOVERY SENT` and a digest
(Alt+F8 brings it back).

```sh
make provisioning-live-release        # once per Debian release, before publishing
make provisioning-observations        # brings them to .local/ and checks each one
```

An observation is a claim: anyone on the LAN can send one, and nothing acts on it by itself. Compare its identity with
the machine's label, then copy it to `.local/proxmox-install/<device>/observation.json`. From there the existing steps
apply: the NetBox plan (`make netbox-repurpose`, shown before it is applied) and the installation plan. The VM keeps at
most 200 and never replaces one.

## The authorized network installation

Proxmox's own automated installer fetches its answer over HTTPS (`prepare-iso --fetch-from http`, the certificate's
fingerprint pinned in the release) and, once installed, posts its notice (`[post-installation-webhook]`, with the new
host's SSH host keys). Ours is small: the VM's answer service releases one approved answer, once, to the machine its
plan names (#1237). No real credential crosses the network: the answer carries the operator's public keys and the crypt
of a throw-away password made per authorization and forgotten at once; the real root password is set afterwards over
SSH, pinned to the notice's host keys.

Once, and after each new certificate (`/etc/provisioning-answer`, made on the VM by `make provisioning-configure`; the
release is published under its fingerprint, so an old release never meets a new certificate):

```sh
scripts/secrets.py run /provisioning -- make provisioning-configure PROVISIONING_CONFIGURE_APPROVED=yes   # certificate, menu
make provisioning-http-release                      # the network release, pinned to the VM's certificate (read over SSH)
scripts/secrets.py run /provisioning -- make provisioning-publish PROVISIONING_PUBLISH_APPROVED=yes
```

For each machine, after its discovery (observation at most 24 hours old) and its installation plan (the same input,
profile and plan as the stick; the digest the operator authorized).

**Disks to clear.** An excluded disk marked `"clear": true` in the deployment input is cleared before the installer starts
(default: none; an unmarked excluded disk stays untouched). The plan shows them under "Excluded disks cleared before the
installer starts" and binds them in its digest (`bound.cleared_disks`, present only when there are any), so the operator
approves them with the rest. The plan is refused when a marked disk is the target, removable or of unknown removability,
on USB or memory card (the boot medium is one), or shares its pin with another disk; the authorization is refused when
the observation does not show each marked disk exactly once with its size. Only the network installation clears: the
stick's stages refuse a plan that lists any.

```sh
scripts/secrets.py run <the input's secret path> -- make provisioning-authorize PROVISIONING_AUTHORIZE_APPROVED=yes \
  PROXMOX_DEVICE=<device> PROXMOX_PLAN_DIGEST=<authorized digest>       # PROVISIONING_VALID_MINUTES, default 60, at most 240
```

It is refused unless the plan is the one the current input and profile give (the gate of `proxmox-install-iso`), the
observation agrees with the input (identity, every disk with its size and signatures, no other disk, the management
card), and the profile is one ext4 disk. It prints the authorization's id. Start the machine from the network, choose
"Install Proxmox VE as authorized" (never the default, no timeout). The installer posts its system information; the
service answers only while exactly one authorization is open, not expired, and names that machine (every card the plan
binds, its serial and UUID when the plan has them, the plan's release), and marks it used before the answer leaves: a
second request, a restart or another machine gets the same refusal; every refused request that names an authorization is
kept on it. `make provisioning-authorizations` lists them; `make provisioning-revoke PROVISIONING_AUTHORIZATION=<id>`
ends one. A network installation restarts when done (the plan's power-off is replaced in the network answer only; the
stick keeps it, `settings.yaml` says why).

Right after authorizing, start the finish, which needs nobody at the machine and ends with one line, `done` or `failed`
with the reason:

```sh
scripts/secrets.py run <the input's secret path> -- make provisioning-finish PROXMOX_DEVICE=<device> \
  PROVISIONING_AUTHORIZATION=<id> PROVISIONING_KNOWN_HOSTS=<known_hosts file>   # PROVISIONING_FINISH_MINUTES, default 60
```

It waits for the installer's notice and stops when the authorization is revoked, expires unused, had a refused request,
or no notice comes in time. It compares the notice with the approved input (host name, serial, UUID, installed disk),
reaches the host over SSH with the notice's host keys only, and checks there the serial, UUID, the disk its root and EFI
partitions are on, and that it is in no cluster; any difference stops before anything is written. Then it sets the
root password from its SHA-512 crypt made on the workstation (`chpasswd -e`: the password never leaves the
workstation), puts the installed disk first in the boot order, restarts once and checks the order, adds the verified
host keys to the known_hosts file it is given (it stops instead if that file holds another key for the address), observes
the host (`proxmox-install-observe`) and prints the `make netbox-machine` command to run; it writes nothing to NetBox.
Interrupted, run it again: it keeps its progress in `.local/proxmox-install/<device>/finish-<id>.json` and repeats no
completed step, nor the restart.

The manual way stays, **only once the operator saw the installation finish on that machine's own screen**
(`PROXMOX_ROOT_PASSWORD_APPROVED=yes` is that statement):

```sh
scripts/secrets.py run <the input's secret path> -- make proxmox-install-root-password PROXMOX_ROOT_PASSWORD_APPROVED=yes \
  PROXMOX_DEVICE=<device> PROVISIONING_AUTHORIZATION=<id>
```

Then the usual post-installation verification. The USB stick stays as it is, from the same input and plan.

**What someone on the LAN can do while an authorization is open.** DHCP, TFTP and the menu are unauthenticated, and the
identifiers a request posts are claims. Someone who knows the machine's card addresses (and serial) can ask for the
answer first: they get the operator's public keys, the network settings and the crypt of a password nobody keeps, and
the real machine is then refused, so the installation fails safe and the authorization is opened again. They cannot get
a second answer, and cannot fake the HTTPS answer to the real installer (the release pins the certificate). They do know
the notice's address, though, and can send a notice with their own host keys and take the host's address. The finish
sends such a host only the root password's crypt, which gives them nothing usable, and stops anyway once any request
for the authorization was refused (the real machine's, when someone else took the answer first). The manual way sends
the password itself: run it only after the operator saw the installation finish on the machine's own screen; if the
real machine was refused its answer, revoke the authorization (the service then gives no notice). They can also ask for
the list of disks to clear while the authorization is open: it names disks by serial, nothing more, and clearing needs
the real machine's live system, which checks every disk itself. Someone who
answers DHCP or serves another menu can boot the machine into a system of their own, as they could without this
service. Keep the authorization short and revoke it when the machine
did not start.

## When a part is down

| Down | Effect |
|---|---|
| The VM, or TFTP | network boot fails; the firmware goes to its next entry. Installed machines start from their disk |
| TrueNAS or Garage | the menu still shows; loading fails with a message and returns to the menu |
| A download stops | the same: nothing starts half-loaded |
| Any of these once Linux has started, or the Internet | an authorized installation stops with "NOT INSTALLED" and the reason; restart the machine |
| A restart after an installation | the menu waits; it never installs again by itself (a firmware with the network first in its order stops there: choose **Leave**, or put the disk first) |
| The VM during the finish | `provisioning-finish` stops with the reason; run it again once the VM is back |

The VM holds no data and has no backup: it is rebuilt with the commands above. Nothing in production needs it.

## Later

- The same service from one laptop for a full rebuild: the role names no physical host; the addresses and the catalogue
  are variables. Not built (#1291).
