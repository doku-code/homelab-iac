#!/usr/bin/env bash
# Remove the lead's finished by-products, dry run by default (TASK-121).
#
#   scripts/lead-cleanup.sh [--apply] [--name <worktree-or-branch>]...   the lead's integration worktrees and branches
#   scripts/lead-cleanup.sh workers [--apply] [--keep <slug>[,<slug>...]] the regenerable caches in the workers' area
#
# Run it in the lead's main checkout (`make lead-cleanup`, `make lead-cleanup-apply LEAD_CLEANUP_APPROVED=yes`).
# Without --apply it only prints what it would do. Both parts hold lead-integrate.sh's lock
# (.local/merge-gate/.integrate.lock, flock) for the whole run: they refuse to start while an integration holds it
# (or it cannot be opened), and an integration started meanwhile stops at its own flock. They also refuse while the
# gate root's lock, if it exists, is held or cannot be opened, or a merge-gate-* unit is active.
#
# Part 1 (default): every worktree directly under .local/integrate/ and every local branch cand/*, integrate/*,
# review/*, gate/*, worker/*. A worktree is removed (`git worktree remove`, never --force) only when it is clean (no
# uncommitted, untracked or ignored entry except a .venv link, which goes first: the link, never its target), not
# locked, and its HEAD is contained in main or the lead names it with --name; a commit git cannot read is "not
# merged", never merged. A directory already gone loses its registration (`git worktree remove` of that path, never
# `git worktree prune`, which would take every missing worktree of the repository). A branch goes with `git branch -d`
# only, only when it is contained in main and no remaining worktree has it checked out.
#
# Part 2 (`workers`, needs `sudo -n -u claude-worker`; part 1 never does): as the worker, never as the lead's own
# process, which does not read the work area,
#   - .venv and .local/tofu-check of a clone <root>/<slug>/ and of its .claude/worktrees/<name>/, for clones with no
#     listed session that is not finished (`scripts/agent-worker.sh list`; unreadable: refused) and not in --keep;
#     exact shapes only, anything else is reported and left; a .venv link is removed as a link, and a directory that
#     a link it keeps resolves to (or into) stays;
#   - <worker home>/.claude/jobs/<id>/tmp of a job whose own state.json (read as the worker, strict JSON, its
#     sessionId starting with <id>) shows a finished state and that the session list does not show live
#     (state.json and timeline.jsonl stay); anything unreadable or mismatched is kept, and the jobs part is refused
#     when a background session the list shows as not finished has no job directory;
#   - <root>/.verify.* directories older than a day.
#   Never on another filesystem (`find -xdev`, the device compared, `rm -rf --one-file-system`).
#
# Exit status: 0 for a dry run or a clean apply; 1 when a name the lead gave was refused (dry run included), a
# removal failed or the jobs part was refused; 2 usage; 3 the whole run refused (gate running, session list unreadable, not the main checkout).
set -euo pipefail
umask 077
export LC_ALL=C

die() { echo "lead-cleanup: $*" >&2; exit "${2:-2}"; }
refuse() { echo "lead-cleanup: REFUSED: $*" >&2; exit 3; }
show() { local s=${1//[[:cntrl:]]/?}; printf '%s' "$s"; }  # a path as printed: control characters as '?'
clean() { LC_ALL=C tr -d '\000-\010\013-\037\177' | LC_ALL=C sed -u ':a; s/\xc2[\x80-\x9f]//g; ta'; }

part=worktrees apply=0 names=() keeps=()
if [[ ${1:-} == workers || ${1:-} == worktrees ]]; then part=$1; shift; fi
while (($#)); do
  case $1 in
    --apply) apply=1 ;;
    --name) [[ $part == worktrees ]] || die "--name is for the worktrees part"; names+=("${2:?--name needs a value}"); shift ;;
    --keep) [[ $part == workers ]] || die "--keep is for the workers part"
            # the whole value, newlines included (read stops at the first one otherwise): each slug is checked below
            IFS=, read -r -d '' -a more < <(printf '%s' "${2:?--keep needs a value}") || true
            keeps+=("${more[@]}"); shift ;;
    -h|--help) sed -n '2,/^set -euo/{/^set -euo/d;s/^# \{0,1\}//;p}' "$0"; exit 0 ;;
    *) die "unknown argument '$(show "$1")' (see --help)" ;;
  esac
  shift
done
slug_re='^[a-z0-9][a-z0-9._-]{0,62}$'
for k in "${keeps[@]}"; do [[ $k =~ $slug_re ]] || die "--keep: '$(show "$k")' is not a slug"; done

git_() { git -c core.fsmonitor=false -c core.hooksPath=/dev/null "$@"; }
repo=$(git_ rev-parse --show-toplevel 2>/dev/null) || refuse "run it in the lead's main checkout"
[[ $(git_ -C "$repo" rev-parse --path-format=absolute --git-dir) == "$(git_ -C "$repo" rev-parse --path-format=absolute --git-common-dir)" ]] \
  || refuse "run it in the lead's main checkout, not in a worktree"
g() { git_ -C "$repo" "$@"; }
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
rows=() total=0 count=0 failed=0 named_refused=0 jobs_refused=""
row() {  # row <what> <state> <bytes|-> <action>
  rows+=("$(printf '%-72s  %-44s  %9s  %s' "$(show "$1")" "$(show "$2")" "$(human "$3")" "$4")")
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

# --- Part 1: the lead's integration worktrees and candidate branches ---------------------------------------------
worktrees_part() {
  local main integrate integrate_real now
  main=$(g rev-parse --verify -q 'refs/heads/main^{commit}') || refuse "no branch main in $repo"
  integrate=$repo/.local/integrate
  integrate_real=$integrate
  [[ -d $integrate && ! -L $integrate ]] && integrate_real=$(cd -- "$integrate" && pwd -P)
  now=$(date +%s)

  # every worktree of the repository: path, HEAD, branch, locked, prunable
  local -a wt_path=() wt_head=() wt_branch=() wt_locked=() wt_prunable=()
  local f i=-1
  while IFS= read -r -d '' f; do
    case $f in
      "worktree "*) i=$((i + 1)); wt_path[i]=${f#worktree }; wt_head[i]=''; wt_branch[i]=''; wt_locked[i]=0; wt_prunable[i]=0 ;;
      "HEAD "*) wt_head[i]=${f#HEAD } ;;
      "branch "*) wt_branch[i]=${f#branch refs/heads/} ;;
      locked|"locked "*) wt_locked[i]=1 ;;
      prunable|"prunable "*) wt_prunable[i]=1 ;;
    esac
  done < <(g worktree list --porcelain -z)

  local -A named=() seen=() checked_out=() removed_wt=()
  local n; for n in "${names[@]}"; do named[$n]=1; done
  for ((i = 0; i < ${#wt_path[@]}; i++)); do
    [[ -n ${wt_branch[i]} ]] && checked_out[${wt_branch[i]}]=${wt_path[i]}
  done

  local path base dirty st entries merged unpushed age size action key
  local -a fields
  for ((i = 0; i < ${#wt_path[@]}; i++)); do
    path=${wt_path[i]}
    [[ ${path%/*} == "$integrate" || ${path%/*} == "$integrate_real" ]] || continue
    base=${path##*/}; seen[$base]=1
    if ((wt_prunable[i])); then
      if ((apply)); then
        if g worktree remove -- "$path" 2>/dev/null; then action=pruned; count=$((count + 1))
        else action="FAILED: git refused the removal"; failed=1; fi
      else
        action="would be pruned"; count=$((count + 1))
      fi
      row "$path" "directory gone" - "$action"; continue
    fi
    # contained in main? an error (a commit git cannot read) is "not merged", never merged
    if [[ -z ${wt_head[i]} ]]; then merged=unknown
    elif g merge-base --is-ancestor "${wt_head[i]}" "$main" 2>/dev/null; then merged=yes
    else rc=$?; if ((rc == 1)); then merged=no; else merged=unknown; fi
    fi
    unpushed=$(g rev-list --count "${wt_head[i]}" --not "$main" --remotes 2>/dev/null) || unpushed='?'
    age=$(( (now - $(stat -c %Y -- "$path" 2>/dev/null || echo "$now")) / 86400 ))
    # dirty: any uncommitted, untracked or ignored entry, except a .venv link
    dirty=0
    neutralize -C "$path"
    if st=$(git_ -C "$path" --no-optional-locks status --porcelain=v1 -z --untracked-files=normal --ignored=traditional 2>/dev/null | tr '\0' '\n' | head -c 1000000; exit "${PIPESTATUS[0]}"); then
      mapfile -t fields <<<"$st"
      entries=0
      local skip=0 e
      for e in "${fields[@]}"; do
        [[ -n $e ]] || continue
        if ((skip)); then skip=0; continue; fi
        [[ ${e:0:1} == [RC] || ${e:1:1} == [RC] ]] && skip=1
        key=${e:3}
        if [[ ($key == .venv || $key == .venv/) && -L $path/.venv ]]; then continue; fi
        entries=$((entries + 1))
      done
      ((entries)) && dirty=$entries
    else
      dirty="status unreadable"
    fi
    size=$(du -sxb -- "$path" 2>/dev/null | cut -f1) || size='?'
    st="merged=$merged unpushed=$unpushed ${age}d"
    [[ ${wt_branch[i]} ]] && st+=" on ${wt_branch[i]}"
    if ((wt_locked[i])); then
      action="kept: locked"
    elif [[ $dirty != 0 ]]; then
      action="kept: dirty ($dirty)"
    elif [[ $merged == yes || -n ${named[$base]:-} ]]; then
      action=remove
    else
      action="kept: not contained in main"
    fi
    if [[ $action == kept:* && -n ${named[$base]:-} ]]; then action="REFUSED (named): ${action#kept: }"; named_refused=1; fi
    if [[ $action == remove ]]; then
      [[ -n ${named[$base]:-} && $merged != yes ]] && st+=" named"
      if ((apply)); then
        if { [[ ! -L $path/.venv ]] || rm -f -- "$path/.venv"; } && g worktree remove -- "$path" 2>/dev/null; then
          action=removed; counted "$size"; removed_wt[$path]=1
        else
          action="FAILED: git refused the removal"; failed=1
        fi
      else
        action="would remove"; counted "$size"; removed_wt[$path]=1
      fi
    fi
    row "$path" "$st" "$size" "$action"
  done
  # entries of .local/integrate that git does not know as worktrees
  if [[ -d $integrate && ! -L $integrate ]]; then
    while IFS= read -r -d '' path; do
      base=${path##*/}
      [[ -n ${seen[$base]:-} ]] && continue
      seen[$base]=1
      row "$path" "not a registered worktree" - "kept"
      [[ -n ${named[$base]:-} ]] && { rows[-1]+=" (REFUSED, named)"; named_refused=1; }
    done < <(find "$integrate" -mindepth 1 -maxdepth 1 -print0)
  fi

  # candidate branches
  local name sha when holder
  while IFS=$'\t' read -r name sha when; do
    seen[$name]=1
    if g merge-base --is-ancestor "$sha" "$main" 2>/dev/null; then merged=yes
    else rc=$?; if ((rc == 1)); then merged=no; else merged=unknown; fi
    fi
    unpushed=$(g rev-list --count "$sha" --not "$main" --remotes 2>/dev/null) || unpushed='?'
    st="merged=$merged unpushed=$unpushed $(( (now - when) / 86400 ))d"
    holder=${checked_out[$name]:-}
    if [[ -n $holder && -z ${removed_wt[$holder]:-} ]]; then
      action="kept: checked out in $(show "$holder")"
    elif [[ $merged != yes ]]; then
      action="kept: not contained in main (-d only)"
    elif ((apply)); then
      if g branch -q -d -- "$name" 2>/dev/null; then action=deleted; count=$((count + 1))
      else action="FAILED: git branch -d refused"; failed=1; fi
    else
      action="would delete (-d)"; count=$((count + 1))
    fi
    if [[ $action == kept:* && -n ${named[$name]:-} ]]; then action="REFUSED (named): ${action#kept: }"; named_refused=1; fi
    row "branch $name" "$st" - "$action"
  # lstrip=2, not :short, which gives heads/cand/x when a tag or remote ref has the same name
  done < <(g for-each-ref --format='%(refname:lstrip=2)%09%(objectname)%09%(committerdate:unix)' \
             refs/heads/cand/ refs/heads/integrate/ refs/heads/review/ refs/heads/gate/ refs/heads/worker/)
  # the branch of a removed worktree outside those prefixes: -d, merged only, never main
  for ((i = 0; i < ${#wt_path[@]}; i++)); do
    name=${wt_branch[i]}
    [[ -n $name && -z ${seen[$name]:-} && $name != main && -n ${removed_wt[${wt_path[i]}]:-} ]] || continue
    seen[$name]=1
    if g merge-base --is-ancestor "refs/heads/$name" "$main" 2>/dev/null; then
      if ((apply)); then
        if g branch -q -d -- "$name" 2>/dev/null; then action=deleted; else action="FAILED: git branch -d refused"; failed=1; fi
      else action="would delete (-d)"; fi
      count=$((count + 1))
    else
      action="kept: not contained in main (-d only)"
    fi
    row "branch $name" "of a removed worktree" - "$action"
  done
  for n in "${names[@]}"; do
    [[ -n ${seen[$n]:-} ]] || { row "$n" "named, not found" - "REFUSED (named)"; named_refused=1; }
  done
}

# --- Part 2: regenerable caches in the workers' area, removed as the worker --------------------------------------
workers_part() {
  local worker=${AGENT_WORKER_USER:-claude-worker} root=${AGENT_WORKER_ROOT:-/srv/agent-work} home json live
  [[ $worker =~ ^[a-z_][a-z0-9_-]{0,31}$ ]] || die "unexpected worker account '$(show "$worker")'"
  [[ $root =~ ^/[A-Za-z0-9/._-]+$ && $root != */ ]] || die "unexpected work area '$(show "$root")'"
  home=${LEAD_CLEANUP_WORKER_HOME:-$(getent passwd "$worker" | cut -d: -f6)}
  [[ $home =~ ^/[A-Za-z0-9/._-]+$ ]] || die "unexpected home '$(show "$home")' for $worker"
  local aw=${LEAD_CLEANUP_AGENT_WORKER:-$repo/scripts/agent-worker.sh}
  [[ $aw == /* ]] || die "LEAD_CLEANUP_AGENT_WORKER must be an absolute path"
  # fixed program names, paths only after --, no lock descriptor, and from / (not the lead's checkout, which the
  # worker cannot read and should not start in)
  as_worker() { (cd / && exec sudo -n -u "$worker" -- "$@") 8<&- 9>&-; }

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
  json=$(cd / && "$aw" list 2>/dev/null 8<&- 9>&-) || refuse "the session list ($aw list) could not be read: nothing is touched"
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
    if (( now - ${mtime%.*} < 86400 )); then row "$path" "younger than a day" - kept; continue; fi
    size=$(size_of d "$path")
    remove d "$path" "$size"
    row "$path" "older than a day" "$size" "$action"
  done < "$list/verify"
  for k in "${keeps[@]}"; do [[ -d $root/$k || -L $root/$k ]] || echo "lead-cleanup: NOTE --keep $k: no such clone"; done
}

gate_check
if [[ $part == workers ]]; then where=${AGENT_WORKER_ROOT:-/srv/agent-work}; else where=$repo; fi
before=$(free_of "$where")
if [[ $part == workers ]]; then workers_part; else worktrees_part; fi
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
