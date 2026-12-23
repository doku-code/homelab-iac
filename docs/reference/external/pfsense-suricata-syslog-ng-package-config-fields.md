---
title: 'pfSense-pkg-suricata 7.0 and pfSense-pkg-syslog-ng 1.16.5: where each setting is stored'
description: 'Per key of services/suricata/suricata.yaml: the config path and encoding the package page writes, with file:line; new entries, uuids, defaults, post-save calls; unmapped keys.'
published: true
tags:
- api-reference
- current
- reference
- external
- pfsense
- suricata
- syslog-ng
- ids
- security
editor: markdown
date: '2026-12-15T00:00:00.000Z'
dateCreated: '2026-12-13T00:00:00.000Z'
---

# pfSense-pkg-suricata 7.0 and pfSense-pkg-syslog-ng 1.16.5: where each setting is stored

> **ID:** REF-pfsense-suricata-syslog-ng-package-config-fields · **Type:** api-reference · **Status:** current · **Updated:** 2026-12-15 · **Source:** Homelab/homelab-iac · commit [611201b2b214](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/611201b2b2146541aa39494a8fce840c14f881da/docs/reference/external/pfsense-suricata-syslog-ng-package-config-fields.md) · `docs/reference/external/pfsense-suricata-syslog-ng-package-config-fields.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/reference/external/pfsense-suricata-syslog-ng-package-config-fields.md)
>
> **Related:** [ADR-033 — Suricata on pfSense is a passive IDS on the LAN; its EVE events go through syslog-ng over TCP to Alloy](/docs/decisions/adr-033-suricata-on-pfsense-is-a-passive-ids-on-the-lan-its-eve-event) · [Suricata IDS on pfSense: baseline, staged activation, acceptance and rollback](/docs/guides/suricata-ids-activation) · [pfSense-pkg-suricata 7.0: settings, blocking options, EVE output and log management](/docs/reference/external/pfsense-pkg-suricata-7-0-settings-eve-output-and-log-management) · [FreeBSD syslogd's forwarding length on pfSense, and the pfSense syslog-ng package 1.16](/docs/reference/external/freebsd-syslogd-forward-length-and-pfsense-syslog-ng-package)

The terminal path of the [activation guide](/docs/guides/suricata-ids-activation#terminal-path-for-stages-1-and-2-instead-of-entering-the-forms)
(work package #588) writes the package settings itself. It must store exactly what the packages' own pages store on
*Save*. This reference records what those pages do, read from the sources. The machine-readable form, with every
source line's text, is [`services/suricata/pfsense-fields.yaml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/suricata/pfsense-fields.yaml);
`scripts/suricata-pfsense.py` reads it. The meaning of the settings and the choices behind them are in the
[settings reference](/docs/reference/external/pfsense-pkg-suricata-7-0-settings-eve-output-and-log-management) and the
[syslog-ng reference](/docs/reference/external/freebsd-syslogd-forward-length-and-pfsense-syslog-ng-package).

## Sources and the version caveat

- pfSense-pkg-suricata and pfSense-pkg-syslog-ng come from
  [pfsense/FreeBSD-ports](https://github.com/pfsense/FreeBSD-ports), branch `devel`, commit
  `a621624266b19a7f48b1f94a60821d2c2fc6ee4c`.
  - `security/pfSense-pkg-suricata` there is **7.0.8_13**. pfSense CE 2.9.0 installs **7.0.10**, and no public tree
    of that version was found.
  - `sysutils/pfSense-pkg-syslog-ng` is 1.16.5, the installed version.
- `pkg_edit.php`, the generic page that stores syslog-ng's forms, and the core files cited below (`filter.inc`,
  `config.lib.inc`, `util.inc`) come from
  [pfsense/pfsense](https://github.com/pfsense/pfsense), `master`, commit `9363ac5b8651a1c7a333180425ce7719070f95f9`.
- **Caveat, and how the script handles it:** every mapped field carries its source line's text (`anchor`). Before
  planning, the script looks up each anchor in the installed files on pfSense (paths under `files:` in the mapping,
  whitespace collapsed). If one anchor is missing, the script refuses: in that case 7.0.10's page no longer stores
  the field as mapped. When every anchor is present, the statements that store the fields are the same in the
  installed version.

File names in the table are the mapping's short names:

- `global` is `suricata_global.php`, `logs_mgmt` is `suricata_logs_mgmt.php`, `passlist_edit`,
  `interfaces_edit`, `interfaces`, `rulesets`, `sid_mgmt` and `download_updates` are the `suricata_*.php` pages
  under `/usr/local/www/suricata/`;
- `suricata_inc` and `suricata_defs` are `/usr/local/pkg/suricata/suricata.inc` and `suricata_defs.inc`;
- `syslogng_xml`, `syslogng_advanced_xml` and `syslogng_inc` are `/usr/local/pkg/syslogng.xml`,
  `syslog-ng_advanced.xml` and `syslog-ng.inc`;
- `pkg_edit` is `/usr/local/www/pkg_edit.php`.

Line numbers refer to the commits above.

## Encodings

- Suricata's checkboxes store `on`/`off`. Exceptions: the pass list flags and `eve_log_ethernet` store `yes`/`no`.
- syslog-ng's checkboxes are stored by `pkg_edit.php`, which writes `on` or nothing; `syslogng_resync()` reads
  nothing as off.
- A select stores the option's value verbatim. The script refuses a value that is not among the form's options.
- A SID list set to `none` leaves the key absent (sid_mgmt:190–220).
- `rulesets` holds the enabled rule file names joined by `||` (rulesets:134).
- The YAML's `autoflowbits` is stored as `autoflowbitrules`. Turning `ips_policy_enable` off also removes
  `ips_policy` and `ips_policy_mode`.
- `auto_manage_sids` lives in `config/0`, not on the instance.
- syslog-ng's `interfaces` stores the selected names joined by `,`. Localhost is offered as `lo0`.
- syslog-ng's object text is stored as base64 of the text, trimmed, with Unix newlines (pkg_edit:188).

## New entries, uuids, defaults

- **Pass list**: a new list gets `uuid` = `mt_rand(1, 65535)`. Its name must match `[a-zA-Z0-9_]+`. The flags are
  stored as `yes`/`no`, custom addresses under `address/item`.
- **Instance**: a new instance gets its `uuid` from `suricata_generate_id()` (suricata_inc:65), which draws
  `mt_rand(1, 65535)` and skips a value already used.
- **Instance defaults**: on the instance's first *Save*, `suricata_interfaces_edit.php` (lines 628–762) assigns the
  creation defaults after the posted fields. So the first *Save* forces `intf_promisc_mode=on`, `delayed_detect`,
  `intf_snaplen`, `mpm_algo` and `spm_algo`, whatever was entered; a second *Save* stores the entered values. The
  script builds the same entry in one step:
  - the form's defaults for the keys the page posts but the YAML does not name (`instance_new.form_defaults`, each
    with the `$pconfig` line it comes from);
  - then the creation defaults (`instance_new.creation_defaults`, 95 keys, and the host-OS and libhtp policies);
  - then the YAML's values.
- **Existing entries** keep their `uuid` and every key the YAML does not name. The package's markers
  (`suricata_config_ver`, `sid_list_migration`, …) are never written.
- syslog-ng's `_DEFAULT` source, destination and log objects belong to the package: `syslogng_resync()` rebuilds them
  from the General settings and sorts the list. The script never writes them and refuses if pfSense holds an object
  the YAML does not name.

## What runs after Save

| Page | Function | Source |
|---|---|---|
| Global Settings, Logs Mgmt, Pass Lists, Categories, SID Mgmt, Interfaces | `sync_suricata_package_config()`: rebuilds each enabled instance's files and installs the cron jobs; returns at once if there is no instance | global:257, interfaces_edit:770, suricata_inc:916 |
| Interfaces, start icon | `$rebuild_rules = true; sync_suricata_package_config(); $rebuild_rules = false; suricata_start($cfg, $if_real)` | interfaces:178–182 |
| Interfaces, stop icon | `suricata_stop($cfg, $if_real)` | interfaces:193 |
| Updates, *Update* | `/usr/local/bin/php -f /usr/local/pkg/suricata/suricata_check_for_rule_updates.php` (restarts only instances that are running) | download_updates:176 |
| syslog-ng General, Advanced | `syslogng_validate_general()`, the syntax test (`syslog-ng --syntax-only`), then `syslogng_resync()`: writes the configuration, starts or restarts the service when it is enabled, stops it and removes the file when it is not, calls `filter_configure()` | syslogng_xml:186/189, syslogng_advanced_xml:112, syslogng_inc:183/385 |

The script calls these same functions:

- `apply` calls the post-save functions. It writes `enable` neither for the instance nor for syslog-ng, and it
  writes `autoruleupdate=never_up`, so no rule download is scheduled.
- `start rules` saves the YAML's *Update Interval* (the sync installs the download job), then runs the updater.
- `start suricata` saves the instance's *Enable* and runs the start sequence. It does not call `suricata_start()`
  when the instance already runs.
- `start syslog-ng` saves syslog-ng's *Enable* and resyncs.
- `rollback` without approval only shows what it would write (`rollback_preview`: the copy parsed with
  `parse_xml_config()` and forced off as below, redacted) and the digest of that change and the state it was read
  from. With the digest it does the following:
  - re-reads and compares, as every write does;
  - stops the running instances;
  - restores the three sections from the copy;
  - sets every instance's `enable` to `off`, clears syslog-ng's `enable` and sets `autoruleupdate=never_up`,
    whatever the copy held;
  - calls both resyncs.

  With no instance left, the sync returns before its cron calls (suricata_inc:928). The rollback then removes the
  rule-download job with the package's own `suricata_rules_up_install_cron(false)` (suricata_inc:695).

Before every write, `config.xml` is read again with `config_read_file(false, false)` (config.lib.inc:1286; no
backup, no cache) and its package sections must hash as they did when the plan was made. The re-read replaces the
global configuration: the parsed file is set with `config_set_path('', $parsed_config)` (config.lib.inc:1327), which
for the empty path calls `array_set_path($config, ...)` on the global (config.lib.inc:1182, 1195), and
`array_set_path()` assigns the root (util.inc:4726, 4746). The configuration as it would be written must then have no
blocking, inline, drop, reject or modify setting on any instance, and a syslog-ng write must keep `interfaces=lo0`.
Only then does a copy of `/conf/config.xml` go to `/root/suricata-pfsense/config-<UTC to the microsecond>Z.xml`:
opened exclusively (`fopen` mode `x`), umask 077, mode 0600, in a directory that must be a real directory, mode 0700
or stricter and owned by the user running the program. The copies are never pruned: the rollback's default is the
oldest, and the plan prints their count and size.

The approval digest (`SURICATA_PFSENSE_PLAN`) covers the writes and the hash of the state they were computed from:
the same writes from another state (syslog-ng enabled in the web interface since the plan, say) are another
approval, because the packages' functions do something else with them. The syslog-ng objects are pinned to their
exact text (`SYSLOG_OBJECTS` in the driver), not filtered by a list of forbidden drivers.

## Beside the package sections

What the packages' own functions change when the script calls them; `plan` prints it for the writes it shows.

| Function | Changes | Source |
|---|---|---|
| `sync_suricata_package_config()` | Nothing while no instance exists (returns early). Otherwise: the instance's generated files only when it is enabled; `/usr/local/etc/rc.d/suricata.sh`; the `cron` section: the log-size check every 5 minutes (always), the rule download for any interval but `never_up`, the blocked-hosts job for `rm_blocked` other than `never_b` (the YAML has `never_b`) | suricata.inc:928, 945, 948, 951, 954 |
| `syslogng_resync()` | Writes `/usr/local/etc/syslog-ng.conf` while enabled, removes it while disabled; saves its own defaults with `write_config("syslog-ng: Settings saved")` when the generated configuration changed; reloads pf with `filter_configure()` | syslog-ng.inc:298, 407, 410 |
| The package's pf hook | `syslogng.xml` registers `syslogng_generate_rules` as `filter_rules_needed` (syslogng.xml:197–199). The function returns rules only for the type `rule` (syslog-ng.inc:287–288). pfSense's `discover_pkg_rules()` asks only for `filter`, `nat` and `pfearly` (filter.inc:1083, 3872, 4883; function at filter.inc:6098). The hook therefore adds **no rule**, for `lo0` or any interface: the reload rebuilds the existing ruleset unchanged. Even for `rule`, the function iterates over the comma-joined interface string as if it were an array, which yields nothing. | filter.inc: pfsense/pfsense `9363ac5b8651`, `src/etc/inc/filter.inc` |

Every line cited above is an anchor in the mapping (`calls`), looked up on pfSense before every plan.

## Known limitations

- The sources are 7.0.8_13's, and the installed package is 7.0.10 (the anchor check above).
- The core files `filter.inc`, `config.lib.inc` and `util.inc` were read from pfSense master, not from the 2.9.0
  tag; their anchors are checked on pfSense as well.
- `apply` on a running instance changes the stored settings only: the running Suricata keeps those it started with
  until the instance is restarted (apply prints this).
- A rollback leaves the removed instance's directories under `/usr/local/etc/suricata` in place, as deleting it in
  the web interface does. It also leaves the 5-minute log-size cron job (harmless; it checks the log directory's
  size) until the package is removed; the rollback prints the Suricata cron jobs left.
- Rule categories the YAML does not list are stored unchecked, including the 15 built-in events files it does not
  name.

Unmapped keys (the script refuses while they are in the YAML):

- `home_net_list.wanips`: 7.0.8_13's pass list form has no *WAN IPs* field, and its save does not write `wanips`
  (passlist_edit:135–139). `suricata_build_list()` reads `$list['wanips']` (suricata_inc:360) and adds the WAN
  address only when the value is `yes`. A list saved from the form therefore never includes the WAN address. The
  script refuses while the key is in the YAML. Resolving it means removing it from the YAML (the form's behaviour) or
  mapping it from 7.0.10's source.

## Verification

- `tests/suricata-pfsense.py`, offline, checks:
  - the plan against a copy of the live sections (both packages installed, defaults, no interface);
  - idempotence and every refusal, including syslog-ng beyond its one listener and target;
  - the PHP program's order of operations before each write (static checks: no PHP interpreter in CI);
  - that each mapped field has its source line, and that this table matches the mapping.
- Not verified: the installed 7.0.10 files themselves. The anchor check does that on pfSense at every plan.

## Field table

Generated from the mapping: `scripts/suricata-pfsense.py fields-table`. `tests/suricata-pfsense.py` fails when this
table differs from the mapping.

| YAML key | Stored at (`installedpackages/…`) | Encoding | Source (file:line) |
|---|---|---|---|
| `global.enable_etopen_rules` | `suricata/config/0/enable_etopen_rules` | on/off | global:141 |
| `global.enable_etpro_rules` | `suricata/config/0/enable_etpro_rules` | on/off | global:142 |
| `global.enable_vrt_rules` | `suricata/config/0/enable_vrt_rules` | on/off | global:139 |
| `global.snortcommunityrules` | `suricata/config/0/snortcommunityrules` | on/off | global:140 |
| `global.enable_feodo_botnet_c2_rules` | `suricata/config/0/enable_feodo_botnet_c2_rules` | on/off | global:149 |
| `global.enable_abuse_ssl_blacklist_rules` | `suricata/config/0/enable_abuse_ssl_blacklist_rules` | on/off | global:150 |
| `global.enable_extra_rules` | `suricata/config/0/enable_extra_rules` | on/off | global:151 |
| `global.hide_deprecated_rules` | `suricata/config/0/hide_deprecated_rules` | on/off | global:144 |
| `global.autoruleupdate` | `suricata/config/0/autoruleupdate` | one of `never_up`, `6h_up`, `12h_up`, `1d_up`, `4d_up`, `7d_up`, `28d_up` | global:218 |
| `global.autoruleupdatetime` | `suricata/config/0/autoruleupdatetime` | HH:MM | global:233 |
| `global.live_swap_updates` | `suricata/config/0/live_swap_updates` | on/off | global:240 |
| `global.autogeoipupdate` | `suricata/config/0/autogeoipupdate` | on/off | global:143 |
| `global.rm_blocked` | `suricata/config/0/rm_blocked` | one of `never_b`, `15m_b`, `30m_b`, `1h_b`, `3h_b`, `6h_b`, `12h_b`, `1d_b`, `4d_b`, `7d_b`, `28d_b` | global:217 |
| `global.log_to_systemlog` | `suricata/config/0/log_to_systemlog` | on/off | global:235 |
| `global.forcekeepsettings` | `suricata/config/0/forcekeepsettings` | on/off | global:241 |
| `global.clearblocks` | `suricata/config/0/clearblocks` | on/off | global:242 |
| `log_management.enable_log_mgmt` | `suricata/config/0/enable_log_mgmt` | on/off | logs_mgmt:109 |
| `log_management.clearlogs` | `suricata/config/0/clearlogs` | on/off | logs_mgmt:130 |
| `log_management.suricataloglimit` | `suricata/config/0/suricataloglimit` | on/off | logs_mgmt:131 |
| `log_management.suricataloglimitsize` | `suricata/config/0/suricataloglimitsize` | decimal | logs_mgmt:132 |
| `log_management.eve_log_limit_size` | `suricata/config/0/eve_log_limit_size` | one of `0`, `50`, `150`, `250`, `500`, `750`, `1000`, `2000`, `5000`, `10000` | logs_mgmt:146 |
| `log_management.eve_log_retention` | `suricata/config/0/eve_log_retention` | one of `0`, `24`, `168`, `336`, `720`, `1080`, `2160`, `4320`, `8766`, `26298` | logs_mgmt:147 |
| `log_management.alert_log_limit_size` | `suricata/config/0/alert_log_limit_size` | one of `0`, `50`, `150`, `250`, `500`, `750`, `1000`, `2000`, `5000`, `10000` | logs_mgmt:133 |
| `log_management.alert_log_retention` | `suricata/config/0/alert_log_retention` | one of `0`, `24`, `168`, `336`, `720`, `1080`, `2160`, `4320`, `8766`, `26298` | logs_mgmt:134 |
| `log_management.stats_log_limit_size` | `suricata/config/0/stats_log_limit_size` | one of `0`, `50`, `150`, `250`, `500`, `750`, `1000`, `2000`, `5000`, `10000` | logs_mgmt:139 |
| `log_management.stats_log_retention` | `suricata/config/0/stats_log_retention` | one of `0`, `24`, `168`, `336`, `720`, `1080`, `2160`, `4320`, `8766`, `26298` | logs_mgmt:140 |
| `log_management.sid_changes_log_limit_size` | `suricata/config/0/sid_changes_log_limit_size` | one of `0`, `50`, `150`, `250`, `500`, `750`, `1000`, `2000`, `5000`, `10000` | logs_mgmt:148 |
| `log_management.sid_changes_log_retention` | `suricata/config/0/sid_changes_log_retention` | one of `0`, `24`, `168`, `336`, `720`, `1080`, `2160`, `4320`, `8766`, `26298` | logs_mgmt:149 |
| `log_management.http_log_limit_size` | `suricata/config/0/http_log_limit_size` | one of `0`, `50`, `150`, `250`, `500`, `750`, `1000`, `2000`, `5000`, `10000` | logs_mgmt:137 |
| `log_management.tls_log_limit_size` | `suricata/config/0/tls_log_limit_size` | one of `0`, `50`, `150`, `250`, `500`, `750`, `1000`, `2000`, `5000`, `10000` | logs_mgmt:141 |
| `home_net_list.localnets` | `suricata/passlist/item[home_net_site]/localnets` | on→yes, off→no | passlist_edit:135 |
| `home_net_list.wangateips` | `suricata/passlist/item[home_net_site]/wangateips` | on→yes, off→no | passlist_edit:136 |
| `home_net_list.wandnsips` | `suricata/passlist/item[home_net_site]/wandnsips` | on→yes, off→no | passlist_edit:137 |
| `home_net_list.vips` | `suricata/passlist/item[home_net_site]/vips` | on→yes, off→no | passlist_edit:138 |
| `home_net_list.vpnips` | `suricata/passlist/item[home_net_site]/vpnips` | on→yes, off→no | passlist_edit:139 |
| `interfaces[lan].settings.enable` | `suricata/rule[lan]/enable` | on/off | interfaces_edit:458 |
| `interfaces[lan].settings.interface` | `suricata/rule[lan]/interface` | interface name | interfaces_edit:457 |
| `interfaces[lan].settings.descr` | `suricata/rule[lan]/descr` | text (escaped by htmlspecialchars) | interfaces_edit:461 |
| `interfaces[lan].settings.alertsystemlog` | `suricata/rule[lan]/alertsystemlog` | on/off | interfaces_edit:515 |
| `interfaces[lan].settings.enable_stats_collection` | `suricata/rule[lan]/enable_stats_collection` | on/off | interfaces_edit:466 |
| `interfaces[lan].settings.stats_upd_interval` | `suricata/rule[lan]/stats_upd_interval` | decimal | interfaces_edit:469 |
| `interfaces[lan].settings.enable_stats_log` | `suricata/rule[lan]/enable_stats_log` | on/off | interfaces_edit:467 |
| `interfaces[lan].settings.enable_telegraf_stats` | `suricata/rule[lan]/enable_telegraf_stats` | on/off | interfaces_edit:470 |
| `interfaces[lan].settings.enable_http_log` | `suricata/rule[lan]/enable_http_log` | on/off | interfaces_edit:472 |
| `interfaces[lan].settings.enable_tls_log` | `suricata/rule[lan]/enable_tls_log` | on/off | interfaces_edit:474 |
| `interfaces[lan].settings.enable_tls_store` | `suricata/rule[lan]/enable_tls_store` | on/off | interfaces_edit:476 |
| `interfaces[lan].settings.enable_file_store` | `suricata/rule[lan]/enable_file_store` | on/off | interfaces_edit:483 |
| `interfaces[lan].settings.enable_pcap_log` | `suricata/rule[lan]/enable_pcap_log` | on/off | interfaces_edit:480 |
| `interfaces[lan].settings.enable_verbose_logging` | `suricata/rule[lan]/enable_verbose_logging` | on/off | interfaces_edit:462 |
| `interfaces[lan].settings.enable_eve_log` | `suricata/rule[lan]/enable_eve_log` | on/off | interfaces_edit:518 |
| `interfaces[lan].settings.eve_output_type` | `suricata/rule[lan]/eve_output_type` | one of `regular`, `syslog`, `redis`, `unix_dgram`, `unix_stream` | interfaces_edit:519 |
| `interfaces[lan].settings.eve_log_ethernet` | `suricata/rule[lan]/eve_log_ethernet` | on→yes, off→no | interfaces_edit:525 |
| `interfaces[lan].settings.eve_log_alerts_xff` | `suricata/rule[lan]/eve_log_alerts_xff` | on/off | interfaces_edit:531 |
| `interfaces[lan].settings.eve_log_alerts` | `suricata/rule[lan]/eve_log_alerts` | on/off | interfaces_edit:526 |
| `interfaces[lan].settings.eve_log_alerts_payload` | `suricata/rule[lan]/eve_log_alerts_payload` | one of `off`, `only-base64`, `only-printable`, `on` | interfaces_edit:527 |
| `interfaces[lan].settings.eve_log_alerts_packet` | `suricata/rule[lan]/eve_log_alerts_packet` | on/off | interfaces_edit:528 |
| `interfaces[lan].settings.eve_log_alerts_http` | `suricata/rule[lan]/eve_log_alerts_http` | on/off | interfaces_edit:530 |
| `interfaces[lan].settings.eve_log_alerts_metadata` | `suricata/rule[lan]/eve_log_alerts_metadata` | on/off | interfaces_edit:529 |
| `interfaces[lan].settings.eve_log_alerts_verdict` | `suricata/rule[lan]/eve_log_alerts_verdict` | on/off | interfaces_edit:535 |
| `interfaces[lan].settings.eve_log_alerts_tagged` | `suricata/rule[lan]/eve_log_alerts_tagged` | on/off | interfaces_edit:536 |
| `interfaces[lan].settings.eve_log_drops` | `suricata/rule[lan]/eve_log_drops` | on/off | interfaces_edit:537 |
| `interfaces[lan].settings.eve_log_anomaly` | `suricata/rule[lan]/eve_log_anomaly` | on/off | interfaces_edit:541 |
| `interfaces[lan].settings.eve_log_anomaly_type_decode` | `suricata/rule[lan]/eve_log_anomaly_type_decode` | on/off | interfaces_edit:542 |
| `interfaces[lan].settings.eve_log_anomaly_type_stream` | `suricata/rule[lan]/eve_log_anomaly_type_stream` | on/off | interfaces_edit:543 |
| `interfaces[lan].settings.eve_log_anomaly_type_applayer` | `suricata/rule[lan]/eve_log_anomaly_type_applayer` | on/off | interfaces_edit:544 |
| `interfaces[lan].settings.eve_log_anomaly_packethdr` | `suricata/rule[lan]/eve_log_anomaly_packethdr` | on/off | interfaces_edit:545 |
| `interfaces[lan].settings.eve_log_stats` | `suricata/rule[lan]/eve_log_stats` | on/off | interfaces_edit:563 |
| `interfaces[lan].settings.eve_log_stats_totals` | `suricata/rule[lan]/eve_log_stats_totals` | on/off | interfaces_edit:571 |
| `interfaces[lan].settings.eve_log_stats_deltas` | `suricata/rule[lan]/eve_log_stats_deltas` | on/off | interfaces_edit:572 |
| `interfaces[lan].settings.eve_log_stats_threads` | `suricata/rule[lan]/eve_log_stats_threads` | on/off | interfaces_edit:573 |
| `interfaces[lan].settings.eve_log_dns` | `suricata/rule[lan]/eve_log_dns` | on/off | interfaces_edit:547 |
| `interfaces[lan].settings.eve_log_tls` | `suricata/rule[lan]/eve_log_tls` | on/off | interfaces_edit:548 |
| `interfaces[lan].settings.eve_log_http` | `suricata/rule[lan]/eve_log_http` | on/off | interfaces_edit:546 |
| `interfaces[lan].settings.eve_log_http2` | `suricata/rule[lan]/eve_log_http2` | on/off | interfaces_edit:569 |
| `interfaces[lan].settings.eve_log_flow` | `suricata/rule[lan]/eve_log_flow` | on/off | interfaces_edit:564 |
| `interfaces[lan].settings.eve_log_netflow` | `suricata/rule[lan]/eve_log_netflow` | on/off | interfaces_edit:565 |
| `interfaces[lan].settings.eve_log_files` | `suricata/rule[lan]/eve_log_files` | on/off | interfaces_edit:560 |
| `interfaces[lan].settings.eve_log_dhcp` | `suricata/rule[lan]/eve_log_dhcp` | on/off | interfaces_edit:549 |
| `interfaces[lan].settings.eve_log_ssh` | `suricata/rule[lan]/eve_log_ssh` | on/off | interfaces_edit:561 |
| `interfaces[lan].settings.eve_log_smtp` | `suricata/rule[lan]/eve_log_smtp` | on/off | interfaces_edit:562 |
| `interfaces[lan].settings.eve_log_smb` | `suricata/rule[lan]/eve_log_smb` | on/off | interfaces_edit:551 |
| `interfaces[lan].settings.eve_log_ftp` | `suricata/rule[lan]/eve_log_ftp` | on/off | interfaces_edit:568 |
| `interfaces[lan].settings.eve_log_quic` | `suricata/rule[lan]/eve_log_quic` | on/off | interfaces_edit:557 |
| `interfaces[lan].settings.eve_log_ikev2` | `suricata/rule[lan]/eve_log_ikev2` | on/off | interfaces_edit:553 |
| `interfaces[lan].settings.eve_log_krb5` | `suricata/rule[lan]/eve_log_krb5` | on/off | interfaces_edit:552 |
| `interfaces[lan].settings.eve_log_nfs` | `suricata/rule[lan]/eve_log_nfs` | on/off | interfaces_edit:550 |
| `interfaces[lan].settings.eve_log_pgsql` | `suricata/rule[lan]/eve_log_pgsql` | on/off | interfaces_edit:556 |
| `interfaces[lan].settings.eve_log_rdp` | `suricata/rule[lan]/eve_log_rdp` | on/off | interfaces_edit:558 |
| `interfaces[lan].settings.eve_log_rfb` | `suricata/rule[lan]/eve_log_rfb` | on/off | interfaces_edit:570 |
| `interfaces[lan].settings.eve_log_sip` | `suricata/rule[lan]/eve_log_sip` | on/off | interfaces_edit:559 |
| `interfaces[lan].settings.eve_log_snmp` | `suricata/rule[lan]/eve_log_snmp` | on/off | interfaces_edit:566 |
| `interfaces[lan].settings.eve_log_tftp` | `suricata/rule[lan]/eve_log_tftp` | on/off | interfaces_edit:554 |
| `interfaces[lan].settings.eve_log_mqtt` | `suricata/rule[lan]/eve_log_mqtt` | on/off | interfaces_edit:567 |
| `interfaces[lan].settings.eve_log_bittorrent` | `suricata/rule[lan]/eve_log_bittorrent` | on/off | interfaces_edit:555 |
| `interfaces[lan].settings.eve_log_drop` | `suricata/rule[lan]/eve_log_drop` | on/off | interfaces_edit:584 |
| `interfaces[lan].settings.blockoffenders` | `suricata/rule[lan]/blockoffenders` | on/off | interfaces_edit:504 |
| `interfaces[lan].settings.ips_mode` | `suricata/rule[lan]/ips_mode` | one of `ips_mode_legacy`, `ips_mode_inline` | interfaces_edit:505 |
| `interfaces[lan].settings.blockoffenderskill` | `suricata/rule[lan]/blockoffenderskill` | on/off | interfaces_edit:507 |
| `interfaces[lan].settings.blockoffendersip` | `suricata/rule[lan]/blockoffendersip` | one of `src`, `dst`, `both` | interfaces_edit:510 |
| `interfaces[lan].settings.block_drops_only` | `suricata/rule[lan]/block_drops_only` | on/off | interfaces_edit:508 |
| `interfaces[lan].settings.passlistname` | `suricata/rule[lan]/passlistname` | pass list name, default or none | interfaces_edit:511 |
| `interfaces[lan].settings.runmode` | `suricata/rule[lan]/runmode` | one of `autofp`, `workers`, `single` | interfaces_edit:495 |
| `interfaces[lan].settings.autofp_scheduler` | `suricata/rule[lan]/autofp_scheduler` | one of `hash`, `ippair` | interfaces_edit:496 |
| `interfaces[lan].settings.max_pending_packets` | `suricata/rule[lan]/max_pending_packets` | decimal | interfaces_edit:497 |
| `interfaces[lan].settings.detect_eng_profile` | `suricata/rule[lan]/detect_eng_profile` | one of `low`, `medium`, `high` | interfaces_edit:500 |
| `interfaces[lan].settings.mpm_algo` | `suricata/rule[lan]/mpm_algo` | one of `auto`, `ac`, `ac-bs`, `ac-ks`, `hs` | interfaces_edit:501 |
| `interfaces[lan].settings.spm_algo` | `suricata/rule[lan]/spm_algo` | one of `auto`, `bm`, `hs` | interfaces_edit:502 |
| `interfaces[lan].settings.sgh_mpm_context` | `suricata/rule[lan]/sgh_mpm_context` | one of `auto`, `full`, `single` | interfaces_edit:503 |
| `interfaces[lan].settings.delayed_detect` | `suricata/rule[lan]/delayed_detect` | on/off | interfaces_edit:585 |
| `interfaces[lan].settings.intf_promisc_mode` | `suricata/rule[lan]/intf_promisc_mode` | on/off | interfaces_edit:586 |
| `interfaces[lan].settings.intf_snaplen` | `suricata/rule[lan]/intf_snaplen` | decimal | interfaces_edit:499 |
| `interfaces[lan].settings.homelistname` | `suricata/rule[lan]/homelistname` | pass list name or default | interfaces_edit:512 |
| `interfaces[lan].settings.externallistname` | `suricata/rule[lan]/externallistname` | pass list name or default | interfaces_edit:513 |
| `interfaces[lan].settings.suppresslistname` | `suricata/rule[lan]/suppresslistname` | suppress list name or default | interfaces_edit:514 |
| `interfaces[lan].rules.rulesets` | `suricata/rule[lan]/rulesets` | file names joined by \|\| | rulesets:134 |
| `interfaces[lan].rules.autoflowbits` | `suricata/rule[lan]/autoflowbitrules` | on/off | rulesets:137 |
| `interfaces[lan].rules.ips_policy_enable` | `suricata/rule[lan]/ips_policy_enable` | on/off | rulesets:124 |
| `interfaces[lan].sid_management.auto_manage_sids` | `suricata/config/0/auto_manage_sids` | on/off | sid_mgmt:179 |
| `interfaces[lan].sid_management.enable_sid_file` | `suricata/rule[lan]/enable_sid_file` | none→key absent, else list name | sid_mgmt:190 |
| `interfaces[lan].sid_management.disable_sid_file` | `suricata/rule[lan]/disable_sid_file` | none→key absent, else list name | sid_mgmt:197 |
| `interfaces[lan].sid_management.modify_sid_file` | `suricata/rule[lan]/modify_sid_file` | none→key absent, else list name | sid_mgmt:204 |
| `interfaces[lan].sid_management.drop_sid_file` | `suricata/rule[lan]/drop_sid_file` | none→key absent, else list name | sid_mgmt:212 |
| `interfaces[lan].sid_management.reject_sid_file` | `suricata/rule[lan]/reject_sid_file` | none→key absent, else list name | sid_mgmt:220 |
| `syslog_ng.general.enable` | `syslogng/config/0/enable` | on→on, off→'' | syslogng_xml:63 |
| `syslog_ng.general.interfaces` | `syslogng/config/0/interfaces` | names joined by , | syslogng_xml:69 |
| `syslog_ng.general.default_protocol` | `syslogng/config/0/default_protocol` | one of `udp`, `tcp`, `tls` | syslogng_xml:77 |
| `syslog_ng.general.default_port` | `syslogng/config/0/default_port` | text (escaped by htmlspecialchars) | syslogng_xml:118 |
| `syslog_ng.general.default_logdir` | `syslogng/config/0/default_logdir` | text (escaped by htmlspecialchars) | syslogng_xml:126 |
| `syslog_ng.general.default_logfile` | `syslogng/config/0/default_logfile` | text (escaped by htmlspecialchars) | syslogng_xml:134 |
| `syslog_ng.general.archive_frequency` | `syslogng/config/0/archive_frequency` | one of `daily`, `weekly`, `monthly` | syslogng_xml:142 |
| `syslog_ng.general.compress_archives` | `syslogng/config/0/compress_archives` | on→on, off→'' | syslogng_xml:155 |
| `syslog_ng.general.max_archives` | `syslogng/config/0/max_archives` | text (escaped by htmlspecialchars) | syslogng_xml:172 |
| `syslog_ng.objects[]` | `syslogngadvanced/config[]`: objectname, objecttype, objectparameters (base64 of the trimmed text), description | type one of options, source, destination, log, filter, parser, rewrite, template | syslogng_advanced_xml:96, pkg_edit:188 |
| `home_net_list.wanips` | **unmapped**: the pass list form of 7.0.8_13 has no WAN IPs field and its save never writes wanips; suricata_build_list reads $list\['wanips'\] and adds the WAN address only when it is 'yes' | | passlist_edit:135, suricata_inc:360 |
