---
title: FreeBSD syslogd's forwarding length on pfSense, and the pfSense syslog-ng package 1.16
description: Why EVE JSON cannot pass pfSense's syslogd (forwarded messages cut at 1024 bytes, no -M); the syslog-ng package's settings and raw objects; Alloy's TCP syslog listener with octet counting.
published: true
tags:
- api-reference
- current
- reference
- external
- pfsense
- freebsd
- syslog
- syslog-ng
- alloy
- security
editor: markdown
date: '2026-12-12T00:00:00.000Z'
dateCreated: '2026-12-12T00:00:00.000Z'
---

# FreeBSD syslogd's forwarding length on pfSense, and the pfSense syslog-ng package 1.16

> **ID:** REF-freebsd-syslogd-forward-length-and-pfsense-syslog-ng-package · **Type:** api-reference · **Status:** current · **Updated:** 2026-12-12 · **Source:** Homelab/homelab-iac · commit [10de6881ed8c](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/10de6881ed8ccaae6ef0d03f23eb2336fe7b17a7/docs/reference/external/freebsd-syslogd-forward-length-and-pfsense-syslog-ng-package.md) · `docs/reference/external/freebsd-syslogd-forward-length-and-pfsense-syslog-ng-package.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/reference/external/freebsd-syslogd-forward-length-and-pfsense-syslog-ng-package.md)

## Purpose

[ADR-033](/docs/decisions/adr-033-suricata-on-pfsense-is-a-passive-ids-on-the-lan-its-eve-event) chose how Suricata's
EVE events leave pfSense. This records the facts that decided it.

## Endpoint or function

FreeBSD's `syslogd` (pfSense's system log daemon and its remote sender), libc `syslog(3)`, pfSense's
`system_syslogd_start()` (`src/etc/inc/syslog.inc`), the package pfSense-pkg-syslog-ng, Alloy's `loki.source.syslog`
over TCP.

## Parameters

FreeBSD syslogd \[verified: source, `usr.sbin/syslogd/syslogd.c`, `syslogd.h`, `syslogd.8`\]:

- `static int MaxForwardLen = 1024;` "max length of forwarded message"; `-M fwd_length` changes it ("The minimum is
  480 octets. The maximum for RFC 3164 output format is 1024 octets. The default is 1024 octets."). Before forwarding:
  `iovlist_truncate(il, MaxForwardLen)`, the whole formatted message (header included).
- `MAXLINE 8192` for received lines; libc `syslog(3)` formats into an 8192-byte buffer (`lib/libc/gen/syslog.c`).
- `-O rfc5424` selects RFC 5424 output (pfSense's "syslog (RFC 5424 …)" format).

pfSense's start command \[verified: source, `syslog.inc`\]:
`/usr/sbin/syslogd {$syslogd_format} -s -c -c {$syslogd_sockets} -P … {$syslogd_extra}` with `syslogd_extra` = `-f
syslog.conf` and an optional `-b` source address: **no `-M`**, so forwarded messages are cut at 1024 bytes. Remote
targets per *Remote Syslog Contents*: *Firewall Events* forwards only `!filterlog`; programs not in pfSense's list of
separately logged daemons (Suricata's identity among them) fall under *System Events*, forwarded at
`*.notice` by default (the system log level), so local1.info lines are not forwarded unless that level is lowered or
*Everything* is chosen. "The syslog daemon can only send messages over UDP" (pfSense documentation, TCP needs the
syslog-ng package).

pfSense-pkg-syslog-ng 1.16.5 (Services > Syslog-ng) \[verified: source, `sysutils/pfSense-pkg-syslog-ng`\]:

| Key | Form label | Values, default |
|---|---|---|
| `enable` | Enable | |
| `interfaces` | Interface Selection | required, multiple: the interfaces the default source listens on |
| `default_protocol` | Default Protocol | `udp` (default), `tcp`, `tls` |
| `dca`, `certificate` | CA, Certificate | from pfSense's certificate manager, for `tls` (written to `/var/etc/syslog-ng/`) |
| `default_port` | Default Port | 514 |
| `default_logdir`, `default_logfile` | Default Log Directory, Default Log File | `/var/syslog-ng`, `default.log` |
| `archive_frequency`, `compress_archives`, `compress_type`, `max_archives` | log rotation (logrotate, from cron) | daily, gz |
| `include_scl` | Include SCL | |

*Advanced* holds objects: `objecttype` (options, source, destination, log, filter, parser, rewrite, template),
`objectname`, `objectparameters` (raw syslog-ng configuration text, stored base64). The package writes
`@version:<major.minor>` and each object as `<type> <name> <parameters>` (log and options without a name), after its
`_DEFAULT` source (internal() plus one `syslog()` listener per selected interface), destination (the default file) and
log.

Alloy 1.22.0 `loki.source.syslog` with `protocol = "tcp"`: RFC 5424 messages framed by octet counting
(`<length> <message>`) are accepted; `max_message_length` counts the whole message after the octet count, RFC 5424
header included: with the limit at 65536 a 5.5 KB message passes whole, but a 65,500-byte line (a 65,579-byte message)
is refused with "message length (65579) exceeds maximum length (65536)" and the lines after it on that connection are
lost; at 131072 it passes \[observed: project, `tests/suricata-eve.py --alloy` and a throwaway probe, 2026-12-12\].

## Request

The objects of the site's design ([services/suricata/suricata.yaml](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/suricata/suricata.yaml)):
`wildcard-file(base-dir("/var/log/suricata") filename-pattern("eve.json") recursive(yes) follow-freq(1)
flags(no-parse) program-override("suricata") log-msg-size(65536))` → `syslog("192.168.0.55" transport("tcp")
port(5515))` with `flags(flow-control)` on the log path. syslog-ng's `syslog()` destination writes RFC 5424 with
octet-counting framing; a file source keeps its read position in syslog-ng's persist file.

## Response

None at the syslog level (TCP acknowledges bytes only).

## Usage example

The activation steps: [activation guide](/docs/guides/suricata-ids-activation).

## Known limitations

- The package always defines a listening source on the selected interfaces; whether the 1.16.5 form offers the
  loopback is not confirmed (the site's design asks for it; otherwise LAN with no rule admitting the port).
- The syslog-ng version installed by the package (FreeBSD's `sysutils/syslog-ng` at the time) is not recorded here;
  `wildcard-file()` and `flow-control` exist in every 3.x and 4.x release.
- Not verified on the site: the objects' acceptance by syslog-ng on save, and behaviour at the Suricata package's
  rename-based rotation (stage 2 of the activation compares counts).

## Verification

| Date | Method | Result |
|------|--------|--------|
| 2026-12-12 | read FreeBSD's syslogd.c, syslogd.h, syslogd.8 and libc syslog.c (main) | 1024-byte forwarding default, `-M`, 8192-byte lines |
| 2026-12-12 | read pfSense's syslog.inc (master) | no `-M` on syslogd's command line; remote contents and levels as listed |
| 2026-12-12 | read pfSense-pkg-syslog-ng 1.16.5 (syslogng.xml, syslog-ng_advanced.xml, syslog-ng.inc) | settings and objects as listed |
| 2026-12-12 | 19 synthetic EVE lines (up to 5.5 KB) over TCP with octet counting into Alloy 1.22.0 | all parsed whole (`tests/suricata-eve.py --alloy`) |
