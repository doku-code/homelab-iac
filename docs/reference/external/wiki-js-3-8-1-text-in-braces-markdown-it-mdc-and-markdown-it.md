---
title: 'Wiki.js 3.8.1: text in braces, markdown-it-mdc and markdown-it-attrs'
description: Which braces the wiki's renderer drops (MDC inline props, markdown-it-attrs), from the upstream source and one live observation; why the export refuses every brace outside code
published: true
tags:
- api-reference
- current
- reference
- external
- wiki
- wikijs
- markdown
editor: markdown
date: '2026-12-08T00:00:00.000Z'
dateCreated: '2026-12-08T00:00:00.000Z'
---

# Wiki.js 3.8.1: text in braces, markdown-it-mdc and markdown-it-attrs

> **ID:** REF-wiki-js-3-8-1-text-in-braces-markdown-it-mdc-and-markdown-it · **Type:** api-reference · **Status:** current · **Updated:** 2026-12-08 · **Source:** Homelab/homelab-iac · commit [9aad84ea570e](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/9aad84ea570e846b77f5e6870ece22c0141f31be/docs/reference/external/wiki-js-3-8-1-text-in-braces-markdown-it-mdc-and-markdown-it.md) · `docs/reference/external/wiki-js-3-8-1-text-in-braces-markdown-it-mdc-and-markdown-it.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/reference/external/wiki-js-3-8-1-text-in-braces-markdown-it-mdc-and-markdown-it.md)
>
> **Related:** [TASK-111 — Documentation publication to Wiki.js from every repository and the Forgejo external wiki links](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-111-documentation-publication-to-wiki-js-from-every-repository-a.md)

## Purpose

The export publishes this repository's Markdown to the wiki (`scripts/wiki-export.py`), which renders it in a
headless browser with its own markdown-it pipeline ([Wiki.js 3.5 reference](/docs/reference/external/wiki-js-3-5-git-storage-navigation-and-metrics),
"Markdown render"). Text in braces that Forgejo shows can disappear from the wiki's render without any error. This page
records which braces are taken and why the export refuses every `{` outside code
([wiki guide](/docs/guides/wiki#verifying-the-rendered-pages)).

## What is observed, and what is read from the source

- **Observed, once (the lead, 2026-12-08, `make wiki-verify` after the export of main 0a67f135):** a table cell of
  `docs/guides/operating-system-patching` written `the TrueNAS exporter reports truenas_info{version} only` (plain text)
  was stored rendered as `… reports truenas_info only`. That is the only live observation; everything below is read
  from the source, not seen live.
- **Wiki.js 3.8.1, `frontend/src/renderers/markdown.js`** [verified: source]: `.use(mdMdc, { syntax: { inlineComponent: false } })`
  first, then `.use(mdAttrs, { allowedAttributes: ['id', 'class', 'target'] })`. It wraps MDC's `mdc_inline_props` rule:
  the rule is skipped when the character before `{` is missing (start of the inline text) or whitespace, "so MDC keeps
  every brace that abuts a preceding character and lets the rest fall through to the core rule" (markdown-it-attrs).
  The inline component syntax (`:name`) is off, so text such as `:8080` is not taken.
- **markdown-it-mdc 0.2.12, `mdc_inline_props`** [verified: source, dist/index.mjs:547–571]: an inline rule after
  `entity`, at every `{` of inline text (paragraphs, list items, headings, table cells, link texts, emphasis), except
  when the next character is `{` or the previous is `{` or `$`. It reads props up to the next `}`, **or to the end of the
  inline text when no `}` follows**, and pushes a hidden token that renders as nothing; the props become attributes of
  the element before (a `<span>` around plain text). So `truenas_info{version}` renders `truenas_info` inside
  `<span version="true">` and the text in braces is gone. Its README states only that it implements the MDC syntax
  ("Inline Props"); it documents no escape.
- **markdown-it-attrs 5.0.1** [verified: source, patterns.js, utils.js]: a core rule (`curly_attributes`, before
  `linkify`) over the parsed tokens. Among its patterns: "end of block" removes a trailing `{…}` from the last text of a
  paragraph, heading, list item or table cell; "inline attributes" and "inline nesting 0" remove a leading `{…}` that
  follows an inline element, an inline code or an image; list and table patterns take a line that is only `{…}`. The
  text is removed even when `allowedAttributes` filters every attribute out (`getAttrs` filters, the transform still
  cuts the content). So a brace MDC leaves (after a space, after `$`, a `{{`) is still lost at the end of a paragraph:
  `the cost is ${b}` loses `{b}`.
- **Not taken, by the same source:** fenced and indented code blocks, code spans (the backticks rule runs before both;
  "end of block" stops at a `code_inline`), the inside of an HTML tag and HTML comments (html_inline, html_block),
  a link's destination (parsed by the link rule). A `{` in the middle of a sentence after a space with text after its
  `}` (`a {b} c`) is left by MDC and matches no markdown-it-attrs pattern [inferred: source].
- **Escapes** [unverified live]: CommonMark documents a backslash escape for every ASCII punctuation character, `\{`
  included (spec 0.31.2, 2.4); markdown-it's `escape` rule runs before `mdc_inline_props` and turns `\{` into a separate
  `text_special` token that markdown-it-attrs (which runs before `text_join`) does not read as a delimiter; the numeric
  reference `&#123;` goes through the `entity` rule, also before MDC. From the source both should survive, but no
  upstream document of MDC or Wiki.js says so and nothing was seen live: the export does not write either.

## What the project does

| Where | What |
|---|---|
| `scripts/wiki-export.py` `brace_forms`, `check_braces` | Every `{` in the inline text of an exported page (after the wiki forms are applied) is refused, naming `source:line` (the occurrence's own line) and the fix: write it as code. Certain rather than clever: it refuses more than the plugins take (a mid-sentence `{b}` would survive) because which positions survive depends on two plugins and Wiki.js's wrapper. Not checked: front matter, fenced code (also in a blockquote), code spans (also over several lines of one paragraph or blockquote), HTML comments, tags, link destinations. Indented code blocks are not recognised (refused: write code fenced). |
| `scripts/wiki-admin.py verify`, kind `text-lost` | For each `{…}` the scanner finds in a page's stored source, its literal text must appear in the stored render's text outside code, as many times as the source holds it; the line is the export file's. Bounded to those texts, so a page without braces outside code is never reported. Approximate: another copy of the text elsewhere in the render hides a loss, and Markdown inside the braces is reported as lost though shown. It reports an SDK page or a page exported before the check, and tells whether an escape survives when a page is published with one. |

This repository's pages stop the export. An SDK repository's pages are advisory (the lead's decision, 2026-12-08: another
repository's release never blocks this one's documentation): one warning per occurrence on stderr with repository, file
and line, the page published unchanged, the count on the summary line, exit code 0. A text in braces of a generated page
(portal, index, domain) counts as an SDK page's only when this repository's own generated pages do not write it, an SDK
source holds it outside code, and no source of this repository holds it anywhere. Validation exports without the SDK repositories
(`--no-repositories`), so an SDK brace shows only at `make wiki-export`, the publication and `make wiki-verify`.

## Verification

| Date | Method | Result |
|------|--------|--------|
| 2026-12-08 | Read Wiki.js 3.8.1 `frontend/src/renderers/markdown.js` and `frontend/package.json`; markdown-it-mdc 0.2.12 and markdown-it-attrs 5.0.1 from the npm registry | As above |
| 2026-12-08 | `make wiki-verify` live (the lead, export of 0a67f135) | One cell lost `{version}` (the observation above) |
