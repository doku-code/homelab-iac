---
title: pfSense 2.9 filterlog format and remote logging
description: 'pfSense 2.9: the filterlog CSV field order (IPv4, IPv6, TCP, UDP, ICMP), and remote syslog settings (UDP only, RFC 5424 format, Firewall Events contents).'
published: true
tags:
- api-reference
- current
- reference
- external
- pfsense
- observability
- security
editor: markdown
date: '2026-12-11T00:00:00.000Z'
dateCreated: '2026-12-11T00:00:00.000Z'
---

# pfSense 2.9 filterlog format and remote logging

> **ID:** REF-pfsense-2-9-filterlog-format-and-remote-logging · **Type:** api-reference · **Status:** current · **Updated:** 2026-12-11 · **Source:** Homelab/homelab-iac · commit [667ce725ac52](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/667ce725ac52416a85b6138489df1690a4b15d5d/docs/reference/external/pfsense-2-9-filterlog-format-and-remote-logging.md) · `docs/reference/external/pfsense-2-9-filterlog-format-and-remote-logging.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/reference/external/pfsense-2-9-filterlog-format-and-remote-logging.md)

## Purpose

The firewall log pipeline ([guide](/docs/guides/firewall-log-pipeline), work package #399) parses pfSense's
`filterlog` messages by position and receives them over syslog. This is the subset of pfSense's documentation it
relies on.

## Endpoint or function

`filterlog` messages, one CSV line per logged packet, and the remote syslog sender of *Status > System Logs >
Settings* \[verified: documentation\].

## Parameters

Field order of the CSV ("Raw Filter Log Format", <https://docs.netgate.com/pfsense/en/latest/monitoring/logs/raw-filter-format.html>) \[verified: documentation\]:

| Part | Fields, in order |
|---|---|
| Common | rule number, sub-rule number, anchor, tracker, real interface, reason, action, direction, IP version |
| IPv4 | TOS, ECN, TTL, ID, offset, flags, protocol id, protocol text |
| IPv6 | class, flow label, hop limit, protocol (text), protocol id |
| Both | length, source address, destination address |
| TCP and UDP | source port, destination port, data length |
| TCP only (after those) | TCP flags, sequence number, ACK, window, URG, options |
| ICMP | type, then by type: echo id and sequence; unreachable protocol: destination, protocol id; unreachable port: destination, protocol id, port; need-frag: destination, MTU; otherwise a description |
| CARP (protocol 112) | type, TTL, VHID, version, advbase/advskew |

- Note the order difference: IPv4 writes the protocol id before its text, IPv6 the text before the id.
- The tracker is the rule's stable id (`1000000103` for the default block rule on the observed firewall); the rule
  number can change when rules are reordered.
- Observed on the site's pfSense 2.9.0 (addresses replaced): `1,6,,1000000103,re0,match,block,in,4,0x0,,60,…,6,tcp,52,<src>,<dst>,61234,9002,0,S,3113242036,,65535,,mss;…` \[observed: project\].
  The documented actions are `block` and `pass` ("e.g."); `match` is a reason, not an action. pf also logs `reject`
  for reject rules: not documented on that page, never observed here. IPv6 lines and IPv6's ICMP protocol name
  (`ICMPv6` in pf's protocol table, lower-cased by the pipeline) were never observed here either: the site logged
  IPv4 blocks only on 2026-12-11.

Remote logging (<https://docs.netgate.com/pfsense/en/latest/monitoring/logs/remote.html>) \[verified: documentation\]:

- *Status > System Logs > Settings*, section *Remote Logging Options*: the checkbox "Send log messages to remote syslog
  server", *Source Address* (default *Any*; an interface binds the sender to its address), *IP Protocol*, up to three
  *Remote log servers* (address or host name with an optional port, default 514), *Remote Syslog Contents* (Everything,
  System Events, **Firewall Events**, DNS, DHCP, PPP, authentication, captive portal, VPN, gateway monitor, routing,
  NTP, wireless).
- "The syslog daemon can only send messages over UDP" (TCP needs the syslog-ng package).
- *General Logging Options* → *Log Message Format*: BSD (RFC 3164, the default) or "syslog (RFC 5424, with RFC 3339
  microsecond-precision timestamps)" \[observed: project, the option list of 2.9.0 named in work package #399\].

## Request

UDP datagrams, one message each: `<PRI>1 <RFC 3339 time> <host> filterlog <pid> - - <CSV>` in RFC 5424 format.

## Response

None (UDP).

## Usage example

The settings the operator applies are in the [guide](/docs/guides/firewall-log-pipeline#pfsense-settings).

## Known limitations

- Only rules with logging enabled produce lines: on 2026-12-11 only blocks were logged (default block rule and LAN
  blocks), no pass rule.
- UDP has no delivery guarantee: datagrams sent while the receiver restarts are lost.

## Verification

| Date | Method | Result |
|------|--------|--------|
| 2026-12-11 | read the two documentation pages above | field order and remote logging options as listed |
| 2026-12-11 | synthetic messages in that order through Alloy 1.22.0 (`tests/pfsense-filterlog.py --alloy`) | parsed as expected; not yet seen from the real firewall |
