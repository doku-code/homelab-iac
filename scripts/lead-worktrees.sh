# shellcheck shell=bash
# The lifecycle of the lead's secondary worktrees (work package 590): one implementation, sourced (never run) by
# scripts/lead-cleanup.sh (its worktrees part, the cycle's count) and scripts/lead-integrate.sh (the record and the
# checked release of its own worktree, the release of earlier runs' worktrees at its start, and `prepare`). The caller
# defines neutralize() (the drivers' overrides, the same text in both scripts) and holds lead-integrate.sh's lock
# whenever it removes or records a release; this file takes no lock and changes nothing on its own.
#
# The record: .local/merge-gate/worktrees.tsv, one line per event, appended in a single write (O_APPEND, one line far
# below PIPE_BUF), tab-separated: time (epoch), path, state, purpose, ref, base, commit, work package, pid; `-` for
# none. States: running and prepared (a creation: a new generation of that path), integrated, failed: <step>,
# interrupted, released, release-failed: <error>, gone (a record whose worktree no longer exists, closed). The newest
# line of a path is its state. Malformed lines are counted and ignored. A path with a control character is never
# recorded (the release still happens; the run says so).
#
# A worktree is releasable only when every check holds; the first that fails is its reason:
#   registered by `git worktree list --porcelain` for this repository; not in a protected area; its directory present
#   and its registered path its real path (no symbolic link on the way); not locked; no process with its cwd or an
#   open file in it (/proc; a process of the lead's own account that cannot be read: kept, the check is incomplete);
#   its own toplevel, its admin directory this repository's; no merge, rebase, cherry-pick, revert, bisect, sequencer or
#   index lock in progress; no assume-unchanged or skip-worktree entry; no tracked modification; no untracked entry
#   (except a .venv link, which goes first, as a link); no ignored entry outside the regenerable caches (lw_regenerable,
#   the allowlist the clones part uses; .terraform excluded here: backend state can live there);
#   and its HEAD integrated or preserved (lw_content): `merged` (an ancestor of main); `gate-merge` (a merge commit the
#   gate made, by its record, or that git's own merge of its parents reproduces exactly, whose other commits qualify);
#   `patch-equivalent` (each commit that removal would leave unreachable has its patch in main, `git cherry`, or the
#   whole range does: a squash); `kept-by-ref <ref>` (each such commit is reachable from a branch, tag or remote-tracking
#   ref, which this tooling never deletes unless it is merged). A gate candidate whose own commits are kept only by a
#   ref (superseded) is releasable only when a later candidate of the same work package, by the record, is in main;
#   without a record it is `unclassified`. A retention delay (lw_days) then holds back a worktree the gate kept after a
#   failure or interruption, a prepared review worktree, and a `kept-by-ref` one, counted from the later of its record
#   and its last Git activity; `--name` waives the delay and nothing else.
lw_cache_names=(.venv __pycache__ .pytest_cache .terraform node_modules)
# Never looked into: the bootstrap and recovery material and the operator's state; a worktree registered inside one is
# listed as "protected", nothing else.
lw_protected=(.local/pbs .local/recovery .local/rehearsal .local/postgresql-backups .local/media-backups .local/audit
              .local/disposable .local/secret-store)
lw_days=${lw_days:-3}

lw_git() { git -c core.fsmonitor=false -c core.hooksPath=/dev/null "$@"; }
lw_show() { local s=${1//[[:cntrl:]]/?}; printf '%s' "$s"; }

# The regenerable caches (shared with lead-cleanup.sh's clones part): a path relative to a worktree.
lw_regenerable() {
  local p=${1%/}
  case "/$p/" in */.venv/*|*/__pycache__/*|*/.pytest_cache/*|*/.terraform/*|*/node_modules/*) return 0 ;; esac
  [[ $p == .local/tofu-check || $p == .local/tofu-check/* ]]
}

# An ignored directory that holds nothing but caches (the clones part's only_caches, here as the lead): file names only,
# never into a .local, a .terraform or anything named like state; any of them, or an error, and it is not "only caches".
lw_only_caches() {  # lw_only_caches <worktree> <dir/>
  local d=${2%/} out name
  local -a prune=()
  case "/$d/" in */.local/*|*/.terraform/*) return 1 ;; esac
  for name in "${lw_cache_names[@]}"; do [[ $name == .terraform ]] || prune+=(-name "$name" -o); done
  out=$(find "$1/$d" -xdev \( -name .local -o -name .terraform -o -name '*.tfstate*' -o -name '*.tfplan' \) -print -prune \
          -o \( "${prune[@]}" -false \) -prune -o ! -type d -print 2>/dev/null | head -c 4096; exit "${PIPESTATUS[0]}") || return 1
  [[ -z $out ]]
}

lw_init() {  # lw_init <repo>: the repository, its common directory, main, the record's path
  lw_repo=$1
  lw_common=$(lw_git -C "$lw_repo" rev-parse --path-format=absolute --git-common-dir) || return 1
  lw_main=$(lw_git -C "$lw_repo" rev-parse --verify -q 'refs/heads/main^{commit}') || return 1
  lw_records=$lw_repo/.local/merge-gate/worktrees.tsv
  lw_now=$(date +%s)
  declare -gA lw_named=()
}

lw_text() {  # a record field: no control character, at most 200 bytes, '-' when empty
  local s=${1//[[:cntrl:]]/}
  s=${s:0:200}
  printf '%s' "${s:--}"
}
lw_record() {  # lw_record <path> <state> [purpose ref base commit wp pid]: one line, appended in one write
  local path=$1 line
  if [[ $path != /* || $path == *[[:cntrl:]]* ]]; then
    echo "lead-worktrees: NOTE $(lw_show "$path"): a path with a control character is not recorded"; return 1
  fi
  line=$(printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s' "$(date +%s)" "$path" "$(lw_text "$2")" "$(lw_text "${3:-}")" \
         "$(lw_text "${4:-}")" "$(lw_text "${5:-}")" "$(lw_text "${6:-}")" "$(lw_text "${7:-}")" "$(lw_text "${8:-}")")
  (( ${#line} < 3800 )) || { echo "lead-worktrees: NOTE $(lw_show "$path"): record line too long, not recorded"; return 1; }
  [[ ! -L $lw_records ]] || { echo "lead-worktrees: NOTE $lw_records is a link: nothing recorded"; return 1; }
  mkdir -p -- "${lw_records%/*}" && printf '%s\n' "$line" >> "$lw_records"
}
# The work package a ref or message names: #N, wp-N or wp/N
lw_wp_of() {
  local s
  for s in "$@"; do
    if [[ $s =~ (^|[^A-Za-z0-9])wp[-/]([0-9]{1,6})([^0-9]|$) ]]; then printf '%s' "$((10#${BASH_REMATCH[2]}))"; return; fi
    if [[ $s =~ \#([0-9]{1,6})([^0-9]|$) ]]; then printf '%s' "$((10#${BASH_REMATCH[1]}))"; return; fi
  done
  printf -- -
}

# Fold the record by path (the newest generation of each): lw_r_<field>[path]; lw_r_ints holds "wp time commit" of every
# integrated gate run; lw_r_malformed the count of ignored lines.
lw_load_records() {
  declare -gA lw_r_state=() lw_r_time=() lw_r_created=() lw_r_purpose=() lw_r_ref=() lw_r_base=() lw_r_commits=() \
              lw_r_wp=() lw_r_pid=() lw_r_error=()
  declare -ga lw_r_ints=() lw_r_paths=()
  lw_r_malformed=0
  [[ -f $lw_records && ! -L $lw_records ]] || return 0
  local when path state purpose ref base commit wp pid extra
  while IFS=$'\t' read -r when path state purpose ref base commit wp pid extra; do
    if [[ -n $extra || ! $when =~ ^[0-9]{1,12}$ || $path != /* \
          || ! $state =~ ^(running|prepared|integrated|interrupted|released|gone|failed:\ .*|release-failed:\ .*)$ \
          || ! $purpose =~ ^(candidate|review|-)$ || ! $base =~ ^(-|[0-9a-f]{40}([0-9a-f]{24})?)$ \
          || ! $commit =~ ^(-|[0-9a-f]{40}([0-9a-f]{24})?)$ || ! $wp =~ ^(-|[0-9]{1,6})$ || ! $pid =~ ^(-|[0-9]{1,9})$ ]]; then
      lw_r_malformed=$((lw_r_malformed + 1)); continue
    fi
    if [[ $state == running || $state == prepared || -z ${lw_r_state[$path]+x} ]]; then
      [[ -n ${lw_r_state[$path]+x} ]] || lw_r_paths+=("$path")
      lw_r_created[$path]=$when lw_r_purpose[$path]=$purpose lw_r_ref[$path]=$ref lw_r_base[$path]=$base
      lw_r_wp[$path]=$wp lw_r_pid[$path]=$pid lw_r_commits[$path]="" lw_r_error[$path]=""
    fi
    lw_r_state[$path]=$state lw_r_time[$path]=$when
    [[ $commit == - ]] || lw_r_commits[$path]+=" $commit"
    [[ $wp == - || ${lw_r_wp[$path]} != - ]] || lw_r_wp[$path]=$wp
    case $state in
      release-failed:*) lw_r_error[$path]=${state#release-failed: } ;;
      released) lw_r_error[$path]="" ;;
      integrated) if [[ ${lw_r_wp[$path]} != - && $commit != - ]]; then lw_r_ints+=("${lw_r_wp[$path]} $when $commit $path"); fi ;;
    esac
  done < "$lw_records"
  return 0
}

# The repository's secondary worktrees: lw_w_<field>[i]
lw_list_worktrees() {
  declare -ga lw_w_path=() lw_w_head=() lw_w_branch=() lw_w_locked=() lw_w_prunable=()
  local f i=-1 n=-1
  while IFS= read -r -d '' f; do
    case $f in
      "worktree "*) n=$((n + 1)); ((n == 0)) && continue
                    i=$((i + 1)); lw_w_path[i]=${f#worktree }; lw_w_head[i]=''; lw_w_branch[i]=''; lw_w_locked[i]=0; lw_w_prunable[i]=0 ;;
      "HEAD "*) ((i >= 0 && n > 0)) && lw_w_head[i]=${f#HEAD } ;;
      "branch "*) ((i >= 0 && n > 0)) && lw_w_branch[i]=${f#branch refs/heads/} ;;
      locked|"locked "*) ((i >= 0 && n > 0)) && lw_w_locked[i]=1 ;;
      prunable|"prunable "*) ((i >= 0 && n > 0)) && lw_w_prunable[i]=1 ;;
    esac
  done < <(lw_git -C "$lw_repo" worktree list --porcelain -z)
  return 0
}

# Processes with their cwd, root or an open file at or below one of the paths: lw_busy[path]="pid <n> (<what>)";
# lw_proc_incomplete names a process of the lead's own account that could not be read (then nothing is "free").
lw_scan_processes() {  # lw_scan_processes <path>...
  declare -gA lw_busy=()
  lw_proc_incomplete=""
  (($#)) || return 0
  local -a paths=("$@")
  local line idx pid what
  while IFS= read -r line; do
    read -r idx pid what <<<"$line"
    if [[ $idx == incomplete ]]; then lw_proc_incomplete="process $pid ($(lw_show "$what")) of this account could not be read"; continue; fi
    [[ $idx =~ ^[0-9]+$ && -n ${paths[idx]+x} ]] || continue
    [[ -n ${lw_busy[${paths[idx]}]:-} ]] || lw_busy[${paths[idx]}]="pid $pid ($what)"
  done < <(printf '%s\0' "${paths[@]}" | python3 -I -c '
import os, sys
paths = [p for p in sys.stdin.buffer.read().split(b"\0") if p]
me, own = os.getuid(), os.getpid()
def hit(target):
    for i, p in enumerate(paths):
        if target == p or target.startswith(p + b"/"):
            return i
    return None
def comm(base):  # the name of a process whose links cannot be read (a non-dumpable one, such as an ssh-agent)
    try:
        with open(base + b"/comm", "rb") as handle:
            return "".join(c if c.isalnum() or c in "._-" else "?" for c in handle.read(32).decode("ascii", "replace").strip()) or "?"
    except OSError:
        return "?"
for pid in os.listdir(b"/proc"):
    if not pid.isdigit() or int(pid) == own:
        continue
    base = b"/proc/" + pid
    try:
        uid = os.stat(base).st_uid
        links = [("cwd", os.readlink(base + b"/cwd")), ("root", os.readlink(base + b"/root"))]
        fds = os.listdir(base + b"/fd")
    except FileNotFoundError:
        continue  # ended meanwhile
    except PermissionError:
        if uid == me:
            print("incomplete", pid.decode(), comm(base))
        continue  # another account: it cannot reach the lead'"'"'s checkout
    for fd in fds:
        try:
            links.append(("open file", os.readlink(base + b"/fd/" + fd)))
        except FileNotFoundError:
            pass
        except PermissionError:
            if uid == me:
                print("incomplete", pid.decode(), comm(base))
    for what, target in links:
        i = hit(target)
        if i is not None:
            print(i, pid.decode(), what)
            break
')
  return 0
}

# The state of the checkout of a worktree (its directory present): lw_why empty when it is clean but for the caches.
lw_gitdir=""
lw_status() {  # lw_status <path>
  local p=$1 out gd e xy key tracked=0 untracked=0 ignored=0 first="" skip=0 op
  lw_why="" lw_gitdir=""
  neutralize -C "$p"
  out=$(lw_git -C "$p" rev-parse --show-toplevel 2>/dev/null) || { lw_why="no toplevel"; return; }
  [[ $out == "$p" ]] || { lw_why="another toplevel ($(lw_show "$out"))"; return; }
  out=$(lw_git -C "$p" rev-parse --path-format=absolute --git-common-dir 2>/dev/null) || { lw_why="no git directory"; return; }
  [[ $out == "$lw_common" ]] || { lw_why="a worktree of another repository ($(lw_show "$out"))"; return; }
  gd=$(lw_git -C "$p" rev-parse --absolute-git-dir 2>/dev/null) || { lw_why="no admin directory"; return; }
  [[ $gd == "$lw_common/worktrees/"* && ${gd#"$lw_common/worktrees/"} != */* ]] || { lw_why="admin directory $(lw_show "$gd") is not this repository's"; return; }
  lw_gitdir=$gd
  for op in MERGE_HEAD REBASE_HEAD CHERRY_PICK_HEAD REVERT_HEAD BISECT_LOG rebase-merge rebase-apply sequencer index.lock; do
    [[ -e $gd/$op || -L $gd/$op ]] && { lw_why="operation in progress ($op)"; return; }
  done
  out=$(lw_git -C "$p" ls-files -v -z 2>/dev/null | tr '\0' '\n' | cut -c1 | grep -c '[a-zS]'; exit "${PIPESTATUS[0]}") \
    || { lw_why="index unreadable"; return; }
  [[ $out == 0 ]] || { lw_why="assume-unchanged or skip-worktree entries"; return; }
  # NUL-separated entries, then the status's exit code as the last one (a variable cannot hold the NULs)
  local -a entries=()
  # (inside an `if`: the subshell inherits errexit, which would end it before the exit code is written)
  mapfile -d '' -t entries < <(if lw_git -C "$p" --no-optional-locks status --porcelain=v1 -z --untracked-files=normal \
                                   --ignored=traditional 2>/dev/null; then printf 'rc=0\0'; else printf 'rc=%s\0' "$?"; fi \
                                 | head -c 1000000)
  ((${#entries[@]})) && [[ ${entries[-1]} == rc=* ]] || { lw_why="status too long"; return; }
  [[ ${entries[-1]} == rc=0 ]] || { lw_why="status unreadable"; return; }
  unset 'entries[-1]'
  for e in "${entries[@]}"; do
    [[ -n $e ]] || continue
    if ((skip)); then skip=0; continue; fi
    xy=${e:0:2} key=${e:3}
    [[ ${xy:0:1} == [RC] || ${xy:1:1} == [RC] ]] && skip=1
    if [[ ($key == .venv || $key == .venv/) && -L $p/.venv ]]; then continue; fi  # a link: removed as a link
    case $xy in
      '??') untracked=$((untracked + 1)) ;;
      '!!') if lw_regenerable "$key" && [[ /$key/ != */.terraform/* ]]; then continue; fi
            if [[ $key == */ ]] && lw_only_caches "$p" "$key"; then continue; fi
            ignored=$((ignored + 1)); [[ -n $first ]] || first=$key ;;
      *) tracked=$((tracked + 1)) ;;
    esac
  done
  if ((tracked)); then lw_why="tracked modification ($tracked)"
  elif ((untracked)); then lw_why="untracked entries ($untracked)"
  elif ((ignored)); then lw_why="ignored entries outside the caches ($ignored: $(lw_show "$first")$( ((ignored > 1)) && echo ', ...'))"
  fi
  return 0
}

# Is the commit a merge the gate made (by the record) or one git's merge of its parents reproduces exactly?
lw_merge_ok() {  # lw_merge_ok <commit> <recorded commits>: sets lw_merge_how
  local c=$1 parents tree want
  lw_merge_how=""
  if [[ " $2 " == *" $c "* ]]; then lw_merge_how=recorded; return 0; fi
  read -r -a parents <<<"$(lw_git -C "$lw_repo" rev-list --parents -n 1 "$c" 2>/dev/null)" || return 1
  (( ${#parents[@]} == 3 )) || return 1
  tree=$(lw_git -C "$lw_repo" rev-parse --verify -q "$c^{tree}") || return 1
  want=$(lw_git -C "$lw_repo" merge-tree --write-tree --no-messages "${parents[1]}" "${parents[2]}" 2>/dev/null | head -n 1) || return 1
  [[ $want == "$tree" ]] && lw_merge_how=reproducible
}

# Integrated or preserved (see the header): lw_class releasable|kept|unclassified, lw_rule, lw_why
lw_content() {  # lw_content <path> <head>
  local path=$1 head=$2 rc orphans unique c minus bad=0 n nparents kc ref recorded="" purpose=- wp=- merge_head=0 i
  local mb squash main_ids
  lw_class=kept lw_rule="" lw_why=""
  [[ -n ${lw_r_state[$path]+x} ]] && { recorded=${lw_r_commits[$path]} purpose=${lw_r_purpose[$path]} wp=${lw_r_wp[$path]}; }
  if [[ ! $head =~ ^[0-9a-f]{40}([0-9a-f]{24})?$ ]] || ! lw_git -C "$lw_repo" cat-file -e "$head^{commit}" 2>/dev/null; then
    lw_why="HEAD unreadable"; return
  fi
  if lw_git -C "$lw_repo" merge-base --is-ancestor "$head" "$lw_main" 2>/dev/null; then lw_class=releasable lw_rule=merged; return
  else rc=$?; ((rc == 1)) || { lw_why="ancestry unknown"; return; }
  fi
  # what removal would leave unreachable: neither in main nor on a branch, tag or remote-tracking ref
  orphans=$(lw_git -C "$lw_repo" rev-list "$head" --not "$lw_main" --branches --tags --remotes 2>/dev/null) \
    || { lw_why="reachability unknown"; return; }
  unique=$(lw_git -C "$lw_repo" rev-list --count "$head" --not "$lw_main" 2>/dev/null) || { lw_why="reachability unknown"; return; }
  if [[ -n $orphans ]]; then
    minus=$(lw_git -C "$lw_repo" cherry "$lw_main" "$head" 2>/dev/null | sed -n 's/^- //p') || minus=""
    for c in $orphans; do
      n=$(lw_git -C "$lw_repo" rev-list --parents -n 1 "$c" 2>/dev/null | wc -w) || n=0
      nparents=$((n - 1))
      if ((nparents >= 2)); then
        lw_merge_ok "$c" "$recorded" || bad=$((bad + 1))
        [[ $c == "$head" ]] && merge_head=1
      elif ! grep -qxF -- "$c" <<<"$minus"; then
        bad=$((bad + 1))
      fi
    done
    if ((bad)); then  # a squash: the whole range's patch is one commit of main
      mb=$(lw_git -C "$lw_repo" merge-base "$lw_main" "$head" 2>/dev/null) || mb=""
      if [[ -n $mb ]]; then
        squash=$(lw_git -C "$lw_repo" diff --no-color --no-ext-diff --no-textconv --no-renames --full-index "$mb" "$head" \
                   2>/dev/null | git patch-id --stable | cut -d' ' -f1)
        main_ids=$(lw_git -C "$lw_repo" log -p --no-color --no-ext-diff --no-textconv --no-renames --full-index --no-merges \
                     "$mb..$lw_main" 2>/dev/null | git patch-id --stable | cut -d' ' -f1)
        [[ -n $squash ]] && grep -qxF -- "$squash" <<<"$main_ids" && bad=0
      fi
    fi
    if ((bad)); then
      lw_why="not integrated: $bad commit(s) neither in main, nor kept by a ref, nor patch-equivalent"; return
    fi
  fi
  n=$(wc -w <<<"$orphans")
  if (( unique > n )); then  # some commits only a ref keeps
    kc=$(lw_git -C "$lw_repo" rev-list "$head" --not "$lw_main" 2>/dev/null | grep -vxF -f <(printf '%s\n' $orphans x) | head -n 1)
    ref=$(lw_git -C "$lw_repo" for-each-ref --contains "$kc" --count=1 --format='%(refname)' refs/heads refs/tags refs/remotes 2>/dev/null)
    [[ -n $ref ]] || { lw_why="a commit is kept by no ref"; return; }
    if [[ $purpose == candidate || ( -z $recorded && $merge_head == 1 ) ]]; then
      if [[ -z ${lw_r_state[$path]+x} ]]; then
        lw_class=unclassified lw_why="superseded candidate?, preserved by $(lw_show "$ref"), no record"; return
      fi
      if [[ $wp != - ]]; then
        local int iwp iwhen icommit ipath
        for int in "${lw_r_ints[@]}"; do
          read -r iwp iwhen icommit ipath <<<"$int"
          [[ $iwp == "$wp" && $ipath != "$path" ]] && (( iwhen > ${lw_r_created[$path]} )) || continue
          lw_git -C "$lw_repo" merge-base --is-ancestor "$icommit" "$lw_main" 2>/dev/null || continue
          lw_class=releasable lw_rule="kept-by-ref $(lw_show "$ref")"; return
        done
      fi
      lw_why="superseded, preserved by $(lw_show "$ref")"; return
    fi
    lw_class=releasable lw_rule="kept-by-ref $(lw_show "$ref")"; return
  fi
  if ((merge_head)); then lw_class=releasable lw_rule=gate-merge; else lw_class=releasable lw_rule=patch-equivalent; fi
}

# Everything about worktree i (lw_list_worktrees, lw_load_records and lw_scan_processes first): lw_class one of active,
# releasable, kept, unclassified, registration (its directory is gone), protected; lw_rule, lw_why, lw_group, lw_checks.
lw_assess() {  # lw_assess <i>
  local i=$1 path real p base when act t state
  path=${lw_w_path[i]} base=${path##*/}
  lw_class=kept lw_rule="" lw_why="" lw_checks="registered" lw_delayed=0
  case $path in
    "$lw_repo/.local/integrate/"*) lw_group=integrate ;;
    "$lw_repo/"*) lw_group=checkout ;;
    *) lw_group="outside ${path%/*}" ;;
  esac
  for p in "${lw_protected[@]}"; do
    if [[ $path == "$lw_repo/$p" || $path == "$lw_repo/$p/"* ]]; then lw_class=protected lw_why="in $p: not examined by design"; return; fi
  done
  if ((lw_w_prunable[i])) || [[ ! -e $path && ! -L $path ]]; then
    # its HEAD would be left unreachable with the registration: the same content rules decide (lw_rule kept when met)
    lw_content "$path" "${lw_w_head[i]}"
    if [[ $lw_class == releasable ]]; then lw_why="registration without directory"
    else lw_why="registration without directory; HEAD not preserved: $lw_why" lw_rule=""; fi
    lw_class=registration
    return 0
  fi
  real=$(realpath -e -- "$path" 2>/dev/null) || real=""
  [[ $real == "$path" && -d $path && ! -L $path ]] || { lw_why="path through a symbolic link or not a directory"; return; }
  lw_checks+=",path"
  ((lw_w_locked[i] == 0)) || { lw_why="locked"; return; }
  lw_checks+=",not-locked"
  state=${lw_r_state[$path]:-}
  if [[ -n ${lw_busy[$path]:-} ]]; then lw_class=active lw_why="in use: ${lw_busy[$path]}"; return; fi
  [[ -z $lw_proc_incomplete ]] || { lw_why="process check incomplete: $lw_proc_incomplete"; return; }
  lw_checks+=",no-process"
  lw_status "$path"
  [[ -z $lw_why ]] || return 0
  lw_checks+=",clean"
  lw_content "$path" "${lw_w_head[i]}"
  [[ $lw_class == releasable ]] || return 0
  lw_checks+=",${lw_rule%% *}"
  # the retention delay: a failure or interruption the gate kept, a prepared worktree, a worktree not integrated
  if [[ $state == failed:* || $state == interrupted || $state == running || $state == prepared \
        || ${lw_r_purpose[$path]:-} == review || $lw_rule == kept-by-ref* ]]; then
    when=${lw_r_time[$path]:-0}
    [[ $state == release-failed:* || $state == integrated ]] && when=0
    for t in "$lw_gitdir/index" "$lw_gitdir/HEAD" "$lw_gitdir/logs/HEAD"; do
      act=$(stat -c %Y -- "$t" 2>/dev/null) || continue
      (( act > when )) && when=$act
    done
    if (( lw_now - when < lw_days * 86400 )) && [[ -z ${lw_named[$path]:-}${lw_named[$base]:-} ]]; then
      lw_delayed=1 lw_class=kept
      lw_why="retention: $(( (lw_days * 86400 - (lw_now - when) + 3599) / 3600 ))h left of ${lw_days}d ($lw_rule)"
      return
    fi
  fi
  lw_checks+=",retention"
}

# Remove one releasable worktree (the caller holds the lock and assessed it just before): the process check and the
# status again, the .venv link, then `git worktree remove` without --force; recorded either way. Sets lw_error.
lw_release() {  # lw_release <path> <head>
  local path=$1 err
  lw_error=""
  lw_scan_processes "$path"
  if [[ -n ${lw_busy[$path]:-} ]]; then lw_error="in use: ${lw_busy[$path]}"
  elif [[ -n $lw_proc_incomplete ]]; then lw_error="process check incomplete"
  else
    lw_status "$path"
    if [[ -n $lw_why ]]; then lw_error=$lw_why
    elif [[ -L $path/.venv ]] && ! rm -f -- "$path/.venv"; then lw_error="the .venv link could not be removed"
    elif ! err=$(lw_git -C "$lw_repo" worktree remove -- "$path" 2>&1); then
      err=${err//[[:cntrl:]]/ }; lw_error="git worktree remove: ${err:0:160}"
    fi
  fi
  if [[ -n $lw_error ]]; then lw_record "$path" "release-failed: $lw_error" - - - "$2" || true; return 1; fi
  lw_record "$path" released - - - "$2" || true
}

# Reconcile a registration whose directory is gone (git's own `worktree remove` of that path, never `prune`).
lw_unregister() {  # lw_unregister <path> <head>
  local err
  lw_error=""
  if ! err=$(lw_git -C "$lw_repo" worktree remove -- "$1" 2>&1); then
    err=${err//[[:cntrl:]]/ }; lw_error="git worktree remove: ${err:0:160}"
    lw_record "$1" "release-failed: $lw_error" - - - "$2" || true; return 1
  fi
  lw_record "$1" gone - - - "$2" || true
}
