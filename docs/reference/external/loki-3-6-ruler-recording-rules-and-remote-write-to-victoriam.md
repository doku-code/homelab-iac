---
title: 'Loki 3.6 ruler: recording rules and remote write to VictoriaMetrics'
description: Loki 3.6.11 ruler.remote_write (clients, enabled), the rule group limit and recording rules, as the firewall metrics use them
published: true
tags:
- api-reference
- current
- reference
- external
- loki
- victoriametrics
- observability
- security
editor: markdown
date: '2026-12-11T00:00:00.000Z'
dateCreated: '2026-12-11T00:00:00.000Z'
---

# Loki 3.6 ruler: recording rules and remote write to VictoriaMetrics

> **ID:** REF-loki-3-6-ruler-recording-rules-and-remote-write-to-victoriam · **Type:** api-reference · **Status:** current · **Updated:** 2026-12-11 · **Source:** Homelab/homelab-iac · commit [6fe0d0cd6175](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/6fe0d0cd6175915f5407b3ec312b714f9e1be575/docs/reference/external/loki-3-6-ruler-recording-rules-and-remote-write-to-victoriam.md) · `docs/reference/external/loki-3-6-ruler-recording-rules-and-remote-write-to-victoriam.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/reference/external/loki-3-6-ruler-recording-rules-and-remote-write-to-victoriam.md)

## Purpose

The Security Operations page reads per-minute counts instead of querying logs every few seconds. Loki's ruler evaluates
recording rules once a minute and writes the results to VictoriaMetrics on the same Compose network
([guide](/docs/guides/firewall-log-pipeline#recorded-metrics), work package #416). Read from Loki 3.6.11's own
configuration reference (`docs/sources/shared/configuration.md`) and rule format
(`vendor/github.com/prometheus/prometheus/model/rulefmt`), tag `v3.6.11`. Not run against a Loki.

## Endpoint or function

`ruler.remote_write` in Loki's configuration — \[verified: source\]

## Parameters

| Name | Type | Default | Used |
|------|------|---------|------|
| `ruler.remote_write.enabled` | bool | `false` | `true` |
| `ruler.remote_write.clients` | map of name to Prometheus `remote_write` client | none | one, `victoria-metrics`, with `url: http://victoria-metrics:8428/api/v1/write` |
| `ruler.remote_write.add_org_id_header` | bool | `true` | `false`: no tenant in a single-node VictoriaMetrics |
| `ruler.remote_write.config_refresh_period` | duration | `10s` | default |
| `ruler.wal.dir` | path | `ruler-wal` | `/var/loki/ruler-wal` (already set for the log alerts); `truncate_frequency` 1h, `min_age` 5m, `max_age` 4h by default |
| `client` (under `remote_write`) | | | deprecated in 3.6, use `clients` |
| rule group `limit` | int | `0` (none) | per group, applied to each rule of it |
| rule group `interval` | duration | the ruler's evaluation interval | `1m` |

A rule file is the Prometheus format: `groups: [{name, interval, limit, rules: [{record, expr, labels}]}]`; `record` is a
metric name (colons allowed), `expr` a LogQL metric query evaluated as an instant query at each tick.

## Request

Rules are read from `ruler.storage.local.directory/<tenant>/` (tenant `fake` while `auth_enabled: false`); the files are
read at start and on the ruler's own refresh. Samples go to the client's URL by Prometheus remote write.

## Response

`GET /loki/api/v1/rules` (with `ruler.enable_api: true`) lists groups, rules, their `health` (`ok` or `err`) and `lastError`.

## Usage example

```yaml
ruler:
  remote_write:
    enabled: true
    add_org_id_header: false
    clients:
      victoria-metrics:
        url: http://victoria-metrics:8428/api/v1/write
```

## Known limitations

- A rule whose result exceeds the group's `limit` has **all** its samples for that evaluation discarded and its health set
  to `err`: a burst leaves a gap, not a partial series \[verified: documentation, "Limiting alerts and recording rule
  samples"\].
- Recording rules evaluate at the tick; a log line that arrives after its minute was evaluated is not counted in it
  \[inferred\].
- The series limit `max_query_series` also applies to the rules' queries \[inferred from the engine\].
- Nothing here was run: names and keys come from the reference; a deployment proves them \[unverified\].

## Verification

Not run against a Loki: \[unverified\]. After deployment, `GET /loki/api/v1/rules` lists the group `pfsense-firewall` with
health `ok`, and `pfsense:firewall_events:count1m` answers on VictoriaMetrics within two minutes
([guide](/docs/guides/firewall-log-pipeline#recorded-metrics)). Offline: `tests/observability.py` renders the Loki
configuration and parses the rules.
