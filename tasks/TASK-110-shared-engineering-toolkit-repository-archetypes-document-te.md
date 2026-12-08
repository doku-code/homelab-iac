---
id: TASK-110
title: "Shared engineering toolkit: repository archetypes, document templates, release notes and pull request conventions, versioned and adopted"
summary: "The smallest versioned toolkit that initializes and checks repositories, renders templates and assembles release notes, adopted by homelab-iac and the SDK repositories"
type: task
status: in-progress
priority: high
milestone: M027
created: 2026-12-07
updated: 2026-12-08
tags:
- toolkit
- conventions
- release
depends_on:
- TASK-107
- TASK-108
related: []
related_decisions: []
related_implementations: []
related_tests: []
tests_justification: ""
verification_commands: []
evidence:
- '2026-12-07 state as found: nothing existed; sdk_release_check.py lives in four copies with three contents (homelab-iac and the three Python SDK repositories); the three Python SDKs have five tags and no release page; no repository has a SECURITY.md or a pull request template. Started: repository doku-engineering seeded locally (not on Forgejo yet), worker clone and brief for the first increment (decision record, release-notes, the one release-check, repo-check with a drift baseline, templates). Topics set on the seven repositories and the missing description of homelab-iac through Forgejo''s API'
- '2026-12-07 toolkit increment 1 (doku-engineering 0.1.0: release-notes, release-check, repo-check, copier template): independent review in three rounds, verdict release. Round 1 two majors (entry_points.txt read differently by the check and by pip; untested refusal branches, parity skipped by default) and eight smaller; round 2 one major (line breaks other than newline) and six smaller; round 3 three nits. Lead''s runs on the final head: ruff clean, 206 tests pass, repo-check of itself OK with one waiver (the README install block until the first upload). Repository doku-platform/doku-engineering created on Forgejo (public, description, topics, no wiki) and the reviewed history pushed as main. First CI run waited for a runner: the workflows named doku-ci, the organization''s runner serves doku-platform-ci; corrected (115393b), CI running. Not yet: tag v0.1.0, publication (same missing write:package token as doku-netbox 0.3.0), adoption in homelab-iac and the SDK repositories'
- '2026-12-07 16:36-16:41Z: CI on doku-platform/doku-engineering passed on 115393b (test and readme-install, the runner''s Python 3.11); annotated tag v0.1.0 on it; main protected against direct pushes; release workflow run 3 succeeded (verify and self-check). Hand check on the workstation with homelab-iac''s current uploader in plan mode (owner and repository table pointed at the toolkit in a scratch wrapper, no upload): both files equal to the tagged source (wheel sha256 ba4d8590…dd51, sdist 81fc4a18…d845; full values in the lead''s log). NOT PUBLISHED (same missing write:package token), and the uploader does not know the toolkit yet (repository owner and registry owner differ: a homelab-iac change, open). First real use, from the reviewed checkout and not from an installed release: the release pages of the five existing Python SDK tags (doku-secrets v0.1.0, doku-netbox v0.2.0 and v0.2.1, doku-plane v0.1.0 and v0.3.0, none had a release page) generated with ''doku-eng release-notes --final'' from the changelog at each tag and the registry''s own sha256, created through Forgejo''s API, each read back equal, no assets, every tag object unchanged; a page renders anonymously. No consumer repository has adopted the toolkit as a dependency yet'
- '2026-12-07 17:10-17:35Z: homelab-iac''s adoption, first step: the uploader''s repository table (owner, distribution, registry per repository; doku-engineering read from doku-platform, uploaded to doku-automation''s registry) reviewed independently (publication path, high effort): ''merge'', no check weaker, one test assertion tightened by the lead; in this candidate. The second step (the uploader using the toolkit''s check instead of its copy) is NOT merged: three major findings (the toolkit imported before its files were verified, the token-holding process moved into the unlocked .venv with toolkit code in-process, a guide passage that amounted to a hand upload). Lead''s decisions for the rework: the check runs as a child process with an empty environment, from the wheel whose sha256 is pinned in Git and verified on every run; nothing installed into .venv; never a hand upload. Delegated (brief .local/reviews/110-adoption-fixes-brief.md)'
- '2026-12-07 18:00Z: the reworked second step reviewed (round 2): design sound (the hash checked is the one pinned in Git over the bytes that run; the child''s verdict is bound to the uploaded files; the token-holding process runs homelab-iac code only), ONE BLOCKER confirmed by the lead by running it (tests/doku-packages.py fails on the branch although reported as passing), four minors taken; fixes briefed. The reviewer found doku-platform/doku-engineering without a protected tag pattern: created by the lead as on the three SDK repositories (v*, creation by the lead''s account only), read back'
- '2026-12-07 (homelab-iac''s adoption of doku-engineering, review round 3): no blocker and no major on e9dc7a17; it lands after doku-engineering 0.1.0 is published and the registry''s hashes equal the pin (blocked on the operator''s write:package token in Phase /forgejo-packages). The toolkit''s repository has the protected tag pattern v* (creation by the lead''s account only), read back.'
- '2026-12-07 20:10Z (release presentation, renovate-config): the repository had the tags v1.0.0 and v1.1.0 and no release page. Both pages were written by the lead from the annotated tags, the commits between them and the README at each tag (what the release contains, the known limitation of v1.0.0''s Python library rule and its fix in v1.1.0, the upgrade line, links) and created through Forgejo''s API; read back: two releases (1,998 and 1,644 characters), the tags still at 0fc8fce and ced0678. The repository has no changelog file and no CI: open. Read from Forgejo the same hour: all eight engineering repositories have a description and topics; the SDK, module and collection tags have release pages; open: doku-netbox v0.3.0 and doku-engineering v0.1.0 (their pages carry artifact hashes and wait for publication).'
program:
  repo: homelab-iac
  stage: publication
  agent: "worker sessions task-110-toolkit and task-113-publish-trust (claude-opus-5-5, medium), idle; reviewer review-110-adoption (opus, high), retired"
  workspace: /srv/agent-work/task-110-toolkit
  branch: task/task-110-homelab-adoption-r2
  pr: ''
  ci: none
  artifacts: []
  blockers:
  - 'operator: the write:package token in Phase /forgejo-packages'
  authorization: "granted 2026-12-07: the operator's directive 'Post-Migration Engineering Assurance, Shared Engineering Standards and Performance Optimization' and ADR-021 (routine engineering; read-only audit first; no destructive cleanup, no change to the operator's own agent harness upstream, approval boundaries unchanged)"
  workstream: Engineering Platform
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

# Shared engineering toolkit: repository archetypes, document templates, release notes and pull request conventions, versioned and adopted

## Goal

Repository initialization, convention checks, document templates and release-note assembly are deterministic operations of one small versioned toolkit, used by the repositories, instead of work each agent redoes.

## Context

Relevant documents, prior decisions and existing implementations to reuse:

- decide from the audit whether this is a new repository (working name doku-engineering-toolkit) or an extension of an existing tooling repository; reuse the harness's templates and checks, the existing repository initialization, and mature Markdown, link and changelog tools
- archetypes: Python SDK, Ansible collection, OpenTofu modules, OCI runtime images, infrastructure composition, engineering tooling, operational workflow package, sandbox consumer

## Acceptance criteria

- [ ] The decision (new or existing repository, which existing tools are reused) is recorded with its reasons.
- [ ] Archetypes and document templates exist; a repository records the template version applied; drift is detected, an update previewed and applied without overwriting human-written content.
- [ ] Release preparation assembles the release page from structured change entries: no release whose description only points at the changelog; existing poor descriptions are corrected from verified history without touching tags or artifacts.
- [ ] Pull request templates by size and risk.
- [ ] Published versions, pinned by consumers, proposed by Renovate; adopted by homelab-iac and at least one published SDK first, then the others, each by a reviewed change.
- [ ] The toolkit passes the same maturity lifecycle as any other package.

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
