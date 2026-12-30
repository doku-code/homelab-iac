---
id: GUIDE-agent-compute
title: "agent-compute-01: the headless orchestration VM, its layout, toolchain and migration from mgmt-control-01"
summary: "agent-compute-01, the headless orchestration VM on pve-compute: deployment, /srv/agents layout, toolchain inventory, access from the Mac, and the migration runbook from mgmt-control-01"
type: guide
status: draft
importance: 4
created: 2026-12-15
updated: 2026-12-29
tags: [guide, agents, orchestration, pve-compute, migration, workstation]
topics: [agent-compute, workstation-layout, toolchain, migration-runbook, remote-development]
related: [INV-infrastructure-capacity-workload-placement-and-agent-compute, GUIDE-engineering-orchestration, GUIDE-claude-rc, GUIDE-shared-building-blocks, GUIDE-adding-a-service, GUIDE-agent-worker-rules, REF-zed-remote-development-and-claude-code-remote-control, REF-claude-code-2-1-335-cleanupperioddays-and-what-bounds-a-work, ADR-008, ADR-020, ADR-021]
source_paths: [terraform/stacks/agent-compute, services/lead-session, services/claude-rc, scripts/lead-session.py, tests/lead-session.py, ansible/roles/agent_compute, ansible/playbooks/configure-agent-compute.yml, ansible/vars/agent-layout.yml, ansible/roles/agent_worker, tests/agent-compute.py]
---

# agent-compute-01: the headless orchestration VM

Work package #595. `agent-compute-01` is a headless Ubuntu Server VM on `pve-compute` that replaces the desktop VM
`mgmt-control-01` (VM 100 on `pve-management`) as the place where the lead, the workers and the merge gate run. The
operator reaches it from the Mac over SSH, with Zed's remote development and with Claude Code's Remote Control; there
is no desktop, no RDP and no GPU. Sizing and placement come from the capacity assessment
([#583](../investigations/infrastructure-capacity-workload-placement-and-agent-compute.md), sections 10 and 14).

**State of this guide (2026-12-15):** the root, role and playbook exist and pass their offline tests; nothing is
applied, nothing is moved. The VMID and address are a proposal; the layout is the operator's, confirmed on #595 on
2026-12-15, with the download caches per account instead of shared (the lead's review, below).

## What is where

| Piece | Path |
|---|---|
| OpenTofu root (headless-vm, the release on its source line) | `terraform/stacks/agent-compute` |
| Role (packages, SSH, firewall, swap, pinned tools, layout) | `ansible/roles/agent_compute` |
| Worker and gate accounts, execution budget (reused, not copied) | `ansible/roles/agent_worker` |
| Playbook | `ansible/playbooks/configure-agent-compute.yml` |
| Layout: every path and its environment variable | `ansible/vars/agent-layout.yml` |
| Offline checks | `tests/agent-compute.py` (with the root's `tofu test`: `make agent-compute-check`) |
| What Zed and Remote Control need | [reference](../reference/external/zed-remote-development-and-claude-code-remote-control.md) |

## The VM

| | Value | Source |
|---|---|---|
| Node | `pve-compute`, storage `lab-vms` | operator, #595 |
| System | Ubuntu Server 26.04 LTS cloud image, dated and checked by SHA256 (`release-20261212`) | operator; the image the root pins |
| CPU | 16 vCPU (overcommit accepted on this host) | operator |
| Memory | 8192 MiB, no ballooning; later 12288 or 16384 (a new plan) | operator; #583 section 10 |
| Disk | 96 GB thin, TRIM on; grows, never shrinks | operator; #583 section 10 |
| Swap | 4 GiB file (`/swap.img`) | #583 section 10: 8 GiB is acceptable only with it |
| Accounts | `ubuntu` (the lead, cloud-init), `claude-worker` (workers), `claude-gate` (the gate) | #595 |
| VMID, address | **300, 192.168.0.30/24: proposal** | below |

### Allocation (proposal for the lead)

Not read from NetBox (a worker has no access to it): derived from the allocation rules in Git, to confirm against
NetBox before the first plan, whose allocation check reads it.

- The management block pairs VMID 30x with 192.168.0.3x: deploy-runner 302/.32, ci-runner 303/.33, the pool's slot
  304/.34, validation-01 305/.35, Phase 308/.38. 306 and 307 are the Tailscale routers (at .251/.252), 309 is
  Vaultwarden at .31, so .36 and .37 have no free VMID beside them.
- 300/.30 is the one slot where both are free: the tfstate container CT 300 at .30 was removed before 2026-11-24
  (`services/os-patching/inventory.yaml` `stale`, `ansible/inventories/runner.yml`). The legacy root
  `terraform/stacks/pve-core-tfstate` still names both; it is held by the Make guards (`RETIRED_ROOT`) and must never
  run.
- `services/netbox/inventory.yaml` gets the range `.30` (role `agent-compute`), the config context
  `role-agent-compute` (VMIDs 300-300, `pve-compute`) and the root under `iac_roots` with `unapplied: true`.

If the lead chooses another slot, it changes in the root's two validations, its example, the NetBox range and context,
`tests/agent-compute.py` and this page, nowhere else.

## Plan, apply, configure (the lead's steps)

The operator approved creating the VM at 8 GiB; each step below is still the lead's, after review.

1. **Capacity.** #583 found that the VM does not fit on `pve-compute` until memory is freed there (section 14, step
   7). Two checks refuse a plan that overcommits it: the root's own (`memory_mib - running_memory_mib +
   host_reserve_mib <= available_mib`, reserve 3 GiB; `running_memory_mib` is 0 at creation and the running VM's size
   for a later raise, `AGENT_COMPUTE_RUNNING_MEMORY_MIB`) and the memory preflight on the saved plan
   (`scripts/ci-runner-pool-preflight.py`, as for validation-01), which counts every guest's configured memory. The
   preflight can be loosened by hand: `AGENT_COMPUTE_EXCLUDE_STOPPED` leaves out the stopped guests it names (the
   Windows VMs the operator keeps stopped); whoever sets it answers for those guests staying stopped.
2. `make agent-compute-plan AGENT_COMPUTE_ALLOCATION_REVIEWED=yes AGENT_COMPUTE_NEW_STATE=yes AGENT_COMPUTE_AVAILABLE_MIB=<MemAvailable of pve-compute, read now> [AGENT_COMPUTE_EXCLUDE_STOPPED=501,502,700,701] MGMT_INPUT_SOURCE=…`
   Record the printed values and the plan summary on the work package.
3. `make agent-compute-apply AGENT_COMPUTE_APPLY_APPROVED=yes AGENT_COMPUTE_PLAN_SHA256=<printed> MGMT_INPUT_SOURCE=…`
   The state is local (ADR-008) and moves with the checkout (runbook, step 4).
4. `make agent-compute-hostkeys` (pins the host key through `pve-compute`).
5. `make agent-compute-configure AGENT_COMPUTE_CONFIGURE_APPROVED=yes AGENT_COMPUTE_ANSIBLE_ARGS=--check`, then
   without `--check`. No secret is involved: every sign-in is the operator's (runbook, step 7).
6. `make observability-agent-compute OBSERVABILITY_AGENT_COMPUTE_APPROVED=yes` once the observability VM admits .30
   (integration items below).

### Acceptance on the empty VM (before anything moves)

- `ssh ubuntu@192.168.0.30` from the workstation and from the Mac (key only; a password is refused).
- `claude --version` as `ubuntu`, and as the worker: `sudo -u claude-worker -H bash -lc 'claude --version'`.
- A worker clone prepared and removed: a throwaway clone of a repository under `~/repos`, then
  `scripts/agent-worker.sh prepare …` and `remove …` with `AGENT_WORKER_ROOT=/srv/agents/workers` (set by the layout's
  profile script); the playbook's own proofs of the gate and the budget passed.
- Zed and Remote Control from the Mac: the operator's step, a decision work package of its own (below).

## Layout

One tree to inspect and clean (`/srv/agents`), repositories that hold nothing temporary, and the two accounts kept
apart. Every path is in `ansible/vars/agent-layout.yml`; the role creates the directories and writes their environment
variables for login shells (`/etc/profile.d/dokulab-layout.sh`) and for each account's user units
(`~/.config/environment.d/60-dokulab-layout.conf`). Tooling reads the variable, or the file, never a copy of the path.

The layout the operator confirmed on #595 (2026-12-15):

| Path | Holds | Owner, mode | Variable | Cleanup rule |
|---|---|---|---|---|
| `~/repos/<repository>`, `~/repos/<org>/<repo>` | the checkout, with its `.local/` and `.env` exactly as today (private variables, tfvars, OpenTofu state, recovery material); the lead's only | ubuntu, 0750 | — | never automatic |
| `/srv/agents/workers/<organization>/<repository>`, `/srv/agents/workers/<slug>` | worker clones (was `/srv/agent-work`): one per repository below its organization directory (#643, [launcher](engineering-orchestration.md#project-agents-launcher)); task-named clones of before at the top | the work area root:agent-work 3770; each organization directory (one per organization of `services/openproject/structure.yaml`) the lead's, group agent-work, 2750: the worker enters it and creates nothing there (the worker role) | `AGENT_WORKER_ROOT` | `make lead-cleanup … clones` (#585; task-named clones) |
| `/srv/agents/worktrees/<path under ~/repos>/<name>` | disposable working copies for review and the merge gate (was `.local/integrate`) | ubuntu, 0700 | `LEAD_WORKTREES_ROOT` | `make lead-cleanup` part 1; Git-native removal by #590's lifecycle tooling |
| `/srv/agents/scratch/<account>/claude-<uid>/<project>/<session>/` | session temporary files (was `/tmp/claude-<uid>/`); `<account>` is `CLAUDE_CODE_TMPDIR`, Claude Code adds `claude-<uid>` and the session's directories itself | parent root 0755; `<account>` the account's, 0700 | `CLAUDE_CODE_TMPDIR`, set in each account's own `~/.profile` block and `environment.d` | with the session; anything left is safe to remove when no session of that account runs |
| `/srv/agents/cache/<account>/{tofu-plugins,npm,pip}` | download caches, one set per account | parent root 0755; `<account>` and below the account's, 0700 | `TF_PLUGIN_CACHE_DIR`, `npm_config_cache`, `PIP_CACHE_DIR`, set in each account's own `~/.profile` block and `environment.d` | safe to delete at any time |
| `/srv/merge-gate`, `/srv/agent-review` | the gate's candidates and runs, the workers' review repository (unchanged) | the worker role | `MERGE_GATE_ROOT` | the gate's own |
| `~/workspace` (`artifacts/`, `quarantine/<date>/`) | what the operator wants to keep; what a cleanup was not sure about | ubuntu, 0750 | — | by hand only |

No `reviews` or `briefs` folders (the operator's decision): a worker's brief is its work package's description, review
findings are comments on the work package, and a worker is started with only the work package it has to read.

How the separation of the two accounts holds in a shared tree:

- **Scratch**: `CLAUDE_CODE_TMPDIR=/srv/agents/scratch/<account>` for each account, set like the cache variables (its own
  `~/.profile` block and `environment.d`, never the global script); Claude Code appends `/claude-<uid>/` and keeps each
  session below it. The role creates `<account>` (0700) in a parent only root can write, so neither account can create
  the other's directory first or look inside. It is per account because the shell tool also writes a file with a
  predictable name (`claude-<4 hex>-cwd`) directly into `CLAUDE_CODE_TMPDIR` [observed: Claude Code 2.1.347, #641]: in
  the shared root-owned parent every command ended with "Permission denied" and exit 1, and making the parent writable
  by both accounts would let one plant a link the other writes through. A session started before the role is applied
  keeps the old value; the earlier `claude-<uid>` directories are left in place.
- **Caches per account, not shared** (the lead's review on #595, replacing the shared caches of the confirmed table).
  Whatever one account can write in a cache the other reads runs as the reader, so no cache is shared:
  - OpenTofu links a cached provider into `.terraform/providers`, checks its hash against `.terraform.lock.hcl` when it
    links it, and launches it later: a binary the worker swapped in between would run as the lead, with the Proxmox
    credentials and the states. Terraform on the legacy roots reads the same `TF_PLUGIN_CACHE_DIR`.
  - npm: the repository has no `package-lock.json`, so what the lead installs with npm is checked against nothing
    the worker cannot also write (a planted metadata entry and its tarball pass npm's integrity check), and install
    scripts run as the lead. Claude Code and Codex come through mise: its registry lists `claude` with the backends
    `aqua:anthropics/claude-code` and `http:claude`, and `codex` with `aqua:openai/codex` first and
    `npm:@openai/codex` second (mise.jdx.dev/registry, read 2026-12-15), so Codex can reach npm; with per-account caches
    that path stays the lead's own.
  - pip: `requirements-controller.txt` and `requirements-agents.txt` carry no hashes, so a wheel the worker planted
    would be installed into the lead's `.venv`, which runs Ansible with the lead's credentials.

  Each account's caches are `/srv/agents/cache/<account>/`, 0700, below a parent only root can write. The variables
  are set per account in the account's own files (a managed block in `~/.profile`, and `environment.d`), never in the
  global profile script, so no account is ever pointed at another's cache. `tests/agent-compute.py` evaluates the
  permissions (`test_permission_model`): no directory the lead reads from, nor any directory above it, is writable by
  the worker or the gate.

Rules carried over from the [workstation layout](engineering-orchestration.md#workstation-layout): `$HOME` is not a
workspace; nothing is removed with `rm -rf` over a pattern; finished clones and worktrees go with their own commands;
the application directories (`~/.claude`, `~/.claude.json`, `~/.codex`, `~/.config`, `~/.ssh`, `~/.gnupg`, `~/.kube`,
`~/.phase`) are left to their applications. The checkout's path on the new VM is `/home/ubuntu/repos/homelab-iac`:
the worker profile's deny rules (`.claude/worker-settings.json`) and the operator's auto-mode rules name it. Claude
Code files the lead's sessions by path, and the existing ones sit under an older path (runbook, "Session history").

### Paths and tooling the scripts assume (scope item 5, with #590)

| Where | What it assumed | Now |
|---|---|---|
| `scripts/agent-worker.sh` (ROOT), `scripts/lead-cleanup.sh` (workers, clones), `scripts/openproject_dispatch.py` (area) | `/srv/agent-work` | already `${AGENT_WORKER_ROOT:-/srv/agent-work}`; the layout sets the variable |
| `scripts/lead-integrate.sh`, `scripts/lead-cleanup.sh` | `$repo/.local/integrate` | `integrate_root`, from one derivation (`lw_integrate_root` in `scripts/lead-worktrees.sh`, #831; both scripts call it, `prepare` included) of `LEAD_WORKTREES_ROOT` (`<root>/<path under ~/repos>`, so two repositories of the same name differ; a checkout outside `~/repos` is refused while the variable is set), else `.local/integrate` (#595); `lead-integrate.sh` records the variable's name in the gate stamp's overrides |
| `scripts/lead-integrate.sh`, `scripts/lead-cleanup.sh` | `/srv/merge-gate` | already `${MERGE_GATE_ROOT:-/srv/merge-gate}`; unchanged path |
| `scripts/merge-gate-steps.py` (`inaccessible`) | `/srv/agent-work`, `/srv/agent-review` | `/srv/agents` added: the gate's steps unit cannot reach the agents tree |
| `ansible/roles/alloy_agent` (`alloy_agent_workstation_mount_points_exclude`) | `/srv/agent-work` | `/srv/agents` added; the workstation filtering applies to the group `agent_compute` too |
| the session scratchpad | `/tmp/claude-<uid>/` | `CLAUDE_CODE_TMPDIR=/srv/agents/scratch/<account>` |
| `scripts/agent-worker.sh start <slug> <brief-file>` | a brief file (in practice under `.local/reviews/` or the scratchpad) | **open, for #590**: `start` should accept a work package number in place of a brief file and start the worker with only that work package to read (the operator's layout decision); not changed by #595 |
| `.local/reviews` (CLAUDE.md, the orchestration guide) | review briefs and findings in the checkout | **open, for #590 and the lead**: retired by the same decision (findings are work-package comments); the convention text changes with the cutover to the new VM |
| `.local/merge-gate/` (stamps, lock, `gate-hosts.conf`) | the checkout's `.local/` | unchanged: they stay with the checkout |
| `.claude/worker-settings.json` | `/home/ubuntu/repos/homelab-iac/.local/**` denied to workers | same path on the new VM: unchanged |

## Access from the Mac

- **SSH**: key only (`keys/doku-lab-admin.pub` is the operator's, `keys/mgmt-control-01.pub` the planning
  workstation's), from the LAN and the tailnet only (ufw). Docker's published ports go around ufw, so the daemon publishes them on
  127.0.0.1 by default (`/etc/docker/daemon.json`); a command that names another address (`-p 0.0.0.0:…`) is still
  open to the LAN. An entry in the Mac's
  `~/.ssh/config` with `HostName 192.168.0.30` and `User ubuntu` gives Zed and the terminal one name.
- **Zed**: open a repository (`~/repos/homelab-iac`), never the home directory (Zed "does not currently handle opening
  very large directories"; the checkout's `.local/` is large). The server downloads `zed-remote-server` from zed.dev into
  `~/.zed_server`, or the Mac uploads it with `"upload_binary_over_ssh": true`. Language servers run on the VM with
  its Node and Python (the mise shims are on the PATH of non-interactive SSH sessions).
- **Claude Code Remote Control**: sign in once per account with the operator's claude.ai account (`claude auth login`,
  over SSH). Run `claude remote-control` (or `claude --rc`) inside `tmux` so the session outlives the SSH connection;
  trust the repository's directory once interactively. Outbound HTTPS only. Nothing may set `ANTHROPIC_API_KEY`,
  `ANTHROPIC_BASE_URL`, `CLAUDE_CODE_OAUTH_TOKEN` or `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC` in either account's
  environment or settings, or Remote Control is off ([reference](../reference/external/zed-remote-development-and-claude-code-remote-control.md)).

### The orchestrator's session after a reboot (#642)

The lead runs as `claude remote-control` in the tmux session `lead`, in `~/repos/homelab-iac`. A user unit of the lead's
account (`services/lead-session/lead-session.service`, started by `scripts/lead-session.py`; linger is on) brings it
back by itself after a reboot, from a login shell (`bash -lc`): `/etc/profile.d` puts the shared tools (`phase`,
`terraform`, `kubectl`) on its PATH and `~/.profile` sets `CLAUDE_CODE_TMPDIR` (#641), which a user unit has only from
`~/.config/environment.d` unless it starts a login shell. A session started by hand before the shared tool directory
existed lacks that PATH until it is restarted.

- **Install** (reads and writes only the lead's own unit directory; installed, not enabled, not started):
  `make lead-session-install LEAD_SESSION_APPROVED=yes`. Read-only status: `make lead-session-status`.
- **Start now** (the operator's step): `systemctl --user start lead-session.service`; the log is
  `journalctl --user -u lead-session`. **At boot**: `systemctl --user enable lead-session.service`; **off**:
  `systemctl --user disable lead-session.service`. Removing the unit is deleting the file under
  `~/.config/systemd/user/` and a `systemctl --user daemon-reload`.
- **Never a second lead.** The start does nothing, and prints why, when a session of the lead's account is in the checkout
  (background or interactive, busy or idle: the dispatcher's own definition, `openproject_dispatch.Sessions.lead()` and
  `same_dir()`, [one lead at a time](engineering-orchestration.md#session-recovery)), when the sessions cannot be read,
  or when the tmux session `lead` exists without a listed session (look at it before starting another).
- **What it starts.** `claude remote-control --continue` (reattach to the session recorded for the directory: refused
  after about four hours); when that ends with an error, a new server with `--spawn same-dir --capacity 1 --name
  "Homelab - Orchestrator"`. `--continue` cannot be combined with `--spawn` or `--capacity`, and the saved spawn mode of
  the checkout is `worktree` today, so the fresh start states same-dir itself.
- **Limits.** Sign-in is the account's own claude.ai login; a server stopped for more than about four hours starts a new
  conversation. The unit's `KillMode=process` is what lets the tmux server outlive the starter; that, and `bash -lc`
  finding the shared tools, are checked on the VM after the merge, not offline (`tests/lead-session.py`). A reboot test
  is the operator's decision.
- **Successor (#697, not switched).** A template user unit supervised by systemd itself (`claude-rc@<project>`: restart
  with backoff, failure alert, no tmux) is in the repository, with its validation runbook and the transition and
  rollback steps for the operator's review: [Remote Control under systemd](claude-rc.md). The two never run at once
  for one directory: this unit's start does nothing while an instance for the checkout is active.

## Toolchain inventory

Measured on mgmt-control-01 on 2026-12-15 from the worker account (read-only version commands; the lead's home is
closed to it, and some commands were refused to the worker's session). "Not measured" is for the lead to fill in on
mgmt-control-01 (`make agent-compute-configure` prints the new VM's versions at the end for the comparison).

| Tool | mgmt-control-01 (measured) | Channel on agent-compute-01 |
|---|---|---|
| OS, kernel | Ubuntu 26.04.1 LTS, 7.0.0-48-generic | Ubuntu Server 26.04 cloud image |
| OpenTofu | v1.13.9 (`/usr/local/bin/tofu`) | release zip, 1.13.9, checked against the SHA256 pinned in Git (the merge gate's, `agent_worker`) |
| Terraform (legacy roots only) | v1.16.1 (mise) | shared mise, 1.16.1 |
| Python (mise) | 3.13.18 | shared mise, 3.13.18 |
| Python (system) | 3.14.4 | apt |
| Node, npm | v26.14.0, 11.21.3 (mise `lts`) | shared mise, 26.15.0 |
| uv | 0.13.12 | shared mise, 0.13.15 |
| Git, Git LFS | 2.53.0, 3.7.1 | apt |
| GNU Make, jq | 4.4.1, 1.8.1 | apt |
| Ansible (repository `.venv`) | core 2.21.7 | `make setup-controller` (the repository's pins) |
| harness CLI (`.venv`) | 0.1.0 | `pip install -r requirements-agents.txt` |
| Claude Code (worker) | 2.1.335 on 2026-12-13 ([reference](../reference/external/claude-code-2-1-335-cleanupperioddays-and-what-bounds-a-work.md)); not measured today | mise `latest`, each account's own (2.1.347 on 2026-12-20) |
| Claude Code (lead), Codex | not measured | mise `latest`, the lead's own |
| kubectl, helm | not measured (refused to the worker session); declared 1.35.8 and `latest` | shared mise, 1.35.8 and 4.3.3 |
| Phase CLI, Infisical CLI | not measured; declared 2.3.3 and `latest` | shared mise, 2.3.3 and 0.45.21 |
| SOPS, age | not measured; SOPS pinned 3.13.3 | SOPS release binary, checked against the SHA256 pinned in Git; age from apt |
| Go | not measured; declared `latest` | shared mise, 1.27.5 |
| Docker, Compose v2, docker-compose (gate) | not measured | apt `docker.io`, `docker-compose-v2`; the gate's pinned 2.39.4 (worker role) |
| gh, lazygit, shellcheck, yamllint, ripgrep, fd, fzf, bat, btop, htop, tmux, direnv, tree | not measured | apt |
| php-cli (tests/suricata-pfsense.py; the merge gate's local run requires it, #789) | not measured | apt |
| The gate's tools (gitleaks 8.30.1, Terraform, OpenTofu, kubectl, Python 3.14.0) | pinned by checksum in `agent_worker` | same role |
| mise | not measured | apt repository, key pinned by SHA256 |

Only Claude Code and Codex float (`latest`, each account's own copy, which updates itself). The shared tools are
pinned to the releases measured on 2026-12-20, where `admin_workstation_mise_tools` still says `latest`, `lts` or `3.13`;
`tests/agent-compute.py` holds the two catalogs together.

### Installation scopes

Every tool has one scope, chosen by who uses it and what it stores. Until 2026-12-20 the runtimes and CLIs were
installed twice, once in each account's own mise directory, and the Phase CLI only in the lead's: `phase` as
`claude-worker` answered `command not found`.

| Scope | What | Where | Who can change it |
|---|---|---|---|
| System | Ubuntu packages (Git, Docker, jq, tmux, age, gh, mise itself) | apt | root |
| System | OpenTofu, SOPS | `/usr/local/bin`, release binaries checked against a SHA256 in Git | root |
| System | Node, Python, Go, uv, Terraform, kubectl, Helm, Infisical CLI, Phase CLI | `/usr/local/share/mise` (`mise install --system`), versions in `/etc/mise/config.toml` | root |
| System | The browser server and its Chromium ([Browser](#browser)) | `/opt/playwright-mcp`, `/opt/playwright-browsers`, `/usr/local/bin/dokulab-playwright-mcp` | root |
| System | The merge gate's tools | `/opt/merge-gate-tools` (the `agent_worker` role) | root |
| User | Claude Code (lead and worker), Codex (lead) | `~/.local/share/mise` of that account | that account |
| User | Every sign-in, session, credential, key, cache and personal configuration | that account's home, `/srv/agents/cache/<account>` | that account |
| Project | Ansible, the harness CLI, Python packages, providers, lock files | the checkout (`.venv`, `.terraform`, lock files) | whoever owns the checkout |

- Claude Code and Codex stay per account on purpose: each updates itself in place and keeps its sign-in beside it, which
  is the installation model their vendors support. Nothing else is installed per account.
- Login shells of accounts with uid 1000 and above get `/usr/local/share/mise/shims` on `PATH` from
  `/etc/profile.d/dokulab-tools.sh`, after the account's own shims. Root and service accounts (the gate) do not: the
  gate's units set their own `PATH`. Everything the orchestration starts as the worker is a login shell
  (`scripts/agent-worker.sh`: `bash -lc` in a scope of `dokulab-workers.slice`), and the user timers take the lead's
  `PATH` when their `make …-install` target writes the unit. A plain `ssh host command` or `sudo -u account command`
  without a login shell sees only apt and `/usr/local/bin`: write `bash -lc '…'`.
- The worker's home is 0700 and the lead's 0750 without the worker in its group: neither reads the other's, and no
  shared executable resolves into a home (`mise which phase` as the worker:
  `/usr/local/share/mise/installs/github-phasehq-cli/2.3.3/phase`).
- A repository's `.venv` built before 2026-12-20 pointed at the lead's own Python; when that copy went, the link was
  repointed (`ln -sfn /usr/local/share/mise/installs/python/3.13/bin/python3 .venv/bin/python3`). A new `.venv` needs
  nothing.

### Phase

The Phase CLI is an executable for every account; being able to run it gives nothing. Who is signed in:

| Identity | Phase access | How |
|---|---|---|
| The operator | The Phase console, from the Mac's browser | their own account |
| The lead (`ubuntu`) | The CLI, signed in | today the operator's own account, signed in with `phase auth --mode token` on 2026-12-20 (a headless host has no browser for the web sign-in; the CLI keeps the sign-in in `~/.phase`, 0700) |
| Workers (`claude-worker`) | None | never signed in, no `~/.phase`. A worker holds one credential, the shared OpenProject worker account's ([worker rules](agent-worker-rules.md)). What a job needs from the store, the lead reads with `scripts/secrets.py run <path> -- …` and applies itself |
| The merge gate (`claude-gate`) | None | no credential at all |

The lead signed in as the operator's own account reaches everything the operator does. The narrower arrangement is a
Phase service account for the lead, limited to the application the repository's paths live in, with the operator's
personal sign-in removed from this host afterwards. Creating that identity is the operator's decision (a decision work
package); nothing is changed or revoked until then.

Left out on purpose: the desktop, RDP, Flatpak applications (Zed, Obsidian, Sublime Merge: Zed now runs on the Mac),
the GPU's media drivers, snaps.

## Browser

Agents open web pages themselves: internal applications, Grafana dashboards, a page they just changed. The Playwright
MCP server gives a Claude Code session navigation, clicks and typing, the accessibility tree, screenshots, downloads,
uploads, the JavaScript console, the network requests and viewport sizes, in a Chromium on this host. No desktop,
nothing on the Mac, nobody's own browser profile.

- **Pinned.** `@playwright/mcp` 0.0.88 by `ansible/roles/agent_compute/files/playwright-mcp/package-lock.json` (three
  packages, each with its integrity hash; `npm ci --ignore-scripts`), which names its Chromium build (160.0.8195.19; fetched by that
  release from its download host over TLS, no hash of it in Git).
  Root-owned in `/opt/playwright-mcp` and `/opt/playwright-browsers`; run by Node at its full shared path. Headed mode
  and a person's sign-in add Ubuntu's `xvfb`, `xauth` and `x11vnc` (#1066).
- **One command, `dokulab-browser`** (#1066; `ansible/roles/agent_compute/files/dokulab-browser.py`, standard library
  only, configuration `/etc/dokulab/browser.json`). Each account runs it as itself: no sudo rule, no helper, no right
  added. The registered server is unchanged: each account's Claude Code user configuration names
  `/usr/local/bin/dokulab-playwright-mcp` as the server `playwright` (`claude mcp add --scope user`, by the role), and
  that command is now `dokulab-browser mcp`. The same file as `/usr/local/bin/dokulab-browser-chromium` is the launcher
  Playwright starts in place of Chromium (its `executablePath`): it takes the account's slot and, for a profile, the
  profile's lock, then becomes that Chromium, so both are held exactly as long as the browser runs, not as long as the
  session's server (which every session starts).
- **It guides, it does not confine.** An agent with a shell can start Chromium some other way, read files of its own
  account, or skip the wrapper; dokulab-browser makes the right way the easy one and keeps the browsers it starts
  within their limits. Every session of one account can read that account's profiles: **the worker's sessions all run
  as `claude-worker` and are not isolated from each other**, and the lead's and Trame's sessions, both as `ubuntu`, can
  technically read each other's profiles too.
- **On demand, one per session.** A session starts its own server over stdin and stdout; the server starts its own
  Chromium at the first browser call and closes it after 10 minutes without one. Without a profile it is kept in memory
  (`isolated`): sessions share no cookie or sign-in, and nothing is left on disk. Screenshots and downloads without a
  path go to `/srv/agents/scratch/<account>/claude-<uid>/playwright-mcp`, never into a checkout.
- **Sandbox on, and what that costs.** Ubuntu refuses unprivileged user namespaces to programs without an AppArmor
  profile, which is what makes people pass `--no-sandbox`. The role installs the profile `dokulab-playwright-chromium`,
  which allows this Chromium its user namespaces, as Ubuntu's own profile does for Google Chrome. Accepted with it: an
  account that can start that binary can make it load code of its own, and that code can then create user namespaces
  as well, which the restriction otherwise denies to a worker. The alternatives were no sandbox around pages an agent
  opens, or no browser for workers. Every mode keeps it (`chromiumSandbox`; headed and profile modes too).
- **No listener.** The server speaks MCP on its standard streams and drives Chromium over a pipe: no debugging port,
  nothing for ufw to refuse. The only port of the whole feature is a sign-in's VNC, on 127.0.0.1, below.

### An agent's commands

| Need | Command |
|---|---|
| A page, a test, anything not trusted (the default) | the `playwright` server, as before: nothing to do |
| A project's persistent profile, once (in a worker: test accounts only, below) | `dokulab-browser profile create <project> --origin https://app.example --origin https://auth.example` |
| Use it in a session | `claude mcp add --scope local playwright-<project> -- /usr/local/bin/dokulab-browser mcp --profile <project>` (in the checkout; the session then has both servers) |
| A headed browser (a page that behaves differently headless) | `claude mcp add --scope local playwright-headed -- /usr/local/bin/dokulab-browser mcp --headed` (`--profile` combines) |
| Free a slot or the profile for another session | `browser_close` (the MCP tool), or end the session |
| What runs, which profile is open | `dokulab-browser status` (it only looks: it never takes a lock) |
| Clear what a killed run left (run folders, an interrupted `profile create`) | `dokulab-browser clean` (each start does it for its own profile anyway) |
| A profile no longer needed | `dokulab-browser profile remove <project>` |

- **A profile** is the account's own: `~/.local/state/dokulab-browser/profiles/<project>`, 0700, files 0600, not
  shared with another account, and readable by every session of its account (above). **Which sign-in goes where:** a
  person's or a service's sign-in lives only in the lead's account (`ubuntu`, `agent_compute_browser_signin_accounts`,
  read from `/etc/dokulab/browser.json` only: a configuration named by `DOKULAB_BROWSER_CONFIG` never widens it);
  a worker's profile holds test accounts of applications under development, typed by the agent, nothing else. The
  profile keeps cookies and storage across sessions, session cookies included (Chromium's "continue where you left
  off", set when the profile is created: most sign-ins use session cookies, which Chromium otherwise drops at every
  close). One browser opens it at a time: Chromium holds its `flock` (through the launcher), which the kernel releases
  when Chromium ends, however it ends. A Chromium can outlive its run, though: hung and deaf to SIGTERM when its agent
  and wrapper were killed, it keeps the lock and a slot. The launcher writes into each lock it takes who holds it
  (Chromium's pid and start time) and for which run (that run's pid and start time); the next start, `clean`,
  `profile remove` and `signin` end a holder whose record matches it and whose run no longer runs, by pid and start
  time together, never by pid alone: SIGTERM (its cookies written), SIGKILL after 5 seconds; `status` names one (`its
  run ended`). Before the server starts on a profile that nobody holds, the run removes Chromium's stale singleton files
  (which Playwright's server reads before it launches); a leftover browser that still names the profile is ended by the
  launcher, which holds the lock then. A second session asking for the same
  profile gets an error of that one call (Playwright's server says "Browser is already in use for …"; the launcher's
  lock holds when Chromium is started some other way): `browser_close` in the other session frees it. A `profile
  create` is built beside its name and renamed into place, so a crash leaves no half-made profile under the name.
- **Its origins.** A profile's browser asks only for the origins given when it was created (Playwright's
  `allowedOrigins`): a sign-in's redirect to Authentik needs Authentik's origin in that list, a page's CDN needs its
  own. Upstream says plainly that this list **is not a security boundary** and does not affect redirects; it keeps an agent from pointing a signed-in profile at the wrong
  application by mistake. The rule stands beside it: **untrusted pages, tests of an application under development and
  anything from the internet get the ephemeral browser, never a signed-in profile.**
- **Credentials** never pass through dokulab-browser: a person signs in (below), or an agent types what the existing
  store gives it, as in any other task. Nothing writes a password into a profile's files.

### A person signs in, or looks

When a profile of the lead's account needs a sign-in (or a second factor), the session asks for it on its work
package (a decision work package for the operator: a manual step, [project agent contract](agent-worker-rules.md)),
and the operator, at the lead's terminal:

1. `dokulab-browser signin <project> [--minutes 15]` as `ubuntu`, the profile's account; any other account is refused
   by the configuration (a worker's profile gets no person's sign-in, above). Its browser runs in a user scope of its
   own (`dokulabbrowsers.slice`), as every browser of an account with a user manager. It starts a headed Chromium with
   that profile on a private X display (Xvfb, an X cookie of its own given to `xauth` on its standard input, never on a
   command line that other accounts could read in `/proc`; no TCP), `x11vnc` on a free port of 5990 to 5999 on
   **127.0.0.1 only**, with a one-time password, and prints:
2. the `ssh -N -L 5901:127.0.0.1:<port> ubuntu@agent-compute-01` to run on the Mac (key-only SSH, already allowed), and
   the password for `vnc://127.0.0.1:5901` in any VNC viewer;
3. the person signs in and closes the viewer. The sign-in stays in the profile; the browser, Xvfb and x11vnc end. The
   whole run also ends by itself after the minutes given (at most 60), or when nobody connected within them.

Accepted: VNC's own password scheme reads 8 characters (DES): weak by itself. Here it guards a port only this host's
accounts can reach, behind the operator's SSH, for one connection and a few minutes, and x11vnc removes the password
file when it starts. No DNS name, route or firewall rule exists for it; noVNC behind Authentik on the edge proxy stays
the later option if a browser tab is preferred over a viewer (a new routed name, through the service integration
contract).

### Life cycle and limits

- **Ends with its agent.** The run watches its parent, the agent (a parent-death signal, and its parent's pid every
  two seconds), is its descendants' subreaper, and its children die with it: when the agent ends, or the server ends,
  however either ends, the run stops every process it started, Chromium's and Xvfb's included, in about 18.5 seconds
  at most (a hung server is killed after 10; Chromium gets 5 to close and write its cookies, then is killed; a headed
  browser's Xvfb only after that, so the browser keeps its display while it closes, 3 more at most). Further signals during that
  clean-up are ignored, so a second one does not cut it short. Killed itself (SIGKILL), its children die with it and
  Chromium gets SIGTERM from its server's end; one that ignores it is ended by the account's next start (above). A
  killed run's folder is removed by the account's next start.
- **How many.** One browser per profile, three per account at once (`agent_compute_browser_per_account`). The slots
  belong to the browsers, not to the sessions' servers: a session that never opened a page holds none, and one whose
  browser closed (after `browser_close` or its 10 idle minutes) holds none either. A fourth browser is refused as an
  error of that call (`… has 3 browsers running already … close one (browser_close) or wait …`). Chromium's own limit
  on its renderer processes was tried and is not used: with `--renderer-process-limit=2` six pages still had seven
  renderers (2026-12-29).
- **The kernel ends a browser, not the agent** (#1066; the lead's design, comments 3995 and 4126). Every process of a
  browser has `oom_score_adj` 800, an account may raise its own; Chromium lowers some of its own (the browser and its
  zygotes to 0, renderers 300), so the run raises them again every two seconds (measured: every one of a browser's
  processes, sandboxed renderers included, can be raised by its account).
  - **The worker's scope must go on after such a kill.** Every worker session runs in one scope of
    `dokulab-workers.slice`: the first `claude --bg` leaves the sessions' supervisor in its scope, and every later
    session joins it. `scripts/agent-worker.sh` creates its scopes with `OOMPolicy=continue` (no `MemoryMax`: one cap
    for every session at once), which reaches that scope when the supervisor starts again; the default, stop, ended a
    whole session on 2026-12-29 (#1065; [orchestration guide](engineering-orchestration.md)). **Until the supervisor's
    scope says continue, a worker starts no browser:** the launcher reads its own unit's `OOMPolicy` (`systemctl show`)
    and refuses, with what it read, unless the answer is `continue`: `stop`, `kill`, no answer, a failed or hung
    `systemctl` (10 seconds) and a process in no unit all refuse. The lead restarts the supervisor when no worker is
    active.
  - **A watch, not a wall.** For the accounts without a user manager (the worker), the run adds up each browser's
    memory of its own (resident and not shared, `/proc/<pid>/statm`, plus what is swapped out, `VmSwap`) every two
    seconds and ends a browser above
    `agent_compute_browser_watch_mib` (1280 MiB) in order (SIGTERM, SIGKILL after 5 seconds); the next browser call
    says why (`the browser was ended at … MiB … open fewer or lighter pages`), the one after starts a new browser. A
    fast jump can pass it between two looks; the kernel's choice (score 800) then applies, and the scope goes on.
  - **The lead's account** (a user manager) runs each browser in a user scope of `dokulabbrowsers.slice`
    (`/etc/systemd/user/`, `systemd-run --user`, no privilege): 1.5 GiB at most for one browser (`OOMPolicy=stop`: a
    kill ends that scope only), 2.5 GiB for all of the account's, a CPU weight of 20. The watch applies there too, at
    1280 MiB, below the scope's wall, so the run ends a heavy browser with its message before the kernel would.
  - **No group of its own for a worker's browser:** that needs a delegated scope or a root-owned unit, a new ability
    the operator keeps (comment 4126). The scope probe of the proof shows where a session's browsers run.
- **Resources.** The VM has 16 vCPU and 8 GiB with 4 GiB of swap. A worker's browser lives in that worker's scope of
  `dokulab-workers.slice` (8 CPUs, reclaimed above 4 GiB). Measured on 2026-12-20: four sessions with one small page
  each, about 560 MiB resident per session by the per-process sum (shared pages counted more than once). A Grafana
  dashboard is several times heavier than that page: **the lead gives browser work to at most two workers at a time**
  while the VM has 8 GiB; four workers remain the limit for everything else.
- **Monitoring.** A kernel OOM kill on the host fires `HostOomKill` (`node_vmstat_oom_kill`, every host; `journalctl -k
  -g oom` names the process), and the memory of `dokulab.slice` and `user.slice` is already collected
  (`penpot_session_host_slice_memory_bytes`, the Penpot sessions' reader); no reader of its own was added.
- **Proof.** `python3 scripts/agent-browser-check.py --sessions 4`, as the account under test (the worker: inside a
  scope of its slice). It first probes the session's group (its unit's `OOMPolicy`, `MemoryHigh`, `MemoryMax`,
  `Delegate`; each browser's group beside it, the same group reported as a fact); a worker's passes only on
  `continue`, and while it says stop it checks the refusal and runs nothing else. Then the server, the tools, the
  sandbox seen from outside (a renderer in its own PID namespace under a seccomp filter), a page, a click, a download,
  an upload, a screenshot, the console error, the network request, that a second session sees no cookie of the first,
  every browser process at score 800 or more, that nothing listens and that no process is left; the slots (with four
  servers open, the fourth browser refused in words, allowed after a `browser_close`); the watch (a page bounded at
  768 MiB, watch at 256 MiB in a copy of the configuration: ended, the next call told why, the one after working); a
  profile (persistence across a restart, another origin blocked, a second browser refused, free after a SIGKILL);
  headed mode; a sign-in (VNC on loopback with a password, its browser in its own user scope), or its refusal in an
  account not listed. `--oom` runs only that: a page growing without bound inside the caller's own group, which must
  have a small memory limit of its own (refused otherwise; the command is in the script), and checks that the kernel
  ended a process of the browser there while the group's unit stays active. Observed on 2026-12-20: 22 of 22 as the
  lead (two sessions), 38 of 38 as the worker (four sessions). On 2026-12-29, as the worker against #1066's branch
  before the role was applied: in its real scope (`OOMPolicy=stop`), the probe failed and the browser was refused with
  that reason, as designed; with a stand-in `systemctl` saying continue (so the rest could run there), every other
  check passed, headed mode and the sign-in against Ubuntu's own Xvfb and x11vnc unpacked into the session's scratch
  folder; `--oom` refused (no group of its own with a small limit). The offline part is `tests/agent-browser.py`
  (`make agent-compute-check`; its real-browser part is skipped where Playwright is missing, as in CI, and in the merge
  gate, which denies loopback).
- **Rollback.** `agent_compute_browser_scoped: false` and `make agent-compute-configure`: the registered command runs
  the server straight again, as before #1066 (no profile, no headed mode, no raised scores); `dokulab-browser` stays
  installed and unused, profiles stay in each account's `~/.local/state/dokulab-browser` until removed. The worker
  scope's `OOMPolicy=continue` goes back with a revert of that change in `scripts/agent-worker.sh`.
- **When it takes effect.** The role writes the registered command last, after the wrapper, its launcher and its
  configuration. A session's server runs the command it started with: sessions already open keep the old one (before
  #1066: no profile, no slots, no raised scores; after a rollback: dokulab-browser) until they start again.
- **What it does not do.** No identity for agents behind Authentik exists (a read-only Grafana identity is #427): a
  person signs a profile in instead, as above.

- **Penpot design sessions.** A second use of the same Playwright and Chromium, by path, nothing installed again: a
  supervised headless browser per registered project, as that project's own account, started by a socket unit and
  stopped when idle, in the top-level `penpotsessions.slice` ([Penpot agent sessions](penpot-agent-sessions.md), #696). An update
  of the browser's pin (Node or Playwright) moves `ansible/roles/penpot_session/defaults/main.yml` with it
  (`tests/penpot-session.py` compares them).

## Integration items

| Integration | State |
|---|---|
| NetBox | range, role, config context and `iac_roots` entry in `services/netbox/inventory.yaml`; `doku-netbox.yaml` regenerated. The `unapplied` mark was removed after the first apply (2026-12-16, #634). |
| Monitoring | Alloy with the workstation's filtering (journal allow-list, no command lines; `alloy_agent_workstation` now true for `agent_compute`), a play for the group and `make observability-agent-compute`. Needs .30 among the observability VM's clients first (next row). |
| Allow-lists that name the workstation's .39 | .30 beside .39 for the coexistence (#634; applied by the lead with each role's configure target): `observability_clients`, `phase_clients`, `vaultwarden_clients`, `authentik_clients_allowed`, `media_workstations` and `validation_guest_lead_addresses` (both lists now, one host each), and their tests (observability, phase-vm, vaultwarden, authentik, media, validation-guest). Remove .39 with the retirement. |
| Backup | row in the [coverage matrix](../architecture/backup-and-recovery.md#coverage-matrix). The job's line is in `pbs-recovery-daily` since the VM exists (#634; a job that names a missing guest fails every night): `- {vmid: 300, name: agent-compute-01, node: pve-compute, kind: qemu, gib: 96, why: "orchestration VM: repositories with their .local/ and the local OpenTofu states, both accounts' Claude Code history (#595)"}`, then the PBS plan and apply of its guide. |
| Renovate | the root in the three module-consumer rules of `renovate.json` and in the module's row of `services/renovate/coverage.yaml`. |
| OS patching | class `orchestration-vm` (unattended-upgrades, Ubuntu's default; no automatic reboot). |
| Homepage | none: `agent-compute-service` is in `NO_CARD` (an engineering mechanism; a card only with the operator's approval). The workstation's RDP card goes with mgmt-control-01's retirement. |
| DNS | **open, a decision**: no host of the program has an SSH-only name today (mgmt-control-01 neither); `ansible/vars/dns.yml` holds web names with access probes only. Recommended: the Mac's `~/.ssh/config` alias now; a host-name convention (for example `<host>.home.arpa` without an access probe) is a separate change if the operator wants names. |
| CI | `make agent-compute-check` in `validate.yml`. |

## User timers

Four user timers of the lead's account run on the orchestration host. Their units are rendered by the
`make …-install` targets from the checkout (`~/repos/homelab-iac`): `WorkingDirectory` is the checkout, and `PATH` is
the directory of each tool the unit calls, as the lead's login shell finds it, followed by
`/usr/local/bin:/usr/bin:/bin`. On agent-compute-01 that gives:
- `phase`: `/usr/local/share/mise/shims` (system scope);
- `tofu`: `/usr/local/bin`;
- `claude`: `~/.local/share/mise/shims` (the lead's user scope).

`tests/user-timers.py` renders all four that way. The four timers:

| Timer | When | Reads | Writes on this host | Writes elsewhere | Needs on this host |
|---|---|---|---|---|---|
| `ci-collector` | every 5 min | the Forgejo Actions API (GET; anonymous for a public repository); the merge gate's reports in `.local/merge-gate` | `.local/ci-collector/` (state, report, lock) | VictoriaMetrics: the `homelab_ci_*` series (dashboard CI; `CiCollectorNotRunning`, `CiRepositoryUnreadable`) | `.venv`; `.local/ci-collector.env` is **optional** (below) |
| `netbox-autosync` | every 15 min | the Proxmox API (GET), the hosts' hardware and switch port (root SSH, read-only), the OpenTofu states in the checkout, the secret store (`/pve-management`, `/netbox`) | `.local/netbox/` (snapshots, hardware facts) | **NetBox** (creates and updates, never deletes, never overwrites what a person entered); VictoriaMetrics: the topology model and `homelab_job_last_success_timestamp_seconds{job="netbox-autosync",instance="<host>"}` | `phase` and `tofu` on `PATH` at install; the Phase session; the root SSH key |
| `os-patching-report` | daily 09:00 (+15 min) | every host of the inventories (Ansible, read-only), the secret store (`/netbox`, the read-only token) | `.local/os-patching/` (the report) | VictoriaMetrics: `homelab_os_patch_*` (`OsPatchReportStale`) | `phase` on `PATH` at install; the Phase session; SSH to the hosts |
| `openproject-dispatch` | every 3 min | OpenProject (the lead's token, `/openproject-lead`), `claude agents` | `.local/openproject/dispatch-state.json` | with `apply: true` in `services/openproject/agents.yaml` (the value today): **starts or resumes worker sessions** as `claude-worker` and **wakes the lead's session**; otherwise it only plans and prints | `phase` and `claude` on `PATH` at install |

- **The host name in the NetBox metric** is the host's own name, systemd's `%H` in the unit (as installed live on
  2026-12-22, runbook item 11). No alert rule or
  dashboard selects on it: `AutomationJobStale` takes the maximum by job, and `AutomationJobUnobserved` selects on the
  job only. The series therefore continues across a move. While the old host's last success is younger than the new
  host's, the maximum hides a failing new timer for at most the old value's age.
- **One host at a time.** Every timer writes something shared: NetBox, the metrics, worker and lead sessions (the dispatcher only reads OpenProject).
  Stop and disable the four on mgmt-control-01 before they are enabled here (runbook step 1).
- **`ci-collector` without `.local/ci-collector.env`.** The file does not exist on agent-compute-01 (seen
  2026-12-20); `EnvironmentFile=-` makes it optional. It holds only `CI_COLLECTOR_TOKEN`, which the collector needs
  for a **private** repository. Every repository in `services/forgejo/ci-collector/repositories.yaml` is public today,
  so nothing is missing without it. A private one added later would read as unreadable
  (`homelab_ci_collector_repository_ok` 0, `CiRepositoryUnreadable`) until the operator writes the file (mode 0600;
  `make ci-collector-install` refuses another mode).
- **`ci-collector`'s state** (`.local/ci-collector/state.json`) moves with the checkout (runbook item 1). Without it,
  the first passes re-read every repository's runs from the start, 35 per repository per pass, and push samples that
  were already pushed from mgmt-control-01. Whether VictoriaMetrics keeps such duplicates is not verified.
- **`openproject-dispatch` stays off** until the launcher's checks are tested (the operator, 2026-12-20). With
  `apply: true` it starts sessions as soon as it is enabled. Its install target enables and starts the timer, so it is
  not run until then.
- **State.** On 2026-12-22 the lead installed and ran ci-collector, netbox-autosync and os-patching-report on
  agent-compute-01 (runbook item 11); the dispatch stays off. The install targets install **and** start the timer
  (`systemctl --user enable --now`), each behind its own approval variable: after a change to a unit, the target is
  run again to render it.

## Migration runbook

Directives AH and AK apply: no session history, state or recovery material may be lost; nothing is deleted on
mgmt-control-01 by this runbook; it is retired separately, on the operator's word. Every step is the lead's, after
review; steps marked **operator** need the operator at the keyboard. Copies are byte for byte: nothing is
re-initialised, rebuilt over or cleaned on the way, and nothing is applied until the way back is closed (below).

### Decisions before anything is copied (decision work packages for the operator)

- **The nine legacy roots.** AGENTS.md: their directories under `terraform/stacks/`, with the untracked state beside
  the code, are never moved, renamed, deleted or re-initialised. Copying the checkout to another host carries them
  along. The runbook proposes: copy them with the checkout, byte for byte including `.terraform/`, leave the originals
  untouched on mgmt-control-01 until the retirement, and run no Terraform command against them on either host (their
  Make targets are refused anyway, `RETIRED_ROOT` / `LEGACY_ENDPOINT_GUARD`); they are verified by SHA256 only. The
  operator decides whether that copy is allowed, or whether they stay on mgmt-control-01 only (then they are excluded
  from the copy and kept with its retirement backup).
- **The SSH key** (before item 6): copy the workstation's key pair (every guest already authorizes
  `keys/mgmt-control-01.pub`, nothing else changes; the copy on mgmt-control-01 goes with its retirement), or create
  a new key for agent-compute-01 (a new `keys/agent-compute-01.pub`, authorized on every guest and in Forgejo first: a
  change across every root and role). Recommended: copy, then rotate later as its own change.

### What moves, and how each is checked

The lead's account (`ubuntu`) unless said otherwise. "Excluded" files are the role's: the copy would overwrite what
`make agent-compute-configure` wrote, so they are left out and the role runs again after the copy (Order, step 5).

| # | Piece (mgmt-control-01) | Moves to | How | Verified by |
|---|---|---|---|---|
| 1 | `~/repos/homelab-iac` with `.local/`, `.env`, the state, tfvars and saved plans beside the OpenTofu roots, and every `.terraform/` | same path | `rsync -aHAX`, nothing excluded but `.venv/` | manifest (below); `git status`, refs, stashes and worktrees identical; each `terraform.tfstate*` by SHA256; one credentialed `make mgmt-plan` with no change (an OpenTofu root; plan only) |
| 1a | the nine legacy roots' directories (inside item 1) | same paths, if the operator allows it (decision above) | as item 1, `.terraform/` included, never `init` | SHA256 only, the whole directory; no Terraform command |
| 2 | `~/repos/<org>/<repo>` (shared repositories) | same paths | `rsync -aHAX` | manifest; refs and stashes |
| 3 | `.local/` protected material: `pbs/`, `recovery/`, `rehearsal/`, `postgresql-backups/`, `media-backups/`, `audit/cilium/`, `disposable/` (#590's list) | inside item 1 | as item 1, never cleaned on the way | manifest line by line; the recovery bundle opens with the age identity (**operator**) |
| 4 | the lead's Claude Code configuration and history: `~/.claude/`, `~/.claude.json` | same paths, then re-keyed ("Session history") | `rsync -aHAX` | `claude --resume` from `~/repos/homelab-iac` lists the lead's sessions and one resumes with its history; the auto memory shows its files; no trust prompt in the checkout and its MCP servers listed (`claude mcp list`) |
| 5 | `~/.codex`, `~/.gitconfig`, `~/.config/` (gh, user units' definitions), `~/.kube`, `~/.gnupg`, `~/.phase`, `~/.terraform.d`, `~/.ansible`, `~/.docker/config.json`, `~/.netrc`, `~/.git-credentials` (those that exist) | same paths | `rsync -aHAX`, modes kept; excluded: `~/.config/mise/`, `~/.config/environment.d/` | each tool reads its configuration (`phase`, `gh auth status`, `git ls-remote` over HTTPS, `kubectl config get-contexts`) |
| 6 | `~/.ssh` (keys, `config`, `known_hosts`) | same path | `rsync -aHAX`, modes kept; excluded: `authorized_keys` | `ssh` to a guest and `git fetch` from Forgejo; the SSH key decision above |
| 7 | `~/workspace`, `~/.local/bin`, `~/.local/share` (without `mise/`) | same paths | `rsync -aHAX` | manifest |
| 8 | the worker's Claude Code configuration and history: `/home/claude-worker/.claude/`, `.claude.json` (it holds the worker's OpenProject token: copied, never displayed) | same paths, then re-keyed ("Session history") | `sudo rsync` (both ends), owner kept; excluded: the worker's `.profile`, `.gitconfig`, `.config/mise/`, `.config/environment.d/` (the roles') | a worker session resumed from its clone's new path; the OpenProject MCP server of a worker session answers `current_user` |
| 9 | unmerged worker clones `/srv/agent-work/<slug>` and the `.source.<slug>.*` records | `/srv/agents/workers/<slug>` | `sudo rsync -aHAX`, after `make lead-cleanup … clones` removed the finished ones | each clone's branches and tips identical (`git for-each-ref`), `git worktree repair` inside clones that have worktrees |
| 10 | system configuration: `/etc/sudoers.d/`, `/etc/hosts`, system units and timers (`/etc/systemd/system/`), crontabs (both accounts), Docker volumes, `/srv`, `/opt`, `/usr/local/bin` | not copied | listed on both hosts and compared (`sudo ls -l /etc/sudoers.d`, `diff` of `/etc/hosts`, `systemctl list-unit-files --state=enabled`, `systemctl list-timers --all`, `crontab -l`, `docker volume ls`) | each difference is the role's (expected) or gets a decision; nothing copied by hand into `/etc` |
| 11 | the user timers (ci-collector, netbox-autosync, os-patching-report, the OpenProject dispatch) | reinstalled ([User timers](#user-timers): what each writes; the dispatch stays off) | their `make …-install` targets from the moved checkout | `systemctl --user list-timers`; one run each. **Done 2026-12-22** (lead): ci-collector, netbox-autosync and os-patching-report installed and run on agent-compute-01; netbox-autosync's success metric names the host it runs on (`%H`, #764) |

Not on mgmt-control-01, so not moved: the recovery bundle's **age identity** is the operator's, kept off-site
(ADR-004); a command that needs it reads it from where the operator provides it (`DOKU_SECRETS_AGE_IDENTITY`, else
`AGE_IDENTITY_FILE`), never from a file this runbook copies.

Rebuilt, not moved: `.venv`, mise installs (`~/.local/share/mise`), `~/.cache` (pip's, npm's and the OpenTofu plugin
cache live per account under `/srv/agents/cache/<account>/` on the new VM), `.local/tofu-check`, `.local/integrate`
(finished worktrees are removed before the move: `make lead-cleanup`), the gate's account, trees and tools (the worker
role), `/srv/agent-review` (the role, empty).

Sign-ins entered again (**operator**): Claude Code for both accounts (`claude auth login`; the copied credentials are
replaced, Remote Control needs a full-scope claude.ai login), the Phase CLI, the Forgejo credential for Git over HTTPS
if one is used, Codex, `gh` if it was signed in. None of them is written into a file of the repository.

### Session history

Claude Code files a session under `~/.claude/projects/<key>/`, where the key is the directory the session was started
in with every `/` and `.` written as `-`; the auto memory sits in that directory's `memory/` unless
`autoMemoryDirectory` (`.claude/settings.local.json`) points elsewhere. `claude --resume` in a directory lists only
that directory's key, so history copied under the old key is invisible from the new path. Found on 2026-12-15 (#595):
the lead's three sessions and its memory are under `-home-ubuntu-homelab-iac` (started before the checkout moved to
`~/repos/homelab-iac`); the operator's `claude --resume` from `~/repos/homelab-iac` found none. The worker's sessions are
keyed by their clone (`-srv-agent-work-<slug>`, and `-srv-agent-work-<slug>--claude-worktrees-<name>` for a worktree
in it), and the clones move. `~/.claude.json` also keys per-directory settings by absolute path (`projects`: the
workspace trust, allowed tools, MCP servers; the lead's review on #595), so the same move applies there.

On agent-compute-01, after the copy of items 4 and 8 and before any session starts there (nothing is renamed on
mgmt-control-01; the old keys stay on the new VM too, until the retirement):

| Old key (mgmt-control-01) | New key (agent-compute-01) | Account |
|---|---|---|
| `-home-ubuntu-homelab-iac`, `/home/ubuntu/homelab-iac` | `-home-ubuntu-repos-homelab-iac`, `/home/ubuntu/repos/homelab-iac` | ubuntu |
| `-home-ubuntu-repos-homelab-iac` (sessions since the move) | same | ubuntu |
| `-srv-agent-work-<slug>…`, `/srv/agent-work/<slug>…` | `-srv-agents-workers-<slug>…`, `/srv/agents/workers/<slug>…` | claude-worker |

1. Into each new key, copy the old key's session files and directories without overwriting anything:
   `rsync -a --ignore-existing ~/.claude/projects/-home-ubuntu-homelab-iac/ ~/.claude/projects/-home-ubuntu-repos-homelab-iac/`.
   For the worker, as claude-worker, one call per open clone (`-srv-agent-work-<slug>` and its worktree keys to the
   same names with `-srv-agents-workers-`). A file of the same name in both is reported by a dry run first
   (`--dry-run --itemize-changes` without `--ignore-existing`), and kept from both by hand: session files are named by
   their id, so it does not happen unless the same session was copied before.
2. Memory: the files of the old key's `memory/` go into the new key's `memory/` the same way; where both hold a
   `MEMORY.md`, the lead merges the two indexes by hand (one line per memory). If `.claude/settings.local.json` pins
   `autoMemoryDirectory`, point it at the new key's `memory/` (or leave it where it points, if that path exists on the
   new VM), never at a path of mgmt-control-01 that does not exist here.
3. `~/.claude.json`, with no Claude Code process of that account running: list the path keys only
   (`jq -r '.projects | keys[]' ~/.claude.json`, never the whole file: the worker's holds a token). For each old path
   whose new path has no entry, copy the entry under the new path
   (`jq --arg o <old> --arg n <new> '.projects[$n] = .projects[$o]' ~/.claude.json > ~/.claude.json.new`, then
   `mv` over it after a `cp -p` backup); where both exist, keep the new one and compare the two entries' trust and
   allowed tools by hand. The worker's file is edited as claude-worker.
4. Verify from the new path: `cd ~/repos/homelab-iac && claude --resume` lists the three old sessions and the newer
   ones; resume the lead's checkpoint session and see its history; `/memory` lists the memory files; no trust prompt.
   For the worker, `claude --resume` in one moved clone lists its sessions. A session records the directory it
   started in; whether resuming one under the new key also needs its recorded path changed was not tried
   [unverified]: if the resume refuses or opens elsewhere, stop and report, do not edit session files.

### Order

0. **Prerequisites.** The VM applied and configured, the acceptance on the empty VM done, the allow-lists of
   the integration items admit .30 (applied by the lead), the PBS job of mgmt-control-01 has a verified recent backup
   (or, while TASK-066 is open, a full `vzdump` of VM 100 the lead has restored once). The operator's two decisions
   above are recorded.
1. **Freeze.** No worker session running (each finished, its work committed and fetched), the lead at a checkpoint
   with its session id written down; on mgmt-control-01: `systemctl --user stop` the four timers above and
   `disable` them, so that nothing pushes or dispatches from two hosts.
2. **Manifest on mgmt-control-01** (in the lead's account, into `~/workspace/artifacts/<date>-agent-compute-move/`):
   `find ~/repos ~/workspace ~/.claude ~/.claude.json ~/.codex ~/.ssh ~/.gnupg ~/.config ~/.kube ~/.phase ~/.terraform.d ~/.ansible ~/.docker ~/.netrc ~/.git-credentials ~/.gitconfig ~/.local/bin ~/.local/share -xdev -type f ! -path '*/.venv/*' ! -path '*/__pycache__/*' ! -path '*/.local/tofu-check/*' ! -path "$HOME/.local/share/mise/*" -print0 | xargs -0 sha256sum > lead.sha256`
   (paths that do not exist are reported by `find` and skipped), the same as root for `/home/claude-worker/.claude*`
   and `/srv/agent-work` (`worker.sha256`); for every repository and clone `git for-each-ref`, `git stash list`,
   `git worktree list` (`refs.txt`); the system lists of item 10 (`system.txt`).
3. **Copy**, from mgmt-control-01 (its key is authorized on the new VM): `rsync -aHAX --numeric-ids` of each item of
   the table to `ubuntu@192.168.0.30`, with the table's exclusions; the worker's and the clones with
   `--rsync-path='sudo rsync'` and `sudo` on this side. The clones go to `/srv/agents/workers/`.
4. **Verify on agent-compute-01**: `sha256sum -c` of both manifests (paths of the clones rewritten to
   `/srv/agents/workers`; the excluded files are expected to differ), the refs, stashes and worktrees compared, the
   system lists compared. Any other difference stops the runbook; nothing on mgmt-control-01 has changed.
5. **Rebuild**: `make agent-compute-configure` again from the planning workstation (it restores every file the role
   manages); in the checkout `make setup-controller`, `.venv/bin/python -m pip install -r requirements-agents.txt`,
   `.venv/bin/harness hooks install`, `git worktree repair` where worktrees exist, `make collections`; the session
   history, memory and `~/.claude.json` re-keyed for both accounts ("Session history", steps 1 to 3). Nothing is
   initialised in a legacy root.
6. **Sign-ins** (**operator**, at the keyboard over SSH): the list above.
7. **Switch, before anything acts from the new VM.** On mgmt-control-01 the lead session ends (its id recorded) and
   a file `~/repos/homelab-iac/.local/MOVED-TO-agent-compute-01` says so with the date; nothing runs there that
   writes state: no Make target, no timer, no session. From here on one lead only, on agent-compute-01.
8. **Verify the orchestration from the new VM**: a credentialed `make mgmt-plan` shows no change; a candidate merged
   through the gate (`.local/merge-gate/gate-hosts.conf` reaches validation-01 from .30); `make openproject-cycle`; a
   worker prepared, dispatched and fetched; the lead's session found by `claude --resume` from `~/repos/homelab-iac`
   and resumed with its history ("Session history", step 4); the timers installed and one run of each seen. No apply
   in this step.
9. **Operator's verification from the Mac** (a decision work package): SSH, Zed remote development on
   `~/repos/homelab-iac`, a Claude Code Remote Control session from claude.ai.

### The way back

Open from step 7 until the first `apply` from agent-compute-01. If step 8 or 9 fails:

1. On agent-compute-01: end the lead session, `systemctl --user disable --now` its timers, stop any worker session.
2. On mgmt-control-01: `git fetch` in each checkout (what step 8 merged went through Forgejo, the source of truth),
   remove `.local/MOVED-TO-agent-compute-01`, `systemctl --user enable --now` the four timers, resume the lead's
   session by its recorded id.
3. The states on mgmt-control-01 are still current: nothing was applied from the new VM (steps 1 to 9 apply nothing).
   The copies on agent-compute-01 stay until the cause is understood, then the runbook starts again from step 1.

The way back closes with the first apply from agent-compute-01: from then on the states on mgmt-control-01 are stale
copies, and only a restore of the new VM's checkout is a way back.

### What stays until mgmt-control-01 is retired

Everything: the VM, its disk, its checkout and `.local/` (the legacy roots included), both accounts' homes and the
clones, untouched after step 1. The retirement (#583 section 14, step 10) is a separate approval: a final backup
restored once, then removal. The operator's own directories outside this program are not inventoried here; the
operator decides about them before the retirement.

## Open items for the lead

- Confirm VM 300 / .30 in NetBox, or choose another slot (above).
- Free memory on `pve-compute` first (#583 section 14, step 7), or the plan is refused.
- The allow-lists that name .39 (integration items), the DNS decision; the operator's two decisions before the copy
  (the legacy roots, the SSH key).
- `pve-core-tfstate` still names VM 300 and .30. Its Make targets were held only by `LEGACY_ENDPOINT_GUARD`, which
  refuses when its private `terraform.tfvars` names a cluster endpoint; without that file the root's endpoint defaults
  to pve-core (`https://192.168.0.11:8006/`), a node of the cluster, and a plan would create CT 300 at .30 there.
  #595 adds an unconditional refusal (`TFSTATE_REFUSED`) to `tfstate-plan` and `tfstate-apply`; the lead decides
  whether to keep it. `pve-compute-forgejo-runner` (also VM 300, .30 in its example) is already refused outright
  (`RETIRED_ROOT`) in every target that reaches Proxmox.
- The documentation of the orchestration ([workstation layout](engineering-orchestration.md#workstation-layout),
  handoff) describes mgmt-control-01 and stays as it is until the switch; it changes in the change that records the
  switch.
