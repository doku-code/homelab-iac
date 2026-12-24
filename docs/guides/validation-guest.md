---
title: 'Validation guest: the merge gate''s steps units on pve-compute'
description: Plan, apply and configure validation-01 (VM 305), the credential-free guest where the lead runs the gate's steps units over SSH; first run, rebuild, removal and the packet filter's rules.
published: true
tags:
- guide
- draft
- merge-gate
- ci
- pve-compute
editor: markdown
date: '2026-12-23T00:00:00.000Z'
dateCreated: '2026-12-08T00:00:00.000Z'
---

# Validation guest: the merge gate's steps units on pve-compute

> **ID:** GUIDE-validation-guest-the-merge-gate-s-steps-units-on-pve-compute · **Type:** guide · **Status:** draft · **Updated:** 2026-12-23 · **Source:** Homelab/homelab-iac · commit [ad5d45692393](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/ad5d456923939f359303a47c43f7b7b17144bbd2/docs/guides/validation-guest.md) · `docs/guides/validation-guest.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/guides/validation-guest.md)
>
> **Related:** [Remote validation capacity for merge candidates and its trust model](/docs/investigations/remote-validation-capacity-for-merge-candidates-and-its-trus) · [Engineering orchestration](/docs/guides/engineering-orchestration) · [CI runners: the pool, the publication process, rebuild and capacity expansion](/docs/guides/ci-runners) · [Operating-system patching: how each class of host is patched, read and restarted](/docs/guides/operating-system-patching) · [ADR-008: Workstation bootstrap, validation-only CI](/docs/decisions/adr-008-workstation-bootstrap-ct301-validation-only) · [ADR-021: autonomous engineering program, standing authorization and repository organizations](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv) · [ADR-025: CI execution architecture](/docs/decisions/adr-025-ci-execution-architecture-one-validation-label-on-a-general)

`validation-01` is a Debian 13 VM on pve-compute on which the lead runs the merge gate's **steps units** over SSH,
with the same unit model as on the workstation: main's trusted `merge-gate.sh` as `claude-gate` in a transient
`systemd-run` unit, the tools checked against their pins in a root-owned directory, the exit status observed by the
lead. The trusted checks unit (secret scan, trust checks), the plan, the maps patch, the stamp and the merge stay on
the workstation. Why this shape and not a Forgejo runner: option (d) of the
[investigation](/docs/investigations/remote-validation-capacity-for-merge-candidates-and-its-trus). How a run is
integrated: [engineering orchestration](/docs/guides/engineering-orchestration#integrating-a-change).

**What it holds:** the account `claude-gate`, `/srv/merge-gate` (the run directories), `/opt/merge-gate-tools`
(root-owned: the pinned tools and the provider mirror), the account `gate-driver` the lead drives it as, a node
exporter. **What it never holds:** a credential of any kind (no Forgejo runner, registration, token, Phase login, SSH
private key), a checkout of its own, a cache that a candidate can write and a later run reads. Each run's controller
environment, collections and providers' unpacks are built inside the run's own directory, as on the workstation, and
removed with it.

| | |
|---|---|
| Root | `terraform/stacks/validation-guest` (doku-tofu-modules `headless-vm` pinned by commit, the release in the source line's comment), local state on the workstation |
| Allocation | VM **305**, **192.168.0.35/24**, pve-compute, `lab-vms` |
| Size | 12 vCPUs, 3500 MiB by default (at least 2560, the lead's choice) **without ballooning**, 32 GB (variables `cores`, `memory_mib`, `disk_gb`) |
| Role | `ansible/roles/validation_guest` (includes `agent_worker`'s `merge_gate.yml`), playbook `configure-validation-guest.yml` |
| Make | `validation-guest-check`, `-plan`, `-apply`, `-hostkeys`, `-configure` |
| Monitoring | node exporter scraped by the observability VM (job `validation-guest`); no Homepage card (the operator's decision of 2026-12-09) |
| Tests | `make validation-guest-check` (mocked `tofu test`, syntax check, `tests/validation-guest.py`) |

## Allocation and size

The allocation is the last slot of the CI block, by the repository's records: `services/netbox/inventory.yaml`
(`ranges`: .33–.35 for VMIDs 303–305), `terraform/stacks/ci-runner/variables.tf` (303/.33 is ci-runner-01),
`terraform/stacks/ci-runner-pool/variables.tf` (304/.34 is ci-runner-02, planned) and
`docs/reference/infrastructure-inventory.md` (.36 to .39 are taken by the Tailscale routers, the secret store and the
workstation). ADR-025 had named 305/.35 for a later `ci-runner-03`; the pool root no longer admits it, and the CI
range ends at .34, so one slot cannot be planned by two roots. A second pool runner needs a new block. **The lead
confirms VM 305 and .35 (free in Proxmox, no ARP answer, reserved in NetBox) before the first plan.**

Memory is pve-compute's constraint, not CPU (32 threads at load 0.1 on 2026-12-08). The operator, 2026-12-08:
"Resolve the guest's memory allocation using actual host capacity. Do not bypass the capacity preflight." The guest's
memory is therefore a value the lead passes (`VALIDATION_GUEST_MEMORY_MIB`, variable `memory_mib`): **3500 MiB by
default, at least 2560**, no ballooning. The lead makes room for it by reducing the configured memory of other guests
on pve-compute before the apply (read 2026-12-08 23:10Z: 30701 MiB on the node, 29184 MiB configured for the running
guests, five stopped guests of the operator). 12 vCPUs give `merge-gate.sh` 4 concurrent steps with `TEST_JOBS` 3.

### The steps unit's memory limits on this guest

The steps unit peaked at about 2.3 GiB with 4 concurrent steps on the workstation, where the runner gives it
`MemoryMax=5G` and `MemoryHigh=4G`: above this guest's memory, and the guest has no swap, so the kernel's global OOM
killer would act before the unit's limits. The remote runner takes the limits per host (`memory_max=` and
`memory_high=` in its host file, #312). For this guest at 3500 MiB:

| Host setting | Value | Why |
|---|---|---|
| `memory_max` | `2900M` | above the measured peak; leaves about 600 MiB to the guest's own services (sshd, journald, the node exporter) and the kernel |
| `memory_high` | `2500M` | reclaim slows the unit before it reaches the hard limit |

A different `memory_mib` needs new values, recorded here and on the work package.

### The capacity guard

The root has a variable `available_mib` **without a default**, and refuses `memory_mib + host_reserve_mib` (1024 MiB
by default, at least that) above it: no plan without a fresh read of pve-compute. Read it just before the plan, over
the workstation's root SSH to the node:

```sh
ssh root@192.168.0.14 awk "'/MemAvailable/ {print int(\$2/1024)}'" /proc/meminfo
```

That read is a moment, not the commitments. The plan target therefore **always** runs the existing memory preflight
(`scripts/ci-runner-pool-preflight.py --plan-json`, the pool's): every guest's *configured maximum* memory on the
node, running or stopped, plus this one, against the node less a 3 GiB reserve. There is no way to skip it: a refusal,
or a preflight that cannot read the API, moves the plan to `validation-guest.refused.tfplan` and prints no checksum.

Stopped guests the operator keeps stopped can be left out of the count with
`VALIDATION_GUEST_EXCLUDE_STOPPED=<vmid>,…` (the preflight refuses to leave out a running guest, one that starts at
boot or one under HA). The target prints the list with the memory values; **the list and each guest's reason go on the
work package**, with the plan summary. If the preflight still refuses, the way on is less memory configured elsewhere
on pve-compute or a smaller guest (down to 2560 MiB, with smaller unit limits), never a plan without the preflight.

## Plan, apply, host key

The commands in order; each target refuses without its approval variable. `MGMT_INPUT_SOURCE` is the workstation's
usual Proxmox token source.

1. `cp terraform/stacks/validation-guest/terraform.tfvars.example terraform/stacks/validation-guest/terraform.tfvars`
   and set `image_id` to the Debian 13 cloud image on pve-compute (`pvesm list local --content import` on the node;
   deploy-runner's download is there).
2. Reserve VMID 305 and 192.168.0.35 in NetBox (`make netbox-plan`/`netbox-apply` from `services/netbox/inventory.yaml`,
   which now names the range and the `role-validation-guest` context).
3. Plan:
   ```sh
   make validation-guest-plan VALIDATION_GUEST_ALLOCATION_REVIEWED=yes VALIDATION_GUEST_NEW_STATE=yes \
     VALIDATION_GUEST_AVAILABLE_MIB=<the read> VALIDATION_GUEST_MEMORY_MIB=3500 \
     [VALIDATION_GUEST_EXCLUDE_STOPPED=<vmid>,…] MGMT_INPUT_SOURCE=…
   ```
   **The plan must show exactly one resource to add**, `module.guest.proxmox_virtual_environment_vm.this`, and nothing
   to change or destroy, with: `node_name = "pve-compute"`, `vm_id = 305`, `name = "validation-01"`, `cpu.cores = 12`,
   `memory.dedicated` = the `VALIDATION_GUEST_MEMORY_MIB` passed (3500 by default) and **`memory.floating = 0`** (no balloon), `disk.size = 32` on `lab-vms` from the
   `image_id`, `discard = "on"`, `ip_config` 192.168.0.35/24 gateway 192.168.0.1, DNS 192.168.0.20, user `debian` with
   the workstation's key, `started` and `on_boot` true, tags `terraform` and `validation-guest`. The NetBox allocation
   check passes, the preflight accepts (with the excluded guests it names), then the plan's sha256.
4. Apply exactly that plan:
   `make validation-guest-apply VALIDATION_GUEST_APPLY_APPROVED=yes VALIDATION_GUEST_PLAN_SHA256=<sha> MGMT_INPUT_SOURCE=…`
5. Pin the host key from two channels (network and the VM's disk on pve-compute): `make validation-guest-hostkeys`.
6. Remove the `unapplied: true` mark of `validation-guest` in `services/netbox/inventory.yaml` in the change that
   records the apply, regenerate `services/netbox/doku-netbox.yaml` (`scripts/netbox-sync.py doku-config`), and run
   the synchronisation as usual.

## Configure

The lead generates the driving account's key pair and keeps the private half; only the `.pub` file is passed:

```sh
install -d -m 0700 .local/validation-guest
ssh-keygen -t ed25519 -N '' -C gate-driver@validation-01 -f .local/validation-guest/gate-driver
```

(Whether the private key gets a passphrase and an agent is the remote runner's choice; the role does not care.)

1. Check mode first, then for real:
   ```sh
   make validation-guest-configure VALIDATION_GUEST_CONFIGURE_APPROVED=yes \
     VALIDATION_GUEST_DRIVER_KEY=.local/validation-guest/gate-driver.pub VALIDATION_GUEST_ANSIBLE_ARGS=--check
   make validation-guest-configure VALIDATION_GUEST_CONFIGURE_APPROVED=yes \
     VALIDATION_GUEST_DRIVER_KEY=.local/validation-guest/gate-driver.pub
   ```
   On a fresh guest check mode reports what it would create: the accounts are not there yet, so the merge_gate tasks
   print "would install" for each tool, skip what needs the gate's group, and skip the proof. Without the proof the
   packet filter is not compared (its list comes from the proof; the task says "not compared in check mode"), on a
   fresh guest and on a configured one alike: a dry run's "changed" on it would mean nothing, and its diff stays off
   (#799). The role leaves `gate-driver`'s supplementary groups to merge_gate.yml (which appends `claude-gate`) and
   asserts the exact set afterwards: an extra group fails the play. The real run creates `gate-driver`, its key
   (root-owned, `restrict,from="192.168.0.39,192.168.0.30"`), the SSH hardening, the sudo rule, then the agent_worker role's
   merge_gate tasks with `gate-driver` in the lead's part: `claude-gate`, `/srv/merge-gate`, the tools and the
   provider mirror (main's lock files, from `refs/heads/main` of the workstation's checkout), and **the proof**: a
   sandboxed unit as `claude-gate` started by `gate-driver` with `sudo -n`, and the steps unit's network (from main's
   parser, `--unit-network`) shown enforced. Then the packet filter from what the proof derived, unattended upgrades,
   the node exporter.
2. Do not configure while a gate runs on the guest: the provider mirror's prune can remove a zip under a running step
   (as on the workstation).

### Check it by hand once

```sh
g=192.168.0.35; k=.local/validation-guest/gate-driver
ssh -i $k gate-driver@$g sudo -n -l                     # exactly the six rules below, NOPASSWD
ssh -i $k gate-driver@$g python3 -I -B - --check-tools /opt/merge-gate-tools < scripts/merge-gate-steps.py
ssh debian@$g sudo nft list ruleset | head -40          # the filter below (the role also asserts it is live)
ssh debian@$g sudo sshd -T -C user=gate-driver,addr=192.168.0.39,host=x | grep -i authorizedkeysfile   # the root-owned file only
ssh debian@$g 'curl -sSo /dev/null -w "%{http_code}\n" https://git.doku-lab.net/'   # answers
ssh debian@$g 'timeout 5 bash -c "</dev/tcp/192.168.0.10/8006" && echo OPEN || echo blocked'   # blocked
ssh -A -i $k gate-driver@$g 'test -z "$SSH_AUTH_SOCK" && echo no-agent'   # restrict: no agent forwarding
```

The tools check must print its OK line for every tool, as on the workstation; any mismatch is a failed role run, never
a reason to run the gate with `MERGE_GATE_TOOLS=none`.

## The first run

The lead's side (`--gate-host`, the transfer, the evidence) is `scripts/lead-integrate.sh`'s remote runner
(TASK-118's second half): the interface it relies on is exactly this guide's accounts and paths. The first remote
integration is compared with the local run of the same candidate: same `PASS` line fields, same skipped cases (the
stamp's list), `tools=verified`, and the report's wall and CPU time keyed by host. A case that skips on the guest but
not on the workstation (or the reverse) is a difference in what `/usr/bin` holds: compare with the role's
`validation_guest_packages`.

## The driving account and its sudo rule

`gate-driver` is in its own group and `claude-gate`'s (the lead's part of `merge_gate.yml`: owner of `/srv/merge-gate`,
which is `2750 gate-driver:claude-gate`). Its key is in `/etc/ssh/authorized_keys/gate-driver`, root-owned, with
`restrict` (no port, agent or X11 forwarding, no tunnel, no pty) and `from="192.168.0.39,192.168.0.30"`. SSH admits only
`debian` and `gate-driver`, and only from the lead's hosts (`validation_guest_lead_addresses`: the workstation .39 and
its successor agent-compute-01 .30 while both run, #595; .39 goes with the workstation's retirement); passwords are off.

The sudo rule (`/etc/sudoers.d/validation-guest`, from the role's one variable `validation_guest_sudo_rules`) lets
`gate-driver` run as root, without a password, the command lines the remote runner runs with `sudo -n`, each as narrow
as sudoers can say it (sudo 1.9.10 regular expressions over the whole argument string; the role requires that
version). R is a run directory, `/srv/merge-gate/runs/run\.[0-9a-f]{12}\.[a-z]{2}\.[0-9]{6}\.[0-9]+`:

| Command | Admitted arguments |
|---|---|
| `systemd-run` | any (see below) |
| `systemctl` | <code>&#94;stop &#45;&#45; merge&#45;gate&#45;&#91;0&#45;9a&#45;f&#93;&#123;12&#125;&#45;&#40;main&#124;candidate&#41;&#45;steps&#45;&#91;0&#45;9&#93;&#43;&#45;&#91;0&#45;9&#93;&#43;&#92;&#46;service&#36;</code> |
| `rm` | `^-rf --one-file-system -- R$` |
| `install` | `^-d -o claude-gate -g claude-gate -m 0700 -- (R) (R)/home$` |
| `stat` | `^-c %U\:%G\:%a\:%F -- (R)(/home)?$` |
| `find` | exactly `/ /tmp /var/tmp /dev/shm /run -mindepth 1 -xdev -path /srv/merge-gate/runs -prune -o -user claude-gate -print` (no wildcard: one would admit `-exec`) |

The rules name the gate's root and user: regenerate them if `root=`, `user=` or `roots=` change in the runner's host
file. `tests/validation-guest.py` compares the commands with the runner's `sudo -n` lines; once the runner's guide
lists its exact command lines, the test compares the rules with that list.

**`systemd-run` cannot be narrowed, so this rule is root on the guest**: later `-p User=` and other properties are
free, and sudo cannot pin them to the gate's argv. The narrow forms of the other commands bound mistakes, not this
account. It is the same power the lead's own sudo has on the workstation. What bounds it: the private key only the
lead holds, SSH from the lead's hosts only (the workstation and agent-compute-01), nothing but main's helper and the
lead's own command lines running as `gate-driver`, and a guest that holds nothing worth taking. A candidate never gets it: candidate code runs as
`claude-gate` (no sudo, own group only, checked by the role) in a unit with `NoNewPrivileges`, `ProtectSystem=strict`
and `ProtectHome`.

SSH reads `gate-driver`'s keys only from the root-owned file (a `Match User gate-driver` block at the end of
`sshd_config`): nothing running as `gate-driver` can add a key of its own. The role reloads sshd whenever either file
changes, after `sshd -t`.

## Packet filter

The guest's own nftables ruleset (`/etc/nftables.conf`, the template `roles/validation_guest/templates/nftables.conf.j2`);
no rule of the cluster firewall or pfSense changes. The steps unit keeps its own per-unit limit (`IPAddressDeny=` and
the hosts file from `scripts/merge-gate-steps.py --unit-network`, as on the workstation); this filter holds for
everything on the guest, the role's own downloads and root included.

| Direction | Destination or source | Why |
|---|---|---|
| in | 192.168.0.39, 192.168.0.30 tcp 22 | the lead (`gate-driver`) and Ansible (`debian`) from the workstation and agent-compute-01; nothing else may log in |
| in | 192.168.0.55 tcp 9100 | the observability VM scrapes the node exporter (the guest pushes nothing: candidate code runs on it) |
| in | ICMP, ICMPv6 errors and neighbour discovery (`meta l4proto icmpv6`, so MLD behind a hop-by-hop header matches too) | path MTU, reachability |
| out | 192.168.0.20 udp/tcp 53 | the guest's resolver: `getent ahosts git.doku-lab.net`, which `--unit-network` runs to write the unit's hosts file, and the guest's own lookups |
| out | 192.168.0.21 tcp 443 | `git.doku-lab.net` (the edge pair's shared address): the DokuLab package index (`requirements-doku.txt`) and the `doku.infra` release (`ansible/requirements.yml`) the steps install. Port 443 only: narrower than the unit's own limit, which admits every port of that address (`EDGE_LIMIT`). The role refuses to apply if the name resolves elsewhere |
| out | dropped: every range of `GATE_NETWORK["deny"]` (loopback, link-local, multicast, broadcast, RFC 1918, CGNAT, ULA, NAT64), this host's global IPv6 addresses and the site's public IPv4 | the Proxmox hosts, the workstation, the other guests, the gateway and the port forwards behind the public address are out of reach. The list is the proof's own `IPAddressDeny=` (main's parser); in check mode, before any proof, the static copy of `GATE_NETWORK["deny"]` |
| out | the internet | PyPI and galaxy.ansible.com (the controller environment and collections each run builds), the public resolvers the steps unit uses (1.1.1.1, 9.9.9.9), Debian's archive for the guest's updates, and the role's tool and provider downloads (github.com, releases.hashicorp.com, dl.k8s.io, the provider registries) |

The role writes the ruleset without a diff (it holds the site's public IPv4), loads it at once (`flush_handlers`, not at
the end of the play), starts `nftables` and asserts that `table inet validation_guest` is live before the play ends: a
later failure cannot leave the file written and the rules unloaded. Router advertisements are ignored
(`net.ipv6.conf.*.accept_ra = 0`): the LAN has no global IPv6 prefix today, and one advertised later would otherwise
make every LAN host reachable from the guest by its global address.
| forward | nothing | not a router |

Ansible must run from the workstation (192.168.0.39) or agent-compute-01 (192.168.0.30): from anywhere else the filter
locks it out (recover through the Proxmox console).

## Patching and monitoring

Unattended upgrades with Debian's security origins, no automatic reboot (its class in
`services/os-patching/inventory.yaml`; the OS patch report reads it through NetBox's group `validation_guest`). Reboot
when no integration runs; a reboot during a run kills the unit and the lead's run fails with its own message. An upgrade
of `git`, `python3` or `bash` under a running gate is not covered by the tools check (it verifies `/opt/merge-gate-tools`
only). The tool pins are `agent_worker`'s and move with Renovate there; the root's module and provider are listed with
the other doku-tofu-modules roots (`services/renovate/coverage.yaml`).

## Rebuild from nothing

The guest holds no state worth keeping: rebuild it rather than repair it.

1. No integration runs (the workstation's integration lock is free); remove the lead's remote host entry or switch it
   to `local`.
2. Recreate the VM through the root: the module refuses to destroy (`prevent_destroy`), so a replacement is a reviewed
   plan with the operator's approval (AGENTS.md "Safety"), never a side effect.
3. `make validation-guest-hostkeys`, then configure (check mode, then for real) with the same `.pub`. A new key pair
   is only needed if the private half may have leaked; then generate one and configure again.

## Removal

Destroying the guest is outside the standing authorization: it needs the operator's approval of that operation.
First the lead's remote host configuration goes back to `local`; then the operator approves a destroy plan (the
module's `prevent_destroy` has to be lifted in a reviewed change of the module call), NetBox's records go through
`retired` and `make netbox-prune`, the scrape target, Homepage card and patching class are removed in one change.
