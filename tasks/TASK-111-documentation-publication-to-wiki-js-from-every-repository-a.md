---
id: TASK-111
title: Documentation publication to Wiki.js from every repository and the Forgejo external wiki links
summary: "One-way publication of Git documentation into owned Wiki.js namespaces with provenance, dry run and freshness checks, navigation by topic, and each repository's Wiki tab pointing at its section"
type: task
status: in-progress
priority: high
milestone: M027
created: 2026-12-07
updated: 2026-12-08
tags:
- wikijs
- forgejo
- documentation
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
- '2026-12-07 delivered by the worker and reviewed twice (opus, high effort; findings .local/reviews/111-wiki-r2-findings.md): round 1 eleven items, all fixed; round 2 verdict merge, two minors and three nits, fixed (worker head a655fa4c). Offline: the 70 test scripts pass on the candidate that merges it. Not run live yet: windmill-push with the freshness check, wiki-status, the one-time plane-sync apply that restores the descriptions, the external-wiki plan and apply on the repositories (an administrator token of Forgejo is needed), the rollback on one repository. ADR-029 is proposed, the operator''s acceptance is open.'
- '2026-12-07 live after the merge (main 45aae7f7, CI success on its three checks including Wiki publication): windmill-push updated f/wiki/freshness (493e12cd31f0), reconcile schedule disabled and unchanged; the freshness run answers current true, 150 pages, exported 45aae7f7; the wiki''s pull of 15:00:17Z took in 100 pages and deleted 146 of the 147 the export removed. OPEN: the page ''tasks'' (the removed directory''s index, last written 09:55Z) was not deleted, so the wiki holds 151 pages against 150 exported (a second pull changes nothing; WikiPagesNotPulled will fire until it is removed): cause not established. Wiki tabs: plan showed seven changes (homelab-iac''s built-in wiki 249 pages, all generated; six empty), apply with the lead''s Forgejo token read back seven settings, second plan seven ''unchanged''; on Forgejo''s rendered page homelab-iac''s Wiki tab links to https://wiki.doku-lab.net and /wiki redirects there (303), doku-netbox-sdk shows no Wiki tab. As the signed-in administrator the portal home, docs/handoff, docs/guides/wiki, repositories/homelab-iac and repositories/doku-netbox-sdk answer with their titles; a removed task page answers the not-found shell. Page bodies are rendered in the browser and were not read. plane-sync plan: 121 operations, 0 drift, 0 conflict: 62 description updates as expected, plus the Git records created since the last apply (16 work items TASK-092..114, 8 modules, 3 labels, 12 relations, 18 module assignments, 2 state corrections); applied once (result in the next line)'
- '2026-12-07 15:16Z the leftover page ''tasks'' removed: the wiki''s tree held a page and a folder entry of that name; as administrator the page was read by its id (path ''tasks'', no children) and deleted through the wiki''s API; wiki-status then: 150 pages, the export of 45aae7f7 holds 150 (the same). Why the pull left it is not established; the guide''s section on removed pages has the case'
- '2026-12-07 plane-sync apply (15:13-15:40Z) ran into the second pve-core outage: Plane''s RabbitMQ and MinIO volumes are on k3s-server-02; 135 operations, 132 reported failed (HTTP 500 and rate limits), the plan afterwards still shows 39 operations. To run again (plan, apply, export, plan) once Plane is whole; the OpenProject migration''s plan waits on it'
- '2026-12-07 22:13Z-22:16Z and 22:49Z, read live (lead): wiki-status: 153 pages = the export of 74a3349f, then 154 = the export of 87503b05 after the Wiki publication job of that commit succeeded; Git storage enabled and healthy; the wiki''s own checker GET /_api/system/page-problems: 153 scanned, 0 problems; an anonymous request for a page: 404 (login required). NOT verified: the text of a rendered page against Git (Wiki.js 3.5 has no API to read a page; it needs a signed-in browser).'
- '2026-12-08 rendered-page check (worker, branch task/task-111-wiki-verify, not run live): `wiki-admin.py verify` / `make wiki-verify` compares every page of the branch wiki with the page the wiki stores (tree listing, page by path hash with source and stored render; read-only after the sign-in); Wiki.js 3.5.0 renders Markdown only in a browser, so the stored render is what is checked and an instance without the Puppeteer extension leaves imported pages unrendered. tests/wiki.py PASS (clean tree, every difference kind, missing, extra, manifest, only GET); the lead runs `scripts/secrets.py run /wiki -- make wiki-verify` and records its summary line here'
- '2026-12-08 after the first live wiki-verify (13 differences: 10 Mermaid fences left as code, 3 pages with two tables merged by the multimdTable setting), the worker made the export write the wiki''s forms (for_the_wiki: Mermaid inside ::block-diagram, a reference definition between adjacent tables, pipes in code cells as an HTML code element) and fixed the bare pipes of docs/guides/openproject.md at the source; the wiki''s markdown pipeline run in Node gives the live run''s 13 differences for the old export and 0 for the new one with the setting on or off; tests/wiki.py PASS. Not verified live: the lead reruns make wiki-verify after the next export and pull (expected: no difference)'
- '2026-12-08 00:10Z, read live (lead): make wiki-verify run from the branch: export of 815cf6bb, 154 pages, the wiki lists 154, every page has a stored render; 13 pages differ: 10 mermaid-not-drawn, 3 render (two adjacent tables merged). The export fix (bec268be) is NOT yet published; expected after the next export and pull: no difference once no wiki job runs. The check compares the stored render, not a browser view.'
- '2026-12-08 02:32Z (lead), LIVE: after the publication job of 196e734a (success), make wiki-verify: ''export of 196e734ac866: 154 pages, the wiki lists 154; stored source and stored render checked (not a browser view): no difference''; wiki-status the same count, Git storage healthy.'
- '2026-12-08 lead: wiki-verify after main 0a67f135 found a text loss: a brace expression outside code in the patching guide was published without it (the renderer reads braces as inline properties). Fixed in shared tooling, not on the page (task/wiki-brace-loss, three rounds, reviews .local/reviews/111-wiki-brace-loss-review.md, -r2.md, -r3.md): the export refuses a brace outside code in a page of this repository (file and line named), warns and publishes unchanged for a page of an SDK repository (the lead decision: a brace there must not stop this repository publication), and the verifier has a kind text-lost. Merged here: rounds 1 to 3 part 1 (9aad84ea), reviewed mergeable; the export of this tree writes 142 files, exit 0. Not in this merge: part 2 (bare square brackets are stored as spans without their brackets, 453 pairs in 26 files; escaping at export), back with the worker after the round-3 review found one major. Open, decided by the lead: no pre-merge check of SDK pages when a registry row changes (validation has no network); the publication warning lines and verify report it. Not yet verified live: wiki-verify without the patching-guide difference after this publication.'
- '2026-12-08 lead: a second text loss found by reading the stored render after main 04a01ffa was published: bare square brackets are stored as a span without the brackets (the marker verified: source on the Renovate report reference: 17 such spans, the bracketed text 0 times), and the verifier reported a correctly rendered table as pipe text. Fixed in shared tooling (task/wiki-brace-loss rounds 3 to 5, reviews .local/reviews/111-wiki-brace-loss-review-r3.md, -r4.md, -r5.md: round 3 found one major, a line that only looks like a reference definition kept a page of this tree unescaped; rounds 4 and 5 closed it and the latent minors; the lead added the last condition, a falling quote depth, with a test that fails without it): the step that prepares a page for the wiki writes a bare pair with backslash escapes, never inside links, references with a definition, footnotes, task boxes, code, HTML, front matter or the leading heading; the verifier has kinds brackets-lost and escape-not-shown and no longer reads a rendered table cell as a pipe row. Lead comparison of the export of this tree with main: 142 files each; 479 pairs escaped in 28 files, balanced per file; apart from the escapes and commit ids only the two documents this change edits and their rows on two domain pages differ. The escape form is read from the renderer source and NOT yet seen live: after publication the lead checks a paragraph, a table cell, link text, emphasis, a heading anchor, the page title, and wiki-verify.'
- '2026-12-08 lead, after main d337627b was published (CI and Wiki publication green 12:37Z): the bracket escaping is verified in the stored render. Same three pages read before and after (.local/reviews/wiki-bracket-live-before-op17.out and -after-op17.out): the performance audit page shows its marks [M], [I], [D] in emphasis and in two headings whose anchors are unchanged (discovered-infrastructure-m, compatibility-md); the systemd-resolved reference shows [verified] in a table cell; the Renovate report reference shows [verified: source] in a paragraph and a table cell; no backslash is shown anywhere; every remaining attribute-less span is inside a code block (syntax highlighting: 51, 4 and 10, all inside pre). wiki-verify at 12:38Z: 161 pages, no difference (the table-as-text false positive is gone, no brackets-lost, no escape-not-shown). Earlier the same day after main 0969ec8a: the brace loss on the patching guide was gone. NOT verified: a browser view; a leading heading with brackets and link text with an escaped pair (no page has one).'
- '2026-12-08 17:42Z to 18:07Z live from main a24b9fd8 (lead), in the reviewed order. Markdown options: plan listed exactly lineBreaks, underline, wikiLinks; apply updated them, read back whole, the editors before saved under .local (mode 0600); plan again: unchanged (6 options). Publication: wiki-sync Synced, 166 pages = the export of a24b9fd8. Re-render: plan 166, apply queued 166, queue empty at 18:02Z. wiki-verify: 166 pages, 2 differences, both folder-without-page (the leftover /tasks and /milestones folders, whose removal is the operator decision); no soft-break, no render difference. Browser check (headless Firefox with its own profile, the local administrator): negative control zz-no-such-page failed as not-found (exit 1) as required; default run PASS 4 pages and 5 menu addresses; second run PASS 12 pages and 5 menu addresses including domains/sdk, three SDK repository pages, one SDK API reference, the platform architecture and two long guides: 3 Mermaid diagrams all drawn, 30 tables none as pipe text, 40 code blocks none empty, 0 paragraph breaks, the four palette colours on every page, an anonymous visitor sent to the sign-in, the Authentik control leading to the Authentik host; no profile directory or listener left, the operator browser untouched. Forgejo External Wiki plan: all 7 repositories unchanged (homelab-iac external to the portal root, which the check opened; the others without a Wiki tab). Operationally verified: the above. Not verified: a human sign-in through Authentik (the check only reads where the control leads). Found live and fixed in this change: (1) CI Validate failed on a24b9fd8 because the test picked the saved copy by mtime and several copies shared a clock tick on the fast runner; (2) the port probe refused a second run within a minute of the first (closed connections in TIME_WAIT). Lead mistake: a status poll every 15 s signed in each time and hit the wiki login rate limit for 6 minutes; the guide now says once a minute at most.'
program:
  repo: homelab-iac
  stage: implementation
  agent: none
  workspace: ''
  branch: ''
  pr: ''
  ci: none
  artifacts: []
  blockers: []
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

# Documentation publication to Wiki.js from every repository and the Forgejo external wiki links

## Goal

Wiki.js is where a person reads DokuLab's documentation, every page of it published from Git with its source and revision, and each repository's Wiki tab leads to its section.

## Context

Relevant documents, prior decisions and existing implementations to reuse:

- TASK-029 and the existing `harness-wiki-publish` workflow publish homelab-iac's documents to the Forgejo wiki today; Wiki.js is deployed: inspect its version and what its storage and API support before designing
- the Forgejo external wiki URL is a link only; publication credentials are scoped, in Phase, used by trusted workflows after merge; a public repository's users must not need a private service

## Acceptance criteria

- [ ] Publication adapter (the smallest that works with the installed Wiki.js): owned namespaces per repository, dry run and preview, idempotent, renames and removals handled, provenance (repository, commit, verification date as recorded, never invented), freshness check, failures visible and retried, ordinary builds not blocked.
- [ ] Navigation by topic (infrastructure, Proxmox, network and DNS, storage, Kubernetes and GitOps, data services, applications, SDKs, procedures, security, backup and recovery, engineering, CI, troubleshooting); planned and deployed states distinguishable; task registries and generated bulk not published.
- [ ] Every participating repository's Wiki tab is its external wiki link, set through the Forgejo API; useful built-in wiki content reconciled first; private documentation not exposed through public links, public packages keep public documentation.
- [ ] Recovery does not depend on Wiki.js: the documents remain readable from Git.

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
