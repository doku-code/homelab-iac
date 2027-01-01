---
title: Contributing to doku-netbox
description: ''
published: true
tags: []
editor: markdown
---

# Contributing to doku-netbox

> **Source:** doku-automation/doku-netbox-sdk · commit [c699ccf88d63](https://git.doku-lab.net/doku-automation/doku-netbox-sdk/src/commit/c699ccf88d63d4d77f73c932818eb28099939ed6/CONTRIBUTING.md) · `CONTRIBUTING.md` · [on v0.7.0](https://git.doku-lab.net/doku-automation/doku-netbox-sdk/src/tag/v0.7.0/CONTRIBUTING.md)

Thanks for looking. This file is for people; [AGENTS.md](/repositories/doku-netbox-sdk/agents) is the same ground for coding agents, and the
rules it calls invariants apply to every change.

## What the package is for

It reconciles NetBox with declared and observed infrastructure, **plan before apply, and it never deletes**. A change
that adds a way to delete a record, to write without a plan, or to print a token, a serial number or a hardware address
will not be accepted. Read the invariants in [AGENTS.md](/repositories/doku-netbox-sdk/agents#invariants-do-not-break-these) before a larger change.

## Set up and run the checks

Python 3.11 or later.

```sh
python3 -m venv .venv
.venv/bin/pip install -e '.[test]'
.venv/bin/ruff check . && .venv/bin/ruff format --check . && .venv/bin/pytest -q && .venv/bin/python -m build
```

The tests are offline: recorded Proxmox and OpenTofu fixtures under `tests/fixtures/` and an in-memory fake NetBox
(`tests/fakenetbox.py`). They need no network, no token and no container runtime. Please keep it so.

## What a pull request needs

- **A test for every behaviour change**, written against the fake NetBox or the fixtures, never a real service.
- **Synthetic data only** in fixtures and examples: `example.org`, `192.0.2.0/24`, `198.51.100.0/24`, `203.0.113.0/24`,
  and locally administered hardware addresses such as `02:00:5E:00:00:01`. No real hostnames, addresses, serial
  numbers or tokens.
- **No installation names in `src/`**: no URLs, organisation, site or tag names; those belong in the configuration.
  `tests/test_config.py` checks for some of them.
- **Style**: `ruff check` and `ruff format --check` are clean (line length 160).
- **A `CHANGELOG.md` entry** under the unreleased version for anything a user can see; a change to the plan file
  format bumps `PLAN_FORMAT` in `models.py` and is a breaking change.
- **Commit messages** follow [Conventional Commits](https://www.conventionalcommits.org/) (`feat(plan): …`,
  `fix(apply): …`, `test(…)`, `docs(…)`), one coherent change per commit.
- The build (`python -m build`) succeeds and the test suite passes in a fresh clone.

## Reporting a problem

Open an issue with what you ran, what you expected and what happened. Do not paste tokens, serial numbers or hardware
addresses; the tool shortens hardware addresses on purpose, and a report should too.

## Releases

Maintainers only: bump `__version__` in `src/doku_netbox/__init__.py` (the one place the version is written), add the
changelog entry, merge to `main`, tag the commit `vX.Y.Z`. See [AGENTS.md](/repositories/doku-netbox-sdk/agents#work).
