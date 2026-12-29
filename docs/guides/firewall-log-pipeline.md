---
title: Firewall log pipeline
description: 'pfSense logs into Loki via the observability VM''s Alloy: firewall events (contract, DB-IP Lite GeoIP, alerts, the per-minute metrics Loki records) and other programs'' lines as a second stream; pfSense settings, troubleshooting, rollback.'
published: true
tags:
- guide
- current
- observability
- loki
- alloy
- pfsense
- security
- geoip
editor: markdown
date: '2026-12-11T00:00:00.000Z'
dateCreated: '2026-12-11T00:00:00.000Z'
---

# Firewall log pipeline

> **ID:** GUIDE-firewall-log-pipeline · **Type:** guide · **Status:** current · **Updated:** 2026-12-11 · **Source:** Homelab/homelab-iac · commit [47252693dc06](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/47252693dc06fc9833037c2e0f0007a522e00d35/docs/guides/firewall-log-pipeline.md) · `docs/guides/firewall-log-pipeline.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/guides/firewall-log-pipeline.md)
>
> **Related:** [ADR-020: recovery-critical services on their own guests outside k3s, behind an edge proxy pair](/docs/decisions/adr-020-recovery-critical-services-run-on-their-own-guests-outside-k) · [Loki 3.6 ruler: recording rules and remote write to VictoriaMetrics](/docs/reference/external/loki-3-6-ruler-recording-rules-and-remote-write-to-victoriam) · [Alloy 1.22 loki.source.syslog, stage.geoip and structured metadata into Loki 3.6](/docs/reference/external/alloy-1-22-loki-source-syslog-stage-geoip-and-structured-met) · [pfSense 2.9 filterlog format and remote logging](/docs/reference/external/pfsense-2-9-filterlog-format-and-remote-logging) · [Tracing a failed request](/docs/guides/tracing-a-failed-request)

pfSense's firewall events (`filterlog`) reach Loki through the Alloy agent that already runs on the observability VM
(`infra-observability-01`), parsed and enriched with a local GeoIP database there. The same listener takes pfSense's
other programs (system, authentication, gateway monitor, DHCP, DNS resolver, NTP, VPN) as a second stream,
`job="pfsense-system"`, kept apart so they never count as firewall events. No new service, nothing installed on
pfSense, no source address sent to any outside lookup. Work packages #398 (programme, field contract) and #399 (this
pipeline), #406 (DB-IP Lite as its GeoIP source), #415 (the second stream); the dashboards and alerts are #400, #402
and #403.

## Data flow

```
pfSense (LAN address) ──UDP 5514, syslog RFC 5424──▶ infra-observability-01
  nftables input: udp dport 5514 from pfSense's LAN address on the LAN interface, rate-limited, nothing else
  Alloy (systemd, role alloy_agent): loki.source.syslog "pfsense"
    relabel_rules loki.relabel "pfsense_route": job from the application name (exactly filterlog or not),
                  program and level for the second stream only
    ├▶ loki.relabel "pfsense_filterlog_only" (keeps job="pfsense-filterlog")
    │   └▶ loki.process "pfsense_filterlog": parse → labels → structured metadata → GeoIP (public sources)
    └▶ loki.relabel "pfsense_system_only" (keeps job="pfsense-system")
        └▶ loki.process "pfsense_system": app_name to structured metadata
  both └▶ loki.process "redact" (shared redaction, redaction.alloy) └▶ Loki 127.0.0.1:3100
```

- Configuration: [`services/observability/firewall-log.alloy`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/observability/firewall-log.alloy),
  appended to the agent's configuration on the observability VM only (`config.alloy.j2`, after
  `infrastructure.alloy`). Like everything there it does not depend on k3s.
- Receiver: UDP only (pfSense's syslog daemon sends nothing else), port 5514 (Alloy is not root). The port is written
  in the Alloy file and in `observability_firewall_log_port` (role `observability`), the sender in
  `observability_firewall_log_source` (pfSense's LAN address); `tests/pfsense-filterlog.py` keeps them equal. The rule
  also caps the rate (`observability_firewall_log_rate`, 200 datagrams a second with a burst of 400, against about 15
  events a minute measured); above it datagrams fall to the input policy and are dropped. The limit is one bucket for
  the source address: a forged flood with pfSense's address uses it up, and genuine events are then dropped with it.
- **The rule checks an address; it does not authenticate the sender.** UDP syslog carries no proof of origin: any host
  on the LAN can send datagrams with pfSense's source address. The pipeline is built for that: every stream label comes
  from a fixed list (an unknown interface or protocol becomes `other`), so forged datagrams cannot multiply streams, and
  the rate limit caps their volume (at the price above). A forged event still reads like a real one in Loki.
- Retention and limits are Loki's for everything (168 h, 8 MB/s, 5000 streams): about 21,000 firewall lines a day
  (3.9 MB) were measured on 2026-12-11; the other programs add a few hundred to about a thousand a day (read on
  pfSense) once enabled. The stream count is an estimate, not a measurement: a few dozen combinations of the
  labels below are expected, and the fixed lists bound it to 541 at most: 3 interface and zone pairs (`re0`/`wan`,
  `igc0`/`internal`, `other`/`internal`) × 3 actions × 2 directions × 2 IP versions × 15 protocols = 540, plus the
  `parse="failed"` stream.

## Field contract

Defined by the pipeline, read by the dashboards; a change is recorded on work package #398 first.

| Kind | Name | Values |
|---|---|---|
| stream label | `job` | `pfsense-filterlog` |
| stream label | `firewall` | `pfsense` |
| stream label | `interface` | `re0`, `igc0` (pfSense's interfaces on 2026-12-11), anything else `other`; the list and the WAN are one template of the Alloy file |
| stream label | `zone` | `wan` for `re0`, else `internal` |
| stream label | `action` | `pass`, `block` (pfSense's documented actions; observed: `block` only), `reject` (pf's, never observed here); anything else fails the line |
| stream label | `direction` | `in`, `out` |
| stream label | `ip_version` | `4`, `6` |
| stream label | `protocol` | lower case, from a fixed list: `tcp`, `udp`, `icmp`, `icmpv6`, `igmp`, `gre`, `esp`, `ah`, `sctp`, `carp`, `pfsync`, `ipv6`, `ipencap`, `options`; anything else `other` (observed: tcp, udp, icmp, igmp) |
| stream label | `parse` | `ok`, `failed` |
| stream label | `redaction` | the fingerprint of the shared redaction, added by `loki.process "redact"` to every line it forwards (alert RedactionOutdated) |
| structured metadata | `src_ip`, `src_port`, `dst_ip`, `dst_port` | ports for TCP and UDP only |
| structured metadata | `rule` | the rule's tracker id (stable across reordering) |
| structured metadata | `tcp_flags` | TCP only, as pfSense writes them (`S`, `SA`, `RA`, …) |
| structured metadata | `src_country_code`, `src_country`, `src_city`, `src_lat`, `src_lon`, `src_asn`, `src_as_org` | only for a public source address the database holds |

- The log line is pfSense's message as sent (the filterlog CSV); the timestamp is the event's own (RFC 3339 with
  microseconds from pfSense).
- A line that does not parse is kept with `parse="failed"` and only `job`, `firewall`, `parse` (and `redaction`): no
  partial label, no metadata. The raw interface and protocol names stay in the line when the label says `other`. An empty message is dropped by the syslog source (it holds no event).
- Never a label: an address, a port, a coordinate, a city, an AS. Loki itself also adds `service_name`
  (= `pfsense-filterlog`, from `job`) and possibly `detected_level`, as for every stream (its defaults).
- Only a line whose RFC 5424 application name is exactly `filterlog` gets `job="pfsense-filterlog"` (case, prefix,
  suffix and a missing name all go to the second stream): `parse="failed"` means a firewall event the pipeline could
  not read, never another program's line.
- Query examples: `{job="pfsense-filterlog", zone="wan", action="block"}`;
  `sum by (src_country_code) (count_over_time({job="pfsense-filterlog", zone="wan"} | src_country_code!="" [1h]))`;
  `{job="pfsense-filterlog", parse="failed"}` for lines the pipeline could not read.

Parsing follows pfSense's documented field order ([reference](/docs/reference/external/pfsense-2-9-filterlog-format-and-remote-logging)):
the common part, then the IPv4 or IPv6 part (which one is checked against the line's IP version), then for TCP and
UDP the ports (and TCP flags). ICMP, IGMP, GRE, CARP and other protocols have no ports and parse as `ok` without them.
Seen in the site's own log on 2026-12-11: IPv4 blocks only (TCP, UDP, ICMP, IGMP) on `re0` and `igc0`. Built from the
documentation alone and never observed here: IPv6 lines, the `ICMPv6` spelling, `pass` and `reject` events, GRE; the
fixtures mark them `observed_here: false`.

## Second stream: pfSense's other programs

Every line whose application name is not `filterlog` (#415). The route is the syslog source's relabel rules, which
alone see the source's internal labels (`__syslog_message_app_name`, `__syslog_message_severity`); two routers then
keep one job each, so the firewall events' process never sees these lines and its stages are unchanged.

| Kind | Name | Values |
|---|---|---|
| stream label | `job` | `pfsense-system` |
| stream label | `firewall` | `pfsense` |
| stream label | `program` | the application name when it is one of a fixed list: `sshd`, `sshguard`, `php-fpm`, `php`, `php-cgi`, `rc.gateway_alarm`, `dpinger`, `dhcpd`, `dhcpleases`, `dhclient`, `dhcp6c`, `kea-dhcp4`, `kea-dhcp6`, `radvd`, `rtsold`, `unbound`, `ntpd`, `nginx`, `kernel`, `syslogd`, `cron`, `devd`, `check_reload_status`, `login`, `sudo`, `openvpn`, `charon`, `wireguard`; anything else (or none) `other` |
| stream label | `level` | the syslog severity's name: `emergency`, `alert`, `critical`, `error`, `warning`, `notice`, `informational`, `debug` |
| stream label | `redaction` | as for the firewall events |
| structured metadata | `app_name` | the application name as sent (absent when pfSense sent none); for `program="other"` the only place it is kept |

- The log line is the program's message as sent (without the syslog header); the timestamp is the event's own.
  Nothing from the message becomes a label or metadata: no parsing, no GeoIP.
- Bounded like the firewall events against forged datagrams: 29 program values × 8 levels = 232 streams at most;
  a few dozen are expected. Loki adds `service_name` (= `pfsense-system`).
- Through the same shared redaction as every line. It removes credentials (a password or token in a line), not
  people's data: what the categories below hold stays in Loki for the retention (168 h), readable by whoever reads Loki.

What each category holds (pfSense's *Remote Syslog Contents*; read on pfSense on 2026-12-11):

| Category | Programs | Holds |
|---|---|---|
| System Events | `kernel`, `syslogd`, `cron`, `devd`, `check_reload_status`, `php-fpm`, `php`, `nginx` | the system log; the web interface's configuration changes (`Configuration Change: <user>@<address>`) |
| General Authentication Events | `sshd`, `sshguard`, `php-fpm`, `login`, `sudo` | **user names and source addresses** of every sign-in, accepted or failed, over SSH and the web interface; sshguard's blocked attackers |
| Gateway Monitor Events | `dpinger`, `rc.gateway_alarm` | gateway latency and loss alarms (the WAN gateway's address) |
| DHCP Events | `dhcpd`, `dhcpleases`, `dhclient`, `dhcp6c`, `kea-dhcp4`, `kea-dhcp6` | **the household's device names and MAC addresses** with their leased addresses |
| DNS Events | `unbound` | the resolver's own state; the queried names only if query logging is enabled in its settings (it is not) |
| Network Time Protocol Events | `ntpd` | clock synchronisation |
| VPN Events | `openvpn`, `charon` (IPsec), `wireguard` | no VPN runs today; tunnel peers' addresses and user names once one does |

Queries (Grafana Explore, Loki):

- Sign-ins, accepted and failed: `{job="pfsense-system", program=~"sshd|php-fpm"} |~ "Accepted|Failed password|Invalid user|Successful login|authentication error"`.
- Failed sign-ins per hour: `sum(count_over_time({job="pfsense-system", program=~"sshd|php-fpm"} |~ "Failed password|Invalid user|authentication error" [1h]))`.
- Configuration changes: `{job="pfsense-system", program="php-fpm"} |= "Configuration Change"`.
- Gateway alarms: `{job="pfsense-system", program=~"dpinger|rc.gateway_alarm"} |~ "(?i)alarm"`.
- sshguard's blocks: `{job="pfsense-system", program="sshguard"}`.
- What arrives under `other`: `sum by (app_name) (count_over_time({job="pfsense-system", program="other"} [1d]))`;
  a program seen there often belongs in the list (a change to the Alloy file and its test).
- Errors and worse: `{job="pfsense-system", level=~"emergency|alert|critical|error"}`.

## GeoIP

- Looked up: the source address of a parsed event, if public. Never looked up: private (10/8, 172.16/12,
  192.168/16), loopback, link-local, shared (100.64/10), benchmark (198.18/15), 192.0.0/24, multicast, reserved,
  0/8, and IPv6 unspecified, loopback, unique local, link-local, multicast, IPv4-mapped. Documentation ranges are
  looked up on purpose (no database holds them; the tests use them as "public without an answer").
- Alloy's own `stage.geoip` (city, then ASN) reads `/var/lib/alloy-geoip/city.mmdb` and `asn.mmdb` on the VM; every
  lookup is local, no address leaves the site.
- The databases are **DB-IP Lite** City and ASN (the operator's decision on #401, work package #406), licence CC BY 4.0:
  **[IP Geolocation by DB-IP](https://db-ip.com)**. The attribution is shown directly under the map of both Security
  dashboards ([security dashboards guide](/docs/guides/security-dashboards)).
- What DB-IP Lite provides, checked with Alloy 1.22.0 and the 2026-12 files for IPv4 and IPv6 sources: all seven
  fields. City Lite: `src_country_code`, `src_country`, `src_city`, `src_lat`, `src_lon`; ASN Lite: `src_asn`,
  `src_as_org`. The record paths are GeoLite2's (DB-IP's ASN Lite declares itself `DBIP-ASN-Lite (compat=GeoLite2-ASN)`),
  so the Alloy file is the same for both sources. Locations are approximate (city level at best; an anycast address
  shows one of its sites).
- An address the database does not hold, or a placeholder database, sets no GeoIP field; the event is unchanged.

### Database lifecycle (role `alloy_agent`, observability VM only)

| Piece | Where | What |
|---|---|---|
| placeholders | `files/geoip-placeholder/{city,asn}.mmdb` → `/usr/local/share/alloy-geoip/` | committed empty databases (247 and 246 bytes, metadata in the MaxMind DB spec's types so that libmaxminddb reads them too); copied to the database path only where no file is, by the role (`force: false`) and by `alloy-geoip ensure` |
| `alloy-geoip` | `/usr/local/libexec/alloy-geoip` (`files/alloy-geoip.sh`, bash) | `ensure`: the placeholder where a file is missing; `update`: download, validate, install on change, expire (GeoLite2 only), restart Alloy on change, write the metrics |
| tools | `curl`, `mmdb-bin` (Debian 13 main, installed by the role) | download; `mmdblookup` (libmaxminddb) for the validation lookups and the build time |
| settings | `/etc/alloy-geoip/source.env` (0644, no secret; the unit's `EnvironmentFile`) | source, URLs, caps, minimum sizes, check addresses, expiry, metrics directory (`templates/alloy-geoip.env.j2`) |
| credential | `/etc/alloy-geoip/maxmind` (root, 0600), only for `maxmind` | a curl configuration file (`user = "<account id>:<licence key>"`), passed to the unit by `LoadCredential=`; never in the environment, a unit file or a command line |
| databases | `/var/lib/alloy-geoip/{city,asn}.mmdb` (0644) and `{city,asn}.ok` (time of the last successful check) | replaced by rename, never half-written |
| metrics | `/var/lib/alloy-geoip-metrics/alloy-geoip.prom` (`alloy_agent_geoip_metrics_directory`), read by Alloy's textfile collector (`alloy_agent_textfile_directory`) | each database's build time and the last run's result; alerts below |
| `alloy-geoip.timer` | `alloy_agent_geoip_schedule`, the source's own: DB-IP on the 1st, 2nd, 3rd, 5th, 8th and 12th of each month at 05:20 (GeoLite2: Wed and Sat), up to 30 min later | runs `alloy-geoip.service` (oneshot) |
| drop-in | `/etc/systemd/system/alloy.service.d/geoip.conf` | `ExecStartPre=-+… alloy-geoip ensure`: the files exist before every start of Alloy |

**Why a placeholder.** Alloy 1.22 refuses its *whole* configuration when a `stage.geoip` database file is missing
(observed, [reference](/docs/reference/external/alloy-1-22-loki-source-syslog-stage-geoip-and-structured-met)): every
metric and log of the observability VM's agent would stop. The placeholder is a valid MaxMind DB with no data, so the
pipeline works before any database is downloaded, without a source, and after an expiry. Debian's `geoipupdate` (the VM runs Debian 13) is not
used: it serves MaxMind only, so the two sources would no longer differ by variables alone.

**Source: variables only** (the operator's decision, work package #401):

| `alloy_agent_geoip_source` | Databases | Needs |
|---|---|---|
| `""` (the role's default) | placeholders only | nothing; no GeoIP fields |
| `maxmind` | GeoLite2 City and ASN (`tar.gz`, SHA-256 checked against MaxMind's `.sha256`) | `MAXMIND_ACCOUNT_ID` and `MAXMIND_LICENSE_KEY` in store path `/monitoring`; run the agents with `scripts/secrets.py run /switch /garage /access-point /monitoring -- make observability-agents OBSERVABILITY_AGENTS_APPROVED=yes` |
| `dbip` (**the observability VM**) | DB-IP Lite City and ASN (`mmdb.gz` of the current month, else the previous one) | nothing: no account, no key, nothing in the secret store; licence CC BY 4.0: the dashboards show "IP Geolocation by DB-IP" with a link to db-ip.com |

The observability VM's source is set in the agents' playbook
([`configure-observability-agents.yml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/ansible/playbooks/configure-observability-agents.yml), play variable
`alloy_agent_geoip_source: dbip`; it acts only where `alloy_agent_infrastructure` is true); the role's default stays
`""` for any other use of the role. Run the agents (`make observability-agents`). A changed source starts a download at
once (in the background); its result is in the unit's journal.

**Update.** DB-IP publishes Lite once a month, usually on the 1st, sometimes a few days late: the timer tries on the
1st, 2nd, 3rd, 5th, 8th and 12th; until the new month's file exists the previous month's is downloaded again
(unchanged, nothing installed). Each run downloads the source's two files again (no conditional request: about 65 MB
for DB-IP)
with curl (installed by the role): HTTPS only, at most 180 s a transfer (`--connect-timeout 30`, `--max-time 180`;
a run makes at most 4, so 720 s stay under the unit's 15-minute start timeout and the expiry always runs),
`--max-filesize` (`alloy_agent_geoip_max_download`, 256 MiB). MaxMind's archive is checked
against its published SHA-256. The database is unpacked with a cap (`alloy_agent_geoip_max_database`, 512 MiB: a
larger result is refused, as is an archive the decompressor reports corrupt) and must end with a MaxMind DB's metadata naming the expected type (GeoLite2 or DB-IP, City
or ASN): an HTML page, a truncated file or the wrong kind is refused. **Validation before activation**: the
candidate must also be at least a plausible size (`alloy_agent_geoip_min_size`: city 20 MiB, ASN 2 MiB; DB-IP's are
about 125 and 10 MB) and answer a real lookup by libmaxminddb (`mmdblookup`, a reader other than Alloy's, run as
`nobody` through `setpriv`: a downloaded file is never parsed with root's rights) of one IPv4
and one IPv6 address (`alloy_agent_geoip_check_addresses`: 1.1.1.1 and 2606:4700:4700::1111, public anycast resolvers
every geolocation database holds): the country for City, the AS number for ASN. A candidate that fails any check stays
out, the installed database stays in use and the run fails. **Never back in time**: a candidate built earlier than
the installed database (last month's file, fetched by the `{month}` fallback after a timeout on this month's) is kept
out and logged; that is not a failure. It is installed only when its content differs
from the installed one (written beside it, renamed over it; when the copy fails, a full disk for instance, it is
removed, the installed database stays and the run fails), and only then is Alloy restarted (`systemctl try-restart
alloy`), because `stage.geoip` reads its file only when it starts. **The previous database is kept until Alloy has
loaded the new one**: the replaced file stays as `<kind>.mmdb.prev`; 15 s after the restart, if Alloy was active
before and is not now (it refuses its whole configuration for a file it cannot read), the previous files are put back,
Alloy is restarted again and the run fails; otherwise the `.prev` files are removed. A failed `systemctl` call fails the
run and does not abort it. While Alloy restarts (a few seconds, once a month
with DB-IP) syslog datagrams are lost (UDP); journals and metrics resume from their positions. curl sends the MaxMind
credential to `download.maxmind.com` only: a redirect to another host goes without it.

**When an update fails** the unit ends `failed` with `alloy-geoip: <kind>: <reason>` in its journal (in Loki:
`{unit="alloy-geoip.service"}` on the observability VM's journal); the last known-good database stays in use.
**Expiry: GeoLite2 only.** For a source whose licence asks for it (`expires: true` in `alloy_agent_geoip_sources`:
`maxmind`), a step of its own that runs whatever the download did replaces the database by the placeholder after
`alloy_agent_geoip_max_age_days` (30) days without a successful check (`<kind>.ok`) and restarts Alloy (GeoLite2's
licence: no copy kept 30 days after an update was due); events keep flowing without GeoIP fields until an update
succeeds. A DB-IP database never expires: an old one stays in use, and GeoIPDatabaseStale says so. A download that fails (no network, no credential passed) is logged and the
run continues to the expiry. One case stops before the script: with `maxmind`, a credential file missing on the VM
(`/etc/alloy-geoip/maxmind`, written by the role) makes systemd refuse to start the unit (`LoadCredential=`), so
neither download nor expiry runs; this is accepted (only removing the file by hand causes it, and the next run of the
agents writes it again), and the unit's `failed` state shows it. Switching the source to `""` replaces the databases by placeholders at the
next run.

**Monitoring** (the existing path: node_exporter's textfile collector in the VM's own Alloy, as pgBackRest's metrics;
rules in `services/observability/alerts.yml`, group `geoip`). When a run ends, however it ends (an `EXIT` trap, also
for a run that dies early or is stopped), `alloy-geoip update` writes the following; the result is "failed" unless
the run reached its end:

| Series | Value |
|---|---|
| `alloy_geoip_database_build_timestamp_seconds{database, source}` | the installed database's build time, from its own metadata (`mmdblookup --verbose`); 0 for the placeholder or an unreadable file |
| `alloy_geoip_update_success{source}` | 1 when the last run reached its end without a failure, 0 otherwise (a download, a validation, a copy, a restart, or a run that died early) |
| `alloy_geoip_update_timestamp_seconds{source}` | when the last run ended |

Without a source the file is removed. Alerts (warning):

- **GeoIPDatabaseStale**: a database built more than 45 days ago (a missed month and two weeks), for an hour. Because
  it reads the build time and not the run, it also covers a month's file that never came; a placeholder or an
  unreadable database (build time 0) fires it within the hour.
- **GeoIPUpdateFailed**, for 30 minutes, in three cases: the last run failed; no run ended for 25 days (the timer
  tries at least every 20 days; the unit never started, or was killed by its timeout before the trap); or no series at
  all (`absent`: never ran, the file or the collector gone, or the source set to `""`, which removes the file). It
  stays until a run succeeds (the next scheduled day, or `sudo systemctl start alloy-geoip`).

## Recorded metrics

The Security Operations page reads numbers that Loki computes once a minute, not logs every few seconds (work package
#416). Loki's ruler evaluates `services/observability/firewall-metrics.yml` (one group, interval 1 minute) and writes the
results through its remote write (`ruler.remote_write` in `loki.yml.j2`) to the VictoriaMetrics of the same VM, inside the
Compose network. Reference: [Loki ruler](/docs/reference/external/loki-3-6-ruler-recording-rules-and-remote-write-to-victoriam).

**Contract**: the names and labels are fixed; the page is built on them. "Blocked inbound" is `zone="wan"`,
`direction="in"`, `action=~"block|reject"`, `parse="ok"`.

| Metric | Labels | Meaning |
|---|---|---|
| `pfsense:firewall_events:count1m` | `zone, action, direction, protocol` | parsed events in the last minute |
| `pfsense:firewall_blocked_inbound:country:count1m` | `src_country_code, src_country` | blocked inbound, by source country |
| `pfsense:firewall_blocked_inbound:port:count1h` | `dst_port, protocol` | blocked inbound in the last hour, by destination port, the 10 largest |
| `pfsense:firewall_blocked_inbound:network:count1h` | `src_asn, src_as_org` | blocked inbound in the last hour, by source network, the 10 largest |
| `pfsense:firewall_blocked_inbound:sources:count1h` | none | distinct source addresses in the last hour |
| `pfsense:firewall_parse_failed:count1m` | none | lines that did not parse |

- **No metric carries a source address.** The count of distinct addresses is made by Loki and only the number is stored;
  addresses stay in Loki, under its seven-day retention.
- **What the top 10 leave out (#429).** Ports and networks are ranked by Loki over the hour, every minute, and only the
  10 largest are recorded (at most 10 series per rule and minute, far under the group's `limit`); a `count1h` value is
  the hour's count, read as its latest value, never summed. A port outside the hour's top 10 is not in the series; its
  events are in `pfsense:firewall_events:count1m`, which has no port or network. The rule is bounded by what it creates:
  a series appears only when a port or network enters the top 10 (measured on the live platform over four hours: 56
  ports and 17 networks; the earlier per-minute top 25 created 1,866 and 158, nearly a series per scanned port, about
  11,000 a day). Each of the two rules reads one hour of the stream (about 1,100 lines) a minute, as `sources:count1h`
  does. **Old names:** `…:port:count1m` and `…:network:count1m` were removed from the rule file; the series already
  written stay in VictoriaMetrics until their 90 days end (nothing is deleted), and nothing reads them. The country series has no top-N (a few
  hundred countries at most).
- **Events without the field** (no GeoIP database yet, ICMP without a port) are not in the series that groups by it, and
  the series are empty until a database is in place.
- **The group's `limit` is 300 and applies to each rule.** A result with more series is discarded whole for that minute
  (rule health `err`, a gap in the series), never partly written: a burst of new label values cannot flood the store.
- A line that reaches Loki after its minute was evaluated is counted in no minute; the Alloy pipeline delays a line by
  about a second, so the series can be a little short, not long.

**Check that a rule runs**, on the VM (Loki publishes 3100 and VictoriaMetrics 8428):

```
curl -s localhost:3100/loki/api/v1/rules | head -40        # the group pfsense-firewall, six rules, health ok, lastEvaluation recent
curl -s 'localhost:8428/api/v1/query?query=pfsense:firewall_events:count1m'
curl -s 'localhost:8428/api/v1/label/__name__/values' | tr ',' '\n' | grep pfsense:
```

The series appear within two minutes of the rule file's deployment (the role restarts Loki). A rule with `health: err`
shows its reason in `lastError` (`limit` exceeded, a query error). `docker compose logs loki | grep -i remote` shows a
failing remote write.

**Rollback**: delete `rules/fake/firewall-metrics.yml` on the VM (`{{ observability_data }}/loki/rules/fake/`), remove the
`remote_write` block of `loki.yml`, restart Loki; or revert the change and run the role. The recorded series stay in
VictoriaMetrics until their retention ends (90 days); to delete them: `vm_delete
'match[]={__name__=~"pfsense:.*"}'` (the function of the [alerts guide](/docs/guides/alerts), which uses the host's key). Nothing else depends on them but the Security Operations page of #417 (its port and network panels read the `count1h` ones since #429).

## pfSense settings

Applied by the operator once the receiver is proven (a decision work package asks for it; no agent changes pfSense).
*Status > System Logs > Settings*:

| Setting | Value |
|---|---|
| General Logging Options → Log Message Format | syslog (RFC 5424, with RFC 3339 microsecond-precision timestamps) |
| Remote Logging Options → Send log messages to remote syslog server | checked |
| Source Address | LAN (the sender must be pfSense's LAN address: the VM's firewall admits nothing else) |
| IP Protocol | IPv4 |
| Remote log servers | `<the observability VM's LAN address>:5514` (`alloy_agent_observability_address`; the first box, the others empty) |
| Remote Syslog Contents | **Firewall Events** (since 2026-12-11); the operator may add the categories of the [second stream](#second-stream-pfsenses-other-programs) |

The log message format also changes the local log files' format on pfSense; its own log views read both. Only rules
with logging enabled produce events (on 2026-12-11: the default block rule and LAN blocks, no pass rule). Adding a
category to *Remote Syslog Contents* needs nothing on the VM: same port, same source address, same rule; its lines
appear under `{job="pfsense-system"}` (the personal data each holds is in the table above; DHCP and authentication
are the ones to weigh). "Everything" also sends the categories not listed there (PPP, captive portal, routing,
wireless), which arrive as their programs or `other`.

## Checks after deployment

1. `make observability-configure` (nftables) and `make observability-agents` (Alloy, `alloy-geoip`), both by the lead.
2. On the VM: `sudo nft list chain inet homelab input` shows the `udp dport 5514` rule; `ss -ulpn | grep 5514` shows
   Alloy; `systemctl status alloy-geoip.timer`; `ls -l /var/lib/alloy-geoip/`;
   `cat /var/lib/alloy-geoip-metrics/alloy-geoip.prom`.
3. Before pfSense is configured: a datagram sent to the port from another LAN host must not reach Alloy (the
   firewall drops it; nothing appears under `{job="pfsense-filterlog"}`).
4. After pfSense is configured: `{job="pfsense-filterlog"}` in Grafana Explore; `{job="pfsense-filterlog",
   parse="failed"}` should stay near zero (the 15 lines of another shape seen on 2026-12-11 are the first to read).
   After a category of the second stream is enabled on pfSense: `{job="pfsense-system"}`, and
   `{job="pfsense-system", program="other"}` to see which programs are not in the list.
5. GeoIP on the VM without sending a synthetic event into Loki: `mmdblookup --file /var/lib/alloy-geoip/city.mmdb
   --ip 1.1.1.1 country iso_code` and `--ip 2606:4700:4700::1111`, the same with `asn.mmdb` and
   `autonomous_system_number`; `mmdblookup --file /var/lib/alloy-geoip/city.mmdb --ip 1.1.1.1 --verbose` shows
   `Type: DBIP-City-Lite` and the build time. In Grafana, `alloy_geoip_database_build_timestamp_seconds`.

## Troubleshooting

| Symptom | Look at |
|---|---|
| Nothing arrives | pfSense's settings above (source address LAN, port 5514); on the VM `sudo tcpdump -ni any udp port 5514`; the nft rule; `journalctl -u alloy` for the syslog listener |
| Datagrams arrive, no entries | Alloy's UI (`http://127.0.0.1:12345` on the VM) → `loki.source.syslog.pfsense`; format still BSD (RFC 3164): the RFC 5424 parser rejects it (Alloy's log says so) |
| Many `parse="failed"` | the line itself (it is kept): a new shape; add a synthetic fixture of it to `tests/fixtures/pfsense-filterlog.json`, then the expression. Never another program's line: those are under `job="pfsense-system"` |
| A program under `program="other"` | its `app_name` (metadata); a pfSense daemon worth its own value goes into the route's list in the Alloy file with a synthetic fixture in `tests/fixtures/pfsense-system.json` |
| A category enabled, nothing under `pfsense-system` | pfSense's *Remote Syslog Contents*, and whether the category wrote a line at all (its log view on pfSense); on the VM `sudo tcpdump -ni any udp port 5514` and `journalctl -u alloy` (a configuration older than #415 files these lines as `parse="failed"` firewall events) |
| No GeoIP fields | `alloy-geoip.service`'s journal; `cmp /var/lib/alloy-geoip/city.mmdb /usr/local/share/alloy-geoip/city.mmdb` (equal: still the placeholder); the address is private |
| GeoIPUpdateFailed | `journalctl -u alloy-geoip`: the reason per database (download, size, type, lookup, restart); the installed databases are still in use; `systemctl list-timers alloy-geoip.timer` when no run ended; `sudo systemctl start alloy-geoip` after a fix |
| `<kind>.mmdb.prev` left in `/var/lib/alloy-geoip` | a run stopped between the copy and Alloy's check; the next successful run removes it. Alloy refusing a database: `journalctl -u alloy`, then `sudo mv /var/lib/alloy-geoip/<kind>.mmdb.prev /var/lib/alloy-geoip/<kind>.mmdb` and `sudo systemctl restart alloy` |
| GeoIPDatabaseStale | the same journal; whether DB-IP published the month (`https://download.db-ip.com/free/`); the timer (`systemctl list-timers alloy-geoip.timer`) |
| Alloy does not start after a GeoIP change | `journalctl -u alloy`: a database missing despite the drop-in (`systemctl cat alloy` shows `geoip.conf`); run `sudo /usr/local/libexec/alloy-geoip ensure` |

## Rollback

- Stop the events: on pfSense uncheck "Send log messages to remote syslog server" (and set the format back to BSD if
  wanted). Nothing else depends on them. Stop only the second stream: uncheck its categories in *Remote Syslog
  Contents*; its streams age out with the retention.
- Remove the receiver: revert the change in Git (the include line in `config.alloy.j2`, the nft rule) and run the two
  Make targets; then on the VM `systemctl disable --now alloy-geoip.timer`, remove
  `/etc/systemd/system/alloy-geoip.*`, `/etc/systemd/system/alloy.service.d/geoip.conf`, `/etc/alloy-geoip`,
  `/var/lib/alloy-geoip`, `/var/lib/alloy-geoip-metrics`, `/usr/local/share/alloy-geoip` and
  `/usr/local/libexec/alloy-geoip`, `systemctl daemon-reload`. Back to no GeoIP only: remove the play variable
  (the source becomes `""`, the next run puts the placeholders back and removes the metrics file). Loki's existing firewall
  streams age out with the retention (168 h).

## Tests

- `tests/pfsense-filterlog.py` (offline, in the merge gate): reads the stages back from the Alloy file, runs the
  synthetic events of `tests/fixtures/pfsense-filterlog.json` (documentation addresses only) through a model of them
  and checks the contract; models the route (the relabel rules and the two routers) and sends every firewall event
  through it as `filterlog` (the same entry as before), the synthetic lines of `tests/fixtures/pfsense-system.json`
  (sshd sign-in accepted and failed, sshguard, the web interface's sign-ins and configuration change, dpinger and
  rc.gateway_alarm, dhcpd, unbound, ntpd, kernel, charon, cron, an unknown program, none, names close to filterlog;
  documentation addresses and MAC addresses only) as their programs, each to `job="pfsense-system"` alone with its
  program, level and `app_name`, every severity, every listed program, and names close to `filterlog` with a
  firewall line, a short one and an empty one: none reaches `job="pfsense-filterlog"`; then checks the public-address classifier, the wiring (observability VM only, only through `redact`,
  port and rate limit of the firewall rule), a forged datagram's labels (`other`), the committed placeholders, and
  `alloy-geoip.sh` against stand-ins for curl, systemctl, install and mmdblookup (placeholders where missing, checksum,
  type, size, minimum size, lookup and corrupt-archive refusals that keep the installed database, an IPv4 and an IPv6
  lookup of each candidate run as nobody, an older build kept out without a failure, install and restart only on
  change, the previous files put back when Alloy is not active after the restart, a failed restart that fails the run,
  a failed copy that publishes nothing, a run that dies early leaving "failed", expiry for a GeoLite2-like source only,
  none for a DB-IP-like one, the metrics file with build time 0 for a placeholder, the credential as a curl file,
  transfers bounded within the unit's timeout), DB-IP set for the observability VM only.
- `tests/observability.py`: the two GeoIP alerts read only the series `alloy-geoip` writes and fire as described; the
  VM's agent reads the metrics directory. `tests/security-dashboards.py`: the attribution's exact text under each map.
- `tests/pfsense-filterlog.py --alloy [--city-db F --asn-db F --geo-address A ...]` additionally runs `alloy fmt` and
  `alloy validate` (the pipeline and the observability VM's whole rendered configuration) and sends the events as RFC
  5424 datagrams to a throwaway `alloy run` on 127.0.0.1, reading the entries back through `loki.echo`: the firewall
  events as `filterlog`, the second stream's fixtures with their application names and priorities, and one line per
  severity (2026-12-11: 45 entries as the model says, 27 of them under `job="pfsense-system"`, none mixed up). With MaxMind's
  public test databases (`GeoIP2-City-Test.mmdb`, `GeoLite2-ASN-Test.mmdb` from the MaxMind-DB project; never
  committed) and an address they hold, the GeoIP fields are checked too. `--geo-address` repeats (IPv4 and IPv6); with
  the real DB-IP Lite files (downloaded by hand into git-ignored scratch, never committed) it prints which of the seven
  fields each address got: on 2026-12-11, all seven for 1.1.1.1, 2606:4700:4700::1111, 8.8.8.8 and 2001:4860:4860::8888.
