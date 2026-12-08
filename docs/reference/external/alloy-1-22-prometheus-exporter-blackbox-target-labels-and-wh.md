---
id: REF-alloy-1-22-prometheus-exporter-blackbox-target-labels-and-wh
title: Alloy 1.22 prometheus.exporter.blackbox target labels and what alloy fmt checks
summary: "Alloy 1.22.0: a blackbox target block accepts labels (map, optional, since 1.0.0; exporter labels win, job is rewritten); alloy fmt checks syntax only, not unknown arguments."
type: api-reference
status: current
importance: 3
technology: Grafana Alloy
version: 1.22.0 (package 1.22.0-1, alloy_agent_version of ansible/roles/alloy_agent)
source: https://github.com/grafana/alloy/blob/v1.22.0/internal/component/prometheus/exporter/blackbox/blackbox.go
source_authority: official
verified: 2026-12-08
created: 2026-12-08
updated: 2026-12-08
tags: [reference, external, alloy, observability]
related_tasks: [TASK-104]
related_milestones: []
related_implementations: [scripts/access-probes.py, services/observability/infrastructure.alloy]
---

# Alloy 1.22 prometheus.exporter.blackbox target labels and what alloy fmt checks

## Purpose

The access probes (TASK-104, `scripts/access-probes.py`) give every blackbox target the labels `host`, `access`,
`door`, `check`, `path` and, for a name that is a monitored host, `monitored`, with a `labels = {…}` attribute on the
`target` block of `prometheus.exporter.blackbox`. The role validates the configuration only with `alloy fmt`, so
whether 1.22 accepts that attribute had to be established from the source, not from the role's checks.

## Endpoint or function

`prometheus.exporter.blackbox` → block `target` — [verified: source, v1.22.0 `blackbox.go`]

## Parameters

| Name | Type | Required | Description |
|------|------|----------|-------------|
| `name` | string | yes | the target's name; the exported `job` becomes `<component job>/<name>` (`integrations/blackbox/<name>`) |
| `address` | string | yes | what is probed (`__param_target`) |
| `module` | string | no | the module of `config` (`__param_module`) |
| `labels` | map(string) | no | extra labels on the exported target (struct tag `alloy:"labels,attr,optional"`) |

- `labels` is in the `BlackboxTarget` struct at tag v1.0.0 and at v1.22.0 [verified: source of both tags]; the
  CHANGELOG has no entry for it (it predates Alloy 1.0). The `targets` argument (a list of maps, the runtime
  alternative) is from v1.3.0 [verified: CHANGELOG].
- Precedence (`buildBlackboxTargets`): the extra labels are set first, then the exporter's own base target labels
  overwrite them ("Set extra labels first, meaning that any other labels will override"), then `job` is rewritten to
  `<job>/<name>` and `__param_target`/`__param_module` are set. A `labels` key named `job`, `instance` or a `__`
  label is therefore lost [verified: source]. The project's keys (`host`, `access`, `door`, `check`, `path`,
  `monitored`) collide with none.
- Since v1.12.0 the exporter's `instance` is the component ID (`prometheus.exporter.blackbox.access`) [verified:
  CHANGELOG "Breaking changes"]; the alerts that need a host's instance copy it from `monitored` with
  `label_replace` (`services/observability/alerts.yml`, AccessNotAsDeclared).

## Request

Not an HTTP API: configuration read when Alloy loads `config.alloy` (the `target` block below).

## Response

The exported targets, scraped by `prometheus.scrape`: each series carries the extra labels, the exporter's
`instance`, and `job="integrations/blackbox/<name>"`.

## Usage example

```alloy
prometheus.exporter.blackbox "access" {
	config = "{ modules: { page: { prober: http } } }"
	target {
		name    = "access-wiki"
		address = "https://wiki.doku-lab.net/"
		module  = "page"
		labels  = {host = "wiki.doku-lab.net", door = "edge", check = "http", access = "page", path = "/"}
	}
}
```

## `alloy fmt`

`alloy fmt` checks syntax and formatting only: it "fails if the file being formatted has syntactically incorrect
Alloy configuration" and does not validate whether components are configured properly
(https://grafana.com/docs/alloy/latest/reference/cli/fmt/) [verified: documentation]. Observed with
`alloy, version v1.22.0 (revision 3e1d273)` on a worker, offline, on the generated access block (plus the `web`
exporter and a `prometheus.relabel "probes"` stub): `alloy fmt` exit 0 and `alloy validate` exit 0; the same block
with `labels` misspelt `lables`: `alloy fmt` exit 0, `alloy validate` exit 1 "unrecognized attribute name
\"lables\"" [observed: project]. `alloy validate` (parses and type-checks, starts nothing) is the check that catches
it; the role does not run it. `tests/access.py` therefore checks the generated block's attributes itself (`name`,
`address`, `module`, `labels`, nothing else).

## Known limitations

- `alloy validate` accepted the configuration; not yet seen running: the first deployment shows the labels on
  `probe_success{instance="prometheus.exporter.blackbox.access"}`.

## Verification

| Date | Method | Result |
|------|--------|--------|
| 2026-12-08 | read the v1.0.0 and v1.22.0 sources, the CHANGELOG and the `alloy fmt` documentation | `labels` supported; `fmt` does not catch unknown arguments |
| 2026-12-08 | `alloy fmt` and `alloy validate` (v1.22.0, offline) on the generated block and on a misspelt copy | generated: both exit 0; misspelt: `fmt` 0, `validate` 1; not yet seen live |
