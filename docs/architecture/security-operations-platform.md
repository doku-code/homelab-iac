---
id: ARCH-security-operations-platform
title: "Security operations platform: Suricata on pfSense as a passive IDS, everything else outside"
summary: "Directive AG phase 1: Suricata as a passive IDS on pfSense's LAN, EVE via syslog-ng over TCP to Alloy and Loki; interface choice, visibility limits, IPv4/IPv6, duplicates, forwarding options."
type: architecture
status: active
importance: 4
created: 2026-12-12
updated: 2026-12-12
tags: [architecture, security, ids, suricata, pfsense, observability, loki, alloy]
component: security-operations
topics: [security-operations, suricata, eve, ids, syslog-ng, threat-intelligence, geoip, pfsense]
related: [ADR-033, ADR-020, ADR-017, GUIDE-suricata-ids-activation, GUIDE-firewall-log-pipeline, REF-pfsense-pkg-suricata-7-0-settings-eve-output-and-log-management, REF-freebsd-syslogd-forward-length-and-pfsense-syslog-ng-package, REF-alloy-1-22-loki-source-syslog-stage-geoip-and-structured-met]
related_decisions: [ADR-033, ADR-020]
related_implementations: [services/suricata/suricata.yaml, services/observability/suricata-eve.alloy, ansible/roles/observability/templates/firewall.nft.j2, tests/suricata-eve.py, tests/fixtures/suricata-eve.json]
source_paths: [services/suricata/suricata.yaml, services/observability/suricata-eve.alloy, tests/suricata-eve.py]
---

# Security operations platform: Suricata on pfSense as a passive IDS, everything else outside

Directive AG (operator, 2026-12-12; initiative #541) extends DokuLab into a self-hosted security operations and
threat-intelligence platform. This document is its phase 1 (work package #542): where detection happens, what it can
and cannot see, how its events reach the existing log pipeline, and what the later phases attach to. The decision is
[ADR-033](../decisions/ADR-033-suricata-on-pfsense-is-a-passive-ids-on-the-lan-its-eve-event.md); the activation,
acceptance and rollback, with the text of the operator's decision, are in the
[activation guide](../guides/suricata-ids-activation.md).

## Overview

```text
              Internet
                 │
        re0 (WAN, 1 GbE, DHCP/DHCPv6)          stage "later": a WAN instance, own decision
        ┌────────┴─────────────────────────────────────────────┐
        │ pfSense CE 2.9.0                                     │
        │   pf (filterlog) ── syslogd ── UDP 5514 ─────────────┼──┐  firewall events (existing, #399)
        │   Suricata 8.0.7, IDS only, pcap on igc0 ─► eve.json │  │
        │   syslog-ng ── follows eve.json ── TCP 5515 ─────────┼──┤  EVE events (this phase)
        │   node_exporter :9100 ◄──────── scrape ──────────────┼──┤  resource baseline (existing)
        └────────┬─────────────────────────────────────────────┘  │
        igc0 (LAN, 2.5 GbE, 192.168.0.1/24)                       │
                 │  one switch, one /24, no VLAN                  ▼
           LAN hosts, Proxmox guests          observability VM (192.168.0.55): Alloy ─► Loki, VictoriaMetrics, Grafana
```

- **On pfSense, only the sensor**: the native package pfSense-pkg-suricata (7.0.10, Suricata 8.0.7) on the LAN
  interface, passive (IDS: it inspects copies of packets taken by libpcap; it is never in the packet path), ET Open
  rules, EVE JSON to a local file with bounded size and retention. Its exact settings are desired state in Git:
  [services/suricata/suricata.yaml](../../services/suricata/suricata.yaml). And the syslog-ng package that carries the
  file's lines away.
- **Everything else outside pfSense**: parsing, GeoIP, CVE enrichment, storage, dashboards and alerting run on the
  observability VM and, in later phases, beside it (Vulnerability-Lookup, #543; Trivy exposure inventory; the Grafana
  security dashboards). The firewall keeps its resources for routing and filtering, and nothing that enriches or
  stores events needs a change on it.
- **Excluded and not reopened** (the initiative's scope): a dedicated IDS VM or appliance, port mirroring, SPAN, TAP,
  capture NICs or bridges, inline IPS, automated blocking, TLS interception, topology changes; Wazuh, Security Onion,
  OpenCTI, MISP, Elasticsearch/OpenSearch, a second SIEM.

## Structure

### Which interface first: the LAN

| | LAN (`igc0`) | WAN (`re0`) |
|---|---|---|
| What it sees | everything that reaches or leaves the site's hosts through pfSense, before NAT, with the host's own address; the hosts' traffic to pfSense itself (DNS to the resolver, the web interface) | unsolicited inbound packets before pf drops them; outbound traffic after NAT |
| Attribution | the internal host (IPv4 and IPv6) | IPv4: only the firewall's WAN address for outbound; IPv6: the host's global address |
| Overlap with filterlog | small: filterlog logs blocks; Suricata looks into allowed traffic | large: the default deny rule already logs and counts every unsolicited packet (#399) |
| Value of an alert | a host that calls out (command and control, malware download, miner, phishing page), an internal scan, an exploit attempt from the LAN | mostly attacks that cannot reach anything (see below) |

**No port forward exists.** pf passes inbound only what answers an outbound connection; nothing on the site is
reachable from the Internet over IPv4, and pfSense's default IPv6 rules deny unsolicited inbound too. On the WAN an
inbound exploit signature therefore fires for a packet that pf drops a moment later whatever it carries: the alert
restates a block filterlog already recorded, at many times the volume. On the LAN the same signature fires only when
the attempt comes from inside or rides an answer to an outbound connection, which is exactly what matters here. The
threat model of phase 1 follows: compromised or misbehaving internal devices, and internal clients reaching malicious
destinations.

The WAN may follow as a later stage with its own decision once the LAN's baseline holds (the YAML holds it as
`stage: later`, disabled).

### The pipeline on the observability VM

[services/observability/suricata-eve.alloy](../../services/observability/suricata-eve.alloy), appended to the agent's
configuration on the observability VM only, beside the firewall pipeline. Its contract (the file's header is the
reference; `tests/suricata-eve.py` enforces it):

| | |
|---|---|
| Stream labels (bounded) | `job="suricata"`, `sensor="pfsense"`, `interface` (`igc0`, `re0`, `none`, `other`), `event_type` (Suricata's EVE types from a fixed list, `other`, `invalid`), `severity` (`1` to `4` for an alert, `none` otherwise); redact's `redaction` label |
| Structured metadata | `src_ip`, `src_port`, `dest_ip`, `dest_port`, `proto`, `app_proto`, `direction`, `flow_id`; alerts: `signature_id`, `signature_rev`, `gid`, `signature`, `category`, `alert_action`, `cve` (CVE-YYYY-NNNN, comma-separated); anomalies: `anomaly_type`, `anomaly_event`, `anomaly_layer`; stats: `uptime`, `kernel_packets`, `kernel_drops`, `decoder_packets`, `detect_alerts`; GeoIP per public side: `src_`/`dest_` + `country_code`, `country`, `city`, `lat`, `lon`, `asn`, `as_org` |
| Line | the EVE object as Suricata wrote it, after redact (which masks every JSON key named `signature`: the rule's name is the metadata field) |
| Timestamp | EVE's own `timestamp`; the RFC 5424 header's only when it is missing or invalid |
| Not EVE | kept, `event_type="invalid"`, no metadata, nothing looked up |

GeoIP uses the firewall pipeline's local DB-IP Lite databases and its address classifier (private, loopback,
link-local, shared, benchmark, multicast, reserved and IPv4-mapped addresses are never looked up); no address leaves
the site for enrichment. CVE references come from the rule's metadata; matching them against a local vulnerability
database is phase 3 (#543), outside the pipeline.

Two signals that must stay empty are kept visible rather than filtered: an alert whose `alert_action` is `blocked`,
and any `event_type="drop"`. Either means a blocking setting is on; the alert rules of the dashboard phase fire on them.

### What is automated, what is native

pfSense CE has no supported interface that writes a package's settings: no REST API in CE, and restoring a
`config.xml` area replaces the whole area. Every setting of the YAML is a native administrative step in pfSense's web
interface, done by the operator after the decision; the YAML gives each setting's configuration key and form label so
the steps are exact and a configuration backup can later be compared with it. The VM side (listener, nftables rule)
is ordinary repository-managed configuration, deployed by the lead with the observability roles; it receives nothing
until pfSense sends.

## Key flows

### Event forwarding

Evaluated in the directive's order; facts and sources in the two references
([Suricata package](../reference/external/pfsense-pkg-suricata-7-0-settings-eve-output-and-log-management.md),
[syslogd and syslog-ng](../reference/external/freebsd-syslogd-forward-length-and-pfsense-syslog-ng-package.md)).

**(a) The package's EVE-to-syslog output through pfSense's existing remote syslog: rejected.** Suricata writes each
EVE event with syslog(3) (facility local1, priority info by the package's defaults). FreeBSD's syslogd, which pfSense
starts without `-M`, truncates every forwarded message to 1024 bytes including the RFC 5424 header. An ET Open alert
carries its rule's metadata block (a dozen keys: MITRE tactic and technique, confidence, affected product, dates) and,
with *App Layer Metadata* on, the HTTP or TLS context: well over 1 KB (the test's synthetic alert of that shape is
1.5 KB); a stats event is several KB (5.5 KB in the test). Real sizes are measured in stage 2. The JSON arrives cut and
does not parse. The local
syslog(3) path allows 8 KB, so the loss is silent on pfSense itself. Beyond that: the remote target receives *Firewall
Events* only today, Suricata's lines would fall under *System Events* at a level below its *notice* threshold (enabling
them floods every other daemon's info lines too), UDP drops while the receiver restarts, and there is no backpressure.
The package's own form warns that alerts sent to the system log are truncated.

**(b) The EVE file plus the pfSense syslog-ng package over TCP to Alloy: selected.** syslog-ng follows `eve.json`
(wildcard source under `/var/log/suricata`, one EVE object per line, no parsing), and sends each line as one RFC 5424
message with octet counting over TCP to a second listener of the observability VM's Alloy (port 5515, nftables admits
pfSense's LAN address only). Messages up to 64 KiB on both ends; flow control stops reading while Alloy is unreachable
and resumes from syslog-ng's saved position, within the EVE file's one-day retention. Limits: a second package on
pfSense (small: a few MB of memory), its configuration entered as raw syslog-ng objects in the package's *Advanced*
page, a listener the package always defines (bound to the loopback), the stream in clear on the LAN like the existing
firewall syslog (TLS is a follow-up: it needs a server certificate on the VM), and a possible small loss at the
package's size-based rotation if syslog-ng has not read the tail of the renamed file (checked in stage 2 by comparing
`stats.detect.alert` with the alerts counted in Loki).

**(c) Other: rejected.** Suricata's Redis output needs a Redis reachable from pfSense (a new service and a plaintext
protocol); a UNIX-socket output needs a consumer on pfSense; Alloy or Promtail on pfSense has no supported package
(hand-installed binaries on the firewall are unsupported and lost on upgrades); pulling the file from the VM needs a
credential into pfSense (a new privileged identity); the Telegraf package's Suricata input carries statistics only.

### Duplicates

- **One instance, one copy**: a flow crosses `igc0` once in each direction and Suricata tracks it as one flow; an
  alert is raised once per match.
- **Two instances later**: if the WAN is added, an outbound flow is seen on both, with different addresses (IPv4 NAT)
  and different `flow_id`s (each instance numbers its own). The dashboards keep the instances apart by the `interface`
  label; a WAN instance gets the inbound categories only, so the same signature rarely fires on both.
- **filterlog and Suricata are not duplicates**: one records pf's verdicts (block), the other what allowed traffic
  carries. They share addresses and times and can be joined on them in Grafana, not merged.
- **Delivery**: TCP with syslog-ng's flow control delivers each EVE line once in normal operation; after a restart of
  syslog-ng it resumes from its saved position. A rare duplicate after a crash between sending and saving is possible
  and harmless (same line, same timestamp: Loki keeps both).

## Constraints

### Visibility limits

- **No east-west**: hosts on the same switch talk to each other directly, and guests on one Proxmox host through its
  bridge; none of it crosses pfSense. A compromised host attacking its neighbour is invisible unless it also calls out
  or touches pfSense. Port mirroring would change that and is excluded.
- **No payloads of encrypted traffic**: HTTPS, DoH, DoT, QUIC, SSH and VPNs are opaque. Detection relies on what stays
  in the clear: addresses, ports, DNS queries (cleartext ones), the TLS handshake's server name and certificate, flow
  shape. No TLS interception (excluded).
- **DNS**: LAN clients ask pfSense's resolver; Suricata on the LAN sees those queries with the client's address. The
  resolver's own upstream queries leave on the WAN and are not seen; a client that uses DoH or a resolver of its own is
  not seen in DNS.
- **pfSense's own traffic** on the LAN is inspected too, including the syslog (UDP 5514) and EVE (TCP 5515) streams
  to the observability VM and the scrapes of node_exporter. ET Open has no rule that matches them; the baseline
  confirms it.
- **Capture loss** is possible under load (libpcap, AutoFP): the EVE stats carry `capture.kernel_drops`, a metadata
  field of every stats event, and the acceptance plan bounds it.
- **Offloads**: checksum, TSO and LRO offloading are already disabled on pfSense, so the sensor sees packets as on the
  wire (no oversized segments, no bad checksums from offload).

### IPv4 and IPv6

Both are inspected on the LAN, with the same rules. IPv4 hosts carry their 192.168.0.0/24 address; IPv6 hosts carry
their global address in the prefix the ISP delegates (DHCPv6-PD), never written in this repository. HOME_NET is the
package's list `home_net_site`: the local networks (both families, whatever the delegated prefix), the firewall's WAN
address, and no WAN gateway or ISP resolver (the package's default list would count those as internal and misread any
alert to them). EXTERNAL_NET is the complement. On the WAN, IPv4 is NATed and IPv6 is not: a later WAN instance would
attribute outbound IPv6 to the host but outbound IPv4 to the firewall.

GeoIP on the observability VM looks up each side of an event on its own, only for a public address: on the LAN, a
host's own global IPv6 address is public too, so neither side can be assumed to be the remote one.

## Later phases

- Dashboards and alerts (the directive's suite) read the labels and metadata above; alert rules for `drop` events,
  `alert_action="blocked"`, capture drops and the stream's silence.
- Vulnerability intelligence (#543) matches `cve` against a local CIRCL Vulnerability-Lookup.
- The exposure inventory (Trivy) and the WAN instance are separate work packages and decisions.
