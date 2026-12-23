---
title: 'Suricata IDS on pfSense: baseline, staged activation, acceptance and rollback'
description: 'Switching on the passive IDS of ADR-033: resource baseline and thresholds, four stages with non-disruptive validation, rollback, and the text of the operator''s decision work package.'
published: true
tags:
- guide
- draft
- security
- ids
- suricata
- pfsense
- observability
- acceptance
editor: markdown
date: '2026-12-23T00:00:00.000Z'
dateCreated: '2026-12-12T00:00:00.000Z'
---

# Suricata IDS on pfSense: baseline, staged activation, acceptance and rollback

> **ID:** GUIDE-suricata-ids-activation · **Type:** guide · **Status:** draft · **Updated:** 2026-12-23 · **Source:** Homelab/homelab-iac · commit [aaad9f28146e](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/aaad9f28146e8f93bdc9eb8cea002a925f31fac3/docs/guides/suricata-ids-activation.md) · `docs/guides/suricata-ids-activation.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/guides/suricata-ids-activation.md)
>
> **Related:** [ADR-033 — Suricata on pfSense is a passive IDS on the LAN; its EVE events go through syslog-ng over TCP to Alloy](/docs/decisions/adr-033-suricata-on-pfsense-is-a-passive-ids-on-the-lan-its-eve-event) · [Security operations platform: Suricata on pfSense as a passive IDS, everything else outside](/docs/architecture/security-operations-platform) · [Firewall log pipeline](/docs/guides/firewall-log-pipeline) · [pfSense-pkg-suricata 7.0: settings, blocking options, EVE output and log management](/docs/reference/external/pfsense-pkg-suricata-7-0-settings-eve-output-and-log-management) · [FreeBSD syslogd's forwarding length on pfSense, and the pfSense syslog-ng package 1.16](/docs/reference/external/freebsd-syslogd-forward-length-and-pfsense-syslog-ng-package) · [pfSense-pkg-suricata 7.0 and pfSense-pkg-syslog-ng 1.16.5: where each setting is stored](/docs/reference/external/pfsense-suricata-syslog-ng-package-config-fields) · [OpenProject structure as code](/docs/guides/openproject-structure)

The passive IDS of [ADR-033](/docs/decisions/adr-033-suricata-on-pfsense-is-a-passive-ids-on-the-lan-its-eve-event)
([architecture](/docs/architecture/security-operations-platform)) is switched on in stages, each with a measurement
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
# alerts per hour by severity, and what must stay empty
sum by (severity) (count_over_time({job="suricata", event_type="alert"} [1h]))
count_over_time({job="suricata", event_type="drop"} [24h])
count_over_time({job="suricata", event_type="alert"} | alert_action="blocked" [24h])
count_over_time({job="suricata", event_type="invalid"} [24h])
```

The `drop` and `blocked` queries only show an engine that drops packets (Inline mode, or drop rules where the engine
drops): the desired state turns EVE drop logging off, so a `drop` event can not appear either way. They do **not** show
Legacy-mode blocking, which the pfSense plugin does by adding the offender to the pf table `snort2c` after the engine's
alert, while EVE keeps writing `"action":"allowed"` (read in the package's source, not yet seen on the box). The
independent check for "nothing blocks" is therefore on pfSense: *Diagnostics > Tables* → `snort2c` empty (or `pfctl -t
snort2c -T show` at the console), the *Blocked* tab of Suricata empty, and each instance's `blockoffenders` still `off`
in the saved configuration (*Diagnostics > Edit File*, `/conf/config.xml`, under `installedpackages/suricata/rule`; or
the interface's form) with `alert-pf: enabled: no` in the instance's generated `suricata.yaml`. It is done by hand at
each stage and once a day in stage 3; no metric carries the table.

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
| Available memory | at least 2 GiB at all times, the daily rule reload's peak included; swap used stays 0 | 7.3 GiB in all; Suricata with ET Open is expected at 0.5 to 1.5 GiB steady, and a live rule swap (04:17) holds the old and the new rule set in memory together, up to about twice that for a few minutes: measured at stage 1 |
| Capture loss | `kernel_drops / kernel_packets` below 0.1 % over 24 h | what the sensor misses |
| Interface drops on igc0 and re0 | no increase over the baseline | the sensor must not cost the NIC packets |
| Throughput (optional, see stage 3) | at least 95 % of the measured 400/50 Mbit/s | the line is the bottleneck, not the firewall |
| Pipeline | one stats event a minute; `invalid` = 0; alerts in Loki equal `detect_alerts` growth within 1 % | nothing lost or cut between pfSense and Loki |
| IDS only | the `snort2c` table empty, the *Blocked* tab empty, `blockoffenders` off in the saved configuration (the check above); `drop` events = 0 and `alert_action="blocked"` = 0 as a second signal | nothing blocks (Legacy-mode blocking does not show in EVE) |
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
3. Enter [services/suricata/suricata.yaml](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/suricata/suricata.yaml) section by section: *Global
   Settings* (`global`), *Logs Mgmt* (`log_management`), *Pass Lists* → add `home_net_site` (`home_net_list`),
   *Interfaces* → add the LAN instance (`interfaces[0].settings`, every key, then *Save*), *LAN Categories*
   (`rules`: the enabled files checked, the others unchecked; *Resolve Flowbits* on; *Use IPS Policy* off), *LAN SID
   Mgmt* (`sid_management`: all none). Where the 7.0.10 form differs from the YAML (a label, an option), stop and
   record it on the decision work package.
4. *Updates*: *Update* (downloads ET Open; this is the same outbound download the daily schedule makes); check *Rules
   Update Status* shows ET Open with today's date.
5. *Interfaces*: start the LAN instance (the start icon). Check it shows running; *Logs View* → `suricata.log` has no
   error and states the rules loaded.
6. Watch 30 minutes, including some ordinary use: processor, busiest thread, memory, igc0 drops (queries above). A
   threshold missed: stop the instance (rollback step 1) and record.
7. **Rule reload peak**: while still watching, run *Updates > Update* again with the rules unchanged, or force the
   reload (*Interfaces*, the instance's restart is not needed with live swap), and record the lowest available memory
   over the next ten minutes. The daily run at 04:17 repeats it: read the minimum around 04:17 the next morning too.
   Below 2 GiB available: stop the instance, record, and the next attempt turns off *Live Rule Swap on Update* (a
   restart per update, a short gap in inspection, one rule set in memory) or disables categories.
8. **Synthetic alert** (non-disruptive, labelled synthetic in the evidence): from one LAN host, `curl -s
   http://testmynids.org/uid/index.html` (a page that returns the text of a root `id` command, made for this test);
   *Alerts* shows "GPL ATTACK_RESPONSE id check returned root" (SID 2100498) for that host. Nothing is blocked: the
   *Blocked* tab and the `snort2c` table stay empty (the check above).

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
4. Restart tests, each followed by the count check below, the losses recorded as measured (there is no guarantee of
   zero; the architecture states the limits): (a) restart Alloy on the VM (lead, routine): syslog-ng reconnects within
   a minute (`time-reopen(10)`) and the stats events resume; the stats events and alerts of the outage, up to the
   queue (10000 messages), are expected to arrive late, and lines Alloy had accepted but not yet sent to Loki may be
   lost; (b) restart syslog-ng from *Status > Services*: lines still in its in-memory queue are lost, and the file
   position it resumes from is read from the record; note how many stats events are missing.
5. Count check over 24 h, and across one rotation of `eve.json` (10 MB; shorten the wait by reading the size): the
   growth of `detect_alerts` between two stats events against the alerts in Loki for that interval. Acceptance: within
   1 % over the day, the shortfall at a rotation or restart named; a larger loss is a finding for the next attempt
   (for example a disk buffer on the syslog-ng destination), not accepted silently.

### Terminal path for stages 1 and 2 (instead of entering the forms)

Entering the YAML into the web pages (stage 1 steps 3 to 5, stage 2 step 2) can also be done from the workstation
(#588). `scripts/suricata-pfsense.py` sends one PHP program over the existing SSH access to pfSense
(`admin@192.168.0.1`). The program uses only pfSense's configuration functions (`config_set_path`,
`write_config("<description>")`) and the functions the packages' own pages call on *Save* and *Start*. The packages
are still installed in the *Package Manager* (stage 1 step 2, stage 2 step 1), and the backup, the watch and the
checks of each stage stay as written.

1. `make suricata-pfsense-plan` shows what would change, key by key, and writes nothing. It also prints what the
   packages' own functions change beside the package sections (the `cron` jobs, the rc script, a pf reload that adds
   no rule; [reference](/docs/reference/external/pfsense-suricata-syslog-ng-package-config-fields#beside-the-package-sections))
   and the plan's digest, which covers both the writes and the state they were computed from. It also counts the
   copies of `config.xml` the script has taken on pfSense. Exit 0 means as desired, 2 means changes or start steps
   are pending. It refuses (exit 1, the reason printed) in any of these cases:
   - Block Offenders, Inline mode, Kill States, Block On DROP Only, an IPS policy, or a drop, reject or modify SID
     list would be on;
   - syslog-ng would do more than its one job:
     - listen on anything but the loopback (`lo0`), or on port 5515;
     - have objects other than the three named in the YAML, or any of them with a text other than the one pinned
       in `SYSLOG_OBJECTS` (`scripts/suricata-pfsense.py`): the source reads only `eve.json` under
       `/var/log/suricata`, the destination is the exact Alloy listener, and the log path joins the two. Changing
       an object therefore means changing that table in a reviewed commit, not only the YAML;
   - the instance is not on LAN;
   - the installed versions are not 7.0.10 and 1.16.5;
   - a YAML key has no known field;
   - a source line of the field mapping is missing from the installed package files;
   - pfSense holds a syslog-ng object or an instance that the YAML does not name.

   The field mapping is in `services/suricata/pfsense-fields.yaml`, with the sources listed in the
   [reference](/docs/reference/external/pfsense-suricata-syslog-ng-package-config-fields).

   As long as `home_net_list.wanips` stays in the YAML, the plan refuses. 7.0.10's pass list has no field for it:
   decide it on the work package.
2. `make suricata-pfsense-apply SURICATA_PFSENSE_PLAN=<digest> SURICATA_PFSENSE_APPROVED=yes` writes the plan whose
   digest you read. It refuses when the plan computed at that moment has another digest (another change, or the same
   change from another state, such as syslog-ng enabled in the web interface since), and pfSense refuses when the
   package sections changed since they were read. Once the passive-IDS and loopback checks pass, it then:
   - copies `/conf/config.xml` to `/root/suricata-pfsense/config-<UTC>.xml` on pfSense (mode 0600, never
     overwritten, in a directory that must be mode 0700; the copy never leaves pfSense). The copies are kept
     until removed by hand, since the rollback's default is the oldest; the plan counts them;
   - writes only the three package sections, then runs `sync_suricata_package_config()` and `syslogng_resync()`;
   - prints what changed. A second apply writes nothing. A running instance keeps the settings it started with:
     apply says so, and the instance must be restarted (*Services > Suricata > Interfaces*, restart icon) to use
     the new ones.

   The LAN instance and syslog-ng are left disabled, and the scheduled rule download is set to never, so nothing is
   started or downloaded yet. syslog-ng's resync also reloads the filter (`filter_configure()`, as the package's
   *Save* does); the package's filter hook adds no rule, so the ruleset is rebuilt unchanged.
3. Run the start steps one at a time, doing that stage's watch between them. The plan prints each pending step with
   its own start digest, which covers the step, what it writes (the interval, the instance) and the state it was
   computed from. A step runs only with that digest and `SURICATA_PFSENSE_APPROVED=yes`, so a step typed before reading
   the plan, from a shell with the variable still exported, or after the state moved (the previous step, a change in
   the web interface) is refused: read the plan again before each step (#789). Each step copies `/conf/config.xml`
   before it writes. A step that fails after its write says that the configuration was written and names the copy:
   - `make suricata-pfsense-start STEP=rules SURICATA_PFSENSE_PLAN=<its start digest> SURICATA_PFSENSE_APPROVED=yes`:
     the YAML's *Update Interval* saved (the package schedules its daily download), then the package's
     *Updates > Update*;
   - `STEP=suricata`: the instance's *Enable* saved, then the start icon's sequence (rules rebuilt,
     `suricata_start()`);
   - `STEP=syslog-ng`: syslog-ng's *Enable* saved; its resync starts the service.
4. Afterwards `make suricata-pfsense-plan` reports "as desired" with no start step left.

Either path gives the same stored settings. Rule categories the YAML does not list are unchecked on both paths, as
step 3 of stage 1 says.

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

From the lightest. Steps 1 and 2 remove only what this change added and leave every other setting and all traffic
untouched (the sensor was never in the packet path); step 3 is a last resort with a price, stated below:

1. **Stop**: *Services > Suricata > Interfaces*, stop the LAN instance (or edit it and clear *Enable*). Inspection
   stops at once. *Services > Syslog-ng*: clear *Enable* to stop the forwarding. The scheduled rule update stops with
   the instance's package; to stop it first, set *Update Interval* to never in *Global Settings*.
   From the terminal, in two runs. `make suricata-pfsense-rollback` writes nothing: it lists the copies and shows,
   with secrets redacted, what the rollback would write, and the rollback's digest. It restores from the oldest
   copy, taken before the script's first write; any later change in the three sections, including one made in the
   web interface, appears in that diff and would be undone. For another copy, add
   `SURICATA_PFSENSE_BACKUP=config-<UTC>.xml`. Then
   `make suricata-pfsense-rollback SURICATA_PFSENSE_PLAN=<digest> SURICATA_PFSENSE_APPROVED=yes` does the following,
   and pfSense refuses if the sections changed since they were shown:
   - checks the copies' directory (mode 0700, the user's own): a refusal there stops nothing;
   - stops every running instance. A failure after this point (the copy cannot be made) says which instances it
     stopped and that none was started again: the configuration still has them enabled, so read the plan and stop
     or roll back again;
   - copies `/conf/config.xml`;
   - restores only the package sections (`suricata`, `syslogng`, `syslogngadvanced`) from the copy;
   - leaves every instance disabled, syslog-ng disabled and the scheduled rule download off, whatever the copy
     held: a rollback never starts anything (and it refuses a copy that blocks or drops);
   - resyncs both packages. syslog-ng's resync reloads pf without adding a rule.

   The rollback reads neither the YAML nor the field mapping, so a broken YAML never blocks it.

   The rest of the configuration is not touched. As with deleting an instance in the web interface, the instance's
   directories under `/usr/local/etc/suricata` remain until step 2. So does the package's 5-minute log-size cron
   job; the rollback prints the Suricata cron jobs left.
2. **Uninstall**: *System > Package Manager > Installed Packages*, remove pfSense-pkg-suricata and pfSense-pkg-syslog-ng.
   With *Keep Suricata Settings After Deinstall* on (the YAML's choice) the settings stay in the configuration for a
   reinstall; clear it before removing to drop them. *Remove Suricata Logs On Package Uninstall* clears the logs.
   Then check that nothing of this change remains: *Diagnostics > Tables* has no `snort2c` entry (it was never
   written), *Status > Services* lists neither package, and the *Package Manager* shows both gone.
3. **Restore the stage 1 backup** (last resort, only if steps 1 and 2 leave pfSense wrong): *Diagnostics > Backup &
   Restore*, restore the backup (All). It replaces the whole configuration with the one taken at stage 1, so **every
   change made on pfSense since that backup is reverted too** (firewall rules, DHCP leases' static mappings, users,
   certificates, anything), and pfSense reloads the configuration and may reboot, which interrupts routing for the
   minutes it takes. Schedule it at a quiet time, list what changed since the backup first, and re-enter it afterwards.
4. VM side: nothing to undo (the listener receives nothing); if wanted, revert the commit that added it and redeploy.

## Operator decision work package

Text for the lead to create (type Task, assigned to the operator, status Waiting for Approval, label "Approval:
operator", `blocks` the activation work; template:
[openproject-structure](/docs/guides/openproject-structure#work-package-templates)):

```text
Subject: Decision: install and configure Suricata (IDS only) and syslog-ng on pfSense, stages 1 and 2 (directive AG)

> **Needs you:** approve (or refuse) on this work package and choose who enters stages 1 and 2: you at pfSense's web interface, or the lead from the terminal (docs/guides/suricata-ids-activation.md, "Terminal path"); the lead does stage 0 first.

## Question / Decision
May the two packages be installed and configured on pfSense as services/suricata/suricata.yaml states, in the stages of
the activation guide?
Exact changes on pfSense:
- install pfSense-pkg-suricata 7.0.10 (Suricata 8.0.7) and pfSense-pkg-syslog-ng 1.16.5;
- Suricata Global Settings: ET Open only, daily rule update at 04:17 with live rule swap, no GeoLite2 update, keep
  settings after deinstall. **New outbound traffic**: pfSense itself downloads the ET Open rules (about 100 MB
  unpacked) from the Internet once a day, and once at install and at each manual *Update* (the package's rule
  server, over HTTPS; no inbound change, no credential);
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
Branch wp/542-secops-architecture, merged by the lead. The terminal path (#588, #789): scripts/suricata-pfsense.py enters
the same settings over the lead's SSH access to pfSense, plan before any write, each write bound to a digest of what it
writes and of the state it read, a copy of config.xml before each write, a rollback that starts nothing.

## What is going to happen
Stage 0 (lead): deploy the VM side, check it with a synthetic message, record the 7-day baseline here.
Stage 1 (operator): configuration backup (All, encrypted, kept outside the repository); install Suricata; enter the
settings; update rules; start the LAN instance; 30 minutes of watching; a second rule update to measure the reload's
memory peak (read again around 04:17 the next morning); one synthetic alert (testmynids.org) from a LAN host.
Stage 2 (operator): install syslog-ng; enter its settings and objects; the lead checks the events in Loki and a
restart of Alloy.
Stage 3: seven days of observation and tuning against the thresholds; acceptance recorded here.
Expected impact: no interruption (the sensor reads copies of packets; nothing is in the packet path); pfSense memory
+0.5 to 1.5 GiB steady (6.4 GiB free) and, during the daily live rule swap, both rule sets in memory at once: up to
about twice that for a few minutes, measured at stage 1 and a threshold; processor in proportion to LAN traffic, disk
at most 1 GiB of logs plus the rules (about 100 MB); one more TCP connection from pfSense to the observability VM and
one outbound rule download a day.
Validation: the thresholds of the guide (processor, busiest thread, memory >= 2 GiB including the reload peak, capture
loss < 0.1 %, no new interface drops, events whole in Loki with the loss at a restart or rotation measured and named,
the `snort2c` table and the Blocked tab empty and Block Offenders off, as the guide's check).
Rollback: (1) stop the instance and the forwarding (immediate, touches nothing else); (2) uninstall the two packages
(removes only what this change added); (3) last resort: restore the stage 1 backup, which reverts every other change
made on pfSense since that backup and may reboot it (an interruption of routing for minutes): not part of the normal
rollback, listed with its cost in the guide.
Blocked until the answer: the activation (stages 1 to 3) and the security dashboards that read the events.

## Recommendation
Approve stages 1 and 2 as stated. Risk: low to moderate (passive and removable without touching anything else, but
the daily rule reload doubles Suricata's memory for minutes on a firewall with 7.3 GiB, which stage 1 measures before
it is accepted, and the rule download is a new outbound flow). Alternatives: Suricata
alone without forwarding (alerts only on pfSense's page; no Loki, no dashboards); defer (no IDS). Not offered:
inspection of the WAN first (counted noise without attribution), any blocking mode.

## How to answer
A comment from your account on this work package: "approved" (both stages) or "approved stage 1 only", each with the
path, or "refused" with a reason. The two paths give the same stored settings; they differ in who acts on pfSense:
- "web interface": you enter the settings and press Start in pfSense's web interface; nobody else acts on pfSense.
- "terminal": the lead runs `make suricata-pfsense-plan`, then `make suricata-pfsense-apply` and each
  `make suricata-pfsense-start STEP=…` from the orchestration host (agent-compute-01), over the lead's own SSH access to
  pfSense (admin@192.168.0.1, the lead's key; no other account or credential is added). The lead types
  SURICATA_PFSENSE_APPROVED=yes with the digest of the plan or step it has just read, once per write, and records each
  plan's output here. The package installations (stage 1 step 2, stage 2 step 1) and the configuration backup stay
  yours at the web interface.
An approval that names no path, or that was given on an earlier text of this work package (web interface only), does
not cover the terminal path: the lead asks again here.
```

## Tests

`tests/suricata-eve.py` (CI: *Test the Suricata EVE pipeline and IDS desired state offline*) checks the Alloy
pipeline and the desired state; `--alloy` runs the fixtures through the installed binary, with `--city-db`,
`--asn-db` and `--geo-pair` for GeoIP with test databases.

`tests/suricata-pfsense.py` (CI step *Test the Suricata and syslog-ng terminal path offline*) checks the terminal
path:
- the plan against a copy of the live package sections (`tests/fixtures/pfsense-package-config.json`);
- idempotence;
- every refusal;
- the driver's commands against a simulated pfSense;
- the field mapping's sources;
- the PHP program itself, run under php-cli with stubs for pfSense's functions (CI installs `php-cli`; elsewhere
  the check runs when `php` is on the path or `SURICATA_PFSENSE_PHP` names it, and says when it was skipped): the
  refusals before any copy or write, the order of re-read, copy and write, and a rollback leaving everything off.
