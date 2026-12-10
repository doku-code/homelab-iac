---
title: Guest definitions of the live roots against headless-vm v1.2.0 and a container module
description: 'Gap table of every live OpenTofu root that defines a Proxmox VM or container against headless-vm v1.2.0, the inputs the modules lack, the pilot choice and the no-change plan method (WP #350).'
published: true
tags:
- investigation
- current
- opentofu
- proxmox
- modules
- doku-tofu-modules
editor: markdown
date: '2026-12-10T00:00:00.000Z'
dateCreated: '2026-12-09T00:00:00.000Z'
---

# Guest definitions of the live roots against headless-vm v1.2.0 and a container module

> **ID:** INV-guest-definitions-of-the-live-roots-against-doku-tofu-module · **Type:** investigation · **Status:** current · **Updated:** 2026-12-10 · **Source:** Homelab/homelab-iac · commit [78e218a7e400](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/78e218a7e4002d4f4906476469345b994bf0f4dd/docs/investigations/guest-definitions-of-the-live-roots-against-doku-tofu-module.md) · `docs/investigations/guest-definitions-of-the-live-roots-against-doku-tofu-module.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/investigations/guest-definitions-of-the-live-roots-against-doku-tofu-module.md)
>
> **Related:** [ADR-003: OpenTofu for new infrastructure](/docs/decisions/adr-003-opentofu-for-new-infrastructure) · [ADR-007: Archive the legacy workflow, keep live roots](/docs/decisions/adr-007-archive-legacy-workflow-keep-live-roots) · [ADR-008: Workstation bootstrap, validation-only CI](/docs/decisions/adr-008-workstation-bootstrap-ct301-validation-only) · [TASK-057 — doku-tofu-modules: the headless-vm OpenTofu module as a versioned Git-tagged module](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-057-doku-tofu-modules-the-headless-vm-opentofu-module-as-a-versi.md) · [TASK-083 — Disposable VM: provisioning waits 15 minutes for a guest agent that Ansible installs later](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-083-disposable-vm-provisioning-waits-15-minutes-for-a-guest-agen.md) · [TASK-109 — SDK consumer adoption: homelab-iac uses the published packages, duplicate implementations reconciled and retired](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-109-sdk-consumer-adoption-homelab-iac-uses-the-published-package.md)

Work package #350 (parent #349). Everything below was read from the repository at `bec92b7f` and from
doku-tofu-modules at the commit `15582e400df366af5116ab06013421ba67064988` (tag v1.2.0, the pin of
`terraform/stacks/validation-guest`), files `modules/headless-vm/{main,variables,outputs,versions}.tf` and
`modules/headless-vm-disposable/main.tf`. No state, no plan and no credential were used: a "diff" below is the
difference between the root's configuration and what the module would configure, argument by argument, which is what
a plan against the unchanged guest would show. Guest counts are those of the committed `terraform.tfvars.example`;
the private `terraform.tfvars` on the workstation decides, and `tofu state list` there confirms it.

## Question

What must `headless-vm` and a future container module accept so that every live root can call a module with a plan
of 0 to add, 0 to change, 0 to destroy; which VM root can move first; and how is "no change" proven before merge?

## Method

1. The live roots are the ones the `terraform-validate` verification command of `AGENTS.md` skips (18). Each was read
   for `resource "proxmox_virtual_environment_vm"`, `resource "proxmox_virtual_environment_container"` and
   `module` calls.
2. The module body at v1.2.0 was read from the commit (a local clone; the module repository was not contacted).
3. For every argument and block a root sets, the module was checked for an input; where the root sets nothing, the
   module's value was compared with the provider default (bpg/proxmox 0.112.0, the pin of both).

## Findings

### The module at v1.2.0

`headless-vm` declares one `proxmox_virtual_environment_vm.this` with these **fixed** values (no input):
`reboot_after_update = false`, `machine = "q35"`, `scsi_hardware = "virtio-scsi-single"`, `boot_order = ["scsi0"]`,
`agent.enabled = true`, exactly one `disk` (`interface = "scsi0"`, `import_from = var.image_id`, no `iothread`, no
`file_format`), one `network_device` (`model = "virtio"`, `firewall = true`, no `queues`), `initialization` with
`datastore_id = profile.disk_datastore`, one `ipv4` address and gateway, DNS servers and one user account,
`operating_system.type = "l26"`, `memory` with `dedicated` only, `lifecycle { prevent_destroy = true; ignore_changes
= [started, disk[0].import_from] }`, and `tags = concat(["terraform"], var.tags)`.

**Inputs**: `profile` (`node`, `vm_id`, `name`, `disk_datastore`, `bridge`, `ipv4`, `gateway`, `dns_servers`, `cores`,
`memory`, `disk_gb`), `image_id`, `tags`, `ssh_public_key` (Ed25519), `username` ("debian"), `started` (false), `on_boot`
(false), `disk_discard` ("ignore"), `disk_ssd` (false), `cpu_type` ("x86-64-v2-AES"), `description` (null),
`agent_timeout` (null = provider 15m). Output `vm` (the whole resource).

`headless-vm-disposable` is the same file without `prevent_destroy` (the module repository's drift check enforces
that it differs in that line only).

Tag order is not a diff: deploy-runner's tags reach the provider as `["terraform", "management", "deploy-runner"]`,
Proxmox stores them sorted, and its live plan on the module was "No changes" (lead, 2026-12-07, TASK-109 evidence).
`prevent_destroy` is not an attribute: adding or dropping it changes no plan, only what a later plan may do.

### Every live root

| Root | Guests (example tfvars) | Address (2026-12-10) | Module (2026-12-10) | Diff with headless-vm v1.2.0 | Target |
|---|---|---|---|---|---|
| `pve-management-control` | VM × 1 (`count`, `workstation_enabled`) | `proxmox_virtual_environment_vm.workstation[0]` | none | not expressible: [table B](#b-vm-roots-outside-the-headless-cloud-image-shape) | stays a resource (recommended) |
| `deploy-runner` | VM × 1 | `module.runner.proxmox_virtual_environment_vm.this` | headless-vm v1.3.0 | none (live plan "No changes", 2026-12-07) | done (pin moved to v1.3.0, WP #353) |
| `ci-runner` | VM × 1 | `module.runner.proxmox_virtual_environment_vm.this` (moved from `proxmox_virtual_environment_vm.runner`) | headless-vm-disposable v1.3.0 | v1.2.0: `disk[0].iothread` true → false; v1.3.0: none | done (pilot, WP #350) |
| `ci-disposable` | VM × 0–1 (CI probe) | `proxmox_virtual_environment_vm.probe` | none | not expressible: table B | stays a resource (recommended) |
| `k3s` | VM × 3 (`for_each`) | `module.node["<name>"].proxmox_virtual_environment_vm.this` (moved) | headless-vm-disposable v1.3.0 | iothread; `firewall` and `queues` where `nic_firewall = false` / `nic_queues > 0` | done (WP #353) |
| `storage` | VM × 1 | `module.storage.proxmox_virtual_environment_vm.this` (moved) | headless-vm v1.3.0 | iothread; firewall; queues; **data disk scsi1 removed** | done (WP #353) |
| `postgresql` | VM × 3 (`for_each`) | `module.node["<name>"].proxmox_virtual_environment_vm.this` (moved) | headless-vm v1.3.0 | iothread; firewall/queues per member; **data disk scsi1 removed** | done (WP #353) |
| `dns` | VM × 2 (primary, standby) | `module.dns["<name>"].proxmox_virtual_environment_vm.this` (moved) | headless-vm-disposable v1.3.0 | iothread | done (WP #353) |
| `edge` | CT × 2 (`for_each`) | `module.edge["<name>"].proxmox_virtual_environment_container.this` (moved) | lxc-container v1.3.0 | none | done (WP #354) |
| `phase` | VM × 1 | `module.phase.proxmox_virtual_environment_vm.this` (moved) | headless-vm v1.3.0 | iothread; firewall true ← false | done (WP #353; gains prevent_destroy) |
| `vaultwarden` | CT × 1 | `module.vault.proxmox_virtual_environment_container.this` (moved) | lxc-container v1.3.0 | none | done (WP #354) |
| `authentik` | VM × 1 | `module.identity.proxmox_virtual_environment_vm.this` (moved) | headless-vm v1.3.0 | iothread; firewall | done (WP #353; gains prevent_destroy) |
| `observability` | VM × 1 | `module.observability.proxmox_virtual_environment_vm.this` (moved) | headless-vm v1.3.0 | iothread; firewall | done (WP #353; gains prevent_destroy) |
| `media` | CT × 5 (`for_each`) | `module.service["<name>"].proxmox_virtual_environment_container.this` (moved) | lxc-container-host-mounts v1.3.0 | none | done (WP #354) |
| `home-assistant` | VM × 1 | `proxmox_virtual_environment_vm.home_assistant` | none | not expressible: table B | stays a resource (recommended) |
| `disposable-vm` | VM × 0–1 | `module.vm.proxmox_virtual_environment_vm.this` | headless-vm-disposable v1.3.0 | none | done (pin moved to v1.3.0, WP #353) |
| `pve-media` | no guest (`proxmox_download_file` only) | — | — | — | — |
| `pve-media-storage` | no guest (`proxmox_storage_nfs`) | — | — | — | — |

Not live by that definition but already on the module: `validation-guest` (headless-vm v1.2.0) and `ci-runner-pool`
(headless-vm v1.1.0, never applied).

"Diff" in the table means: the attribute the plan would change on the running guest. A removed `scsi1` disk is the
dangerous one: the module has one disk, so the plan would detach the PostgreSQL and NFS data disks.

### A. The eight cloud-image VM roots, argument by argument

Roots: ci-runner (CR), storage (ST), postgresql (PG), k3s (K3), dns (DN), phase (PH), authentik (AU),
observability (OB). "=" means the root sets the module's value; a ✗ is a diff with v1.2.0.

| Argument or block the root sets | Module input | Module value where the root passes nothing | CR | ST | PG | K3 | DN | PH | AU | OB |
|---|---|---|---|---|---|---|---|---|---|---|
| `node_name`, `vm_id`, `name` | `profile.node`, `.vm_id`, `.name` | — (required) | = | = | = | = | = | = | = | = |
| `description` (literal; K3 per role) | `description` | null (unset) | = | = | = | = | = | = | = | = |
| `tags` | `tags` (after "terraform") | `["terraform"]` | = (order only) | = | = | = | = | = | = | = |
| `started = true`, `on_boot = true` | `started`, `on_boot` | false, false | = | = | = | = | = | = | = | = |
| `reboot_after_update = false`, `machine = "q35"`, `scsi_hardware = "virtio-scsi-single"`, `boot_order = ["scsi0"]` | fixed | same | = | = | = | = | = | = | = | = |
| `agent { enabled = true, timeout = "2m" }` | `agent_timeout` | provider 15m | = | = | = | = | = | = | = | = |
| `cpu.cores` | `profile.cores` | — | = | = | = | = | = | = | = | = |
| `cpu.type` (v2-AES; ST v3; PG/K3 per node) | `cpu_type` | "x86-64-v2-AES" | = | = | = | = | = | = | = | = |
| `memory.dedicated` (no `floating`) | `profile.memory` | — | = | = | = | = | = | = | = | = |
| `disk[0]` datastore, `import_from`, `size` | `profile.disk_datastore`, `image_id`, `profile.disk_gb` | — | = | = | = | = | = | = | = | = |
| `disk[0].discard = "on"`, `ssd = true` | `disk_discard`, `disk_ssd` | "ignore", false | = | = | = | = | = | = | = | = |
| `disk[0].iothread = true` | **none** | provider default false | ✗ | ✗ | ✗ | ✗ | ✗ | ✗ | ✗ | ✗ |
| second `disk` scsi1 (`file_format = "raw"`, size, discard on, ssd, iothread) | **none** | absent | — | ✗ | ✗ | — | — | — | — | — |
| `network_device.bridge`, `model = "virtio"` | `profile.bridge`, fixed | — | = | = | = | = | = | = | = | = |
| `network_device.firewall` (CR, DN true; ST, PH, AU, OB false; PG/K3 `nic_firewall`, default true) | **none**, fixed true | true | = | ✗ | ✗ per member | ✗ per node | = | ✗ | ✗ | ✗ |
| `network_device.queues` (ST = cores; PG/K3 `nic_queues`, default 0) | **none** | provider default 0 | — | ✗ | ✗ where > 0 | ✗ where > 0 | — | — | — | — |
| `initialization.datastore_id` (= the disk's datastore) | `profile.disk_datastore` | — | = | = | = | = | = | = | = | = |
| `ip_config.ipv4` address, gateway; `dns.servers` | `profile.ipv4`, `.gateway`, `.dns_servers` | — | = | = | = | = | = | = | = | = |
| `user_account` username, keys (trimmed) | `username`, `ssh_public_key` | "debian" | = | = | = | = | = | = | = | = |
| `operating_system.type = "l26"` | fixed | same | = | = | = | = | = | = | = | = |
| `ignore_changes = [started, disk[0].import_from]` | fixed | same | = | = | = | = | = | = | = | = |
| `prevent_destroy` | variant | headless-vm: true | none | true | true | none (cattle) | none (cattle) | none | none | none |
| per-instance `disk_datastore` via `coalesce` (PG, K3, DN) | root computes `profile.disk_datastore` | — | — | — | = | = | = | — | — | — |
| `for_each` over instances (PG, K3, DN) | `for_each` on the module call | — | — | — | = | = | = | — | — | — |

Per root, the inputs that would make the plan unchanged: CR `disk_iothread`; DN `disk_iothread`; PH, AU, OB
`disk_iothread`, `network_firewall`; K3 `disk_iothread`, `network_firewall`, `network_queues`; ST and PG those three
plus `data_disks`. Variant: K3 and DN are rebuildable on purpose (no `prevent_destroy`): headless-vm-disposable.
CR carries no guard and keeps none (headless-vm-disposable). PH, AU and OB hold state (the secret store, the identity
provider, the measurement history): headless-vm, so they gain `prevent_destroy` with the move (the lead's review of
WP #353, see Open questions).

### B. VM roots outside the headless cloud-image shape

| Root | What it sets that headless-vm v1.2.0 fixes differently or cannot express |
|---|---|
| `pve-management-control` | installer from an ISO: no `initialization`, no `import_from` (`file_format = "raw"` empty disk), `cdrom` ide2 from a `proxmox_download_file`, `boot_order = ["scsi0", "ide2"]`, `smbios.serial` (autoinstall seed), `bios = "seabios"`, `vga { std, 32 }`, dynamic `hostpci` (GPU mapping), `protection = true`, `cpu.type = "host"`, `agent.timeout = "2m"`, `count` |
| `home-assistant` | appliance: no `initialization` (no cloud-init, no SSH user), `bios = "ovmf"` with `efi_disk` (4m, no pre-enrolled keys), `protection = true`, `tablet_device = false`, `memory.floating = 0`, `import_from` a `media:` volume string, `agent.timeout = "5m"`, `firewall = false`, iothread, a `precondition` on the media storage |
| `ci-disposable` | empty probe: `pool_id`, no tags, no `agent`, no `machine`, no `boot_order`, no `network_device`, no `initialization`, no `import_from` (1 GB raw disk), `cpu.type` unset (provider default), started false |

Making the module accept these would turn `headless-vm` into a general VM resource with optional blocks (ISO,
UEFI, PCI passthrough, no cloud-init, no NIC). These three are each the only guest of their kind. Recommendation:
they stay plain resources, recorded in `tests/collection-adoption.py` `INLINE_VM_ROOTS` with that reason; the
lead decides.

### C. The container roots before the container module (lxc-container since v1.3.0, WP #354)

| Argument or block | edge (× 2) | vaultwarden (× 1) | media (× 5) |
|---|---|---|---|
| `node_name`, `vm_id` | per entry | var | `var.node` for all, per-entry id |
| `description` | `"<name>: …"` | `"<name>: …"` | `"<name>: …"` |
| `tags` | terraform, edge | terraform, vault | terraform, media |
| `unprivileged = true`, `started = true`, `start_on_boot = true` | = | = | = |
| `features.nesting = true` | = | = | = |
| `cpu.cores`; `memory.dedicated`, `memory.swap` | per entry | var | per entry |
| `disk` datastore, size (GB) | per entry, `coalesce` | var | var datastore, per-entry size |
| `network_interface` name `eth0`, bridge | = | = | = |
| `network_interface.firewall` | false | false | true |
| `initialization.hostname` | entry key | `container.name` | entry key |
| `initialization.dns.servers`, `ip_config.ipv4` address and gateway | = | = | = |
| `initialization.user_account.keys` (no password) | = | = | = |
| `operating_system.template_file_id`, `type = "debian"` | per-node copy | own copy | one copy |
| `ignore_changes` | started, template | started, template | started, template, `mount_point`, `device_passthrough` |
| `prevent_destroy` | none | none | none |
| not set by any root | `mount_point`, `device_passthrough` (media: added out of band by `make media-mounts`), `console`, `startup`, `pool_id`, `protection`, `hook_script`, password |

## Requirements for the modules

Written on work package #350 (delivered in doku-tofu-modules v1.3.0, WP #351) as `Blocked: dependency | doku-tofu-modules | …` lines, self-contained for the module's
agent. Summary:

- **headless-vm (and headless-vm-disposable, kept identical)**, a minor release, every input defaulting to the value
  that leaves today's plans unchanged: `disk_iothread` (bool, false) on the OS disk; `network_firewall` (bool, true);
  `network_queues` (number, 0 or null = unset); `data_disks` (a list, default empty; each entry: interface
  `scsi1` to `scsi7`, size in GB, an optional datastore defaulting to `profile.disk_datastore`, discard, ssd,
  iothread; rendered with `file_format = "raw"`).
  The pilot needs only `disk_iothread`.
- **A container module** (with and without `prevent_destroy`, as the VM pair, or without it only: no live container
  has it) declaring one `proxmox_virtual_environment_container.this` with the inputs of table C, fixed
  `unprivileged = true`, `features.nesting` (input, default true), `operating_system.type` (input, default
  "debian"), `ignore_changes = [started, operating_system[0].template_file_id, mount_point, device_passthrough]`
  (lifecycle cannot come from a variable; ignoring the two blocks is required for media and hides only out-of-band
  additions elsewhere), output `container`.

## Pilot

**Chosen: `ci-runner`** (ci-runner-01). Among the allowed VM roots (not k3s, PostgreSQL, DNS, edge or the
workstation) it has the smallest gap, one attribute (`disk[0].iothread`); phase, authentik and observability add
`firewall`, storage adds a data disk and queues, home-assistant and ci-disposable are outside the module's shape. Its
data is a cache: a mistake costs a runner rebuild, not data.

**Done on v1.3.0** (doku-tofu-modules `17faee8`, released 2026-12-10 with `disk_iothread`, `network_firewall`,
`network_queues`, `data_disks` and the two container modules; WP #351). On v1.2.0 the move would have set `iothread`
from true to false. The lead's rule: a root without `prevent_destroy` today goes onto `headless-vm-disposable`, so
the runner keeps its lifecycle. The change, `terraform/stacks/ci-runner/main.tf`:

```hcl
module "runner" {
  source  = "git::https://git.doku-lab.net/doku-automation/doku-tofu-modules.git//modules/headless-vm-disposable?ref=v1.3.0"
  profile = { node, vm_id, name, ipv4, cores, memory from var.profile; disk_gb = var.profile.os_disk_gb;
              disk_datastore, bridge, gateway, dns_servers from the root's variables }
  image_id = proxmox_download_file.debian.id    # unchanged address
  ssh_public_key = <the root's key, Ed25519>    username = var.admin_username
  tags = ["ci-runner"]    description = <unchanged literal>    started = true    on_boot = true
  agent_timeout = "2m"    disk_discard = "on"    disk_ssd = true    disk_iothread = true
}

moved {
  from = proxmox_virtual_environment_vm.runner
  to   = module.runner.proxmox_virtual_environment_vm.this
}
```

Offline evidence: `tofu validate` and `tofu test` (6 runs) pass against the module's tree. A new run,
`module_renders_the_former_resource`, pins every argument the former resource set, and it fails when
`disk_iothread` is dropped. With the real provider (bpg/proxmox 0.112.0, `plan -refresh=false`, an unreachable
endpoint, no Proxmox), the planned `after` and `after_unknown` values of the old resource and of the module's
resource are identical, except for the order of `tags`, which shows no diff (see above). The
`proxmox_download_file` is identical too. The ci-runner-* Make targets are unchanged. `ci-runner` left
`INLINE_VM_ROOTS` in `tests/collection-adoption.py`. The plan against the live state is the lead's, by the method
below.

## Method note: proving 0/0/0 before merge, and the rollback

The state of a live root exists only in the main checkout on the workstation (`terraform/stacks/<root>/terraform.tfstate`,
untracked). The lead proves the candidate without copying it:

1. Fetch the candidate branch into a separate worktree of the main checkout (`git worktree add`), never switch the
   main checkout itself.
2. In the worktree's root directory, with the root's `terraform.tfvars` read from the main checkout (`-var-file`,
   not copied) and a private `TF_DATA_DIR` under `.local/`: `tofu init -input=false -lockfile=readonly` (local
   backend, no state yet in the worktree), then, with the same credentials the root's `-plan` Make target uses,
   `tofu plan -input=false -lock=true -state=<main checkout>/terraform/stacks/<root>/terraform.tfstate -out=<.local
   plan>`. `plan` reads the state and the cluster, holds the state's lock while it runs, and writes nothing to the
   state (a plan never persists its refresh).
3. `tofu show -json <plan> | .venv/bin/python scripts/tofu-plan-policy.py --no-change -` must print
   `plan policy: ok` (every `resource_changes` action is `no-op` or `read`), and every address of the root's
   `moved` blocks must appear in `resource_changes` with `previous_address` set to the old address. The human
   summary must read `0 to add, 0 to change, 0 to destroy` with the moves listed. Keep both outputs under
   `.local/reviews/` as evidence.
4. Merge; then run the root's ordinary `-plan`/`-apply` targets from the main checkout: the apply writes only the
   moves into the state (its `.backup` beside it is the pre-move state).

Rollback: before the apply, revert the merge commit; nothing changed. After the apply, revert the commit and add the
inverse `moved` block (`from = module.<name>.proxmox_virtual_environment_vm.this`, `to` the former address) in the
revert, and prove it the same way: the guest is never touched, only addresses in the state.

## Inferences

- The provider defaults named above (iothread false, queues 0, no floating) are those of the bpg/proxmox 0.112.0
  schema as the roots' own comments and tests describe them; the first lead plan of a converted root confirms them.

## Open questions

- Decision for the lead: do `pve-management-control`, `home-assistant` and `ci-disposable` stay plain resources
  (recommended), or does the module grow ISO, UEFI, passthrough and no-cloud-init options?
- Decided by the lead (WP #350 and the review of WP #353, 2026-12-10): ci-runner, k3s and dns, rebuildable, move onto
  headless-vm-disposable; storage, postgresql, phase, authentik and observability, which hold state, onto headless-vm
  (the last three gain `prevent_destroy` with the move).
