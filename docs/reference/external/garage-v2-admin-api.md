---
title: Garage v2 admin API
description: Garage v2.6.0 admin API v2 endpoints, auth, layout, buckets, keys, metrics and health as TASK-068 uses them; the TrueNAS catalog app's configuration
published: true
tags:
- api-reference
- current
- reference
- external
- garage
- s3
- truenas
editor: markdown
date: '2026-12-05T00:00:00.000Z'
dateCreated: '2026-12-04T00:00:00.000Z'
---

# Garage v2 admin API

> **ID:** REF-garage-v2-admin-api · **Type:** api-reference · **Status:** current · **Updated:** 2026-12-05 · **Source:** Homelab/homelab-iac · commit [9b29c557ca17](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/9b29c557ca173fdbeeb419c9b6f1cdebf9c3b2cb/docs/reference/external/garage-v2-admin-api.md) · `docs/reference/external/garage-v2-admin-api.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/reference/external/garage-v2-admin-api.md)
>
> **Related:** [TASK-068 — Garage on TrueNAS: s3.doku-lab.net, scoped buckets and keys, compatibility and negative-access tests](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-068-garage-on-truenas-s3-doku-lab-net-scoped-buckets-and-keys-co.md) · [M023 — P0 storage: backup-pool, Proxmox Backup Server, shared installation media, Garage and centralized data services](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/milestones/M023-p0-storage-backup-pool-proxmox-backup-server-shared-installa.md)

## Purpose

`scripts/garage-buckets.py` creates the single node's layout, buckets, access keys and per-bucket grants through
this API; the Homepage card and the probe read `/health`; Alloy scrapes `/metrics`. Implementation and runbook:
[Garage guide](/docs/guides/garage).

Sources (read 2026-12-04, tag `v2.6.0` of the Garage repository): `doc/api/garage-admin-v2.json` (OpenAPI,
`info.version: v2.6.0`), `doc/book/reference-manual/admin-api.md`, `configuration.md`, `monitoring.md`,
`operations/recovering.md`; TrueNAS app template `ix-dev/community/garage` of `github.com/truenas/apps`.

## Parameters

Access to the API (no endpoint takes credentials as parameters):


- Base URL: the admin listener (`[admin] api_bind_addr`); in the TrueNAS app, the admin port (30190 here). The S3
  API and the admin API are separate listeners. \[verified: admin-api.md\]
- `Authorization: Bearer <token>`. The master `admin_token` (TrueNAS form field `garage.admin_token`, passed as
  `GARAGE_ADMIN_TOKEN`) grants every endpoint; scoped, expiring tokens can be created (`garage admin-token create
  --scope …`). \[verified: admin-api.md\]
- `/health` needs no token: 200 when this node can serve requests (quorum), 503 otherwise. \[verified: OpenAPI\]
- `/metrics`: open unless `metrics_token` is set or `metrics_require_token = true` (since v2.0.0). The TrueNAS app
  sets neither by itself; this repository passes `GARAGE_METRICS_TOKEN` (an environment variable Garage reads,
  equivalent to `metrics_token`) through the form's `garage.additional_envs`. \[verified: configuration.md, app template\]
- TrueNAS side (25.10.x, used by `scripts/truenas-storage.py` for the datasets' owner): `filesystem.setperm`
  `{path, uid, gid, mode: "750", options: {recursive, traverse, stripacl}}` is a job (role
  `FILESYSTEM_ATTRS_WRITE`) and fails on an extended ACL unless `stripacl`; `filesystem.stat` gives `uid`, `gid`,
  `mode` (with the type bits), `acl`, `is_mountpoint`. \[verified: TrueNAS API docs 25.10.5; not in the 25.10.7
  schema export of `.reference/`\]
- Errors: HTTP 4xx/5xx with a JSON body `{code, message, region, path}`. \[verified: OpenAPI\]

## Endpoint or function

All are `GET /v2/<Name>?query` or `POST /v2/<Name>` with a JSON body. \[verified: OpenAPI\]

| Endpoint | Request | Response fields used |
|---|---|---|
| `GET /v2/GetClusterStatus` | — | `nodes[].id` (full node id), `isUp` |
| `GET /v2/GetClusterLayout` | — | `version`, `roles[]` (`id`, `zone`, `capacity`, `tags`), `stagedRoleChanges[]` |
| `POST /v2/UpdateClusterLayout` | `{"roles": [{"id", "zone", "capacity", "tags": []}]}`; capacity in bytes (SI), `null` = gateway; all fields required | staged layout |
| `POST /v2/ApplyClusterLayout` | `{"version": <current + 1>}` (safety check) | `layout`, `message` (do not parse) |
| `GET /v2/ListBuckets` | (`offset`, `limit` optional) | `[{id, globalAliases[], localAliases[]}]` |
| `GET /v2/GetBucketInfo` | `id` or `globalAlias` or `search` | `keys[]`: `accessKeyId`, `name`, `permissions {read, write, owner}`; `quotas {maxSize, maxObjects}` (null when unset) |
| `POST /v2/UpdateBucket?id=<id>` | `{"quotas": {"maxSize": <bytes>, "maxObjects": <n>}}`: both values given, or null to remove (an absent one counts as null); other fields (`websiteAccess`, `corsRules`, `lifecycleRules`) optional, unchanged when absent | bucket info (TASK-070: the size quota only) \[verified: OpenAPI v2.6.0, 2026-12-05\] |
| `POST /v2/CreateBucket` | `{"globalAlias": "<name>"}` | `id` |
| `GET /v2/ListKeys` | — | `[{id, name, expired}]`; names are **not unique** |
| `POST /v2/CreateKey` | `{"name": "<name>"}` (body type `UpdateKeyRequestBody`: `allow`/`deny` `{createBucket}`, `expiration`, `neverExpires`) | `accessKeyId`, `secretAccessKey` |
| `GET /v2/GetKeyInfo` | `id` or `search`, `showSecretKey=true` to get the secret | `accessKeyId`, `secretAccessKey`, `buckets[]` |
| `POST /v2/AllowBucketKey` | `{"bucketId", "accessKeyId", "permissions": {"read": true, "write": true}}`: flags set to true are granted, others unchanged | bucket info |
| `POST /v2/CreateMetadataSnapshot?node=self` | — | `{success: {node: …}, error: {node: msg}}` |

## Request

```http
POST /v2/AllowBucketKey HTTP/1.1
Authorization: Bearer <admin token from /garage>
Content-Type: application/json

{"bucketId": "<64 hex>", "accessKeyId": "GK<24 hex>", "permissions": {"read": true, "write": true}}
```

## Response

`CreateKey` answers the key with its secret (the only time the script sees it; it goes straight to the store):

```json
{"accessKeyId": "GK…", "name": "garage-selftest-a", "secretAccessKey": "<redacted>", "expired": false,
 "permissions": {"createBucket": false}, "buckets": []}
```

## Usage example

```sh
scripts/secrets.py run /garage -- make garage-buckets-plan
```

Not used on purpose: `DeleteBucket`, `DeleteKey`, `DenyBucketKey`, `RemoveBucketAlias`, `RevertClusterLayout`,
`PurgeBlocks` (the script never deletes or revokes; `tests/garage.py` checks the list).

## Metrics (`/metrics`, Prometheus text)

\[verified: monitoring.md\] `cluster_healthy` (all storage nodes connected), `cluster_available` (quorum for all
partitions), `cluster_storage_nodes`, `cluster_storage_nodes_ok`, `cluster_partitions_quorum`,
`garage_local_disk_avail{volume="data|metadata"}` and `garage_local_disk_total` (bytes, of the filesystems
holding the directories; on a ZFS dataset with a quota, the quota), `garage_build_info{version}`,
`api_s3_request_counter{api_endpoint}`, `api_s3_error_counter{api_endpoint,status_code}`,
`block_resync_errored_blocks`. Histograms (`*_duration`) exist and are dropped by our keep-list.

## Configuration of the TrueNAS app (catalog 1.3.0)

\[verified: app template `templates/docker-compose.yaml`, `macros/setup.sh`\]

- A helper container writes `/var/lib/garage/config/garage.toml` at every start with `yq`: `metadata_dir`
  `/var/lib/garage/meta`, `data_dir` `/var/lib/garage/data`, `metadata_snapshots_dir` `/var/lib/garage/snapshots`,
  the four bind addresses on `0.0.0.0:<port>`, `s3_api.s3_region`, `replication_factor`; then each
  `garage.additional_options` entry (`type` string|int|bool, `path` such as `.metadata_fsync`, `value` as a
  string). An option the app already sets cannot be overridden (the render fails).
- `GARAGE_ADMIN_TOKEN` and `GARAGE_RPC_SECRET` are environment variables of the container (form fields
  `admin_token`, `rpc_secret`: 64 lower-case hex characters). The health check is `garage status`.
- Storage: `config`, `metadata`, `data`, `metadata_snapshots`, each `ix_volume` (default) or `host_path`;
  a port with `bind_mode: exposed` is not published on the host (and has no `host_ips`).
- Form schema of the installed catalog: `services/truenas/schemas/garage-1.3.0.json` (from
  `catalog.get_app_details`, TrueNAS 25.10.7).

## Options relied on

- `metadata_auto_snapshot_interval` (since v0.9.4): a snapshot of the metadata database at that interval into
  `metadata_snapshots_dir`; Garage keeps the two most recent. \[verified: configuration.md\]
- `metadata_fsync`: fsync of the metadata database (default false). \[verified: configuration.md\]
- `s3_api.root_domain`: enables virtual-host style `<bucket>.<root_domain>`; path style always works. Needs a
  wildcard DNS name and a certificate that covers it. \[verified: configuration.md\]
- Recovery of a corrupted metadata database on a single node: stop Garage, move `db.lmdb` aside, copy a snapshot
  directory in its place, start, `garage repair -a --yes tables`; changes after the snapshot are lost.
  \[verified: operations/recovering.md\]

## Known limitations

- Key names are not unique: the script refuses to act on a name that two keys share.
- The OpenAPI document calls itself early-stage and may change between versions: re-read it before upgrading
  Garage past v2.6.0.
- Not yet verified against a live call (Garage is not deployed at the time of writing).

## Verification

| Date | Method | Result |
|------|--------|--------|
| 2026-12-04 | read the official OpenAPI document and manual at tag v2.6.0 | endpoint shapes above; `tests/garage.py` fake follows them |
| 2026-12-04 | live call | not verified: Garage not deployed yet (TASK-068 deployment checklist) |
