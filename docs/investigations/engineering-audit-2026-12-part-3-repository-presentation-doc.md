---
title: 'Engineering audit 2026-12, part 3: repository presentation, documentation publication and shared conventions'
description: READMEs, conventions, reusable tooling, documentation publication (Forgejo wiki, Wiki.js), external wiki and PR descriptions of the seven DokuLab repositories; findings A3-01 to A3-19.
published: true
tags:
- investigation
- current
- audit
- documentation
- wiki
- conventions
editor: markdown
date: '2026-12-07T00:00:00.000Z'
dateCreated: '2026-12-07T00:00:00.000Z'
---

# Engineering audit 2026-12, part 3: repository presentation, documentation publication and shared conventions

> **ID:** INV-engineering-audit-2026-12-part-3-repository-presentation-doc · **Type:** investigation · **Status:** current · **Updated:** 2026-12-07 · **Source:** Homelab/homelab-iac · commit [2a5197db3953](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/2a5197db395331de5ab66847c96737ae98f29031/docs/investigations/engineering-audit-2026-12-part-3-repository-presentation-doc.md) · `docs/investigations/engineering-audit-2026-12-part-3-repository-presentation-doc.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/investigations/engineering-audit-2026-12-part-3-repository-presentation-doc.md)
>
> **Related:** [Wiki.js documentation portal](/docs/guides/wiki) · [DokuLab engineering program](/docs/architecture/dokulab-program) · [ADR-027 — OpenProject Community Edition replaces Plane as the operational project-management system](/docs/decisions/adr-027-openproject-community-edition-replaces-plane-as-the-operatio) · [TASK-107 — Engineering audit baseline of 2026-12: repositories, SDK adoption, duplicates, packaging, documentation, CI performance, workflows and OpenProject](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-107-engineering-audit-baseline-of-2026-12-repositories-sdk-adopt.md) · [TASK-029 — Wiki.js 3 on k3s showing this repository's documentation](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-029-wiki-js-3-on-k3s-showing-this-repository-s-documentation.md) · [TASK-035 — Documentation maps: hub pages generated from the repository and a wiki with a curated sidebar](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-035-documentation-maps-hub-pages-generated-from-the-repository-a.md) · [TASK-088 — Wiki.js as the DokuLab documentation portal: domain navigation, provenance, several repositories, publication checks](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-088-wiki-js-as-the-dokulab-documentation-portal-domain-navigatio.md) · [TASK-054 — Renovate on k3s: scheduled CronJob, shared presets, explicit onboarding, pull requests only](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-054-renovate-on-k3s-scheduled-cronjob-shared-presets-explicit-on.md)

## Summary

The documentation itself is careful and mostly accurate; what is weak is everything around it. Each repository
reinvented its README layout, CI, release notes and Renovate wiring; there is no PR template, CONTRIBUTING or
SECURITY file anywhere. Two exporters publish the same homelab-iac documents to two portals (the public Forgejo wiki
and the LAN-only Wiki.js) with different selection and privacy rules, and the list of SDK releases the portal shows
is a hand-edited table that has fallen behind every release since 2026-12-04.

Most important:

1. **A3-01**: the doku-plane README's install command fails (`doku-plane==0.2.0` was never published).
2. **A3-02**: the portal shows stale SDK documentation (renovate-config v1.0.0, doku-tofu-modules v1.0.0) and none
   of doku-secrets-sdk and doku-plane-sdk, because the registry table it reads is maintained by hand.
3. **A3-03/A3-04**: two publication pipelines in one job with diverging rules; the Wiki.js step only runs if the
   Forgejo-wiki step succeeds, which matters as soon as the external wiki of directive section 18 is configured.

## Question

Part 3 of the engineering audit of TASK-107 (the task record is on the lead's main, not in this clone). Directive sections 11 to 23 and 26, assessment only: how the repositories present themselves, which conventions they
share, what exists to build a shared standards mechanism from, how documentation is owned and published, the state
of the Forgejo wikis, and the quality of pull request descriptions. Nothing was changed.

## Method

| Repository | Commit inspected | Source |
|---|---|---|
| Homelab/homelab-iac | `55ed1df` (this clone, main; the pack's `3d1e123` differs by 5 commits, none in the inspected paths) | clone |
| doku-automation/doku-secrets-sdk | `a1c70bc` | pack |
| doku-automation/doku-netbox-sdk | `9f332b1` | pack |
| doku-automation/doku-plane-sdk | `0ce9d76` | pack |
| doku-automation/doku-tofu-modules | `15582e4` | pack |
| doku-automation/doku-ansible-collection | `3fc7734` | pack |
| doku-platform/renovate-config | `ced0678` | pack |

- Pack files: every `forgejo/*.json` repository object, `*_pulls_*`, `*_releases_*`, `*_wiki_pages.json`,
  `Homelab_homelab-iac_actions_tasks*` (964 tasks), `packages_*.json`.
- Local runs (outputs under `.local/`, not committed): `scripts/forgejo-wiki.py --out` (223 pages) and
  `scripts/wiki-export.py --out --no-repositories` (250 pages) at `55ed1df`.
- Anonymous GETs to the project's Forgejo only: `swagger.v1.json` (Forgejo `17.0.1+gitea-1.22.0`), the PyPI simple
  pages of the three packages, the live `raw/branch/wiki/.wiki-export.json`, the wiki page list (pages 1–6 at 50).
  The Forgejo host name resolves to an RFC 1918 address from this sandbox: reachability from the Internet is not
  verified.
- README install commands executed in a throwaway venv (`.local/inst`), `--no-deps --index-url` as documented.
- Not inspected: the running Wiki.js (no credential, LAN route), Plane and OpenProject content, the harness upstream
  (`doku-code/agent-harness` answers 404 anonymously), maintenance state of third-party tools (no network beyond the
  Forgejo: "not verified: no network").

## 1. Repository presentation

### README against directive section 23

P present and usable, W weak (partial, stale or internal-only), M missing.

| Item | homelab-iac | secrets-sdk | netbox-sdk | plane-sdk | tofu-modules | ansible-coll. | renovate-config |
|---|---|---|---|---|---|---|---|
| What it is | W (stale) | P | P | P | P | P | P |
| Problem solved | W | W ("replaces scripts/secrets.py") | P | P | P | P | P |
| Who should use it | M | W | W | W | W | W | W |
| What it does not do | M | P (no fallback) | P (never deletes) | P (Limitations) | P | P (left out of 0.1.0) | M |
| Capabilities | W | P | P | P | P (module table) | P (role table) | P |
| Prerequisites | M | P | P | P | P (OpenTofu 1.13.9) | P | P (Node) |
| Installation | W (maintainer only) | W (`<forgejo>` placeholder) | W (pins 0.2.0) | **fails** (0.2.0) | P | P | n/a (preset reference) |
| Quick start | M | P | P | P | P | P | M |
| Minimal example | M | P | P | P | P | P | M |
| Configuration | M | P | P | P | W (in module READMEs) | P (argument specs) | P |
| Architecture boundaries | W (links only) | P | P | P | P | P | P |
| Development and testing | M (in AGENTS.md) | P | P | P | P | P | P (`validate.sh`) |
| Further documentation | P (table of entry docs) | W | W | P (`docs/plane-api.md`) | W | W | W |
| Known limitations | M | W (security notes only) | W (Scope) | P | W (Unreleased plan) | P | W |
| Security considerations | W (stale: Infisical) | P | P | P | W (one line) | W (no site values) | W |
| Licence | **M (no file)** | P | P | P | P | P | M (file only) |

Installation for someone outside, verified 2026-12-07 from this sandbox:

| Command (README) | Result |
|---|---|
| `pip install --no-deps --index-url …/doku-automation/pypi/simple doku-secrets==0.1.0` | installs; `doku-secrets --help` works |
| same, `doku-netbox==0.2.0` (README line 48) | installs, but 0.2.1 is the current release |
| same, `doku-plane==0.2.0` (README line 57) | **fails**: "from versions: 0.1.0, 0.3.0" |
| tofu `source = "git::…?ref=v1.2.0"` | tag exists (not executed: needs OpenTofu and the registry) |
| `ansible-galaxy collection install git+https://…,v0.1.0` | tag exists (not executed) |
| homelab-iac `make setup-controller` | maintainer-only by design: `.local/`, the workstation's venv and secret store |

All of it depends on the Forgejo being reachable; it resolves to a private address here (A3-17).

### One dense passage per repository (quoted, not rewritten)

| Repository | Quote |
|---|---|
| homelab-iac `README.md:35-37` | "The pin is `ansible/requirements.yml`: the release asset's URL, its version, its SHA-256 and the SHA-256 of its `FILES.json`. The target downloads the asset once into `.local/collections/` (no credential), refuses it unless its SHA-256 equals the pin, installs it from that verified file into `ansible/collections/`…" (one paragraph of 16 lines in "Controller setup") |
| secrets-sdk `README.md:10-11` | "`recovery-export` writes the bundle that rebuilds everything below Phase." |
| netbox-sdk `README.md:30-32` | "A text is redacted before it is cut, and a part of an address left at a cut (by this package, or where PyYAML shortens a quoted line with ` ... `) is shortened too." |
| plane-sdk `README.md:645-646` | "**Delivery** ignores a comment never seen whose `created_at` lies at or before the oldest trimmed one: that is outside the overlap window, after `keep_processed` comments on one item." |
| tofu-modules `README.md:22-24` | "The root keeps pinning its engine and its own `bpg/proxmox` version in its lock file; the module pins `bpg/proxmox` exactly (`0.112.0`), so the root's constraint must allow that version." |
| ansible-collection `README.md:101` | "Its "infrastructure" mode reads files and runs a script from homelab-iac (…) relative to `role_path`, and needs the switch's SNMP sign-in from the controller environment; the template also hard-codes…" (a 470-character table cell, homelab-specific, in a generic collection's README) |
| renovate-config `README.md:13` | The `default.json` cell: one table cell of about 640 characters listing ten settings separated by semicolons. |

Length: homelab-iac 79 lines, secrets 236, netbox 333, plane 670, tofu 63, ansible 142, renovate-config 46. The plane
README is a manual, not a README.

### Other entry documents

| Repository | LICENSE | CHANGELOG | CONTRIBUTING | SECURITY | PR template | AGENTS.md |
|---|---|---|---|---|---|---|
| homelab-iac | **none** (public repository) | none (tasks and Git) | none | none | none | yes (+ CLAUDE.md) |
| secrets / netbox / plane | MIT | Keep a Changelog | none | none (README section) | none | yes |
| tofu-modules | MIT | Keep a Changelog | none | none | none | yes |
| ansible-collection | MIT | Keep a Changelog (0.1.0 undated) | none | none | none | yes |
| renovate-config | MIT | **none** | none | none | none | none |

## 2. Conventions as they are

| Convention | homelab-iac | secrets-sdk | netbox-sdk | plane-sdk | tofu-modules | ansible-coll. | renovate-config | Best variant and why |
|---|---|---|---|---|---|---|---|---|
| Layout | `docs/` typed folders, `milestones/`, `tasks/`, `scripts/`, `tests/*.py` | `src/`, `tests/` | `src/`, `tests/`, `examples/` | + `docs/` | `modules/`, `examples/`, `scripts/`, `docs/` | `roles/`, `meta/`, `tests/`, `scripts/`, Makefile | flat JSON | Per archetype; Python SDKs converge on netbox's (`examples/`, `docs/` when needed) |
| README headings | Start here / Controller setup / Legacy | Install / Selecting / Configuration / CLI / API / Security / Development / Licence | Install / Configure / Use / Scope / Develop / Licence | Install / Environment / Use / … / Limitations / Develop / Licence | Consuming / Versioning / Development / Releasing / License | Install / Roles / adoption / Development / Release / License | Presets / Onboarded / Validation | secrets-sdk's: the only one with a security section; add plane's "Limitations" |
| Changelog | none | Keep a Changelog | same | same (0.3.0 section ~148 lines) | same, with "Planned" | same, undated | none | Keep a Changelog, dated, one summary line per release (netbox) |
| Release-note source | none | none: no Forgejo release | none | none | CHANGELOG section, `scripts/forgejo-release.mjs` (Node) | CHANGELOG section, `scripts/forgejo_release.py` | none: tags only | CHANGELOG section (tofu/ansible), one shared implementation |
| PR template | none | none | none | none | none | none | none | — |
| Commit style | Conventional, 808 of 812 | 16 of 17 | 42 of 44 | 55 of 55 | 20 of 21 | 18 of 19 | 4 of 5 | Conventional (exceptions are "Initial commit" and two `revert(…)`) |
| Integration | local merges, 0 PRs | PRs, linear | PRs, linear | PRs, linear | PRs, one merge commit | PRs, linear | PRs | PRs, so a description exists |
| CI | push-only `validate.yml` on `homelab-iac` (deliberate), docs and wiki workflows | `ci`/`release`, `doku-ci` | identical to plane | identical to netbox | `ci`/`release` via `scripts/*.sh` | `ci`/`release` via Make | **no CI** | tofu/ansible: CI calls the script or Make target a developer also runs |
| Checkout action | `code.forgejo.org/actions/checkout@v6.0.0` (tag) | v4.4.0 (SHA) | v4.3.1 (SHA) | v4.3.1 (SHA) | v4.4.0 (SHA) | v7.0.1 (SHA) | — | SHA pin, one version, Renovate-updated |
| Package metadata | n/a | hatchling, MIT, no `[project.urls]` | same | same | Git tags | `galaxy.yml` with repository/homepage/issues URLs | n/a | galaxy.yml's URLs; the Python packages lack them |
| Renovate | `#v1.1.0` + own rules | `:python-sdk#v1.1.0` | same | same + nh3/lxml off | unpinned default, **not onboarded** | `#v1.0.0`, **not onboarded** | default | pinned tag, onboarded |
| Doc frontmatter | harness schema (id, type, status, dates, relations) | none | none | none | none | none | none | harness schema in homelab-iac; minimal `title`/`summary` for SDK `docs/` |
| Lint/format | harness check, docs-maps check, gitleaks | ruff (120) | ruff | ruff (160) | `tofu fmt` | ansible-lint | renovate validator (manual) | as is, plus one Markdown check |

The netbox and plane `ci.yml` are identical apart from comments; secrets differs in 37 lines (pins, step names). The
upload requirement file is `twine.in` in two repositories and `upload.in` in the third.

## 3. What exists to reuse, and options for a shared toolkit

### Inventory

| Asset | What it already does | Reusable for |
|---|---|---|
| Vendored harness (`tools/agent-harness`, 0.1.0) | `init`/`update` with a managed-file manifest (`.harness/manifest.json`: SHA-256 per installed file, kinds managed/block/generated/seed; `update` is a dry run unless `--apply`, local edits are conflicts, never overwritten); 23 document templates (architecture, decision, guide, runbook, troubleshooting, migration, implementation report, investigation…); `harness new`; `harness check` (frontmatter schema, internal links, indexes, secret patterns); `docs index`; `export-wiki`/`publish-wiki`; pre-commit hooks | The design of drift detection and safe upgrades; templates and schema for knowledge documents. Agent tooling, used by homelab-iac only, the operator's separate project: reuse as is, change nothing upstream |
| `scripts/wiki-export.py` (813 lines, `tests/wiki.py`) | Tracked-Markdown discovery, path mapping, link rewriting, provenance line, related links, domains, manifest, freshness, secret patterns, never-forced push, several repositories at pinned tags | It is the publication adapter of directive section 19: keep, do not rewrite |
| `scripts/forgejo-wiki.py` | Navigation around the harness's Forgejo-wiki pages | Retire with the Forgejo wiki (A3-03) |
| `scripts/docs-maps.py` | Generated blocks in `docs/home.md` and `docs/hubs/` with `--check` | Pattern for generated sections inside human documents |
| `scripts/check-quality.py` | Parses YAML/Python/shell, guards the CI gate | homelab-iac only |
| `scripts/plane-pages.py` | Generated Plane pages with a version marker | Retire with Plane (ADR-027) |
| `doku-platform/renovate-config` | Versioned presets, five consumers pinning `#v1.1.0` | The model for versioned shared policy |
| tofu `release-guard.sh` + `forgejo-release.mjs`; ansible `forgejo_release.py` | Tag on main, SemVer, CHANGELOG section, idempotent re-run, release creation | Two implementations of one release-notes step |
| `dokulab-program.md` "Repository conventions" | A prose checklist | Becomes the archetype's content |

No repository initialization mechanism exists for the SDK repositories: each was written by a worker from the prose
checklist, which explains the drift in section 2.

### Options

| Option | For | Against |
|---|---|---|
| A. New `doku-platform/doku-engineering-toolkit` | Clean owner for templates and release tooling; tags and the PyPI registry exist; Renovate can propose updates; sits beside `renovate-config` | One more repository; must start with consumers (directive section 11) |
| B. Extend `renovate-config` | Already versioned and consumed by five repositories | Its contract is "Renovate presets read from the root"; templates and a package change the meaning of every tag; it has no CI |
| C. Extend the agent harness | Already has templates, manifest, drift detection | The operator's separate project; agent-oriented; vendored, not published; the SDKs do not use it |
| D. Keep in homelab-iac | Where the working publication code is | Public generic SDKs must not depend on the infrastructure repository (directive section 18) |

Recommendation: A, small. Do not move `wiki-export.py`: it has one deployment (homelab-iac's CI pulls the SDKs at
their tags) and it works; move it only if a second repository has to publish itself.

### Mature tools that would do the generic work

Maintenance state: not verified (no network beyond the project's Forgejo).

| Need | Candidate | Would replace |
|---|---|---|
| Archetypes, version marker, drift, preview, safe upgrade | Copier (`copier copy`, `copier update --pretend`; `.copier-answers.yml` records the template tag; three-way merge keeps local edits) | The prose checklist and hand-copied `ci.yml`/`release.yml`/`pyproject` blocks |
| Markdown lint | markdownlint-cli2 (Node) or PyMarkdown (Python) | Nothing today |
| Markdown formatting | mdformat (frontmatter and tables plugins) | Hand formatting |
| Link check | lychee (`--offline` for repository links) | `harness check` covers homelab-iac internal links only |
| Frontmatter schema | check-jsonschema with one schema | Ad hoc; the harness schema stays for homelab-iac |
| Changelog validation, section extraction | python-kacl (Keep a Changelog) | `forgejo-release.mjs`, `forgejo_release.py` |
| Release creation | `actions/forgejo-release` (code.forgejo.org) or the Forgejo API from one script | The same two scripts; adds releases to the Python SDKs |
| API/CLI reference | pdoc (Python), terraform-docs (OpenTofu modules), `ansible-doc` (already run in `verify-install`) | Hand-written tables |

### Smallest first version with real consumers

1. A Copier template `python-sdk` (README skeleton with the section 23 headings, `ci.yml`, `release.yml`, PR
   template, `pyproject` metadata with `[project.urls]`, Renovate file) applied to secrets, netbox and plane: three
   consumers whose files are already nearly identical.
2. One release step: validate CHANGELOG, extract the version's section, create or update the Forgejo release, attach
   artifacts. Consumers: the three Python SDKs (no release page today), tofu and ansible (replacing two scripts),
   renovate-config.
3. A `.forgejo/pull_request_template.md` in two sizes (short change; risky change with compatibility, security,
   validation, rollback), in the template.

Documentation publication, CI performance reports and the other archetypes come later.

## 4. Documentation ownership and publication as built

### Where documents live

| Kind | Lives in | Editable copies |
|---|---|---|
| homelab-iac architecture, ADRs, guides, references, investigations | `docs/` | Git only; published twice (Forgejo wiki, Wiki.js) and partly quoted into Plane pages |
| Tasks, milestones | `tasks/`, `milestones/` | Git; work state in Plane (ADR-022), moving to OpenProject (ADR-027, TASK-097 planned) |
| SDK documentation | each repository's README, CHANGELOG, `docs/` | Git; published to Wiki.js at a registry-pinned tag |
| Registry of releases | `docs/architecture/dokulab-program.md` "Registry" | hand-maintained; duplicates tags and the package registry (A3-02) |
| Onboarded Renovate repositories | homelab-iac `services/renovate/config.js` and renovate-config `README.md:21-31` | **two hand-edited copies** ("this table mirrors it") |
| Collection adoption | ansible-collection README "homelab-iac adoption" and homelab-iac `README.md:32-47` | two descriptions of one procedure |
| Agent instructions | `AGENTS.md`, `CLAUDE.md` project notes | `CLAUDE.md` restates parts of `AGENTS.md` |
| Wiki.js pages | generated, but every SSO user is a wiki administrator (A3-05) | can be edited in the wiki until the file next changes |

### Publication as built

| Aspect | Forgejo wiki (TASK-035) | Wiki.js (TASK-029, TASK-088) |
|---|---|---|
| Trigger | push to `main` touching `README.md`, `AGENTS.md`, `docs/**`, `milestones/**`, `tasks/**`, `history/**`, the scripts, `harness.yaml`, the harness; `workflow_dispatch` (`harness-wiki-publish.yml:15-31`) | same job, next step |
| Runner, gate | `homelab-iac`, `forgejo.ref == main && CI_QUALITY_APPROVED` | same |
| Credential | job token, through the environment | job token, as an `http.extraheader` for the one push |
| Source | homelab-iac `docs/**/*.md`, `milestones/`, `tasks/`, `history/`, README (`harness.yaml:218-231`) | homelab-iac `README.md`, `AGENTS.md`, `docs/` without `archive/`, `milestones/`, `tasks/`, `history/`; SDK repositories at the registry's tags |
| Destination | `Homelab/homelab-iac.wiki.git` (public with the repository) | branch `wiki` of homelab-iac; the Wiki.js Git storage pulls it every 5 minutes, `syncMode: pull` (`wiki-admin.py:28-34`) |
| Direction | one-way, every page replaced | one-way, one commit on top, never forced |
| Path mapping | flat page names (`decisions-ADR-…`) | lowercased paths; SDKs under `repositories/<name>/`; homelab-iac at the root |
| Links | harness rewrite plus Forgejo file links | document links to wiki paths, other files to Forgejo |
| Provenance | banner with source file | ID, type, status, date, repository, last commit (immutable link), path; related links |
| Removal | all `*.md` removed and re-copied each run | deletion in the branch; Wiki.js applies the diff |
| Exclusion flag | `wiki: false` | `visibility: private` |
| Secret patterns | harness patterns | own patterns, gitleaks in CI |
| Freshness | none | `windmill/f/wiki/freshness` every 15 minutes (schedule `enabled: true`), alerts |
| Size today | 223 pages (live list: 223) | 262 files from `55ed1df` (live manifest) |

Live manifest of the `wiki` branch (2026-12-07): homelab-iac `55ed1df` (222 documents), doku-netbox-sdk v0.2.1,
renovate-config **v1.0.0**, doku-tofu-modules **v1.0.0**, doku-ansible-collection v0.1.0. Tags that exist:
renovate-config v1.1.0, tofu v1.2.0, secrets v0.1.0 (package published), plane v0.3.0 (package published).

What it publishes that it should not (directive section 21): the task registry (106 pages, about 880 KB of a 2.7 MB
export), 27 milestones, `AGENTS.md` (as page `agents`), generated bulk (`docs/knowledge-map.md` 97 KB,
`docs/dashboard.md` 28 KB). The tasks index still says Plane owns the work state (`wiki-export.py:82`) although
ADR-027 is accepted.

Repositories that publish nothing themselves: all six SDK and platform repositories. Their documentation reaches
Wiki.js only through homelab-iac's job, and only after a person updates the registry row.

What the repositories say about Wiki.js: image and chart `3.5.0` (`services/wiki/values.yaml:8`,
`services/argocd/apps/wiki.yaml`), external PostgreSQL database `wiki`, no volume, Git storage pull-only from branch
`wiki` without credentials, Authentik OIDC with auto-enrolment into `Administrators`, Guests denied by the 3.5
default (not changed by `wiki-admin.py`), route LAN-only (`access.yaml`), `/metrics` excluded from the route.
TASK-088 lists as not verified live: sidebar, page count, guest access, removal, the alert, HTML sanitisation, tag
protection.

### Gap to directive sections 16 to 22

- 16: no ADR records the ownership model (Git → Wiki.js → OpenProject); the registry and the Renovate list exist twice.
- 17: installed version, permissions, navigation and storage state are claims in Git, not verified (questions below).
- 18: no external wiki anywhere; homelab-iac's built-in wiki is a second, public portal; six empty built-in wikis.
- 19: the adapter exists and is close to the directive (provenance, manifest, freshness, never forced); missing: SDK
  frontmatter, a namespace for homelab-iac itself, automatic release selection, assets (none today), a check that the
  18 Mermaid diagrams render.
- 20: dry run exists (`--out`); hand-created pages are only detected (`WikiPagesNotPulled`), not prevented; every SSO
  reader is an administrator; raw HTML from SDK READMEs relies on an unverified sanitisation setting.
- 21: task registry, agent instructions and generated bulk are published; planned vs verified shows only as `status`.
- 22: no deterministic Markdown formatting or linting; SDK releases reach the portal only through a manual registry
  edit; Wiki.js is not needed for recovery (met).

## 5. Forgejo external wiki

| Repository | `has_wiki` | `external_wiki` | Built-in content | Suggested target |
|---|---|---|---|---|
| Homelab/homelab-iac | true | null | 223 pages generated by `harness-wiki`, last from `55ed1df`; nothing hand-written (every page's last author is `harness-wiki`) | Wiki.js portal home, once the portal's audience is decided (A3-17) |
| doku-secrets-sdk | true | null | none (API: "target couldn't be found") | public fallback: the README, or Wiki.js `repositories/doku-secrets-sdk` if the portal is public |
| doku-netbox-sdk | true | null | none | same pattern |
| doku-plane-sdk | true | null | none | retire with Plane, or same pattern |
| doku-tofu-modules | true | null | none | same pattern |
| doku-ansible-collection | true | null | none | same pattern |
| doku-platform/renovate-config | true | null | none | `has_wiki: false`: the README is the documentation |

Nothing needs reconciling: the only content is generated from Git.

Forgejo 17.0.1 API (`swagger.v1.json`): `PATCH /api/v1/repos/{owner}/{repo}` with `EditRepoOption`, fields
`has_wiki` (boolean) and `external_wiki` (`ExternalWiki`: `external_wiki_url`, string), also `wiki_branch` and
`globally_editable_wiki`. To set the link: `{"has_wiki": true, "external_wiki": {"external_wiki_url": "<url>"}}`; to
remove the tab: `{"has_wiki": false}`. Needs a token with repository administration. In the Gitea code Forgejo
derives from, `has_wiki: true` without `external_wiki` selects the built-in wiki; the harness's `bootstrap_wiki`
sends exactly that when a clone of the `.wiki.git` fails (`harness/wiki.py:427-429`), so the Forgejo-wiki step must
be removed before the external URL is set (A3-04; to verify, question 8). No IaC provider for Forgejo repositories is
used in homelab-iac.

## 6. Pull request descriptions

| Repository | PRs | Description length | Structure | Reviewer understands? |
|---|---|---|---|---|
| homelab-iac | **0** | — | changes merged locally by the lead; descriptions are commit messages and tasks | only with the task |
| secrets-sdk | 3 | 449–1631 chars | prose and bullets, no headings (the Renovate PR has its own) | mostly |
| netbox-sdk | 4 | 449–1150 | prose and bullets | yes |
| plane-sdk | 3 | 449–1501 | bullets | partly: 9 818 added lines in #4 |
| tofu-modules | 3 | 702–923 | what, why, also, checks | yes |
| ansible-collection | 3 | 273–510 | one paragraph | yes for #2–#3, thin for #1 (2 534 lines) |
| renovate-config | 2 | 488–780 | one paragraph | yes |

No PR has a comment (`comments: 0` on all 18): review evidence is stated in the description ("independent review
before merge") and is not visible on Forgejo.

- Good: **doku-tofu-modules #3** (what, why with measured numbers, compatibility "the mocked default plan is
  byte-identical", checks with counts). **doku-netbox-sdk #5** (two headline changes, what stays compatible, review
  outcome, test count, clean-clone verification).
- Poor: **doku-plane-sdk #4** (9 818 additions in 32 files, a new broker with its own security model, described in
  four dense bullets; no compatibility or rollback statement, no validation command). **doku-secrets-sdk #4** (copied
  from netbox: "Renovate pinned library ranges, for example doku-netbox's runtime `PyYAML>=6.0`"; doku-secrets has no
  dependency, so the text does not describe this repository's change).

## Findings

| ID | Sev. | Class | Finding | Evidence | Remediation |
|---|---|---|---|---|---|
| A3-01 | high | verified | The doku-plane README installs `doku-plane==0.2.0`, which was never published; the command fails. | doku-plane-sdk@0ce9d76 `README.md:57`; simple index lists 0.1.0, 0.3.0; pip output | Pin 0.3.0; run README install commands in CI against the registry |
| A3-02 | high | verified | The portal's SDK selection is a hand-edited registry that lags every release: renovate-config and tofu-modules published at v1.0.0, secrets (v0.1.0) and plane (v0.3.0) absent; the registry still says secrets "not published" and plane "in development". | homelab-iac@55ed1df `docs/architecture/dokulab-program.md:151-156`; live `.wiki-export.json`; `REVISIONS.txt` tags; `packages_doku-automation.json` | Derive the published tag from Git tags (latest SemVer on main), or fail CI when a row is behind |
| A3-03 | high | verified | Two exporters publish the same documents to two portals with different selection and exclusion rules (`wiki: false` vs `visibility: private`); the Forgejo wiki of the public repository is a second, public portal of 223 pages. | homelab-iac@55ed1df `harness.yaml:218-231`, `scripts/wiki-export.py:261-270`, `tools/agent-harness/harness/wiki.py:94-122`; `Homelab_homelab-iac.json` | Choose Wiki.js as the one portal; drop the Forgejo-wiki step, then set the external wiki |
| A3-04 | high | verified | The Wiki.js export is the last step of the same job as the Forgejo-wiki publication; when that step fails, Wiki.js is not updated. The harness re-enables the built-in wiki through the API when its clone fails, which would undo an external-wiki setting. | homelab-iac@55ed1df `.forgejo/workflows/harness-wiki-publish.yml:64-79`; `tools/agent-harness/harness/wiki.py:413-443` | Remove the Forgejo-wiki step before switching to the external wiki; never chain the two |
| A3-05 | medium | verified | Every Authentik sign-in is enrolled in the wiki's `Administrators` group, so every reader can edit or create pages of a "generated, read-only" portal; an edit survives until the file next changes. | homelab-iac@55ed1df `scripts/wiki-admin.py:45,156`; `docs/guides/wiki.md:117-118` | Enrol SSO users in a read-only group; administration by the local administrator only |
| A3-06 | medium | verified | The portal publishes the raw task registry (106 pages), milestones, `AGENTS.md` and generated bulk (knowledge map 97 KB, dashboard 28 KB); the tasks index names Plane as owner after ADR-027. | homelab-iac@55ed1df `scripts/wiki-export.py:66-69,82`; local export sizes | Exclude `tasks/`, `milestones/`, `AGENTS.md` and generated indexes; link them on Forgejo |
| A3-07 | medium | verified | No PR template, CONTRIBUTING or SECURITY file in any repository; homelab-iac has no pull requests at all, so its reviewable change descriptions exist only in commits and tasks. | file inventory of the seven repositories; `Homelab_homelab-iac_pulls_state_all_limit_50.json` (empty) | One PR template in two sizes via the archetype; a SECURITY note per public repository |
| A3-08 | medium | verified | The homelab-iac README is stale and maintainer-only: "Docker Compose runs services", `pve-management` "standalone", "Infisical supplies runtime secrets today", everything under "Legacy implementation"; the public repository has no licence. | homelab-iac@55ed1df `README.md:3-10,71-79`; no `LICENSE` | Rewrite to the infrastructure-composition archetype; the operator decides the licence |
| A3-09 | medium | verified | The `renovate.json` of doku-tofu-modules and doku-ansible-collection are inert: neither repository is in Renovate's `repositories`; they also pin the preset differently (unpinned; `#v1.0.0`). renovate-config's README table is a hand copy of `config.js`. | homelab-iac@55ed1df `services/renovate/config.js:15-21`; tofu@15582e4 and ansible@3fc7734 `renovate.json:3` | Onboard both at `#v1.1.0`; generate or drop the README table |
| A3-10 | medium | verified | Release notes: tofu and ansible build them from the CHANGELOG with two different scripts (Node, Python); the three Python SDKs and renovate-config have tags (and packages) but no Forgejo release. | `*_releases_limit_50.json`; tofu@15582e4 `scripts/forgejo-release.mjs`; ansible@3fc7734 `scripts/forgejo_release.py` | One shared release step (A3-13) used by all six |
| A3-11 | medium | verified | Every repository has the built-in wiki enabled and no external wiki; six Wiki tabs lead to an empty wiki. | `forgejo/*.json` (`has_wiki: true`, `external_wiki: null`); six `*_wiki_pages.json` errors | Set per repository as in section 5 |
| A3-12 | medium | verified | SDK install sections contradict the access model and each other: netbox and plane say "A private registry needs credentials", secrets uses a `<forgejo>` placeholder and token instructions, homelab-iac says reads are anonymous; netbox pins 0.2.0 while 0.2.1 is current. | netbox@9f332b1 `README.md:48,51`; plane@0ce9d76 `README.md:60`; secrets@a1c70bc `README.md:22,35`; homelab-iac `README.md:59-60` | One install snippet in the template, version filled at release |
| A3-13 | medium | recommendation | No shared standards mechanism exists; the Python SDKs are hand copies of each other with drift. A small `doku-platform/doku-engineering-toolkit` (Copier template, release-notes step, PR template) has three to six consumers from day one. | section 2 matrix; `ci.yml` comparison (netbox = plane, secrets 37 lines apart) | Build the first version of section 3; leave `wiki-export.py` in homelab-iac |
| A3-14 | medium | verified | No ADR records the documentation ownership model; TASK-088's live acceptance (removal, alert, sidebar, guest access, sanitisation) is open while TASK-029 is completed. | `docs/decisions/` (ADR-001 to ADR-027); TASK-088 "Acceptance status" | ADR for Git → Wiki.js → OpenProject; close TASK-088 with live evidence |
| A3-15 | low | verified | No Markdown lint, format or link check in any repository; SDK documentation is not validated and has no frontmatter, so its portal pages carry no type, status or date. | workflow inventory; SDK `docs/*.md` | One lint and an offline link check through the template |
| A3-16 | low | verified | PR descriptions are uneven: plane #4 (9 818 lines) has no compatibility, rollback or validation section; secrets #4 describes another repository's dependency. | `doku-automation_doku-plane-sdk_pulls_state_all_limit_50.json` #4; secrets #4 | PR template with a "risky change" variant (A3-07) |
| A3-17 | low | question | The Forgejo host name resolves to a private address here. If it is not reachable from the Internet, "public" repositories, their install commands and any external wiki link work only on the LAN; Wiki.js is LAN-only and sign-in-only. | name resolution from this sandbox; `services/wiki/access.yaml` | Decide the public documentation destination per repository before setting external wikis |
| A3-18 | low | verified | CI drift between repositories of one archetype: four checkout versions (v4.3.1, v4.4.0, v7.0.1 by SHA; v6.0.0 by tag in homelab-iac), `twine.in` vs `upload.in`, ruff line length 120 vs 160; renovate-config has no CI. | workflow files of the seven repositories | Converge through the template; Renovate keeps the SHA pins |
| A3-19 | low | verified | Cosmetic: "Licence"/"License" and "Develop"/"Development" headings; ansible 0.1.0 changelog undated; plane 0.3.0 changelog section about 148 lines; a stray "Forgejo 17.0.1 (TrueNAS app…)" paragraph under "Documentation portal". | READMEs; `CHANGELOG.md` files; homelab-iac `dokulab-program.md:256` | Fix with the template rollout |

Count: high 4, medium 10, low 5.

## Inferences

- The drift in section 2 follows from initialisation by agents working from a prose checklist; a template with an
  answers file would turn it into a reviewed diff.
- The registry lag (A3-02) will recur with every release while a person copies tag and commit into a table.
- A public Forgejo wiki and a private Wiki.js with the same content means the "private portal" protects nothing
  today; the access decision only matters once content diverges (private documents, other repositories).

## Open questions

For the lead to verify live:

1. Wiki.js, Administration → System Info: the running version (Git says 3.5.0).
2. Wiki.js storage: is the Git target `branch: wiki`, `syncMode: pull`, interval 5m, and is its last agreed commit
   the export of `55ed1df`? Does `make wiki-status` report 262 pages like the manifest?
3. Has anyone edited or created a page in Wiki.js (`WikiPagesNotPulled` history, page history)? How many users are in
   `Administrators`?
4. From a private browser window on the LAN: does the wiki ask for a sign-in (guests denied)?
5. Administration → Security: is HTML sanitisation on? Do the 18 Mermaid diagrams render?
6. Navigation: does the sidebar show the domains (automations with storage operations on)?
7. Is the Forgejo reachable from the Internet, and is the homelab-iac Forgejo wiki anonymously readable from outside?
   Which public destination should an SDK's Wiki tab use?
8. On a scratch repository: after `PATCH {"has_wiki": true, "external_wiki": {…}}`, does a push to `<repo>.wiki.git`
   still succeed, and what does `GET /repos/{owner}/{repo}` return for `has_wiki`?
9. Are the SDK release tags protected (Settings → Tags), as `docs/guides/wiki.md:189-190` requires?

## What works and should be kept

- `scripts/wiki-export.py`: one-way, deterministic, never forced, provenance with immutable links, related links,
  domains from frontmatter, tag-pinned SDK clones, freshness check with alerts, mutation-checked tests.
- Job-token-only publication on `main`, no `pull_request` trigger, credentials never in URLs.
- Keep a Changelog with SemVer in every SDK; tofu and ansible already put the CHANGELOG section on the release page.
- Conventional Commits everywhere (above 94 % in every repository).
- renovate-config's model: versioned shared policy that consumers pin by tag and update through a reviewed PR.
- The harness's managed-file manifest (hash per installed file, dry-run update, conflicts never overwritten): the same
  idea as Copier's answers file; reuse the idea, do not modify the harness.
- The safety, configuration and limitation sections of the SDK READMEs (secrets "Security notes", plane
  "Limitations", netbox's data table): accurate and specific, worth templating rather than rewriting.
- Wiki.js is on no recovery path: every page is generated from Git.
