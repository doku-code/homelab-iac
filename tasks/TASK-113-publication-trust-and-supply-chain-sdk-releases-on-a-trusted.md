---
id: TASK-113
title: "Publication trust and supply chain: SDK releases on a trusted runner, CI image rebuilt and pinned by digest, safe install instructions, wiki readers not administrators"
summary: "Audit 2026-12 security findings: publishing credentials leave the shared validation runner, the CI image is rebuilt by its workflow and pinned by digest, READMEs stop inviting dependency confusion"
type: task
status: in-progress
priority: critical
milestone: M027
created: 2026-12-07
updated: 2026-12-08
tags:
- security
- ci
- supply-chain
depends_on:
- TASK-107
related: []
related_decisions: []
related_implementations: []
related_tests: []
tests_justification: ""
verification_commands: []
evidence:
- '2026-12-07 delivered by a worker (claude-opus-5-5, medium), reviewed twice (opus, high): the first design (a release runner process holding the credential) was replaced on the reviewer''s finding by an upload from the workstation: make sdk-release-upload checks a tag''s release artifact against git archive of the tag and uploads with a hash-locked twine; no runner and no Actions secret holds a package credential; ci-base is published as a new version and used by digest; ADR-028 proposed. Round 2: eleven small items, all fixed. Merged to main in 4c7c79a6 (08:26Z).'
- '2026-12-07 live (lead, anonymous reads): the registry holds exactly the tagged versions (doku-secrets 0.1.0; doku-netbox 0.2.0, 0.2.1; doku-plane 0.1.0, 0.3.0), two files each, hashes of the three pinned versions equal requirements-doku.txt: nothing was published beyond the tags. The lock''s lazy-importer is a declared dependency of importlib-metadata 10.2.0 on pypi.org. The three SDK pull requests (netbox 6, plane 5, secrets 5) passed ci with the new install job and are merged; their release and install jobs run on doku-ci, the only label the organization''s runner serves today (the pool''s validation label of configure-ci-runner.yml is not live there).'
- 'Open, in this order: the operator revokes the token behind the PACKAGE_PUBLISH secrets; the lead deletes those two organization secrets and the two stale Infisical secrets of homelab-iac and reads the listings back; a new token with write:package only into /forgejo-packages (the operator''s word); main''s branch protection of the three SDK repositories read; the lock regenerated for the workstation''s Python and installed into a throwaway environment; the first release through the plan then the approved upload; ci-base 1.1.0 published and the runner labels moved to its digest.'
- '2026-12-07 first-setup reads and the lock: organization doku-automation still holds PACKAGE_PUBLISH_TOKEN and PACKAGE_PUBLISH_USER (the three SDK repositories hold none): their deletion follows the operator''s revocation of the token; tag protection v* on the three SDK repositories allows doku-code only, no team; branch protection main: push disabled, no required approval, no required status check; CI on the three SDK main branches after the merged pull requests: test and readme-install success. requirements-sdk-upload.txt compiled again for the workstation''s Python 3.13 (27 packages), installed with --require-hashes into a throwaway environment: twine 7.0.0 runs, TLS to Forgejo answers 200.'
- '2026-12-07: records pass (TASK-114): stage planned → publication: the upload path is merged (make sdk-release-upload on main) and reviewed; what remains is the operator''s revocation of the token, then the releases through the new path (Open line)'
program:
  repo: homelab-iac
  stage: publication
  agent: none
  workspace: ''
  branch: ''
  pr: ''
  ci: none
  artifacts: []
  blockers:
  - 'operator: revocation of the token behind PACKAGE_PUBLISH_TOKEN and PACKAGE_PUBLISH_USER'
  authorization: "granted 2026-12-07: the operator's directive 'Post-Migration Engineering Assurance, Shared Engineering Standards and Performance Optimization' and ADR-021 (routine engineering; no destructive cleanup; approval boundaries unchanged)"
  workstream: Security and Recovery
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

# Publication trust and supply chain: SDK releases on a trusted runner, CI image rebuilt and pinned by digest, safe install instructions, wiki readers not administrators

## Goal

Close the trust gaps the audit of 2026-12-07 verified, in the order of their risk. None is being exploited: Forgejo self-registration is disabled and the repositories have no forks (checked 2026-12-07).

## Context

Relevant documents, prior decisions and existing implementations to reuse:

- [audit part 2](../docs/investigations/engineering-audit-2026-12-part-2-packaging-releases-ci-cd-pe.md) A2-01, A2-03, A2-05, A2-10, A2-11; [part 3](../docs/investigations/engineering-audit-2026-12-part-3-repository-presentation-doc.md) A3-05; [part 1](../docs/investigations/engineering-audit-2026-12-part-1-repository-architecture-sdk.md) A1-06
- ADR-008, ADR-014, ADR-025: validation runners hold no publication credential; the runner playbook says so and the three Python SDK release workflows contradict it

## Acceptance criteria

- [ ] The three Python SDKs publish from a job that fork pull requests cannot reach (a trusted label), which receives the already built and checked artifact and installs only hash-pinned upload tooling; the validation label never sees `PACKAGE_PUBLISH_*`. Shown by a release of each SDK through the new path.
- [ ] `ci-base` is published by its workflow under a new version from a base pinned by digest, every runner label references it by digest, the old tag is never reused; gitleaks and other downloads in the image are checksum-verified.
- [ ] No README tells a consumer to add pypi.org as an extra index for the doku packages; the install instructions are the hash-pinned form homelab-iac uses, and they are run in CI against the registry. The operator decides whether to reserve the three names on pypi.org.
- [ ] Wiki.js enrols single sign-on users in a read-only group; administration stays with the local administrator.
- [ ] `requirements-controller.txt` is hash-locked; workflow tool pins and published module references are tracked by Renovate or pinned by commit.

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
