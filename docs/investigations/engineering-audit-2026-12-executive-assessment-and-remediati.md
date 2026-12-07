---
id: INV-engineering-audit-2026-12-executive-assessment-and-remediati
title: "Engineering audit 2026-12: executive assessment and remediation backlog"
summary: What the four audit parts of 2026-12-07 establish, what the lead verified live, and the remediation order with its tasks
type: investigation
status: current
created: 2026-12-07
updated: 2026-12-07
tags: [investigation, audit, sdk, ci, documentation]
related_tasks: [TASK-107, TASK-108, TASK-109, TASK-110, TASK-111, TASK-112, TASK-113, TASK-114]
related: []
---

<!--
Investigation result. Separate what was verified from what was inferred.
Never store sensitive output here; put raw artifacts in .local/ and reference them by name.
-->

# Engineering audit 2026-12: executive assessment and remediation backlog

Point-in-time baseline of 2026-12-07 for TASK-107 (milestone M027, the operator's directive on engineering assurance).
The evidence is in the four parts; this page is the lead's reading of them and the order of the work that follows.

| Part | Subject | Findings (high / medium / low) |
|---|---|---|
| [1](engineering-audit-2026-12-part-1-repository-architecture-sdk.md) | repositories, SDK adoption, duplicate implementations | 2 / 6 / 6 |
| [2](engineering-audit-2026-12-part-2-packaging-releases-ci-cd-pe.md) | packaging, releases, CI/CD performance, supply chain | 3 / 8 / 7 |
| [3](engineering-audit-2026-12-part-3-repository-presentation-doc.md) | README, documentation publication, shared conventions | 4 / 10 / 5 |
| [4](engineering-audit-2026-12-part-4-operational-workflows-proje.md) | operational workflows, project management, obsolete integrations | 4 / 7 / 3 |

65 findings, none critical, 13 high. Each part holds its tables (inventory, adoption matrix, duplicates, package and
release quality, CI baseline, convention matrix, workflow coverage, obsolete integrations).

## Question

Is what the program built (five libraries, a preset repository, a CI image, the tooling in homelab-iac) coherent,
adopted by its intended consumers, proven in operation, readable and efficient?

## Method

Four independent read-only auditors (Opus, medium effort, the unprivileged worker account, no credential) worked from
an evidence pack the lead built from public reads: every repository at a recorded commit, Forgejo's answers for
releases, tags, pull requests, packages and 764 workflow runs, the workstation's installed packages and timers, the
merge-gate runs. Repositories and commits: section 2 of each part. The lead then checked the significant findings
against the running platform (below). Nothing was changed by the audit; what the lead fixed afterwards is named as such.

## Findings

Verified by an auditor from the evidence and, where marked **live**, by the lead on 2026-12-07.

**The libraries are real and used, with two exceptions.**
- Every published package installs from the registry alone with homelab-iac's hash pins and runs (A1, A2 section 1).
  `doku-secrets` 0.1.0, `doku-netbox` 0.2.1 and the collection `doku.infra` 0.1.0 are invoked by production paths
  (every Make target that reads a secret, the 15-minute NetBox synchronization, twelve playbooks).
- The published `headless-vm` module has no applied consumer; the live roots use a local copy that lacks two
  releases of inputs (A1-03). `doku-plane` is adopted, but its subject is being replaced and nothing marks it (A1-02).
- Generic mechanism is repeated inside homelab-iac: six Proxmox API clients, five copies of the metrics push, a
  NetBox allocation in Windmill that diverged from the library's (A1-04, A1-05). Fourteen roots carry the VM resource
  inline by design; adopting the module there is recommended only when a root is next changed.
- `doku-automation-runtime`, `doku-deployment-engine` and the sandbox consumer do not exist. They are not to be created
  to fill a list.

**Trust and supply chain (highest priority).**
- The three Python SDKs receive their publishing credential in a job on the shared validation runner, which also
  serves fork pull requests, after installing unhashed tools; the runner's playbook states the opposite (A2-01).
  **Live:** self-registration on Forgejo is disabled and the repositories have no forks, so nobody outside can open a
  pull request today: a boundary that is not held, not an incident.
- Every CI job runs in an image built by hand on 2026-09-20 from an unpinned base and referenced by a movable tag;
  its publishing workflow has never succeeded (A2-03).
- **Live:** the names `doku-secrets`, `doku-netbox` and `doku-plane` do not exist on pypi.org; one README tells
  consumers to add pypi.org as an extra index (A2-05). homelab-iac pins hashes and is not exposed.
- Everyone who signs in to Wiki.js through Authentik becomes a wiki administrator (A3-05).

**Recovery.** Backup and restore exist on paper: no guest backup job, no database backup on `main`, no restore ever
shown (A4-02). The work exists (TASK-070 reviewed and unmerged, TASK-066 waiting for its live steps).

**Records.** The program registry is wrong in five of seven rows, and the wiki export reads release tags from it, so
the portal shows old SDK versions and omits two SDKs (A1-01, A3-02). Twelve task records held their evidence one
character per list item, which the migration would have copied into OpenProject (A4-01: **repaired by the lead on
2026-12-07** with a check in `program-board`). No record is marked superseded; several completed records contradict
their evidence (A4-06, A4-07).

**Documentation.** Publication from Git to Wiki.js works (**live:** Wiki.js 3.5.0, 262 pages equal to the export of
`main`, Git storage healthy, pulled every 5 minutes). Beside it a second exporter publishes the same documents to the
public Forgejo wiki with other exclusion rules, in the same job and ahead of the Wiki.js step (A3-03, A3-04). The
portal carries the raw task registry and generated bulk (A3-06). No repository has an external wiki link, a pull
request template, a CONTRIBUTING or a SECURITY file; the README of homelab-iac is stale; one SDK README installs a
version that was never published (A3-01, A3-07, A3-08, A3-11). Seven tags have no release page (A2-06).

**CI/CD.** Forgejo's history cannot separate queue time from run time: a job's start time is the run's creation
time (A2-08); queue time has to be recorded from now on. Validate succeeds in 67 to 81 % of runs and reinstalls its
tools at every run (A2-09, A2-12). **Live:** one integration runs the merge gate's steps once, serially: 34 to 39
minutes (59 steps); the gate's own self-test takes 10 of them, the runner roots 3.5, the resolver test 3, the Plane
orchestration test 3; Forgejo's Validate runs the same list in 3 to 6 minutes on the runner (A2-02).

**Operation.** Of fourteen workflows, three are usable end to end by someone who did not build them (NetBox
synchronization, credential lookup, Kubernetes changes through Argo CD); the others need the lead (A4 section 3). The
disposable VM is unproven on current code (A4-04). No Windmill form performs an operation (A4-10). The NetBox
synchronization failed for two days unnoticed (A4-05: fixed, with a staleness alert). Scheduling through the project
tool does not exist yet, and the Plane path that preceded it never carried a message (A4-03).

**Not measured.** No benchmark of the libraries themselves exists (directive section 34); the audit found nothing to
baseline. It is part of TASK-112.

## Inferences

Recommendations, not findings:
- A small `doku-engineering-toolkit` in `doku-platform` (a template for the Python SDKs, one release-notes step, pull
  request templates) would have three to six consumers on its first day; the Wiki.js export works and stays in
  homelab-iac (A3-13). Decision in TASK-110.
- The merge gate's time is mostly serial execution on the workstation; running independent steps in parallel and not
  re-testing the gate when its files did not change would remove most of it without dropping a check (TASK-112).
- OpenProject scheduling should be built on what is used today (brief, report, fetch), not on a port of the unused
  Plane relay (A4-03, TASK-096).

## Open questions

For the operator: a licence for homelab-iac (A1-14, A3-08); whether to reserve the three package names on pypi.org
(A2-05); the public destination of a public repository's Wiki tab while Wiki.js is reachable from the LAN only (A3-17).

Still to read live by the lead: Windmill's deployed scripts and schedules (A1-Q6, A4-L5); tag protection on the SDK
repositories (A3-Q9); whether Forgejo passes organization secrets to same-repository pull requests (A2-Q2); the
external wiki's behaviour on a test repository (A3-Q8).

## Remediation backlog

In the directive's order. Each line is a task; the findings it closes are in its record.

| Order | Task | Closes |
|---|---|---|
| 1 Security, recovery | TASK-113 publication trust and supply chain | A2-01, A2-03, A2-05, A2-10, A2-11, A3-05, A1-06 |
| 1 | TASK-070 PostgreSQL backups (merge, then its live maintenance), TASK-066 Proxmox Backup Server live steps | A4-02 |
| 1 | TASK-103 log redaction, first delivery | directive of 2026-12-05 |
| 2 Adoption, duplicates | TASK-109 consumer adoption (module in deploy-runner with a no-change plan, Windmill allocation on the library, one Proxmox client and one metrics push, regression check) | A1-03, A1-04, A1-05, A1-07, A1-12, A1-13 |
| 2 | TASK-098 Plane retirement after the cutover (the migration's two renderer modules renamed first) | A1-02, A4-08, A4-11, A4-12 |
| 3 Missing capability | TASK-095 to TASK-097 OpenProject migration, native interface and scheduling; TASK-058 one measured live disposable VM run; TASK-084 first Windmill form | A4-03, A4-04, A4-09, A4-10 |
| 4 Onboarding | TASK-110 toolkit: README archetype, install commands run in CI, release pages, pull request templates | A3-01, A3-07, A3-08, A3-12, A3-16, A2-06, A2-07, A2-15 |
| 4 | TASK-114 records pass: registry, superseded work, statuses | A1-01, A1-08, A1-09, A3-02, A4-01, A4-06, A4-07, A4-14 |
| 5 CI | TASK-112 reporting, history, regression detection, gate and Validate structure | A2-02, A2-08, A2-09, A2-12, A2-13, A2-14 |
| 6 Conventions | TASK-108 quality contract and ownership decision | A3-14, A1-08 |
| 7 Documentation | TASK-111 one exporter, selection from the tags, external wiki links, portal content | A3-03, A3-04, A3-06, A3-09, A3-11, A3-15, A3-17 |
| 8 Cosmetic | with the template rollout | A1-14, A2-17, A2-18, A3-18, A3-19 |

Kept as it is, because it works: hash-pinned consumption of the Python packages and the collection, the Wiki.js
export, the equivalence tests that guard the adopted roles, the merge gate's trust boundary, the approval-gated Make
targets.
