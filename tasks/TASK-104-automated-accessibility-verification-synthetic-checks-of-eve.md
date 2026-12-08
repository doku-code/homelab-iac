---
id: TASK-104
title: 'Automated accessibility verification: synthetic checks of every user-facing URL (DNS, TLS, expected response or login redirect) with alerts and an overview'
summary: Probes that tell an expected login redirect from a failure, certificate expiry, redirect loops and latency per service, alerts without noise, and one overview of the platform
type: task
status: in-progress
priority: high
milestone: M026
created: 2026-12-05
updated: 2026-12-08
tags:
- monitoring
- probes
- accessibility
- alerts
depends_on:
- TASK-099
related:
- M026
related_decisions:
- ADR-017
- ADR-020
related_implementations:
- ansible/vars/dns.yml
- scripts/access-probes.py
- services/observability/infrastructure.alloy
- services/observability/cluster.alloy
- services/observability/alerts.yml
- ansible/roles/observability/templates/alertmanager.yml.j2
- scripts/grafana-dashboards.py
- services/observability/dashboards/accessibility.json
- services/homepage/config/services.yaml
- services/homepage/metrics/server.py
- services/homepage/metrics/sources.json
related_tests:
- tests/access.py
- tests/observability.py
- tests/homepage-k3s.py
- tests/dns.py
tests_justification: ''
verification_commands:
- .venv/bin/python tests/access.py
- .venv/bin/python tests/observability.py
- .venv/bin/python scripts/access-probes.py --check
- .venv/bin/python scripts/grafana-dashboards.py --check
evidence:
- '2026-12-08 lead: implemented by a worker on main 0969ec8a (15 commits, tip 74e088a0) and reviewed independently in two rounds (.local/reviews/104-accessibility-review.md and -review-r2.md; round 2: all twelve points closed, mergeable, safe to deploy with live checks). Every answer in ansible/vars/dns.yml declares what a person or a machine meets at the name (page, sign-in, refusal with its status, retired, not-operational, machine paths, the monitored host); the DNS answers themselves are unchanged and the LAN DNS configuration renders the same. scripts/access-probes.py generates the probes from it: anonymous GET only, certificates verified, no credential, header or body; a deny-list refuses a path a service counts as a failed sign-in (round 1 found one: Home Assistant /api/, replaced by /manifest.json). Alerts AccessNotAsDeclared, AuthentikSignInUnavailable, ClusterIngressDown, AccessCertificateExpiring, AccessDnsAnswerChanged, AccessSlow; inhibit rules so that an outage of the edge, the cluster ingress, the LAN DNS, Authentik or a Proxmox host is one cause alert; seven name-based web probes that an access probe now covers are retired; the accessibility board and a Homepage card that counts HTTP and DNS probes as declared. tests/access.py runs in Validate (one added step) and fails for a routed name without a declaration; the worker reports 15 of 15 mutations caught. The lead read every changed line of AGENTS.md, harness.yaml and validate.yml (the contract clause, the offline test list, one step). NOT deployed, nothing verified live: the declared refusal statuses (metrics 400, logs 405, s3 403), the forward-auth names, openproject /api/v3/, the switch and plex are to be confirmed in the first minutes; the role validates Alloy with fmt only, so the lead runs alloy validate on the VM before the restart. Open: at a host failure one access alert precedes the host alert by about a minute (guide says so); a resolver failure on the observability VM holds nothing; a backend down is its by-address alert plus its access alert; a monitored value is not checked against the inventory.'
- '2026-12-08 lead, before the gate: of the 64 tests that read a file this change edits, two failed, and neither the worker nor the reviewer had run them: tests/postgresql-backup.py read the s3 answer with a pattern that wanted the closing brace right after it, and tests/workstation-agent.py refuses a change of another hosts agent configuration that is not named. Fixed by the lead (the pattern accepts more keys; the 31 changed lines of the observability VM are named literally and the generated probe block is left to tests/access.py); both pass, and the other 62 passed, the whole merge-gate test included.'
- '2026-12-08 14:25Z to 14:55Z (lead, live): landed on main dde4d3cb (gate 2203 s, CI green). Deployed: the collector configuration on infra-observability-01 (check first; the new file rebuilt on the VM from the check diff passed alloy validate before the restart; Alloy active since 14:29:31Z, 0 error lines in 14 minutes), then the rules, Alertmanager configuration and dashboards (check 3 changes, apply changed=5). Read at 14:42Z: 54 HTTP and 34 DNS probe series (88), labels host, door, access, path and monitored present, logs push answers 405 and s3 answers 403 as declared, amtool shows the inhibit rules, no Home Assistant login-attempt line in 15 minutes, Homepage rolled by itself. Two declarations were wrong and are corrected in this change: the metrics write path answers 204 to a probe from a managed host, not 400 (AccessNotAsDeclared fired for metrics.doku-lab.net, as it should); the five Proxmox machine probes of /api2/json/version took 3.03 s each because Proxmox delays its 401 by 3 s (AccessSlow pending for five names), the realm list answers 200 in 0.24 s. NOT yet verified: the corrected block deployed, the Accessibility card and board in a browser, an alert delivery for a real outage, the pve-core host-down inhibition live.'
- '2026-12-08 15:34Z the collector on infra-observability-01 redeployed from main e26cfafc (check first: 2 tasks changed, the 46 expected lines; alloy validate on a temporary copy on the guest: exit 0; apply: failed=0; Alloy active since 15:34:12Z, no error line). Read 15:35Z to 15:44Z: the five Proxmox machine probes on /api2/json/access/domains succeed in 28 to 36 ms; metrics.doku-lab.net /api/v1/write succeeds with 204; AccessNotAsDeclared resolved by 15:37Z and AccessSlow for the five Proxmox names by 15:44Z; 34 DNS probe series; no probe failing. Outputs: .local/reviews/observability-agents-20261208-1533-check-op19.out and -1533-op19.out. Not verified: the dashboards and the Homepage Accessibility card in a browser; the follow-ups listed on this record (resolver-failure inhibition, the monitored value check, double alerts of a backend, the host-down inhibition seen live).'
program:
  repo: homelab-iac
  stage: operational-verification
  agent: worker task-131-version-visibility (claude-opus-5-5, medium); reviewer opus high, two rounds
  workspace: /srv/agent-work/task-131-version-visibility
  branch: task/task-104-accessibility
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

# Automated accessibility verification: synthetic checks of every user-facing URL (DNS, TLS, expected response or login redirect) with alerts and an overview

## Goal

Synthetic checks from the operator network verify each user-facing URL as a person meets it: DNS answer, HTTPS, certificate validity and days to expiry, the expected response (a page, or the expected redirect to the sign-in and nothing else), no redirect loop, latency, and the application's own health where it has one; alerts are actionable and an overview shows the whole platform; a consistency test ties the catalog, Homepage, DNS and the declared integrations together.

## Context

Relevant documents, prior decisions and existing implementations to reuse:

- Operator's directive of 2026-12-05: several services are healthy internally but not usable from a person's browser (the Hubble and Garage cards do not respond, the Plane card is still shown as an active application, authentication is inconsistent). A healthy pod, a readiness probe, a metrics scrape or an internal API call is not evidence of accessibility: the evidence is the request path a person or a machine consumer really takes (device, DNS, TLS, edge proxy, authentication middleware, ingress, application).
- Human sign-in and machine authentication are separate: no interactive redirect is put in front of an endpoint a machine uses (OpenProject MCP and API, Forgejo Git, Actions, package and OCI registries, Renovate, Garage S3, Windmill, NetBox and Argo CD APIs, metrics scrapes, webhooks, PostgreSQL backups, Proxmox APIs, SDK consumers, backup tools). Credentials are scoped, in Phase, never given to workers.
- Extend the existing probes (`services/observability`, the `ServiceNotAnswering` alert, `metrics/sources.json` for the Homepage indicators) instead of adding a framework. An expected login redirect is a success for a protected name and a failure for a machine endpoint; each name declares which it is.
- No probe submits a password or generates failed sign-ins; the operator's password is never in monitoring configuration. A signed-in synthetic check uses a scoped test identity only where it is justified, with its credential in Phase (`scripts/sso-check.py` is the existing signed-in check, run on demand).
- The permanent contract (TASK-062): a service is not complete until its human and machine consumers are shown to use it; `tests/service-integration.py` already fails for a routed name without a card.

## Acceptance criteria

- [ ] Every user-facing name has a probe with its declared expectation (page, sign-in redirect, protocol refusal); a name without one fails a test in Validate.
- [ ] Alerts: unexpected status, unexpected redirect target or loop, certificate expiring, DNS answer changed, slow response; grouped so that an outage of the edge or of Authentik raises one alert, not one per service.
- [ ] An accessibility overview (Grafana, linked from Homepage) shows each service's state as a person would meet it.
- [ ] A consistency test in Validate compares the service catalog, Homepage cards, DNS answers, routes and Authentik lists; `docs/guides/adding-a-service.md` and the contract in AGENTS.md name the accessibility evidence required of a new service.
- [ ] The checks were seen to fail on a deliberately wrong expectation (in a test, not against a live service) and to stay quiet on an expected sign-in redirect.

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
