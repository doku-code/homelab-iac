---
title: Migrating the task records into OpenProject
description: 'scripts/openproject-migrate.py plan|apply|verify: the task records and the last Plane export into OpenProject, scratch run first, then the real run, rerun, verify, and the cutover freeze.'
published: true
tags:
- guide
- archived
- openproject
- program
- migration
editor: markdown
date: '2026-12-08T00:00:00.000Z'
dateCreated: '2026-12-05T00:00:00.000Z'
---

# Migrating the task records into OpenProject

> **ID:** GUIDE-openproject-migration · **Type:** guide · **Status:** archived · **Updated:** 2026-12-08 · **Source:** Homelab/homelab-iac · commit [54b4cc0e971c](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/54b4cc0e971cc01b42abde1f04c1f748189d82c7/docs/guides/openproject-migration.md) · `docs/guides/openproject-migration.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/guides/openproject-migration.md)
>
> **Related:** [OpenProject structure as code](/docs/guides/openproject-structure) · [OpenProject 18.0.1 API v3 and administration for the structure and the migration](/docs/reference/external/openproject-18-0-1-api-v3-and-administration) · [Plane Community Edition on k3s](/docs/guides/plane) · [ADR-021: autonomous engineering program, standing authorization and repository organizations](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv) · [ADR-022 — Plane owns the work state of program tasks; Git keeps their definition (proposal)](/docs/decisions/adr-022-plane-owns-the-work-state-of-program-tasks-git-keeps-their-d) · [DokuLab engineering program](/docs/architecture/dokulab-program)

> **Archived (TASK-126).** The migration ran and was verified before Plane's decommissioning; its tool
> (`scripts/openproject-migrate.py`) and its Make targets are removed, and Plane, its export and plane-sync no longer
> exist. The migration's manifest and mapping stay with the cutover's evidence outside Git, the manifest's checksum in
> `services/openproject/migration-manifest.sha256`; `services/openproject/migration-decisions.yaml` stays as the record
> ([Plane's decommissioning](/docs/guides/plane-decommissioning)).
> The text-safety tests of `openproject_text` live on in `tests/openproject-text.py`.

`scripts/openproject-migrate.py` writes the program's work into the OpenProject structure that
[openproject-structure](/docs/guides/openproject-structure) creates. **Git is the source**: every record in `tasks/` (with a
`program` block or older) becomes one work package in the project its repository or domain maps to, with the
status its evidence supports (`status_mapping` in `services/openproject/structure.yaml`, never a blanket Backlog).
The newest Plane export (`make plane-export`, format `homelab-iac-plane-export/2`) adds the comments and is the
cross-check. The cutover itself (freezing Plane, switching the agents) belongs to TASK-097.

## What is written, in order

| Step | From | To | Idempotent by |
|---|---|---|---|
| 1. Work packages | each `tasks/TASK-*.md` | subject, description (Markdown), type, status, priority, project; custom fields "Task identifier" (`TASK-NNN`) and "Source reference" (`homelab-iac:<path>@<commit>`) | the identifier, looked up before creating; two work packages with one identifier stop the run |
| 2. Relations | `depends_on` (every pair; the export's `blocked_by` is the cross-check of the pairs between program records) | `blocked` relation from the dependent work package | `GET /relations?filters=[involved]`, either direction |
| 3. Target version | `milestone` | `_links.targetVersions`: a list holding the parent project's version `M0xx <title>` alone (18.0.1 has no single `version`) | set only when the list is empty; other target versions (a person's) are kept, reported (`kept`) and a `verify` difference |
| 4. Labels | workstream, operator approval | `Workstream: …`, `Approval: operator` | added to the labels present, none removed |
| 5. Comments | the export's `comments` | a **quoted note** posted by the migration's account: "Imported comment from Plane item HOMEL-68, written by <name> (Plane user <id>) on <time>", the text as a quote, a key line `plane-comment:<ref>:<hash>` last | the key line, counted only as the last line of a note whose author is `dokulab-migration` |
| 6. Attachments | an attachments manifest (below) | uploaded to the work package, then SHA-256 compared | file name (refused with a quote, backslash, control character or edge space: it goes into the upload's part header); a mismatch stops the run |
| 7. Closed milestones | `milestones/` with `completed` or `cancelled` | the version's status `closed` | the status |

Every link a create or update sends, and on a create the subject and the two identifier fields (the task
identifier is the key a rerun finds a record by), is compared with OpenProject's answer: one the answer does not
hold is an `error: <TASK> <field>: sent, not in OpenProject's answer (the server ignored the field)` line, and the
run stops after that record (`stopped: at …`, exit 1), never `applied`; the record's `fields` time in the mapping is
written only when all its writes were held. 18.0.1 answers 200 to a work package link it does not know and drops
it: the first scratch run (2026-12-07) sent `_links.version` that way, reported `applied` with exit 0 and assigned
nothing. A rerun does not compare an existing work package's links again (a person may have changed its status or
priority since): `verify` is what reports a field a stopped run left different.

The fields the tool writes, against the 18.0.1 schema of a Task (read live 2026-12-07):

| Tool writes | Schema key | Match |
|---|---|---|
| `subject`, `description` | `subject`, `description` | yes |
| `_links.project`, `_links.type`, `_links.status`, `_links.priority` | `project`, `type`, `status`, `priority` | yes |
| `_links.labels` (a list) | `labels` | yes; its list form is the tool's assumption, checked by the answer comparison |
| `_links.targetVersions` (a list) | `targetVersions` (`[]Version`, writable, multiple, `_links`) | yes since this change; before it `_links.version`, not a key |
| `customFieldN` "Task identifier", "Source reference" | `customField1`, `customField2` | yes, by name from the schema (N is read, never fixed) |
| `category`, `parent`, `assignee` | — | not written |

The description is the task rendered by `scripts/plane_content.py` in its GitHub-flavoured mode: summary, source
links (Forgejo at the commit, Wiki.js page), the record's fields, then the body with tables, task lists and code
blocks kept; links into the repository are pinned to the commit. Nothing is impersonated: the author and time of a
comment are named in its text; the work package's own author is the migration's account.

### What is not rendered

The wiki export's publication rules apply (`scripts/wiki-export.py` `eligible`, reused, not copied; the portal itself
does not publish task records since TASK-111, so a description links the record on Forgejo, never a wiki page): a
record that is not tracked, has `visibility: private`, or contains text that looks like a credential gets a work package with its
title, fields and a link to the source, and the description "Content withheld"; the plan lists it as UNSUPPORTED.
A link into a hidden folder (`.local/…`) becomes its plain text. A Plane comment that looks like a credential stops
the run before it is posted. The harness content scan's findings withhold the body as for Plane.

### Text sent to OpenProject and notifications

Every text either tool sends passes one of three functions in `scripts/openproject_text.py`, chosen by its format,
which mark it as checked; the tests' client (`tests/fixtures/openproject/text_guard.py`) refuses any POST or PATCH
whose subject, name, custom field value or formatted `raw` text did not:

- `plain()`: single-line fields OpenProject does not format (subject, names, the task identifier and source
  reference): control characters and line breaks become spaces.
- `gfm()`: Markdown of ours (the task descriptions, the footer, the notes we compose, project and version
  descriptions): the Markdown stays, but outside what rule A below protects every OpenProject link form gets the
  documented `!` prefix (`PR #1` in TASK-050 becomes `PR !#1`, which renders `PR #1` without linking work package
  #1), the forms with no documented escape get a WORD JOINER, `<` becomes `&lt;` (no `<mention>`, `<macro>` or other
  tag) and `&` becomes `&amp;` (no entity spells a link form: `&#35;12`), except in `&amp;`, `&lt;`, `&gt;` and
  `&quot;`. **Rule A** (review round 5) protects very little, because gfm() decides from the source while
  OpenProject parses its output: (i) a fenced block whose opening fence has no indentation at all, closed by a fence
  of 0 to 3 spaces (a backtick line whose info string holds a backtick opens none); (ii) a code span that
  CommonMark's per-paragraph pairing places entirely on one line, in a paragraph without `](`, `]:` or an unescaped
  `|`, and only if the per-paragraph pairing equals the per-line pairing on every line (else nothing in the
  paragraph is protected); (iii) nothing else. A bare URL becomes an explicit `<url>` autolink only when it is
  strict (http or https; no `*`, `_`, `~`, `,`, `<`, `>`, backtick, quote, backslash or whitespace; trailing
  punctuation left out) and its text holds no link form, mention or macro as neutral() finds them (OpenProject
  18.0.1 runs its link matcher over an autolink's text: `<https://x-#12>` became a link to `https://x-` and a work
  package link `#12`; `https://x.example/a.#12` stayed whole but is not kept either); an explicit `<url>` is judged
  the same; any other URL-looking text is escaped. A link (text, destination, optional title) keeps its destination
  only if it is a strict URL or a relative path or `#anchor` of `[A-Za-z0-9._~/#?=&%-]` that does not start with
  `//` or with `/` and a backslash (no backtick in the link, no reference definition in the document), and only if
  it is inert like a kept URL, its title has no backslash before its closing quote and its line holds no unescaped
  `|`: when CommonMark reads no link the destination is text (review round 1, 18.0.1: `[x](#12 "a\")` and the
  table row `| [a|b](#12) |` linked work package 12; OpenProject's renderer takes the longest title it can, so
  any backslash there may stretch the title to a later quote). A relative destination starting with `www.`, in any
  case, is never kept: as text it autolinks (review round 2, 18.0.1: a link to `www.x.example` whose title ended in `\\"` became a
  link to `http://www.x.example`). So a relative `#12` or `user#4` is never kept, nor a strict URL holding a form
  after punctuation (`[a](https://x.example/#12)`, `[k](https://x.example/a.#3)` in `t-auto-3`), nor a link in a
  table row; the cost: such a link shows as its Markdown text, with `!#12` for `#12`. Text and title are escaped; otherwise
  the `[` is escaped and the construct is text. A form after `_` gets its `!` as after other punctuation (an
  unescaped `_` may vanish as emphasis: `_#12_` linked #12), and so does `r12` before `_` or any other non-letter;
  the visible `!` is the accepted cost, also where OpenProject leaves it (it consumes `!` only where a form would
  link: `==x==!#12`, `[^1]!#12` and `&amp;!#12` show the `!`, 18.0.1, `t-word-1`). A kept URL or destination holds no
  character reference: an `&` only as a query separator directly followed by a name of `[A-Za-z0-9_.-]` and `=`.
  An image is never kept, whatever its destination (a remote image would load for every reader): its `[` is
  escaped and it stays text. What stays text must not become a link another way (OpenProject 18.0.1, 2026-12-07):
  every `](` and `]:` that does not belong to a kept link is escaped (`\](`), so a construct the link rule does not
  recognise (a pointy destination `<x`, a backtick in a destination or title) is no inline link or reference
  definition; every `http:`, `https:`, `ftp:` and `www.` left as text gets a WORD JOINER after the scheme or
  `www`, because OpenProject autolinks bare URLs in text, a backslash escape notwithstanding; and every `@` gets
  one after it (the e-mail autolink took `a@-x.example`, `b@.x.example` and `c@\_x.example`, also from neutral()).
  The joiner's costs: a URL, address or `{{…}}` copied from the page carries the invisible U+2060; search misses
  the text; a manual edit in the editor may strip it, leaving the text live (verify's SHA-256 covers the joiner,
  so the next run reports that change). Whether storage and the editor keep U+2060 is not observed: read
  `description.raw` of the text check's work package through the API, or compare the dump's `gfm` and `html`. The cost is accepted: a visible `!` or `&lt;` in a code span or link the rule does not
  protect. gfm() is defence in depth for Git text, which is reviewed before it is merged; the offline tests (the
  corpus `tests/fixtures/openproject/text-corpus.yaml`, CommonMark's code span examples, generated combinations)
  show only that gfm() follows rule A. That OpenProject agrees is shown by `make openproject-text-check` (step 1b of
  the scratch run, before the first real plan).
- `neutral()`: untrusted text from Plane (comment text, author names, event keys, refs, titles, labels, the values
  kept by a decision, the footer's Plane ref and times) and the decision's reason and author, quoted line by line:

  - HTML (`<mention>`, `<macro>`, any tag) and `&` become entities; every ASCII punctuation character CommonMark
    lets a backslash escape is escaped;
  - OpenProject's link forms (`#12`, `##12`, `###12`, `version#3`, `version:"…"`, `project#`, `user#4`, `user:"…"`,
    `meeting#`, `document#`, `message#`, `attachment:`, `commit:`, `source:`, `r43`, the `workPackageValue:` and
    `projectLabel:` macros, …) get the `!` prefix;
  - `{{macro}}`, double-bracket wiki links and every `@` get a WORD JOINER (U+2060) between their characters, and
    `http:`, `https:`, `ftp:` and `www.` one after the scheme or `www` (no autolink).

The tests run a corpus of hostile strings through it and check both the Markdown and what it renders to. A key line
(`plane-comment:…`, `plane-decision:…`) counts only as the last line of a note whose author, read through the API,
is the migration account: a key quoted in imported text, or posted by anyone else, is ignored. Every write the API
documents `notify` for (create and update a work package, post a note) is sent with `notify=false`. A Plane comment
or a kept value that looks like a credential is a `PROBLEM` in the plan already, named by the hash of its key, never
quoted.

### History: what is not kept

The migration runs as the non-administrator service account `dokulab-migration` (role DokuLab Migration), so it
cannot set a work package's creation time: OpenProject 18.0.1 lets only an administrator write `createdAt`, and only
with the setting "Write access to read-only attributes" on. Every work package is created "now" by
`dokulab-migration`; its description ends with a footer naming the task record's `created` date and the Plane
item's creation time. Comments keep the migration's time too; their original time is in their text.

### Attachments

The export format `/2` carries no attachments. If Plane items hold files the lead wants to keep, download them into
one folder and write `attachments.json` beside them:

```json
{"format": "homelab-iac-plane-attachments/1",
 "attachments": [{"task": "TASK-068", "file_name": "plan.txt", "path": "plan.txt", "sha256": "<64 hex>"}]}
```

Paths stay inside that folder. Each file is checked against its `sha256` before the upload and again afterwards:
the API's `digest` when OpenProject reports SHA-256, else by downloading `downloadLocation` (the 18.0.1
specification does not name the algorithm; the source suggests MD5, so expect a download). The client never carries its token to another host on a redirect.

## Files

| File | Content | In Git |
|---|---|---|
| <code>&#46;local&#47;openproject&#47;&#60;real&#124;scratch&#62;&#47;manifest&#46;json</code> | written by `plan`: its inputs (the commit, and the SHA-256 of the export, the decisions file and the attachments manifest), source counts (records, by project, by status, relations, the export's counts), the identifiers, the expected destination of each record (titles, and the SHA-256 of each description and title), every blocking line (CONFLICT, UNSUPPORTED) with the decision that matched it, the decisions that matched nothing. `apply` and `verify` compute it again from the same inputs and refuse unless it is the same, byte for byte ("plan again and review") | no |
| `services/openproject/migration-decisions.yaml` | the lead's decision for every blocking line, and the attachment count in Plane (section Decisions) | yes, reviewed with the plan |
| <code>&#46;local&#47;openproject&#47;&#60;real&#124;scratch&#62;&#47;decisions&#45;todo&#46;yaml</code> | written by `plan`: the undecided lines as entries to complete | no |
| `services/openproject/migration-manifest.json` and `.sha256` | the same bytes and their hash, written by a real `plan`: the audit trail of what was approved. No description, comment or withheld title is in it (their SHA-256 stand in) | the lead commits it with the approval of the plan |
| <code>&#46;local&#47;openproject&#47;&#60;real&#124;scratch&#62;&#47;mapping&#46;json</code> | TASK id → Plane item, project, work package, source, status, last run; the runs with `stopped`/`finished`. Written atomically (0600) after every change: the checkpoint | no |
| `services/openproject/mapping.yaml` | the mapping without the run evidence (TASK → Plane ref, project, work package id, source, status); written by a real `apply` only | the lead commits it after the real run |

## Decisions

Nothing that originated in Plane is dropped or overwritten without a decision a person made and committed. The plan
compares each record with its Plane item on everything the export carries: title, state (Plane's state must be one
of the OpenProject statuses it covers), priority (`urgent` = `critical`), the description (is it what plane-sync renders
from the task file? checked as plane-sync's verify does, `plane_description.verify`: both digests recomputed from
Git, so an edit made in Plane with a recomputed stored digest is still a conflict), labels (every label the
sync does not own, and the sync's own `workstream/`, `approval:` and `milestone:` labels against Git), assignees,
and every relation kind (`blocked_by` and `blocking` against Git's depends_on; any other kind, such as `relates_to`
or `duplicate`, exists only in Plane). Each difference is a `CONFLICT` line. These are `UNSUPPORTED` lines:

- a Plane-only item, a second item for one task, an item naming a record that is not in `tasks/`, a retired
  `:moved` copy that holds comments (one without comments is only listed as `skipped`);
- a depends_on or milestone naming an id that has no record, and a withheld record;
- a `depends_on` cycle (`TASK-A blocked by TASK-B blocked by … TASK-A`): OpenProject refuses circular relations. No
  choice closes the line itself: correct the records in Git, or skip one relation of the cycle (`skip_relation`).

The plan explains every `depends_on` entry: `relations  <D> depends_on entries in Git - 0 duplicate - 0
self-reference - 0 unknown id - 0 skipped by decision = <D> kept` (D: the entries of today's records), with one `relation` line per
dropped duplicate or self-reference. If OpenProject refuses a relation anyway (422), apply stops with a line naming
it and the exact decision entry that would skip it.
- once per run, every class of Plane fact the export in use cannot carry (`PLANE_FACTS` in the script, each with
  the field that would carry it): links, parent and sub-items, archived items, intake and draft items, archived
  projects, cycles, modules, dates, estimates, item types, subscribers, attachment files, the activity history,
  comment edits and deletions, comment formatting (comments are exported as plain text) and reactions. The list is
  derived from the export: one whose items carry `links`, for example, removes that line. Today's
  `homelab-iac-plane-export/2` carries none of them. The fallback is the verified Plane database dump (TASK-093).
  With an attachments manifest the files are migrated, and the attachments line names only their metadata
  (`attachment metadata`: who uploaded a file, when, its description).

Every line blocks `apply` until `services/openproject/migration-decisions.yaml` holds an entry with exactly its
`subject`, `field`, `plane` and `git` values (a long or structured value as its SHA-256, as the plan prints it),
with `choose`, `reason`, `date` and `by`. The plan writes the undecided lines, ready to complete, to
`.local/openproject/<real|scratch>/decisions-todo.yaml`. Choices:

| choose | for | effect |
|---|---|---|
| `git` | a record's field | Git's value is written; the Plane value is posted as a note on the work package ("Plane value not migrated … Git's value was kept. Decided <date> by <who>: <reason>", the value quoted), once, by a key line |
| `exclude` | a Plane-only object | not migrated |
| `note` (with `target: TASK-NNN`) | a Plane-only object | its title, state, labels, description and comments are posted as one quoted note on that work package |
| `accept` | a loss | the fallback stands |
| `skip_relation` | one relation: `subject: TASK-A, field: relation TASK-B, plane: '-', git: blocked_by` (A blocked by B) | the relation is not created; a note on both work packages says so; verify expects it absent and counts it |

People and Plane-only titles stay out of committed files: the manifest, its Git copy and the decisions template hold
an assignee as `person:<hash of the Plane user id>`, a Plane-only item as its ref and `title sha256:<hash>`, a
title edited in Plane as `title sha256:<hash>` and a label of a person's as `label sha256:<hash>`; the plan prints
the names, titles and labels to the terminal only (the note written to OpenProject keeps the Plane value). A withheld
record's Git title (private, untracked or credential-flagged) is hashed in its title line too, on the terminal as well. A decision entry copies the hashed values.

Plane never wins by a decision: to keep Plane's value, correct the task record in Git and plan again. A value that
changed after the decision voids it: the line blocks again and the entry is reported `UNUSED`. The file also holds
`attachments: {count, export_sha256, counted_by, counted_on}`: the number of attachments counted in Plane at
migration time, the SHA-256 of the final export it was counted with, who counted and when. It is empty in Git until
then. The plan refuses an empty count, a count made with another export, and an attachments manifest with a
different count. The manifest records the file's SHA-256, so apply runs only
with the version the plan was made with. The lead reviews and commits the decisions with the approved plan.

## Commands

Everything runs on the workstation as the service account `dokulab-migration` (role DokuLab Migration, not an
administrator), with its token `OPENPROJECT_MIGRATION_TOKEN` from the secret store at `/openproject-migration`
(structure guide, live checklist step 8). The tool refuses an administrator's token; the administrator token at
`/openproject` serves only `openproject-structure`. Every work package, relation, note and attachment is therefore
authored by `dokulab-migration`. The URL must be https.
`OPENPROJECT_EXPORT` defaults to the newest `.local/plane-export/plane-export-*.json`. The export is required for
`plan`, `apply` and `verify`, and must be the same file for all three: the manifest records its SHA-256. Apply and
verify render the records at the commit the plan recorded, so later commits (the manifest's and the mapping's)
change nothing; a change to a task record, the export, the decisions file or the attachments manifest after the
plan stops apply until a new plan was made and reviewed. Only a scratch run may go without an export
(`OPENPROJECT_NO_PLANE_EXPORT=yes`).

```sh
make openproject-migrate-check                       # offline tests, as in Validate
make openproject-migrate-plan                        # dry run: counts, blocking lines, decisions, manifest
make openproject-migrate-apply OPENPROJECT_MIGRATE_APPROVED=yes [OPENPROJECT_MIGRATE_FLAGS="--limit 5"]
make openproject-migrate-verify                      # exit 0 equal, 2 differences, 1 error
```

## The scratch run first

A scratch hierarchy is the real structure with every project identifier prefixed (`scratch-dokulab-program`,
`scratch-homelab-iac`, …) and every project and query name tagged `[scratch]`. Statuses, types, roles, custom
fields, labels and users are the instance's, shared with the real run; versions belong to the scratch parent.

1. `make openproject-structure-plan OPENPROJECT_PREFIX=scratch-`, then
   `make openproject-structure-apply OPENPROJECT_STRUCTURE_APPROVED=yes OPENPROJECT_PREFIX=scratch-`.

   1b. **The text check**, before any real plan:
   `make openproject-text-check OPENPROJECT_TEXT_CHECK_APPROVED=yes OPENPROJECT_PREFIX=scratch- OPENPROJECT_TEXT_DUMP=.local/openproject/text-check-<date>.json`.
   As the lead (`OPENPROJECT_LEAD_TOKEN`; an administrator is refused, and so is a run without the scratch prefix) it
   creates one work package `gfm() text check` in `scratch-dokulab-sandbox`, sets its description to each entry of
   `tests/fixtures/openproject/text-corpus.yaml` in turn (gfm() of the source; neutral() for kind `plane`, Plane
   text, and a second time for `plane-01` to `plane-14` as `<id>-as-plane`; quoted() for kind `quoted`) and reads
   back OpenProject's `description.html`. Plane text may render only paragraphs, line breaks and block quotes. It deletes nothing (the work package goes with the scratch
   hierarchy in step 8). gfm() for Git text is defence in depth for input that is reviewed before it is merged; this
   check, not the offline tests, is what shows that OpenProject's renderer agrees with gfm()'s rule. Expected, exit 0:

   ```text
   work package #<n> in scratch-dokulab-sandbox (left there; nothing is deleted)
   ok   plane-01
   …                                   (one `ok` line per adversarial, plane or quoted entry)
   info benign-fence: "<pre …>make openproject-migrate-plan TASK=&lt;id&gt; …</pre>"
   …                                   (one `info` line per benign entry: read them, the cosmetic cost shows here)
   text-check: 83 entr(ies), 77 adversarial, plane or quoted, 0 rendered more than plain Markdown
   dump: .local/openproject/text-check-<date>.json
   ```

   **The decoration.** OpenProject wraps plain Markdown in its user-content markup. The check allows it exactly, per
   element, as observed on 18.0.1 on 2026-12-07 (`CLASSES` and the rules beside it in
   `scripts/openproject_text_check.py`; the evidence is `tests/fixtures/openproject/rendered-18.0.1.json`):

   | Element | Allowed |
   |---|---|
   | `p`, `blockquote`, `code`, `li`, `ol`, `table`, `thead`, `tr`, `td`, `input` | class `op-uc-p`, `op-uc-blockquote`, `op-uc-code`, `op-uc-list--item`, `op-uc-list`, `op-uc-table`, `op-uc-table--head`, `op-uc-table--row`, `op-uc-table--cell`, `op-uc-list--task-checkbox` |
   | `ul` | class `op-uc-list`, and `op-uc-list_task-list` for a task list |
   | `th` | class `op-uc-table--cell op-uc-table--cell_head` |
   | `h1` … `h6` | class `op-uc-hN`; `id` only `op-frag-…` |
   | permalink `a` in a heading | exactly the classes `op-uc-link_permalink icon-link op-uc-link`, `aria-hidden="true"`, `rel`, and `href` = `#` + its heading's id; no other attribute |
   | `a` | class `op-uc-link`; `rel` only `noopener noreferrer nofollow`, `target` only `_top`; `title`; the `href` must be a target gfm() kept |
   | `figure`, `div` | only as the table wrapper: `<figure class="op-uc-figure">` holding only `<div class="op-uc-figure--content">` holding only the table |
   | `pre` | class `op-uc-code-block`, with `lang="<l>"` also `highlight` and `highlight-<l>` |
   | `span` | only inside a `pre`, exactly one highlighter token class (a lower-case letter and at most two lower-case letters or digits: `nv`, `o`, `s2`), no other attribute |

   Nothing is allowed by prefix. A work package link (`issue work_package`, the hover-card `data-` attributes,
   `aria-label`), a mention and a macro keep failing.

   A `FAIL <id>: …` line names what OpenProject rendered beyond that, exit 2. Two kinds read differently:

   - a **decoration FAIL** names only markup: `<p> with class 'op-uc-p-new'`, `<span> other than a highlighter token
     in <pre> ('…')`, `<a> rel '…'`, `<figure> other than the table wrapper`. The text is what gfm() meant; a new
     OpenProject version may decorate differently. Read the HTML in the dump, and extend the allow-list only for
     markup that carries no link, mention or macro, naming the version and the date;
   - a **disagreement** names a link or an element: `link to '/u%60', not a target gfm() kept`, `<a> with class
     'issue work_package'`, `element <mention>`. gfm() and OpenProject disagree: stop, no real plan until rule A is
     changed and the check passes again.

   Keep the dump (`OPENPROJECT_TEXT_DUMP`, `--dump <file>`: a new file under `.local/` only, never overwritten,
   written also when the run stops, then with `"complete": false`) as the run's evidence. It holds no text of the
   instance: the text of every link OpenProject made (work package, user, version, project), mention and macro, and
   every `aria-label`, `title` and `data-*` value (hover-card URLs) are replaced. Its `openproject_pinned` field
   is the image tag pinned in Git that the Make target passes (`--openproject-version`), not what the instance runs
   (API v3 shows `coreVersion` to administrators only, so the lead's runs of 2026-12-07 wrote "unknown"). A dump
   that cannot be written is reported (`dump not written`) without hiding the error that stopped a run. The
   redaction covers links, mentions, macros, `opce-*` elements and those attributes only: read a dump before it
   becomes a fixture. For a new OpenProject
   version it becomes the fixture `tests/fixtures/openproject/rendered-<version>.json`: check it holds nothing of
   the instance but ids, then add the decoration it shows and a test like `test_rendered_fixture` in
   `tests/openproject-structure.py`, which runs today's verdict over 18.0.1's HTML.

   On 18.0.1 (2026-12-07, gfm() before TASK-095's fix) the run failed every adversarial entry on decoration alone,
   and once the decoration is allowed six entries disagree; the fixture keeps their HTML and the test requires that
   it keeps failing: `r5-11` (`#12` linked inside the autolink `<https://x-#12>`), `r4-2` (`[a](<x …)` a link
   to `%3Cx`), `r5-1` and `r5-2` (a link with a backtick in its destination or title), `a-3` and `a-1`
   (OpenProject's own autolink of a URL gfm() left as text). Expected after the fix, each `ok`: `r5-11`, `t-url-1`,
   `t-url-2` (no URL with a form kept); `r4-2`, `r5-1`, `r5-2`, `t-link-1` to `t-link-4` (`](` and `]:` escaped);
   `a-1`, `a-3`, `t-auto-1` to `t-auto-3` (a WORD JOINER after the scheme); `plane-15` to `plane-17` (the same
   classes through neutral()).

   The lead's probe of 2026-12-07 18:26Z (gfm() of 36581f0b) found five more, now in the fixture too: `t-dest-1`
   (a title ending in `\"`: `#12` linked), `t-dest-2` (a table row split at `|`: `#12` linked), `t-em-1` (`#12`
   after an emphasis `_`), `t-auto-4` and `plane-18` (mailto: links of `a@-x.example`, `b@.x.example`,
   `c@\_x.example`). Expected after review round 1's fix, each `ok`: those five, `t-code-1` and `t-url-3` (ok
   already: code links nothing, a bare URL with `#12` after a letter is one link), `plane-01-as-plane` to
   `plane-14-as-plane` (ok in the probe), `quoted-1` and `quoted-2`.

   The lead's rerun of 2026-12-07 18:50Z (gfm() of 59794424, work package 164, 18.0.1): `text-check: 83
   entr(ies), 77 adversarial, plane or quoted, 0 rendered more than plain Markdown`. The probe of 18:56Z
   (review round 2's inputs): a link to `www.x.example` whose title ended in `\\"` rendered an autolink of the destination left as
   text (now `t-title-1`, fixed); the four-column table, `t-word-1` and `t-auto-5` rendered plain; `r12_` stayed
   text only because the scratch project has no repository (`t-r-1` proves its `!` offline only). Expected now:
   `text-check: 87 entr(ies), 81 adversarial, plane or quoted, 0 rendered more than plain Markdown`. The fixture
   keeps `t-dest-2` as 18.0.1 rendered it, with two columns; the corpus entry has four.
2. `make openproject-migrate-plan OPENPROJECT_PREFIX=scratch-` (with the export; `OPENPROJECT_NO_PLANE_EXPORT=yes`
   only to try the tool before an export exists). The counts follow the task records of the checkout and grow with
   them: N records (`ls tasks/*.md | wc -l`), P of them with a program block, D `depends_on` entries. At commit
   27996dfd7 (2026-12-07) the tool printed N 106, P 77, D 102 and the project lines homelab-iac 93,
   dokulab-program 4, doku-tofu-modules 3, doku-netbox-sdk 2, one each for doku-ansible-collection, doku-plane-sdk,
   doku-secrets-sdk and dokulab-sandbox. Expected: `plan: <N> record(s) (<P> with a program block, <N−P> older),
   <D> blocked-by relation(s) (<D> depends_on entries in Git), <n> comment(s), 0 attachment(s)`, one `project`
   line per project whose counts add up to N, `relations  <D> depends_on entries in Git - … = <D> kept`, the status
   lines, the blocking lines (at least the five losses of every run), `plan: <N> to create, 0 already in
   OpenProject`. Write N down: the next steps refer to it. Decide them (section Decisions; a scratch run may use a decisions file of its own: pass
   `OPENPROJECT_DECISIONS=<file>`) and plan again until it reports `0 undecided, 0 problem(s)`.
3. `make openproject-migrate-apply OPENPROJECT_MIGRATE_APPROVED=yes OPENPROJECT_PREFIX=scratch- OPENPROJECT_MIGRATE_FLAGS="--limit 5"`.
   Expected: five `created` lines, `checkpoint: stopped after 5 creation(s); run again to resume`, exit 3.
4. The same without the limit. Expected: `created` for the other N−5, `relation`, `version`, `comment`, `closed version` lines,
   `applied: <N−5> work package(s) created; <N> in OpenProject`.
5. The same again. Expected: `applied: 0 work package(s) created; <N> in OpenProject` and no other line.
6. `make openproject-migrate-verify OPENPROJECT_PREFIX=scratch-`. Expected: `verify: equal`, exit 0.
7. Read three work packages in the browser: one with a table and a task list (TASK-001), one with a Plane comment,
   one with a closed milestone. Check the source link opens the file at the commit and a linked document's wiki link its page.
8. Take the scratch hierarchy out of the lead's queries by **archiving** it, the default (reversible, nothing
   deleted): `make openproject-admin-scratch-archive-plan OPENPROJECT_PREFIX=scratch-`, then
   `make openproject-admin-scratch-archive-apply OPENPROJECT_SCRATCH_ARCHIVE_APPROVED=yes OPENPROJECT_PREFIX=scratch-`
   ([cutover runbook](/docs/guides/openproject-cutover-runbook#before-the-freeze), which lists the targets and the proof).
   **Deleting** it (Administration → Projects → `[scratch] DokuLab Engineering — Program Management` → Delete, which
   deletes its subprojects, their work packages, relations, versions and project queries; then the global queries
   named `[scratch] …`; then `rm -r .local/openproject/scratch`) is not part of this run: it needs the operator's
   explicit approval of the exact list (each project identifier from the archive plan and each query name), recorded
   on its work package before anything is deleted, as the runbook says. Labels and users are shared with the real
   hierarchy and stay either way.

## The real run

1. Preconditions: notifications are off for the migration account (My account → Notifications) and the
   announcement of the freeze (below) is out. Commit any pending task records.
   **Once, after TASK-111 reached `main`:** the descriptions plane-sync wrote before it carry Wiki.js links to the
   task records, which are no longer pages; plane-sync now renders them without, so its plan shows one description
   update per synced task and this migration's plan flags each as a description conflict. In this order:
   (a) check that the Windmill schedule `f/plane/reconcile_every_15min` is still disabled; (b) `make plane-sync-plan`:
   one description update per synced task and nothing else (how to recognise that, expected drift included:
   [wiki guide](/docs/guides/wiki#live-checklist-one-exporter-and-the-wiki-tabs-task-111), step 3); (c) `make plane-sync-apply
   PLANE_SYNC_APPROVED=yes` once; (d) `make plane-export` once: that file is the final export, used by plan, apply
   and verify alike; (e) `make plane-sync-plan` shows `0 operation(s), 0 drift`.
   Once that update is done, step 1 is only (d): `make plane-export` once, the final export.
2. The order is: the export (step 1), then `make plane-sync-plan`, then `make openproject-migrate-plan`. plane-sync
   must show no difference (its last stderr line reads `plane-sync: dry-run (git): 0 operation(s), 0 drift, 0
   conflict(s), 0 failed, …, 0 stale label(s), …`). Decide every line in
   `services/openproject/migration-decisions.yaml` (count the attachments in Plane and fill `attachments` with the
   export's `sha256sum`, your name and the date), commit it, and run the last two again until `0 undecided, 0
   problem(s)`.
   The plan reads plane-sync's report (`.local/plane-sync/report.json`, `--plane-sync-report`) and refuses to run
   without it. Anything else is a `PROBLEM` line: the report must be a dry run under `git` ownership with a clean
   `harness check`, rendered at the plan's commit (so after each commit, `make plane-sync-plan` again), written
   after the export's `exported_at` and before the plan (`generated_at`), over the same Plane projects as the
   export (every project configured in `services/plane/projects.yaml`, which plane-sync reports, must be in the
   export, and the reverse; each one missing is its own line), with no operation, drift, conflict, failure or stale label. The manifest records the report's SHA-256
   among its inputs and the statement `plane_sync: plane-sync dry run at <commit>, <generated_at>, <host>
   <workspace>/<project>: 0 operations, 0 drift, 0 conflicts, 0 failed, 0 stale labels`: the migration copies no
   `repo:`/`stage:` label and no moved copy without comments because plane-sync owns them, and this is the proof it
   had nothing to change. The host and workspace are recorded in that statement but not compared, because the export
does not carry them. The expected ownership is `git` (`SYNC_OWNERSHIP` in `scripts/openproject-migrate.py`):
ADR-022 was never accepted (superseded by ADR-030): plane-sync runs under `git` until the cutover. These checks catch a stale or mismatched report, not a hand edit by the lead itself:
   that would need a signed report, which plane-sync does not write. A scratch run needs no report. Commit
   `migration-manifest.json` and its `.sha256` with the approval.
3. `make openproject-migrate-apply OPENPROJECT_MIGRATE_APPROVED=yes`: no flag accepts anything; a decision made
   after the plan needs a new plan. An interruption (network, a 5xx, a checksum mismatch) ends with one `error:`
   line naming the record; fix the cause and run the same command again.

   Why nothing is created twice: a read is looked up before every create (the task identifier, a relation's two
   ends, a note's key line, an attachment's file name), and a create (POST) is never repeated blindly. The client
   retries a POST only on 429, which OpenProject answers before doing any work. After a 5xx, a timeout or a lost
   connection, OpenProject may have committed it, so the tool looks the object up again: present once, it is
   adopted (`adopted …`); absent, it is created once more; still uncertain, or present twice, the run stops. The
   tests commit a POST and then lose or replace its answer for every object class.
4. Run it once more: `applied: 0 work package(s) created; <N> in OpenProject` (N: the record count of the real
   plan's first line).
5. `make openproject-migrate-verify`: `verify: export <n> item(s), <m> comment(s): …` then `verify: equal`. Exit 2
   lists `DIFF` lines: a work package missing or extra; project, type, status or priority; the title and the
   description against the SHA-256 the plan recorded (line ends and trailing white space aside); the target
   versions, which must be exactly the milestone's version (`target versions <names> (expected M0xx only)`, `… (expected
   none)`; a milestone's version that does not exist is a difference too); labels; acceptance criteria and the source link; the source reference
   field; blocked-by relations missing and extra, and any other relation; the imported comments and the decision
   notes per work package; attachments by count and by checksum; counts by project and status; and the export's own
   counts: every exported item migrated, kept as a note, excluded or a skipped retired copy, every exported comment
   imported, in a note or excluded. Exit 1 is an error (no manifest, no token, unreachable).
6. Commit `services/openproject/mapping.yaml` (identifiers and numbers only) with `migration-manifest.json` and its
   `.sha256` from the plan that was approved.

A rerun only creates what is missing and adds missing relations, target versions, labels, notes and attachments; it
never updates a field. The fields Git owns (status, title, description, priority, target version, relations) are frozen from the
plan to the end of the run (the cutover freeze below): a task record changed after the run, or a work package changed
by a person, is reported by `verify` as a difference, never overwritten. To carry a Git change over, plan again and
change the work package by hand, or (before the cutover) delete it and rerun.

A closed version takes no new target (18.0.1 offers only open versions for `targetVersions`). Step 7 closes the
versions of finished milestones, so a rerun that has to assign one (a work package created again, or one without a
target version) reopens it first (`reopened   version …`) and step 7 closes it again. A run that stops between
the two (an error or an ignored field) leaves those versions open to new targets until the next run closes them in
step 7: the stop line ends with `versions reopened by this run stay open until the next run closes them: M0xx …`
and the mapping's run record lists them (`reopened`). Every error line names the
record and the step it stopped at (`error: TASK-068 target version and labels: …`). A rerun
after new decisions needs no flag, only a new plan. A scratch prefix may not be `real-`: the real run's local state
is `.local/openproject/real`.

### Rerun on the scratch hierarchy after the target-version fix

The first scratch run left N = 117 work packages with no target version and the finished milestones' versions
closed. On this branch, with the scratch decisions file of that run:

1. `make openproject-migrate-plan OPENPROJECT_PREFIX=scratch-`: as in that run, `0 undecided, 0 problem(s)`.
2. `make openproject-migrate-apply OPENPROJECT_MIGRATE_APPROVED=yes OPENPROJECT_PREFIX=scratch-`. Expected: no
   `created` line; for each closed milestone with records, one `reopened   version scratch-M0xx …` line before its
   first record and one `closed     version scratch-M0xx …` line at the end; one `version    TASK-NNN M0xx` line per
   record with a milestone; no `error:` and no `kept` line; `applied: 0 work package(s) created; 117 in OpenProject`,
   exit 0. An `error: TASK-NNN targetVersions: sent, not in OpenProject's answer` line and exit 1 mean the field name
   is wrong after all: stop and report it.
3. The same again: `applied: 0 work package(s) created; 117 in OpenProject` and no other line.
4. `make openproject-migrate-verify OPENPROJECT_PREFIX=scratch-`: `verify: equal`, exit 0.
5. One work package in the browser: its "Target versions" field shows `scratch-M0xx …`.

The tests run exactly this from the fake's state (`test_target_versions_rerun` in `tests/openproject-migrate.py`).

## The cutover freeze

From the final export until TASK-097 switches the agents: nobody edits Plane (people leave it alone; stopping the
scheduled `plane-sync` reconciliation is TASK-097's step), task records change only through Git, and nothing is written into OpenProject
by hand. A change made in that window goes into the task record, then a new `plan` and `apply` carries it. TASK-097
owns ending the freeze: the [cutover runbook](/docs/guides/openproject-cutover-runbook) holds the ten steps, the rollback and the
proof that no write reaches Plane.

## Not verified against a live instance

- Observed, no longer modelled (live permission checks, 2026-12-07): a work package is created in any status of its
  type, the role's workflow not applied; the migration's transitions serve later corrections only, and the fake
  creates in any status.
- The run against OpenProject 18.0.1 itself: every request was checked only against the fake and the reduced
  specification (`tests/fixtures/openproject/api-v3-reduced.yml`). Read live (2026-12-07): the work package schema
  of a Task, its `_links` and the form, which settled `targetVersions`; the fake answers that shape and drops an
  unknown link name without an error, as 18.0.1 does, recording it (`Fake.ignored`; the tests require it empty).
- That a work package's answer to a PATCH or POST lists its links as the tool compares them (the same ids, a list
  link as a list): the comparison takes the trailing id of each href.
- That `GET /relations` with the `involved` filter returns both directions, as the specification documents.
- The attachment `digest` algorithm (assumed MD5, so the tool downloads) and `downloadLocation` on this deployment
  (it may redirect to the object store: the token is not forwarded).
- The rendering of the descriptions in OpenProject's Markdown (CommonMark with GitHub tables and task lists, as the
  documentation says) and the description size limit.
- Rate limiting under ~400 requests for a full run.
- The status code OpenProject answers for a relation that would close a cycle (assumed 422: apply stops and names
  the `skip_relation` decision), and whether a `blocked` relation between work packages of two different projects
  of the hierarchy is accepted (the migration creates one wherever a task depends on a task of another project).
- The rules the fake (`tests/fixtures/openproject/fake_openproject.py`) applies as OpenProject would, each
  modelled from the documentation, not observed:
  - whether an administrator bypasses workflows (the migration never runs as one);
  - filtering the work package collection on the "Task identifier" custom field (`customFieldN` with `=` and `*`);
  - the collection's default filter (open statuses only unless a status filter is given; the tools send `status *`);
  - the refusal (422) to set a closed or locked version as a target version: 18.0.1 lists only open versions as
    allowed values of `targetVersions` (20 against 28 for `observedInVersions`, read live), but whether it refuses
    or drops a closed one was not read; the tool reopens it first either way;
  - the permission `assign_versions` governing `targetVersions`;
  - the custom field's pattern and length enforced on write (the schema exposes the length only);
  - `createdAt` refused without an administrator and the setting "Write access to read-only attributes";
  - the relation type read back after a posted `blocked`: the fake stores `blocks` with the ends swapped; the
    tools accept both forms, and the tests run both.
- Observed on 18.0.1 on 2026-12-07 (the lead's text check runs and probe 3, `.local` dumps; not open any more): the
  `!` prefix after `\#` is honoured; the WORD JOINER stops autolinks after a scheme, `www` and `@` and keeps
  `{{…}}`, double-bracket wiki links and `@name` inert; `\](` makes no link; code spans and unindented fences link
  nothing; a bare `https://x.example/a#12` is one link to that URL; the rerun after the decoration allow-list gave
  60 entries, 54 judged, 0 failing, with version "unknown" (no `coreVersion` for the lead). Plane text through
  neutral() (`plane-01` to `plane-14`) rendered no link.
- Observed after review round 1 (18:50Z, work package 164): the text check passed, 83 entries, 77 judged, 0
  failing; the probe of 18:56Z showed the relative `www.` destination of `t-title-1` autolinked once it became text.
- For `gfm()`: whether OpenProject's renderer agrees with rule A after review round 2's changes, by `make
  openproject-text-check` (expected summary in step 1b); a revision link `r12` (the scratch project has no
  repository); that four leading spaces still make a code block (`gfm()`
  escapes inside indented code too: the `!` would show there); that storage and the editor keep U+2060; and that a
  description survives storage byte for byte apart from line ends and trailing white space (verify compares its
  SHA-256). Check in the scratch run: TASK-050 (`PR #1`) and the GFM corpus of `tests/openproject-migrate.py`.
- Whether OpenProject detects mentions for notifications from the raw source (`user#N`, `<mention>`) rather than
  from the rendered HTML (review round 5): if from the source, an escaped `!user#4` or `&lt;mention` must not count,
  and a protected code span holding `user#4` might. The migration and the text check write with `notify=false`, so
  neither answers it: try one scratch note naming the lead (`user#<id>` in a code span and escaped) with
  notifications on, and read the lead's notifications.
- That `notify=false` suppresses the mails and in-app notifications of notes and work packages (documented, not
  observed), and that an activity's `_links.user` names the author of a note as the tool assumes.
