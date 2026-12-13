---
title: 'Security operations platform: Suricata on pfSense as a passive IDS, everything else outside'
description: 'Directive AG phase 1: Suricata as a passive IDS on pfSense''s LAN, EVE via syslog-ng over TCP to Alloy and Loki; interface choice, visibility limits, IPv4/IPv6, duplicates, forwarding options.'
published: true
tags:
- architecture
- active
- security
- ids
- suricata
- pfsense
- observability
- loki
- alloy
editor: markdown
date: '2026-12-12T00:00:00.000Z'
dateCreated: '2026-12-12T00:00:00.000Z'
---

# Security operations platform: Suricata on pfSense as a passive IDS, everything else outside

> **ID:** ARCH-security-operations-platform · **Type:** architecture · **Status:** active · **Updated:** 2026-12-12 · **Source:** Homelab/homelab-iac · commit [10de6881ed8c](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/10de6881ed8ccaae6ef0d03f23eb2336fe7b17a7/docs/architecture/security-operations-platform.md) · `docs/architecture/security-operations-platform.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/architecture/security-operations-platform.md)
>
> **Related:** [ADR-033 — Suricata on pfSense is a passive IDS on the LAN; its EVE events go through syslog-ng over TCP to Alloy](/docs/decisions/adr-033-suricata-on-pfsense-is-a-passive-ids-on-the-lan-its-eve-event) · [ADR-020: recovery-critical services on their own guests outside k3s, behind an edge proxy pair](/docs/decisions/adr-020-recovery-critical-services-run-on-their-own-guests-outside-k) · [ADR-017: Authentik is the single sign-on of the platform, declared in Git, never a bootstrap dependency](/docs/decisions/adr-017-authentik-is-the-single-sign-on-of-the-platform-declared-in) · [Suricata IDS on pfSense: baseline, staged activation, acceptance and rollback](/docs/guides/suricata-ids-activation) · [Firewall log pipeline](/docs/guides/firewall-log-pipeline) · [pfSense-pkg-suricata 7.0: settings, blocking options, EVE output and log management](/docs/reference/external/pfsense-pkg-suricata-7-0-settings-eve-output-and-log-management) · [FreeBSD syslogd's forwarding length on pfSense, and the pfSense syslog-ng package 1.16](/docs/reference/external/freebsd-syslogd-forward-length-and-pfsense-syslog-ng-package) · [Alloy 1.22 loki.source.syslog, stage.geoip and structured metadata into Loki 3.6](/docs/reference/external/alloy-1-22-loki-source-syslog-stage-geoip-and-structured-met)

> **Status (2026-12-12).** *Implemented in Git*: this document and [ADR-033](/docs/decisions/adr-033-suricata-on-pfsense-is-a-passive-ids-on-the-lan-its-eve-event)
> (proposed), the desired state `services/suricata/suricata.yaml`, the Alloy pipeline
> `services/observability/suricata-eve.alloy` with its role wiring (`ansible/roles/alloy_agent`,
> `ansible/roles/observability`: agent include, listener port, nftables rule), the offline test
> `tests/suricata-eve.py` with its synthetic fixtures, and the [activation guide](/docs/guides/suricata-ids-activation).
> *Deployed*: nothing. The VM side is not yet applied; Suricata and syslog-ng are **not installed** on pfSense and
> wait for the operator's decision (text in the guide). *Runtime-verified*: nothing on the site; the pipeline was run
> only with synthetic events through Alloy 1.22.0 on a workstation, and every statement below about pfSense's packages
> (settings, behaviour, sizes) comes from reading their public source and documentation, not from the running firewall.
> The present tense below describes the design, not the site.

Directive AG (operator, 2026-12-12; initiative #541) extends DokuLab into a self-hosted security operations and
threat-intelligence platform. This document is its phase 1 (work package #542): where detection happens, what it can
and cannot see, how its events reach the existing log pipeline, and what the later phases attach to. The decision is
[ADR-033](/docs/decisions/adr-033-suricata-on-pfsense-is-a-passive-ids-on-the-lan-its-eve-event); the activation,
acceptance and rollback, with the text of the operator's decision, are in the
[activation guide](/docs/guides/suricata-ids-activation).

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
  [services/suricata/suricata.yaml](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/suricata/suricata.yaml). And the syslog-ng package that carries the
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

[services/observability/suricata-eve.alloy](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/observability/suricata-eve.alloy), appended to the agent's
configuration on the observability VM only, beside the firewall pipeline. Its contract (the file's header is the
reference; `tests/suricata-eve.py` enforces it):

| | |
|---|---|
| Stream labels (bounded) | `job="suricata"`, `sensor="pfsense"`, `interface` (`igc0`, `re0`, `none`, `other`), `event_type` (Suricata's EVE types from a fixed list, `other`, `invalid`), `severity` (`1` to `4` for an alert, `none` otherwise); redact's `redaction` label |
| Structured metadata | `src_ip`, `src_port`, `dest_ip`, `dest_port`, `proto`, `app_proto`, `direction`, `flow_id`; alerts: `signature_id`, `signature_rev`, `gid`, `signature`, `category`, `alert_action`, `cve` (CVE-YYYY-NNNN, comma-separated); anomalies: `anomaly_type`, `anomaly_event`, `anomaly_layer`; stats: `uptime`, `kernel_packets`, `kernel_drops`, `decoder_packets`, `detect_alerts`; GeoIP per public side: `src_`/`dest_` + `country_code`, `country`, `city`, `lat`, `lon`, `asn`, `as_org` |
| Line | the EVE object as Suricata wrote it, after redact (which masks every JSON key named `signature`: the rule's name is the metadata field). The word `process_logs` is written `process\u005flogs` first: redact drops any line holding it (a retired Plane task's log lines), and a URL or user agent a host chose would otherwise make a whole alert vanish; the JSON stays valid and the fields are read decoded |
| Timestamp | EVE's own `timestamp`; the RFC 5424 header's only when it is missing or invalid |
| Not EVE | kept, `event_type="invalid"`, no metadata, nothing looked up |

GeoIP uses the firewall pipeline's local DB-IP Lite databases and its address classifier (private, loopback,
link-local, shared, benchmark, multicast, reserved and IPv4-mapped addresses are never looked up); no address leaves
the site for enrichment. CVE references come from the rule's metadata; matching them against a local vulnerability
database is phase 3 (#543), outside the pipeline.

An alert whose `alert_action` is `blocked` is kept visible rather than filtered, as is any `event_type="drop"`. They
show an engine that drops packets (Inline mode or drop rules), not blocking in general: the desired state turns EVE
drop logging off, so a `drop` event can not appear anyway, and Legacy-mode blocking (Block Offenders on) is done by
the package's alert-pf plugin adding the offender to the pf table `snort2c` after the alert, while EVE keeps writing
`"action":"allowed"` (plugin and generated configuration read in the package source: `alert-pf` is enabled by Block
Offenders in Legacy mode; not yet seen on the box). "Nothing blocks" is therefore checked where it shows: the
`snort2c` table, Suricata's *Blocked* tab and the saved `blockoffenders` of each instance (activation guide), by hand
at each stage and daily in stage 3; no metric carries them.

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
([Suricata package](/docs/reference/external/pfsense-pkg-suricata-7-0-settings-eve-output-and-log-management),
[syslogd and syslog-ng](/docs/reference/external/freebsd-syslogd-forward-length-and-pfsense-syslog-ng-package)).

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
pfSense's LAN address only). Lines up to 64 KiB leave syslog-ng (`log-msg-size`); Alloy's `max_message_length` counts
the whole RFC 5424 message, header included, and is set to 128 KiB so that every such line fits (a line of 65,500
bytes arrives as a 65,579-byte message: with the limits equal, Alloy 1.22.0 refuses it, warns "message length exceeds
maximum length" and loses the lines after it on that connection; seen with the test's `--alloy` run). Flow control
stops syslog-ng reading while Alloy is unreachable. **What is not guaranteed** (the real limits, to be measured in
stage 2, not assumed): syslog-ng's queue (`log-fifo-size(10000)`) is in memory, so lines it holds are lost when
syslog-ng restarts or pfSense reboots; the package rotates `eve.json` by renaming it at 10 MB and starting a new file,
and lines written to the renamed file that syslog-ng has not read before it moves to the new one are lost (a small
window, which the follow frequency of one second narrows); lines Alloy accepted but had not yet written to Loki when it
restarts are lost (its queue is in memory); and after a longer outage the oldest lines may already be rotated away
(retention one day, 10 MB a file). Recovery after a short outage is therefore the normal case, a gap of seconds to
minutes at a restart or rotation the thing to expect, and the guide's acceptance names a measured bound instead of "no
gap". Limits: a second package on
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

How the addresses are written: Suricata 7.0 and 8.0 write an IPv6 address in EVE **expanded** (eight groups of four
lower-case hex digits: `PrintInet` in `util-print.c` formats "without deleting zeroes"; a compressed form exists only
with `ipv6-compress: yes` in the eve-log output, an option present in Suricata's current development branch and not
in the 7.0.10, 8.0.0 and 8.0.3 sources read, and not set by the package's form), where pfSense's filterlog writes them
compressed. The classifier therefore carries two added alternatives (expanded loopback and unspecified, expanded
IPv4-mapped) and the fixtures write addresses expanded, checked by the test. Dashboards that join the firewall's and
Suricata's events by address compare after normalising (Loki can not do it: the metadata keeps what each wrote). Whether
the 8.0.7 build the package ships writes it expanded on the box is read from the first alerts of an IPv6 host at
stage 2 (`src_ip` in `{job="suricata"}`); it is the one part that cannot be settled offline.

## Later phases

- Dashboards and alerts (the directive's suite) read the labels and metadata above; alert rules for `drop` events and
  `alert_action="blocked"` (an engine that drops), capture drops and the stream's silence. Blocking by the pfSense
  plugin is not in EVE: an independent check of the `snort2c` table is part of that phase's design.
- Vulnerability intelligence (#543) matches `cve` against a local CIRCL Vulnerability-Lookup.
- The exposure inventory (Trivy) and the WAN instance are separate work packages and decisions.
