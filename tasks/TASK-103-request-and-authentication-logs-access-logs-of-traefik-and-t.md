---
id: TASK-103
title: 'Request and authentication logs: access logs of Traefik and the edge pair with redaction, Authentik and outpost logs in Loki, an accessibility dashboard'
summary: 'A failed click can be traced from the edge to the application in Grafana: status, upstream, redirect and authentication errors, with no token, cookie or secret collected'
type: task
status: in-progress
priority: high
milestone: M026
created: 2026-12-05
updated: 2026-12-07
tags:
- logging
- loki
- traefik
- authentik
- observability
depends_on: []
related:
- M026
related_decisions:
- ADR-017
- ADR-020
related_implementations: []
related_tests: []
tests_justification: ''
verification_commands: []
evidence:
- '2026-12-05 credential triage of everything Loki holds (retention 168 h; jobs pods and journal; scripts that print counts, key names, lengths and hash comparisons only): no usable credential. Plane web and admin log request headers but every Cookie value is the proxy''s REDACTED marker (985 of 1538 lines), no Authorization or API key header; Plane''s worker logs one line per public API call with headers, body and response body: the API key header is a constant marker and token_identifier a digest equal to no stored key; Ansible module invocations in the journals hold only no_log markers; Vaultwarden logs the first 17 characters of a token, the constant JWT header; Grafana stars its secrets. Found and not usable: single-use OAuth authorization codes and the outpost''s signed state in the old Authentik pods'' request lines (until 12-02) and in argocd-server''s Callback line at each sign-in (continues), an expired download signature in the Argo CD repo-server. One item for the operator: the
  token of a Plane workspace invitation of 2026-12-04 19:24Z in the worker''s task arguments (usable only while that invitation is pending; out of Loki on 12-11). No session invalidation or rotation needed on this evidence.'
- '2026-12-05 not in Loki and not examined: Authentik on its guest and the other Compose guests (Docker local driver), the edge pair''s access log (4xx and 5xx request lines with query strings, journal on the edge containers), k3s Traefik (no access log). Order set for the worker: the redaction stages for the streams Loki already receives are delivered, reviewed and deployed first, before any new source is shipped; Loki''s unauthenticated query port stays a separate change for the operator''s decision.'
- '2026-12-07 live (lead): the redaction of the first delivery is on every collector (main 1b54bd23). k3s collector reloaded at 06:16:20Z without an evaluation error, pod lines carry the fingerprint r-fd22aed561a4 only from the next minute. Agents: storage-01 as the canary, then infra-observability-01 (its configuration passes alloy fmt again: the stray brace of f24ed13f2 is gone), the 11 guests, pve-lab, then the five Proxmox hosts (last restart 06:22:38Z); every unit active, no error line. Fleet check of the guide: a marker with a callback query string written on all 16 agent hosts and from one pod arrives masked from all 16 and from the pod, and no line holds the unmasked marker. At 06:38:43Z the alert RedactionOutdated was deployed (vmalert and Loki restarted): loaded, inactive. The observability role was applied from its first task (start-at-task), without the role internal_resolvers that the same playbook lists before it: TASK-091''s checklist has its own order and has not been run. No disposable VM existed. Not delivered yet: the access logs of Traefik and the edge pair, Authentik''s logs, the dashboard (the worker''s later deliveries).'
program:
  repo: homelab-iac
  stage: implementation
  agent: claude-worker session cb249a74, claude-opus-5-5 at medium, started 2026-12-05 21:05Z (TASK-103 then TASK-104; redaction first)
  workspace: /srv/agent-work/task-103-access-logs
  branch: ''
  pr: ''
  ci: none
  artifacts: []
  blockers: []
  authorization: 'granted 2026-12-05: the operator''s directive ''Platform Accessibility, Authentication and Homepage Remediation'' and ADR-021 (routine changes, non-destructive accessibility tests, Homepage corrections, documentation); significant security changes, broad permission expansion, critical networking changes, destructive operations and irreversible migrations keep their approval; DNS changes only after a genuine read-only plan'
  workstream: Observability
---

<!--
Task: the operational unit that guides an agent through one implementation step.
Create when: work spans a session boundary or needs explicit verification evidence.
Status vocabulary: planned | in-progress | blocked | completed | cancelled.
Rules:
- Never mark completed without evidence (command output, test result, commit).
- If a command failed, record the failure. If nothing was verified, write "not verified".
- Keep summaries proportional: a small task needs two factual sentences, not a log.
- A feature or fix ships with its tests in the project's test framework, written in this task and listed in
  `related_tests`. If no test is possible, say why in `tests_justification`; `harness check` refuses a completed
  task that has implementation paths but neither.
-->

# Request and authentication logs: access logs of Traefik and the edge pair with redaction, Authentik and outpost logs in Loki, an accessibility dashboard

## Goal

A failed click can be diagnosed in Grafana without searching unrelated logs: Traefik and the edge proxies write access logs, Authentik, its outpost, Forgejo, OpenProject and the relevant backends ship theirs to Loki through the existing Alloy agents, with service, time, status, upstream and error category kept and no token, cookie, Authorization header, client secret, password or callback query string collected; a dashboard shows accessibility and authentication health.

## Context

Relevant documents, prior decisions and existing implementations to reuse:

- Operator's directive of 2026-12-05: several services are healthy internally but not usable from a person's browser (the Hubble and Garage cards do not respond, the Plane card is still shown as an active application, authentication is inconsistent). A healthy pod, a readiness probe, a metrics scrape or an internal API call is not evidence of accessibility: the evidence is the request path a person or a machine consumer really takes (device, DNS, TLS, edge proxy, authentication middleware, ingress, application).
- Found on 2026-12-05: Traefik on k3s writes no access log, so the operator's failed Hubble click left no trace anywhere between the browser and the application. The existing stack is Alloy, Loki, VictoriaMetrics and Grafana on infra-observability-01 (TASK-046); no new logging platform.
- Redaction is done where the log is written or in Alloy before it leaves the host: header and cookie fields dropped, query strings of authentication callbacks and presigned URLs removed, and a test proves a sample line with secrets comes out clean. Access to these logs follows Grafana's existing roles.
- Turning on Traefik's access log changes the k3s ingress configuration (cluster-wide but additive and reversible): rolled out with a check of the three Traefik pods and of log volume against Loki's retention and the hosts' disks.

## Acceptance criteria

- [ ] Access logs of Traefik and of both edge proxies reach Loki with host, path without query, status, duration, upstream and source address; a request can be followed from the edge to the application by time and name.
- [ ] Authentik server and outpost logs, and the authentication components of Forgejo and OpenProject, reach Loki with their error categories (failed sign-in, callback error, invalid redirect URI, policy denial).
- [ ] A sample of each stream containing an Authorization header, a cookie, a client secret and a callback query string is shown to arrive without them (test in Validate for the pipeline rules).
- [ ] A Grafana dashboard shows per service: 401 and 403, 502 and 503, redirects to the sign-in, sign-in failures and upstream connection or TLS errors; the log volume added is measured and fits retention.
- [ ] The guide says how to trace one failed request.

## Verification

Commands that prove the criteria (also listed in `verification_commands`):

```
```

## Tests

Tests added or updated for this change (paths also listed in `related_tests`):

| Test file | Covers | Command | Result |
|-----------|--------|---------|--------|
| | | | not run |

## Evidence

| Check | Result | Reference (commit / output / doc) | Date |
|-------|--------|-----------------------------------|------|
| | not verified | | |

## Completion summary

_Not completed._
