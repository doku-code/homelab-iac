---
title: NetBox 4.7 REST API, chart 8.3.107 and the netbox.netbox collection
description: 'What the NetBox deployment and reconciliation rely on: chart values, superuser and v2 tokens, filters used by the sync, nb_inventory behaviour.'
published: true
tags:
- api-reference
- current
- reference
- external
- netbox
editor: markdown
date: '2026-11-21T00:00:00.000Z'
dateCreated: '2026-11-18T00:00:00.000Z'
---

# NetBox 4.7 REST API, chart 8.3.107 and the netbox.netbox collection

> **ID:** REF-netbox-4-7-rest-api-chart-8-3-107-and-the-netbox-netbox-coll · **Type:** api-reference · **Status:** current · **Updated:** 2026-11-21 · **Source:** Homelab/homelab-iac · commit [690ffe230679](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/690ffe230679d7168a0397d614528d02f7914d0e/docs/reference/external/netbox-4-7-rest-api-chart-8-3-107-and-the-netbox-netbox-coll.md) · `docs/reference/external/netbox-4-7-rest-api-chart-8-3-107-and-the-netbox-netbox-coll.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/reference/external/netbox-4-7-rest-api-chart-8-3-107-and-the-netbox-netbox-coll.md)
>
> **Related:** [TASK-023 — NetBox on k3s, initial inventory, reconciliation and Ansible inventory](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-023-netbox-on-k3s-initial-inventory-reconciliation-and-ansible-i.md) · [M013 — NetBox inventory and IPAM](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/milestones/M013-netbox-inventory-and-ipam.md)

Sources: <https://github.com/netbox-community/netbox-chart> (chart, read from the pulled archive),
<https://github.com/netbox-community/netbox/releases> (4.7 notes), the running instance.

## Purpose

What `services/netbox/`, `scripts/netbox-sync.py` and `ansible/inventories/netbox.yml` rely on, so the next
version bump can be checked against it.

## Endpoint or function

- Chart `oci://ghcr.io/netbox-community/netbox-chart/netbox` 8.3.107: app version v4.7.5, Kubernetes
  >= 1.25. \[verified: Chart.yaml\]
- REST API under `/api/`: `dcim/{sites,manufacturers,device-types,device-roles,platforms,devices,interfaces}`,
  `virtualization/{cluster-types,clusters,virtual-machines,interfaces}`, `ipam/{prefixes,ip-ranges,ip-addresses}`,
  `extras/{tags,custom-fields}`, `users/{users,permissions,tokens}`, `users/tokens/provision`,
  `core/object-types`, `status`. \[observed: project\]
- Inventory plugin `netbox.netbox.nb_inventory` from the collection `netbox.netbox` 3.24.0. \[observed: project\]

## Parameters

Chart values and Secret keys:

- Sub-charts `postgresql` and `valkey` come from Bitnami and are on by default. The Valkey one uses the
  image `bitnami/valkey:latest` and `architecture: replication`. \[verified: sub-chart values\] Both are
  disabled here.
- With `existingSecret`, the Secret must hold `secret_key` and `email_password`; `api_token_peppers` (JSON
  object, e.g. `{"1": "<50+ characters>"}`) is optional, but without it no API token can exist.
  `superuser.existingSecret` must hold `username`, `email`, `password`, `api_token`. Database and key-value
  passwords are read from `externalDatabase.existingSecretName/Key` and
  `tasksDatabase` / `cachingDatabase.existingSecretName/Key`. \[verified: templates\]
- `loginRequired` defaults to `false` (anonymous read). \[verified: values\]
- Web workers: the image starts Granian with `GRANIAN_WORKERS` (default 4). \[verified: container script\]

API filters used by the reconciliation: `slug`, `name`, `site_id`, `device_id`, `cluster_id`,
`virtual_machine_id`, `address` (with prefix length), `start_address` + `end_address`, `prefix`, `tag`, and
custom fields as `cf_<name>`. \[observed: project\]

## Request

- v2 token: `Authorization: Bearer nbt_<key>.<token>`. A v1 token would be `Authorization: Token <key>`.
  \[observed: project\]
- `POST /api/users/tokens/provision/` with `username`, `password` and optionally `expires`,
  `write_enabled`, `description` creates a token for that user; used to get a ten-minute superuser token.
  \[observed: project\]
- Permissions (`POST /api/users/permissions/`): `object_types` as `app.model` strings, `actions` from
  `view|add|change|delete`, `users`. Object types are listed at `/api/core/object-types/?app_label=…`.
  \[observed: project\]
- Clusters and prefixes are scoped with `scope_type: dcim.site` + `scope_id`. VM `memory` and `disk` are in
  MB. \[observed: project\]

## Response

- Creating a token returns `version`, `key` and `token`; the `token` value is shown only in that response.
  \[observed: project\]
- Lists are paginated (`results`, `next`); related objects come back nested (`{"id": …, "name": …}`),
  choices as `{"value": …, "label": …}`, tags as objects. \[observed: project\]
- A user sees only its own entries under `/api/users/tokens/`. \[observed: project\]

## Usage example

```
scripts/secrets.py run /netbox -- make netbox-plan        # reads with the write account, writes nothing
scripts/secrets.py run /netbox -- make netbox-inventory   # nb_inventory with the read-only account
```

`nb_inventory`: the token is read from `NETBOX_TOKEN` (a v2 token works as is). `compose` expressions see
the record as the API returns it (`platform.slug`, `device.name`, `custom_fields.proxmox_vmid`); `groups`
conditions see the extracted variables (`role == 'dns'` with `plurals: false`). \[observed: project\]

## Known limitations

- **The superuser gets no API token from the chart.** The image creates one only when both a token and a
  key are given; the chart passes only the token. \[observed: container script and log\]
- An address must be assigned to an interface of a machine before it can be that machine's `primary_ip4`.
  \[observed: project\]
- PostgreSQL 15 or later with the `ltree` extension (created by the migrations; it is a trusted extension,
  so the database owner can create it); Redis/Valkey 6 or later. \[verified: release notes; observed on 17.12\]
- Changed in 4.7, not used here but easy to trip over: services use `port_mappings`; the `housekeeping`
  command is gone (the chart's housekeeping CronJob stays disabled). \[verified: release notes\]
- `ansible` 14.4.0 bundles `netbox.netbox` 3.23.0; 3.24.0 is installed from `collections/requirements.yml`.
  The plugin needs the Python package `pytz` and emits `serial` and `tags`, names Ansible reserves
  (`rename_variables` removes the warnings). \[observed: project\]
- Not used and not tested: the OpenTofu/Terraform provider `e-breuninger/netbox` 6.0.1 (2026-11-13), and
  the Proxmox plugins `netbox-proxbox` (0.0.24: NetBox 4.7 support labelled experimental, needs a separate
  backend service) and `proxmox2netbox` (4.7 not confirmed). \[verified: registry and project pages\]

## Added on 2026-11-21 (TASK-030)

- Endpoints now used: `dcim/{interface-templates,racks,mac-addresses,cables,inventory-items,inventory-item-roles}`,
  `virtualization/virtual-disks`, `ipam/roles`. Filters: `device_type_id`, `interface_id` and `vminterface_id`
  (hardware addresses), `device_id` and `virtual_machine_id` (services), `id`. \[observed: project\]
- A hardware address is its own record (`dcim/mac-addresses`, `assigned_object_type` + `assigned_object_id`);
  the port points to it with `primary_mac_address`. \[observed: project\]
- A cable is created with `a_terminations` and `b_terminations` (lists of `object_type` + `object_id`); a
  port shows its cable in `cable`. \[observed: project\]
- With virtual disks, NetBox adds their sizes up into the machine's `disk`; the reconciliation then no
  longer sends `disk`. Sizes are in MB. \[observed: project\]
- `OPTIONS` on a list lists the writable fields and their choices only for a token that may write there.
  \[observed: project\]
- Plugins on 4.7.5 (Python 3.14): netbox-topology-views 5.0.2 (`min_version` 4.7.0; role pictures through
  `POST /api/plugins/netbox_topology_views/images/save/` with `{"<role id>": "/static/netbox_topology_views/img/<file>.svg"}`;
  query parameters of the page take `True`, not `on`), netbox-floorplan-plugin 0.10.0 (`max_version`
  4.7.99), netbox-reorder-rack 1.1.5. None has a dependency of its own. \[verified: PyPI; observed: project\]
- The chart runs the containers with a read-only file system and offers `initContainers`, `extraVolumes`,
  `extraVolumeMounts`, `extraEnvs` (and the same under `worker`); it documents nothing about plugins beyond
  `plugins` and `pluginsConfig`. The image has `uv` at `/usr/local/bin/uv`, the interpreter at
  `/opt/netbox/venv`, serves `/opt/netbox/netbox/static` itself and uses the plain static storage, so a
  plugin's `static/` directory copied there is enough; database changes of plugins are applied by the web
  container when it starts. \[verified: chart values, image; observed: project\]
- LLDP as heard on a Proxmox host from the QNAP QSW-M3216R-8S8T: chassis address, port number as text,
  system name (the model unless renamed), management address. A Linux bridge does not pass these frames on,
  so a VM cannot hear them. \[observed: project\]

## Verification

- `make netbox-check` renders the chart and runs the reconciliation against an in-memory NetBox.
- Observed on 2026-11-18: first start ran all migrations in about five minutes; four web workers used about
  1.5 GiB, two about 0.6 GiB; apply followed by plan reported nothing to change.
