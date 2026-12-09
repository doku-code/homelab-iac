---
title: Plane 1.5.1 on an external S3 store, and Garage v2.6.0's S3 API
description: Which values and variables of plane-ce 1.9.2 and Plane 1.5.1 select an external S3 store, how uploads and downloads reach the browser, and what Garage v2.6.0 supports of what Plane uses
published: true
tags:
- library-reference
- archived
- reference
- external
- plane
- garage
- s3
- minio
editor: markdown
date: '2026-12-08T00:00:00.000Z'
dateCreated: '2026-12-05T00:00:00.000Z'
---

# Plane 1.5.1 on an external S3 store, and Garage v2.6.0's S3 API

> **ID:** REF-plane-external-s3-garage · **Type:** library-reference · **Status:** archived · **Updated:** 2026-12-08 · **Source:** Homelab/homelab-iac · commit [54b4cc0e971c](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/54b4cc0e971cc01b42abde1f04c1f748189d82c7/docs/reference/external/plane-1-5-1-external-s3-and-garage-s3-api.md) · `docs/reference/external/plane-1-5-1-external-s3-and-garage-s3-api.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/reference/external/plane-1-5-1-external-s3-and-garage-s3-api.md)
>
> **Related:** [TASK-071 — Object-storage consolidation: Plane's bundled MinIO and other S3 consumers move to Garage](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-071-object-storage-consolidation-plane-s-bundled-minio-and-other.md) · [TASK-068 — Garage on TrueNAS: s3.doku-lab.net, scoped buckets and keys, compatibility and negative-access tests](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-068-garage-on-truenas-s3-doku-lab-net-scoped-buckets-and-keys-co.md) · [TASK-055 — Plane Community Edition on k3s: deployment, data services, authentication and backups](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-055-plane-community-edition-on-k3s-deployment-data-services-auth.md) · [M023 — P0 storage: backup-pool, Proxmox Backup Server, shared installation media, Garage and centralized data services](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/milestones/M023-p0-storage-backup-pool-proxmox-backup-server-shared-installa.md)

> **Archived (TASK-126).** Plane is decommissioned and its object store with it
> ([Plane's decommissioning](/docs/guides/plane-decommissioning)); the Garage facts below still describe Garage's
> S3 API at v2.6.0.

Labels: \[verified: source\] read in the named source; \[observed: project\] seen in this repository's own run;
\[inferred\]; \[unverified\].

## Purpose

What TASK-071 relied on to move Plane's attachments from the chart's bundled MinIO (Silo) to Garage: the settings
that select the store, the address a browser must reach, and Garage's support for each S3 operation Plane uses.
Implementation: [Plane guide, "Object storage"](/docs/guides/plane#object-storage); Garage side:
[Garage guide](/docs/guides/garage).

Sources, read 2026-12-05:

- Chart plane-ce 1.9.2: the tarball in Helm's local cache (sha256 `d0b1e1f8…c3ce3a5`, the chart `tests/plane.py`
  renders), `templates/config-secrets/doc-store.yaml`, `templates/_helpers.tpl`, `templates/workloads/*.yaml`,
  `templates/ingress-traefik.yaml`, `values.yaml`.
- Plane v1.5.1: `apps/api/plane/settings/storage.py` and `apps/api/pyproject.toml` (tag `v1.5.1`).
- Garage v2.6.0: `src/api/s3/router.rs`, `api_server.rs`, `get.rs`, `post_object.rs` (tag `v2.6.0`, GitHub mirror
  `deuxfleurs-org/garage`; the Forgejo origin refused automated reads), and the S3 compatibility page of the
  reference manual (its table carries no version).

## Usage in this project

`services/plane/object-store.yaml` names the two stores and their Secrets; `values.yaml`'s `doc_store_existingSecret`
selects one: `plane-doc-store` (the bundled MinIO, as before; MinIO and its bucket Job keep reading it in both
positions) or `plane-garage-store` (the variables below for Garage). `make plane-secrets` writes them, and
`plane-objects-mirror` (the mirror's read-only key). `scripts/plane-objects.py` copies and verifies objects, mirrors
Garage to MinIO hourly (`services/plane/mirror`) and puts the bucket's CORS rule; `services/garage/buckets.yaml` holds
the bucket `plane-uploads` and its three keys (Plane's read-write key, a read-only key, an owner-only admin key).

## Key APIs

### Chart plane-ce 1.9.2: what selects the store

| Setting | Effect | Label |
|---|---|---|
| `external_secrets.doc_store_existingSecret` (ours: `plane-doc-store`, `plane-garage-store` after the switch) | the chart renders no doc-store Secret; api, worker, beat-worker, the migrator, the MinIO StatefulSet and the bucket Job all take this Secret with `envFrom` as `{name: <it>, optional: false}` (our patches pin MinIO and the bucket Job to `plane-doc-store` with exactly that entry); it is not part of the chart's rollout checksum, but a changed name changes the pod template, so the Deployments roll | verified: chart |
| `env.aws_access_key`, `aws_secret_access_key`, `aws_region`, `aws_s3_endpoint_url` | used only in the Secret the chart renders itself, i.e. ignored with an existing Secret | verified: chart |
| `minio.local_setup` | `true`: MinIO StatefulSet, Service, PVC, bucket Job and the route `PathPrefix(/<env.docstore_bucket>)` on the app's name to MinIO; `false`: none of them, and `USE_MINIO=0` in a chart-rendered Secret | verified: chart |
| `external_secrets.storage.{secretName,accessKeyIdKey,secretAccessKeyKey}` | explicit `AWS_ACCESS_KEY_ID`/`AWS_SECRET_ACCESS_KEY` env entries (they win over `envFrom`), rendered only when `minio.local_setup` is false | verified: chart |
| `minio.env.minio_endpoint_ssl` | `MINIO_ENDPOINT_SSL` in `plane-app-vars`; read only with `USE_MINIO=1` | verified: chart, Plane |

The repository keeps `minio.local_setup: true` (the bundled store stays defined and running) and selects the store
by the name of the Secret Plane reads. With Argo CD's `prune: false`, `local_setup: false` would orphan the MinIO
objects instead of deleting them \[inferred\]; it belongs to the later retirement change, not to the switch.

### Plane 1.5.1: the variables and the client

| Item | Value | Label |
|---|---|---|
| Variables read | `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_S3_BUCKET_NAME`, `AWS_REGION`, `AWS_S3_ENDPOINT_URL` (or `MINIO_ENDPOINT_URL`), `SIGNED_URL_EXPIRATION` (default 3600), `USE_MINIO`, `MINIO_ENDPOINT_SSL`; `FILE_SIZE_LIMIT` for the upload size | verified: storage.py |
| Client | `boto3.client("s3", region_name=AWS_REGION, endpoint_url=…, config=Config(signature_version="s3v4"))`; no `addressing_style` | verified: storage.py |
| boto3 | `boto3==1.34.96` in `pyproject.toml` (botocore not pinned there) | verified: pyproject. **The botocore version inside the image: unverified** (the addressing below was observed with botocore 1.34.96) |
| `USE_MINIO=1` | endpoint = `<scheme>://<request host>`: presigned URLs point at `https://plane.doku-lab.net/<bucket>/<key>`, served by the chart's `/uploads` route to MinIO | verified: storage.py, chart |
| `USE_MINIO=0` | endpoint = `AWS_S3_ENDPOINT_URL`: presigned URLs point at `https://s3.doku-lab.net/<bucket>/<key>`, **the browser talks to Garage directly** | verified: storage.py |
| Uploads | `generate_presigned_post`: fields `Content-Type`, `key`; conditions `{"bucket"}`, `["content-length-range", 1, size]`, `{"Content-Type"}`, `{"key"}` (or `["starts-with", "$key", …]` for `${filename}`) | verified: storage.py |
| Downloads | `generate_presigned_url("get_object")` with `ResponseContentDisposition` (inline only for its safe MIME types, else attachment) and `ResponseContentType` | verified: storage.py |
| Server side | `head_object` (upload confirmation), `copy_object`, `upload_fileobj` with `ContentType` (exports), deletes; `default_acl = None`: no canned ACL anywhere | verified: storage.py |
| Addressing | with botocore 1.34.96, endpoint `https://s3.doku-lab.net` and region `garage`: presigned GET, presigned POST, HeadObject and CopyObject all go to `https://s3.doku-lab.net/plane-uploads/<key>` (path style) with scope `<date>/garage/s3/aws4_request` | observed: offline run of boto3 1.34.96, 2026-12-05 |
| Stored references | `url()` returns the object name: the database keeps keys, not the bucket or an address, so a different bucket name on Garage needs no data change | inferred: storage.py (the functional check opens an existing attachment) |

### Garage v2.6.0: what Plane uses

| Operation | Garage | Label |
|---|---|---|
| Signature V4, presigned URLs | implemented; V2 missing | verified: compatibility page |
| PostObject (presigned POST) | implemented, own handler, needs **write** on the bucket; policy conditions: exact match, `eq`, `starts-with`, `content-length-range` on bucket, key and Content-Type; a form field without a matching condition is refused; default answer 204 | verified: post_object.rs |
| GetObject overrides | `response-content-disposition` and `response-content-type` honoured on a full GET (not on a ranged one) | verified: get.rs |
| HeadObject, CopyObject, PutObject, DeleteObject, ListObjectsV2, multipart | implemented | verified: compatibility page |
| CORS | `PutBucketCors`/`GetBucketCors`/`DeleteBucketCors` implemented and need the **owner** permission; the preflight (`OPTIONS`) is answered from the bucket's rules before any authentication; CORS headers are added to successful answers, PostObject's included | verified: router.rs, api_server.rs, post_object.rs |
| ACLs, bucket policies | none (`PutObjectAcl`, `PutBucketPolicy` missing; per-key, per-bucket permissions instead); Plane sends no ACL | verified: compatibility page, storage.py |
| Versioning | none | verified: compatibility page |
| Multipart ETags | an implementation's own: not comparable across stores, so `verify` reads the content | inferred |
| Single-part ETag | the MD5 of the content (as on MinIO), which `plane-objects.py` compares cheaply; if it were not, equal ETags would simply never match across stores and the tool would read both objects, so nothing depends on it being true | inferred |
| Region | requests signed for `garage` (the app's `s3_region`) work: the self-test passed 14/14 | observed: TASK-068. **Whether Garage refuses a request signed for another region: unverified** |
| Permissions | `read`, `write`, `owner` per key and bucket; bucket settings (CORS, website, lifecycle) need `owner`, which can also delete the empty bucket; hence no runtime key is owner | verified: router.rs (authorization per endpoint) |

## Gotchas

- **The browser needs Garage.** With an external store Plane hands out URLs on the endpoint, so every user's browser
  must reach `https://s3.doku-lab.net`: it exists (edge pair, `lan_only`, TLS by the edge's `*.doku-lab.net`
  certificate, DNS on both resolvers: TASK-068) and has the same audience as Plane (LAN only). The edge's Traefik
  keeps the `Host` header (the signature covers it) and sets no body limit \[inferred: read in
  `ansible/roles/edge_proxy`'s templates, not observed with a signed request through the edge\].
- **Plane's Content-Security-Policy: unverified.** If Plane's web app sends one (a header or an HTML meta tag), its
  `connect-src` and `img-src` must admit `https://s3.doku-lab.net`, or the browser blocks uploads and images. The
  guide's step 8b reads both before the switch.
- **The api pods must reach Garage: unverified.** Server-side calls (`head_object` on upload confirmation,
  `copy_object`, exports) go from the api and worker pods to `https://s3.doku-lab.net`: the pods must resolve the
  name, trust the edge's certificate and pass the edge's LAN-only rule as the cluster's SNAT presents them. The
  guide's step 8b makes one HTTPS request from an api pod (expected HTTP 403).
- **CORS is required** for the uploads (a cross-origin form POST from `plane.doku-lab.net`) and for any download
  the web client fetches by script: presigned POST, GET and HEAD (Plane's browser sends no PUT). Only an owner key
  may set it: the bucket's admin key, owner alone, used for that only; Plane's own key is read and write.
- **`AWS_REGION` must be `garage`**: without it boto3 signs for `us-east-1`.
- **Same-origin alternative rejected**: keeping `USE_MINIO=1` and routing `/uploads` on Plane's name to Garage would
  make Traefik in k3s the front door of a backend outside k3s and require Garage to accept signatures for Plane's
  host; ADR-020's one-front-door rule and the per-consumer bucket naming argue against it.

## Verification

| Date | Method | Result |
|------|--------|--------|
| 2026-12-05 | chart 1.9.2 templates read from the cached tarball; `tests/plane.py` renders it with both Secrets | as above |
| 2026-12-05 | Plane v1.5.1 `storage.py` and `pyproject.toml` read at the tag | as above |
| 2026-12-05 | boto3 1.34.96 / botocore 1.34.96 in a scratch environment: URLs and signing scope printed for the endpoint and region | path style, region garage |
| 2026-12-05 | Garage v2.6.0 sources read at the tag (GitHub mirror) | as above |
| not yet | a browser upload and download against Garage through Plane | the lead's functional check (Plane guide, step 11) |
| not yet | the api pod's HTTPS request to Garage and Plane's CSP | the guide's step 8b |
| 2026-12-05 | AWS's published Signature V4 examples for S3 (GET Object, PUT Object) against the signing code both tools share | match (`tests/plane-objects.py`, `tests/garage.py`) |
