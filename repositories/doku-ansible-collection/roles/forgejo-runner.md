---
title: doku.infra.forgejo_runner
description: ''
published: true
tags: []
editor: markdown
---

# doku.infra.forgejo_runner

> **Source:** doku-automation/doku-ansible-collection · commit [564e51068237](https://git.doku-lab.net/doku-automation/doku-ansible-collection/src/commit/564e5106823730ea4cbc12ceb0dc5ca0fc299b05/roles/forgejo_runner/README.md) · `roles/forgejo_runner/README.md` · [on v0.2.0](https://git.doku-lab.net/doku-automation/doku-ansible-collection/src/tag/v0.2.0/roles/forgejo_runner/README.md)

Forgejo Actions runner processes on rootful Podman: packages, the runner binary (verified by checksum), a Podman
socket restricted to a group, users, and one configuration and systemd service per instance. Only instances whose
configuration or unit changed are restarted (all enabled ones when the binary or the registry login changed).
Linux with systemd; requires gathered facts. Privilege escalation is left to the play.

A job that may mount the Podman socket (`valid_volumes`) is root on the host: give it only to trusted repositories.

## Variables

| Variable | Default | Description |
| --- | --- | --- |
| `forgejo_runner_instances` | `[]` | The runner processes of the host; the keys of an entry are listed in the role's README. The selection must not be empty when the role runs. |
| `forgejo_runner_instance_names` | `[]` | Names of the instances this run configures; empty selects every instance. |
| `forgejo_runner_connection_tokens` | `{}` | *Secret.* Registration tokens, keyed by instance name, then connection name. |
| `forgejo_runner_connection_uuids` | `{}` | Registration UUIDs, for the consumer to refer to from `forgejo_runner_instances`. The role itself reads the `uuid` of each connection, not this variable. |
| `forgejo_runner_version` | `13.0.0` | Forgejo runner release to download from code.forgejo.org. |
| `forgejo_runner_arch` | `amd64` | Architecture of the release binary. |
| `forgejo_runner_checksum` | `sha256:cfcfe65e9ed5c9a4b344acfdbc3c32210b274c005a5888f46967c4d988177707` | Checksum of the binary (`algorithm:hex`); must match the version and architecture. |
| `forgejo_runner_binary` | `/usr/local/bin/forgejo-runner` | Path the binary is installed at. |
| `forgejo_runner_packages` | `["ca-certificates", "curl", "git", "podman", "buildah", "conmon", "crun", "fuse-overlayfs", "slirp4netns", "uidmap"]` | Packages the runner and Podman need. |
| `forgejo_runner_package_state` | `present` | State passed to the package module for `forgejo_runner_packages`. |
| `forgejo_runner_service_state` | `started` | Requested state of an enabled instance that sets no `state` of its own. |
| `forgejo_runner_service_enabled` | `true` | Whether the services of enabled instances start at boot. |
| `forgejo_runner_home` | `/var/lib/forgejo-runner` | Home of the runner users, owned by the user and group `runner`; the one path the services may write below. |
| `forgejo_runner_group` | `runner` | Group of the runner processes, for the consumer to refer to; the role's tasks do not read it. |
| `forgejo_runner_podman_socket` | `unix:///run/podman/podman.sock` | Podman socket URL, for the consumer to refer to from an instance's `podman_socket`. |
| `forgejo_runner_podman_socket_group` | `podman` | Group that may use the rootful Podman socket. |
| `forgejo_runner_podman_socket_mode` | `0660` | Mode of the Podman socket. |
| `forgejo_runner_podman_runtime_dir` | `/run/podman` | Runtime directory of the Podman socket. |
| `forgejo_runner_podman_runtime_mode` | `0710` | Mode of the runtime directory. |
| `forgejo_runner_podman_tmpfiles_config` | `/etc/tmpfiles.d/zz-forgejo-runner-podman.conf` | tmpfiles.d file that keeps the runtime directory's permissions. |
| `forgejo_runner_container_network` | `""` | `container.network` of every instance's configuration. |
| `forgejo_runner_container_privileged` | `false` | `container.privileged` of every instance's configuration. |
| `forgejo_runner_registry_auth_required` | `false` | Log Podman and the runner in to a container registry with the credentials below. |
| `forgejo_runner_registry_url` | `""` | Registry host of the login; required when `forgejo_runner_registry_auth_required` is true. |
| `forgejo_runner_registry_username` | `""` | Registry user; required when `forgejo_runner_registry_auth_required` is true. |
| `forgejo_runner_registry_token` | `""` | *Secret.* Registry read token; required when `forgejo_runner_registry_auth_required` is true. |
| `forgejo_runner_registry_auth_dir` | `/etc/forgejo-runner/registry` | Directory of the registry login file. |
| `forgejo_runner_registry_auth_file` | `{{ forgejo_runner_registry_auth_dir }}/config.json` | Registry login file written by the role. |
| `forgejo_runner_restart_marker_dir` | `/etc/forgejo-runner` | Directory of the `.restart-<instance>` markers that survive a failed run until the restart happened. Must exist when an instance changed; the default exists when a configuration file is below it. |

Variables marked *secret* must come from your secrets store.

## Instance keys

Every entry of `forgejo_runner_instances` needs these keys:

| Key | Meaning |
| --- | --- |
| `name` | Instance name; used by `forgejo_runner_instance_names` and `forgejo_runner_connection_tokens`. |
| `service_name` | Name of the systemd service, without `.service`. |
| `user`, `group` | Account of the process; created unless `user` is `root`. |
| `working_directory` | Working directory and `HOME` of the process (its cache lives there). |
| `config_file`, `config_owner`, `config_group` | Runner configuration file (mode `0600`) and its owner. |
| `podman_socket` | `DOCKER_HOST` of the process. |
| `container_options` | `container.options` of the configuration (may be empty). |
| `valid_volumes` | Volumes a job may mount (a list, may be empty). |
| `supplementary_groups` | Extra groups of the user and the service. |
| `connections` | Dictionary of registrations: name to `url`, `uuid` (optional) and `labels`. The token comes from `forgejo_runner_connection_tokens[<instance>][<connection>]`. |

Optional keys:

| Key | Default | Meaning |
| --- | --- | --- |
| `capacity` | `1` | Jobs run at the same time. |
| `timeout` | `3h` | Longest job. |
| `shutdown_timeout` | unset | Whole minutes such as `10m`: running jobs get this long on stop or restart; systemd waits one minute more. |
| `cache_enabled` | unset | Writes `cache.enabled`; unset keeps the runner's default. |
| `oom_score_adjust` | unset | `OOMScoreAdjust` of the service. |
| `enabled` | `true` | `false` stops and disables the service and removes its configuration file. |
| `state` | `forgejo_runner_service_state` | Requested state of an enabled instance. |

The home directory `forgejo_runner_home` and the registry login are owned by the user and group `runner`, whatever
the instances use: keep at least one instance with `user: runner` and `group: runner`, or create that account first.

## Example

```yaml
- name: CI runner
  hosts: runners
  become: true
  gather_facts: true
  roles:
    - role: doku.infra.forgejo_runner
      vars:
        # Keyed by instance name, then connection name; take the token from your secrets store.
        forgejo_runner_connection_tokens:
          main:
            example: "{{ vault_runner_token }}"
        forgejo_runner_instances:
          - name: main
            service_name: forgejo-runner
            user: runner
            group: runner
            working_directory: /var/lib/forgejo-runner
            config_file: /etc/forgejo-runner/config.yml
            config_owner: runner
            config_group: runner
            podman_socket: unix:///run/podman/podman.sock
            container_options: ""
            valid_volumes: []
            supplementary_groups: [podman]
            connections:
              example:
                url: https://forge.example.org/
                uuid: 00000000-0000-0000-0000-000000000001
                labels: ["example:docker://registry.example.org/ci-base:1.0.0"]
```
