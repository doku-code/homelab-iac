---
title: 'Kiosk VM: migration and recovery runbook'
description: 'The kiosk VM''s runbook: first deployment, host requirements, mappings, the cable, cold migration, backup, recovery without the display, the console back, no HA'
published: true
tags:
- guide
- current
- kiosk
- proxmox
- passthrough
- runbook
editor: markdown
date: '2026-12-12T00:00:00.000Z'
dateCreated: '2026-12-11T00:00:00.000Z'
---

# Kiosk VM: migration and recovery runbook

> **ID:** GUIDE-kiosk-vm · **Type:** guide · **Status:** current · **Updated:** 2026-12-12 · **Source:** Homelab/homelab-iac · commit [ba9a325d7b8c](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/ba9a325d7b8c0ce2c566f2c3e738984d67bbd9eb/docs/guides/kiosk-vm.md) · `docs/guides/kiosk-vm.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/guides/kiosk-vm.md)
>
> **Related:** [Kiosk display: handing pve-lab's graphics adapter to the kiosk VM](/docs/architecture/kiosk-display) · [Proxmox VE PCI and USB passthrough by resource mapping, and the Radeon 680M in a guest](/docs/reference/external/proxmox-pci-usb-mapping-and-radeon-680m-passthrough) · [Backup and recovery](/docs/architecture/backup-and-recovery)

The rack display's kiosk VM `infra-kiosk-01` (`terraform/stacks/kiosk`) and the hand-over of pve-lab's graphics
adapter to it. Why it is built this way: [design](/docs/architecture/kiosk-display). Every target below that reaches
the cluster or a host runs from the operator workstation, by the lead, with its approval variable; none is run by CI.
The hook's log on the host: `/var/log/kiosk-display-hook.log`. Which driver holds the adapter:
`readlink /sys/bus/pci/devices/0000:64:00.0/driver` (and `…0000:64:00.1/driver`).

## First deployment (virtual display only)

1. Choose the slot: the root accepts VMID 356–359 with the matching address `192.168.0.<vmid-300>/24` (the
   infrastructure range of ADR-020; 354 and 355 are taken). Proposed: **356, 192.168.0.56**. Check both are free in
   NetBox, then copy `terraform/stacks/kiosk/terraform.tfvars.example` to the private `terraform.tfvars`.
2. The image is the Debian 13 **generic** image (`debian-13-generic-amd64-<date>.qcow2`), not genericcloud (its cloud
   kernel has no `amdgpu`). If `media` does not hold it yet, add it to `terraform/stacks/pve-media` first (its example
   carries the entry with the published SHA512; [installation media](/docs/guides/proxmox-installation-media#adding-an-image)).
3. `make kiosk-plan KIOSK_ALLOCATION_REVIEWED=yes KIOSK_NEW_STATE=yes MGMT_INPUT_SOURCE=…` (the NetBox allocation
   check runs after the plan is saved), review, then
   `make kiosk-apply KIOSK_APPLY_APPROVED=yes KIOSK_PLAN_SHA256=<printed> MGMT_INPUT_SOURCE=…`.
4. `make kiosk-hostkeys`, then the kiosk role (#466). Remove the `unapplied` mark of the root in
   `services/netbox/inventory.yaml` in the same change that records the apply, and add the VM under `excluded` in
   `services/pbs/backup-jobs.yaml` (see [Backup and restore](#backup-and-restore)).

The VM starts with `on_boot = false` and SeaBIOS on its virtual display; it names nothing of its host.

## Validation of the hand-over (once, after the operator's decision)

Order, each step stopped at the first surprise. Two SSH sessions to pve-lab throughout, one running `dmesg -w`.

1. Recovery access: SSH to pve-lab and to the VM, `qm terminal <vmid>` (serial), the VM's console in the web interface.
2. `make kiosk-mappings KIOSK_MAPPINGS_APPROVED=yes` (cluster configuration; the target checks each address is one
   function alone in its IOMMU group, refuses an existing mapping with another path, and that the USB devices are
   plugged in).
3. `make kiosk-display-host KIOSK_DISPLAY_HOST_APPROVED=yes KIOSK_DISPLAY_ANSIBLE_ARGS=--check`, then without
   `--check`. `kiosk_display_rebind` stays false.
4. **Rehearsal without a VM** (as root on pve-lab, `dmesg -w` in the other session). pve-lab has no console afterwards
   until its next boot. Save the block as a script and run it with `bash` (it stops at the first failure, before
   `amdgpu` is touched if a console cannot be detached, and does not close the SSH session). It writes the same record
   the hook reads (`/run/kiosk-display/drivers`: `<function> <driver>`, audio first; `consoles`: the detached vtcon
   paths), so a later `KIOSK_REBIND=yes /var/lib/vz/snippets/kiosk-display.sh <vmid> post-stop` has something to give
   back. The record lives in `/run`: after a reboot of pve-lab there is nothing to give back and the console is back.

   ```sh
   set -eu
   R=/run/kiosk-display; mkdir -p $R; touch $R/drivers $R/consoles
   cat /sys/class/vtconsole/vtcon*/name                     # which consoles exist (fbcon, or none: a DRM client)
   for c in /sys/class/vtconsole/vtcon*; do
     if grep -q "frame buffer" $c/name && [ "$(cat $c/bind)" = 1 ]; then
       echo 0 > $c/bind || { echo "could not detach $c: stopping, nothing unbound" >&2; exit 1; }
       grep -qxF "$c" $R/consoles || echo "$c" >> $R/consoles
     fi
   done
   for pair in "0000:64:00.1 snd_hda_intel" "0000:64:00.0 amdgpu"; do
     set -- $pair
     [ "$(basename "$(readlink /sys/bus/pci/devices/$1/driver)")" = "$2" ] || { echo "$1 is not on $2: stopping" >&2; exit 1; }
     echo $1 > /sys/bus/pci/devices/$1/driver/unbind
     grep -qxF "$pair" $R/drivers || echo "$pair" >> $R/drivers
   done
   modprobe vfio-pci
   for d in 0000:64:00.1 0000:64:00.0; do echo vfio-pci > /sys/bus/pci/devices/$d/driver_override; echo $d > /sys/bus/pci/drivers/vfio-pci/bind; echo > /sys/bus/pci/devices/$d/driver_override; done
   readlink /sys/bus/pci/devices/0000:64:00.0/driver /sys/bus/pci/devices/0000:64:00.1/driver
   ```

   Expected: both on `vfio-pci`, no oops or hang in `dmesg`, SSH and the three guests unaffected, `cat /run/kiosk-display/drivers`
   showing the two lines. No rebind.
5. **Firmware first, alone** (the root is on `headless-vm` v1.5.0, whose passthrough inputs carry every value
   below; [design](/docs/architecture/kiosk-display#the-shared-modules-passthrough-inputs)). A guest installed under
   SeaBIOS boots under OVMF only with a UEFI boot loader: in the guest, `ls /boot/efi/EFI/BOOT/BOOTX64.EFI` (the
   removable-media path OVMF falls back to). Observed on the deployment (2026-12-12): the Debian generic image ships it,
   and the VM first started with SeaBIOS booted under OVMF after the firmware change, planned in place. If it is
   missing, stop and bring it to the lead. Otherwise set `started = false` and `firmware = "ovmf"` in
   `terraform.tfvars`; plan: the VM is stopped and updated in place (`bios`, an `efi_disk` on the VM's datastore), no
   replacement (the module's `prevent_destroy` would refuse one: stop and bring it to the lead). Apply, `qm start
   <vmid>`, check it boots on its virtual display and answers over SSH. Then `qm shutdown <vmid>`.
6. **The passthrough values**, the VM stopped (`started = false` kept). Proxmox lets only `root@pam` set the VM's
   `hookscript` ("only root can set 'hookscript' config") and a `hostpci` `romfile` ("only root@pam can set 'romfile'
   option"); the OpenTofu token cannot, so the apply would be refused. Order:
   1. Add `display_mapping = "kiosk-display"`, `display_connector = "DP-2"` (the output the role drives; it becomes the
      inventory's `kiosk_connector`, with `kiosk_display = passthrough`), `hook_script =
      "local:snippets/kiosk-display.sh"` and `touch_mappings = ["kiosk-hid", "kiosk-touch"]` to `terraform.tfvars`. The
      touch screen cannot be present at a cold start: see [Touch at a cold start](#touch-at-a-cold-start).
   2. **Root options first**, the VM stopped: `make kiosk-root-options KIOSK_ROOT_OPTIONS_APPROVED=yes`. It reads the
      VMID from the root's output, refuses a running VM and any host that is not pve-lab, and writes as root exactly
      what the root declares, then prints `qm config`:
      `qm set <vmid> --hookscript local:snippets/kiosk-display.sh` and
      `qm set <vmid> --hostpci0 mapping=kiosk-display,pcie=1,romfile=kiosk-680m-vbios.rom --hostpci1
      mapping=kiosk-display-audio,pcie=1`.
   3. Plan, review: the `hookscript` and the ROM file show **no change**, because the VM already holds them; the rest
      is in place (the mappings by name, `vga` std, `usb` entries). A plan that wants to change either option would be
      refused by the API on apply: bring it to the lead.
   4. Apply. OpenTofu never starts the hand-over.

   The same two steps apply later: when the ROM file (`rom_file`) or the hook (`hook_script`) changes in the root, run
   `make kiosk-root-options` again with the VM stopped before the plan.
7. `qm start <vmid>` (the adapter is already on `vfio-pci` after the rehearsal; the hook logs it and keeps the record).
   Watch the display, read the hook's log. QEMU's own log line "failed to reset PCI device 0000:64:00.0 ... trying to
   continue" at each start is expected: the adapter has no function-level reset, and vfio's own reset then succeeds.
   The touch screen is not on the bus yet: see [Touch at a cold start](#touch-at-a-cold-start).
8. `qm shutdown <vmid>`, `qm start <vmid>` once: the adapter stays on `vfio-pci` in between, the guest initialises it
   again. Then set `started = true` (plan, apply: no change to a running VM).
9. Only after a week of normal use: `on_boot = true` (plan and apply).

The rebind to the host (`kiosk_display_rebind`) is not part of the validation. If the operator wants pve-lab's console
back without a reboot, try it once with the VM stopped and `dmesg -w` watched:
`KIOSK_REBIND=yes /var/lib/vz/snippets/kiosk-display.sh <vmid> post-stop`; switch the role variable on only after that
worked.

## Touch at a cold start

Observed on the deployment (2026-12-12): the touch controller `27c0:0859` is on USB only while the display has a
signal. With the adapter on `vfio-pci` and the VM stopped, nothing drives the display, the controller disconnects, and
`qm start` refuses: "USB Mapping invalid (hardware probably changed): usb device '27c0:0859' not found". A USB mapping
needs an `id` (a path-only mapping is refused), so there is no mapping that survives the controller's absence. The
display's own HID `1b1c:1d0d` stays present throughout. No mechanism exists yet; until one does:

- **The root's order** is `touch_mappings = ["kiosk-hid", "kiosk-touch"]`: the HID is `usb0` and stays, the touch
  screen is `usb1`.
- **First start, and every start after the VM was stopped:** start the VM without `usb1`. Either set `touch_mappings
  = ["kiosk-hid"]` for the apply that precedes the start, or remove it from the stopped VM (`qm set <vmid> --delete
  usb1`); the next apply with both mappings puts it back, so plan before that apply.
- **Once Cage drives DP-2** (the picture is on the display, `kiosk-check` reports the output enabled), the controller is
  on the bus: hot-plug it into the running VM (`qm set <vmid> --usb1 mapping=kiosk-touch`; the lead did it this way).
  Touch works from then on. Whether an apply of the root can do the hot-plug itself is not verified.
- **A guest reboot** (not a stop) keeps the display's signal and the controller: nothing to do.
- **Recovery** when the touch screen does not answer after a start: check `lsusb` on pve-lab for `27c0:0859`. If it is
  absent, the display has no signal; fix the picture first (the role's `WLR_DRM_DEVICES` link, `journalctl -u kiosk` in
  the guest), then hot-plug as above. If it is present and the guest does not see it, `qm monitor <vmid>`, `device_del`
  and add it again with `qm set`.

## Destination host requirements

A node that can run the kiosk with its display:

- IOMMU on, the graphics adapter's function and its audio function each alone in its IOMMU group; a GPU that is not the
  one the host needs for anything else, or acceptance that the host loses its local console once the VM has used it.
- The video BIOS available as a file under `/usr/share/kvm/` (from the `VFCT` table on an APU, `kiosk-vfct-rom`), the
  hook in its `local:snippets`, the function list in `/etc/kiosk-display/devices`: the host play does this, and its
  `hosts:` and host check name pve-lab today; another node is a change to that play.
- A USB-C port with DisplayPort alternate mode wired to that adapter (or the display's other input), and USB for touch.
- `local-lvm` (or the root's `disk_datastore`) with 16 GiB free, 2 GiB of memory free.
- SSH from the workstation as root, its host key pinned.

## Reassigning the mappings

A mapping names, per node, which device it is. To give the kiosk another node's devices, add that node's entry to
the same mapping names (Datacenter → Resource Mappings, or `pvesh set /cluster/mapping/pci/kiosk-display --map …`
with the existing entries kept), never rename the mappings: the VM only knows `kiosk-display`, `kiosk-display-audio`,
`kiosk-touch` and `kiosk-hid`. Each PCI entry names one full function (`domain:bus:slot.function`), never a slot.
`make kiosk-mappings` creates them for pve-lab only and **never updates an existing mapping**: it refuses one whose path
is not the expected function. A `kiosk-display` created earlier for the whole slot (`0000:64:00`, which passes the PSP
and the USB4 controllers too) is removed first, with no VM using it: `make kiosk-mappings-remove
KIOSK_MAPPINGS_APPROVED=yes`, then `make kiosk-mappings`. Another node's entry is a reviewed change to that target (its
`KIOSK_HOST`, functions and ids). Remove pve-lab's entry once the cable has moved. `make kiosk-mappings-remove` takes
the token's permission off and removes the four mappings, and refuses while a VM still uses one.

## Moving the cable

The picture only goes where the cable is. Stop the VM first, move the USB-C cable to the destination node, check there
with `lsusb -d 27c0:0859`, `lsusb -d 1b1c:1d0d` and the connector state (`/sys/class/drm/card*-DP-*/status`) before the
VM is moved. pve-lab's adapter stays on `vfio-pci` until its next boot.

## Cold migration

No live migration: a VM with a passed-through device cannot be live-migrated.

1. `qm shutdown <vmid>` on pve-lab.
2. The destination meets the requirements above, its mapping entries exist, the host play ran there.
3. Set `node` in `terraform.tfvars` (the root's `node` variable is validated: another node is a deliberate change) and
   plan. The provider moves a stopped VM between nodes (`qm migrate`, offline) when the storage allows it. A plan that
   proposes to replace the VM is refused by the module's `prevent_destroy`: then stop and bring it to the lead (a
   deliberate rebuild, nothing on the VM is kept).
4. Start it, then update the access notes and NetBox (the sync after the apply).

Without the hardware on the destination, migrate with the hardware variables null first; the VM runs on its virtual
display there.

## Backup and restore

Nothing on the VM is data: the root, the role (#466) and the dashboards and playlist (#467) are in Git, the Grafana
identity's secret in Phase. No PBS job: the VM is listed under `excluded` with that reason once it exists
([backup matrix](/docs/architecture/backup-and-recovery)). Restore is a rebuild: `make kiosk-plan`/`kiosk-apply` with
the same `terraform.tfvars`, `make kiosk-hostkeys`, the role. The OpenTofu state is on the workstation, covered by its
image like every root's.

## When the display hardware is absent

The display, the cable or the adapter missing (or the mappings deleted):

- With the hardware variables null the VM needs nothing: it boots on its virtual display and is reachable over SSH
  and `qm terminal`.
- With them set, Proxmox refuses to start the VM when a mapped device is not on the node, and the hook refuses the
  start when a function of `/etc/kiosk-display/devices` is missing (it gives back what that run took). Set
  `display_mapping = null`, `hook_script = null` and `touch_mappings = []` (keep `firmware`), plan and apply: the VM
  starts on its virtual display, reachable over SSH. A USB device missing alone can be dropped from `touch_mappings`.
- `on_boot` stays false until validated, so a host booting without the display never tries the hand-over by itself.

## Giving the console back to the host

- Once the VM has used the adapter, stopping the VM does **not** give it back: the hook leaves both functions on
  `vfio-pci` (`kiosk_display_rebind` off) and logs "left on vfio-pci". The console comes back at pve-lab's next boot,
  at a time the operator chooses: no boot configuration was changed, nothing binds the adapter to vfio at boot.
- A start that failed after the hook (no `post-stop` runs then) leaves the same state; the record under
  `/run/kiosk-display` keeps what was taken. To give back by hand, the VM stopped, `dmesg -w` watched:
  `KIOSK_REBIND=yes /var/lib/vz/snippets/kiosk-display.sh <vmid> post-stop` (the adapter to `amdgpu`, then the audio
  function, then the console). This is the untried rebind (design, trial item 4): a hang of pve-lab is possible.
- For good: hardware variables null (plan, apply), `make kiosk-display-host KIOSK_DISPLAY_HOST_APPROVED=yes
  KIOSK_DISPLAY_STATE=absent` (refuses while a VM names the hook), `make kiosk-mappings-remove
  KIOSK_MAPPINGS_APPROVED=yes`, then a reboot of pve-lab when convenient.

## No high availability

The VM gets no HA resource: the display is cabled to one node, so a restart on another node would run the kiosk with
nothing to show while the passthrough devices are missing there (and Proxmox would refuse the start). It runs where
the cable is and is moved by the cold migration above. `tests/kiosk-vm.py` fails if anything in the repository declares
an HA resource for it.
