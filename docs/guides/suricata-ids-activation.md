---
id: GUIDE-suricata-ids-activation
title: "Suricata IDS on pfSense: baseline, staged activation, acceptance and rollback"
summary: "Switching on the passive IDS of ADR-033: resource baseline and thresholds, four stages with non-disruptive validation, rollback, and the text of the operator's decision work package."
type: guide
status: draft
importance: 3
created: 2026-12-12
updated: 2026-12-12
tags: [guide, security, ids, suricata, pfsense, observability, acceptance]
topics: [suricata, activation, baseline, acceptance, rollback, operator-decision, syslog-ng]
related: [ADR-033, ARCH-security-operations-platform, GUIDE-firewall-log-pipeline, REF-pfsense-pkg-suricata-7-0-settings-eve-output-and-log-management, REF-freebsd-syslogd-forward-length-and-pfsense-syslog-ng-package, GUIDE-openproject-structure]
source_paths: [services/suricata/suricata.yaml, services/observability/suricata-eve.alloy, services/observability/infrastructure.alloy, ansible/roles/observability/templates/firewall.nft.j2, tests/suricata-eve.py]
---

# Suricata IDS on pfSense: baseline, staged activation, acceptance and rollback

The passive IDS of [ADR-033](../decisions/ADR-033-suricata-on-pfsense-is-a-passive-ids-on-the-lan-its-eve-event.md)
([architecture](../architecture/security-operations-platform.md)) is switched on in stages, each with a measurement
and a way back. Every step on pfSense is the operator's, after the [decision work package](#operator-decision-work-package);
nothing here has been applied. Status: draft until stage 3's acceptance is recorded.

## Measurements

What exists already, nothing new to install:

- **pfSense's node_exporter**, scraped every 60 s by the observability VM's Alloy (`prometheus.scrape "pfsense"`,
  `services/observability/infrastructure.alloy`, job `pfsense`, instance `pfsense`) into VictoriaMetrics: processor
  (`node_cpu_seconds_total`), memory (`node_memory_*`: FreeBSD's free, inactive, laundry, wired, swap), load
  (`node_load1/5/15`), interfaces (`node_network_*`: bytes, packets, errors, drops per interface), filesystems. There is
  no per-process series: Suricata's own memory is read from the difference and from pfSense's *Status > Services* and
  `top` during the stages.
- **Suricata's EVE stats**, once a minute in Loki (`{job="suricata", event_type="stats"}`): `kernel_packets`,
  `kernel_drops` (capture loss), `decoder_packets`, `detect_alerts`, `uptime` as structured metadata.
- **The pipeline itself**: Alloy's own metrics for the syslog source, Loki's count of `{job="suricata"}` lines per
  event type, `event_type="invalid"`.

Queries (Grafana *Explore*, VictoriaMetrics; `pfsense` is the instance label):

```promql
# processor busy, % of all 8 threads
100 * (1 - avg(rate(node_cpu_seconds_total{instance="pfsense", mode="idle"}[5m])))
# the busiest thread, %
100 * (1 - min by () (rate(node_cpu_seconds_total{instance="pfsense", mode="idle"}[5m])))
# memory available (free + inactive + laundry), bytes; wired; swap used
sum(node_memory_free_bytes{instance="pfsense"} + node_memory_inactive_bytes{instance="pfsense"} + node_memory_laundry_bytes{instance="pfsense"})
node_memory_wired_bytes{instance="pfsense"}
node_memory_swap_used_bytes{instance="pfsense"}
# LAN and WAN traffic and drops
rate(node_network_receive_bytes_total{instance="pfsense", device=~"igc0|re0"}[5m]) * 8
rate(node_network_receive_drop_total{instance="pfsense", device=~"igc0|re0"}[5m])
```

```logql
# capture loss over 24 h, from the last stats event's counters (both are totals since start)
{job="suricata", event_type="stats"} | keep kernel_drops, kernel_packets
# alerts per hour by severity, and the two signals that must stay empty
sum by (severity) (count_over_time({job="suricata", event_type="alert"} [1h]))
count_over_time({job="suricata", event_type="drop"} [24h])
count_over_time({job="suricata", event_type="alert"} | alert_action="blocked" [24h])
count_over_time({job="suricata", event_type="invalid"} [24h])
```

The metric names are those of node_exporter's FreeBSD collectors; the exact series the site's exporter publishes are
confirmed in Explore at stage 0 and any difference corrected here.

## Baseline and thresholds

**Baseline** (stage 0): the seven days before stage 1 from VictoriaMetrics (the exporter has been scraped since
2026-11-27): processor busy (mean and the 95th percentile of 5-minute means), the busiest thread's peak, available
memory and wired memory (mean and minimum), swap used, LAN and WAN bits per second (95th percentile) and interface
drops. Recorded on the decision work package before stage 1, with the evening peak hour named.

**Acceptance thresholds** (stage 3, seven days after stage 2, against the baseline at the same hours):

| Measure | Threshold | Why |
|---|---|---|
| Processor busy, 5-minute mean | at most +15 percentage points over the baseline's 95th percentile; never above 60 % | 8 threads; routing must keep headroom |
| Busiest thread | not above 90 % for more than 5 minutes | AutoFP pins flows to threads: one hot thread is the first sign of overload |
| Available memory | at least 2 GiB at all times; swap used stays 0 | 7.3 GiB in all; Suricata with ET Open is expected at 0.5 to 1.5 GiB |
| Capture loss | `kernel_drops / kernel_packets` below 0.1 % over 24 h | what the sensor misses |
| Interface drops on igc0 and re0 | no increase over the baseline | the sensor must not cost the NIC packets |
| Throughput (optional, see stage 3) | at least 95 % of the measured 400/50 Mbit/s | the line is the bottleneck, not the firewall |
| Pipeline | one stats event a minute; `invalid` = 0; alerts in Loki equal `detect_alerts` growth within 1 % | nothing lost or cut between pfSense and Loki |
| IDS only | `drop` events = 0; `alert_action="blocked"` = 0; pfSense's *Blocked* tab empty | nothing blocks |
| Alert volume | below 200 alerts a day after tuning, every recurring signature reviewed | a volume a person can read |

A threshold missed in stage 1 or 2 stops the activation: roll back to the previous stage, record the measurement, and
the next attempt changes one setting (a category, the detect profile, the stats interval) with the operator's
agreement.

## Stages

### Stage 0: receiver ready, baseline (lead; nothing on pfSense)

1. Deploy the VM side with the observability roles (the lead's routine deployment: the agent configuration with
   `suricata-eve.alloy`, and the nftables rule admitting TCP 5515 from 192.168.0.1). Both are additive; nothing
   arrives until pfSense sends.
2. Check the listener on the VM without pfSense: `ss -ltn 'sport = :5515'`; send one synthetic message from the VM
   itself (the input chain accepts the loopback):
   `logger --tcp --octet-count --rfc5424 -n 127.0.0.1 -P 5515 -t suricata '{"timestamp":"2026-12-12T00:00:00.000000+0000","event_type":"alert","in_iface":"igc0","src_ip":"192.168.0.250","dest_ip":"192.0.2.1","proto":"TCP","alert":{"action":"allowed","gid":1,"signature_id":1,"rev":1,"signature":"stage 0 (synthetic)","category":"test","severity":3}}'`
   and find it in Loki under `{job="suricata", event_type="alert", severity="3"}`. Record it as synthetic.
3. Read and record the baseline (above) on the decision work package.

### Stage 1: Suricata on the LAN (operator, pfSense web interface)

1. **Backup**: *Diagnostics > Backup & Restore*, *Backup area* All, download the configuration (with *Encrypt this
   configuration file* on: the file holds secrets); keep it where the operator keeps pfSense backups, never in the
   repository. Note pfSense's *Status > Dashboard* memory and CPU.
2. *System > Package Manager > Available Packages*: install **suricata** (pfSense-pkg-suricata 7.0.10). Record the
   installed version.
3. Enter [services/suricata/suricata.yaml](../../services/suricata/suricata.yaml) section by section: *Global
   Settings* (`global`), *Logs Mgmt* (`log_management`), *Pass Lists* → add `home_net_site` (`home_net_list`),
   *Interfaces* → add the LAN instance (`interfaces[0].settings`, every key, then *Save*), *LAN Categories*
   (`rules`: the enabled files checked, the others unchecked; *Resolve Flowbits* on; *Use IPS Policy* off), *LAN SID
   Mgmt* (`sid_management`: all none). Where the 7.0.10 form differs from the YAML (a label, an option), stop and
   record it on the decision work package.
4. *Updates*: *Update* (downloads ET Open); check *Rules Update Status* shows ET Open with today's date.
5. *Interfaces*: start the LAN instance (the start icon). Check it shows running; *Logs View* → `suricata.log` has no
   error and states the rules loaded.
6. Watch 30 minutes, including some ordinary use: processor, busiest thread, memory, igc0 drops (queries above). A
   threshold missed: stop the instance (rollback step 1) and record.
7. **Synthetic alert** (non-disruptive, labelled synthetic in the evidence): from one LAN host, `curl -s
   http://testmynids.org/uid/index.html` (a page that returns the text of a root `id` command, made for this test);
   *Alerts* shows "GPL ATTACK_RESPONSE id check returned root" (SID 2100498) for that host. Nothing is blocked
   (*Blocked* tab empty).

### Stage 2: forwarding (operator, pfSense web interface)

1. *System > Package Manager*: install **syslog-ng** (pfSense-pkg-syslog-ng 1.16.5).
2. *Services > Syslog-ng > General*: the `syslog_ng.general` settings with interface Localhost. If the form offers no
   Localhost, stop: listening on LAN would let any LAN host write into syslog-ng's default log (pfSense's default LAN
   rule passes traffic to the firewall itself), and closing that takes a firewall rule, which the decision does not
   cover. Record it on the decision work package. *Advanced*: add the three objects of `syslog_ng.objects` exactly
   (source, destination, log). *Save*; *Status > Services* shows syslog-ng running; its log shows no configuration
   error.
3. In Loki: `{job="suricata"}` receives the stats event every minute; the stage 1 synthetic alert repeated reaches
   Loki with its metadata (`signature_id="2100498"`, the host's address) and `severity`, `interface="igc0"`.
4. Restart test: restart Alloy on the VM (lead, routine); syslog-ng reconnects within a minute; no gap in the stats
   events (flow control held the lines).
5. Count check over 24 h: the growth of `detect_alerts` between two stats events equals the alerts in Loki for that
   interval (rotation loss shows here).

### Stage 3: observation and tuning (seven days)

- Daily: the acceptance measures. Each recurring alert reviewed: a false positive is suppressed (*Suppress* list) or
  its SID disabled, and the change recorded in `services/suricata/suricata.yaml` with its reason.
- Optional throughput check, only with the operator's agreement and at a quiet time: one ordinary speed test from a
  LAN host against the same server as the 400/50 measurement; it is a short burst at the line's rate, not a load test.
- At the end: the acceptance table filled with the measured values on the work package; the architecture and this
  guide set to current.

### Stage 4: later, each with its own decision

The WAN instance; another EVE type (DNS, TLS, flow); TLS for the syslog-ng stream; the dashboards and alert rules.

## Rollback

From the lightest; each leaves traffic untouched (the sensor was never in the packet path):

1. **Stop**: *Services > Suricata > Interfaces*, stop the LAN instance (or edit it and clear *Enable*). Inspection
   stops at once. *Services > Syslog-ng*: clear *Enable* to stop the forwarding.
2. **Uninstall**: *System > Package Manager > Installed Packages*, remove pfSense-pkg-suricata and pfSense-pkg-syslog-ng.
   With *Keep Suricata Settings After Deinstall* on (the YAML's choice) the settings stay in the configuration for a
   reinstall; clear it before removing to drop them. *Remove Suricata Logs On Package Uninstall* clears the logs.
3. **Restore**: *Diagnostics > Backup & Restore*, restore the stage 1 backup (All). pfSense reloads the restored
   configuration and may reboot; schedule it at a quiet time.
4. VM side: nothing to undo (the listener receives nothing); if wanted, revert the commit that added it and redeploy.

## Operator decision work package

Text for the lead to create (type Task, assigned to the operator, status Waiting for Approval, label "Approval:
operator", `blocks` the activation work; template:
[openproject-structure](openproject-structure.md#work-package-templates)):

```text
Subject: Decision: install and configure Suricata (IDS only) and syslog-ng on pfSense, stages 1 and 2 (directive AG)

> **Needs you:** approve (or refuse) on this work package, then do stages 1 and 2 at pfSense's web interface (docs/guides/suricata-ids-activation.md); the lead does stage 0 first.

## Question / Decision
May the two packages be installed and configured on pfSense as services/suricata/suricata.yaml states, in the stages of
the activation guide?
Exact changes on pfSense:
- install pfSense-pkg-suricata 7.0.10 (Suricata 8.0.7) and pfSense-pkg-syslog-ng 1.16.5;
- Suricata Global Settings: ET Open only, daily rule update at 04:17 with live rule swap, no GeoLite2 update, keep
  settings after deinstall;
- Logs Mgmt: log directory limit 1 GiB, EVE 10 MB per file kept 1 day, other logs bounded (YAML);
- Pass list home_net_site (local networks, WAN address, VIPs, VPNs; not the WAN gateway or the ISP's resolvers);
- one Suricata instance on LAN (igc0): IDS only (Block Offenders off, so no Legacy or Inline blocking, Kill States off,
  no drop/reject SID lists, no IPS policy), EVE JSON to a file with alerts (app-layer metadata, no payload), anomalies
  (decode, app-layer) and stats every 60 s; no packet log, file store or TLS store; ET Open categories as listed in
  the YAML (22 enabled, 24 disabled, each with its reason);
- syslog-ng: enabled, listening on Localhost only (if the form offers no Localhost, stage 2 stops and comes back
  here), three objects that follow eve.json and send it over TCP to the observability VM (192.168.0.55:5515).
No change to rules, NAT, interfaces, routing or the existing remote syslog. The WAN is not inspected.

## Why it matters
Directive AG's phase 1: detection of what reaches or leaves the site's hosts (command and control, malware, phishing,
internal scans), with internal attribution, in Loki beside the firewall events. pfSense's own syslogd cannot carry the
events (it cuts forwarded messages at 1024 bytes); syslog-ng over TCP carries them whole (ADR-033).

## What has been implemented
Architecture and ADR-033; the desired state (services/suricata/suricata.yaml); the Alloy listener and parser
(services/observability/suricata-eve.alloy) and the VM's firewall rule, tested offline and through Alloy 1.22.0 with
synthetic events (tests/suricata-eve.py); the activation, acceptance and rollback (docs/guides/suricata-ids-activation.md).
Branch wp/542-secops-architecture, merged by the lead.

## What is going to happen
Stage 0 (lead): deploy the VM side, check it with a synthetic message, record the 7-day baseline here.
Stage 1 (operator): configuration backup (All, encrypted, kept outside the repository); install Suricata; enter the
settings; update rules; start the LAN instance; 30 minutes of watching; one synthetic alert (testmynids.org) from a LAN
host.
Stage 2 (operator): install syslog-ng; enter its settings and objects; the lead checks the events in Loki and a
restart of Alloy.
Stage 3: seven days of observation and tuning against the thresholds; acceptance recorded here.
Expected impact: no interruption (the sensor reads copies of packets; nothing is in the packet path); pfSense memory
+0.5 to 1.5 GiB (6.4 GiB free), processor in proportion to LAN traffic, disk at most 1 GiB of logs plus the rules
(about 100 MB); one more TCP connection from pfSense to the observability VM.
Validation: the thresholds of the guide (processor, busiest thread, memory >= 2 GiB, capture loss < 0.1 %, no new
interface drops, events whole in Loki, no drop or blocked alerts).
Rollback: stop the instance (immediate); uninstall the packages; restore the stage 1 backup. Traffic is unaffected
by any of them.
Blocked until the answer: the activation (stages 1 to 3) and the security dashboards that read the events.

## Recommendation
Approve stages 1 and 2 as stated. Risk: low (passive; bounded logs; three reversible steps). Alternatives: Suricata
alone without forwarding (alerts only on pfSense's page; no Loki, no dashboards); defer (no IDS). Not offered:
inspection of the WAN first (counted noise without attribution), any blocking mode.

## How to answer
A comment from your account on this work package: "approved" (both stages), "approved stage 1 only", or "refused"
with a reason. The steps on pfSense are done by you at the web interface; nobody else holds pfSense's credentials.
```

## Tests

`tests/suricata-eve.py` (CI: *Test the Suricata EVE pipeline and IDS desired state offline*) checks the Alloy
pipeline and the desired state; `--alloy` runs the fixtures through the installed binary, with `--city-db`,
`--asn-db` and `--geo-pair` for GeoIP with test databases.
