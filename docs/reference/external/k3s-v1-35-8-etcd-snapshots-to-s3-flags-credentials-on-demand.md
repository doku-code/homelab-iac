---
id: REF-k3s-v1-35-8-etcd-snapshots-to-s3-flags-credentials-on-demand
title: "k3s v1.35.8 etcd snapshots to S3: flags, credentials, on-demand save, restore, ETCDSnapshotFile"
summary: "The etcd-s3 options of k3s v1.35.8+k3s1 as used for Garage (#723): flag names and defaults, credentials from the environment, on-demand save without restart, listing, cluster-reset restore, and the ETCDSnapshotFile record"
type: cli-reference
status: current
importance: 3
technology: k3s (embedded etcd), its etcd-snapshot subcommand and server options
version: "k3s v1.35.8+k3s1 (the role's pin); ETCDSnapshotFile types read on k3s-io/api main"
source: https://docs.k3s.io/cli/etcd-snapshot
source_authority: official
verified: 2026-12-23
created: 2026-12-23
updated: 2026-12-23
tags: [reference, external, cli, k3s, etcd, s3, garage, backup, restore]
related_tasks: []
related_milestones: []
related_implementations: [ansible/roles/k3s/templates/config.yaml.j2, ansible/playbooks/k3s-etcd-snapshot-s3-check.yml, services/observability/kube-state-metrics-etcd-snapshots.yaml]
---

<!--
CLI reference: commands, flags and output formats of an external tool the project drives.
Label statements: [verified: source], [observed: project], [inferred], [unverified].
-->

# k3s v1.35.8 etcd snapshots to S3: flags, credentials, on-demand save, restore, ETCDSnapshotFile

## Purpose

What the copy of `doku-lab`'s etcd snapshots to Garage relies on
([design](../../architecture/backup-and-recovery.md#k3s-etcd-snapshots-in-garage)). The same options work in
`/etc/rancher/k3s/config.yaml` (without the leading `--`) and on the `k3s etcd-snapshot` command line.

## Commands

| Option or command | Purpose | Notes |
|---------|---------|-------|
| `etcd-s3` | upload each snapshot to S3 as well | the local copy is kept as before [verified: docs.k3s.io] |
| `etcd-s3-endpoint` | S3 host | a host, **no scheme**; default `s3.amazonaws.com`; HTTPS unless `etcd-s3-insecure` [verified: docs.k3s.io] |
| `etcd-s3-bucket`, `etcd-s3-folder` | bucket and prefix | the folder is the object key's prefix [verified: docs.k3s.io] |
| `etcd-s3-region` | signing region | default `us-east-1`; Garage needs `garage` [verified: docs.k3s.io] |
| `etcd-s3-bucket-lookup-type` | `auto`, `dns` or `path` | Garage serves path style only [verified: docs.k3s.io] |
| `etcd-s3-retention` | snapshots kept in S3 | defaults to `etcd-snapshot-retention`; counted per bucket and folder, for the whole cluster, so set it to servers × snapshots per server [verified: docs.k3s.io] |
| `etcd-s3-timeout` | upload timeout | default 5m [verified: docs.k3s.io] |
| `etcd-s3-access-key`, `etcd-s3-secret-key` | credentials | also read from `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY` (and `AWS_SESSION_TOKEN`) in k3s's environment, so they need not be on a command line [verified: docs.k3s.io] |
| `etcd-snapshot-restrictions` | which options an on-demand snapshot may override | only from v1.35.10+k3s1, unrestricted by default; v1.35.8 does not have it [verified: docs.k3s.io] |
| `k3s etcd-snapshot save --name N` + S3 options | on-demand snapshot, uploaded | no configuration change, no restart; named `N-<node>-<unix time>`; not pruned by the schedule [verified: docs.k3s.io] |
| `k3s etcd-snapshot ls` + S3 options | list local and S3 snapshots | S3 entries show `s3://<bucket>/<folder>/<name>` [verified: docs.k3s.io] |
| `k3s etcd-snapshot delete NAME` + S3 options | delete a snapshot | for the on-demand ones: a later `save` with the same `--name` prunes them to the retention (five; read in the v1.35.8 source), no schedule does |
| `k3s server --cluster-reset --cluster-reset-restore-path=P` | restore | stop k3s on every server first. With S3 options P is the snapshot's name in the bucket; with `--etcd-s3=false` P is a local file's full path. Then remove `/var/lib/rancher/k3s/server/db` on the other servers and start them. The cluster token must be the one the snapshot was taken with [verified: docs.k3s.io] |

`ETCDSnapshotFile` (`k3s.cattle.io/v1`, cluster-scoped): k3s's record of every snapshot, local or in S3
[verified: k3s-io/api main, `k3s.cattle.io/v1/types.go`]:

| Field | Content |
|---|---|
| `spec.snapshotName`, `spec.nodeName`, `spec.location` | name, node, `file://…` or `s3://…` |
| `spec.s3` | `endpoint`, `endpointCA`, `skipSSLVerify`, `bucket`, `bucketLookup`, `region`, `prefix`, `insecure`; **no credential field** |
| `status.size`, `status.creationTime`, `status.readyToUse` | size, time (RFC 3339), ready |
| `status.error.time`, `status.error.message` | a failed snapshot or upload |

## Usage example

```sh
# on one server, the key in the environment only
AWS_ACCESS_KEY_ID=… AWS_SECRET_ACCESS_KEY=… k3s etcd-snapshot save --name s3-check --etcd-s3 \
  --etcd-s3-endpoint=s3.doku-lab.net --etcd-s3-bucket=k3s-etcd-snapshots --etcd-s3-folder=doku-lab \
  --etcd-s3-region=garage --etcd-s3-bucket-lookup-type=path
```

## Known limitations

- `etcd-s3-retention` is cluster-wide: each server prunes the same folder down to that count. A count per server
  would keep too few. [verified: docs.k3s.io]
- Whether uploads of about 30 MiB go in parts (an ETag that is not an MD5) is unverified. `make garage-restore-exercise`
  reads such an object whole but skips its MD5 check. [unverified]
- The ETCDSnapshotFile fields were read on k3s-io/api's main branch, not on the tag that v1.35.8 vendors.
  [unverified for v1.35.8]

## Verification

| Date | Method | Result |
|------|--------|--------|
| 2026-12-23 | read docs.k3s.io (etcd-snapshot CLI, server options) and k3s-io/api `types.go` | options and fields above |
| 2026-12-23 | `tests/k3s-cluster.py` renders the role's template | the nine `etcd-s3` lines as above when on, none when off |
