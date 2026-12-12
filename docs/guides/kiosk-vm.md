---
id: GUIDE-kiosk-vm
title: "Kiosk VM: migration and recovery runbook"
summary: "The kiosk VM's runbook: first deployment, host requirements, mappings, the cable, cold migration, backup, recovery without the display, the console back, no HA"
type: guide
status: current
importance: 3
created: 2026-12-11
updated: 2026-12-11
tags: [guide, kiosk, proxmox, passthrough, runbook]
related: [ARCH-kiosk-display, REF-proxmox-pci-usb-mapping-and-radeon-680m-passthrough, ARCH-backup-and-recovery]
---

# Kiosk VM: migration and recovery runbook

The rack display's kiosk VM `infra-kiosk-01` (`terraform/stacks/kiosk`) and the hand-over of pve-lab's graphics
adapter to it. Why it is built this way: [design](../architecture/kiosk-display.md). Every target below that reaches
the cluster or a host runs from the operator workstation, by the lead, with its approval variable; none is run by CI.

## First deployment (virtual display only)

1. Choose the slot: the root accepts VMID 356–359 with the matching address `192.168.0.<vmid-300>/24` (the
   infrastructure range of ADR-020; 354 and 355 are taken). Proposed: **356, 192.168.0.56**. Check both are free in
   NetBox, then copy `terraform/stacks/kiosk/terraform.tfvars.example` to the private `terraform.tfvars`.
2. `make kiosk-plan KIOSK_ALLOCATION_REVIEWED=yes KIOSK_NEW_STATE=yes MGMT_INPUT_SOURCE=…` (the NetBox allocation
   check runs after the plan is saved), review, then
   `make kiosk-apply KIOSK_APPLY_APPROVED=yes KIOSK_PLAN_SHA256=<printed> MGMT_INPUT_SOURCE=…`.
3. `make kiosk-hostkeys`, then the kiosk role (#466). Remove the `unapplied` mark of the root in
   `services/netbox/inventory.yaml` in the same change that records the apply, and add the VM under `excluded` in
   `services/pbs/backup-jobs.yaml` (see [Backup and restore](#backup-and-restore)).

The VM starts with `on_boot = false` and SeaBIOS on its virtual display; it names nothing of its host.

## Validation of the hand-over (once, after the operator's decision)

Order, each step reversible before the next (trial list of the design):

1. Recovery access: SSH to pve-lab and to the VM, `qm terminal <vmid>` (serial), the VM's console in the web interface.
2. `make kiosk-mappings KIOSK_MAPPINGS_APPROVED=yes` (cluster configuration; the target checks the IOMMU groups and
   that the USB devices are plugged in).
3. `make kiosk-display-host KIOSK_DISPLAY_HOST_APPROVED=yes KIOSK_DISPLAY_ANSIBLE_ARGS=--check`, then without
   `--check`.
4. With the module release that carries the inputs (design, "What the shared module lacks"): set `firmware = "ovmf"`,
   `display_mapping = "kiosk-display"`, `touch_mappings = ["kiosk-touch", "kiosk-hid"]`, plan, review, apply. UEFI
   changes the guest's boot: the plan replaces nothing only if the module adds the EFI disk in place; otherwise the VM
   is recreated from Git (nothing on it to keep).
5. Start the VM; watch the display, touch it, read `/var/log/kiosk-display.log` on pve-lab. Stop it; check the host's
   console comes back (`cat /sys/bus/pci/devices/0000:64:00.0/driver/module/drivers` or the screen).
6. Only after a week of normal use: `on_boot = true` (plan and apply).

## Destination host requirements

A node that can run the kiosk with its display:

- IOMMU on, the graphics adapter (with its audio function) alone in its IOMMU groups or with only its own functions;
  a GPU that is not the one the host needs for anything else, or acceptance that the host loses its local console
  while the VM runs.
- The video BIOS available as a file under `/usr/share/kvm/` (from the `VFCT` table on an APU, `kiosk-vfct-rom`), the
  hook in its `local:snippets`, the device list in `/etc/kiosk-display/devices`: the host play does this, and its
  `hosts:` and host check name pve-lab today; another node is a change to that play.
- A USB-C port with DisplayPort alternate mode wired to that adapter (or the display's other input), and USB for touch.
- `local-lvm` (or the root's `disk_datastore`) with 16 GiB free, 2 GiB of memory free.
- SSH from the workstation as root, its host key pinned.

## Reassigning the mappings

A mapping names, per node, which device it is. To give the kiosk another node's devices, add that node's entry to
the same mapping names (Datacenter → Resource Mappings, or `pvesh set /cluster/mapping/pci/kiosk-display --map …`
with the existing entries kept), never rename the mappings: the VM only knows `kiosk-display`, `kiosk-touch` and
`kiosk-hid`. `make kiosk-mappings` creates them for pve-lab only and leaves existing mappings as they are; another
node's entry is a reviewed change to that target (its `KIOSK_HOST`, device and ids). Remove pve-lab's entry once the
cable has moved. `make kiosk-mappings-remove` removes the three mappings and refuses while a VM still uses one.

## Moving the cable

The picture only goes where the cable is. Stop the VM first (the adapter returns to the host), move the USB-C cable to
the destination node, check there with `lsusb -d 27c0:0859`, `lsusb -d 1b1c:1d0d` and the connector state
(`/sys/class/drm/card*-DP-*/status`) before the VM is moved.

## Cold migration

No live migration: a VM with a passed-through device cannot be live-migrated.

1. `qm shutdown <vmid>` on pve-lab (the hook gives the adapter back).
2. The destination meets the requirements above, its mapping entries exist, the host play ran there.
3. Set `node` in `terraform.tfvars` (the root's `node` variable is validated: another node is a deliberate change),
   plan: the provider moves a stopped VM between nodes with `qm migrate` (offline) when the storage allows it,
   otherwise the plan recreates it — both are fine, nothing on the VM is kept.
4. Start it, then update the access notes and NetBox (the sync after the apply).

Without the hardware on the destination, migrate with the hardware variables null first; the VM runs on its virtual
display there.

## Backup and restore

Nothing on the VM is data: the root, the role (#466) and the dashboards and playlist (#467) are in Git, the Grafana
identity's secret in Phase. No PBS job: the VM is listed under `excluded` with that reason once it exists
([backup matrix](../architecture/backup-and-recovery.md)). Restore is a rebuild: `make kiosk-plan`/`kiosk-apply` with
the same `terraform.tfvars`, `make kiosk-hostkeys`, the role. The OpenTofu state is on the workstation, covered by its
image like every root's.

## When the display hardware is absent

The display, the cable or the adapter missing (or the mappings deleted):

- With the hardware variables null the VM needs nothing: it boots on its virtual display and is reachable over SSH
  and `qm terminal`.
- With them set, Proxmox refuses to start the VM when a mapped device is not on the node, and the hook refuses the
  start when a device of `/etc/kiosk-display/devices` is missing (it gives back what it took). Set
  `display_mapping = null` and `touch_mappings = []` (keep `firmware`), plan and apply: the VM starts on its virtual
  display, reachable over SSH. A USB device missing alone can be dropped from `touch_mappings` alone.
- `on_boot` stays false until validated, so a host booting without the display never tries the hand-over by itself.

## Giving the console back to the host

- Temporarily: stop the VM. The hook's `post-stop` unbinds the adapter from `vfio-pci`, binds `amdgpu` and
  `snd_hda_intel` back and reattaches the framebuffer console (`/var/log/kiosk-display.log` says what happened).
- If `amdgpu` does not take the adapter back (no function-level reset; the log says "refused"), the console returns
  at the next boot of pve-lab: no boot configuration was changed, nothing binds it to vfio at boot.
- For good: hardware variables null (plan, apply), `make kiosk-display-host KIOSK_DISPLAY_HOST_APPROVED=yes
  KIOSK_DISPLAY_STATE=absent` (refuses while a VM names the hook), `make kiosk-mappings-remove
  KIOSK_MAPPINGS_APPROVED=yes`.

## No high availability

The VM gets no HA resource: the display is cabled to one node, so a restart on another node would run the kiosk with
nothing to show while the passthrough devices are missing there (and Proxmox would refuse the start). It runs where
the cable is and is moved by the cold migration above. `tests/kiosk.py` fails if anything in the repository declares
an HA resource for it.
