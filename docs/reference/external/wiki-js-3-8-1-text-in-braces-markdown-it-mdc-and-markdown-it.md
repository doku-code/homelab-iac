---
title: 'Wiki.js 3.8.1: text in braces and square brackets, markdown-it-mdc and markdown-it-attrs'
description: Which braces and square brackets the wiki's renderer drops (MDC props and spans, markdown-it-attrs), from the source and two live observations; why the export refuses braces and escapes brackets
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

# Wiki.js 3.8.1: text in braces and square brackets, markdown-it-mdc and markdown-it-attrs

> **ID:** REF-wiki-js-3-8-1-text-in-braces-markdown-it-mdc-and-markdown-it · **Type:** api-reference · **Status:** current · **Updated:** 2026-12-08 · **Source:** Homelab/homelab-iac · commit [1878d012453d](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/1878d012453ddd859d35fe280cf10fb254e2909c/docs/reference/external/wiki-js-3-8-1-text-in-braces-markdown-it-mdc-and-markdown-it.md) · `docs/reference/external/wiki-js-3-8-1-text-in-braces-markdown-it-mdc-and-markdown-it.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/reference/external/wiki-js-3-8-1-text-in-braces-markdown-it-mdc-and-markdown-it.md)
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
- **Wiki.js 3.8.1, `frontend/src/renderers/markdown.js`** \[verified: source\]: `.use(mdMdc, { syntax: { inlineComponent: false } })`
  first, then `.use(mdAttrs, { allowedAttributes: ['id', 'class', 'target'] })`. It wraps MDC's `mdc_inline_props` rule:
  the rule is skipped when the character before `{` is missing (start of the inline text) or whitespace, "so MDC keeps
  every brace that abuts a preceding character and lets the rest fall through to the core rule" (markdown-it-attrs).
  The inline component syntax (`:name`) is off, so text such as `:8080` is not taken.
- **markdown-it-mdc 0.2.12, `mdc_inline_props`** \[verified: source, dist/index.mjs:547–571\]: an inline rule after
  `entity`, at every `{` of inline text (paragraphs, list items, headings, table cells, link texts, emphasis), except
  when the next character is `{` or the previous is `{` or `$`. It reads props up to the next `}`, **or to the end of the
  inline text when no `}` follows**, and pushes a hidden token that renders as nothing; the props become attributes of
  the element before (a `<span>` around plain text). So `truenas_info{version}` renders `truenas_info` inside
  `<span version="true">` and the text in braces is gone. Its README states only that it implements the MDC syntax
  ("Inline Props"); it documents no escape.
- **markdown-it-attrs 5.0.1** \[verified: source, patterns.js, utils.js\]: a core rule (`curly_attributes`, before
  `linkify`) over the parsed tokens. Among its patterns: "end of block" removes a trailing `{…}` from the last text of a
  paragraph, heading, list item or table cell; "inline attributes" and "inline nesting 0" remove a leading `{…}` that
  follows an inline element, an inline code or an image; list and table patterns take a line that is only `{…}`. The
  text is removed even when `allowedAttributes` filters every attribute out (`getAttrs` filters, the transform still
  cuts the content). So a brace MDC leaves (after a space, after `$`, a `{{`) is still lost at the end of a paragraph:
  `the cost is ${b}` loses `{b}`.
- **Not taken, by the same source:** fenced and indented code blocks, code spans (the backticks rule runs before both;
  "end of block" stops at a `code_inline`), the inside of an HTML tag and HTML comments (html_inline, html_block),
  a link's destination (parsed by the link rule). A `{` in the middle of a sentence after a space with text after its
  `}` (`a {b} c`) is left by MDC and matches no markdown-it-attrs pattern \[inferred: source\].
- **Escapes** \[unverified live\]: CommonMark documents a backslash escape for every ASCII punctuation character, `\{`
  included (spec 0.31.2, 2.4); markdown-it's `escape` rule runs before `mdc_inline_props` and turns `\{` into a separate
  `text_special` token that markdown-it-attrs (which runs before `text_join`) does not read as a delimiter; the numeric
  reference `&#123;` goes through the `entity` rule, also before MDC. From the source both should survive, but no
  upstream document of MDC or Wiki.js says so and nothing was seen live: the export does not write either.

## Square brackets: markdown-it-mdc's inline span

- **Observed, once (the lead, 2026-12-08, read-only reads of the stored render after the export of main 04a01ffa):** on
  the Renovate run-report reference, a cell's `[verified: source]` was stored as `<span>verified: source</span>`; that
  page's render held 17 attribute-less spans and the literal `[verified` 0 times. Everything else in this section is
  read in the source, not seen live.
- **markdown-it-mdc 0.2.12, `mdc_inline_span`** \[verified: source, dist/index.mjs, `MarkdownItInlineSpan`\]: an inline
  rule registered before `link`. At a `[` it scans to the matching `]`, counting nested pairs and skipping the character
  after each backslash; with no matching `]` it runs to the end of the inline text. If the character after that `]` is
  `(` or `[` it steps aside; otherwise it pushes a `span` around the inline-tokenized text between the brackets and drops
  both brackets. So a bare `[text]` (any text, `[]` and `list[str]` included), `[text]{…}` (a span carrying props) and
  an unclosed `[` (only the bracket is lost) become spans.
- **Wiki.js 3.8.1 wraps it, `frontend/src/renderers/markdown.js`** \[verified: source\]: the span rule returns no match for
  `[^` (a footnote reference, left to markdown-it-footnote), for a task-list marker `[ ] `, `[x] ` or `[X] ` at the very
  start of the inline text (the trailing space is part of the marker), in silent mode (so a link's label is measured as
  plain text and tokenized afterwards, spans inside it included), and for a shortcut reference `[label]` whose label has
  a definition on the page (looked up as the link rule does). Everything else falls to MDC.
- **Not a span, by the same sources:** inline links and images (`](` after the label), full and collapsed references
  `[text][ref]`, `[text][]` (`][`; a link when the label is defined, else plain text), a defined shortcut reference,
  footnote references, task-list markers, reference and footnote definitions (block rules), brackets inside code spans
  and fenced or indented code (the backticks rule and the code blocks claim them first), inside HTML tags and comments,
  and front matter.
- **Not a span, by consequence:** `[a][b]` with `b` undefined keeps `[a]` as text (MDC steps aside, the link rule
  fails) but `[b]` is a span \[inferred: source\]; once `[b]` is escaped, `[a]` is followed by a backslash and becomes a
  span of its own, so the export escapes both. A chain `[a][b]…[z]` of undefined references therefore takes its fate
  from its end: all spans when the last is bare, all plain text when a link or a kept `[` ends it; the export follows
  the chain to its end in one pass \[inferred: source\].
- **Which lines are definitions** \[verified: source, markdown-it 15.0.3 `reference` block rule\]: a reference definition
  cannot interrupt a paragraph, and nothing but a title may follow its destination on the line; under a list item it
  may be indented to the item's text, or be the item's first content; a blockquote interrupts a paragraph, so one may
  open a blockquote right after a paragraph. The destination may sit on the next line, the title may start on the next
  line, hold escaped quotes and run over several lines (never a blank one); a blank label is no definition. A line that
  only looks like one (a list item's continuation `[unverified]: check …`, or a title followed by text) is paragraph
  text, its label defines nothing, and its pair is a span. Also from markdown-it's block rules: an indented line
  directly after a heading, table, fence, definition or HTML block is indented code (no paragraph is open), and an
  ordered list not starting at 1, or an empty item, does not interrupt a paragraph.
- **Other forms left alone:** an inline footnote `^[note]` \[verified: source, markdown-it-footnote 4.0.0
  `footnote_inline`: fires at the `^`, measures the label, parses its text as inline text, so pairs in it are spans\]; a bare URL holding brackets (linkify takes the URL whole when the site has it
  on); raw HTML blocks of CommonMark's types 1 to 7.
- **The page title** \[verified: source, `backend/helpers/storageFiles.ts` `takeLeadingH1`, Wiki.js 3.8.1\]: with the
  site's `stripLeadingH1` setting the import takes the body's leading ATX or setext H1 off the page and uses its text
  "as written, inline markup and all" as the title; it wins over the front matter title. A backslash there would show
  in the title, so the export never escapes the leading heading: its brackets stay as written, which is plain text
  in a title \[unverified live: whether any view renders the title as Markdown\]. Both forms are left unescaped by the
  export and taken as the title by `wiki-admin.py`'s `expected()`. A later heading is a section and is escaped. The
  export writes its own `# Title` first on every page, so an SDK page's own leading heading is a section there.
- **Left as it is, with why:** a heading indented four or more spaces at the top of the body is taken as the title,
  as Wiki.js does: the import trims the body before matching it (`takeLeadingH1` is given the content "with its front
  matter already gone and its ends trimmed"), so the indentation is gone. The export writes no such page.
- **The form the export writes** \[verified: source; unverified live\]: markdown-it 15.0.3's inline rules run in the
  order `text`, `linkify`, `newline`, `escape`, `backticks`, …, `link`, …, `entity` (`parser_inline`), and MDC's span is
  inserted before `link`, so after `escape`. The `escape` rule turns `\[` and `\]` into `text_special` tokens holding
  the bare character (`[` and `]` are in its list of escapable punctuation), and MDC's rule only fires when the
  current position holds `[`. So `\[text\]` renders `[text]`. The character reference `&#91;` would also survive
  (`entity`, and MDC does not fire on `&`); the backslash was chosen because Forgejo and CommonMark read it the same
  way and it is shorter. Neither has been seen in a live render yet.
- **Wikilinks** (not checked live): with the site's `wikiLinks` setting on, a rule before MDC's span takes a MediaWiki-style page link in double brackets;
  the export escapes such pairs as any other.

## What the project does

| Where | What |
|---|---|
| `scripts/wiki-export.py` `brace_forms`, `check_braces` | Every `{` in the inline text of an exported page (after the wiki forms are applied) is refused, naming `source:line` (the occurrence's own line) and the fix: write it as code. Certain rather than clever: it refuses more than the plugins take (a mid-sentence `{b}` would survive) because which positions survive depends on two plugins and Wiki.js's wrapper. Not checked: front matter, fenced code (also in a blockquote), code spans (also over several lines of one paragraph or blockquote), HTML comments, tags, link destinations. Indented code blocks are not recognised (refused: write code fenced). |
| `scripts/wiki-export.py` `inline_texts`, `bracket_pairs`, `escape_brackets` (in `for_the_wiki`) | Every bracket pair the span rule would take, outside code, is written `\[…\]` in the export, in one pass (a chain of undefined references followed to its end); links, references, footnotes (inline ones too), images, task-list markers (nested ones too), definitions (only where markdown-it reads one), bare URLs, HTML, the table code elements, front matter and the leading heading (the title) are left as written. No backslash is ever written inside code: a `]` inside a code span leaves the pair's `[` escaped alone. The Markdown in Git is unchanged. Approximate where markdown-it is: an HTML block is recognised by CommonMark's start conditions 1 to 7, an indented code block by four spaces after a blank line (past a list item's text). |
| `scripts/wiki-admin.py verify`, kind `brackets-lost` | For each bare pair the export's rule finds in a page's stored source (none once a page is exported with the escapes), the render's text outside code must hold `[text]` as often as the source holds the pair; reported only when it holds the inner text without them. It cannot see an escaped pair. Approximate: Markdown inside the brackets, or another copy of `[text]`, hides a loss. |
| `scripts/wiki-admin.py verify`, kind `escape-not-shown` | For each escaped pair `\[…\]` outside code in a page's stored source, the render's text must hold `[text]` as often; reported when it holds the inner text without the brackets: the escaped form failed. Bounded as `brackets-lost`. |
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
| 2026-12-08 | Read markdown-it-mdc 0.2.12 `MarkdownItInlineSpan`, markdown-it 15.0.3 `parser_inline` and `escape`, Wiki.js 3.8.1's span wrapper | Square brackets, as above |
| 2026-12-08 | Stored render read live (the lead, export of 04a01ffa) | `[verified: source]` stored as `<span>verified: source</span>`, 17 such spans on the Renovate report reference |
