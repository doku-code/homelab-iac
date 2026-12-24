#!/usr/bin/env bash
# Remove the lead's finished by-products, dry run by default (TASK-121; whole clones: #585).
#
#   scripts/lead-cleanup.sh [--apply] [--days <n>] [--name <worktree>]... [--verbose|--json]
#                                                                         the repository's worktrees (branches: reported)
#   scripts/lead-cleanup.sh --delete-branches --name <branch>... [--apply]   `git branch -d` of the named branches only
#   scripts/lead-cleanup.sh --count                                       the cycle's one line (read-only, no lock)
#   scripts/lead-cleanup.sh workers [--apply] [--keep <slug>[,<slug>...]] the regenerable caches in the workers' area
#   scripts/lead-cleanup.sh clones [--apply] [--days <n>] [--keep <slug>[,<slug>...]]   whole finished worker clones
#
# Run it in the lead's main checkout (`make lead-cleanup`, `make lead-cleanup-apply LEAD_CLEANUP_APPROVED=yes`).
# Without --apply it only prints what it would do. Every part holds lead-integrate.sh's lock
# (.local/merge-gate/.integrate.lock, flock) for the whole run: they refuse to start while an integration holds it
# (or it cannot be opened), and an integration started meanwhile stops at its own flock. They also refuse while the
# gate root's lock, if it exists, is held or cannot be opened, or a merge-gate-* unit is active. --count alone takes no
# lock and writes nothing: a running integration's record (its process alive) makes it say "integration running, not
# counted" instead of waiting.
#
# Part 1 (default, work package 590): every secondary worktree `git worktree list --porcelain` reports for this
# repository, wherever it lives (its group shown: integrate, checkout, outside <directory>), and every local branch
# cand/*, integrate/*, review/*, gate/*, worker/*. Which worktree is releasable, and why the others stay, is decided by
# scripts/lead-worktrees.sh (its header lists every check and rule; lead-integrate.sh uses the same code): clean but
# for the regenerable caches, no process in it (a process that cannot be read: kept), no operation in progress, no
# mount point inside, not locked, its HEAD integrated or preserved (merged, gate-merge, patch-equivalent, kept-by-ref
# <branch or tag>) and so every commit its reflog and own refs hold, a superseded candidate only once a later one of
# its work package is in main (by the record), and the retention delay (--days, default 3) for what the gate kept
# after a failure, prepared review worktrees and what only a ref keeps. Ownership: only a worktree below
# the integration directory (lw_integrate_root: $LEAD_WORKTREES_ROOT/<repository> where the layout sets it, else
# .local/integrate) with a live record of lead-integrate.sh (the gate's or `prepare`'s) is removed on its own; any
# other one (made by hand, Claude Code's .claude/worktrees, outside the checkout) is `unclassified` unless the lead
# names it: --name <path> (or, in the integration directory, its directory's name) opts it in and waives the retention
# delay, never a check; a named worktree that stays is REFUSED. A worktree is removed with `git worktree remove`, never
# --force, after the process check, the status, HEAD and its reflog are read again; each removal or failure is recorded
# in .local/merge-gate/worktrees.tsv, and a failure is reported at every run until a removal succeeds. A registration
# whose directory is gone is reconciled only in the integration directory, only when recorded or named and its HEAD and
# reflog are preserved (`git worktree remove` of that path, never `git worktree prune`); elsewhere it is reported.
# Records of worktrees that no longer exist are closed (state gone). Branches are never deleted by this run: they are
# reported (merged and free: "deletable"); `--delete-branches --name <branch>... --apply` is its own run, which removes
# no worktree and deletes only the named branches, `git branch -d`, only when contained in main and checked out
# nowhere. The default output is the summary (counts and sizes per class, the failures, the branches, the records, what
# is not examined by design); --verbose (or LEAD_CLEANUP_VERBOSE=yes) adds the per-worktree table; --json prints the
# plan as JSON on stdout and nothing else. `make lead-cleanup-apply` needs LEAD_CLEANUP_APPROVED=yes on its command
# line, which any session that can run make can type: it marks the step, it does not authorize anyone.
#
# Part 2 (`workers`, needs agent-worker.sh's sudo: systemd-run into the workers' slice, then -u claude-worker; part 1
# never does): as the worker, never as the lead's own process, which does not read the work area,
#   - .venv and .local/tofu-check of a clone <root>/<slug>/ and of its .claude/worktrees/<name>/, for clones with no
#     listed session that is not finished (`scripts/agent-worker.sh list`; unreadable: refused) and not in --keep;
#     exact shapes only, anything else is reported and left; a .venv link is removed as a link, and a directory that
#     a link it keeps resolves to (or into) stays;
#   - <worker home>/.claude/jobs/<id>/tmp of a job whose own state.json (read as the worker, strict JSON, its
#     sessionId starting with <id>) shows a finished state and that the session list does not show live
#     (state.json and timeline.jsonl stay); anything unreadable or mismatched is kept, and the jobs part is refused
#     when a background session the list shows as not finished has no job directory;
#   - <root>/.verify.* directories: reported only (age alone never removes them; nothing ties one to a session).
#   Never on another filesystem (`find -xdev`, the device compared, `rm -rf --one-file-system`).
#
# Part 3 (`clones`, #585; needs `sudo -n -u claude-worker` like part 2): whole worker clones <root>/<slug>, removed only
# through `scripts/agent-worker.sh remove <slug>` (the worker empties the tree, the lead removes the top directory,
# the session goes with `claude stop`/`claude rm`), never with rm here. Run it after an integration, as a step of the
# lead's loop; nothing runs it on a timer. A clone goes only when every one of these holds, checked in this order; the
# first that fails is its reason, printed on its row, and the clone is left:
#   - its slug is not a workspace of an independent project: `independent_projects` of
#     services/openproject/structure.yaml (the operator's own projects, e.g. trame-*: a slug that starts with one of
#     their `workspaces` prefixes) is never looked into, only listed; that file unreadable: the whole part refused;
#   - not in --keep; no listed session of the clone (cwd in it, or named like it) that is not finished (`agent-worker.sh
#     list`, as part 2; unreadable, or an unfinished session that maps to no clone, its cwd missing or outside the
#     area and its name no slug: the whole part refused);
#   - its top directory is the lead's (prepare made it) and its .git a directory, no link or gitdir file, without
#     .git/modules (submodules are not judged);
#   - its last activity is more than --days days old (default 3): the newest of (a) each listed session's end, the
#     lastTerminalAt (else updatedAt) its job's state.json records (read as the worker, strict JSON, its sessionId
#     starting with the job id, its state finished: the session list itself keeps only startedAt), and (b) the clone's
#     Git activity: the mtime of the index and HEAD reflog of the clone and each of its worktrees and the newest
#     committer date of its refs. Both, because the list loses sessions removed with `claude rm` and Git activity misses a
#     session that ended without writing; the newest is the later, so the safer, date. A listed session whose end
#     cannot be read, or no time at all: left;
#   - the lead repository it belongs to is established: the record `<root>/.source.<slug>.XXXXXX` that prepare writes
#     from now on (a regular file of the lead's account, which the worker can read and not change: owner checked), else,
#     for clones made before it, the first line of the clone's own HEAD reflog (`clone: from <path>`, the worker's to
#     write). Either is accepted only when it resolves to the lead's checkout or to <lead home>/repos/<org>/<repo>, a
#     directory of the lead's with a .git directory (LEAD_CLEANUP_REPOS_ROOT overrides the repos directory); anything
#     else, or none: "source not established", left. A false reflog can then only name a repository of the lead's,
#     where containment is judged below, so it cannot pass off work that is not there;
#   - every registered worktree of the clone is the clone itself or a path below it (letters, digits, ._/- only), not
#     locked, its directory present;
#   - every ref of the clone (branches, tags, refs/stash, base/main: everything for-each-ref lists, peeled), every
#     worktree's HEAD and each linked worktree's own refs/worktree and refs/bisect are contained in that repository's
#     refs/heads/main, refs/remotes/origin/* or tags (`git rev-list --count <tips> --not ...` as the lead in the lead's
#     repository, which counts 0); the lead's own copies of worker branches (worker/*, worker-wp/*) do not count; a
#     commit the lead's repository cannot read is "not integrated", never integrated. The tips are listed by the
#     worker's git in its own clone (the lead's git never reads a clone). Commits reachable only from reflogs are not
#     examined: the rule is tips, HEADs and stashes;
#   - every worktree is its own toplevel (`rev-parse --show-toplevel`), has no assume-unchanged or skip-worktree entry
#     (`ls-files -v`), and is clean: no modified, staged, untracked or ignored entry, except the regenerable ones:
#     .venv, .local/tofu-check, __pycache__, .pytest_cache, .terraform and node_modules directories. An untracked or
#     ignored directory (.local/, .claude/worktrees/) is looked into as the worker: any file in it outside those and
#     the clone's own worktrees makes the clone dirty (drafts in .local/ stay with their clone);
#   - and, just before `agent-worker.sh remove` (which itself refuses a busy or waiting session), the session list read
#     again still shows none that is not finished.
# Everything run as the worker (parts 2 and 3) runs in a scope of the workers' slice, with agent-worker.sh's prefix:
# `sudo -n systemd-run --quiet --scope --expand-environment=no --slice=<AGENT_WORKER_SLICE> -- sudo -n -u <worker> --`,
# stdin from /dev/null. The worker's git runs as `env -i HOME=<worker home> PATH=/usr/bin:/bin git -c core.fsmonitor=false
# -c core.hooksPath=/dev/null -c safe.directory=*` (its clone's configuration can only run programs as the worker),
# status with --no-optional-locks: the dry run writes nothing in a clone. Each removal's size (`du -sxb`, as the worker)
# and the total are printed, never a file list.
#
# Exit status: 0 for a dry run or a clean apply; 1 when a name the lead gave was refused (dry run included), a
# removal failed or the jobs part was refused; 2 usage; 3 the whole run refused (gate running, session list or
# structure file unreadable, not the main checkout).
set -euo pipefail
umask 077
export LC_ALL=C

die() { echo "lead-cleanup: $*" >&2; exit "${2:-2}"; }
refuse() { echo "lead-cleanup: REFUSED: $*" >&2; exit 3; }
show() { local s=${1//[[:cntrl:]]/?}; printf '%s' "$s"; }  # a path as printed: control characters as '?'
clean() { LC_ALL=C tr -d '\000-\010\013-\037\177' | LC_ALL=C sed -u ':a; s/\xc2[\x80-\x9f]//g; ta'; }
wshow() { show "$(printf '%s' "$1" | clean)"; }  # text the worker wrote (a reflog, a ref or path name): C0 and C1 out

part=worktrees apply=0 names=() keeps=() days=3 count_only=0 json=0 verbose=0 delete_branches=0
[[ ${LEAD_CLEANUP_VERBOSE:-} == yes ]] && verbose=1
if [[ ${1:-} == workers || ${1:-} == worktrees || ${1:-} == clones ]]; then part=$1; shift; fi
while (($#)); do
  case $1 in
    --apply) apply=1 ;;
    --name) [[ $part == worktrees ]] || die "--name is for the worktrees part"; names+=("${2:?--name needs a value}"); shift ;;
    --keep) [[ $part == workers || $part == clones ]] || die "--keep is for the workers and clones parts"
            # the whole value, newlines included (read stops at the first one otherwise): each slug is checked below
            IFS=, read -r -d '' -a more < <(printf '%s' "${2:?--keep needs a value}") || true
            keeps+=("${more[@]}"); shift ;;
    --days) [[ $part == clones || $part == worktrees ]] || die "--days is for the worktrees and clones parts"
            days=${2:?--days needs a value}; [[ $days =~ ^[0-9]{1,4}$ ]] || die "--days: '$(show "$days")' is not a number of days"
            days=$((10#$days)); shift ;;
    --count) [[ $part == worktrees ]] || die "--count is for the worktrees part"; count_only=1 ;;
    --json) [[ $part == worktrees ]] || die "--json is for the worktrees part"; json=1 ;;
    --verbose) verbose=1 ;;
    --delete-branches) [[ $part == worktrees ]] || die "--delete-branches is for the worktrees part"; delete_branches=1 ;;
    -h|--help) sed -n '2,/^set -euo/{/^set -euo/d;s/^# \{0,1\}//;p}' "$0"; exit 0 ;;
    *) die "unknown argument '$(show "$1")' (see --help)" ;;
  esac
  shift
done
((count_only == 0 || (apply == 0 && ${#names[@]} == 0 && json == 0))) || die "--count stands alone"
((json == 0 || apply == 0)) || die "--json prints the dry run's plan: not with --apply"
((delete_branches == 0 || (${#names[@]} > 0 && count_only == 0 && json == 0))) \
  || die "--delete-branches deletes the branches named with --name, nothing else (not with --count or --json)"
slug_re='^[a-z0-9][a-z0-9._-]{0,62}$'
# The worktrees' judgement and the regenerable caches' allowlist: one implementation, shared with lead-integrate.sh
lib=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)/lead-worktrees.sh
[[ -f $lib ]] || die "$lib is missing"
# shellcheck source=scripts/lead-worktrees.sh
. "$lib"
for k in "${keeps[@]}"; do [[ $k =~ $slug_re ]] || die "--keep: '$(show "$k")' is not a slug"; done

git_() { git -c core.fsmonitor=false -c core.hooksPath=/dev/null "$@"; }
repo=$(git_ rev-parse --show-toplevel 2>/dev/null) || refuse "run it in the lead's main checkout"
[[ $(git_ -C "$repo" rev-parse --path-format=absolute --git-dir) == "$(git_ -C "$repo" rev-parse --path-format=absolute --git-common-dir)" ]] \
  || refuse "run it in the lead's main checkout, not in a worktree"
g() { git_ -C "$repo" "$@"; }
# The integration worktrees' directory (#595): lead-worktrees.sh's lw_integrate_root, the one derivation both scripts use.
integrate_root=$(lw_integrate_root "$repo" 2>&1) || die "$integrate_root"
# Drivers off for every git call: `git status` in an integration worktree reads candidate content as the lead, and a
# .gitattributes there can name any filter, textconv or merge driver some scope configures (git-lfs in
# /etc/gitconfig). The same overrides as lead-integrate.sh, copied verbatim (tests/lead-cleanup.py compares the two
# functions): applied for the main checkout here and again for each worktree before its status.
declare -A neutralized=()
neutralize() {  # neutralize <git dir option...>: override every driver that git sees there and is not overridden yet
  local record key value neutral=() config_count i
  while IFS= read -r -d '' record; do
    key=${record%%$'\n'*}
    [[ -z ${neutralized[$key]:-} ]] || continue
    case $key in
      filter.*.clean|filter.*.smudge|filter.*.process|diff.*.textconv|diff.*.command) value="" ;;
      filter.*.required) value=false ;;
      merge.*.driver) value="git merge-file %A %O %B" ;;
      *) continue ;;
    esac
    neutralized[$key]=1
    neutral+=("$key" "$value")
  done < <(git "$@" config -z --get-regexp '^(filter\..*\.(clean|smudge|process|required)|diff\..*\.(textconv|command)|merge\..*\.driver)$' || true)
  if [[ -z ${neutralized[core.attributesfile]:-} ]]; then
    neutralized[core.attributesfile]=1
    # And how a diff prints, for every diff whose output this script parses (each also pins these on its command
    # line): no colour (an escape before "diff --git" or "+" hides the line from the parser), no rename or copy
    # detection (a line copied into a new file would not show as added), the a/ and b/ prefixes.
    neutral+=(core.attributesFile /dev/null color.ui never color.diff never diff.renames false diff.noprefix false
              diff.mnemonicPrefix false diff.relative false)
  fi
  config_count=${GIT_CONFIG_COUNT:-0}
  [[ $config_count =~ ^[0-9]{1,4}$ ]] || die "GIT_CONFIG_COUNT='$(clean <<<"$config_count")' is not a count"
  for ((i = 0; i < ${#neutral[@]}; i += 2)); do
    export "GIT_CONFIG_KEY_$config_count=${neutral[i]}" "GIT_CONFIG_VALUE_$config_count=${neutral[i + 1]}"
    config_count=$((config_count + 1))
  done
  export GIT_CONFIG_COUNT=$config_count GIT_LFS_SKIP_SMUDGE=1 GIT_ATTR_NOSYSTEM=1
}
neutralize -C "$repo"

human() { if [[ $1 == - ]]; then printf -; elif [[ $1 =~ ^[0-9]+$ ]]; then numfmt --to=iec --suffix=B -- "$1"; else printf '?'; fi; }
free_of() { df -B1 --output=avail -- "$1" 2>/dev/null | sed -n '2{s/[^0-9]//g;p}'; }
rows=() total=0 count=0 failed=0 named_refused=0 jobs_refused="" stale=0 unregistered=0 branches_deleted=0 branches_kept=0
branches_deletable=0
o_failed=()
row() {  # row <what> <state> <bytes|-> <action>
  rows+=("$(printf '%-72s  %-44s  %9s  %s' "$(wshow "$1")" "$(wshow "$2")" "$(human "$3")" "$4")")
}
counted() { [[ $1 =~ ^[0-9]+$ ]] && total=$((total + $1)); count=$((count + 1)); }

# --- The gate: nothing while an integration or a gate runs ------------------------------------------------------
gate_check() {
  local lock=$repo/.local/merge-gate/.integrate.lock gate_lock=${MERGE_GATE_ROOT:-/srv/merge-gate}/.integrate.lock
  local line unit_state units
  # lead-integrate.sh's own lock, on the same descriptor, held until this script exits; a reliable test, unlike a
  # read of /proc/locks (hidden by hidepid, device numbers that differ on some filesystems), and no race
  if ! { mkdir -p -- "${lock%/*}" && exec 9>>"$lock"; } 2>/dev/null; then
    refuse "the integration lock $lock cannot be opened: nothing is touched"
  fi
  flock -n 9 || refuse "an integration is running (it holds $lock): nothing is touched"
  # the gate root's lock, read-only, when it exists (nothing takes it today; its absence proves nothing either way)
  if [[ -e $gate_lock || -L $gate_lock ]]; then
    { exec 8<"$gate_lock"; } 2>/dev/null || refuse "$gate_lock exists and cannot be opened: nothing is touched"
    flock -n 8 || refuse "the gate root's integration lock is held: nothing is touched"
  fi
  local systemctl=${LEAD_CLEANUP_SYSTEMCTL:-/usr/bin/systemctl}
  if units=$("$systemctl" list-units --all --plain --no-legend --no-pager --full -- 'merge-gate-*' 2>/dev/null); then
    while read -r line; do
      [[ -n $line ]] || continue
      read -r _ _ unit_state _ <<<"$line"
      case $unit_state in
        inactive|failed) echo "lead-cleanup: NOTE a $unit_state gate unit is listed: ${line%% *}" ;;
        *) refuse "a gate unit is $unit_state: ${line%% *}: nothing is touched" ;;
      esac
    done <<<"$units"
  else
    echo "lead-cleanup: NOTE the gate units could not be listed (the integration lock, held, decides)"
  fi
}

# --- Part 1: the repository's secondary worktrees and the lead's candidate branches ----------------------------------
# The judgement is scripts/lead-worktrees.sh's (shared with lead-integrate.sh); this part lists, sizes, prints and
# applies it. o_* hold one row per worktree for the table, the summary and --json.
worktrees_part() {
  lw_init "$repo" "$integrate_root" || refuse "no branch main in $repo"
  lw_days=$days
  local n i path base size action named
  # a --delete-branches run is about branches only: its worktrees are planned, never removed or recorded
  local apply_wt=$apply
  ((delete_branches == 0)) || apply_wt=0
  for n in "${names[@]}"; do lw_named[$n]=1; done
  lw_list_worktrees
  lw_load_records  # after the listing: a worktree prepare adds meanwhile is locked until its record is written
  local integrate=$integrate_root
  local -A seen=() checked_out=() removed_wt=() registered=() named_hit=()
  for ((i = 0; i < ${#lw_w_path[@]}; i++)); do
    registered[${lw_w_path[i]}]=1
    [[ -n ${lw_w_branch[i]} ]] && checked_out[${lw_w_branch[i]}]=${lw_w_path[i]}
  done
  # A running record: under the lock (every mode but the count) it can only be an interrupted run's
  local -a interrupted=()
  for path in "${lw_r_paths[@]}"; do
    [[ ${lw_r_state[$path]} == running ]] || continue
    if ((count_only)); then
      local pid=${lw_r_pid[$path]} cmd=""
      [[ $pid =~ ^[0-9]+$ ]] && cmd=$(tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null) || true
      if [[ $cmd == *lead-integrate* ]]; then echo "lead-cleanup: worktrees: integration running, not counted"; exit 0; fi
    fi
    interrupted+=("$path")
  done
  if ((apply_wt)); then
    for path in "${interrupted[@]}"; do
      lw_record "$path" interrupted || true; lw_r_state[$path]=interrupted
    done
  fi
  local -a present=()
  for ((i = 0; i < ${#lw_w_path[@]}; i++)); do [[ -d ${lw_w_path[i]} ]] && present+=("${lw_w_path[i]}"); done
  lw_scan_processes "${present[@]}"

  o_path=() o_group=() o_class=() o_rule=() o_why=() o_size=() o_action=() o_purpose=() o_wp=() o_checks=() o_failed=()
  # The cycle's count is bounded (#831): once LEAD_CLEANUP_COUNT_SECONDS (default 60; digits only) have passed it
  # stops before the next worktree and says so, exit 0; 45 worktrees took 7 s (measured on a clone, 2026-12-24)
  local count_bound=${LEAD_CLEANUP_COUNT_SECONDS:-60} count_start=$SECONDS
  [[ $count_bound =~ ^[0-9]{1,5}$ ]] || count_bound=60
  for ((i = 0; i < ${#lw_w_path[@]}; i++)); do
    path=${lw_w_path[i]} base=${path##*/}
    if ((count_only && SECONDS - count_start >= count_bound)); then
      echo "lead-cleanup: worktrees: not counted: over ${count_bound} s after $i of ${#lw_w_path[@]} worktrees (make lead-cleanup judges them all; nothing applied)"
      exit 0
    fi
    lw_assess "$i" || true
    # named: its full path, or in the integration directory its directory's name (as lw_assess reads it)
    named=""
    if [[ -n ${lw_named[$path]:-} ]]; then named=$path
    elif [[ $lw_group == integrate && -n ${lw_named[$base]:-} ]]; then named=$base; fi
    [[ -n $named ]] && named_hit[$named]=1
    size=-
    if ((!count_only)) && [[ $lw_class != registration && $lw_class != protected && -d $path ]]; then
      size=$(du -sxb -- "$path" 2>/dev/null | cut -f1) || size='?'
      [[ $size =~ ^[0-9]+$ ]] || size='?'
    fi
    action=kept
    case $lw_class in
      releasable)
        if ((apply_wt)); then
          if lw_release "$path" "${lw_w_head[i]}"; then action=removed; counted "$size"; removed_wt[$path]=1
          else action="FAILED: $lw_error"; failed=1; o_failed+=("$path"$'\t'"$lw_error"); fi
        else
          action="would remove"; ((count_only)) || counted "$size"; removed_wt[$path]=1
        fi ;;
      registration)
        if [[ $lw_group == integrate && -n $lw_rule ]]; then
          if ((apply_wt)); then
            if lw_unregister "$path" "${lw_w_head[i]}"; then action="registration removed"; count=$((count + 1))
            else action="FAILED: $lw_error"; failed=1; o_failed+=("$path"$'\t'"$lw_error"); fi
          else
            action="would remove the registration"
          fi
        else
          action="reported (only in the integration directory is a registration reconciled)"
        fi ;;
    esac
    if [[ -n $named ]] && ((delete_branches)); then
      action="REFUSED (named): --delete-branches takes branch names, not worktrees"; named_refused=1
    elif [[ -n $named && ( $lw_class != releasable && ( $lw_class != registration || -z $lw_rule ) ) ]]; then
      action="REFUSED (named): ${lw_why}"; named_refused=1
    fi
    # an earlier removal that failed: reported at every run until one succeeds
    if [[ ${lw_r_state[$path]:-} == release-failed:* && $action != removed && $action != "registration removed" \
          && $action != FAILED:* ]]; then
      o_failed+=("$path"$'\t'"${lw_r_error[$path]} (recorded $(date -u -d "@${lw_r_time[$path]}" +%Y-%m-%dT%H:%MZ))")
    fi
    o_path+=("$path") o_group+=("$lw_group") o_class+=("$lw_class") o_rule+=("$lw_rule") o_why+=("$lw_why")
    o_size+=("$size") o_action+=("$action") o_purpose+=("${lw_r_purpose[$path]:--}") o_wp+=("${lw_r_wp[$path]:--}")
    o_checks+=("$lw_checks")
  done
  # records of worktrees that no longer exist: closed (gone) when nothing is left at the path
  stale=0
  for path in "${lw_r_paths[@]}"; do
    [[ -z ${registered[$path]:-} ]] || continue
    case ${lw_r_state[$path]} in released|gone) continue ;; esac
    if [[ -e $path || -L $path ]]; then
      row "$path" "recorded, not a registered worktree" - "kept (reported)"
    else
      stale=$((stale + 1))
      ((apply_wt)) && { lw_record "$path" gone || true; }
    fi
  done
  # entries of the integration directory that git does not know as worktrees
  if [[ -d $integrate && ! -L $integrate ]]; then
    while IFS= read -r -d '' path; do
      [[ -n ${registered[$path]:-} || -n ${lw_r_state[$path]+x} ]] && continue
      row "$path" "not a registered worktree" - "kept"
      unregistered=$((unregistered + 1))
      [[ -n ${lw_named[${path##*/}]:-} ]] && { rows[-1]+=" (REFUSED, named)"; named_refused=1; named_hit[${path##*/}]=1; }
    done < <(find "$integrate" -mindepth 1 -maxdepth 1 -print0)
  fi
  ((count_only)) && return

  # Branches: never deleted with the worktrees. Reported: the lead's prefixes, and any local branch the lead names.
  # Deleted only in a --delete-branches run, only when named, contained in main and checked out nowhere: -d.
  local name sha when holder merged rc unpushed st
  while IFS=$'\t' read -r name sha when; do
    [[ -z ${seen[$name]:-} ]] || continue
    seen[$name]=1
    if g merge-base --is-ancestor "$sha" "${lw_main}" 2>/dev/null; then merged=yes
    else rc=$?; if ((rc == 1)); then merged=no; else merged=unknown; fi
    fi
    unpushed=$(g rev-list --count "$sha" --not "$lw_main" --remotes 2>/dev/null) || unpushed='?'
    st="merged=$merged unpushed=$unpushed $(( (lw_now - when) / 86400 ))d"
    holder=${checked_out[$name]:-}
    if [[ $name == main ]]; then
      action="kept: main"
    elif [[ -n $holder ]]; then
      action="kept: checked out in $(show "$holder")"
    elif [[ $merged != yes ]]; then
      action="kept: not contained in main (-d only)"
    elif ((delete_branches)) && [[ -n ${lw_named[$name]:-} ]]; then
      if ((apply)); then
        if g branch -q -d -- "$name" 2>/dev/null; then action=deleted; branches_deleted=$((branches_deleted + 1))
        else action="FAILED: git branch -d refused"; failed=1; fi
      else
        action="would delete (-d)"; branches_deleted=$((branches_deleted + 1))
      fi
    else
      action="deletable (-d): --delete-branches --name $(show "$name")"; branches_deletable=$((branches_deletable + 1))
    fi
    [[ $action == kept:* ]] && branches_kept=$((branches_kept + 1))
    if [[ -n ${lw_named[$name]:-} ]]; then
      named_hit[$name]=1
      if [[ $action == kept:* ]]; then action="REFUSED (named): ${action#kept: }"; named_refused=1
      elif ((!delete_branches)); then action="REFUSED (named): a branch is deleted only by a --delete-branches run"; named_refused=1
      fi
    fi
    row "branch $name" "$st" - "$action"
  # lstrip=2, not :short, which gives heads/cand/x when a tag or remote ref has the same name
  done < <(g for-each-ref --format='%(refname:lstrip=2)%09%(objectname)%09%(committerdate:unix)' \
             refs/heads/cand/ refs/heads/integrate/ refs/heads/review/ refs/heads/gate/ refs/heads/worker/
           for n in "${names[@]}"; do
             [[ $n == */* || $n =~ ^[A-Za-z0-9._-]+$ ]] || continue
             g for-each-ref --format='%(refname:lstrip=2)%09%(objectname)%09%(committerdate:unix)' "refs/heads/$n" \
               | awk -F '\t' -v n="$n" '$1 == n'  # that branch exactly, not the ones below it
           done)
  for n in "${names[@]}"; do
    [[ -n ${named_hit[$n]:-} ]] || { row "$n" "named, not found (a worktree's name or path, or a branch)" - "REFUSED (named)"; named_refused=1; }
  done
}

# The worktrees part's table (verbose), --json, the summary and the cycle's one line
worktrees_report() {
  local i k class reason
  local -A n_class=() s_class=() n_rule=() n_why=()
  for ((i = 0; i < ${#o_path[@]}; i++)); do
    class=${o_class[i]}
    n_class[$class]=$(( ${n_class[$class]:-0} + 1 ))
    [[ ${o_size[i]} =~ ^[0-9]+$ ]] && s_class[$class]=$(( ${s_class[$class]:-0} + o_size[i] ))
    if [[ $class == releasable ]]; then k=${o_rule[i]%% *}; n_rule[$k]=$(( ${n_rule[$k]:-0} + 1 ))
    elif [[ $class == kept ]]; then
      reason=${o_why[i]%%[:(]*}; reason=${reason% }; n_why[$reason]=$(( ${n_why[$reason]:-0} + 1 ))
    fi
  done
  if ((count_only)); then
    echo "lead-cleanup: worktrees: releasable ${n_class[releasable]:-0}, kept with reason ${n_class[kept]:-0}, unclassified ${n_class[unclassified]:-0}, failed removals ${#o_failed[@]}; active ${n_class[active]:-0} (make lead-cleanup: the plan; nothing applied)"
    return
  fi
  if ((json)); then
    for ((i = 0; i < ${#o_path[@]}; i++)); do
      printf '%s\t' "$(show "${o_path[i]}")" "$(show "${o_group[i]}")" "${o_class[i]}" "$(show "${o_rule[i]}")" \
        "$(show "${o_why[i]}")" "${o_size[i]}" "$(show "${o_action[i]}")" "${o_purpose[i]}" "${o_wp[i]}"
      printf '%s\n' "${o_checks[i]}"
    done | python3 -I -c '
import json, sys
apply = sys.argv[1] == "1"
items = []
for line in sys.stdin.read().splitlines():
    path, group, cls, rule, why, size, action, purpose, wp, checks = line.split("\t")
    items.append({"resource": path, "group": group, "class": cls, "proposed_action": action, "rule": rule or None,
                  "reason": why or None, "purpose": None if purpose == "-" else purpose,
                  "work_package": None if wp == "-" else int(wp), "checks_passed": [c for c in checks.split(",") if c],
                  "size": int(size) if size.isdigit() else None})
json.dump({"mode": "apply" if apply else "dry-run", "worktrees": items}, sys.stdout, indent=1)
print()' "$apply" >&3
    return
  fi
  if ((verbose)); then
    printf '%-72s  %-24s  %-12s  %-44s  %9s  %s\n' WORKTREE GROUP CLASS "RULE OR REASON" SIZE ACTION
    for ((i = 0; i < ${#o_path[@]}; i++)); do
      printf '%-72s  %-24s  %-12s  %-44s  %9s  %s\n' "$(show "${o_path[i]}")" "$(show "${o_group[i]}")" "${o_class[i]}" \
        "$(show "$( [[ ${o_class[i]} == releasable || -z ${o_why[i]} ]] && printf %s "${o_rule[i]}" || printf %s "${o_why[i]}")")" "$(human "${o_size[i]}")" "$(show "${o_action[i]}")"
    done
    ((${#rows[@]})) && { printf '%-72s  %-44s  %9s  %s\n' WHAT STATE SIZE ACTION; printf '%s\n' "${rows[@]}"; }
  else
    for k in "${rows[@]}"; do [[ $k == *REFUSED* || $k == *FAILED* ]] && printf '%s\n' "$k"; done
    for ((i = 0; i < ${#o_path[@]}; i++)); do
      [[ ${o_action[i]} == REFUSED* ]] && printf '%s  %s\n' "$(show "${o_path[i]}")" "$(show "${o_action[i]}")"
    done
  fi
  local summary_line
  echo "lead-cleanup: worktrees: ${#o_path[@]} registered besides the main checkout"
  for class in active releasable kept unclassified registration protected; do
    summary_line=$(printf '  %-13s %4d  %9s' "$class" "${n_class[$class]:-0}" "$(human "${s_class[$class]:-0}")")
    case $class in
      releasable) for k in "${!n_rule[@]}"; do summary_line+="  $k ${n_rule[$k]}"; done ;;
      kept) for k in "${!n_why[@]}"; do summary_line+="  $(show "$k") ${n_why[$k]};"; done; summary_line=${summary_line%;} ;;
      registration) summary_line+="  (registration without directory)" ;;
      protected) summary_line+="  (registered in a protected area: not examined)" ;;
    esac
    echo "$summary_line"
  done
  echo "  failed removals ${#o_failed[@]}"
  for k in "${o_failed[@]}"; do printf '    %s: %s\n' "$(show "${k%%$'\t'*}")" "$(show "${k#*$'\t'}")"; done
  if ((delete_branches)); then
    echo "  branches: $( ((apply)) && echo deleted || echo 'would delete') $branches_deleted (-d, named and merged only), kept $branches_kept"
  else
    echo "  branches: none deleted by this run; deletable $branches_deletable (merged, checked out nowhere: --delete-branches --name <branch>), kept $branches_kept"
  fi
  echo "  records: ${#lw_r_paths[@]} worktree(s) in $(show "$lw_records") (malformed lines $lw_r_malformed, stale $stale$( ((apply)) && ((stale)) && echo ', closed'))"
  ((unregistered)) && echo "  not a registered worktree in the integration directory: $unregistered (kept)"
  echo "  not examined by design: ${lw_protected[*]}, any *.tfstate* or plan; only paths git worktree list reports"
}

# --- Part 2: regenerable caches in the workers' area, removed as the worker --------------------------------------
# The worker's account, area and home, and how to act as the worker (parts 2 and 3)
worker_setup() {
  worker=${AGENT_WORKER_USER:-claude-worker} root=${AGENT_WORKER_ROOT:-/srv/agent-work}
  [[ $worker =~ ^[a-z_][a-z0-9_-]{0,31}$ ]] || die "unexpected worker account '$(show "$worker")'"
  [[ $root =~ ^/[A-Za-z0-9/._-]+$ && $root != */ ]] || die "unexpected work area '$(show "$root")'"
  home=${LEAD_CLEANUP_WORKER_HOME:-$(getent passwd "$worker" | cut -d: -f6)}
  [[ $home =~ ^/[A-Za-z0-9/._-]+$ ]] || die "unexpected home '$(show "$home")' for $worker"
  aw=${LEAD_CLEANUP_AGENT_WORKER:-$repo/scripts/agent-worker.sh}
  [[ $aw == /* ]] || die "LEAD_CLEANUP_AGENT_WORKER must be an absolute path"
  slice=${AGENT_WORKER_SLICE:-dokulab-workers.slice}
  [[ $slice =~ ^[A-Za-z0-9_.]+(-[A-Za-z0-9_.]+)*\.slice$ ]] || die "unexpected slice '$(show "$slice")'"
}
# In a scope of the workers' slice, with agent-worker.sh's prefix (TASK-118: the worker's commands run within its
# budget); then fixed program names, paths only after --, no stdin, no lock descriptor, and from / (not the lead's
# checkout, which the worker cannot read and should not start in). Without the slice, systemd-run fails: refused.
as_worker() {
  (cd / && exec sudo -n systemd-run --quiet --scope --expand-environment=no --slice="$slice" -- \
     sudo -n -u "$worker" -- "$@") </dev/null 8<&- 9>&-
}

workers_part() {
  local json live
  worker_setup

  # what each part finds, as the worker, NUL-separated into files of the lead's: type, device, [mtime,] path
  local root_dev jobs_dev
  list=$(mktemp -d)
  trap 'rm -rf -- "$list"' EXIT
  root_dev=$(as_worker find "$root" -maxdepth 0 -printf '%D') || refuse "the worker cannot read $root"
  as_worker find "$root" -xdev -mindepth 1 -maxdepth 6 \
      \( -path "$root/.*" -prune \) -o \( \( -name .git -o -name node_modules \) -prune \) \
      -o \( -name .venv -printf '%y %D %p\0' -prune \) -o \( -path '*/.local/tofu-check' -printf '%y %D %p\0' -prune \) \
      > "$list/clones" || refuse "the worker could not list $root"
  as_worker find "$root" -xdev -mindepth 1 -maxdepth 1 -name '.verify.*' -printf '%y %D %T@ %p\0' > "$list/verify" \
    || refuse "the worker could not list $root"
  local jobs=$home/.claude/jobs
  : > "$list/jobs"; : > "$list/jobdirs"
  if jobs_dev=$(as_worker find "$jobs" -maxdepth 0 -type d -printf '%D' 2>/dev/null) && [[ -n $jobs_dev ]]; then
    as_worker find "$jobs" -xdev -mindepth 1 -maxdepth 1 -printf '%y %D %p\0' > "$list/jobdirs" \
      || refuse "the worker could not list $jobs"
    as_worker find "$jobs" -xdev -mindepth 2 -maxdepth 2 -name tmp -printf '%y %D %p\0' > "$list/jobs" \
      || refuse "the worker could not list $jobs"
  else
    echo "lead-cleanup: NOTE no jobs directory $jobs"
  fi

  # the sessions, read after the listing: a clone or job with a session that is not finished is kept
  json=$(cd / && "$aw" list </dev/null 2>/dev/null 8<&- 9>&-) || refuse "the session list ($aw list) could not be read: nothing is touched"
  live=$(python3 -I -c '
import json, re, sys
root, slug_re = sys.argv[1], re.compile(r"[a-z0-9][a-z0-9._-]{0,62}\Z")
rows = json.loads(sys.stdin.read())
if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
    raise SystemExit("not a list of sessions")
FINISHED = {"done", "stopped", "failed", "killed", "exited", "completed"}
for r in rows:
    states = [r[k] for k in ("state", "status") if isinstance(r.get(k), str) and r[k]]
    if states and all(s in FINISHED for s in states):
        continue
    state = "/".join(states) or "unknown"
    cwd = r.get("cwd") or ""
    if isinstance(cwd, str) and cwd.startswith(root + "/"):
        slug = cwd[len(root) + 1:].split("/")[0]
        if slug_re.match(slug):
            print("slug", slug, state)
    for k in ("name",):
        if isinstance(r.get(k), str) and slug_re.match(r[k]):
            print("slug", r[k], state)
    ids = {r[k][:8] for k in ("id", "sessionId") if isinstance(r.get(k), str) and re.fullmatch(r"[0-9a-f-]{8,64}", r[k])}
    for job in ids:
        print("job", job, state)
    # a background session (or one of no stated kind) that is not finished must have its job directory
    if r.get("kind") in (None, "background"):
        sid = r.get("sessionId") if isinstance(r.get("sessionId"), str) else r.get("id")
        good = isinstance(sid, str) and re.fullmatch(r"[0-9a-f]{8}([0-9a-f-]{0,56})", sid)
        print("need", sid[:8] if good else "?", state)
' "$root" <<<"$json") || refuse "the session list could not be parsed: nothing is touched"
  local -A live_slug=() live_job=() keep=() job_dir=()
  local kind id state k
  local -a needed=()
  while read -r kind id state; do
    [[ $kind == slug ]] && live_slug[$id]=$state
    [[ $kind == job ]] && live_job[$id]=$state
    [[ $kind == need ]] && needed+=("$id $state")
  done <<<"$live"
  for k in "${keeps[@]}"; do keep[$k]=1; done

  local shape_c='^([a-z0-9][a-z0-9._-]{0,62})/(\.claude/worktrees/[A-Za-z0-9][A-Za-z0-9._-]{0,63}/)?(\.venv|\.local/tofu-check)$'
  local shape_j='^([0-9a-f]{8})/tmp$' shape_v='^\.verify\.[A-Za-z0-9]{4,32}$'
  local e t dev mtime path rel slug size action now
  now=$(date +%s)
  remove() {  # remove <type> <path> <size>: as the worker, a link as a link; sets action
    if ((apply)); then
      if { if [[ $1 == l ]]; then as_worker rm -f -- "$2"; else as_worker rm -rf --one-file-system -- "$2"; fi; }; then
        action=removed; counted "$3"
      else
        action="FAILED: rm as $worker"; failed=1
      fi
    else
      action="would remove"; counted "$3"
    fi
  }
  size_of() { if [[ $1 == l ]]; then echo 0; else as_worker du -sxb -- "$2" 2>/dev/null | cut -f1 || echo '?'; fi; }

  # the clones' caches, decided first: a directory that a kept link (a live clone's .venv) resolves to stays with it
  local -a c_type=() c_path=() c_why=()
  local why
  while IFS= read -r -d '' e; do
    t=${e%% *}; e=${e#* }; dev=${e%% *}; path=${e#* }; rel=${path#"$root"/}
    why=remove
    if [[ $path != "$root"/* || ! $rel =~ $shape_c ]]; then why="not a cache shape"
    else
      slug=${BASH_REMATCH[1]}
      if [[ $dev != "$root_dev" ]]; then why="another filesystem"
      elif [[ $t != d && ! ($t == l && $rel == */.venv) ]]; then why="type $t, not the cache shape"
      elif [[ -n ${keep[$slug]:-} ]]; then why="clone named in --keep"
      elif [[ -n ${live_slug[$slug]:-} ]]; then why="session ${live_slug[$slug]}"
      fi
    fi
    c_type+=("$t") c_path+=("$path") c_why+=("$why")
  done < "$list/clones"
  local -a protected=()
  local target canon i n=${#c_path[@]}
  for ((i = 0; i < n; i++)); do  # where every kept link points, resolved as the worker
    [[ ${c_type[i]} == l && ${c_why[i]} != remove ]] || continue
    target=$(as_worker readlink -e -- "${c_path[i]}" 2>/dev/null) && [[ -n $target ]] && protected+=("$target")
  done
  for ((i = 0; i < n; i++)); do
    path=${c_path[i]} t=${c_type[i]} why=${c_why[i]}
    if [[ $why == remove && $t == d ]] && ((${#protected[@]})); then
      if ! canon=$(as_worker readlink -e -- "$path" 2>/dev/null) || [[ -z $canon ]]; then
        why="could not be resolved"
      else
        for target in "${protected[@]}"; do
          [[ $target == "$canon" || $target == "$canon"/* ]] && { why="a kept link points here"; break; }
        done
      fi
    fi
    case $why in
      remove) ;;
      "not a cache shape"|"type "*) row "$path" "$why" - "kept (reported)"; continue ;;
      *) row "$path" "$why" - kept; continue ;;
    esac
    size=$(size_of "$t" "$path")
    remove "$t" "$path" "$size"
    row "$path" "$([[ $t == l ]] && echo 'a link (its target stays)' || echo 'no live session')" "$size" "$action"
  done

  # the job directories: <8 hex>, the first 8 characters of the session id (read on the workstation, 2026-12-07)
  while IFS= read -r -d '' e; do
    t=${e%% *}; e=${e#* }; path=${e#* }; rel=${path#"$jobs"/}
    if [[ $path == "$jobs"/* && $rel =~ ^[0-9a-f]{8}$ && $t == d ]]; then job_dir[$rel]=1
    else row "$path" "not a job directory" - "kept (reported)"; fi
  done < "$list/jobdirs"
  for e in "${needed[@]}"; do
    id=${e%% *}
    [[ -n ${job_dir[$id]:-} ]] || jobs_refused+="${jobs_refused:+; }a ${e#* } session ($id) has no job directory"
  done
  # finished: the job's own state.json and the session list agree
  job_state() {  # job_state <id>: "ok <state>" or "bad <reason>", from the job's state.json read as the worker
    as_worker head -c 65537 -- "$jobs/$1/state.json" 2>/dev/null | python3 -I -c '
import json, re, sys
data = sys.stdin.buffer.read()
try:
    doc = json.loads(data.decode("utf-8")) if len(data) <= 65536 else None
except ValueError:
    doc = None
if not isinstance(doc, dict):
    print("bad state.json unreadable"); raise SystemExit
sid, state = doc.get("sessionId"), doc.get("state")
if not (isinstance(sid, str) and re.fullmatch(r"[0-9a-f]{8}[0-9a-f-]{0,56}", sid) and sid[:8] == sys.argv[1]):
    print("bad state.json names another session"); raise SystemExit
if not (isinstance(state, str) and re.fullmatch(r"[a-z_-]{1,32}", state)):
    print("bad state.json has no state"); raise SystemExit
print("ok", state)' "$1" || echo "bad state.json unreadable"
  }
  local js
  while IFS= read -r -d '' e; do
    t=${e%% *}; e=${e#* }; dev=${e%% *}; path=${e#* }; rel=${path#"$jobs"/}
    if [[ $path != "$jobs"/* || ! $rel =~ $shape_j ]]; then
      [[ $rel =~ ^[0-9a-f]{8}/ ]] && row "$path" "not a job's tmp" - "kept (reported)"
      continue
    fi
    id=${BASH_REMATCH[1]}
    if [[ -n $jobs_refused ]]; then row "$path" "jobs part refused" - kept; continue; fi
    if [[ $dev != "$jobs_dev" ]]; then row "$path" "another filesystem" - kept; continue; fi
    if [[ $t != d ]]; then row "$path" "type $t, not a directory" - "kept (reported)"; continue; fi
    if [[ -n ${live_job[$id]:-} ]]; then row "$path" "session ${live_job[$id]}" - kept; continue; fi
    js=$(job_state "$id")
    if [[ $js == bad* ]]; then row "$path" "${js#bad }" - "kept (reported)"; continue; fi
    case ${js#ok } in
      done|stopped|failed|killed|exited|completed) ;;
      *) row "$path" "job state ${js#ok }" - kept; continue ;;
    esac
    size=$(size_of d "$path")
    remove d "$path" "$size"
    row "$path" "job ${js#ok }, not live" "$size" "$action"
  done < "$list/jobs"

  while IFS= read -r -d '' e; do
    t=${e%% *}; e=${e#* }; dev=${e%% *}; e=${e#* }; mtime=${e%% *}; path=${e#* }; rel=${path#"$root"/}
    if [[ $path != "$root"/* || ! $rel =~ $shape_v || $t != d ]]; then row "$path" "not a verify directory" - "kept (reported)"; continue; fi
    if [[ $dev != "$root_dev" ]]; then row "$path" "another filesystem" - kept; continue; fi
    # age alone never removes one: nothing ties a verify directory to a session the list could show finished
    size=$(size_of d "$path")
    row "$path" "$( (( now - ${mtime%.*} < 86400 )) && echo 'younger than a day' || echo 'older than a day')" "$size" "kept (reported)"
  done < "$list/verify"
  for k in "${keeps[@]}"; do [[ -d $root/$k || -L $root/$k ]] || echo "lead-cleanup: NOTE --keep $k: no such clone"; done
}

# --- Part 3: whole finished worker clones, removed through agent-worker.sh remove (#585) -------------------------
clones_part() {
  worker_setup
  local lead lead_home repos_root repo_real py structure line now
  lead=$(id -un)
  lead_home=$(getent passwd "$lead" | cut -d: -f6)
  repos_root=${LEAD_CLEANUP_REPOS_ROOT:-$lead_home/repos}
  repos_root=$(cd -- "$repos_root" 2>/dev/null && pwd -P) || repos_root=""  # none: only the checkout itself
  repo_real=$(cd -- "$repo" && pwd -P)
  now=$(date +%s)

  # the independent projects' workspace prefixes, read as the lead from its own checkout (PyYAML: the checkout's .venv)
  py=${LEAD_CLEANUP_PYTHON:-$repo/.venv/bin/python}
  structure=$repo/services/openproject/structure.yaml
  [[ $py == /* && -x $py ]] || refuse "no Python at $(show "$py") (LEAD_CLEANUP_PYTHON) to read the independent projects: nothing is touched"
  line=$("$py" -I -c '
import re, sys, yaml
with open(sys.argv[1], encoding="utf-8") as f:
    data = yaml.safe_load(f)
projects = data.get("independent_projects") if isinstance(data, dict) else None
if not isinstance(projects, dict):
    raise SystemExit("no independent_projects mapping")
for name, project in projects.items():
    ws = project.get("workspaces") if isinstance(project, dict) else None
    if not isinstance(ws, list) or not ws or not all(isinstance(w, str) and re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,62}", w) for w in ws):
        raise SystemExit(f"independent project {name!r}: workspaces must be a non-empty list of slug prefixes")
    print(" ".join(ws))
' "$structure" 2>&1) || refuse "the independent projects of $(show "$structure") could not be read ($(tail -n 1 <<<"$line" | clean)): nothing is touched"
  local -a indep=()
  read -r -a indep <<<"$(tr '\n' ' ' <<<"$line")"
  is_independent() { local p; for p in "${indep[@]}"; do [[ $1 == "$p"* ]] && return 0; done; return 1; }

  # the clones, listed as the worker: type, device, owner, path
  local root_dev
  root_dev=$(as_worker find "$root" -maxdepth 0 -printf '%D') || refuse "the worker cannot read $root"
  list=$(mktemp -d)
  trap 'rm -rf -- "$list"' EXIT
  as_worker find "$root" -mindepth 1 -maxdepth 1 ! -name '.*' -printf '%y %D %u %p\0' > "$list/clones" \
    || refuse "the worker could not list $root"

  # the sessions, read after the listing: "live|done <slug> <job id or ?> <state>" per session and clone, and
  # "unmapped - <job id or ?> <state>" for an unfinished session that maps to no clone (no cwd below the work area, no
  # name that is a slug): its work could be anywhere, so the whole part is refused (as part 2's jobs part is). The
  # fields used, as observed: docs/reference/external/claude-code-2-1-335-cleanupperioddays-and-what-bounds-a-work.md
  sessions_of() {
    local json
    json=$(cd / && "$aw" list </dev/null 2>/dev/null 8<&- 9>&-) || return 1
    python3 -I -c '
import json, re, sys
root, slug_re = sys.argv[1], re.compile(r"[a-z0-9][a-z0-9._-]{0,62}\Z")
# a repository clone <root>/<organization>/<repository> (agent-worker.sh, #643) maps to "<organization>/<repository>":
# accounted for, never "unmapped"; it names no top-level clone, so nothing below is decided by it
repo_re = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,62}\Z")
rows = json.loads(sys.stdin.read())
if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
    raise SystemExit("not a list of sessions")
FINISHED = {"done", "stopped", "failed", "killed", "exited", "completed"}
for r in rows:
    states = [r[k] for k in ("state", "status") if isinstance(r.get(k), str) and r[k]]
    finished = bool(states) and all(s in FINISHED for s in states)
    state = re.sub(r"[^a-z_/-]", "?", "/".join(states) or "unknown")[:40]
    slugs = set()
    cwd = r.get("cwd")
    if isinstance(cwd, str) and cwd.startswith(root + "/"):
        parts = cwd[len(root) + 1:].split("/")
        if slug_re.match(parts[0]):
            slugs.add(parts[0])
        elif len(parts) > 1 and repo_re.match(parts[0]) and repo_re.match(parts[1]):
            slugs.add(parts[0] + "/" + parts[1])
    if isinstance(r.get("name"), str) and slug_re.match(r["name"]):
        slugs.add(r["name"])
    sid = r.get("sessionId") if isinstance(r.get("sessionId"), str) else r.get("id")
    job = sid[:8] if isinstance(sid, str) and re.fullmatch(r"[0-9a-f]{8}[0-9a-f-]{0,56}", sid) else "?"
    for slug in sorted(slugs):
        print("done" if finished else "live", slug, job, state)
    if not slugs and not finished:
        print("unmapped", "-", job, state)
' "$root" <<<"$json"
  }
  local sessions
  sessions=$(sessions_of) || refuse "the session list ($aw list) could not be read or parsed: nothing is touched"
  local -A live=() keep=() jobs_of=() seen=()
  local kind slug id state k
  while read -r kind slug id state; do
    [[ -n $kind ]] || continue
    case $kind in
      live) live[$slug]=${live[$slug]:-$state} ;;
      done) jobs_of[$slug]+="$id " ;;
      unmapped) refuse "an unfinished session ($id, $state) maps to no clone (no cwd in $root, no slug name): nothing is touched" ;;
    esac
  done <<<"$sessions"
  for k in "${keeps[@]}"; do keep[$k]=1; done

  # a finished session's end, from its job's own state.json read as the worker: "ok <epoch>" or "bad <reason>"
  job_end() {
    [[ $1 =~ ^[0-9a-f]{8}$ ]] || { echo "bad no job id"; return; }
    as_worker head -c 65537 -- "$home/.claude/jobs/$1/state.json" 2>/dev/null | python3 -I -c '
import datetime, json, re, sys
data = sys.stdin.buffer.read()
try:
    doc = json.loads(data.decode("utf-8")) if len(data) <= 65536 else None
except ValueError:
    doc = None
if not isinstance(doc, dict):
    print("bad state.json unreadable"); raise SystemExit
sid, state = doc.get("sessionId"), doc.get("state")
if not (isinstance(sid, str) and re.fullmatch(r"[0-9a-f]{8}[0-9a-f-]{0,56}", sid) and sid[:8] == sys.argv[1]):
    print("bad state.json names another session"); raise SystemExit
if state not in ("done", "stopped", "failed", "killed", "exited", "completed"):
    print("bad job state", re.sub(r"[^a-z_-]", "?", str(state))[:32]); raise SystemExit
for key in ("lastTerminalAt", "updatedAt"):
    value = doc.get(key)
    if isinstance(value, str) and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d{1,9})?Z", value):
        when = datetime.datetime.strptime(value[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=datetime.timezone.utc)
        print("ok", int(when.timestamp())); raise SystemExit
print("bad state.json records no end")' "$1" || echo "bad state.json unreadable"
  }
  # git as the worker in its own clone: a clean environment, no fsmonitor or hook, the clone's owner not questioned
  wgit() {
    local d=$1; shift
    as_worker env -i HOME="$home" PATH=/usr/bin:/bin LC_ALL=C \
      git -c core.fsmonitor=false -c core.hooksPath=/dev/null -c 'safe.directory=*' -C "$d" "$@"
  }
  # a source path, accepted only as the lead's checkout or <repos>/<org>/<repo>, the lead's, with a .git directory
  source_ok() {
    local real
    [[ $1 =~ ^/[A-Za-z0-9/._-]+$ ]] || return 1
    real=$(cd -- "$1" 2>/dev/null && pwd -P) || return 1
    [[ $real == "$repo_real" || ( -n $repos_root && ${real%/*/*} == "$repos_root" \
       && ${real#"$repos_root"/} =~ ^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$ ) ]] || return 1
    [[ $real != "$root" && $real != "$root"/* ]] || return 1
    [[ $(stat -c %u -- "$real" 2>/dev/null) == "$(id -u)" && -d $real/.git && ! -L $real/.git ]] || return 1
    printf '%s\n' "$real"
  }
  regenerable() { lw_regenerable "$@"; }  # the shared allowlist (scripts/lead-worktrees.sh)
  only_caches() {  # only_caches <worktree> <dir/>: the directory holds no file outside the caches and the worktrees
    local base=$1 out wp
    local -a prune=(-path "$base/.local/tofu-check") name
    for name in "${lw_cache_names[@]}"; do prune+=(-o -name "$name"); done
    for wp in "${w_path[@]}"; do [[ $wp == "$base" ]] || prune+=(-o -path "$wp"); done
    out=$(as_worker find "$base/${2%/}" -xdev \( "${prune[@]}" \) -prune -o ! -type d -print 2>/dev/null | head -c 4096
          exit "${PIPESTATUS[0]}") || return 1
    [[ -z $out ]]
  }

  judge() {  # judge <slug>: sets why (empty: the clone may go), src and last
    local slug=$1 c=$root/$1 out e newest=0 id end refs obj peeled cdate pcdate ref best=0 bestname="" m f rest
    local cand="" how p rel xy key n=0 skip q count
    local -a tips=() w_path=() w_head=() w_locked=() w_prunable=() not=()
    why="" src="" last=0
    out=$(as_worker find "$c" -mindepth 1 -maxdepth 1 -name .git -printf '%y') || { why="clone unreadable"; return; }
    [[ $out == d ]] || { why="no .git directory (${out:-none})"; return; }
    out=$(as_worker find "$c/.git" -mindepth 1 -maxdepth 1 -name modules -printf x) || { why="its .git cannot be read"; return; }
    [[ -z $out ]] || { why="it has submodules (.git/modules): not judged"; return; }
    # last activity: (a) each listed session's end
    local -a ids=()
    read -r -a ids <<<"${jobs_of[$slug]:-}"
    for id in "${ids[@]}"; do
      end=$(job_end "$id")
      [[ $end == "ok "* ]] || { why="session $id: ${end#bad }: its end is unknown"; return; }
      (( ${end#ok } > newest )) && newest=${end#ok }
    done
    # (b) the clone's Git activity: index and HEAD reflog of the clone and its worktrees, committer dates of its refs
    out=$(as_worker find "$c/.git" -maxdepth 4 \( -path "$c/.git/index" -o -path "$c/.git/logs/HEAD" \
            -o -path "$c/.git/worktrees/*/index" -o -path "$c/.git/worktrees/*/logs/HEAD" \) -type f -printf '%T@\n') \
      || { why="its Git activity cannot be read"; return; }
    for e in $out; do e=${e%.*}; [[ $e =~ ^[0-9]+$ ]] && (( e > newest )) && newest=$e; done
    refs=$(wgit "$c" for-each-ref --format='%(objectname)|%(*objectname)|%(committerdate:unix)|%(*committerdate:unix)|%(refname)' \
           2>/dev/null) || { why="the worker's git cannot list its refs"; return; }
    while IFS='|' read -r obj peeled cdate pcdate ref; do
      [[ -n $obj ]] || continue
      [[ -n $peeled ]] && obj=$peeled
      [[ -n $pcdate ]] && cdate=$pcdate
      [[ $obj =~ ^[0-9a-f]{40}([0-9a-f]{24})?$ ]] || { why="ref $(wshow "$ref"): no object id"; return; }
      tips+=("$obj")
      [[ $cdate =~ ^[0-9]+$ ]] && (( cdate > newest )) && newest=$cdate
    done <<<"$refs"
    (( newest > 0 )) || { why="its last activity cannot be established"; return; }
    last=$newest
    if (( now - last <= days * 86400 )); then
      why="last activity $(( (now - last) / 86400 ))d ago: not more than ${days}d"; return
    fi
    # the lead repository it belongs to: prepare's record (the lead's file), else the clone's own HEAD reflog
    while read -r m f; do
      rest=${f#".source.$slug."}
      [[ $f == ".source.$slug.$rest" && $rest =~ ^[A-Za-z0-9]{6}$ ]] || continue
      m=${m%.*}; [[ $m =~ ^[0-9]+$ ]] && (( m >= best )) && { best=$m; bestname=$f; }
    done < <(as_worker find "$root" -mindepth 1 -maxdepth 1 -type f -user "$lead" -name ".source.$slug.*" -printf '%T@ %f\n' 2>/dev/null)
    if [[ -n $bestname ]]; then
      how=record
      out=$(as_worker head -c 4096 -- "$root/$bestname" 2>/dev/null) || out=""
      cand=$(sed -n '1s/^source //p' <<<"$out")
    else
      how=reflog
      out=$(as_worker head -c 4096 -- "$c/.git/logs/HEAD" 2>/dev/null) || out=""
      out=$(head -n 1 <<<"$out")
      [[ $out == *$'\t'"clone: from "* ]] && cand=${out#*$'\t'clone: from }
    fi
    src=$(source_ok "$cand") || { why="source not established ($how: $(wshow "${cand:-none}"))"; return; }
    # the worktrees: in the clone, not locked; their HEADs count as tips
    local i=-1
    while IFS= read -r -d '' f; do
      case $f in
        "worktree "*) i=$((i + 1)); w_path[i]=${f#worktree }; w_head[i]=""; w_locked[i]=0; w_prunable[i]=0 ;;
        "HEAD "*) ((i >= 0)) && w_head[i]=${f#HEAD } ;;
        locked|"locked "*) ((i >= 0)) && w_locked[i]=1 ;;
        prunable|"prunable "*) ((i >= 0)) && w_prunable[i]=1 ;;
        bare) why="a bare repository"; return ;;
      esac
    done < <(wgit "$c" worktree list --porcelain -z 2>/dev/null)
    { ((i >= 0)) && [[ ${w_path[0]} == "$c" ]]; } || { why="its worktrees cannot be listed"; return; }
    for ((q = 0; q <= i; q++)); do
      p=${w_path[q]}
      if [[ $p != "$c" ]]; then
        rel=${p#"$c"/}
        [[ $p == "$c"/* && $rel =~ ^[A-Za-z0-9._/-]+$ && /$rel/ != */../* && /$rel/ != */./* ]] \
          || { why="a worktree outside the clone or of an unexpected name: $(wshow "$p")"; return; }
      fi
      ((w_locked[q])) && { why="worktree $(wshow "$p") is locked"; return; }
      # a worktree whose directory is gone: its own refs (refs/worktree, refs/bisect) cannot be read from it
      ((w_prunable[q])) && { why="worktree $(wshow "$p") is gone but registered (prune it first)"; return; }
      [[ -z ${w_head[q]} || ${w_head[q]} =~ ^[0-9a-f]{40}([0-9a-f]{24})?$ ]] || { why="worktree $(wshow "$p"): no HEAD id"; return; }
      [[ -n ${w_head[q]} ]] && tips+=("${w_head[q]}")
      ((q == 0)) && continue  # the main worktree's own refs are in the list above
      refs=$(wgit "$p" for-each-ref --format='%(objectname)|%(*objectname)|%(refname)' refs/worktree refs/bisect \
             2>/dev/null) || { why="the worker's git cannot list the refs of worktree $(wshow "$p")"; return; }
      while IFS='|' read -r obj peeled ref; do
        [[ -n $obj ]] || continue
        [[ -n $peeled ]] && obj=$peeled
        [[ $obj =~ ^[0-9a-f]{40}([0-9a-f]{24})?$ ]] || { why="ref $(wshow "$ref") of $(wshow "$p"): no object id"; return; }
        tips+=("$obj")
      done <<<"$refs"
    done
    # every tip contained in the lead repository's main, origin/* or tags, read as the lead
    git_ -C "$src" rev-parse -q --verify 'refs/heads/main^{commit}' >/dev/null && not+=(refs/heads/main)
    count=$(git_ -C "$src" rev-list --count "${tips[@]}" --not "${not[@]}" --remotes=origin --tags 2>/dev/null) \
      || { why="not integrated: a commit $(show "$src") does not have"; return; }
    [[ $count == 0 ]] || { why="not integrated: $count commit(s) not in main, origin/* or tags of $(show "$src")"; return; }
    # every worktree clean but for the regenerable caches
    for ((q = 0; q <= i; q++)); do
      p=${w_path[q]}
      # status speaks for the directory git takes as the worktree: it must be this one (no core.worktree elsewhere)
      out=$(wgit "$p" rev-parse --show-toplevel 2>/dev/null) || { why="no toplevel for $(wshow "$p")"; return; }
      [[ $out == "$p" ]] || { why="worktree $(wshow "$p") has another toplevel ($(wshow "$out"))"; return; }
      # entries status does not show: assume-unchanged (lower-case tag) and skip-worktree (S)
      wgit "$p" ls-files -v -z 2>/dev/null > "$list/files" || { why="the index of $(wshow "$p") cannot be read"; return; }
      # (grep -c reads everything: an early exit of grep -q would end the pipeline with SIGPIPE under pipefail)
      out=$(tr '\0' '\n' < "$list/files" | cut -c1 | grep -c '[a-zS]') || true
      if [[ $out != 0 ]]; then
        why="worktree $(wshow "$p") has assume-unchanged or skip-worktree entries"; return
      fi
      wgit "$p" --no-optional-locks status --porcelain=v1 -z --untracked-files=normal --ignored=traditional \
        2>/dev/null | head -c 1000001 > "$list/status" || { why="status unreadable in $(wshow "$p")"; return; }
      (( $(stat -c %s -- "$list/status") <= 1000000 )) || { why="status of $(wshow "$p") too long"; return; }
      skip=0
      while IFS= read -r -d '' e; do
        if ((skip)); then skip=0; continue; fi
        xy=${e:0:2} key=${e:3}
        [[ ${xy:0:1} == [RC] || ${xy:1:1} == [RC] ]] && skip=1
        if [[ $xy != '??' && $xy != '!!' ]]; then n=$((n + 1)); continue; fi
        regenerable "$key" && continue
        if [[ $key == */ ]] && only_caches "$p" "$key"; then continue; fi
        n=$((n + 1))
      done < "$list/status"
      ((n == 0)) || { why="dirty: $n entr$( ((n == 1)) && echo y || echo ies) in $(wshow "$p")"; return; }
    done
  }

  local e t dev owner path size action st why src last gone
  while IFS= read -r -d '' -u 3 e; do  # the list on fd 3: nothing in the loop reads it from stdin
    t=${e%% *}; e=${e#* }; dev=${e%% *}; e=${e#* }; owner=${e%% *}; path=${e#* }; slug=${path#"$root"/}
    if [[ $path != "$root"/* || ! $slug =~ $slug_re ]]; then row "$path" "not a clone name" - "kept (reported)"; continue; fi
    seen[$slug]=1
    if is_independent "$slug"; then row "$path" "independent project: not ours to judge" - kept; continue; fi
    if [[ $t != d ]]; then row "$path" "type $t, not a clone directory" - "kept (reported)"; continue; fi
    if [[ $dev != "$root_dev" ]]; then row "$path" "another filesystem" - kept; continue; fi
    if [[ -n ${keep[$slug]:-} ]]; then row "$path" "clone named in --keep" - kept; continue; fi
    if [[ -n ${live[$slug]:-} ]]; then row "$path" "session ${live[$slug]}" - kept; continue; fi
    if [[ $owner != "$lead" ]]; then row "$path" "not the lead's directory (owner $owner)" - kept; continue; fi
    judge "$slug"
    if [[ -n $why ]]; then row "$path" "$why" - kept; continue; fi
    size=$(as_worker du -sxb -- "$path" 2>/dev/null | cut -f1) || size='?'
    [[ $size =~ ^[0-9]+$ ]] || size='?'
    st="integrated, clean, ended $(( (now - last) / 86400 ))d ago; of ${src##*/}"
    if ((apply)); then
      if ! sessions=$(sessions_of) || [[ $'\n'$sessions == *$'\n'"live $slug "* || $'\n'$sessions == *$'\n'"unmapped "* ]]; then
        action="kept: the session list, read again, shows a session or is unreadable"
      elif (cd / && "$aw" remove "$slug" </dev/null >/dev/null 2>&1 8<&- 9>&-) \
           && gone=$(as_worker find "$root" -mindepth 1 -maxdepth 1 -name "$slug" -printf x 2>/dev/null) && [[ -z $gone ]]; then
        action=removed; counted "$size"
      else
        action="FAILED: agent-worker.sh remove"; failed=1
      fi
    else
      action="would remove"; counted "$size"
    fi
    row "$path" "$st" "$size" "$action"
  done 3< "$list/clones"
  for k in "${keeps[@]}"; do [[ -n ${seen[$k]:-} ]] || echo "lead-cleanup: NOTE --keep $k: no such clone"; done
}

((json)) && exec 3>&1 1>&2  # --json: the plan alone on stdout, every other line on stderr
((count_only)) || gate_check
if [[ $part == worktrees ]]; then
  ((count_only || json)) || before=$(free_of "$repo")
  worktrees_part
  worktrees_report
  ((count_only || json)) && exit 0
  echo "lead-cleanup: $([[ $apply == 1 ]] && echo removed || echo 'would remove') $count worktree(s) or registration(s), $(human "$total")$([[ $apply == 1 ]] || echo ' (dry run: nothing changed; make lead-cleanup-apply LEAD_CLEANUP_APPROVED=yes removes)')"
  echo "lead-cleanup: free space on $repo: before $(human "${before:-?}"), after $(human "$(free_of "$repo")")"
  ((named_refused)) && echo "lead-cleanup: a name you gave was refused (see REFUSED above)"
  ((failed)) && echo "lead-cleanup: a removal failed (see FAILED and the failed removals above)"
  ((named_refused || failed)) && exit 1
  exit 0
fi
if [[ $part == workers || $part == clones ]]; then where=${AGENT_WORKER_ROOT:-/srv/agent-work}; else where=$repo; fi
before=$(free_of "$where")
case $part in workers) workers_part ;; clones) clones_part ;; *) worktrees_part ;; esac
after=$(free_of "$where")

printf '%-72s  %-44s  %9s  %s\n' WHAT STATE SIZE ACTION
((${#rows[@]})) && printf '%s\n' "${rows[@]}"
echo "lead-cleanup: $([[ $apply == 1 ]] && echo removed || echo 'would remove') $count item(s), $(human "$total")$([[ $apply == 1 ]] || echo ' (dry run: nothing changed; --apply removes)')"
echo "lead-cleanup: free space on $where: before $(human "${before:-?}"), after $(human "${after:-?}")"
((named_refused)) && echo "lead-cleanup: a name you gave was refused (see REFUSED above)"
((failed)) && echo "lead-cleanup: a removal failed (see FAILED above)"
[[ -n $jobs_refused ]] && echo "lead-cleanup: REFUSED the jobs part, every job's tmp kept: $(show "$jobs_refused")"
((named_refused || failed)) && exit 1
[[ -z $jobs_refused ]] || exit 1
exit 0
