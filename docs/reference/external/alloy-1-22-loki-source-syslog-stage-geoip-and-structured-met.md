---
title: Alloy 1.22 loki.source.syslog, stage.geoip and structured metadata into Loki 3.6
description: 'Alloy 1.22.0: UDP RFC 5424 syslog listener, routed by app name through relabel rules; stage.geoip refuses a missing database, reads DB-IP Lite; structured metadata into Loki 3.6.11.'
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

> **ID:** REF-alloy-1-22-loki-source-syslog-stage-geoip-and-structured-met · **Type:** api-reference · **Status:** current · **Updated:** 2026-12-11 · **Source:** Homelab/homelab-iac · commit [3a91b14ea5f8](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/3a91b14ea5f85c1444645b1978cfbe60538fb309/docs/reference/external/alloy-1-22-loki-source-syslog-stage-geoip-and-structured-met.md) · `docs/reference/external/alloy-1-22-loki-source-syslog-stage-geoip-and-structured-met.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/reference/external/alloy-1-22-loki-source-syslog-stage-geoip-and-structured-met.md)

## Purpose

What the firewall log pipeline ([guide](/docs/guides/firewall-log-pipeline), work packages #399, #406 and #415)
relies on in Alloy 1.22.0 and Loki 3.6.11, and what had to be established by running the binary rather than from the
documentation.

## Endpoint or function

`loki.source.syslog` (block `listener`, argument `relabel_rules`), `loki.relabel` (its `rules` export and as a
router with `action = "keep"`), `loki.process` stages `regex`, `template`, `labels`,
`structured_metadata`, `match`, `geoip`, `label_drop`; Loki's `limits_config` \[verified: documentation\].

## Parameters

`loki.source.syslog` → `listener` (<https://grafana.com/docs/alloy/v1.22/reference/components/loki/loki.source.syslog/>) \[verified: documentation\]:

| Name | Default | Used |
|---|---|---|
| `address` | required | `0.0.0.0:5514` |
| `protocol` | `tcp` | `udp` |
| `syslog_format` | `rfc5424` | `rfc5424` (`rfc3164` and an experimental `raw` exist) |
| `use_incoming_timestamp` | `false` | `true`: the message's own time |
| `labels` | `{}` | `firewall` (the job is set by the relabel rules, #415) |
| `label_structured_data`, `use_rfc5424_message` | `false` | unchanged: the log line is the message (MSG) only |
| `rfc5424_allow_empty_msg` | `false` | unchanged: an empty message is dropped by the source |
| `max_message_length` | 8192 | unchanged |
| `udp_queue_size` | 10 | unchanged |

Internal labels `__syslog_message_hostname`, `__syslog_message_app_name`, `__syslog_message_severity`,
`__syslog_message_facility`, `__syslog_message_proc_id`, `__syslog_message_msg_id` and the others listed there, and
`__syslog_connection_ip_address`, `__syslog_connection_hostname`, are visible only to the component's `relabel_rules` (a component argument, next to
`forward_to`, taking `loki.relabel.<name>.rules`) and removed before the next component unless relabelled into a
label \[verified: documentation\]. The pipeline reads the application name and the severity there.

`loki.relabel` (<https://grafana.com/docs/alloy/v1.22/reference/components/loki/loki.relabel/>) \[verified:
documentation\]: Prometheus relabelling on log entries' labels. A `rule` has `source_labels` (joined by `separator`,
default `;`), `regex` (RE2, default `(.*)`), `target_label`, `replacement` (default `$1`) and `action` (`replace` by
default, `keep`, `drop`, `labelmap`, …). The page does not say the regex is anchored; it is (Prometheus' relabelling,
observed below). Exports `rules` for a source's `relabel_rules` and a `receiver`;
with `forward_to = []` it only serves its rules.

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
- **DB-IP Lite works with `stage.geoip` unchanged** (work package #406; files of 2026-12, `dbip-city-lite` 125 MB with
  `database_type` `DBIP-City-Lite`, `dbip-asn-lite` 9.7 MB with `DBIP-ASN-Lite (compat=GeoLite2-ASN)`): `db_type =
  "city"` and `"asn"` read them with GeoLite2's record paths, and all seven fields the pipeline extracts are set for
  IPv4 and IPv6 sources (country code, country, city, latitude, longitude, AS number, AS organization; for example
  1.1.1.1 → AU, Sydney, AS13335; 2606:4700:4700::1111 → CA, Montreal, AS13335). No warning, no other configuration.
- **Routing by application name** (work package #415): the source's `relabel_rules` see `__syslog_message_app_name`
  and `__syslog_message_severity`; a rule `regex = "filterlog"` matches the name exactly (not `Filterlog`,
  `filterlogd`, `xfilterlog`); a message with the nil application name (`-`) has no `__syslog_message_app_name` label,
  so a rule on it reads "" (`regex = ".*"` matches, `"(.+)"` does not). The severity's values are `emergency`, `alert`,
  `critical`, `error`, `warning`, `notice`, `informational`, `debug` for priorities 0 to 7 (all eight sent). A source
  with two `forward_to` receivers sends every entry to both; a `loki.relabel` with one `keep` rule passes only its
  share, and a replace rule whose regex does not match leaves the target label as it was.
- A label set by relabelling is in `loki.process`'s extracted map: `stage.structured_metadata { values = {app_name =
  ""} }` turns it into metadata and `stage.label_drop` removes the label.
- Alloy's Go reader is lenient about the MaxMind DB metadata's integer types (it loaded a placeholder whose
  `ip_version`, `record_size` and `build_epoch` were uint32); libmaxminddb 1.12 (`mmdblookup`) refuses such a file
  ("invalid metadata"). The committed placeholders now use the spec's types (uint16, uint64) and both read them.

## Known limitations

- Not yet run on the observability VM; Loki's acceptance of the metadata is from the documentation and the
  configuration in Git, not a live push (workers do not reach the VM).

## Verification

| Date | Method | Result |
|------|--------|--------|
| 2026-12-11 | read the Alloy 1.22 component pages and Loki 3.6.11's configuration reference | as above |
| 2026-12-11 | `tests/pfsense-filterlog.py --alloy` with MaxMind's test databases and with placeholders | 18 events as modelled, GeoIP fields from the test database, none from the placeholder, 0 warnings |
| 2026-12-11 | `alloy run` with a `stage.geoip` pointing to a missing file | configuration refused |
| 2026-12-11 | `tests/pfsense-filterlog.py --alloy` with DB-IP Lite City and ASN 2026-12, two IPv4 and two IPv6 public sources | 22 entries as modelled, all seven GeoIP fields for each address, 0 warnings |
| 2026-12-11 | `mmdblookup` 1.12.2 on the DB-IP files and the placeholders | DB-IP: answers, build time 2026-12-01; old placeholders refused, re-encoded ones read |
| 2026-12-11 | read the Alloy 1.22 `loki.source.syslog` (internal labels, `relabel_rules`) and `loki.relabel` pages | as above |
| 2026-12-11 | `tests/pfsense-filterlog.py --alloy` after the route (#415), with the placeholders and with DB-IP Lite 2026-12 | 45 (49 with four public sources) entries as modelled: the firewall events unchanged, 27 lines of other programs under `job="pfsense-system"` with program, level and `app_name`, all eight severities, all seven GeoIP fields for each public source, 0 warnings |
