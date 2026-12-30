# Forgejo: the Charcoal Titanium theme

Forgejo runs as a TrueNAS catalog app and is not deployed from this repository. The operator allowed its theme to be
installed (2026-11-27); the only other thing managed here is the Wiki tab of each repository (below).

`install-theme.py` does it and can be run again (after a change of the theme, or after an update of Forgejo):

```
scripts/secrets.py run /truenas -- services/forgejo/install-theme.py                              # reports only
FORGEJO_THEME_APPROVED=yes scripts/secrets.py run /truenas -- services/forgejo/install-theme.py   # does it
```

1. It writes into Forgejo's custom directory, beside the operator's own files: the theme
   (`public/assets/css/theme-charcoal-titanium.css`), the mark (`public/assets/img/logo.svg`, `favicon.svg`,
   `favicon.png`, drawn for this theme: a rounded diamond with a branch cut out) and `scripts/contributions.sh`.
2. It adds `FORGEJO__ui__THEMES` (Forgejo's themes plus this one) and `FORGEJO__ui__DEFAULT_THEME` to the app's extra
   environment variables; TrueNAS redeploys the app and Forgejo writes them into `app.ini` when it starts.
3. It keeps one cron job on the NAS (System > Advanced > Cron Jobs) that runs `contributions.sh` inside Forgejo's
   container every ten minutes, one run at a time.

## The contribution grid of the profile page

Forgejo's own heatmap shows a visitor the public activity only. The operator's page script
(`public/assets/js/doku-code-contributions.js`, theirs, not in this repository) draws a grid from
`public/assets/aymerick/contributions-doku-code.json`. That file was only ever written by hand, by a generator that
started several processes per commit and needed more than ten minutes for one run. `contributions.sh` replaces the
generator, not the page script: it reads each repository once, counts a commit once however many repositories hold
it, and writes the same file (dates and counts only) in under a second. It takes the account's address from Forgejo
itself; other names or addresses the commits carry go, one per line, into `custom/scripts/contributions.identities` on
the NAS (never into Git).

Browsers keep Forgejo's files for some hours: after a change of the theme or the mark, reload without the cache.

`DEFAULT_THEME` applies to visitors and to accounts that never chose a theme; anyone else picks "charcoal-titanium"
in Settings > Appearance.

To undo: the same command with `undo` removes the two variables and the cron job; the files stay and do nothing
(delete `public/assets/img/` to get Forgejo's own mark back).

The theme imports Forgejo's own dark theme and only replaces its grey ramp and its primary colour, so an update of
Forgejo keeps working as long as `theme-forgejo-dark.css` keeps its `--steel-*` and `--color-primary*` variables
(`make theme-check` compares the names this file sets with `forgejo-17.0.1-dark-variables.txt`, the list taken from the
installed version; refresh that list when Forgejo is upgraded).

## Source archive downloads are off

Since 2026-12-29 (#1059) the app has the extra variable `FORGEJO__repository__DISABLE_DOWNLOAD_SOURCE_ARCHIVES=true`, set
by hand in the TrueNAS app like the rest of its configuration: no ZIP, tar or bundle of a repository, for anyone.
Requests for them from outside made Forgejo write about 2 GiB of archives a day, which its backup then kept for up to 14
days. `git clone`, release files and packages are not affected. To undo: remove the variable (the app restarts).

That switch closes the web addresses only. The API serves the same archives without sign-in for a public repository
(`/api/v1/repos/<owner>/<repo>/archive/<ref>.zip`, and `tarball/<ref>`, `zipball/<ref>`, `bundle/<ref>`; the API's own
description lists the first only), so since 2026-12-30 the edge
proxy does not route them, for anyone: `refuse` of the site `git` in
[`ansible/vars/edge.yml`](../../ansible/vars/edge.yml), checked by `tests/edge.py`; the proxy answers its own 404. To
undo: remove the key, then `make edge-configure` (a reload of the routes, no restart). Not covered: a request sent
straight to the NAS's port from the LAN, which never passes the proxy.

After a deployment or a Forgejo upgrade, ask the name for the spellings Forgejo accepts and expect 404 each time:
`archive/main.zip`, `tarball/main`, `zipball/main`, `bundle/main`, `%61rchive/main.zip`, a doubled slash before `archive`, and
`x/../archive/main.zip` sent as written (`curl --path-as-is`). An encoded slash (`archive%2Fmain.zip`) passes the
proxy and Forgejo answers 404 itself, as it does without the proxy. `/api/v1/version` and
`/api/v1/repos/<owner>/<repo>/raw/README.md` must still answer 200. A new archive route in a later Forgejo version would
need its word added to the expression.

## The Wiki tab of each repository

[`external-wiki.yaml`](external-wiki.yaml) declares each repository's Wiki tab: homelab-iac's leads to the Wiki.js
portal (TASK-111, ADR-029); the SDK repositories have none until their READMEs are sufficient and the operator has
decided (the portal answers on the LAN only, they are public). `make forgejo-external-wiki-plan` shows the differences; `make forgejo-external-wiki-apply
FORGEJO_EXTERNAL_WIKI_APPROVED=yes` with `FORGEJO_TOKEN` in the environment sets them through the API and reads each
back. It never deletes a wiki page, and leaves alone a repository whose built-in wiki holds a page nobody generated.
How and why: [the wiki guide](../../docs/guides/wiki.md#the-wiki-tab-of-each-repository).
