---
title: Tracing a failed request
description: How every name is checked as a person meets it (TASK-104); from a time and a name to the access line, the Authentik event and the application's log; what is redacted before Loki.
published: true
tags:
- guide
- current
- observability
- loki
- logging
- traefik
- authentik
- probes
editor: markdown
date: '2026-12-30T00:00:00.000Z'
dateCreated: '2026-12-05T00:00:00.000Z'
---

# Tracing a failed request

> **ID:** GUIDE-tracing-a-failed-request · **Type:** guide · **Status:** current · **Updated:** 2026-12-30 · **Source:** Homelab/homelab-iac · commit [5c329bfe1e3c](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/5c329bfe1e3c8ffe0bccbbdf2552404cf4feb861/docs/guides/tracing-a-failed-request.md) · `docs/guides/tracing-a-failed-request.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/guides/tracing-a-failed-request.md)
>
> **Related:** [TASK-103 — Request and authentication logs: access logs of Traefik and the edge pair with redaction, Authentik and outpost logs in Loki, an accessibility dashboard](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-103-request-and-authentication-logs-access-logs-of-traefik-and-t.md) · [TASK-104 — Automated accessibility verification: synthetic checks of every user-facing URL (DNS, TLS, expected response or login redirect) with alerts and an overview](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-104-automated-accessibility-verification-synthetic-checks-of-eve.md) · [ADR-017: Authentik is the single sign-on of the platform, declared in Git, never a bootstrap dependency](/docs/decisions/adr-017-authentik-is-the-single-sign-on-of-the-platform-declared-in) · [ADR-020: recovery-critical services on their own guests outside k3s, behind an edge proxy pair](/docs/decisions/adr-020-recovery-critical-services-run-on-their-own-guests-outside-k)

A person clicks a card and gets nothing. This page says how every name is checked the way a person meets it
(TASK-104), where each hop of that request leaves a line in Loki, what is removed from every line before it gets
there, and how the pieces were rolled out (TASK-103).

## Synthetic access checks (TASK-104)

A healthy pod, a readiness probe or an internal API call is not evidence that a person can use a service: the evidence
is the path a person or a machine really takes (DNS, TLS, the front door, the sign-in, the application). Every name
the LAN's DNS answers declares, in [`ansible/vars/dns.yml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/ansible/vars/dns.yml), what is met there:

| `access` | What is met | Probe module (`infrastructure.alloy`, block `access`) |
|---|---|---|
| `page` | a page, after any redirect of the application itself (`/` to its own login page is fine) | `page`: redirects followed, a 2xx at the end, and not Authentik's sign-in page |
| `sign-in` | someone not signed in ends on Authentik's sign-in page (forward authentication; `auth` itself) | `sign_in`: redirects followed, a 2xx at the end that is Authentik's flow page (`ak-flow-executor`) |
| `refusal` | a machine endpoint that answers a GET of its routed path, without a body, with its declared `status` and nothing else: metrics `/api/v1/write` 204 (the probe runs on a managed host, so the edge admits it and VictoriaMetrics takes the GET as an empty write that stores nothing; from another address the edge answers 403), S3 `/` 403 (both read live on 2026-12-08); logs `/loki/api/v1/push` is declared `method: POST` and answers a POST without a body with 400 (Loki 3.6 answers its GET with the edge's own 404; read live on 2026-12-09) | `refusal_<status>`: a GET, no body, no redirect followed, exactly that status; `refusal_post_<status>` the same as a POST without a body (only status 400, only where declared). Never 404: the edge answers 404 for a route it lacks, so a lost route would pass |
| `machine:` paths | paths machines use on a name (APIs, registry, health, OpenID discovery) | `machine`: no redirect followed, 2xx, 401 or 403 from the application |
| `retired` | still routed until its removal (Plane): not probed, not presented | none |
| `not-operational` | routed but not in service yet or not running (PBS while it is installed, dropper) | none |
| `parked` | routed, its backend stopped on purpose (`services/parked-hosts.yaml`; Jellyfin and Seerr since 2026-12-30, #1101): not presented as operational; its `machine:` paths stay declared for un-parking | the DNS probe only, no HTTP probe |

A machine path (and any probed path) must be one the service answers an anonymous client **without recording a
failed sign-in**: Home Assistant, for one, counts every anonymous request under `/api/` as a failed login (a warning,
a notification, and with a threshold a ban of the observability VM's address), so its probe asks `/manifest.json`.
`tests/access.py` keeps the list of such paths (`FAILED_SIGN_IN`) and fails a declaration that asks for one.

A probe follows at most ten redirects, so a loop fails; the certificate is verified (no `insecure_skip_verify`);
no probe sends a credential, a cookie or a form, so none signs in or produces a failed sign-in. Each probed name also
has a DNS probe that asks 192.168.0.20 for it and wants exactly the declared answer. All run every minute from
infra-observability-01, a machine on the LAN like a person's. The labels `host`, `access`, `door` (edge, cluster,
direct), `check` (http, dns) and `path` come from the declaration: one series per name, path and measure, never a
label from a response or a redirect's query.

- **Adding or changing a name**: edit its line in `ansible/vars/dns.yml` (with its answer), run
  `scripts/access-probes.py` (writes the block of `services/observability/infrastructure.alloy`) and
  `scripts/grafana-dashboards.py`, then `.venv/bin/python tests/access.py`. The test fails for a routed name, a
  catalog site, a card or a blueprint whose name has no declaration, for a forward-authenticated name that is not
  `sign-in`, for machine paths behind forward authentication, and for a card that presents a retired name or a
  not-operational one as in service. The probes reach the VM with `make observability-agents` (the role
  `alloy_agent` includes the file).
- **Removing Plane** after its decommissioning: delete its line in `dns.yml` (with its route and its exemption in
  `tests/service-integration.py`), rerun the two scripts.
- **Reading it**: the dashboard *Accessibility* (`https://grafana.doku-lab.net/d/accessibility`, the Accessibility
  card on Homepage) has one row per name and machine path: as declared now, the last status, redirects, answer time,
  days to the certificate's end, the DNS answer and seven days of it. The card and the board's first stat count HTTP and
  DNS probes together ("86 of 88 as declared"; the stat is green only at all of them, red at 0 of 0). The alerts are in the
  [alert guide](/docs/guides/alerts#accessibility-task-104): a front door, the LAN's DNS or Authentik's sign-in down is one
  alert, not one per name.
- **What it does not show**: a signed-in session (that is [`scripts/sso-check.py`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/scripts/sso-check.py), on
  demand), what a machine can do with its credential, names reached only by address (the `web` probes and
  `ServiceNotAnswering` keep those, with the two health checks no declared path asks: `openproject`
  `/health_checks/default` and `phase` `/api/health`; the `web` probes by name of grafana, authentik, netbox, wiki,
  vaultwarden, forgejo and nextcloud were retired: the access probes ask the same URLs), and the view from outside the LAN (the public tunnel).

## What never reaches Loki

Every log line Loki receives passes one Alloy component, `loki.process "redact"`
([redaction.alloy](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/observability/redaction.alloy)). It is the only component that forwards to
`loki.write.default`, in both collectors:

| Collector | Streams | Path into Loki |
|---|---|---|
| Alloy in k3s ([cluster.alloy](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/observability/cluster.alloy), ConfigMap `monitoring/alloy-config`) | every pod's log (`job="pods"`); k3s Traefik's access log after the later deliveries | `loki.source.kubernetes "pods"` → `loki.relabel "pods"` → `loki.process "redact"` → `loki.write "default"` |
| Alloy on each VM, Proxmox host and edge container ([config.alloy.j2](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/ansible/roles/alloy_agent/templates/config.alloy.j2)) | the systemd journal (`job="journal"`), Docker containers through the journald driver included | `loki.source.journal "journal"` → `loki.process "journal"` → `loki.process "redact"` → `loki.write "default"` |

`cluster.alloy` carries a verbatim copy of `redaction.alloy` (the ConfigMap is built from that one file); the agent
template includes the file. [tests/log-redaction.py](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tests/log-redaction.py) fails when the copy differs, when
anything else forwards to `loki.write`, or when a sample line of any stream keeps a secret.

Before the redaction, each collector drops a few measured sources of noise (#319, 2026-12-09), by source and message
only, never a warning or an error: the agents (`ansible/roles/alloy_agent/templates/config.alloy.j2`, except on the
workstation) drop debug lines, Patroni's heartbeat and the serial console loop of the cloud-image VMs
(`serial-getty@ttyS0` and systemd's three lines about its restarts); the k3s collector (`loki.process "pods_noise"` in
`cluster.alloy`) drops the Windmill worker's `ping update` and the app's `health check completed` lines and Argo CD
repo-server's `started call` and successful `finished call` lines at info. Plane's `process_logs` stage below stays in
the redaction although Plane is gone: it matches nothing now, and removing it changes the fingerprint every collector
must carry (`RedactionOutdated`).

The stages, in order (the file says why for each):

1. **Drop** the blackbox exporter's probes from the observability VM (client address `192.168.0.55`, User-Agent
   `Blackbox Exporter`) that got a 2xx or 3xx in a Traefik access line (after the later deliveries): their result is a metric already. A 4xx or 5xx
   always stays, and so does every line from another address: a User-Agent is the client's choice, so nobody can hide
   their refusals behind it. Homepage's status checks (`homelab-metrics`) are not dropped: they come from a pod, and the
   repository names no address range that is Homepage's alone. Not verified live: whether k3s Traefik sees the VM's
   address or a node's (if the service translates the source, the k3s side's probe redirects stay: about one line a
   minute per name that redirects).
2. **Drop** Plane worker's `process_logs` lines: one per public API call, with its headers, request body and response
   body (triage of 2026-12-05). Dropped whole rather than cut down: the API's own request line keeps method, path and
   status, a line format that cannot be parsed reliably cannot be trimmed reliably, and Plane is being retired (ADR-027).
3. **Remove the query string** from Traefik's `RequestPath` and from a redirect's `downstream_Location` (k3s and edge
   JSON access logs, after the later deliveries): path kept, query gone.
4. **Mask values, keep names** everywhere else: query parameters (`code`, `state`, `session_state`, `access_token`,
   `id_token`, `refresh_token`, `token`, `jwt`, `sig`, `signature`, `client_secret`, `password`, `api_key`, `key`,
   `X-Amz-*`), also URL-encoded once inside `rd=` or `redirect_uri=`; `key=value` secrets (`password`, `*secret`,
   `*token`, API keys); JSON, escaped-JSON and Python-dictionary fields named like a secret, `Authorization`, `Cookie`,
   `Set-Cookie`, a session id or `X-authentik-*`; `Authorization`/`Proxy-Authorization`, `Cookie` and `Set-Cookie`
   headers in plain text; session cookies by name (`authentik_session`, `authentik_proxy_*`, `authentik_csrf`,
   `PVEAuthCookie`, `grafana_session`, `argocd.token`, `sessionid`, `csrftoken`, Forgejo's and Nextcloud's, as
   `name=value`, a JSON key or a Python-dictionary key); `X-Api-Key`, `X-Amz-Security-Token`, `PRIVATE-TOKEN`,
   `X-Auth-Token`, `X-Vault-Token`, `X-Plex-Token`, `X-Emby-Token` and `X-MediaBrowser-Token` headers in plain text (the
   last three also as query parameters); a JSON or Python-dictionary field named like a secret holding a number or a
   bytes value (a JSON number becomes the string `"<redacted>"`, so the line stays JSON); `--password`, `--token`, `--secret` and similar options
   followed by a space (`-p` is not matched: it is a port as often as a password); bearer and
   basic credentials; S3 SigV4 credential and signature; Phase tokens (`pss_service:`/`pss_user:`); S3 access key ids;
   every JSON Web Token (all three parts become `<jwt>`); long `code`/`state` values in JSON (Authentik's event context).

Where the product-specific cookie names come from (checked 2026-12-05; a product that renames its cookie needs the
stage updated):

- Gitea and Forgejo: `i_like_gitea` (session) and `gitea_incredible` (remember-me) are Gitea's defaults of
  `[session] COOKIE_NAME` and `[security] COOKIE_REMEMBER_NAME` (Gitea configuration cheat sheet; the session default
  from memory, the remember default read there). Forgejo's current cheat sheet gives `session` and `persistent`: too
  common as words for a by-name stage, they are covered by the `Cookie`/`Set-Cookie` header stages only.
- Nextcloud: `nc_token`, `nc_session_id` (masked) and `nc_username` (kept: a user name) are read in
  `lib/OC.php::handleLogin()` of nextcloud/server; the session cookie is named after the instance id
  (`OC_Util::getInstanceId()`, `oc` followed by ten lower-case letters or digits: the format from memory, the name's
  origin read in `lib/OC.php`). The stage requires at least one digit among the ten, so a 12-letter word beginning
  with `oc` (`occupational`) stays; an instance id of ten letters (about one in 25) would not be recognised: check this
  instance's once with `occ config:system:get instanceid` on the Nextcloud app. `oc_sessionPassphrase` (Nextcloud's
  session encryption cookie) was in the list before; not re-checked.

`X-authentik-username` stays readable (the operator's diagnostic); every other `X-authentik-*` header (`jwt`, `uid`,
`groups`, `email`, …) is masked. An OAuth value in a JSON field (`code`, `state`, `nonce`, …) is masked when it is
opaque: 24 or more token characters, or 16 or more with a digit or one of `._~+/=-`; a word such as
`"state": "CrashLoopBackOff"` stays. In a URL query and as a JWT it is masked whatever its shape.

Traefik writes each kept header under three prefixes, `request_`, `origin_` (the backend's answer) and `downstream_`
(what the person got): `origin_Location` and `downstream_Location` both lose their query string.

Lines over 16 KB from a container (Docker's journald driver, the Compose services: Authentik, the observability VM)
arrive in parts, and a continuation part has lost the key names a secret is recognised by. The agent drops every part
of a split line (`loki.relabel "journal"`: `CONTAINER_PARTIAL_MESSAGE=true` marks each part but the last, which Docker's
documentation lists; `CONTAINER_PARTIAL_ID`, from memory, marks every part on releases that write it). Not verified
live: the field names as Alloy labels them (`__journal_container_partial_message`, lower case as for the other journal
fields of the template) and whether the installed Docker release writes the id. Where it does not, the last part of a
split line still arrives: check once with a test container that prints a 20 KB line holding `code=test-not-a-secret`
near its end.

Known over-redactions (no narrow rule exists without letting a secret through): `secret=<namespace>/<name>` (a
Kubernetes Secret reference in logfmt) loses the reference; `authorization: denied` loses `denied`; `Basic ` followed
by a word of 8, 12, 16… letters (`Basic settings`) loses the word.

What stays readable: host, path, method, status, router and service, client address, user name where the application
logs one (Authentik's `user`, its `login_failed` context's `username`), redirect target without its query, error text.

Limits, stated plainly: the stages recognise secrets by name and by shape. A secret logged under an unrelated name in
free text (`foo=<value>`) is not recognised. Lines are redacted in Alloy, after they were written on the host: the
journal and the container runtime of each host still hold the original lines, readable by root there, for their own
retention.

## Rollout: the redaction alone (first step, before any new source)

It changes only what is sent; no service, proxy or container restarts.

The expressions are first compiled by RE2 here, live: nothing in CI compiles RE2 (no Go toolchain, no `alloy` binary;
`tests/log-redaction.py` models RE2 with Python's `re`, its documented differences tested). So `alloy fmt` (the role's
validate step) and one evaluation on the first host are part of the checklist below, before the rest of the fleet.

Every line that went through the redaction carries the label `redaction` with a fingerprint of its stages (the last
stage of `redaction.alloy`; `tests/log-redaction.py` computes it and keeps the alert equal to it). The current value:
`grep -o 'redaction = "r-[0-9a-f]*"' services/observability/redaction.alloy`. Alert **RedactionOutdated**
(`log-alerts.yml`, Loki's ruler, critical) fires for every collector whose lines of the last 15 minutes carry another
value or none: a host left out of the run or skipped as unreachable, a Proxmox host (its own target), a disposable VM
configured before the change, a k3s collector whose reload failed. A journal line names its host (`instance`); a pod
line has no `instance`, so the alert names its `namespace`. A collector that sends nothing at all is not seen by it;
HostSilent (metrics) is. Because of its 15-minute window the alert is deployed last (step 4), not with the agents.

Checklist, in this order:

1. **Merge.** Argo CD (`monitoring`, automated sync) updates the ConfigMap `monitoring/alloy-config`; Alloy's config
   reloader reloads it in place, the pod does not restart. This is the first real RE2 compilation of the expressions.
   Check `kubectl --context doku-lab -n monitoring logs deploy/alloy -c alloy --since=5m | grep -iE 'error|reload'`:
   a successful reload, no `component evaluation failed`. Then, after a minute, in Grafana Explore (Loki),
   `count by (redaction) (count_over_time({job="pods"} [5m]))` shows the current fingerprint only. If the evaluation
   failed, the previous pipeline keeps running, which is today's state (no redaction in k3s): fix forward (correct the
   expression, merge again) rather than revert; nothing worse than today is being sent meanwhile.
2. **Agents, a canary first**: `storage-01`, a VM nothing else depends on for its monitoring. Not the observability VM:
   a crash loop there would also silence the switch, pfSense and the probes it collects.
   `scripts/secrets.py run /switch /garage /access-point -- make observability-agents OBSERVABILITY_AGENTS_APPROVED=yes
   OBS_ANSIBLE_ARGS='--limit storage-01'`. The role's `validate: alloy fmt` refuses a configuration that does not parse
   before it is written; the handler restarts the `alloy` service (a few seconds; the journal position is kept, nothing
   is lost or sent twice). Expected on it: `systemctl is-active alloy` → `active`,
   `journalctl -u alloy --since -5min | grep -c 'level=error'` → 0, and its lines in Loki with the current fingerprint
   (`count by (redaction) (count_over_time({job="journal", instance="storage-01"} [5m]))`). Then all agents (the same
   without `--limit`), then the Proxmox hosts' target (`make observability-hosts …`), then the disposable VMs that
   exist (`configure-disposable-vm.yml`). Note the time of the last restart. The observability VM's configuration
   could not pass the validate step before this change (a stray `}` in `infrastructure.alloy` since f24ed13f2): expect
   its CI-runner scrape to start reporting too.
3. **The fleet check.** The list of hosts that run the agent, from the inventories the agents' run left in `.local/`
   and the Proxmox hosts' inventory:
   ```sh
   args=(); for root in $(sed -n 's/^OBS_AGENT_ROOTS := //p' Makefile); do args+=(-i ".local/$root-inventory.json"); done
   .venv/bin/ansible-playbook "${args[@]}" -i ansible/inventories/proxmox-hosts.yml \
     ansible/playbooks/configure-observability-agents.yml --list-hosts | sed -n 's/^      //p' | sort > .local/inventory/agent-hosts.txt
   ```
   A marker line in every agent host's journal:
   `.venv/bin/ansible "${args[@]}" -i ansible/inventories/proxmox-hosts.yml all -b -m ansible.builtin.command
   -a "logger -t redaction-check 'GET /cb?code=test-not-a-secret'"`, and one in k3s from a pod in a namespace the
   collector reads (it reads every namespace):
   `kubectl --context doku-lab -n default run redaction-check --image=busybox:1.37.0 --restart=Never --command -- echo 'GET /cb?code=test-not-a-secret'`.
   After a minute, in Grafana Explore (Loki), over the last 15 minutes:
   - `count by (instance) (count_over_time({job="journal"} |= "redaction-check" |= "code=<redacted>" [15m]))` lists
     exactly the hosts of `.local/inventory/agent-hosts.txt` (a host missing ran no current redaction, or nothing);
   - `{job="pods", namespace="default", pod="redaction-check"} |= "code=<redacted>"` returns the pod's line;
   - `{job=~"pods|journal"} |= "test-not-a-secret"` returns **no line**.
   Then `kubectl --context doku-lab -n default delete pod redaction-check`.
4. **The alert, at least 15 minutes after the last agent restart** (earlier, every collector restarted in the window
   still has unlabelled lines and fires a critical). Read the role's plan first:
   `make observability-configure OBSERVABILITY_CONFIGURE_APPROVED=yes OBSERVABILITY_ANSIBLE_ARGS=--check` (with the
   secrets the target asks for) shows `--diff` of what changes; the same run applies every other change of the
   observability VM merged by then, so read all of it; then the same without `--check`. Copying `log-alerts.yml`
   restarts Loki (handler `Restart Loki`, a few seconds): the agents and the k3s collector retry their pushes and
   deliver what they hold, as for any short Loki outage. Then RedactionOutdated stays quiet; if it fires, the alert
   names the collector that still runs another redaction.
5. **Periodically** (after any change of the agents' inventory, and monthly): RedactionOutdated covers the drift;
   step 3 is the proof that the current redaction masks on every host.

What a failed evaluation leaves behind (from memory, verify live at steps 1 and 2):

- **k3s collector**: when the reloaded configuration fails to evaluate, Alloy keeps running with its components'
  previous arguments: the previous pipeline, which on the first rollout is the unredacted one. Noticed by the reload
  error in `kubectl -n monitoring logs deploy/alloy -c config-reloader` and `-c alloy` (`component evaluation failed`),
  and by RedactionOutdated for `job="pods"` (its lines keep arriving without the label). Alloy's own metrics are not
  scraped, so no series says it.
- **an agent**: `alloy fmt` checks the syntax only; a configuration that parses but fails to evaluate stops the service
  at start, systemd restarts it, and it fails again: a crash loop, nothing shipped (no logs, no metrics). Noticed by
  HostSilent after 5 minutes and by `journalctl -u alloy` on the host (`failed to evaluate`, `Error:`). Lines written
  while it is down are sent once it runs again, unless it stays down longer than `max_age` (12 h): older journal lines
  are then never sent.

Rollback: `git revert` the change and push; Argo CD reloads the previous ConfigMap within its sync interval; rerun
`make observability-agents …` and `make observability-hosts …` to write the previous agent configuration (the handler
restarts each agent). On the first rollout the previous configuration is the unredacted one: prefer fixing forward
(correct the expression, rerun) when only the evaluation failed, as no line was shipped unredacted by a crash-looping agent.
