---
id: TASK-129
title: Wiki.js in the Charcoal Titanium theme through its supported theme configuration
summary: "The wiki's theme as data: Wiki.js theme settings from the shared tokens and a small content-variable stylesheet, set by wiki-admin.py with plan, apply and read-back."
type: task
status: in-progress
priority: medium
milestone: M026
created: 2026-12-08
updated: 2026-12-08
tags: [wikijs, theme, accessibility]
depends_on: [TASK-039]
related: [TASK-111, GUIDE-wiki]
related_decisions: [ADR-029]
related_implementations: [scripts/wiki-admin.py, scripts/theme.py, services/wiki/theme.css, services/wiki/wiki-js-content-variables.txt, Makefile]
related_tests: [tests/wiki.py, tests/theme.py]
tests_justification: ""
verification_commands: [".venv/bin/python tests/theme.py", ".venv/bin/python tests/wiki.py"]
evidence:
- '2026-12-08 worker (branch task/task-129-wiki-theme, not run live): wiki-admin.py theme [--apply] and the theme step of configure set dark, the five colours by token name, no highlight.js theme, Inter, injectCSS from services/wiki/theme.css, and underlineLinks only on 3.8.1 or later; the plan only reads, the apply writes the differing settings and reads them back. The adapter sets only Wiki.js''s own --content-* properties under .body--dark .page-contents plus the upstream underline on .page-contents a. tests/theme.py and tests/wiki.py PASS; written against the 3.5.0 and 3.8.1 sources (theme schema differs only by underlineLinks). Not verified live: the lead runs make wiki-theme, wiki-theme-apply and the acceptance list of docs/guides/wiki.md "Theme".'
- '2026-12-08 02:53Z (lead), LIVE on Wiki.js 3.5.0 from main da20cf15: the theme before saved to .local/reviews/wiki-theme/theme-before-20261208.json (roboto, github-dark, #1976D2 primary and sidebar, light by default, no injected CSS); make wiki-theme planned ten settings; make wiki-theme-apply: ''theme: updated baseFont, codeBlocksTheme, colorAccent, colorHeader, colorPrimary, colorSecondary, colorSidebar, contentFont, dark, injectCSS, read back; not on 3.5.0: underlineLinks''; a second plan: ''theme: unchanged (10 settings…)''. An anonymous read of the site returns dark true, header #10100F, primary #666561 and the 6805-byte stylesheet. NOT verified: the rendered pages in a browser (the guide''s acceptance list), a restart and the upgrade.'
- '2026-12-08 04:09Z (lead), after the upgrade to 3.8.1: make wiki-theme planned exactly underlineLinks=True (the one setting 3.5.0 did not have), make wiki-theme-apply WIKI_THEME_APPROVED=yes applied it and read it back, the next plan says ''unchanged (11 settings)''. An anonymous read of the site returns dark true, underlineLinks true, header #10100F and the injected CSS (6805 bytes): the theme survived the restart and the upgrade. Still open: the acceptance list walked in a browser (rendered pages, contrast as displayed, administration area), which the lead cannot do from the workstation.'
- '2026-12-08 13:41Z to 13:48Z (lead, a driven headless Firefox 161 with its own profile, signed in as the local administrator; 18 pages; facts and screenshots kept outside Git): verified in the browser: an anonymous visitor gets the sign-in page, the Authentik control leads to the Authentik flow with a password field (no personal sign-in made), the palette is applied (page rgb(7,10,13), sidebar rgb(21,21,20), links rgb(143,168,191), dark mode), Mermaid fences are drawn as diagrams, tables and code blocks with highlighting render, no horizontal overflow at 420 px, two SDK pages render like the others. Defects found, given to the wiki worker as one round: soft-wrapped source lines are shown as line breaks on every page (the site Markdown option lineBreaks is true), the menu folders milestones, tasks and repositories have no index page (the address offers to create one), table headers have no background, the code block theme setting is empty. Not themable and already documented: the administrator toolbar icons. NOT verified: a human sign-in through Authentik, light mode, the Forgejo wiki tab leading to the portal.'
program:
  repo: homelab-iac
  stage: operational-verification
  agent: claude-worker session (claude-opus-5-5, medium)
  workspace: /srv/agent-work/task-113-publish-trust
  branch: task/task-129-wiki-theme
  pr: ''
  ci: none
  artifacts: []
  blockers: []
  authorization: 'granted 2026-12-08: the directive N of the operator (engineering integration, platform polish and software lifecycle), saved under .local/reviews/directives; approval boundaries unchanged except the decommissioning of Plane within its stated prerequisites'
  workstream: Engineering Platform
---

# Wiki.js in the Charcoal Titanium theme through its supported theme configuration

## Goal

The wiki wears the DokuLab design system (TASK-039) through Wiki.js's supported theme settings first and a small
stylesheet for what they cannot reach, both versioned and applied by `scripts/wiki-admin.py`, readable at WCAG AA,
with the reader's own appearance preference kept.

## Context

- [Wiki guide, "Theme"](../docs/guides/wiki.md): settings, selectors with their upstream source, the acceptance list, what is not themed.
- Upstream sources read at the tags 3.5.0 and 3.8.1: `backend/api/schemas/site.ts`, `backend/api/sites.ts`,
  `backend/models/sites.ts`, `frontend/src/App.vue`, `frontend/src/css/_page-contents.scss`, `_theme.scss`,
  `tailwind.css`, `frontend/src/components/shared/WBtn.vue`, `blocks/block-diagram/component.js`.

## Acceptance criteria

- [x] Theme settings rendered from `tokens.json` (no colour typed twice), planned, applied, read back, idempotent; fake and tests.
- [x] `services/wiki/theme.css` with a generated tokens block, stable selectors with their source, no JavaScript.
- [x] Contrast at AA from the tokens: body text, links, code, table header (and the rest the adapter sets).
- [x] Acceptance list and the surfaces not themed, with reasons, in the guide; 3.5.0 and 3.8.1 differences.
- [ ] Applied live and the acceptance list walked (lead).

## Verification

```
.venv/bin/python tests/theme.py
.venv/bin/python tests/wiki.py
```

## Tests

| Test file | Covers | Command | Result |
|-----------|--------|---------|--------|
| tests/wiki.py | `theme_configuration`: plan reads only, partial update, read-back failure, idempotence, version gate, Make targets | `.venv/bin/python tests/wiki.py` | PASS |
| tests/theme.py | the wiki adapter's selectors and variables, contrast of every pair at AA | `.venv/bin/python tests/theme.py` | PASS |

## Evidence

See the frontmatter.

## Completion summary

_Not completed: live application and the rendered acceptance are the lead's._
