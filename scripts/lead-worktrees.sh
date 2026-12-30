# shellcheck shell=bash
# The lifecycle of the lead's secondary worktrees (work package 590): one implementation, sourced (never run) by
# scripts/lead-cleanup.sh (its worktrees part, the cycle's count) and scripts/lead-integrate.sh (the record and the
# checked release of its own worktree, the release of earlier runs' worktrees at its start, and `prepare`). The caller
# defines neutralize() (the drivers' overrides, the same text in both scripts) and holds lead-integrate.sh's lock
# whenever it removes or records a release; this file takes no lock and changes nothing on its own.
#
# The record: .local/merge-gate/worktrees.tsv, one line per event, appended in a single write (O_APPEND, one line far
# below PIPE_BUF), tab-separated: time (epoch), path, state, purpose, ref, base, commit, work package, pid; `-` for
# none. Only a generation opened by `running candidate` (a gate run of lead-integrate.sh) has its commits trusted as the
# gate's own (lw_merge_ok's "recorded", the integrated runs of a work package); a `prepare` generation's are not, nor
# lines that open no generation (#831). States: running and prepared (a creation: a new generation of that path),
# integrated, failed: <step>, interrupted, released, release-failed: <error>, gone (a record whose worktree no longer
# exists, closed). The newest line of a path is its state. Malformed lines are counted and ignored. A path with a
# control character is never recorded (the release still happens; the run says so).
#
# A worktree is releasable only when every check holds; the first that fails is its reason:
#   registered by `git worktree list --porcelain` for this repository; not in a protected area; its directory present
#   and its registered path its real path (no symbolic link on the way); not locked; no process with its cwd, root or an
#   open file in it (/proc; a process that cannot be read and could be there makes the check incomplete, and so does a
#   /proc that may hide processes, hidepid or another PID namespace: see lw_proc_hidden and lw_scan_processes); its own toplevel, its admin directory this repository's; no mount point at or below it; no
#   merge, rebase, cherry-pick, revert, bisect, sequencer or index lock in progress; no assume-unchanged or skip-worktree
#   entry; no tracked modification; no untracked entry (except a .venv link, which goes first, as a link); no ignored
#   entry outside the regenerable caches (lw_regenerable, the allowlist the clones part uses; .terraform excluded here:
#   backend state can live there);
#   its HEAD integrated or preserved (lw_content): `merged` (an ancestor of main); `gate-merge` (a merge commit the
#   gate made, by its record, or that git's own merge of its parents reproduces exactly, whose other commits qualify);
#   `patch-equivalent` (each commit that removal would leave unreachable has its patch in main byte for byte, patch-id
#   --verbatim, or the whole range does: a squash; those commits are not main's own, so such a worktree, or one whose
#   reflog keeps such commits, is kept by a plain --apply and removed only when the lead names it, the plan saying how
#   many commits become unreachable: #831, the operator's rule against discarding unique commits); `kept-by-ref <ref>`
#   (each such commit is reachable from a branch or tag, which this tooling never deletes unless it is merged and named;
#   a remote-tracking ref does not count). A gate candidate whose own commits are kept only by a ref (superseded) is
#   releasable only when a later candidate of the same work package, by the record, is in main; without a record it is
#   `unclassified`;
#   the same for what only the worktree holds, which removal deletes (lw_reflog): each commit of its HEAD reflog and of
#   its refs/worktree, refs/bisect and refs/rewritten is in main, on a branch or tag, reachable from HEAD, an accepted
#   merge or patch-equivalent;
#   owned: in the integration directory with a live record of lead-integrate.sh (the gate's or prepare's), or named by the lead
#   (its full path; in the integration directory also its directory's name); otherwise `unclassified`;
#   and a retention delay (lw_days) then holds back a worktree the gate kept after a failure or interruption, a
#   prepared review worktree, and a `kept-by-ref` one, counted from the later of its record and its last Git activity;
#   naming it waives the delay and nothing else.
# lw_release reads the processes, the status, HEAD (still the assessed commit) and the reflog again before `git worktree
# remove` (never --force). Nothing here deletes a branch.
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

# Where the integration worktrees go (#595), the one derivation of both scripts: $LEAD_WORKTREES_ROOT/<the checkout's
# path under ~/repos> where the layout sets it (agent-compute-01, ansible/vars/agent-layout.yml), the checkout's
# .local/integrate otherwise. Prints it; a value the layout cannot mean prints the reason and returns 1.
lw_integrate_root() {  # lw_integrate_root <repo>
  local repo=$1 root
  root=$repo/.local/integrate
  if [[ -n ${LEAD_WORKTREES_ROOT:-} ]]; then
    # Keyed by the checkout's path under ~/repos (<repository> or <org>/<repo>): two repositories of the same name differ.
    [[ $repo == "$HOME"/repos/?* ]] \
      || { echo "LEAD_WORKTREES_ROOT is set but $repo is not under $HOME/repos, where the layout keeps every checkout"; return 1; }
    root=$LEAD_WORKTREES_ROOT/${repo#"$HOME"/repos/}
  fi
  [[ $root == /* && $root != *..* ]] || { echo "LEAD_WORKTREES_ROOT must be an absolute path without '..'"; return 1; }
  printf '%s\n' "$root"
}

lw_init() {  # lw_init <repo> <integration directory>: the repository, its common directory, main, the record's path
  lw_repo=$1
  lw_integrate=${2:?lw_init needs the integration directory (lw_integrate_root)}
  lw_common=$(lw_git -C "$lw_repo" rev-parse --path-format=absolute --git-common-dir) || return 1
  lw_main=$(lw_git -C "$lw_repo" rev-parse --verify -q 'refs/heads/main^{commit}') || return 1
  lw_records=$lw_repo/.local/merge-gate/worktrees.tsv
  lw_now=$(date +%s)
  declare -gA lw_named=() lw_busy=() lw_incomplete_of=() lw_mid=()
  lw_proc_incomplete="" lw_mid_loaded=""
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
              lw_r_wp=() lw_r_pid=() lw_r_error=() lw_r_gate=()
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
      # a gate run's generation: opened by its `running candidate` line; nothing else (a prepare, a line opening no
      # generation) has its commits taken as the gate's
      lw_r_gate[$path]=$([[ $state == running && $purpose == candidate ]] && echo 1 || echo 0)
    fi
    lw_r_state[$path]=$state lw_r_time[$path]=$when
    # the gate's own commits (lw_merge_ok's "recorded"): only from the lines lead-integrate.sh writes about its run;
    # a cleanup's released/release-failed/gone line names whatever HEAD was then, a commit of anyone's
    if ((lw_r_gate[$path])); then
      case $state in integrated|interrupted|failed:*) [[ $commit == - ]] || lw_r_commits[$path]+=" $commit" ;; esac
    fi
    [[ $wp == - || ${lw_r_wp[$path]} != - ]] || lw_r_wp[$path]=$wp
    case $state in
      release-failed:*) lw_r_error[$path]=${state#release-failed: } ;;
      released) lw_r_error[$path]="" ;;
      integrated) if ((lw_r_gate[$path])) && [[ ${lw_r_wp[$path]} != - && $commit != - ]]; then
                    lw_r_ints+=("${lw_r_wp[$path]} $when $commit $path"); fi ;;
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

# Processes with their cwd, root or an open file at or below one of the paths: lw_busy[path]="pid <n> (<what>)".
# A process whose links cannot be read and that could be in a path makes the check incomplete, for every path
# (lw_proc_incomplete) or for the paths it could reach (lw_incomplete_of[path]); nothing is then "free":
#   - a process of the lead's own account (a non-dumpable one), except the daemons in lw_unreadable_ok;
#   - a root process started from the lead's account (an ancestor of this account's: `sudo -i`, `sudo bash`), except
#     the same daemons; a root process the system started (a service, a kernel thread) is not considered;
#   - a process of another account, for a path that account can reach (no directory of the lead's on the way that
#     denies it the search permission: the lead's home, 0750 with a group of the lead alone, shields its checkout);
#   - anything the scanner does not expect (an error, a scanner that dies or prints no final `complete`).
# lw_unreadable_ok (work package 590, measured read-only on the workstation 2026-12-16: the lead's account runs two
# ssh-agent, and the only root process descended from it is a fusermount3 under gvfsd-fuse): daemons that make
# themselves non-dumpable and work from / by construction (ssh-agent chdirs to / when it daemonizes; fusermount3's
# auto-unmount helper runs from /). Matched by the process's name (comm): a process of the lead's own account could
# take that name, which this check does not defend against (it guards against accidents, not against the lead).
lw_unreadable_ok=(ssh-agent fusermount3)

# Can this scan see every process? (#831, found by the gate: its unit mounts /proc with hidepid=invisible.) Under
# hidepid other than off, a process the reader may not ptrace (a non-dumpable one, even of the same account) has no
# /proc entry at all, so "could not be read" never arises; in a PID namespace other than the initial one, processes
# outside it have none either. Either makes the check incomplete, never "no process". The initial namespace is the
# kernel's fixed PROC_PID_INIT_INO (0xEFFFFFFC). The two facts are read from /proc/self/mountinfo (the last mount on
# /proc of type proc) and /proc/self/ns/pid; LEAD_WORKTREES_MOUNTINFO (a file) and LEAD_WORKTREES_PIDNS (the link's
# text) replace them for the offline tests, and their use is named on stderr. Prints the reason, nothing when visible.
lw_proc_hidden() {
  local info=${LEAD_WORKTREES_MOUNTINFO:-/proc/self/mountinfo} ns opts="" line pre post found=0 o
  [[ -n ${LEAD_WORKTREES_MOUNTINFO:-}${LEAD_WORKTREES_PIDNS:-} ]] \
    && echo "lead-worktrees: NOTE process visibility from LEAD_WORKTREES_MOUNTINFO / LEAD_WORKTREES_PIDNS (offline tests)" >&2
  if [[ -n ${LEAD_WORKTREES_PIDNS:-} ]]; then ns=$LEAD_WORKTREES_PIDNS
  else ns=$(readlink /proc/self/ns/pid 2>/dev/null) || ns=""; fi
  [[ $ns == "pid:[4026531836]" ]] \
    || { echo "processes may be hidden: not in the initial PID namespace ($(lw_show "${ns:-unreadable}"))"; return; }
  [[ -r $info ]] || { echo "processes may be hidden: the mount table is unreadable"; return; }
  while IFS= read -r line; do
    pre=${line%% - *} post=${line#* - }
    [[ $pre != "$line" ]] || continue
    read -r _ _ _ _ o _ <<<"$pre"
    [[ $o == /proc ]] || continue
    read -r o _ <<<"$post"
    [[ $o == proc ]] || continue
    read -r _ _ opts <<<"$post"
    found=1
  done < "$info"
  ((found)) || { echo "processes may be hidden: no proc file system on /proc"; return; }
  for o in ${opts//,/ }; do
    case $o in
      hidepid=0|hidepid=off) ;;
      hidepid=*) echo "processes may be hidden: /proc is mounted with $(lw_show "$o")"; return ;;
    esac
  done
}

lw_scan_processes() {  # lw_scan_processes <path>...: fills the caller's lw_busy, lw_incomplete_of, lw_proc_incomplete
  lw_busy=() lw_incomplete_of=()
  lw_proc_incomplete=""
  (($#)) || return 0
  lw_proc_incomplete=$(lw_proc_hidden)  # first: it names why nothing the scan finds can be complete
  local -a paths=("$@")
  local line kind idx pid what complete=0
  while IFS= read -r line; do
    read -r kind idx pid what <<<"$line"
    case $kind in
      complete) complete=1 ;;
      busy) [[ $idx =~ ^[0-9]+$ && -n ${paths[idx]+x} && -z ${lw_busy[${paths[idx]}]:-} ]] \
              && lw_busy[${paths[idx]}]="pid $pid ($what)" ;;
      incomplete)
        what="process $pid ($(lw_show "$what")) could not be read"
        if [[ $idx == all ]]; then [[ -n $lw_proc_incomplete ]] || lw_proc_incomplete=$what
        elif [[ $idx =~ ^[0-9]+$ && -n ${paths[idx]+x} ]]; then
          [[ -n ${lw_incomplete_of[${paths[idx]}]:-} ]] || lw_incomplete_of[${paths[idx]}]=$what
        fi ;;
    esac
  done < <(printf '%s\0' "${paths[@]}" | python3 -I -c '
# lead-worktrees process scan (work package 590)
import grp, os, pwd, sys, time
paths = [p for p in sys.stdin.buffer.read().split(b"\0") if p]
ok_names = set(sys.argv[1:])
me, own = os.getuid(), os.getpid()

def group_of_others(gid):  # does the group hold an account other than the lead?
    try:
        names = set(grp.getgrgid(gid).gr_mem) | {u.pw_name for u in pwd.getpwall() if u.pw_gid == gid}
        return bool(names - {pwd.getpwuid(me).pw_name})
    except KeyError:
        return True

def shielded(path):  # no other non-root account can reach it: a directory of the lead'"'"'s on the way denies the search
    cur = b""
    for part in path.split(b"/")[1:]:
        cur += b"/" + part
        st = os.lstat(cur)
        if st.st_uid == me and not st.st_mode & 0o001 and (not st.st_mode & 0o010 or not group_of_others(st.st_gid)):
            return True
    return False

# A process that ends while it is read: its /proc entry is gone (ENOENT, FileNotFoundError), or the file was opened
# before it ended and the read then finds no process (ESRCH, ProcessLookupError; #1088). Both mean "ended", and nothing
# else does: a refused read (PermissionError) or any other error still makes the check incomplete.
ENDED = (FileNotFoundError, ProcessLookupError)

def status(pid):  # (uids, ppid, name) from /proc/<pid>/status, readable for every process; None when it ended
    try:
        with open(b"/proc/" + pid + b"/status", "rb") as handle:
            fields = dict(line.split(b":", 1) for line in handle.read().splitlines() if b":" in line)
    except ENDED:
        return None
    name = "".join(c if c.isalnum() or c in "._-" else "?" for c in fields[b"Name"].strip().decode("ascii", "replace")) or "?"
    return {int(u) for u in fields[b"Uid"].split()}, fields[b"PPid"].strip(), name

def from_lead(pid):  # an ancestor of the lead'"'"'s own account
    for _ in range(64):
        if pid in (b"0", b"1"):
            return False
        st = status(pid)
        if st is None:  # the ancestor ended while it was read: assume so; the process is read again with its new parent
            return True
        if me in st[0]:
            return True
        pid = st[1]
    return True  # deeper than that: assume so

open_to = [i for i, p in enumerate(paths) if not shielded(p)]

def hit(target):
    for i, p in enumerate(paths):
        if target == p or target.startswith(p + b"/"):
            return i
    return None

def examine(pid):  # ("gone",), ("links", links) or ("denied", uids, ppid, name)
    base = b"/proc/" + pid
    st = status(pid)
    if st is None:
        return ("gone",)
    try:
        links = [("cwd", os.readlink(base + b"/cwd")), ("root", os.readlink(base + b"/root"))]
        for fd in os.listdir(base + b"/fd"):
            try:
                links.append(("open file", os.readlink(base + b"/fd/" + fd)))
            except ENDED:
                pass  # closed meanwhile, or the process ended
    except ENDED:
        return ("gone",)  # ended meanwhile
    except PermissionError:
        return ("denied",) + st
    return ("links", links)

def report(pid, result):
    if result[0] == "links":
        for what, target in result[1]:
            i = hit(target)
            if i is not None:
                print("busy", i, pid.decode(), what)
                break
        return
    if result[0] != "denied":
        return
    uids, ppid, name = result[1:]
    if me in uids or (0 in uids and from_lead(ppid)):
        if name not in ok_names:
            print("incomplete all", pid.decode(), name)
    elif 0 not in uids:
        for i in open_to:
            print("incomplete", i, pid.decode(), name)

def matters(result):  # a denial that would make the check incomplete
    uids, ppid, name = result[1:]
    if me in uids or (0 in uids and from_lead(ppid)):
        return name not in ok_names
    return 0 not in uids and bool(open_to)

pending = {}
for pid in os.listdir(b"/proc"):
    if not pid.isdigit() or int(pid) == own:
        continue
    try:
        result = examine(pid)
        if result[0] == "denied" and matters(result):
            pending[pid] = result
        else:
            report(pid, result)
    except Exception as error:  # anything else: the check is incomplete, never "no process"
        print("incomplete all", pid.decode(), type(error).__name__)
# A process caught while it changes accounts (sudo between setuid and exec) is briefly not dumpable: asked again
# three times; one that stays unreadable makes the check incomplete.
for _ in range(3):
    if not pending:
        break
    time.sleep(0.2)
    for pid in list(pending):
        try:
            result = examine(pid)
        except Exception as error:
            print("incomplete all", pid.decode(), type(error).__name__)
            del pending[pid]
            continue
        if result[0] != "denied" or not matters(result):
            report(pid, result)
            del pending[pid]
        else:
            pending[pid] = result
for pid, result in pending.items():
    report(pid, result)
print("complete")
' "${lw_unreadable_ok[@]}" || true)
  ((complete)) || lw_proc_incomplete="the process scan did not complete"
  return 0
}

# A mount point at or below the path (`git worktree remove` would delete into it): lw_why set, status 1.
lw_mounts_under() {  # lw_mounts_under <path>
  local _a _b _c _d mp _rest
  [[ -r /proc/self/mountinfo ]] || { lw_why="mount table unreadable"; return 1; }
  while read -r _a _b _c _d mp _rest; do
    mp=${mp//\\040/ } mp=${mp//\\011/$'\t'} mp=${mp//\\012/$'\n'} mp=${mp//\\134/\\}
    if [[ $mp == "$1" || $mp == "$1/"* ]]; then lw_why="a mount point inside ($(lw_show "$mp"))"; return 1; fi
  done < /proc/self/mountinfo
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
  lw_mounts_under "$p" || return 0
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
  local objects
  objects=$(lw_git -C "$lw_repo" rev-parse --path-format=absolute --git-path objects) || return 1
  # in a subshell whose EXIT trap removes the throwaway object directory, however merge-tree ends
  want=$(scratch=$(mktemp -d "${TMPDIR:-/tmp}/lead-worktrees.objects.XXXXXX") || exit 1
         trap 'rm -rf -- "$scratch"' EXIT
         GIT_OBJECT_DIRECTORY=$scratch GIT_ALTERNATE_OBJECT_DIRECTORIES=$objects \
           lw_git -C "$lw_repo" merge-tree --write-tree --no-messages "${parents[1]}" "${parents[2]}" 2>/dev/null | head -n 1) \
    || want=""
  [[ -n $want && $want == "$tree" ]] && lw_merge_how=reproducible
}

# Main's non-merge commits and their patch-ids (patch-id --verbatim), read once per lw_init (#831: computed again for
# every worktree it took about 1.1 s each, twice, so 77 s for 45 worktrees). A read that fails or stops early leaves
# fewer ids: fewer commits count as equivalent, so more worktrees are kept, never fewer.
lw_main_ids() {
  [[ -z $lw_mid_loaded ]] || return 0
  lw_mid_loaded=1
  local id c
  while read -r id c; do
    [[ -n $c ]] && lw_mid[$c]=$id
  done < <(lw_git -C "$lw_repo" log -p --no-color --no-ext-diff --no-textconv --no-renames --full-index --no-merges \
             --format='commit %H' "$lw_main" 2>/dev/null | git patch-id --verbatim 2>/dev/null)
  return 0
}
# The patch-ids of main's commits in a rev-list range (its arguments), from lw_main_ids (load it first in the calling
# shell: this runs in command substitutions)
lw_ids_of() {
  local c
  lw_main_ids
  while read -r c; do
    [[ -n ${lw_mid[$c]:-} ]] && printf '%s\n' "${lw_mid[$c]}"
  done < <(lw_git -C "$lw_repo" rev-list --no-merges "$@" 2>/dev/null)
  return 0
}

# The commits among <commits> whose patch is in main, byte for byte (patch-id --verbatim), counting only main's commits
# that <tips> do not have: git cherry's question without its tolerance of whitespace. Prints those commits.
lw_equivalent() {  # lw_equivalent "<tips>" "<commits>"
  local main_ids id c
  local -a log=(log -p --no-color --no-ext-diff --no-textconv --no-renames --full-index --no-merges --format='commit %H')
  # shellcheck disable=SC2086
  main_ids=$(lw_ids_of "$lw_main" --not $1)
  [[ -n $main_ids ]] || return 0
  # shellcheck disable=SC2086
  while read -r id c; do
    grep -qxF -- "$id" <<<"$main_ids" && printf '%s\n' "$c"
  done < <(lw_git -C "$lw_repo" "${log[@]}" --no-walk=unsorted $2 2>/dev/null | git patch-id --verbatim)
  return 0
}

# Integrated or preserved (see the header): lw_class releasable|kept|unclassified, lw_rule, lw_why
lw_content() {  # lw_content <path> <head>
  local path=$1 head=$2 rc orphans unique c minus bad=0 n nparents kc ref recorded="" purpose=- wp=- merge_head=0 i
  local mb squash main_ids single=0
  lw_class=kept lw_rule="" lw_why="" lw_equiv=0
  [[ -n ${lw_r_state[$path]+x} ]] && { recorded=${lw_r_commits[$path]} purpose=${lw_r_purpose[$path]} wp=${lw_r_wp[$path]}; }
  if [[ ! $head =~ ^[0-9a-f]{40}([0-9a-f]{24})?$ ]] || ! lw_git -C "$lw_repo" cat-file -e "$head^{commit}" 2>/dev/null; then
    lw_why="HEAD unreadable"; return
  fi
  if lw_git -C "$lw_repo" merge-base --is-ancestor "$head" "$lw_main" 2>/dev/null; then lw_class=releasable lw_rule=merged; return
  else rc=$?; ((rc == 1)) || { lw_why="ancestry unknown"; return; }
  fi
  # what removal would leave unreachable: neither in main nor on a branch or tag (a remote-tracking ref does not count:
  # it ends at the next `fetch --prune`)
  orphans=$(lw_git -C "$lw_repo" rev-list "$head" --not "$lw_main" --branches --tags 2>/dev/null) \
    || { lw_why="reachability unknown"; return; }
  unique=$(lw_git -C "$lw_repo" rev-list --count "$head" --not "$lw_main" 2>/dev/null) || { lw_why="reachability unknown"; return; }
  if [[ -n $orphans ]]; then
    lw_main_ids  # here, not in the command substitutions below: a subshell's cache would be lost
    minus=$(lw_equivalent "$head" "$orphans")
    for c in $orphans; do
      n=$(lw_git -C "$lw_repo" rev-list --parents -n 1 "$c" 2>/dev/null | wc -w) || n=0
      nparents=$((n - 1))
      if ((nparents >= 2)); then
        lw_merge_ok "$c" "$recorded" || bad=$((bad + 1))
        [[ $c == "$head" ]] && merge_head=1
      elif ! grep -qxF -- "$c" <<<"$minus"; then
        bad=$((bad + 1)) single=$((single + 1))
      else
        lw_equiv=$((lw_equiv + 1)) single=$((single + 1))
      fi
    done
    if ((bad)); then  # a squash: the whole range's patch is one commit of main
      mb=$(lw_git -C "$lw_repo" merge-base "$lw_main" "$head" 2>/dev/null) || mb=""
      if [[ -n $mb ]]; then
        squash=$(lw_git -C "$lw_repo" diff --no-color --no-ext-diff --no-textconv --no-renames --full-index "$mb" "$head" \
                   2>/dev/null | git patch-id --verbatim | cut -d' ' -f1)
        main_ids=$(lw_ids_of "$mb..$lw_main")
        # rescued by the squash: every orphan becomes unreachable, a merge git does not reproduce included (#831)
        [[ -n $squash ]] && grep -qxF -- "$squash" <<<"$main_ids" && bad=0 lw_equiv=$(wc -w <<<"$orphans")
      fi
    fi
    if ((bad)); then
      lw_why="not integrated: $bad commit(s) neither in main, nor kept by a ref, nor patch-equivalent"; return
    fi
  fi
  n=$(wc -w <<<"$orphans")
  if (( unique > n )); then  # some commits only a ref keeps
    kc=$(lw_git -C "$lw_repo" rev-list "$head" --not "$lw_main" 2>/dev/null | grep -vxF -f <(printf '%s\n' $orphans x) | head -n 1)
    ref=$(lw_git -C "$lw_repo" for-each-ref --contains "$kc" --count=1 --format='%(refname)' refs/heads refs/tags 2>/dev/null)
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

# The commits only the worktree's own records keep, which its removal deletes: the HEAD reflog of its admin directory
# and its per-worktree refs (refs/worktree, refs/bisect, refs/rewritten). Each must be in main, on a branch or tag,
# reachable from HEAD (lw_content judged those), a merge lw_merge_ok accepts, or have its patch in main; else lw_why.
lw_reflog() {  # lw_reflog <admin dir> <head> <recorded commits>
  local admin=$1 head=$2 tips refs orphans c t minus bad=0
  lw_why="" lw_reflog_equiv=0
  [[ -d $admin && ! -L $admin ]] || { lw_why="admin directory missing"; return 0; }
  refs=$(lw_git --git-dir="$admin" for-each-ref --format='%(objectname)' refs/worktree refs/bisect refs/rewritten) \
    || { lw_why="per-worktree refs unreadable"; return 0; }
  if [[ -e $admin/logs/HEAD || -L $admin/logs/HEAD ]]; then
    [[ -f $admin/logs/HEAD && ! -L $admin/logs/HEAD && -r $admin/logs/HEAD ]] || { lw_why="reflog unreadable"; return 0; }
  fi
  tips=$( { [[ ! -f $admin/logs/HEAD ]] || cut -d' ' -f1,2 < "$admin/logs/HEAD" | tr ' ' '\n'; printf '%s\n' "$refs"; } \
          | grep -E '^[0-9a-f]{40}([0-9a-f]{24})?$' | grep -vE '^0+$' | sort -u) || true
  [[ -n $tips ]] || return 0
  # shellcheck disable=SC2086
  orphans=$(lw_git -C "$lw_repo" rev-list --ignore-missing $tips --not "$head" "$lw_main" --branches --tags 2>/dev/null) \
    || { lw_why="reflog reachability unknown"; return 0; }
  [[ -n $orphans ]] || return 0
  lw_main_ids
  minus=$(lw_equivalent "$(for t in $tips; do lw_git -C "$lw_repo" cat-file -e "$t^{commit}" 2>/dev/null && echo "$t"; done)" "$orphans")
  for c in $orphans; do
    if (( $(lw_git -C "$lw_repo" rev-list --parents -n 1 "$c" 2>/dev/null | wc -w) > 2 )); then
      lw_merge_ok "$c" "$3" || bad=$((bad + 1))
    elif ! grep -qxF -- "$c" <<<"$minus"; then
      bad=$((bad + 1))
    else
      lw_reflog_equiv=$((lw_reflog_equiv + 1))
    fi
  done
  ((bad == 0)) || lw_why="reflog-only commits ($bad): kept by the worktree's reflog or its own refs alone"
  return 0
}

# The admin directory of a registered worktree, from git's own back-pointer (for one whose directory is gone)
lw_admin_of() {  # lw_admin_of <path>
  local d
  for d in "$lw_common"/worktrees/*/; do
    d=${d%/}
    [[ -f $d/gitdir && ! -L $d ]] || continue
    if [[ $(head -n 1 -- "$d/gitdir") == "$1/.git" ]]; then printf '%s' "$d"; return 0; fi
  done
  return 1
}

# The reason a worktree whose removal would leave patch-equivalent commits unreachable is kept (#831)
lw_unreachable_why() {
  printf 'patch-equivalent: %s commit(s) not in main would become unreachable (their patches are in main): --name opts it in' \
    "$((lw_equiv + lw_reflog_equiv))"
}
# Named by the lead: its full path, or its directory's name in the integration directory
lw_is_named() {  # lw_is_named <path>
  [[ -n ${lw_named[$1]:-} ]] && return 0
  [[ $1 == "$lw_integrate/"* && -n ${lw_named[${1##*/}]:-} ]]
}

# Everything about worktree i (lw_list_worktrees, lw_load_records and lw_scan_processes first): lw_class one of active,
# releasable, kept, unclassified, registration (its directory is gone), protected; lw_rule, lw_why, lw_group, lw_checks.
lw_assess() {  # lw_assess <i>
  local i=$1 path real p base when act t state admin named=0 owned=0
  path=${lw_w_path[i]} base=${path##*/}
  lw_class=kept lw_rule="" lw_why="" lw_checks="registered" lw_delayed=0
  case $path in
    "$lw_integrate/"*) lw_group=integrate ;;
    "$lw_repo/"*) lw_group=checkout ;;
    *) lw_group="outside ${path%/*}" ;;
  esac
  # The lead's name opts a worktree in: its full path, or its directory's name in the integration directory only
  [[ -n ${lw_named[$path]:-} || ( $lw_group == integrate && -n ${lw_named[$base]:-} ) ]] && named=1
  # Owned: in the integration directory with a live record of lead-integrate.sh (made by the gate or by `prepare`)
  if [[ $lw_group == integrate && -n ${lw_r_state[$path]+x} ]]; then
    case ${lw_r_state[$path]} in released|gone) ;; *) owned=1 ;; esac
  fi
  for p in "${lw_protected[@]}"; do
    if [[ $path == "$lw_repo/$p" || $path == "$lw_repo/$p/"* ]]; then lw_class=protected lw_why="in $p: not examined by design"; return; fi
  done
  if ((lw_w_prunable[i])) || [[ ! -e $path && ! -L $path ]]; then
    # its HEAD would be left unreachable with the registration: the same content rules decide (lw_rule kept when met)
    lw_content "$path" "${lw_w_head[i]}"
    if [[ $lw_class == releasable ]]; then
      if ! admin=$(lw_admin_of "$path"); then lw_why="admin directory not found"
      else lw_reflog "$admin" "${lw_w_head[i]}" "${lw_r_commits[$path]:-}"; fi
      if [[ -n $lw_why ]]; then lw_why="registration without directory; $lw_why" lw_rule=""
      elif ((lw_equiv + lw_reflog_equiv)) && ((!named)); then
        lw_why="registration without directory; $(lw_unreachable_why)" lw_rule=""
      elif ((owned || named)); then
        lw_why="registration without directory"
        ((lw_equiv + lw_reflog_equiv == 0)) || lw_rule+=" (named: $((lw_equiv + lw_reflog_equiv)) commit(s) become unreachable)"
      else lw_why="registration without directory; no record of lead-integrate.sh: --name opts it in" lw_rule=""; fi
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
  [[ -z ${lw_incomplete_of[$path]:-} ]] || { lw_why="process check incomplete: ${lw_incomplete_of[$path]}"; return; }
  lw_checks+=",no-process"
  lw_status "$path"
  [[ -z $lw_why ]] || return 0
  lw_checks+=",clean"
  lw_content "$path" "${lw_w_head[i]}"
  [[ $lw_class == releasable ]] || return 0
  lw_checks+=",${lw_rule%% *}"
  lw_reflog "$lw_gitdir" "${lw_w_head[i]}" "${lw_r_commits[$path]:-}"
  if [[ -n $lw_why ]]; then lw_class=kept lw_rule=""; return 0; fi
  lw_checks+=",reflog"
  # Commits that are not main's own, only patch-equivalent to it: kept unless the lead names the worktree (#831)
  if ((lw_equiv + lw_reflog_equiv)); then
    if ((!named)); then lw_class=kept lw_rule="" lw_why=$(lw_unreachable_why); return 0; fi
    lw_rule+=" (named: $((lw_equiv + lw_reflog_equiv)) commit(s) become unreachable)"
  fi
  # Ownership: what lead-integrate.sh did not make and record is never removed unless the lead names it
  if ((!owned && !named)); then
    lw_class=unclassified
    if [[ $lw_group == integrate ]]; then lw_why="no record of lead-integrate.sh ($lw_rule): --name opts it in"
    else lw_why="not in the integration directory ($lw_rule): --name <path> opts it in"; fi
    lw_rule=""
    return 0
  fi
  lw_checks+=",$( ((owned)) && echo recorded || echo named)"
  # the retention delay: a failure or interruption the gate kept, a prepared worktree, a worktree not integrated
  if [[ $state == failed:* || $state == interrupted || $state == running || $state == prepared \
        || ${lw_r_purpose[$path]:-} == review || $lw_rule == kept-by-ref* ]]; then
    when=${lw_r_time[$path]:-0}
    [[ $state == release-failed:* || $state == integrated ]] && when=0
    for t in "$lw_gitdir/index" "$lw_gitdir/HEAD" "$lw_gitdir/logs/HEAD"; do
      act=$(stat -c %Y -- "$t" 2>/dev/null) || continue
      (( act > when )) && when=$act
    done
    if (( lw_now - when < lw_days * 86400 )) && ((!named)); then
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
  local path=$1 err now
  # this release's own scan and status: the caller's (the other worktrees' assessment) stay as they were
  local -A lw_busy=() lw_incomplete_of=()
  local lw_proc_incomplete="" lw_why="" lw_gitdir=""
  lw_error=""
  lw_scan_processes "$path"
  if [[ -n ${lw_busy[$path]:-} ]]; then lw_error="in use: ${lw_busy[$path]}"
  elif [[ -n $lw_proc_incomplete || -n ${lw_incomplete_of[$path]:-} ]]; then lw_error="process check incomplete"
  else
    lw_status "$path"
    if [[ -n $lw_why ]]; then lw_error=$lw_why
    # HEAD as assessed (a commit made since would be left unreachable), and its reflog judged again
    elif ! now=$(lw_git -C "$path" rev-parse --verify -q HEAD 2>/dev/null) || [[ $now != "$2" ]]; then
      lw_error="HEAD moved since the assessment"
    elif lw_reflog "$lw_gitdir" "$2" "${lw_r_commits[$path]:-}"; [[ -n $lw_why ]]; then lw_error=$lw_why
    elif ((lw_reflog_equiv)) && ! lw_is_named "$path"; then lw_error="reflog: $lw_reflog_equiv patch-equivalent commit(s), not named"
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
  if [[ -e $1 || -L $1 ]]; then
    lw_error="its directory exists again"; lw_record "$1" "release-failed: $lw_error" - - - "$2" || true; return 1
  fi
  if ! err=$(lw_git -C "$lw_repo" worktree remove -- "$1" 2>&1); then
    err=${err//[[:cntrl:]]/ }; lw_error="git worktree remove: ${err:0:160}"
    lw_record "$1" "release-failed: $lw_error" - - - "$2" || true; return 1
  fi
  lw_record "$1" gone - - - "$2" || true
}
