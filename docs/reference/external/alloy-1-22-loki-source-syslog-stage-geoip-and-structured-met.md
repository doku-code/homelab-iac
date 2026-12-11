---
title: Alloy 1.22 loki.source.syslog, stage.geoip and structured metadata into Loki 3.6
description: 'Alloy 1.22.0: UDP RFC 5424 syslog listener, stage.geoip refuses a missing database, templates and structured metadata; Loki 3.6.11 accepts structured metadata by default (v13 schema).'
published: true
tags:
- api-reference
- current
- reference
- external
- alloy
- loki
- observability
- security
editor: markdown
date: '2026-12-11T00:00:00.000Z'
dateCreated: '2026-12-11T00:00:00.000Z'
---

# Alloy 1.22 loki.source.syslog, stage.geoip and structured metadata into Loki 3.6

> **ID:** REF-alloy-1-22-loki-source-syslog-stage-geoip-and-structured-met · **Type:** api-reference · **Status:** current · **Updated:** 2026-12-11 · **Source:** Homelab/homelab-iac · commit [667ce725ac52](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/667ce725ac52416a85b6138489df1690a4b15d5d/docs/reference/external/alloy-1-22-loki-source-syslog-stage-geoip-and-structured-met.md) · `docs/reference/external/alloy-1-22-loki-source-syslog-stage-geoip-and-structured-met.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/reference/external/alloy-1-22-loki-source-syslog-stage-geoip-and-structured-met.md)

## Purpose

What the firewall log pipeline ([guide](/docs/guides/firewall-log-pipeline), work package #399) relies on in Alloy
1.22.0 and Loki 3.6.11, and what had to be established by running the binary rather than from the documentation.

## Endpoint or function

`loki.source.syslog` (block `listener`), `loki.process` stages `regex`, `template`, `labels`,
`structured_metadata`, `match`, `geoip`, `label_drop`; Loki's `limits_config` \[verified: documentation\].

## Parameters

`loki.source.syslog` → `listener` (<https://grafana.com/docs/alloy/v1.22/reference/components/loki/loki.source.syslog/>) \[verified: documentation\]:

| Name | Default | Used |
|---|---|---|
| `address` | required | `0.0.0.0:5514` |
| `protocol` | `tcp` | `udp` |
| `syslog_format` | `rfc5424` | `rfc5424` (`rfc3164` and an experimental `raw` exist) |
| `use_incoming_timestamp` | `false` | `true`: the message's own time |
| `labels` | `{}` | `job`, `firewall` |
| `label_structured_data`, `use_rfc5424_message` | `false` | unchanged: the log line is the message (MSG) only |
| `rfc5424_allow_empty_msg` | `false` | unchanged: an empty message is dropped by the source |
| `max_message_length` | 8192 | unchanged |
| `udp_queue_size` | 10 | unchanged |

Internal labels `__syslog_message_hostname`, `__syslog_message_app_name`, … are removed before the next component
unless relabelled; the pipeline uses none.

`loki.process` (<https://grafana.com/docs/alloy/v1.22/reference/components/loki/loki.process/>) \[verified: documentation\]:

- `stage.regex`: RE2, every capture group named; with `source` it reads an extracted field; a non-matching
  expression extracts nothing and drops nothing.
- `stage.geoip`: `db` (path), `source`, `db_type` `city` | `asn` | `country`. City sets `geoip_city_name`,
  `geoip_country_name`, `geoip_country_code`, `geoip_continent_*`, `geoip_location_latitude`,
  `geoip_location_longitude`, `geoip_postal_code`, `geoip_timezone`, `geoip_subdivision_*`; ASN sets
  `geoip_autonomous_system_number`, `geoip_autonomous_system_organization`.
- `stage.structured_metadata`: `values` map (name → extracted field); `stage.labels`: `values` map; `stage.match`:
  LogQL selector on the labels, nested stages; `stage.label_drop`: `values` list.
- `stage.template`: Go templates with `ToLower`, `regexMatch` and the other functions listed there.

Loki 3.6.11 `limits_config` (`docs/sources/shared/configuration.md` at tag v3.6.11) \[verified: documentation\]:
`allow_structured_metadata` default **true**, `max_structured_metadata_size` 64KB,
`max_structured_metadata_entries_count` 128; structured metadata needs schema v13 (chunk format v4). Also defaults:
`discover_service_name` (adds a `service_name` stream label from the first of `service`, `app`, …, `job` present:
here `pfsense-filterlog`) and `discover_log_levels` true (adds `detected_level` as structured metadata when a level is
found in the line). The role's `loki.yml.j2` sets none of these: schema v13 TSDB from 2026-01-01, so structured
metadata is accepted; no setting needed. Querying: `{job="pfsense-filterlog"} | src_country_code="SE"` (a label filter
after the selector) \[verified: documentation, "Structured metadata"\].

## Request

Not an HTTP API: Alloy configuration.

## Response

Entries reach `loki.write` with labels and structured metadata; `loki.echo` prints both (`labels=`, `entry=`,
`entry_timestamp=`, `structured_metadata=` as JSON), which is how the local run reads them back.

## Usage example

`services/observability/firewall-log.alloy`.

## Observed behaviour (not in the documentation)

Alloy v1.22.0 (revision 3e1d273) on the workstation, offline, 127.0.0.1 \[observed: project, 2026-12-11\]:

- **A missing `stage.geoip` database fails the whole configuration**: `alloy run` stops with "could not perform the
  initial load successfully". On the observability VM that would stop every metric and log the agent carries. Hence a
  committed placeholder (`ansible/roles/alloy_agent/files/geoip-placeholder/`: a valid, empty MaxMind DB of one node
  whose two records mean "no data", type `GeoLite2-City` / `GeoLite2-ASN`) is copied where no database is, by the role
  and before every start of Alloy; Alloy loads it and its lookups set nothing, with no warning.
- The database is opened when the component is built: a replaced file is read after a restart of Alloy.
- An address the database does not hold sets no field and logs nothing; the entry is unchanged.
- Structured metadata set by one `loki.process` survives the next one (`redact`), which changes only the line.
- Geo values arrive as strings (`src_lat="58.4167"`, `src_asn="29518"`).
- Ansible 2.21's `lookup('ansible.builtin.file')` inserted into the agent template leaves the Go templates' `{{ }}`
  untouched (`tests/pfsense-filterlog.py` compares the rendered configuration with the file).
- `alloy validate <dir|file>` exists in 1.22 and type-checks without starting anything.

## Known limitations

- Not yet run on the observability VM; Loki's acceptance of the metadata is from the documentation and the
  configuration in Git, not a live push (workers do not reach the VM).

## Verification

| Date | Method | Result |
|------|--------|--------|
| 2026-12-11 | read the Alloy 1.22 component pages and Loki 3.6.11's configuration reference | as above |
| 2026-12-11 | `tests/pfsense-filterlog.py --alloy` with MaxMind's test databases and with placeholders | 18 events as modelled, GeoIP fields from the test database, none from the placeholder, 0 warnings |
| 2026-12-11 | `alloy run` with a `stage.geoip` pointing to a missing file | configuration refused |
