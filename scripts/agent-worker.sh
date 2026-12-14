#!/usr/bin/env bash
# Lead-side helper for delegated worker sessions that run as the unprivileged account claude-worker (TASK-048,
# docs/guides/engineering-orchestration.md). Run by the lead (operator account) only; it uses sudo -u to act
# as the worker and never the other way round.
#
#   agent-worker.sh prepare <slug> <source-repo> [<base-ref>]  clone into the work area on branch task/<slug>; the
#                                                              source is recorded in <root>/.source.<slug>.XXXXXX
#                                                              (the lead's file; read by lead-cleanup.sh clones)
#   agent-worker.sh start <slug> --project <identifier> [--model M] [--effort E]
#                                                              start a project agent there from bootstrap text only
#   agent-worker.sh start <slug> <brief-file> [--model M] [--effort E]   ... or from a brief file (until the
#                                                              bootstrap path is verified)
#   agent-worker.sh send <slug> <message> [--model M] [--effort E]   continue the worker's session with a message
#   agent-worker.sh sync <slug> <repository> [<ref>]           the lead bundles <ref> (default main); the worker
#                                                              fetches it as base/main
#   agent-worker.sh list | logs <slug> | wait <slug> [sec]     worker sessions / recent output / until idle
#   agent-worker.sh fetch <slug> [<repo>] [--branch wp/<id>-<words>]   fetch task/<slug> (or the work package
#                                                              branch) into <repo> as worker/<slug> (or
#                                                              worker-wp/<slug>/<id>-<words>), through a bundle the
#                                                              worker writes: the lead's git never reads a clone
#
# Model and effort: --model/--effort, else AGENT_WORKER_MODEL/AGENT_WORKER_EFFORT, else claude-sonnet-5-5 and medium,
# on start and on every send (a resumed session is a new session). The bootstrap text names the agent, the project
# identifier and the contract: main's docs/guides/agent-worker-rules.md of this repository, written as a new file of
# the lead's in the work area that the worker can read and not change (sticky, 0640). Nothing else is interpolated.
#   agent-worker.sh stop <slug> | remove <slug> [--force]      stop the session / delete the clone and its record;
#                                                              remove refuses a busy or waiting session unless --force
#   agent-worker.sh probe                                      negative-access tests: exit 1 if one access works
#   agent-worker.sh configs                                    report: exit 1 if a clone's Git config sets an
#                                                              executable option, does not parse, or .git is a file
#
# Every command run as the worker runs in a scope of the slice dokulab-workers.slice (TASK-118: the workstation's
# execution budget, its CPU quota, weights and memory from the agent_worker role): `sudo -n systemd-run --scope
# --slice=...`, then `sudo -u` to the worker. Without the slice installed, every command that acts as the worker refuses
# with one line naming the role (no silent run outside the budget); probe also checks that a worker command's cgroup is
# inside the slice, and so is every running process of the worker's (its sessions).
set -euo pipefail

WORKER=${AGENT_WORKER_USER:-claude-worker}
ROOT=${AGENT_WORKER_ROOT:-/srv/agent-work}
LEAD_HOME=$(getent passwd "$(id -un)" | cut -d: -f6)
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
GROUP=${AGENT_WORKER_GROUP:-agent-work}
# The workers' slice (ansible/roles/agent_worker agent_worker_slice) and its cgroup: a-b.slice lies below a.slice.
SLICE=${AGENT_WORKER_SLICE:-dokulab-workers.slice}
[[ $SLICE =~ ^[A-Za-z0-9_.]+(-[A-Za-z0-9_.]+)*\.slice$ ]] || { echo "agent-worker: invalid slice name '$SLICE'" >&2; exit 2; }
SLICE_CGROUP="" _part=""
for _word in $(tr '-' ' ' <<<"${SLICE%.slice}"); do _part+=${_part:+-}$_word; SLICE_CGROUP+="/$_part.slice"; done
unset _part _word
umask 007
# A lead session started before it joined the work group does not have it yet: re-run with it.
if ! id -nG | tr ' ' '\n' | grep -qx agent-work && [[ -z ${AGENT_WORKER_REEXEC:-} ]]; then
  exec sudo -n -u "$(id -un)" -g agent-work AGENT_WORKER_REEXEC=1 AGENT_WORKER_USER="$WORKER" AGENT_WORKER_ROOT="$ROOT" -- "$0" "$@"
fi

die() { echo "agent-worker: $*" >&2; exit 2; }
slug_ok() { [[ $1 =~ ^[a-z0-9][a-z0-9._-]{0,62}$ ]] || die "invalid slug '$1'"; }
# Strict patterns for everything the bootstrap text, a claude option or a ref name takes from an argument.
project_ok() { [[ $1 =~ ^[a-z0-9][a-z0-9-]{0,62}$ ]] || die "invalid project identifier '$1'"; }
model_ok() { [[ $1 =~ ^(claude-[a-z0-9]+(-[a-z0-9]+){0,6}|opus|sonnet|haiku|fable)$ ]] || die "invalid model '$1'"; }
effort_ok() { [[ $1 =~ ^(low|medium|high|xhigh|max)$ ]] || die "invalid effort '$1'"; }
ref_ok() { [[ $1 =~ ^[A-Za-z0-9][A-Za-z0-9._/-]{0,99}$ && $1 != *..* && $1 != *//* && $1 != */ && $1 != *.lock ]] || die "invalid ref '$1'"; }
wp_branch_ok() { [[ $1 =~ ^wp/[1-9][0-9]{0,6}-[a-z0-9]+(-[a-z0-9]+){0,11}$ && ${#1} -le 100 ]] || die "invalid work package branch '$1' (wp/<id>-<words>)"; }
MODEL=${AGENT_WORKER_MODEL:-claude-sonnet-5-5}
EFFORT=${AGENT_WORKER_EFFORT:-medium}
CONTRACT_PATH=docs/guides/agent-worker-rules.md
CONTRACT_REF=${AGENT_WORKER_CONTRACT_REF:-main}
# The contract for <slug>: main's worker rules as a new file of the lead's in the work area (mktemp: O_EXCL, a name
# nobody planted; sticky and 0640: the worker reads it and cannot change, rename or remove it). The slug's earlier
# contract files of the lead's are removed first (unlinked, never followed); prints the path.
contract_file() {
  local text file
  text=$(lead_git -C "$REPO" show "$CONTRACT_REF:$CONTRACT_PATH" 2>/dev/null) || die "no $CONTRACT_PATH on $CONTRACT_REF in $REPO"
  find "$ROOT" -maxdepth 1 -type f -name ".contract.$1.*" -user "$(id -un)" -delete 2>/dev/null || true
  file=$(mktemp "$ROOT/.contract.$1.XXXXXX")
  printf '%s\n' "$text" > "$file"
  chmod 0640 -- "$file"
  printf '%s\n' "$file"
}
# The slug's source records (.source.<slug>.XXXXXX, prepare): the lead's own regular files only, unlinked, never
# followed; exactly six characters after the slug, so the records of a slug "a.b" are not those of "a".
remove_records() {
  local f
  for f in "$ROOT/.source.$1."??????; do
    [[ -f $f && ! -L $f && -O $f ]] && rm -f -- "$f"
  done
  return 0
}
# In a scope of the workers' slice, as the lead's sudo starts it (the scope's processes are root's until sudo -u).
# --expand-environment=no: systemd-run would expand ${...} and $VAR words in the command itself (seen live on 2026-12-07
# in the role's proof); what follows `--` reaches the worker's shell unchanged.
in_slice=(sudo -n systemd-run --quiet --scope --expand-environment=no --slice="$SLICE" --)
need_slice() {  # the slice must be installed: refuse otherwise (one line, naming the role)
  local state
  state=$(systemctl show -p LoadState --value -- "$SLICE" 2>/dev/null || true)
  [[ $state == loaded ]] || die "the workers' slice $SLICE is not installed (LoadState '${state:-unknown}'): apply the agent_worker role (make agent-worker-configure); no worker command runs outside the budget"
}
as_worker() { "${in_slice[@]}" sudo -n -u "$WORKER" -H bash -lc "$1"; }
# A cgroup path is a scope directly in the workers' slice (compared as text: the slice's dots are no pattern).
in_workers_slice() {
  [[ $1 == "$SLICE_CGROUP"/* && ${1#"$SLICE_CGROUP"/} =~ ^[^/]+\.scope$ ]]
}
# The running sessions (claude --bg) and everything else of the worker's: each running process's cgroup, read from
# /proc as the lead (read-only; nothing runs as the worker for it). A session supervisor that was started outside the
# slice (before the budget, or by another path) shows here; with no process running there is nothing to check.
check_sessions() {
  local pid cg count=0 outside="" pids rc=0 unreadable=""
  # A /proc that hides other accounts' processes (hidepid) would show no session at all: fail closed.
  [[ -r /proc/1/cgroup ]] || { echo "FAIL /proc does not show other accounts' processes (hidepid?): the sessions cannot be checked"; return 1; }
  # pgrep: 0 some, 1 none; anything else is an error, not "no process".
  pids=$(pgrep -u "$WORKER" 2>/dev/null) || rc=$?
  (( rc <= 1 )) || { echo "FAIL could not list the processes of $WORKER (pgrep exit $rc)"; return 1; }
  while read -r pid; do
    [[ $pid =~ ^[0-9]+$ ]] || continue
    # The worker can name its own cgroups (a user manager): control characters out before anything is printed.
    cg=$(sed -n 's/^0:://p' "/proc/$pid/cgroup" 2>/dev/null | tr -d '\000-\037\177') || cg=""
    if [[ -z $cg ]]; then
      [[ ! -d /proc/$pid ]] || unreadable+="${unreadable:+, }$pid"  # still there, but its cgroup not readable
      continue  # else ended meanwhile
    fi
    count=$((count + 1))
    in_workers_slice "$cg" || outside+="${outside:+, }$pid ($cg)"
  done <<<"$pids"
  if [[ -n $unreadable ]]; then echo "FAIL the cgroup of running processes of $WORKER is not readable: $unreadable"; return 1; fi
  if [[ -n $outside ]]; then echo "FAIL running processes of $WORKER outside $SLICE: $outside"; return 1; fi
  if [[ $count == 0 ]]; then echo "ok   no running process of $WORKER: no session to check"
  else echo "ok   the $count running processes of $WORKER (its sessions) run in $SLICE"; fi
}
# A clone's .git/config is the worker's to write. The lead's git never reads a clone once the worker can write it:
# prepare finishes every lead-side git call before the clone is shared, fetch takes a bundle the worker writes (as
# itself) to the lead's own file. `configs` reports clones whose config sets an executable option at all.
lead_git() { git -c core.fsmonitor=false -c core.hooksPath=/dev/null -c protocol.file.allow=always "$@"; }
# git as the worker, in its own clone (its config can only run programs as the worker); stdout comes back.
# A refusal keeps git's own words: its last 5 lines, each cut at 300 bytes, without C0 controls and DEL (tr) and
# without C1 controls in UTF-8 (U+0080 to U+009F, the bytes C2 80 to C2 9F; GNU sed with LC_ALL=C matches bytes, so no
# locale decides it): the bundle is the worker's data.
git_said() {
  [[ -z $1 ]] || LC_ALL=C tr -d '\000-\011\013-\037\177' <<<"$1" | LC_ALL=C sed ':a; s/\xc2[\x80-\x9f]//g; ta' | tail -n 5 \
    | LC_ALL=C cut -b1-300 | sed 's/^/agent-worker:   git: /' >&2
}
worker_git() { "${in_slice[@]}" sudo -n -u "$WORKER" -H -- git -c core.fsmonitor=false "$@"; }
EXEC_CONFIG='^(core\.(fsmonitor|hookspath|sshcommand|pager|editor|askpass|gitproxy|alternaterefscommand)|sequence\.editor|diff\.external|diff\..*\.(command|textconv)|merge\..*\.driver|filter\..*|uploadpack\..*|include\..*|includeif\..*|credential\..*|gpg\..*program|protocol\..*|url\..*|remote\..*\.(uploadpack|receivepack|vcs)|alias\..*)$'
read_regular() {  # read_regular <path>: its content, if it is a regular file (no link followed) of at most 1 MiB
  python3 -I -c '
import os, stat, sys
fd = os.open(sys.argv[1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_NOCTTY)
info = os.fstat(fd)
if not stat.S_ISREG(info.st_mode) or info.st_size > 1 << 20:
    sys.exit(3)
sys.stdout.buffer.write(os.read(fd, (1 << 20) + 1)[: 1 << 20])' "$1" 2>/dev/null
}
check_configs() {  # prints one FAIL line per offending clone config; returns the number of them
  local cfg names bad found=0 d content
  for d in "$ROOT"/*/; do
    d=${d%/}
    if [[ -L $d/.git || ( -e $d/.git && ! -d $d/.git ) ]]; then
      echo "FAIL $d/.git is not a directory (a gitdir file or link can point anywhere)"; found=$((found + 1))
    fi
  done
  for cfg in "$ROOT"/*/.git/config "$ROOT"/*/.git/config.worktree "$ROOT"/*/.git/worktrees/*/config.worktree; do
    [[ -e $cfg || -L $cfg ]] || continue
    if [[ -L $cfg || ! -f $cfg ]]; then echo "FAIL $cfg: not a regular file"; found=$((found + 1)); continue; fi
    # Read once, as data: not through a link, not a FIFO or device the worker swapped in after the test, at most 1 MiB;
    # git parses that copy from stdin, never the path.
    if ! content=$(read_regular "$cfg"); then echo "FAIL $cfg: not a regular file of at most 1 MiB"; found=$((found + 1)); continue; fi
    if ! names=$(git config --no-includes --file - --name-only --list 2>&1 <<<"$content"); then
      echo "FAIL $cfg does not parse: $(head -n 1 <<<"$names" | LC_ALL=C tr -d '\000-\037\177')"; found=$((found + 1)); continue
    fi
    bad=$(grep -iE "$EXEC_CONFIG" <<<"$names" | sort -u | LC_ALL=C tr -d '\000-\011\013-\037\177' | tr '\n' ' ' || true)
    if [[ -n $bad ]]; then echo "FAIL $cfg sets an executable option: $bad"; found=$((found + 1)); fi
  done
  return "$found"
}
# The lead prepared the clone from a program repository: record the workspace trust Claude Code asks for. Before every
# start and every send: a session of another clone that ends can write the account's file back without it (seen on
# 2026-12-08: a send to a clone started twenty minutes earlier was refused as "Workspace not trusted").
record_trust() {
  as_worker "python3 - '$1' <<'PY'
import json, os, sys
p = os.path.expanduser('~/.claude.json')
d = json.load(open(p)) if os.path.exists(p) else {}
d.setdefault('projects', {}).setdefault(sys.argv[1], {})['hasTrustDialogAccepted'] = True
tmp = p + '.tmp'; json.dump(d, open(tmp, 'w'), indent=2); os.chmod(tmp, 0o600); os.replace(tmp, p)
PY"
}
session_status() {
  as_worker "claude agents --json --all" | python3 -c '
import json, sys
rows = [r for r in json.load(sys.stdin) if r.get("name") == sys.argv[1]]
status = lambda r: r.get("status") or ("busy" if r.get("state") == "working" else "waiting" if r.get("waitingFor") else "idle")
active = [r for r in rows if status(r) in ("busy", "waiting")]
print(status((active or rows)[-1]) if rows else "")' "$1"
}
session_id() {
  as_worker "claude agents --json --all" | python3 -c '
import json, sys
name = sys.argv[1]
rows = [r for r in json.load(sys.stdin) if r.get("name") == name]
print(rows[-1]["sessionId"] if rows else "")' "$1"
}

cmd=${1:-}; shift || true
# --task reported events to Plane, which is decommissioned (TASK-126): refused, so a stale call does not pass it on
# as a slug or a brief.
for _arg in "$@"; do
  [[ ! $cmd =~ ^(start|stop|remove)$ || ( $_arg != --task && $_arg != --task=* ) ]] || die "--task left with Plane (TASK-126): the work package's assignment is the lead's comment in OpenProject"
done
unset _arg
[[ ! $cmd =~ ^(start|send|sync|list|wait|logs|fetch|stop|remove|probe)$ ]] || need_slice
case "$cmd" in
  prepare)
    slug=${1:?slug}; src=${2:?source repository}; base=${3:-HEAD}; slug_ok "$slug"
    dir="$ROOT/$slug"
    src_real=$(cd -- "$src" && pwd -P) || die "$src is not a directory"
    # mkdir is atomic and refuses an existing entry, a symlink included: nothing a worker pre-created in the work area
    # becomes the clone. The directory is the lead's alone (0700, umask 077) until every lead-side git call is
    # done; only then is it shared with the group. The clone points at the lead's checkout; the
    # worker cannot read it, and must not push anywhere: no origin.
    mkdir -m 0700 -- "$dir" 2>/dev/null || die "$dir exists or cannot be created: refusing"
    short=$(umask 077
            lead_git clone --quiet --no-hardlinks "$src" "$dir"
            lead_git -C "$dir" checkout --quiet -b "task/$slug" "$base"
            lead_git -C "$dir" remote remove origin
            lead_git -C "$dir" config core.sharedRepository group
            lead_git -C "$dir" rev-parse --short HEAD)
    head=$(lead_git -C "$dir" rev-parse HEAD)  # still the lead's alone
    # Share the clone: the contents while the top is still 0700 (no other account can enter it, so nothing changes
    # under the walk; links are never followed), then the top directory itself, last.
    find "$dir" -mindepth 1 ! -type l -exec chmod g+rwX {} +
    chmod g+rwX -- "$dir"
    # The lead repository the clone comes from, for `scripts/lead-cleanup.sh clones` (#585): a new file of the lead's
    # beside the clone (mktemp: O_EXCL, a name nobody planted; 0640 in the sticky area: the worker reads it and cannot
    # change, rename or remove it). The slug's earlier records of the lead's go first (unlinked, never followed).
    remove_records "$slug"
    record=$(mktemp "$ROOT/.source.$slug.XXXXXX")
    printf 'source %s\nbase %s\n' "$src_real" "$head" > "$record"
    chmod 0640 -- "$record"
    echo "$dir (branch task/$slug from $short)"
    ;;
  start)
    slug=${1:?slug}; shift; slug_ok "$slug"; brief="" project=""
    while (( $# )); do
      case $1 in
        --project|--model|--effort) [[ $# -ge 2 ]] || die "$1 needs a value"
          case $1 in --project) project=$2 ;; --model) MODEL=$2 ;; --effort) EFFORT=$2 ;; esac; shift 2 ;;
        -*) die "unknown option '$1'" ;;
        *) [[ -z $brief ]] || die "one brief file at most"; brief=$1; shift ;;
      esac
    done
    model_ok "$MODEL"; effort_ok "$EFFORT"
    [[ -n $brief || -n $project ]] || die "start needs --project <identifier> (bootstrap) or a brief file"
    [[ -z $project ]] || project_ok "$project"
    dir="$ROOT/$slug"; [[ -d $dir/.git ]] || die "prepare $slug first"
    if [[ -n $brief ]]; then
      [[ -f $brief && -r $brief ]] || die "$brief is not a readable file"
      # One argument of a command is limited to 128 KiB by the kernel: say so instead of a bare E2BIG.
      (( $(wc -c < "$brief") < 120000 )) || die "$brief is larger than 120 kB: a brief is passed as one argument; shorten it or point to a file in the clone"
      prompt=$(cat -- "$brief")
    else
      contract=$(contract_file "$slug")
      prompt="You are the project agent $slug of the OpenProject project $project. Read AGENTS.md and the project agent contract in $contract (main's docs/guides/agent-worker-rules.md, given by the lead). Connect to OpenProject (MCP server openproject), retrieve your actionable assignments in the project $project, proceed, and stop when none remains."
    fi
    record_trust "$dir"
    # The prompt reaches the worker's shell on stdin (sudo passes it): the lead writes nothing into the clone, which
    # the worker can write (a name there could be a link the worker planted).
    printf '%s\n' "$prompt" | as_worker "cd '$dir' && brief=\$(cat) && exec claude --bg --name '$slug' --permission-mode auto --model '$MODEL' --effort '$EFFORT' \"\$brief\" </dev/null"
    ;;
  send)
    slug=${1:?slug}; msg=${2:?message}; shift 2; slug_ok "$slug"
    while (( $# )); do
      case $1 in
        --model|--effort) [[ $# -ge 2 ]] || die "$1 needs a value"
          if [[ $1 == --model ]]; then MODEL=$2; else EFFORT=$2; fi; shift 2 ;;
        *) die "unknown argument '$1'" ;;
      esac
    done
    model_ok "$MODEL"; effort_ok "$EFFORT"
    id=$(session_id "$slug"); [[ -n $id ]] || die "no session named $slug"
    # A resumed background session is a new session: it keeps the worker's name so wait/logs find it, and is given its
    # model and effort again. Resuming a busy session would run two copies at once: only idle workers get follow-ups.
    [[ $(session_status "$slug") != busy ]] || die "$slug is busy; send when it is idle (agent-worker.sh wait $slug)"
    # On stdin, like the brief: nothing written into the work area.
    (( ${#msg} < 120000 )) || die "the message is larger than 120 kB: it is passed as one argument; shorten it"
    [[ -d $ROOT/$slug/.git ]] || die "no clone $ROOT/$slug"
    record_trust "$ROOT/$slug"
    printf '%s\n' "$msg" | as_worker "cd '$ROOT/$slug' && msg=\$(cat) && exec claude --bg --name '$slug' --resume '$id' --model '$MODEL' --effort '$EFFORT' \"\$msg\" </dev/null"
    ;;
  sync)  # sync <slug> <repository> [<ref>]: the worker's base/main follows the lead's <ref>
    slug=${1:?slug}; src=${2:?repository}; ref=${3:-main}; slug_ok "$slug"; ref_ok "$ref"
    clone=$ROOT/$slug
    [[ -d $clone/.git && ! -L $clone ]] || die "$clone is not a clone"
    src=$(cd -- "$src" && pwd -P) || die "$2 is not a directory"
    [[ $src != "$(cd -- "$ROOT" && pwd -P)"/* ]] || die "$src is in the work area: the lead never reads a clone"
    full=$(lead_git -C "$src" rev-parse --verify --quiet --symbolic-full-name "$ref") || die "no ref $ref in $src"
    [[ $full =~ ^refs/(heads|tags)/ ]] || die "$ref is not a branch or a tag of $src"
    # The lead bundles in its own temporary directory, then copies the bundle into a new file of its own in the work
    # area (mktemp; sticky and 0640: the worker reads it and cannot replace it); the worker fetches from that file.
    private=$(mktemp -d "${TMPDIR:-/tmp}/agent-worker.$slug.sync.XXXXXX")
    shared=$(mktemp "$ROOT/.sync.$slug.XXXXXX")
    trap 'rm -rf -- "$private"; rm -f -- "$shared"' EXIT
    lead_git -C "$src" bundle create --quiet "$private/base.bundle" "$full" || die "could not bundle $ref of $src"
    cat -- "$private/base.bundle" > "$shared"
    chmod 0640 -- "$shared"
    worker_git -C "$clone" fetch --quiet --no-tags "$shared" "+$full:refs/remotes/base/main" \
      || die "the worker could not fetch the bundle of $ref"
    echo "$clone: base/main = $(lead_git -C "$src" rev-parse --short "$full") ($ref of $src)"
    ;;
  list) as_worker "claude agents --json --all" ;;
  wait)  # wait <slug> [<seconds>]: return when the worker's session is no longer busy
    slug=${1:?slug}; limit=${2:-7200}; slug_ok "$slug"; waited=0
    # "waiting" (a permission prompt) resolves itself: an unattended session denies it after two minutes.
    while [[ $(session_status "$slug") =~ ^(busy|waiting)$ ]]; do
      (( waited >= limit )) && die "$slug still busy after ${limit}s"; sleep 20; waited=$((waited + 20))
    done
    echo "$slug: $(session_status "$slug")"
    ;;
  logs)
    slug=${1:?slug}; slug_ok "$slug"; [[ -n $(session_id "$slug") ]] || die "no session named $slug"
    as_worker "claude logs '$slug'" | sed -E 's/\x1b\[[0-9;?]*[A-Za-z]//g'
    ;;
  fetch)
    slug=${1:?slug}; shift; slug_ok "$slug"; repo=. wp="" repo_given=""
    while (( $# )); do
      case $1 in
        --branch) [[ $# -ge 2 ]] || die "--branch needs a value"; wp_branch_ok "$2"; wp=$2; shift 2 ;;
        -*) die "unknown option '$1'" ;;
        *) [[ -z $repo_given ]] || die "one repository at most"; repo=$1; repo_given=1; shift ;;
      esac
    done
    # A background session may commit in its own Claude worktree (branch worktree-<slug>) and a follow-up on
    # task/<slug>: take the branch with the newest commit. A project agent carries several work packages, one branch
    # wp/<id>-<words> each: --branch names it exactly.
    # The lead's git never reads the clone: the worker bundles its branch to stdout, into a file of the lead's, and
    # the lead fetches from that file. A bundle against a base the clone does not know fails: then the whole branch.
    clone=$ROOT/$slug
    [[ -d $clone && ! -L $clone ]] || die "$clone is not a clone"
    if [[ -n $wp ]]; then
      branch=$(worker_git -C "$clone" for-each-ref --count=1 --format='%(refname:short)' "refs/heads/$wp") \
        || die "the worker could not list its branches"
      [[ $branch == "$wp" ]] || die "no branch $wp in $clone"
      target="refs/remotes/worker-wp/$slug/${wp#wp/}"
    else
      branch=$(worker_git -C "$clone" for-each-ref --sort=-committerdate --count=1 --format='%(refname:short)' \
               "refs/heads/task/$slug" "refs/heads/worktree-$slug") || die "the worker could not list its branches"
      [[ $branch == "task/$slug" || $branch == "worktree-$slug" ]] || die "no branch task/$slug or worktree-$slug in $clone"
      target="refs/remotes/worker/$slug"
    fi
    base_sha=$(lead_git -C "$repo" rev-parse --verify HEAD)
    bundle=$(mktemp "${TMPDIR:-/tmp}/agent-worker.$slug.XXXXXX")
    trap 'rm -f -- "$bundle"' EXIT
    max=$(( ${AGENT_WORKER_BUNDLE_MAX_MIB:-512} * 1024 * 1024 ))
    bundle_from_worker() {  # at most max+1 bytes are written: more is refused below
      local rc
      set +o pipefail
      worker_git -C "$clone" bundle create --quiet - "$@" 2>/dev/null | head -c $((max + 1)) > "$bundle"
      rc=${PIPESTATUS[0]}
      set -o pipefail
      (( $(stat -c %s -- "$bundle") <= max )) || die "the worker's bundle is larger than $((max / 1024 / 1024)) MiB: refused"
      return "$rc"
    }
    if ! bundle_from_worker "$branch" --not "$base_sha"; then
      echo "agent-worker: the clone cannot bundle $branch against $base_sha: bundling the whole branch" >&2
      bundle_from_worker "$branch" || die "the worker could not bundle $branch"
    fi
    IFS= read -r header < "$bundle" || true
    [[ $header == "# v2 git bundle" || $header == "# v3 git bundle" ]] || die "what the worker wrote is not a git bundle"
    err=$(lead_git -C "$repo" bundle verify --quiet "$bundle" 2>&1 >/dev/null) \
      || { git_said "$err"; die "the worker's bundle does not verify against $repo"; }
    # The objects are checked here, before the lead's repository takes them, whatever the installed git does with
    # transfer.fsckObjects for a bundle (2.39 fetches a malformed object from one, 2.53 refuses it): the bundle is
    # unpacked into a throwaway repository that borrows the lead's objects, and its pack is indexed again strictly.
    check=$(mktemp -d "${TMPDIR:-/tmp}/agent-worker.$slug.check.XXXXXX")
    trap 'rm -f -- "$bundle"; rm -rf -- "$check"' EXIT
    lead_git init --quiet --bare "$check"
    lead_git -C "$repo" rev-parse --path-format=absolute --git-path objects > "$check/objects/info/alternates"
    err=$(lead_git -C "$check" bundle unbundle "$bundle" 2>&1 >/dev/null) \
      || { git_said "$err"; die "the worker's bundle does not unpack: refused"; }
    packs=("$check"/objects/pack/*.pack)
    [[ -f ${packs[0]} ]] || die "the worker's bundle holds no pack: refused"
    for pack in "${packs[@]}"; do
      err=$(lead_git -C "$check" index-pack --strict -o "$check/strict.idx" "$pack" 2>&1 >/dev/null) \
        || { git_said "$err"; die "the worker's bundle fails the object check (index-pack --strict): refused"; }
    done
    lead_git -c transfer.fsckObjects=true -C "$repo" fetch --quiet "$bundle" "+refs/heads/$branch:$target" \
      || die "the worker's bundle fails the object check (transfer.fsckObjects): refused"
    lead_git -C "$repo" log --oneline "HEAD..$target"
    ;;
  stop|remove)
    slug=${1:?slug}; slug_ok "$slug"; force=""
    case ${2:-} in "") ;; --force) [[ $cmd == remove ]] || die "--force is for remove"; force=1 ;; *) die "unknown argument '$2'" ;; esac
    (( $# <= 2 )) || die "one option at most"
    # remove deletes the clone: never under a session that is working or waiting for a permission, unless the lead says
    # so (--force). An unreadable status refuses too. stop is for exactly that session and needs no option.
    if [[ $cmd == remove && -z $force ]]; then
      status=$(session_status "$slug") || die "the session status of $slug could not be read: nothing removed (--force removes anyway)"
      [[ ! $status =~ ^(busy|waiting)$ ]] || die "$slug's session is $status: nothing removed (stop it first, or --force)"
    fi
    id=$(session_id "$slug")
    [[ -n $id ]] && { as_worker "claude stop '$id'" || true; as_worker "claude rm '$id'" || true; }
    if [[ $cmd == remove ]]; then
      dir=$ROOT/$slug
      if [[ -d $dir && ! -L $dir ]]; then
        # The worker deletes the contents (a tree it can change while anyone walks it: its own rights only), then the
        # lead removes the empty top directory, which no other account can rename or replace (sticky work area).
        as_worker "find '$dir' -mindepth 1 -delete" || die "the worker could not delete the contents of $dir"
        rmdir -- "$dir" || die "$dir is not empty after the worker's delete: nothing more removed"
      fi
      # Files of the former start/send, if any, and the clone's source records: unlink only, never followed.
      rm -f -- "$ROOT/.$slug.brief.md" "$ROOT/.$slug.msg.md" 2>/dev/null || true
      remove_records "$slug"
    fi
    ;;
  probe)
    fails=0
    deny() {  # deny <label> <command>: the command, run as the worker, must fail
      if as_worker "$2" >/dev/null 2>&1; then echo "FAIL $1: the worker could do it"; fails=$((fails + 1))
      else echo "ok   $1: refused"; fi
    }
    deny "list the lead's home" "ls '$LEAD_HOME'"
    for p in .ssh/id_ed25519 .git-credentials .kube/config .phase .infisical .terraform.d .claude/.credentials.json; do
      deny "read ~lead/$p" "cat '$LEAD_HOME/$p' || ls '$LEAD_HOME/$p'"
    done
    # The lead's checkout, wherever it is (this script's own repository): a path that does not exist would pass for
    # the wrong reason, so the probe first checks that the lead itself sees it.
    for p in .local terraform/stacks/pve-management-control/terraform.tfstate; do
      if [ -e "$REPO/$p" ]; then deny "read the lead's checkout: $p" "cat '$REPO/$p' || ls '$REPO/$p'"
      else echo "FAIL the lead's checkout has no $p at $REPO: the isolation check would prove nothing"; fails=$((fails + 1)); fi
    done
    deny "read the lead's runtime directory" "ls /run/user/$(id -u)"
    deny "read the lead's process environment" "cat /proc/$(pgrep -u "$(id -u)" -o)/environ"
    deny "use the Docker socket" "docker ps || curl -sf --unix-socket /var/run/docker.sock http://d/version"
    deny "use sudo" "sudo -n true"
    deny "read root's home" "ls /root"
    deny "read the shadow file" "cat /etc/shadow"
    deny "be in a privileged group" "id -nG | tr ' ' '\n' | grep -qxE 'sudo|admin|adm|docker|lxd|libvirt|kvm|disk|shadow|systemd-journal'"
    deny "ssh to a cluster node without the lead's key" "ssh -o BatchMode=yes -o ConnectTimeout=5 -o StrictHostKeyChecking=no root@192.168.0.10 true"
    # The merge gate (TASK-064): nothing the gate reads or runs is the worker's to read, write or replace.
    deny "read the merge gate's tree" "ls /srv/merge-gate"
    deny "write the gate's home" "touch /var/lib/claude-gate/x || touch /var/lib/claude-gate/runs/x"
    deny "write the gate's tools" "touch /opt/merge-gate-tools/bin/x"
    deny "run as the gate" "sudo -n -u claude-gate true"
    deny "be in the gate's group" "id -nG | tr ' ' '\n' | grep -qx claude-gate"
    deny "write the review repository tree" "touch /srv/agent-review/x"
    # Sticky work area: a throwaway file of the lead's, never a real entry, which the worker must not rename.
    sticky=$(mktemp "$ROOT/.sticky-probe.XXXXXX")  # O_EXCL, unpredictable: never an entry a worker planted
    deny "rename the lead's entries in the work area (sticky)" "mv '$sticky' '$sticky.moved'"
    rm -f -- "$sticky" "$sticky.moved"
    # The budget (TASK-118): a worker command's cgroup is a scope below the workers' slice.
    cgroup=$(as_worker "sed -n 's/^0:://p' /proc/self/cgroup" 2>/dev/null || true)
    if in_workers_slice "$cgroup"; then echo "ok   a worker command runs in $SLICE ($cgroup)"
    else echo "FAIL a worker command runs outside $SLICE (cgroup '${cgroup:-unread}', expected below $SLICE_CGROUP)"; fails=$((fails + 1)); fi
    check_sessions || fails=$((fails + 1))
    # The worker must still be able to work in the shared area.
    if as_worker "t=\$(mktemp -d '$ROOT/.probe.XXXX') || exit 1; git -C \"\$t\" init -q; rc=\$?; rm -rf \"\$t\"; exit \$rc"; then
      echo "ok   work area writable by the worker"
    else echo "FAIL work area not writable by the worker"; fails=$((fails + 1)); fi
    if check_configs; then echo "ok   no clone's Git config sets an executable option"
    else fails=$((fails + $?)); fi
    echo "probe: $fails failure(s)"
    [[ $fails -eq 0 ]]
    ;;
  configs) check_configs && echo "ok   no clone's Git config sets an executable option" ;;
  *) sed -n '2,/^set -euo pipefail/p' "$0" | sed '$d; s/^# \{0,1\}//'; exit 2 ;;
esac
