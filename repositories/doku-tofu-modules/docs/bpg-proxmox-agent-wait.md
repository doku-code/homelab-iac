---
title: Guest agent wait in `bpg/proxmox` 0.112.0
description: ''
published: true
tags: []
editor: markdown
---

# Guest agent wait in `bpg/proxmox` 0.112.0

> **Source:** doku-automation/doku-tofu-modules · commit [17faee8c5aa8](https://git.doku-lab.net/doku-automation/doku-tofu-modules/src/commit/17faee8c5aa8e12fcc6cc9e7255ee8b3b250a3f7/docs/bpg-proxmox-agent-wait.md) · `docs/bpg-proxmox-agent-wait.md` · [on v1.3.0](https://git.doku-lab.net/doku-automation/doku-tofu-modules/src/tag/v1.3.0/docs/bpg-proxmox-agent-wait.md)

Reference for the `agent_timeout` input of `modules/headless-vm` and `modules/headless-vm-disposable` (since
v1.2.0). It records what the provider pinned by these modules does with `agent { timeout }`, so a consumer can choose
a value. Established on 2026-12-05 by reading the provider source at tag `v0.112.0`
(commit `ed6cba4ae401da959892cd25676108c2bbff22d5`, github.com/bpg/terraform-provider-proxmox) and its
`docs/resources/virtual_environment_vm.md` at that tag. Line numbers refer to that commit. Nothing here was
exercised against a real Proxmox VE; the last section lists what is not verified.

## The argument

| Argument | Type | Default | Notes |
|----------|------|---------|-------|
| `agent.timeout` | string | `"15m"` | Go `time.ParseDuration` syntax (`TimeoutValidator`, `proxmoxtf/resource/vm/validators.go:244`). Stored in OpenTofu state only: the update request sends `enabled`, `trim` and `type` to Proxmox, never the timeout (`vm.go:6266-6291`); a read keeps the value from state (`vm.go:4424-4435`). |
| `agent.wait_for_ip.disabled` | bool | `false` | `true` skips the agent lookup entirely (`proxmox/nodes/vms/vms.go:564-570`): no wait, no warning, but `ipv4_addresses`, `ipv6_addresses` and `network_interface_names` stay empty even after the agent runs. |
| `agent.wait_for_ip.ipv4` / `.ipv6` | bool | `false` | Which address family must be reported before the wait ends; both false means any global unicast address. |

The module renders only `enabled = true` and, when `agent_timeout` is set, `timeout`. It does not expose
`wait_for_ip`.

## When the provider waits

There is one wait in the VM resource: `network.ReadNetworkValues` (`proxmoxtf/resource/vm/network/network.go:185-258`),
called from every read of the resource (`vm.go:5613-5622`). It waits only if **both**

- the resource's `started` attribute is `true` (module input `started`, default `false`), and
- the VM's *actual* Proxmox configuration has the agent enabled (`agent: enabled=1`, which the module always sets).

A read happens:

- at the end of a create (`vmCreateStart` starts the VM, then calls `vmRead`, `vm.go:3488-3532`) and at the end of
  an update (`vm.go:7113`);
- on every refresh: `tofu plan`, `tofu apply` without a saved plan, `tofu plan -destroy` and `tofu refresh`. The
  refresh uses the timeout stored in the prior state, so a VM created with the default keeps waiting 15 minutes on
  refresh until an apply has stored a different value.

The wait polls `GET /nodes/{node}/qemu/{vmid}/agent/network-get-interfaces` with a fixed 1 s delay
(`retry.NewPollOperation`, `proxmox/retry/retry.go:219-256`) until the agent reports at least one non-loopback
global unicast address (`vms.go:559-667`). "Agent not running" answers (HTTP 400, or 500 mentioning the QEMU guest
agent) are retried; HTTP 403 ends the wait at once.

## Outcomes

| Situation | Create (`started = true`) | Later refresh |
|-----------|---------------------------|---------------|
| Agent running and reporting an address | Returns as soon as the address is reported; addresses stored. | Same, usually on the first poll. |
| Agent absent (not installed, not started) | Waits the whole timeout, then a **warning** (not an error): `error waiting for network interfaces from QEMU agent` / `timeout while waiting for the QEMU agent on VM "<id>" to publish the network interfaces`. The apply succeeds and the VM is in state. | Same wait and warning on every refresh. |
| `started = false` or agent disabled in Proxmox | No wait. | No wait. |

After a timed-out wait, `ipv4_addresses`, `ipv6_addresses`, `network_interface_names` and `mac_addresses` are set
to empty lists (`network.go:245-255`). They are filled by the next refresh after the agent runs. Nothing in this
module or its outputs depends on them except the whole `vm` object.

## Changing the value on an existing VM

The plan shows an in-place update of the `agent` block (`~ timeout = "15m" -> "30s"`). The apply sends the
unchanged agent settings (`enabled`, `trim`, `type`) to Proxmox and marks the update as needing a reboot
(`vm.go:6290`). Because the module sets `reboot_after_update = false`, a running VM is not rebooted; the provider
emits the warning `a reboot is required to apply configuration changes, but automatic reboots are disabled by
'reboot_after_update = false'. Please reboot the VM manually.` (`vm.go:2102-2116`, `2225-2231`). A stopped VM is
just updated.

## Related Proxmox behaviour (provider documentation, not source)

With `agent.enabled = true` Proxmox uses the guest agent for Shutdown and Reboot. While the agent is not running,
those operations time out and hold a lock on the VM ("Qemu guest agent" section of the provider's VM resource
documentation). On destroy the provider shuts the VM down through Proxmox (`vmShutdown` with `forceStop = true` and
`timeout_shutdown_vm`, default 1800 s) when the agent is enabled, otherwise it stops it (`vm.go:2051-2081`,
`7451-7470`). `agent_timeout` does not change either path.

## Not verified

- Behaviour against a real Proxmox VE: everything above is read from source and documentation, and the module
  tests use a mocked provider (which applies no provider defaults: an unset `timeout` plans as `null`).
- That the published `0.112.0` binaries were built from commit `ed6cba4` (the tag was not compared with the
  registry artefacts).
- Whether Proxmox VE records a pending change when the provider re-sends an identical `agent` value to a running
  VM during a timeout-only update.
- How long a destroy takes for a running VM with the agent enabled but never installed (Proxmox's agent shutdown
  with `forceStop`); relevant only to a teardown after a failed configuration.

## Options for guests whose image has no agent (decision note, TASK-083)

| | (a) `agent_timeout` input | (b) agent installed by cloud-init | (c) image that ships the agent |
|-|---------------------------|-----------------------------------|--------------------------------|
| Module change | This release (1.2.0, minor): optional input, default `null` = unchanged. | New optional input such as `vendor_data_file_id` (default `null`) passed to `initialization.vendor_data_file_id`, in a later minor release. | None. |
| Needs | Consumer bumps `ref` and sets a short value. | A vendor-data snippet (`packages: [qemu-guest-agent]`, `runcmd: [systemctl enable --now qemu-guest-agent]`) on a storage with `snippets` content. `proxmox_virtual_environment_file` uploads snippets over SSH to the node (provider `ssh` block, so node SSH credentials for OpenTofu); placing the file on the coming shared storage `media` out of band avoids that. Not possible until `media` with `snippets` exists. | An image build (for example `virt-customize --install qemu-guest-agent` on the Debian 13 generic cloud image), checksums, a refresh cadence, distribution to `local:import` on each node; consumer image-name guards (root `image_id` validation, orchestrator `IMAGE_RE`) must accept the new name. |
| Effect on apply | Waits only the short value, then warns; agent-reported addresses empty until a later refresh. | The agent starts at the end of cloud-init's package stage, so the default wait ends when cloud-init has installed packages (about 3 min with `package_upgrade`): apply returns with addresses, after apt is done. | The agent starts at boot; the wait ends within about a minute with addresses. |
| Breaks / costs | A workaround: the agent still arrives late, so Proxmox Shutdown/Reboot through the agent keep failing until the configuration step runs (as today). Setting it on an existing VM is an in-place update with a reboot-required warning (no reboot). | Every new VM installs from the mirror at first boot (already the case for `package_upgrade`); one more cloud-init artefact to own. | A custom image to build, patch and trust instead of the signed upstream image. |

**Recommendation.** Now: (a), with consumers whose configuration tool installs the agent (the disposable root)
setting a short wait; existing consumers change nothing. Target: (b) once `media` offers `snippets`: the agent is
then present when OpenTofu waits for it, the default wait returns real addresses, and cloud-init's apt work is
finished before the configuration step starts; such consumers then drop `agent_timeout`. (c) remains the better
choice if an image pipeline is built for other reasons, because it removes the first-boot install as well.
