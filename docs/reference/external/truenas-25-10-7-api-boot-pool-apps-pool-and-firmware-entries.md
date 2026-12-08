---
title: 'TrueNAS 25.10.7 API: boot pool, apps pool and firmware entries'
description: Observed behaviour of boot.attach, boot.detach, boot.get_state, app.update, docker.update and filesystem.get on TrueNAS 25.10.7 (2026-12-06/07)
published: true
tags:
- api-reference
- current
- reference
- external
- truenas
editor: markdown
date: '2026-12-07T00:00:00.000Z'
dateCreated: '2026-12-07T00:00:00.000Z'
---

# TrueNAS 25.10.7 API: boot pool, apps pool and firmware entries

> **ID:** REF-truenas-25-10-7-api-boot-pool-apps-pool-and-firmware-entries · **Type:** api-reference · **Status:** current · **Updated:** 2026-12-07 · **Source:** Homelab/homelab-iac · commit [2a40df0d0870](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/2a40df0d0870074cd28ad82e0efc24d19a2b8327/docs/reference/external/truenas-25-10-7-api-boot-pool-apps-pool-and-firmware-entries.md) · `docs/reference/external/truenas-25-10-7-api-boot-pool-apps-pool-and-firmware-entries.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/reference/external/truenas-25-10-7-api-boot-pool-apps-pool-and-firmware-entries.md)

## Purpose

What the boot disk change and the apps move of 2026-12-06/07 showed about calls the repository's tools do not make
(`scripts/truenas-storage.py`, `truenas-apps.py` and `truenas-vms.py` use `pool.query`, `pool.dataset.*`, `app.*` and
`vm.*`). The calls below were made by hand by the lead; none is automated. The procedure that uses them is in the
[TrueNAS guide](/docs/guides/truenas-metrics-alerts-and-apps-as-files#boot-disk-recovery).

## Endpoint or function

JSON-RPC 2.0 over the WebSocket `/api/current`, the transport the repository's TrueNAS tools use. Observed behaviour:

- `boot-pool` is not in `pool.query`'s answer; `boot.get_state` is its own call. The exporter's pool metrics therefore
  do not cover the boot disk. \[observed: project, 2026-12-07\]
- `boot.attach` rewrites the firmware's first boot entry to the new disk's EFI partition at once, before any reboot.
  \[observed: project\]
- `boot.detach` takes the vdev's partition name (for example `sdf3`), not the disk name (`sdf`). \[observed: project\]
- `app.update` leaves a stopped app stopped (changing host paths does not start it). \[observed: project\]
- `docker.update {"pool": "<new pool>", "migrate_applications": true}` moves the apps and removes the old pool's
  `ix-apps` dataset itself. \[observed: project\]
- `filesystem.get` through `core.download` reads the EFI variables under `/sys/firmware/efi/efivars` (how the boot
  entries were checked without a shell). \[observed: project\]

## Parameters

| Name | Type | Required | Description |
|------|------|----------|-------------|
| `boot.detach` device | string | yes | the boot pool vdev's partition name (`sdf3`), not the disk name |
| `docker.update` `pool` | string | yes | the pool that will hold `ix-apps` |
| `docker.update` `migrate_applications` | boolean | no | `true` moves the apps and removes the old `ix-apps` |

## Request

Not kept: the requests name disks by their kernel names and serials.

## Response

Not kept, for the same reason.

## Usage example

The order used on 2026-12-07, by hand: `boot.attach` the SSD → wait for the resilver in `boot.get_state` → reboot
(the firmware already boots the SSD) → `boot.detach` the eUSB module's partition → reboot.

## Known limitations

- Observations from one NAS on one version; revalidate after a TrueNAS upgrade.
- No request or response bodies are kept here (they carry disk identifiers).

## Verification

| Date | Method | Result |
|------|--------|--------|
| 2026-12-07 | live calls by the lead on TrueNAS 25.10.7 during the boot disk change | as above |
