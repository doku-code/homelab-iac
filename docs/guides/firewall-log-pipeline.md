---
id: GUIDE-firewall-log-pipeline
title: Firewall log pipeline
summary: "pfSense firewall events into Loki via the observability VM's Alloy: field contract, pfSense settings, GeoIP lifecycle, troubleshooting, rollback."
type: guide
status: current
importance: 3
created: 2026-12-11
updated: 2026-12-11
tags: [guide, observability, loki, alloy, pfsense, security, geoip]
topics: [firewall-log, filterlog, syslog, geoip, structured-metadata, security-operations]
related: [ADR-020, REF-alloy-1-22-loki-source-syslog-stage-geoip-and-structured-met, REF-pfsense-2-9-filterlog-format-and-remote-logging, GUIDE-tracing-a-failed-request]
source_paths: [services/observability/firewall-log.alloy, ansible/roles/alloy_agent, ansible/roles/observability/templates/firewall.nft.j2, tests/pfsense-filterlog.py, tests/fixtures/pfsense-filterlog.json]
---

# Firewall log pipeline

pfSense's firewall events (`filterlog`) reach Loki through the Alloy agent that already runs on the observability VM
(`infra-observability-01`), parsed and enriched with a local GeoIP database there. No new service, nothing installed
on pfSense, no source address sent to any outside lookup. Work packages #398 (programme, field contract) and #399
(this pipeline); the dashboards and alerts are #400, #402 and #403.

## Data flow

```
pfSense (LAN address) ──UDP 5514, syslog RFC 5424, "Firewall Events" only──▶ infra-observability-01
  nftables input: udp dport 5514 from pfSense's LAN address on the LAN interface, nothing else
  Alloy (systemd, role alloy_agent): loki.source.syslog "pfsense"
    └▶ loki.process "pfsense_filterlog": parse → labels → structured metadata → GeoIP (public sources)
        └▶ loki.process "redact" (shared redaction, redaction.alloy) └▶ Loki 127.0.0.1:3100
```

- Configuration: [`services/observability/firewall-log.alloy`](../../services/observability/firewall-log.alloy),
  appended to the agent's configuration on the observability VM only (`config.alloy.j2`, after
  `infrastructure.alloy`). Like everything there it does not depend on k3s.
- Receiver: UDP only (pfSense's syslog daemon sends nothing else), port 5514 (Alloy is not root). The port is written
  in the Alloy file and in `observability_firewall_log_port` (role `observability`), the sender in
  `observability_firewall_log_source` (pfSense's LAN address); `tests/pfsense-filterlog.py` keeps them equal.
- Retention and limits are Loki's for everything (168 h, 8 MB/s, 5000 streams): about 21,000 lines a day (3.9 MB)
  were measured on 2026-12-11, a few dozen streams.

## Field contract

Defined by the pipeline, read by the dashboards; a change is recorded on work package #398 first.

| Kind | Name | Values |
|---|---|---|
| stream label | `job` | `pfsense-filterlog` |
| stream label | `firewall` | `pfsense` |
| stream label | `interface` | pfSense's interface name (`re0`, `igc0`, `igc0.20`, …) |
| stream label | `zone` | `wan` for the WAN interface (`re0`, in the zone template of the Alloy file), else `internal` |
| stream label | `action` | `pass`, `block`, `reject` |
| stream label | `direction` | `in`, `out` |
| stream label | `ip_version` | `4`, `6` |
| stream label | `protocol` | pfSense's protocol name in lower case: `tcp`, `udp`, `icmp`, `icmpv6`, `igmp`, … |
| stream label | `parse` | `ok`, `failed` |
| structured metadata | `src_ip`, `src_port`, `dst_ip`, `dst_port` | ports for TCP and UDP only |
| structured metadata | `rule` | the rule's tracker id (stable across reordering) |
| structured metadata | `tcp_flags` | TCP only, as pfSense writes them (`S`, `SA`, `RA`, …) |
| structured metadata | `src_country_code`, `src_country`, `src_city`, `src_lat`, `src_lon`, `src_asn`, `src_as_org` | only for a public source address the database holds |

- The log line is pfSense's message as sent (the filterlog CSV); the timestamp is the event's own (RFC 3339 with
  microseconds from pfSense).
- A line that does not parse is kept with `parse="failed"` and only `job`, `firewall` and `parse`: no partial label,
  no metadata. An empty message is dropped by the syslog source (it holds no event).
- Never a label: an address, a port, a coordinate, a city, an AS. Loki itself also adds `service_name`
  (= `pfsense-filterlog`, from `job`) and possibly `detected_level`, as for every stream (its defaults).
- Query examples: `{job="pfsense-filterlog", zone="wan", action="block"}`;
  `sum by (src_country_code) (count_over_time({job="pfsense-filterlog", zone="wan"} | src_country_code!="" [1h]))`;
  `{job="pfsense-filterlog", parse="failed"}` for lines the pipeline could not read.

Parsing follows pfSense's documented field order ([reference](../reference/external/pfsense-2-9-filterlog-format-and-remote-logging.md)):
the common part, then the IPv4 or IPv6 part (which one is checked against the line's IP version), then for TCP and
UDP the ports (and TCP flags). ICMP, IGMP, GRE, CARP and other protocols have no ports and parse as `ok` without them.

## GeoIP

- Looked up: the source address of a parsed event, if public. Never looked up: private (10/8, 172.16/12,
  192.168/16), loopback, link-local, shared (100.64/10), benchmark (198.18/15), 192.0.0/24, multicast, reserved,
  0/8, and IPv6 unspecified, loopback, unique local, link-local, multicast, IPv4-mapped. Documentation ranges are
  looked up on purpose (no database holds them; the tests use them as "public without an answer").
- Alloy's own `stage.geoip` (city, then ASN) reads `/var/lib/alloy-geoip/city.mmdb` and `asn.mmdb` on the VM; no
  address leaves the site.
- An address the database does not hold, or a placeholder database, sets no GeoIP field; the event is unchanged.

### Database lifecycle (role `alloy_agent`, observability VM only)

| Piece | Where | What |
|---|---|---|
| `alloy-geoip` | `/usr/local/libexec/alloy-geoip` (`files/alloy-geoip.py`) | `ensure`: an empty placeholder for each missing file; `update`: download, verify, swap, restart Alloy |
| sources | `/etc/alloy-geoip/sources.json` (0644, no secret) | the variables below |
| credential | `/etc/alloy-geoip/maxmind` (root, 0600), only for `maxmind` | `<account id>:<licence key>`, passed to the unit by `LoadCredential=`, never in the environment, a unit file or a command line |
| databases | `/var/lib/alloy-geoip/{city,asn}.mmdb` (0644) and `state.json` | replaced by rename, never half-written |
| `alloy-geoip.timer` | `alloy_agent_geoip_schedule` (Tue, Wed, Fri, Sat 05:20, up to 30 min later) | runs `alloy-geoip.service` (oneshot) |
| drop-in | `/etc/systemd/system/alloy.service.d/geoip.conf` | `ExecStartPre=-+alloy-geoip ensure`: the files exist before every start of Alloy |

**Why a placeholder.** Alloy 1.22 refuses its *whole* configuration when a `stage.geoip` database file is missing
(observed, [reference](../reference/external/alloy-1-22-loki-source-syslog-stage-geoip-and-structured-met.md)): every
metric and log of the observability VM's agent would stop. The placeholder is a valid MaxMind DB with no data, so the
pipeline works before any database is downloaded, without a source, and after an expiry.

**Source: variables only** (the operator's decision, work package #401):

| `alloy_agent_geoip_source` | Databases | Needs |
|---|---|---|
| `""` (default until #401 is answered) | placeholders only | nothing; no GeoIP fields |
| `maxmind` | GeoLite2 City and ASN (`tar.gz`, SHA-256 checked against MaxMind's `.sha256`) | `MAXMIND_ACCOUNT_ID` and `MAXMIND_LICENSE_KEY` in store path `/monitoring`; run the agents with `scripts/secrets.py run /switch /garage /monitoring -- make observability-agents OBSERVABILITY_AGENTS_APPROVED=yes` |
| `dbip` | DB-IP Lite City and ASN (`mmdb.gz` of the current month, else the previous one) | nothing; licence CC BY 4.0: the dashboards show "IP Geolocation by DB-IP" with a link to db-ip.com |

Set it in the observability VM's inventory or group variables (or the role's defaults) and run the agents. A changed
source starts a download at once (in the background); its result is in the unit's journal.

**Update.** Each run asks for the file with `If-Modified-Since` (nothing new: nothing downloaded, no restart).
A new file is checked (MaxMind's SHA-256; for both sources the database's own metadata: a City file must say it is
a city database, an ASN file an ASN one), written beside the old one and renamed over it; then Alloy is restarted
(`systemctl try-restart alloy`), because `stage.geoip` reads its file only when it starts. While Alloy restarts (a few
seconds, at most twice a week) syslog datagrams are lost (UDP); journals and metrics resume from their positions.
The MaxMind credential is sent to `download.maxmind.com` only, never to the storage host it redirects to.

**When an update fails** the unit ends `failed` with `alloy-geoip: <kind>: update failed: <reason>` in its journal (in
Loki: `{unit="alloy-geoip.service"}` on the observability VM's journal); the installed database stays. After
`alloy_agent_geoip_max_age_days` (30) days without a successful check, the database is replaced by the placeholder
and Alloy restarted (GeoLite2's licence: no copy kept 30 days after an update was due); events keep flowing without
GeoIP fields until an update succeeds. Switching the source to `""` replaces the databases by placeholders at the
next run.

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
| Remote Syslog Contents | **Firewall Events** only |

The log message format also changes the local log files' format on pfSense; its own log views read both. Only rules
with logging enabled produce events (on 2026-12-11: the default block rule and LAN blocks, no pass rule).

## Checks after deployment

1. `make observability-configure` (nftables) and `make observability-agents` (Alloy, `alloy-geoip`), both by the lead.
2. On the VM: `sudo nft list chain inet homelab input` shows the `udp dport 5514` rule; `ss -ulpn | grep 5514` shows
   Alloy; `systemctl status alloy-geoip.timer`; `ls -l /var/lib/alloy-geoip/`.
3. Before pfSense is configured: a datagram sent to the port from another LAN host must not reach Alloy (the
   firewall drops it; nothing appears under `{job="pfsense-filterlog"}`).
4. After pfSense is configured: `{job="pfsense-filterlog"}` in Grafana Explore; `{job="pfsense-filterlog",
   parse="failed"}` should stay near zero (the 15 lines of another shape seen on 2026-12-11 are the first to read).

## Troubleshooting

| Symptom | Look at |
|---|---|
| Nothing arrives | pfSense's settings above (source address LAN, port 5514); on the VM `sudo tcpdump -ni any udp port 5514`; the nft rule; `journalctl -u alloy` for the syslog listener |
| Datagrams arrive, no entries | Alloy's UI (`http://127.0.0.1:12345` on the VM) → `loki.source.syslog.pfsense`; format still BSD (RFC 3164): the RFC 5424 parser rejects it (Alloy's log says so) |
| Many `parse="failed"` | the line itself (it is kept): a new shape; add a synthetic fixture of it to `tests/fixtures/pfsense-filterlog.json`, then the expression |
| No GeoIP fields | `alloy-geoip.service`'s journal; `state.json`; a placeholder (`/usr/local/libexec/alloy-geoip` writes "placeholder" when it puts one); the address is private |
| Alloy does not start after a GeoIP change | `journalctl -u alloy`: a database missing despite the drop-in (`systemctl cat alloy` shows `geoip.conf`); run `sudo /usr/local/libexec/alloy-geoip ensure` |

## Rollback

- Stop the events: on pfSense uncheck "Send log messages to remote syslog server" (and set the format back to BSD if
  wanted). Nothing else depends on them.
- Remove the receiver: revert the change in Git (the include line in `config.alloy.j2`, the nft rule) and run the two
  Make targets; then on the VM `systemctl disable --now alloy-geoip.timer`, remove
  `/etc/systemd/system/alloy-geoip.*`, `/etc/systemd/system/alloy.service.d/geoip.conf`, `/etc/alloy-geoip`,
  `/var/lib/alloy-geoip` and `/usr/local/libexec/alloy-geoip`, `systemctl daemon-reload`. Loki's existing firewall
  streams age out with the retention (168 h).

## Tests

- `tests/pfsense-filterlog.py` (offline, in the merge gate): reads the stages back from the Alloy file, runs the
  synthetic events of `tests/fixtures/pfsense-filterlog.json` (documentation addresses only) through a model of them
  and checks the contract, the public-address classifier, the wiring (observability VM only, only through `redact`,
  port equal to the firewall rule) and `alloy-geoip` (placeholders, checksum and type checks, If-Modified-Since,
  expiry, no credential on a redirect or in a unit).
- `tests/pfsense-filterlog.py --alloy [--city-db F --asn-db F --geo-address A]` additionally runs `alloy fmt` and
  `alloy validate` (the pipeline and the observability VM's whole rendered configuration) and sends the events as RFC
  5424 datagrams to a throwaway `alloy run` on 127.0.0.1, reading the entries back through `loki.echo`. With MaxMind's
  public test databases (`GeoIP2-City-Test.mmdb`, `GeoLite2-ASN-Test.mmdb` from the MaxMind-DB project; never
  committed) and an address they hold, the GeoIP fields are checked too.
