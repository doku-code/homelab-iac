---
title: headless-vm-disposable
description: ''
published: true
tags: []
editor: markdown
---

# headless-vm-disposable

> **Source:** doku-automation/doku-tofu-modules · commit [3c6e3e7f05fc](https://git.doku-lab.net/doku-automation/doku-tofu-modules/src/commit/3c6e3e7f05fc9869c393398744fb554b0348ca38/modules/headless-vm-disposable/README.md) · `modules/headless-vm-disposable/README.md` · [on v1.4.0](https://git.doku-lab.net/doku-automation/doku-tofu-modules/src/tag/v1.4.0/modules/headless-vm-disposable/README.md)

The [`headless-vm`](/repositories/doku-tofu-modules/modules/headless-vm) module for short-lived VMs (CI runners, test machines): same inputs,
outputs, defaults and resource body, but **without** `lifecycle { prevent_destroy = true }`, so
`tofu destroy` (or removing the module call) deletes the VM. `ignore_changes = [started, disk[0].import_from]`
is kept.

A `lifecycle` meta-argument cannot come from a variable, hence a second module instead of a flag.
`scripts/check-disposable-drift.sh` (run in CI) fails if this module differs from `headless-vm` in anything
but that one line: `main.tf` is compared with the guard line removed, and `variables.tf`, `outputs.tf`,
`versions.tf`, the lock file and the shared tests must be byte-identical. Change `headless-vm` first and copy
the change here.

## Usage

```hcl
module "ci_vm" {
  source = "git::https://git.doku-lab.net/doku-automation/doku-tofu-modules.git//modules/headless-vm-disposable?ref=v1.2.0"

  profile = {
    node           = "pve-lab"
    vm_id          = 9901
    name           = "ci-ephemeral-01"
    disk_datastore = "local-lvm"
    bridge         = "vmbr0"
    ipv4           = "192.0.2.90/24"
    gateway        = "192.0.2.1"
    dns_servers    = ["192.0.2.53"]
    cores          = 2
    memory         = 2048
    disk_gb        = 16
  }
  image_id       = proxmox_download_file.debian.id
  ssh_public_key = file("${path.module}/keys/ci.pub")
  started        = true
  description    = "netbox-lease: ${var.lease_id}" # `description` needs v1.1.0 or later
  # The image has no qemu-guest-agent; Ansible installs it after the apply, so do not wait 15 minutes for it.
  agent_timeout = "30s" # `agent_timeout` needs v1.2.0 or later
}
```

Set `agent_timeout` only when the guest agent is installed after `tofu apply`; the configuration step must then
not depend on the agent (see [Guest agent wait](/repositories/doku-tofu-modules/modules/headless-vm#guest-agent-wait)).

Do not switch an existing long-lived VM to this module only to destroy it; changing `source` between the two
modules keeps the resource address, so a switch alone plans no changes but silently removes the guard.

## Inputs and outputs

Identical to [`headless-vm`](/repositories/doku-tofu-modules/modules/headless-vm#inputs).

## Tests

`tests/profiles.tftest.hcl` and `tests/fixtures/` are copies of the `headless-vm` tests;
`tests/disposable.tftest.hcl` (only here) additionally applies the module with the mock provider and then
destroys it in a second run that switches the module call off (`tests/fixtures/toggle`), both with
`agent_timeout = "30s"` as a disposable root sets it. With `prevent_destroy`
that run fails. The destroy is an explicit run because a destroy refused during `tofu test` cleanup is only
printed and does not change the exit code (OpenTofu 1.13.9); `scripts/ci-checks.sh` also fails on that message.
