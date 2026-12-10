---
title: doku-ansible-collection
description: ''
published: true
tags: []
editor: markdown
---

# doku-ansible-collection

> **Source:** doku-automation/doku-ansible-collection · commit [564e51068237](https://git.doku-lab.net/doku-automation/doku-ansible-collection/src/commit/564e5106823730ea4cbc12ceb0dc5ca0fc299b05/README.md) · `README.md` · [on v0.2.0](https://git.doku-lab.net/doku-automation/doku-ansible-collection/src/tag/v0.2.0/README.md)

Ansible collection `doku.infra`: generic infrastructure roles for DokuLab, released as Git tags.

The roles carry no site values: no DokuLab names, no private addresses, no site paths, no host names. A
consumer passes its own values as variables; `tests/policy` fails the build if a role's defaults, templates,
tasks or metadata name the DokuLab domain, a `192.168.` address, an `/srv/` path or a Phase path.

## Install

Forgejo has no Galaxy registry; install a release tag straight from Git:

```sh
ansible-galaxy collection install \
  git+https://git.doku-lab.net/doku-automation/doku-ansible-collection.git,v0.2.0
```

or pin it in a `requirements.yml`:

```yaml
collections:
  - name: https://git.doku-lab.net/doku-automation/doku-ansible-collection.git
    type: git
    version: v0.2.0
```

Each release also carries the built tarball (`doku-infra-<version>.tar.gz`) as a Forgejo release asset.

Requirements: ansible-core 2.21 or later (`meta/runtime.yml`). The roles use `ansible.posix`,
`ansible.windows` and `community.general`, declared as dependencies in `galaxy.yml` (all three ship with the
`ansible` package).

## Roles

Every input is documented in the role's `meta/argument_specs.yml` and validated when the role starts;
`ansible-doc -t role doku.infra.<role>` shows it. Each role's `README.md` lists its variables and has an example.

| Role | What it does | Required inputs |
| --- | --- | --- |
| `doku.infra.headless_baseline` | Refreshes apt, installs a short package list, sets the host name, enables `qemu-guest-agent` and `systemd-timesyncd` on a headless Debian guest. | none |
| `doku.infra.guest_base` | Linux and Windows VM guests: packages and QEMU guest agent (Linux, with `become`), host name (both). | none |
| `doku.infra.nfs_server` | NFSv4-only server: creates (never re-formats) and mounts a filesystem on a dedicated data disk, exports it to a client list, optionally replaces `nftables.conf` with an allow-list for NFS. Refuses an empty client list and catch-all entries (`*`, `0.0.0.0/0`, `::/0`) before changing anything. | `nfs_server_data_device`, `nfs_server_data_mount`, `nfs_server_clients` |
| `doku.infra.internal_resolvers` | Makes internal DNS servers the only resolvers of a static systemd-networkd link, with checks before and after the reload. | `internal_resolvers_servers` |
| `doku.infra.forgejo_runner` | Forgejo Actions runner processes on rootful Podman: one configuration and service per instance, restarted only when it changed. | `forgejo_runner_instances` |

```yaml
- name: Storage server
  hosts: storage
  become: true
  roles:
    - role: doku.infra.nfs_server
      vars:
        nfs_server_data_device: /dev/disk/by-id/scsi-0QEMU_QEMU_HARDDISK_drive-scsi1
        nfs_server_data_mount: /export/data
        nfs_server_clients: [198.51.100.0/29]
```

## homelab-iac adoption

Replace `roles: [<role>]` with `roles: [doku.infra.<role>]` and set these variables (inventory or play vars)
to keep today's behaviour. With them, every file the roles write is byte-identical to what homelab-iac's own
roles write today, so adopting changes nothing on a live host (`tests/behaviour` renders both and compares
them byte for byte, using verbatim copies of homelab-iac's files in `tests/fixtures/homelab-iac`).

| homelab-iac role | Collection role | Variables homelab-iac must set | Notes |
| --- | --- | --- | --- |
| `headless_baseline` | `doku.infra.headless_baseline` | `headless_baseline_hostname: "{{ stage_a_hostname }}"` | All other defaults equal the current role. The role renders no files. |
| `guest_base` | `doku.infra.guest_base` | none | Defaults equal the current role (host name = `inventory_hostname`). The role renders no files. |
| `nfs_server` | `doku.infra.nfs_server` | the block below | See the notes below the block. |
| `internal_resolvers` | `doku.infra.internal_resolvers` | the block below | Added in 0.2.0. See the notes below the block. |
| `forgejo_runner` | `doku.infra.forgejo_runner` | the block below | Added in 0.2.0. See the notes below the block. |

`doku.infra.nfs_server` for homelab-iac (the same text as `tests/fixtures/homelab-iac/nfs_server/adoption.yml`):

```yaml
nfs_server_data_device: /dev/disk/by-id/scsi-0QEMU_QEMU_HARDDISK_drive-scsi1
nfs_server_data_mount: /srv/k3s
nfs_server_clients: [192.168.0.40/29, 192.168.0.48/31]
nfs_server_export_options: rw,sync,no_subtree_check,no_root_squash
nfs_server_exports_file: /etc/exports.d/k3s.exports
nfs_server_nfs_conf_file: /etc/nfs.conf.d/10-homelab.conf
nfs_server_exports_header: |-
  # Managed by Ansible (role nfs_server). k3s nodes only; the CSI driver creates one directory per volume
  # and sets its ownership, hence no_root_squash.
nfs_server_firewall_header: >-
  # Managed by Ansible (role nfs_server). Own table only: NFS (2049) for the k3s nodes, nobody else.
```

- `nfs_server_data_device`, `nfs_server_data_mount`, `nfs_server_clients` replace homelab-iac's
  `nfs_data_device`, `nfs_data_mount`, `nfs_clients` (same values).
- `nfs_server_export_options` keeps `no_root_squash` (the collection defaults to `root_squash`), which the
  k3s NFS CSI driver needs to create and chown one directory per volume.
- `nfs_server_exports_file` and `nfs_server_nfs_conf_file` keep the existing file names; without them a second
  exports file would be written next to `k3s.exports`.
- `nfs_server_exports_header` and `nfs_server_firewall_header` are homelab-iac's current header comments of
  `exports.j2` and `firewall.nft.j2`, verbatim, so the rendered files do not change and no handler
  (`exportfs -ra`, nftables restart) fires on the first run.
- homelab-iac's `tests/storage.py` reads `ansible/roles/nfs_server/defaults/main.yml`; it must move with the
  adoption and read the values above from wherever homelab-iac keeps them (inventory or play vars).

`doku.infra.internal_resolvers` for homelab-iac:

```yaml
internal_resolvers_servers: [192.168.0.70, 192.168.0.71]
internal_resolvers_excluded_groups: [dns]
internal_resolvers_header: |-
  Managed by Ansible (role internal_resolvers, TASK-091, ADR-026). The empty DNS= drops the servers of the unit this
  extends (from cloud-init, including the public one); the link keeps only the internal pair and its search domain.
```

- The servers were the role's default; `excluded_groups: [dns]` replaces the literal group `dns` of the first check.
- The header is homelab-iac's current comment of `internal-resolvers.conf.j2` without the `# ` prefixes, so the drop-in
  does not change and networkd is not reloaded.
- The first check has a new task name and message. homelab-iac's `tests/resolver.py` checks the old ones, reads the
  local role's files and its default servers; it must move with the adoption.

`doku.infra.forgejo_runner` for homelab-iac:

```yaml
forgejo_runner_registry_url: git.doku-lab.net
forgejo_runner_version: "13.0.0"
forgejo_runner_checksum: "sha256:cfcfe65e9ed5c9a4b344acfdbc3c32210b274c005a5888f46967c4d988177707"
forgejo_runner_instances:
  - name: main
    service_name: forgejo-runner
    user: runner
    group: runner
    working_directory: "{{ forgejo_runner_home }}"
    config_file: /etc/forgejo-runner/config.yml
    config_owner: runner
    config_group: runner
    podman_socket: "{{ forgejo_runner_podman_socket }}"
    container_options: ""
    # Only trusted publication workflows may request this root-equivalent socket.
    valid_volumes:
      - /run/podman/podman.sock
    supplementary_groups:
      - podman
    connections:
      # The instance URL is shared; UUID/token identities determine scope.
      homelab-iac:
        url: https://git.doku-lab.net/
        uuid: "{{ forgejo_runner_connection_uuids['homelab-iac'] }}"
        labels:
          - homelab-iac:docker://git.doku-lab.net/doku-code/ci-base:1.0.0
      cem:
        url: https://git.doku-lab.net/
        uuid: "{{ forgejo_runner_connection_uuids['cem'] }}"
        labels:
          - cem:docker://git.doku-lab.net/cem/cem-ci:1.0.3
      forgejo-custom-theme:
        url: https://git.doku-lab.net/
        uuid: "{{ forgejo_runner_connection_uuids['forgejo-custom-theme'] }}"
        labels:
          - forgejo-theme:docker://git.doku-lab.net/doku-code/ci-base:1.0.0
```

- `forgejo_runner_registry_url` was the role's default: every playbook that sets
  `forgejo_runner_registry_auth_required: true` needs it, `configure-ci-runner.yml` included. The role refuses a login
  without it.
- `forgejo_runner_instances` in the block is the old default. `configure-forgejo-runner-migration.yml` relies on it;
  `configure-ci-runner.yml` and `bootstrap-forgejo-runner-migration.yml` set their own instances and keep them. Set it
  where the play reads it, with `forgejo_runner_connection_uuids` as before.
- `forgejo_runner_version` and `forgejo_runner_checksum` equal the collection's defaults; setting them keeps the pin in
  homelab-iac.
- homelab-iac's `tests/ci-runner.py`, `tests/runner-connections.py` and `tests/deploy-runner.py` read files of the local
  role (defaults, tasks, templates); they must move with the adoption.

### Left out of 0.1.0

| homelab-iac role | Why it stays in homelab-iac |
| --- | --- |
| `alloy_agent` | Its "infrastructure" mode reads files and runs a script from homelab-iac (`services/observability`, `scripts/switch-snmp-auth.py`) relative to `role_path`, and needs the switch's SNMP sign-in from the controller environment; the template also hard-codes the cluster label and a clean-up of old k3s ingestion names. Making it generic means splitting the infrastructure probes out of the role, which changes behaviour. Candidate for a later release once that split is done in homelab-iac. |
| `node_exporter` | Besides installing `prometheus-node-exporter` it deploys the `/opt/monitoring` Docker Compose project with Grafana and Proxmox exporter credentials: two concerns, one of them site-specific. Dropping the Compose task would change behaviour; split it in homelab-iac first. |
| `tailscale_subnet_router` | The first registration reads the auth key from the site's secrets store (project id from homelab-iac's `.infisical.json`, controller-side login), and the advertised route is hard-coded in the tasks. A generic role needs a different secret hand-over (an auth key passed in), which is a behaviour change. |

## Development

Python dependencies are locked with hashes: edit `requirements-dev.in` (ansible-core 2.21.4 as in homelab-iac's
`ansible==14.4.0`, ansible-lint, pytest) or `requirements-bootstrap.in` (uv, CI only), then `make lock` (needs
`uv`) regenerates `requirements-dev.txt` / `requirements-bootstrap.txt`; installs use `--require-hashes`. The
collections the roles call are pinned in `tests/requirements.yml`. Everything runs from `.venv` and writes below
`build/`:

```sh
make venv            # .venv from requirements-dev.txt (needs python3.13 on PATH, or PYTHON=...)
make lint            # ansible-lint, production profile
make sanity          # ansible-test sanity --venv --python 3.13 (no containers)
make syntax          # ansible-playbook --syntax-check tests/playbooks/<role>.yml
make pytest          # tests/policy: no site values, workflow rules, release script (fake API)
make behaviour       # tests/behaviour: localhost-only renders and input checks (no host is changed)
make check           # all of the above
make verify-install  # build the tarball, install it into build/install, ansible-doc every role
```

No target converges a host: `make behaviour` runs `ansible-playbook` against localhost with
`connection: local`, either rendering templates into a scratch directory or in check mode stopping at an
input check. CI (`.forgejo/workflows/ci.yml`) runs `make check verify-install` on pull requests and on `main`.

## Release

1. Set `version` in `galaxy.yml`, move the `Unreleased` entries of `CHANGELOG.md` under the new version.
2. Merge to `main`, then tag the merge commit `v<version>` and push the tag.

`.forgejo/workflows/release.yml` has two jobs. `verify` (read-only token, not persisted in the checkout)
refuses tags that are not `v` + SemVer, not reachable from `main` or not equal to `v` + the `galaxy.yml`
version, runs `make check verify-install` and hands the tarball and its SHA-256 to `release`. `release`
(write token, passed only to its last step) checks the checksum and creates the Forgejo release with the
`CHANGELOG.md` section as notes and the tarball attached, using Debian's python3 and a standard-library
script only. Re-running it for an existing release updates the notes and uploads a missing tarball.

## License

MIT, see `LICENSE`.

## Documentation of this release

- [AGENTS.md](/repositories/doku-ansible-collection/agents) (`AGENTS.md`)
- [Changelog](/repositories/doku-ansible-collection/changelog) (`CHANGELOG.md`)
- [doku.infra.forgejo_runner](/repositories/doku-ansible-collection/roles/forgejo-runner) (`roles/forgejo_runner/README.md`)
- [doku.infra.guest_base](/repositories/doku-ansible-collection/roles/guest-base) (`roles/guest_base/README.md`)
- [doku.infra.headless_baseline](/repositories/doku-ansible-collection/roles/headless-baseline) (`roles/headless_baseline/README.md`)
- [doku.infra.internal_resolvers](/repositories/doku-ansible-collection/roles/internal-resolvers) (`roles/internal_resolvers/README.md`)
- [doku.infra.nfs_server](/repositories/doku-ansible-collection/roles/nfs-server) (`roles/nfs_server/README.md`)
