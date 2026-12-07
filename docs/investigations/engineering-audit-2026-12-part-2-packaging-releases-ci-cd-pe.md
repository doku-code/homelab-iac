---
title: 'Engineering audit 2026-12, part 2: packaging, releases, CI/CD performance and supply chain'
description: Read-only audit of published packages, releases, CI/CD durations, workflow structure and supply chain across homelab-iac and the doku SDKs (TASK-107, findings A2).
published: true
tags:
- investigation
- current
- audit
- packaging
- releases
- ci
- performance
- supply-chain
editor: markdown
date: '2026-12-07T00:00:00.000Z'
dateCreated: '2026-12-07T00:00:00.000Z'
---

# Engineering audit 2026-12, part 2: packaging, releases, CI/CD performance and supply chain

> **ID:** INV-engineering-audit-2026-12-part-2-packaging-releases-ci-cd-pe · **Type:** investigation · **Status:** current · **Updated:** 2026-12-07 · **Source:** Homelab/homelab-iac · commit [2a5197db3953](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/2a5197db395331de5ab66847c96737ae98f29031/docs/investigations/engineering-audit-2026-12-part-2-packaging-releases-ci-cd-pe.md) · `docs/investigations/engineering-audit-2026-12-part-2-packaging-releases-ci-cd-pe.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/investigations/engineering-audit-2026-12-part-2-packaging-releases-ci-cd-pe.md)
>
> **Related:** [CI/CD baseline and runner topology (2026-12-04)](/docs/investigations/ci-cd-baseline-and-runner-topology-2026-12-04) · [TASK-107 — Engineering audit baseline of 2026-12: repositories, SDK adoption, duplicates, packaging, documentation, CI performance, workflows and OpenProject](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-107-engineering-audit-baseline-of-2026-12-repositories-sdk-adopt.md) · [TASK-080 — Workflow architecture: parallel jobs, superseded runs, merge-gate evidence reuse, reusable conventions for repositories](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-080-workflow-architecture-parallel-jobs-superseded-runs-merge-ga.md) · [TASK-081 — Runner observability: host metrics, Forgejo Actions queue and duration metrics, dashboard and alerts](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-081-runner-observability-host-metrics-forgejo-actions-queue-and.md) · [TASK-082 — CI throughput verification: representative concurrent workloads against the baseline](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-082-ci-throughput-verification-representative-concurrent-workloa.md)

## Summary

The published artifacts are sound where it matters most: every wheel and sdist on the registry is byte-identical to
its tag, installs from the Forgejo index alone and runs; the collection asset matches the digest homelab-iac pins.
What is weak is around them: metadata, release pages, the runtime image and the CI economics. Most important:

1. **A2-01** The three Python SDKs publish from a job on the shared validation pool that fork pull requests reach,
   in the same container that first installs unhashed tools from PyPI, contrary to ADR-025's own placement rule.
2. **A2-02** The merge gate takes 44 min (median of 8 pushed runs) for the suite Forgejo runs in 3 min on the same
   commits; 39 % of all gate minutes went into runs that never pushed. History cannot say where the time goes.
3. **A2-03** Every CI job of every repository runs in `ci-base:1.0.0`, built by hand on 2026-09-20 from an unpinned
   base, referenced by a mutable tag, never published by its workflow (the one run failed), and without Python.

## What was inspected

| Source | Revision or date |
|---|---|
| Homelab/homelab-iac | `3d1e123` (evidence pack); this clone `55ed1df` for the merge-gate scripts (unchanged since) |
| doku-secrets-sdk / doku-netbox-sdk / doku-plane-sdk | `a1c70bc` / `9f332b1` / `0ce9d76` |
| doku-tofu-modules / doku-ansible-collection / renovate-config | `15582e4` / `3fc7734` / `ced0678` |
| Pack `forgejo/` | releases, tags, branches, pulls, issues (Renovate dashboards), `actions_tasks` of all repositories (homelab-iac: 764 tasks, ids deduplicated across the overlapping page files), `packages_*.json` |
| Pack `runtime/` | `merge-gate-runs.txt`, `python-and-collections.txt`, `systemd-user-units.txt` |
| Live, anonymous GET to git.doku-lab.net (2026-12-07) | `/api/v1/version` (17.0.1+gitea-1.22.0), package lists of doku-automation, doku-platform, Homelab and the user doku-code, PyPI simple pages, the `ci-base:1.0.0` manifest and config blob, the collection release asset, two module tags |
| Installation tests | throwaway venvs and a scratch root under `.local/audit-a2/` of the clone (git-ignored) |

Not inspected: job logs and per-step timings (not in the API answers), merge-gate logs (`.local/merge-gate/` on the
workstation), runner hosts and their metrics, whether the doku-* names exist on pypi.org (no network beyond Forgejo),
Actions secrets and their scope. The computation scripts were kept out of the commit.

## 1. Package and artifact quality

| Artifact | Metadata | Contents | Build as the workflow does it | Checksums, provenance |
|---|---|---|---|---|
| `doku-secrets` 0.1.0 (wheel, sdist) | name, summary, `License-Expression: MIT`, `Requires-Python >=3.11`, no runtime deps, script `doku-secrets`; **no Project-URL** (homepage, source, docs, changelog), no Python-version classifiers, no `py.typed` | wheel: package and dist-info only; sdist adds tests, README, CHANGELOG, LICENSE, `.gitignore`; nothing private | backend `hatchling>=1.27` (floor only: this wheel says Metadata-Version 2.5, the others 2.4, so a newer hatchling built it); `build`, `pytest`, `ruff` from PyPI without hashes; fixed 2020-02-02 timestamps (deterministic archives) | sha256 on the simple page and the files API, equal to `requirements-doku.txt`; every file equal to tag `v0.1.0` (checked); no attestation; package not linked to its repository (`repository: null`) |
| `doku-netbox` 0.2.0, 0.2.1 | as above, dependency `pyyaml>=6.0`, script `doku-netbox`; same gaps | sdist adds tests, fixtures (synthetic: `pve-a`, `BC:24:11:00:…`), `examples/config.yaml` | `hatchling==1.27.0` without hash; test extras `pytest>=8`, `build>=1.2` unpinned in the release job | as above; 0.2.1 equal to its tag |
| `doku-plane` 0.1.0, 0.3.0 | as above, no runtime deps, script `doku-plane`; same gaps | sdist adds tests, `docs/plane-api.md`, five example JSON files | as netbox | as above; 0.3.0 equal to its tag |
| `doku.infra` 0.1.0 (collection asset) | namespace, name, version, MIT, dependencies (`ansible.posix >=1.5.0`, `ansible.windows >=2.0.0`, `community.general >=8.0.0`), repository, homepage, issues; **no `documentation`**; `requires_ansible >=2.21.0` | roles, meta, README, CHANGELOG, LICENSE, MANIFEST/FILES.json; tests, scripts and tooling excluded by `build_ignore` | hash-locked toolchain (uv, ansible-core, ansible-lint); archive mtimes are build time, so a rebuild changes the digest | sha256 `949e3f73…` and FILES.json `6079489d…` equal the pins in `ansible/requirements.yml`; the verify job hands the sha256 to the release job; not shown on the release page |
| `doku-tofu-modules` v1.0.0–v1.2.0 (git tags) | README per module, CHANGELOG; provider `bpg/proxmox` pinned exactly `0.112.0`; no `required_version` (deliberate) | modules, tests, examples, lock files | n/a (source by tag) | consumed as `git::…?ref=v1.x.0`, a movable tag, not a commit |
| `ci-base:1.0.0` (OCI, user doku-code) | labels `image.source`, `image.revision=e1d337b`; no version, licence or description labels | 12 layers, 530 MB compressed (the full `node:22-bookworm`), git, jq, Infisical CLI, gitleaks; **no python3** | built 2026-09-20 from `FROM node:22-bookworm` (unpinned); the workflow's only run (#54, 2026-11-13) failed after 3 s; today's Dockerfile pins the base by digest, so the image is not what the repository describes | digest `sha256:955bc9c5…`; referenced by tag only in every runner label |

**Installation from the registry alone** (`--index-url` of the doku-automation index, no other index):

| Test | Result |
|---|---|
| `pip install --require-hashes --no-deps -r requirements-doku.txt` into a clean venv (Python 3.13.18) | installed doku-secrets 0.1.0, doku-plane 0.3.0, doku-netbox 0.2.1 |
| `doku-secrets --help`, `--version`; `list-keys` without a store | usage; `0.1.0`; refuses with "no store selected … no default, no fallback" |
| `doku-plane --help`, `--version`; `import doku_plane.markdown` | usage; `0.3.0`; imports |
| `doku-netbox` with dependencies from the Forgejo index only | **fails**: PyYAML is not on that index. With PyYAML present: usage, `0.2.1`, `redact_text("…BC:24:11:AA:BB:CC…")` returns `BC:24:11:…` |
| `ansible-galaxy collection install --no-deps` of the release asset (ansible-core 2.21.7), `collection list`, `ansible-doc -t role doku.infra.nfs_server` | installs, lists 0.1.0, renders the role documentation |
| `tofu get` (1.13.9) of `headless-vm-disposable?ref=v1.2.0` and `headless-vm?ref=v1.1.0` | both modules download anonymously |

**Dependency confusion.** homelab-iac installs with `--index-url` only, `--require-hashes` and `--no-deps`
(`requirements-doku.txt:1-8`, Makefile `setup-controller`), and the Renovate default preset routes `doku-*` to the
Forgejo index and disables any pypi.org lookup of them. The doku-netbox and doku-plane READMEs say the same. The
doku-secrets README instead shows `--index-url <forgejo> --extra-index-url https://pypi.org/simple`, "after the Forgejo
one" (README:28-32): pip has no index priority, so a public `doku-secrets` of a higher or equal version can win.
Whether the names are claimed on pypi.org was not verified (no network).

## 2. Release quality

| Repository, tag | Release object | Body, first line | What it holds | Missing for a meaningful note (source) |
|---|---|---|---|---|
| doku-ansible-collection v0.1.0 | yes, asset `doku-infra-0.1.0.tar.gz` (12 497 B, 127 downloads) | `### Added` | the CHANGELOG section (24 lines): roles, argument specs, tests, CI, release workflow; a Fixed section about artifact actions | one-line summary, `requires_ansible` and dependency ranges, install by URL with sha256, the checksum, PRs #1–#3 (19 commits up to the tag) |
| doku-tofu-modules v1.0.0, v1.1.0, v1.2.0 | yes, no assets (none needed) | `### Added` (each) | CHANGELOG sections with compatibility notes ("plans no changes") | summary line, `source = …?ref=` snippet, the exact provider pin, PRs #1, #2, #3 (15, 3, 4 commits) |
| doku-secrets-sdk v0.1.0 | **none** | – | CHANGELOG `## [0.1.0]` is complete (Added, Changed, Removed); its link leads to a page that shows only the tag | a release with the section, wheel/sdist sha256, install line; 2 commits on main since (Renovate pin, preset bump), unreleased |
| doku-netbox-sdk v0.2.0, v0.2.1 | **none** | – | CHANGELOG sections (0.2.1 has Security); a `## [0.1.0]` section exists but no tag or package 0.1.0 | releases; sha256 from the registry; 31 and 13 commits |
| doku-plane-sdk v0.1.0, v0.3.0 | **none** | – | CHANGELOG sections; a `## [0.2.0]` section exists but no tag or package 0.2.0 (it shipped inside 0.3.0) | releases; 18 and 37 commits |
| renovate-config v1.0.0, v1.1.0 | **none** | – | no CHANGELOG at all | notes from PRs #1 and #3 (5 and 1 commits), the consumers' pin line |

No body consists only of "See CHANGELOG.md"; the bodies that exist are the changelog sections themselves, written for
the change, not commit dumps. Releases without assets where assets are expected: none. Tags without a release
object: seven (above). homelab-iac has no tags or releases. Three releases created by the job token show the author
`Ghost`; tofu v1.2.0 shows `doku-code`.

## 3. CI/CD baseline

**What the fields mean on Forgejo 17.0.1.** Each `actions_tasks` entry is one job. `run_started_at` equals
`created_at` in 761 of 764 homelab-iac tasks and in all 53 SDK tasks (the other 3 are one second earlier). It is the
creation of the run, not the moment a runner took the job. **Queue time cannot be obtained**; `updated_at −
run_started_at` is waiting plus execution plus finalisation. September–October Validate "durations" of 25–47 h are
waiting for an absent runner, not execution.

Per repository and job, all history (minutes; `*` = fewer than ten successes, so no p90):

| Repository | Workflow / job | Tasks | Success / failure / cancelled | Success rate | Median | p90 | Slowest |
|---|---|---|---|---|---|---|---|
| homelab-iac | validate.yml / validate | 298 | 180 / 69 / 49 | 72 % | see eras | | 2851 (#27, waiting) |
| homelab-iac | harness-docs-validate.yml / check | 272 | 243 / 16 / 13 | 94 % | 0.2 | 0.3 | 155.7 (#356) |
| homelab-iac | harness-wiki-publish.yml / publish | 187 | 163 / 14 / 10 | 92 % | 0.3 | 0.4 | 95.7 (#357) |
| homelab-iac | deploy.yml / deploy | 6 | 5 / 1 / 0 | 83 % | 0.0* | – | 0.2 |
| homelab-iac | publish-ci-base.yml / publish | 1 | 0 / 1 / 0 | 0 % | – | – | 0.1 (#54) |
| doku-ansible-collection | ci / check; release / verify, release | 7; 3, 1 | 7/0; 1/2, 1/0 | 100; 33, 100 % | 1.2*; 1.0*, 0.1* | – | 1.6 |
| doku-netbox-sdk | ci / test; release / publish | 11; 2 | 11/0; 2/0 | 100 % | 1.1; 1.1* | 1.1 | 1.1 |
| doku-plane-sdk | ci / test; release / publish | 6; 2 | all success | 100 % | 0.5*; 0.6* | – | 0.8 |
| doku-secrets-sdk | ci / test; release / release | 7; 1 | all success | 100 % | 0.5*; 0.5* | – | 1.1 |
| doku-tofu-modules | ci / checks; release / checks, release | 7; 3, 3 | all success | 100 % | 0.2*; 0.2*, 0.0* | – | 0.2 |
| renovate-config | (no workflow) | 0 | – | – | – | – | – |

homelab-iac by era (minutes, waiting included):

| Workflow | Era (2026) | Tasks | Success rate | Success n / median / p90 / max | Failure n / median | Cancelled |
|---|---|---|---|---|---|---|
| validate | 09-20 … 11-12 | 41 | 75 % | 30 / 2113 / 2782 / 2851 | 10 / 1.5 | 1 |
| validate | 11-13 … 12-03 | 170 | 67 % | 95 / 1.9 / 7.7 / 14.2 | 46 / 2.2 | 29 |
| validate | 12-04 … 12-07 | 87 | 81 % | 55 / 3.0 / 4.6 / 29.0 | 13 / 2.8 | 19 |
| docs check | 11-13 … 12-03; 12-04 … | 180; 92 | 92; 97 % | 159 / 0.2 / 0.5 / 12.1; 84 / 0.3 / 0.3 / 0.4 | 13; 3 | 8; 5 |
| wiki publish | 11-13 … 12-03; 12-04 … | 111; 76 | 90; 96 % | 96 / 0.3 / 0.3 / 12.2; 67 / 0.3 / 0.4 / 0.5 | 11; 3 | 4; 6 |

- Every push to main starts up to three jobs at once (validate, docs check, wiki publish when docs change): 314 of
  763 homelab-iac tasks started before the previous one ended. Median wall clock of a pushed commit with two or more
  jobs: 2.5 min.
- Of 49 cancelled validate tasks, 11 were followed by a newer validate created before they ended (superseded: Forgejo
  cancels the older push run); 38 are not explained by the data.
- Cold or warm cache cannot be told: no workflow uses a cache, so every run downloads its tools and Python packages
  (always cold); whether the job image was already on the runner is not recorded.
- The step breakdown of one green Validate in the
  [CI/CD baseline of 2026-12-04](/docs/investigations/ci-cd-baseline-and-runner-topology-2026-12-04): about 39 s of setup in 177 s.

**Merge gate** (`runtime/merge-gate-runs.txt`: file birth to last write, so both units and any second attempt):

| Runs | n | Minutes | Median | Sum |
|---|---|---|---|---|
| pushed main | 8 | 29, 39, 43, 44, 44, 45, 54, 80 | 44 | 378 |
| failed or stopped | 16 | 0, 0, 0, 1, 1, 2, 6, 10, 12, 13, 16, 26, 29, 37, 44, 44 | 11 | 241 |

For `3d1e123`, the last commit of the pack the gate passed (39 min), Forgejo's Validate took 6.0 min including
waiting; since 12-04 Validate's median is 3.0 min. One integration runs the steps up to four times
(`lead-integrate.sh:844-868`: main's gate, the candidate's gate when the gate changes, both again after a maps patch).

**Section 29 measurements.** Obtainable from history: repository, workflow, job, event, source revision, status, run
creation and last update, per-job end-to-end time including waiting, merge-gate wall clock per run. **Not obtainable**,
to record from now on (TASK-081): queue time (job pickup), job execution time without waiting, runner and slot that
ran the job, runtime image digest actually used, per-step times (checkout, image pull, dependency installation, tests,
documentation validation, secret scan, package build, artifact transfer, publication), cache hit or miss,
CPU/memory/storage pressure, the gate's per-step times (it already prints `ok N/M label (Ns)` into its log: keep and
aggregate them) and the lead's waiting time for the gate.

## 4. Workflow structure

| Workflow | Observation (evidence) | Cost | Smallest change keeping checks and boundaries |
|---|---|---|---|
| homelab-iac validate.yml | downloads gitleaks (also in the image), Compose, Terraform, standalone Python, OpenTofu and kubectl every run (`:21-34,55-96,155-167,309-319`); rebuilds the venv with ansible from PyPI and reinstalls collections (`:98-113`) | ~39 s of a 3 min run (measured once, 2026-12-04); ~300 MB of downloads per run (estimate) | put the pinned tools and python3 into a versioned runner image (directive 37); until then `actions/cache` (the pool's cache server is on by default, `configure-ci-runner.yml:176-189`) for pip |
| validate.yml with its Make targets | about 28 `terraform`/`tofu init` per run (11 legacy roots `:122-138`, 16 in Makefile targets) without `TF_PLUGIN_CACHE_DIR` | provider downloads repeated per root (not measured) | one `TF_PLUGIN_CACHE_DIR` for the job; `-lockfile=readonly` keeps the hash check |
| validate.yml | about 60 steps in one serial job | ~130 s of tests in sequence (2026-12-04) | TASK-080: independent groups as parallel jobs; the gate's parser has to follow |
| docs check and wiki publish | both run `harness check` on the same commit; wiki publish adds `docs-maps --check`; the gate runs both workflows' steps too | 0.2–0.3 min each | drop the duplicate check from wiki publish or make it depend on the check |
| merge gate and Validate | the same commit is validated by the gate (44 min) and again by Validate after the push (3–6 min) | the gate is the cost | keep both (the gate decides, CI publishes evidence); bind TASK-080's evidence reuse to sha, workflow blob and tool pins; first find why the gate is about 10× slower |
| SDK ci.yml (all five) | `pull_request` and `push: main` validate the same sha (15 of 16 pushed shas were PR-validated first); a tag reruns lint and tests in release.yml | 0.5–1.2 min each | acceptable; optionally skip `push: main` when the merged sha equals the PR head |
| SDK ci and release | `apt-get update` and python3 installation in every job (the image has none); `pip install -e '.[test]'` from PyPI without cache or hashes | most of a 0.5–1.1 min job (not measured) | python3 in the image; hash-locked test requirements as in the collection |
| SDK release.yml (three Python SDKs) | one job: gate, unhashed installation, tests, build, then the upload with the publish token (`doku-netbox-sdk release.yml:50-57,86-90`) | security, not time | split as doku-ansible-collection does: verify job, then a publish job with only hash-pinned twine and the artifact, on a trusted label |
| publish-ci-base.yml | pushes the fixed tag `1.0.0` (`:7,67`); its one run failed | – | publish a new version tag per change and refer to it by digest in the labels |

**Gate versus Forgejo CI for the same commit.** The gate skips the setup steps and uses tools verified against the
CI pins (`merge-gate.sh:79-92`), skips the Plane contract test for lack of loopback (`merge-gate-steps.py:100`), runs
in a transient unit on the workstation with `MemoryMax=8G` and the site's address ranges denied
(`lead-integrate.sh:114,705-718`), regenerates the docs maps and scans the candidate's history with main's ignore list.
CI runs everything in one pool runner slot (2 GiB, 2 CPU per container). Forgejo 17 with runner 13.0.0 supports
`actions/cache` (built-in cache server, see the runner reference in `docs/reference/external/`) and cancels superseded
push runs (observed). `concurrency:` groups and reusable workflows were not verified for these versions: check them
before TASK-080 relies on them.

**Runner capacity (assessment only).** The pool runner `ci-runner-02` holds the homelab-iac, doku-automation and
doku-platform registrations; its slots follow from vCPU and memory (`configure-ci-runner.yml:104-112`). Peak demand
seen: 183 tasks on 2026-12-04 (189 job-minutes including waiting). Utilisation cannot be derived from history.

## 5. Supply chain and hygiene

| Item | homelab-iac | Python SDKs | collection | tofu modules | renovate-config |
|---|---|---|---|---|---|
| Actions | `checkout@v6.0.0` by tag | `checkout` by SHA (v4.3.1 or v4.4.0) | checkout v7.0.1 and the Forgejo artifact forks, by SHA | checkout v4.4.0 by SHA | none |
| Images | job image `ci-base:1.0.0` by tag; publication base by digest | same job image | same | same | – |
| Tools | six binaries by version and sha256, not annotated for Renovate | twine hash-pinned (`.forgejo/requirements/*.txt`) | uv, ansible-core, ansible-lint hash-locked | OpenTofu by version and sha256, Renovate-annotated | Renovate through npx, annotated |
| Python dependencies | `requirements-controller.txt` unhashed (ansible, infisicalsdk, paramiko, pytz); doku-* hash-pinned | test extras unhashed, partly unpinned | hash-locked | – | – |
| Renovate | covered | `pyproject.toml` only: the dashboards list no workflow or twine dependency and warn "GitHub token is required" | **not in `config.js` repositories** | **not in `config.js` repositories** | covered |

- Preset pins differ: the collection `#v1.0.0`, tofu modules and renovate-config unpinned, the others `#v1.1.0`.
- Abandoned integration: `infisicalsdk` and `infisical.vault` (Renovate disables their updates; ADR-004 replaced
  Infisical) are still installed in every Validate and gate run, and the image carries the Infisical CLI from a
  `curl | bash` setup script; four playbooks and one role still call `infisical.vault`.
- Generated files committed: `docs/knowledge-map.json` (508 KB), docs maps and indexes, by design and checked
  (`docs-maps --check`, `harness check`). No build output, caches or state files in any repository.
- Branches: `task/task-083-agent-wait` in doku-tofu-modules, merged as PR #3, not deleted. homelab-iac's `wiki`
  branch is the generated Wiki.js tree (intended).
- Worker clones: about 40 under `/srv/agent-work` from the 2026-12-04/05 tasks; three hold uncommitted changes
  (`task-057-tofu`, `task-068-garage`, `task-083-agent-wait`) and must not be removed unreviewed.

## Findings

| Id | Severity | Class | Finding | Evidence | Remediation |
|---|---|---|---|---|---|
| A2-01 | high | verified | The Python SDKs publish with `PACKAGE_PUBLISH_*` from a job on the `doku-ci` label of the pool runner, whose registration fork pull requests reach; the same job first installs unhashed tools from PyPI. The playbook states that no runner of the group holds a publication credential. | homelab-iac@3d1e123 `ansible/playbooks/configure-ci-runner.yml:27,77-84`; doku-netbox-sdk@9f332b1 `.forgejo/workflows/release.yml:15,50-57,86-90` (plane identical; doku-secrets-sdk@a1c70bc `release.yml:62-66,90-97`) | separate publish job (hash-pinned twine and the verified artifact, as the collection does) on a trusted label that fork pull requests cannot reach |
| A2-02 | high | verified | Merge gate median 44 min (n=8, 29–80) against Validate's 3.0 min median for the same suite; 241 of 619 gate minutes in runs that did not push; up to four step runs per integration. | `runtime/merge-gate-runs.txt`; actions_tasks validate #806 (6.0 min, `3d1e123`); homelab-iac@55ed1df `scripts/lead-integrate.sh:844-868` | keep and aggregate the gate's per-step times; find the cause of the 10× before TASK-080 |
| A2-03 | high | verified | `ci-base:1.0.0` was built by hand on 2026-09-20 from an unpinned `node:22-bookworm` (revision `e1d337b`); its workflow never succeeded, the Dockerfile no longer matches it, every label uses the mutable tag, and a republish would overwrite `1.0.0`. | registry manifest `sha256:955bc9c5…`, config created 2026-09-20; actions_tasks #54; homelab-iac@3d1e123 `.forgejo/workflows/publish-ci-base.yml:7,67`, `configure-ci-runner.yml:50-100` | publish a new version through the workflow, reference it by digest, never reuse a tag |
| A2-04 | medium | verified | Renovate skips doku-ansible-collection and doku-tofu-modules entirely, and in the Python SDKs sees only `pyproject.toml` (no actions, no twine locks). | homelab-iac@3d1e123 `services/renovate/config.js:15-21`; Renovate dashboard issues (pack `*_issues_*.json`) | add both repositories; a `pip_requirements` pattern for `.forgejo/requirements/*.txt`; a read-only GitHub token or Forgejo-hosted action URLs |
| A2-05 | medium | verified | The doku-secrets README tells consumers to add `--extra-index-url https://pypi.org/simple`, which reopens dependency confusion. | doku-secrets-sdk@a1c70bc `README.md:28-32` | show `--index-url`, `--require-hashes`, `--no-deps` as homelab-iac uses them |
| A2-06 | medium | verified | Seven tags have no release object (secrets v0.1.0, netbox v0.2.0/v0.2.1, plane v0.1.0/v0.3.0, renovate-config v1.0.0/v1.1.0); the changelogs list netbox 0.1.0 and plane 0.2.0, never tagged or published. | pack `*_releases_limit_50.json`, `*_tags_limit_50.json`; doku-netbox-sdk@9f332b1 `CHANGELOG.md:108`; doku-plane-sdk@0ce9d76 `CHANGELOG.md:154` | create the releases from the existing sections plus registry sha256; mark untagged versions as such |
| A2-07 | medium | verified | Python package metadata lacks Project-URLs, Python-version classifiers and `py.typed`; packages are not linked to their repositories; the backend is floor-pinned in doku-secrets and build and test tools are unhashed, so the workflow's build is not reproducible. | wheel METADATA (section 1); doku-secrets-sdk@a1c70bc `pyproject.toml:2`; packages API `repository: null` | `[project.urls]`, classifiers, `py.typed`; hash-locked build requirements; link the packages |
| A2-08 | medium | verified | Queue time and execution time cannot be separated: `run_started_at` equals `created_at`; historic durations include waiting (up to 47 h). | pack `*_actions_tasks*.json` (761/764 and 53/53 equal) | TASK-081: record job pickup and step times prospectively |
| A2-09 | medium | verified | Validate reinstalls six tools, a venv and collections per run and runs about 28 provider inits without a plugin cache; no workflow uses the available cache server; gitleaks is downloaded although the image has it. | homelab-iac@3d1e123 `.forgejo/workflows/validate.yml:21-113,122-138,155-167,309-319` | tools and python3 in the image; `TF_PLUGIN_CACHE_DIR`; pip cache |
| A2-10 | medium | verified | homelab-iac's workflow tool pins (gitleaks, Compose, Terraform, OpenTofu, kubectl, Python) and the Dockerfile's gitleaks are not tracked by Renovate; checkout is pinned by tag there; the image downloads gitleaks and the Infisical installer without a checksum. | homelab-iac@3d1e123 `.forgejo/workflows/validate.yml:16,23-24,57-58,71,157-158,311`; `services/ci-images/base/Dockerfile:10-16` | `# renovate:` annotations and a regex manager; checkout by SHA; checksums in the Dockerfile |
| A2-11 | medium | verified | `requirements-controller.txt` is unhashed and unlocked (transitive versions float) though every Validate and gate run installs it. | homelab-iac@3d1e123 `requirements-controller.txt:1-4`, `Makefile:91-96` | a hash-locked file generated from it |
| A2-12 | low | verified | Validate success rate 67 % (11-13 … 12-03) and 81 % since; 38 of 49 cancellations are not supersessions. | pack `*_actions_tasks*.json` | classify failures and cancellations once TASK-081 records reasons |
| A2-13 | low | verified | The same commit is validated several times: SDK pull request, push and tag; docs check and wiki publish both run `harness check`; gate, then Validate. | pack `*_actions_tasks*.json`; homelab-iac@3d1e123 `.forgejo/workflows/harness-wiki-publish.yml:58-62` | drop the duplicate harness check; leave the cheap SDK duplicates |
| A2-14 | low | verified | SDK CI tests only Debian's Python 3.11, while consumers run 3.13 (workstation) and 3.14 (CI controller). | doku-netbox-sdk@9f332b1 `.forgejo/workflows/ci.yml:15-19`; `runtime/python-and-collections.txt`; homelab-iac@3d1e123 `validate.yml:84` | add the consumers' Python versions to the SDK CI |
| A2-15 | low | verified | Release pages carry the changelog section but no summary, compatibility, install or pin line, checksum or PR references; the collection's sha256 is computed but not published on the page. | release bodies (section 2); doku-ansible-collection@3fc7734 `.forgejo/workflows/release.yml:58-65` | assemble notes with these sections from the changelog and registry data |
| A2-16 | low | recommendation | Modules are consumed by movable git tags and pin the provider exactly, so consumers cannot move `bpg/proxmox` without a module release (2.0.0 is planned). | homelab-iac@3d1e123 `terraform/stacks/disposable-vm/main.tf:20`; doku-tofu-modules@15582e4 `CHANGELOG.md:7-14` | `?ref=<commit>` with the tag in a comment; deliver 2.0.0 |
| A2-17 | low | verified | Hygiene: a merged branch left in doku-tofu-modules; about 40 stale worker clones (3 with uncommitted work); the Infisical SDK, collection and CLI still installed; renovate-config has no CI and no CHANGELOG; preset pins inconsistent. | pack `*_branches_limit_50.json`; `/srv/agent-work`; homelab-iac@3d1e123 `requirements-controller.txt:2`, `collections/requirements.yml:11` | delete the branch; review and retire the clones; finish the Infisical retirement or record why it stays |
| A2-18 | low | verified | Cosmetic: SDK workflow comments say `doku-ci` runs `node:22-bookworm` (it runs `ci-base:1.0.0`); the collection's CHANGELOG 0.1.0 has no date; `galaxy.yml` has no `documentation`; doku-netbox needs PyPI for PyYAML (documented). | doku-netbox-sdk@9f332b1 `.forgejo/workflows/ci.yml:10`; doku-ansible-collection@3fc7734 `CHANGELOG.md:9`, `galaxy.yml` | correct with the next change to each file |

## For the lead to verify live

1. Merge gate: from `.local/merge-gate/<sha>.log` of the last eight pushed integrations, which steps account for the
   44 min, and how many step runs (main gate, candidate gate, second attempt) did each integration make?
2. Are `PACKAGE_PUBLISH_USER` and `PACKAGE_PUBLISH_TOKEN` organisation secrets of doku-automation (then any workflow on
   any branch of any repository there can read them), and does Forgejo pass them to same-repository `pull_request` runs?
3. What caused the 38 validate cancellations that were not supersessions (runner restarts during the pool move, manual)?
4. Which image digest does `ci-runner-02` actually run for `ci-base:1.0.0`: `sha256:955bc9c5…`?
5. Do `doku-secrets`, `doku-netbox` and `doku-plane` exist on pypi.org (claim or reserve the names)?
6. Does Forgejo 17.0.1 with runner 13.0.0 honour `concurrency:` and local reusable workflows?
7. Is the pool runner's cache server actually running (`cache.enabled` unset means the default), and on which storage?

## What works and should be kept

- Hash-pinned consumption of doku-* (`--index-url` only, `--require-hashes`, `--no-deps`) and the Renovate guard
  against pypi.org lookups of `doku-*`.
- The collection's release design: a read-only verify job whose checksum is handed to a write-token job that runs only
  the standard library; the asset digest and FILES.json pinned by the consumer.
- Release gates in every package repository: SemVer tag, commit on main, version equality, changelog section required.
- Wheels and sdists equal to their tags; deterministic Python archive timestamps.
- Tools in workflows downloaded by exact version and verified against committed sha256 values.
- The merge gate's design: trusted checks before candidate code, a plan from main's parser, tools verified against the
  CI pins, per-step timing already printed.
- Forgejo's cancellation of superseded push runs, and docs and wiki jobs that finish in under half a minute.
