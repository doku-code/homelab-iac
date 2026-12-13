---
title: 'pfSense-pkg-suricata 7.0: settings, blocking options, EVE output and log management'
description: The Suricata package's configuration keys and form labels, its blocking options, EVE outputs, log rotation and rule updates; read from the package source 7.0.8_13 (offered as 7.0.10).
published: true
tags:
- api-reference
- current
- reference
- external
- pfsense
- suricata
- ids
- security
editor: markdown
date: '2026-12-12T00:00:00.000Z'
dateCreated: '2026-12-12T00:00:00.000Z'
---

# pfSense-pkg-suricata 7.0: settings, blocking options, EVE output and log management

> **ID:** REF-pfsense-pkg-suricata-7-0-settings-eve-output-and-log-management · **Type:** api-reference · **Status:** current · **Updated:** 2026-12-12 · **Source:** Homelab/homelab-iac · commit [0ccc51e60c99](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/0ccc51e60c990a5b2ba53a06e2ea0f0dde83f0a1/docs/reference/external/pfsense-pkg-suricata-7-0-settings-eve-output-and-log-management.md) · `docs/reference/external/pfsense-pkg-suricata-7-0-settings-eve-output-and-log-management.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/reference/external/pfsense-pkg-suricata-7-0-settings-eve-output-and-log-management.md)

## Purpose

The exact settings of [services/suricata/suricata.yaml](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/suricata/suricata.yaml) (work package #542,
[ADR-033](/docs/decisions/adr-033-suricata-on-pfsense-is-a-passive-ids-on-the-lan-its-eve-event)) are the package's
own configuration keys. This records what the package's source says about them, so the desired state names real
options.

## Endpoint or function

The package's web pages and the generator of `suricata.yaml` \[verified: source\]:
`files/usr/local/www/suricata/suricata_interfaces_edit.php` (per-interface settings, config
`installedpackages/suricata/rule/<n>`), `suricata_global.php` and `suricata_logs_mgmt.php` (config
`installedpackages/suricata/config/0`), `suricata_passlist_edit.php`, `suricata_sid_mgmt.php`, `suricata_rulesets.php`;
`files/usr/local/pkg/suricata/suricata_generate_yaml.php` and `suricata_yaml_template.inc` (what each key becomes in
Suricata's configuration); `suricata.inc` and `suricata_check_cron_misc.inc` (rotation, cron).

**Version caveat**: the public port tree's newest is 7.0.8_13 (last change 2026-02-05); pfSense CE 2.9.0 offers
7.0.10. Keys and labels below are 7.0.8_13's; confirm them on the installed form \[verified: source, not on 7.0.10\].

## Parameters

Interface (Services > Suricata > Interfaces > Edit), the keys that matter \[verified: source\]:

| Key | Form label | Values, default | Note |
|---|---|---|---|
| `enable`, `interface`, `descr` | Enable, Interface, Description | | |
| `blockoffenders` | Block Offenders | on/off, off | the master switch of every blocking mode |
| `ips_mode` | IPS Mode | `ips_mode_legacy` (Legacy Mode, copies of packets, blocks by pf table), `ips_mode_inline` (Inline Mode, netmap, in the packet path) | read only with Block Offenders on |
| `blockoffenderskill` | Kill States | on/off | Legacy Mode: kills existing states of a blocked host |
| `blockoffendersip` | Which IP to Block | `src`, `dst`, `both` (default) | |
| `block_drops_only` | Block On DROP Only | on/off | |
| `passlistname` | Pass List | a list or `none` | addresses never blocked |
| `alertsystemlog` (+ `_facility`, `_priority`) | Send Alerts to System Log | on/off; LOCAL1 default facility | the form: "the FreeBSD syslog daemon will automatically truncate exported messages to 480 bytes max" |
| `enable_eve_log` | EVE JSON Log | on/off | |
| `eve_output_type` | EVE Output Type | `regular` (FILE, "suggested and the default"), `syslog`, `redis`, `unix_dgram`, `unix_stream` | FILE writes `eve.json` in the instance's log directory |
| `eve_systemlog_facility`, `eve_systemlog_priority` | EVE Syslog Output Facility / Priority | default `local1`, `info` | only for `syslog`; identity "suricata" |
| `eve_log_alerts` | EVE Log Alerts | on/off | |
| `eve_log_alerts_payload` | EVE Log Alert Payload Data Formats | `off`, `only-base64`, `only-printable`, `on` (both) | also drives `http-body` |
| `eve_log_alerts_packet`, `eve_log_alerts_metadata`, `eve_log_alerts_verdict`, `eve_log_alerts_tagged` | Alert Payloads (packet), App Layer Metadata, Engine Verdict, Tagged Packets | on/off | `metadata: yes` adds the rule's metadata and app-layer context |
| `eve_log_drops` (+ `eve_log_alert_drops`, `_verdict`, `_flows`) | EVE Log Drops | on/off | |
| `eve_log_anomaly` (+ `_type_decode`, `_type_stream`, `_type_applayer`, `_packethdr`) | EVE Log Anomalies | on/off each | |
| `eve_log_stats` (+ `_totals`, `_deltas`, `_threads`) | Perf Stats | on/off each | |
| `eve_log_<type>` | DNS, TLS Handshakes, HTTP, HTTP2, Flows, Net Flows, Tracked Files, DHCP Messages, SSH Handshakes, SMTP, SMB, FTP, QUICv1, IKE, Kerberos, NFS, PostgreSQL, RDP, RFB, SIP, SNMP, TFTP, MQTT, BitTorrent, Dropped Traffic | on/off | each adds an EVE type |
| `eve_log_ethernet` | EVE Ethernet MAC | on/off | |
| `enable_stats_collection`, `stats_upd_interval` | Enable Stats Collection, Stats Update Interval | interval default 10 s | |
| `enable_stats_log`, `enable_http_log`, `enable_tls_log`, `enable_tls_store`, `enable_file_store`, `enable_pcap_log` | the legacy text logs, TLS certificate store, File-Store, Packet Log | on/off | pcap: `max_pcap_log_size` 32 MB, `max_pcap_log_files` 100 by default |
| `runmode` | Run Mode | `autofp` (recommended for IDS), `workers`, `single` | |
| `detect_eng_profile`, `mpm_algo`, `spm_algo`, `sgh_mpm_context` | Detect-Engine Profile (medium), matchers (auto: Hyperscan if available) | | |
| `intf_promisc_mode`, `intf_snaplen` | Promiscuous Mode, Interface PCAP Snaplen (1518) | | snaplen only for IDS or Legacy Mode |
| `homelistname`, `externallistname`, `suppresslistname` | Home Net, External Net, Alert Suppression and Filtering | a list or `default` | |

Global settings (Services > Suricata > Global Settings) \[verified: source\]: `enable_etopen_rules`, `enable_etpro_rules`
(+ `etprocode`), `enable_vrt_rules` (+ `oinkcode`), `snortcommunityrules`, `enable_feodo_botnet_c2_rules`,
`enable_abuse_ssl_blacklist_rules`, `enable_extra_rules`, `hide_deprecated_rules`; `autoruleupdate` (`never_up`,
`6h_up`, `12h_up`, `1d_up`, `4d_up`, `7d_up`, `28d_up`; the form's hint: 12 hours), `autoruleupdatetime` (HH:MM),
`live_swap_updates` (reload rules without a restart), `autogeoipupdate` (GeoLite2, needs a MaxMind key), `rm_blocked`
(`never_b` …, Legacy blocking only), `log_to_systemlog`, `forcekeepsettings`, `clearblocks`. ET Open downloads from
`https://rules.emergingthreats.net/` (`emerging.rules.tar.gz`), rule files prefixed `emerging-`.

Logs management (Services > Suricata > Logs Mgmt) \[verified: source\]: `enable_log_mgmt`, `clearlogs`,
`suricataloglimit` + `suricataloglimitsize` (MB; default 20 % of free space on /var), per log `<log>_limit_size` (KB:
0, 50, 150, 250, 500, 750, 1000, 2000, 5000, 10000; EVE default 5000) and `<log>_retention` (hours: 0, 24, 168, 336,
720 …; EVE default 168).

Pass lists (also used for HOME_NET) \[verified: source\]: `localnets`, `wanips`, `wangateips`, `wandnsips`, `vips`,
`vpnips`, plus addresses or aliases. The `default` HOME_NET includes all of them (WAN gateway and WAN DNS servers too).

SID management \[verified: source\]: `auto_manage_sids`, `sid_state_order`, `enable_sid_file`, `disable_sid_file`,
`modify_sid_file`, `drop_sid_file`, `reject_sid_file`. Categories: `rulesets` (file names joined by `||`),
`autoflowbitrules`, `ips_policy_enable` + `ips_policy` + `ips_policy_mode`.

## Request

What the generator writes for EVE (`suricata_yaml_template.inc`) \[verified: source\]:

```yaml
  - eve-log:
      enabled: {$enable_eve_log}
      filetype: {$eve_output_type}       # regular | syslog | redis | unix_dgram | unix_stream
      filename: {$eve_output_filename}   # eve.json for regular
      identity: "suricata"
      facility: {$eve_systemlog_facility}
      level: {$eve_systemlog_priority}
      types: ...                          # one entry per enabled eve_log_* key
```

## Response

Files under `/var/log/suricata/suricata_<real interface><uuid>/` (`SURICATALOGDIR`): `eve.json` and the legacy logs.

## Usage example

The site's desired settings: [services/suricata/suricata.yaml](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/suricata/suricata.yaml).

## Known limitations

- Rotation (`suricata_check_rotate_log`): a cron job every 5 minutes renames a log over its size limit to
  `<name>.<timestamp>` and signals Suricata (SIGHUP) to reopen; rotated files older than the retention are deleted.
  When the directory exceeds its total limit, logs are truncated and Suricata is signalled \[verified: source\].
- No REST or other supported write interface for these settings in pfSense CE; settings are entered in the web
  interface (or restored with a whole `config.xml` area).
- ET Open file list for Suricata 8.0 (read 2026-12-12 at `rules.emergingthreats.net/open/suricata-8.0.0/rules/`): 46
  `emerging-*.rules` files, listed in `tests/suricata-eve.py` \[verified: documentation\].

## Verification

| Date | Method | Result |
|------|--------|--------|
| 2026-12-12 | read the package files named above at pfsense/FreeBSD-ports devel (7.0.8_13) | keys, labels, defaults, generator and rotation as listed |
| 2026-12-12 | listed ET Open's rule directory for Suricata 8.0.0 | 46 rule files |
| 2026-12-12 | not verified | the 7.0.10 form on the site (no access); the operator confirms at installation |
