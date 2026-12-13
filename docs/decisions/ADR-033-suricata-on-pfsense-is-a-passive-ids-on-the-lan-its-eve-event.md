---
id: ADR-033
title: "Suricata on pfSense is a passive IDS on the LAN; its EVE events go through syslog-ng over TCP to Alloy"
summary: "Native Suricata package on pfSense's LAN, IDS only, ET Open; EVE file sent by the syslog-ng package over TCP to Alloy; pfSense's syslogd rejected (1024-byte forwarding limit)."
type: decision
status: proposed
importance: 4
created: 2026-12-12
updated: 2026-12-12
tags: [decision, security, ids, suricata, pfsense, observability, syslog]
component: security-operations
related: [ARCH-security-operations-platform, GUIDE-suricata-ids-activation, ADR-020, ADR-021, GUIDE-firewall-log-pipeline, REF-pfsense-pkg-suricata-7-0-settings-eve-output-and-log-management, REF-freebsd-syslogd-forward-length-and-pfsense-syslog-ng-package]
related_tasks: []
related_milestones: []
supersedes: []
superseded_by: []
---

# Suricata on pfSense is a passive IDS on the LAN; its EVE events go through syslog-ng over TCP to Alloy

## Context

Directive AG (operator, 2026-12-12; initiative #541, phase 1 in #542) asks for Suricata as a passive IDS on the
existing pfSense through its native package, its events through the existing syslog → Alloy → Loki path, and all
enrichment outside pfSense. Excluded by the operator: a separate sensor, mirroring or taps, inline IPS, automated
blocking, TLS interception, topology changes, other SIEM stacks.

The firewall (read 2026-12-12): pfSense CE 2.9.0, 8 threads, 7.3 GiB memory of which 6.4 free, load 0.03, ~300 states;
WAN `re0` (1 GbE, DHCP and DHCPv6), LAN `igc0` (2.5 GbE, one /24, no VLAN), no port forward, offloads disabled;
node_exporter installed and scraped; remote syslog in RFC 5424 over UDP to the observability VM, *Firewall Events*
only. Available: pfSense-pkg-suricata 7.0.10 (Suricata 8.0.7) and pfSense-pkg-syslog-ng 1.16.5. Design and evidence:
[Security operations platform](../architecture/security-operations-platform.md).

## Decision

1. **Sensor**: the native Suricata package on pfSense, **IDS only**: Block Offenders off (so Inline Mode, Kill States
   and the pass list are inert), no drop or reject SID lists, no IPS policy, no automatic SID management. The settings
   are desired state in [services/suricata/suricata.yaml](../../services/suricata/suricata.yaml), applied by the
   operator by hand (pfSense CE has no supported interface that writes them).
2. **Interface**: the **LAN first**, alone. It attributes what reaches or leaves the hosts to the host itself; with no
   port forward the WAN's inbound alerts would restate blocks filterlog already counts. The WAN is a later stage with
   its own decision.
3. **Rules**: ET Open only, updated daily with a live rule swap, every category enabled or disabled with its reason
   in the YAML; payload, packet log, file store and certificate capture off.
4. **Events**: EVE JSON to a local file (alerts with app-layer metadata, anomalies (decode and app-layer), stats once
   a minute; DNS, TLS, HTTP, flow and the others off at first), bounded size and retention.
5. **Forwarding**: the **pfSense syslog-ng package** follows the EVE file and sends each line as one RFC 5424
   message over **TCP** (octet counting, lines up to 64 KiB with Alloy's limit above it for the header, flow control with the limits the architecture states) to a second listener of the observability VM's Alloy
   (port 5515, admitted from pfSense's LAN address only). Not pfSense's syslogd: it forwards at most 1024 bytes per
   message (`MaxForwardLen`, no `-M` in pfSense's start command), which cuts EVE JSON.
6. **Pipeline**: [services/observability/suricata-eve.alloy](../../services/observability/suricata-eve.alloy): five
   bounded labels (job, sensor, interface, event_type, severity), everything else structured metadata, the event's own
   timestamp, GeoIP per public side from the existing local DB-IP database, through the platform's redaction.
7. **Activation** in stages with a resource baseline, thresholds and a rollback, after the operator's decision work
   package ([activation guide](../guides/suricata-ids-activation.md)).

## Consequences

- pfSense gains two packages and their memory (Suricata with ET Open: expected 0.5 to 1.5 GiB; measured in stage 1)
  and CPU in proportion to the LAN's traffic. Nothing is in the packet path: stopping the instance cannot affect
  traffic.
- A second, TCP, log stream from pfSense to the observability VM; in clear on the LAN like the existing UDP syslog
  (TLS is a follow-up that needs a server certificate on the VM).
- Configuration drift on pfSense is not detected automatically: the YAML is the reference a person or a later
  read-only check of a configuration backup compares with.
- The platform's redaction masks the value of every JSON key named `signature`: the EVE line in Loki shows the rule's
  name as `<redacted>`; the name is the metadata field `signature`, extracted before redaction. The same stage also
  drops any line holding the word `process_logs`; the pipeline writes that word escaped in the JSON before redaction so
  that an alert whose URL or user agent contains it is not lost (the test proves it with a fixture).
- "Nothing blocks" is not visible in EVE: Legacy-mode blocking (Block Offenders) adds hosts to the pf table `snort2c`
  while EVE says `allowed`, so the check is on pfSense (table, Blocked tab, saved setting), not in Loki.
- Visibility ends at pfSense: no east-west traffic, no encrypted payloads (the architecture lists the limits).

## Alternatives considered

- **EVE to syslog through pfSense's syslogd**: rejected (1024-byte forwarding limit, *System Events* filter and level,
  UDP loss, no backpressure; the package's own form warns of truncation).
- **Redis or UNIX-socket EVE output, an agent on pfSense, pulling the file from the VM, Telegraf**: rejected (a new
  service and plaintext protocol; no supported package; a credential into pfSense; statistics only).
- **WAN first, or both interfaces**: rejected for phase 1 (duplicates filterlog's counted noise; loses internal
  attribution for IPv4; doubles the resource cost).
- **Snort, ETPro or Snort Subscriber rules**: not in phase 1 (a second engine, a subscription, or an account and its
  credential).
