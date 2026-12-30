#!/usr/bin/env bash
# Lead-side helper for delegated worker sessions that run as the unprivileged account claude-worker (TASK-048,
# docs/guides/engineering-orchestration.md). Run by the lead (operator account) only; it uses sudo -u to act
# as the worker and never the other way round.
#
# A worker is named by <worker> (#643): a repository, <organization>/<repository> as structure.yaml's `forgejo` has it
# (clone <root>/<organization>/<repository>, session name "Worker - <repository>", key <repository>), or a slug (a
# task-named clone <root>/<slug>, session name and key <slug>; kept for the clones that exist).
#
#   agent-worker.sh prepare <worker> <source-repo> [<base-ref>]  clone into the work area on branch task/<key>; the
#                                                              source is recorded in <root>/.source.<file key>.XXXXXX
#                                                              (the lead's file; read by lead-cleanup.sh clones; file
#                                                              key: the slug, or <organization>+<repository>). A
#                                                              repository's <root>/<organization> is the agent_worker
#                                                              role's directory
#   agent-worker.sh start <worker> --project <identifier> [--model M] [--effort E] [--make-room]
#                                                              start a project agent there from bootstrap text only
#   agent-worker.sh start <worker> <brief-file> [--model M] [--effort E] [--make-room]   ... or from a brief file
#   agent-worker.sh send <worker> <message>|--notify [--resume] [--make-room]
#                                                              resume the worker's conversation with a message, or with
#                                                              the fixed notice; refused while it has a live session
#                                                              (that one gets the lead's message: `status` names it)
#                                                              unless --resume, which stops a live idle session first;
#                                                              the same conversation continues (no model or effort
#                                                              flag: it keeps the ones it was started with), or nothing
#   agent-worker.sh status <worker> [--work <classes>] [--stall <minutes>]
#                                                              its live session (short id, state, pid), or none; then
#                                                              its worker state and the facts (#688): exit 4 stalled,
#                                                              5 crashed, never restarted. --work: what the lead read in
#                                                              OpenProject for the repository's work packages assigned
#                                                              to the worker account, `none` or
#                                                              <class>:<id>[,<id>...][/<class>:...], classes impl
#                                                              (Implementation), ci (Waiting for CI, Publication,
#                                                              Integration), review, operator (Waiting for Approval,
#                                                              Blocked), ready; without it the state says "work not read"
#   agent-worker.sh reap --claimed <workers>|none|all [--grace <minutes>]
#                                                              stop every live worker session idle longer than the grace
#                                                              (AGENT_WORKER_IDLE_GRACE_MINUTES, 30), except a session of
#                                                              a worker named in --claimed (comma-separated: the workers
#                                                              whose repository has a work package in Implementation
#                                                              claimed by the worker account, read on the lead's side:
#                                                              make agent-worker-reap, or the dispatcher; all: none is
#                                                              stopped). Its clone, branches and conversation stay
#   agent-worker.sh sync <worker> <repository> [<ref>]         the lead bundles <ref> (default main); the worker
#                                                              fetches it as base/main
#   agent-worker.sh list | logs <worker> | wait <worker> [sec] worker sessions / recent output / until idle
#   agent-worker.sh fetch <worker> [<repo>] [--branch wp/<id>-<words>]   fetch task/<key> (or the work package
#                                                              branch) into <repo> as worker/<key> (or
#                                                              worker-wp/<key>/<id>-<words>), through a bundle the
#                                                              worker writes: the lead's git never reads a clone
#
# Launch limits (#643), checked by start and send under one lock (AGENT_WORKER_LOCK, a file in a directory of the lead's
# own without access for group and others; also taken by reap, stop and remove), held until the new session is listed
# (AGENT_WORKER_LAUNCH_WAIT, 5 to 600 s, 30; not listed in time: exit 3): one live session per worker (a row of
# `claude agents --json` with a pid, matched by its name or its directory), at most AGENT_WORKER_MAX_LIVE live worker
# sessions in all (4, never more).
# --make-room (with --claimed, as reap): at the limit, the other worker's session idle the longest whose worker is not
# claimed is stopped first (none: refused). Every
# stop of an idle session (reap, --make-room, send --resume) reads the list again first and skips a session no longer
# idle. Every call made as the worker under the lock has a time limit. Every session starts with
# `--remote-control "<name>"`: the worker's own conversation on the operator's account. Idle since: its job's last state
# change (state.json updatedAt; one in the future: its start), else the lead's first look at it idle (a record beside the
# lock). Two organizations' repositories of the same name are refused (the name is the worker's key).
#
# Model and effort: --model/--effort, else AGENT_WORKER_MODEL/AGENT_WORKER_EFFORT, else claude-sonnet-5-5 and medium,
# on start only. send resumes the worker's newest conversation with no option but --bg and --resume (#687: on 2.1.347
# any option passed with --resume, --name and --remote-control included, starts a copy under a new id; the session keeps
# its own saved name, Remote Control setting, model and effort): it is refused when that conversation's transcript is
# missing, and a session that comes up under another id is stopped, its record removed (claude rm, which keeps every
# conversation; only for a copy in the clone itself, never one in a worktree), and the send refused, never kept as a
# fresh conversation under the worker's name. The bootstrap text names the agent, the project
# identifier and the contract: main's docs/guides/agent-worker-rules.md of this repository, written as a new file of
# the lead's in the work area that the worker can read and not change (sticky, 0640). Nothing else is interpolated.
#   agent-worker.sh stop <worker> | remove <worker> [--force]  stop its live sessions by short id (clone, branches and
#                                                              conversation stay) / delete the clone and its record;
#                                                              remove refuses a busy or waiting session unless --force;
#                                                              neither for an organization's directory; remove only for
#                                                              a clone (a .git directory), moved aside under the lock and
#                                                              deleted after it is released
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
# The claims come from --claimed only (parse_claimed), never from the environment (#688 review).
unset WORKER_CLAIMS CLAIMS_GIVEN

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
# A lead session started before it joined the work group does not have it yet: re-run with it. sudo resets the
# environment, so every AGENT_WORKER_* setting this script reads is passed on (#824: a model or effort chosen by
# AGENT_WORKER_MODEL/_EFFORT was silently dropped; tests/agent-worker.py checks the list against the script).
if ! id -nG | tr ' ' '\n' | grep -qxF -- "$GROUP" && [[ -z ${AGENT_WORKER_REEXEC:-} ]]; then
  exec sudo -n -u "$(id -un)" -g "$GROUP" AGENT_WORKER_REEXEC=1 AGENT_WORKER_USER="$WORKER" AGENT_WORKER_ROOT="$ROOT" \
    AGENT_WORKER_GROUP="$GROUP" AGENT_WORKER_SLICE="$SLICE" \
    AGENT_WORKER_LOCK="${AGENT_WORKER_LOCK:-}" AGENT_WORKER_MAX_LIVE="${AGENT_WORKER_MAX_LIVE:-}" \
    AGENT_WORKER_IDLE_GRACE_MINUTES="${AGENT_WORKER_IDLE_GRACE_MINUTES:-}" AGENT_WORKER_STALL_MINUTES="${AGENT_WORKER_STALL_MINUTES:-}" \
    AGENT_WORKER_LAUNCH_WAIT="${AGENT_WORKER_LAUNCH_WAIT:-}" AGENT_WORKER_LOCK_WAIT="${AGENT_WORKER_LOCK_WAIT:-}" \
    AGENT_WORKER_MODEL="${AGENT_WORKER_MODEL:-}" AGENT_WORKER_EFFORT="${AGENT_WORKER_EFFORT:-}" \
    AGENT_WORKER_CONTRACT_REF="${AGENT_WORKER_CONTRACT_REF:-}" \
    AGENT_WORKER_BUNDLE_MAX_MIB="${AGENT_WORKER_BUNDLE_MAX_MIB:-}" -- "$0" "$@"
fi

die() { echo "agent-worker: $*" >&2; exit 2; }
# address <worker>: a slug (a task-named clone) or <organization>/<repository> (#643). Sets slug (the argument as
# given), dir (the clone), org (empty for a slug), key (refs, branch names, the agent's name in its bootstrap), fkey
# (the lead's files in the work area and the temporary names: '+' is in no slug, so the two forms never share one) and
# name (the session's name).
address() {
  if [[ $1 =~ ^[a-z0-9][a-z0-9._-]{0,62}$ ]]; then
    slug=$1 org="" key=$1 fkey=$1 name=$1
  elif [[ $1 =~ ^([A-Za-z0-9][A-Za-z0-9._-]{0,62})/([A-Za-z0-9][A-Za-z0-9._-]{0,62})$ && $1 != *..* ]]; then
    slug=$1 org=${BASH_REMATCH[1]} key=${BASH_REMATCH[2]} fkey="${BASH_REMATCH[1]}+${BASH_REMATCH[2]}"
    name="Worker - ${BASH_REMATCH[2]}"
  else
    die "invalid worker '$1' (a slug, or <organization>/<repository>)"
  fi
  dir=$ROOT/$slug
}
# The organizations of the program's repositories: structure.yaml's `forgejo: <organization>/<repository>` values in
# this repository (read as text; no second list). Only the one-line flow form that file uses is read
# (`<project>: {identifier: …, forgejo: <organization>/<repository>}`); a block-style entry would not be seen. Empty
# when the file is absent (a copy of the script elsewhere).
organizations() {
  local f=$REPO/services/openproject/structure.yaml
  [[ -f $f ]] || return 0
  sed -nE 's/.*[{ ,]forgejo: *([A-Za-z0-9][A-Za-z0-9._-]{0,62})\/[A-Za-z0-9][A-Za-z0-9._-]{0,62} *[},].*/\1/p' -- "$f" | sort -u
}
is_organization() { organizations | grep -qxF -- "$1"; }
# not_organization: a slug never names an organization's directory (review 1 of #643: a lowercase organization is a
# valid slug, and its directory holds every clone of that organization, so stop or remove would reach them all): an
# organization of structure.yaml, or a directory without a .git of its own that holds a clone.
not_organization() {
  local e
  [[ -z $org ]] || return 0
  ! is_organization "$slug" || die "$slug is an organization's directory, not a worker: name the worker as $slug/<repository>"
  if [[ -d $dir && ! -e $dir/.git && ! -L $dir/.git ]]; then
    for e in "$dir"/*/.git; do
      [[ ! -d $e || -L $e ]] || die "$dir holds clones and is none itself (an organization's directory?): name the worker as $slug/<repository>"
    done
  fi
  return 0
}
# need_clone: remove deletes only a clone (a real .git directory), never an organization's directory. A clone without
# the lead's source record (made before #585, accepted by lead-cleanup through its reflog) is still a clone.
need_clone() {
  not_organization
  [[ -d $dir && ! -L $dir && -d $dir/.git && ! -L $dir/.git ]] || die "$dir is not a clone (no .git directory): nothing done"
}
# A repository name is one worker's key, session name and refs: two organizations with the same repository name would
# share them, so the second is refused. Only the organizations' directories are looked at (structure.yaml's, the
# lead's own: review 2 of #643), never a directory a worker could make.
need_unique_key() {
  local o d
  [[ -n $org ]] || return 0
  while read -r o; do
    [[ -n $o && $o != "$org" ]] || continue
    d=$ROOT/$o
    [[ -d $d && ! -L $d && -O $d ]] || continue
    [[ ! -e $d/$key && ! -L $d/$key ]] || die "$d/$key exists: the repository name $key would name two workers"
  done < <(organizations)
}
# Strict patterns for everything the bootstrap text, a claude option or a ref name takes from an argument.
project_ok() { [[ $1 =~ ^[a-z0-9][a-z0-9-]{0,62}$ ]] || die "invalid project identifier '$1'"; }
model_ok() { [[ $1 =~ ^(claude-[a-z0-9]+(-[a-z0-9]+){0,6}|opus|sonnet|haiku|fable)$ ]] || die "invalid model '$1'"; }
effort_ok() { [[ $1 =~ ^(low|medium|high|xhigh|max)$ ]] || die "invalid effort '$1'"; }
ref_ok() { [[ $1 =~ ^[A-Za-z0-9][A-Za-z0-9._/-]{0,99}$ && $1 != *..* && $1 != *//* && $1 != */ && $1 != *.lock ]] || die "invalid ref '$1'"; }
wp_branch_ok() { [[ $1 =~ ^wp/[1-9][0-9]{0,6}-[a-z0-9]+(-[a-z0-9]+){0,11}$ && ${#1} -le 100 ]] || die "invalid work package branch '$1' (wp/<id>-<words>)"; }
MODEL=${AGENT_WORKER_MODEL:-claude-sonnet-5-5}
EFFORT=${AGENT_WORKER_EFFORT:-medium}
# The launch limits (#643): never more than four live worker sessions, whatever the environment says.
MAX_LIVE=${AGENT_WORKER_MAX_LIVE:-4}
[[ $MAX_LIVE =~ ^[1-4]$ ]] || die "AGENT_WORKER_MAX_LIVE must be 1 to 4"
GRACE=${AGENT_WORKER_IDLE_GRACE_MINUTES:-30}
LOCK=${AGENT_WORKER_LOCK:-$LEAD_HOME/.cache/agent-worker/launch.lock}
LOCK_WAIT=${AGENT_WORKER_LOCK_WAIT:-60}
LAUNCH_WAIT=${AGENT_WORKER_LAUNCH_WAIT:-30}
# Stalled (#688): a busy or waiting session whose job changed nothing for this many minutes (5 to 1440), or an idle one
# while its repository has a work package in Implementation. Reported by status, never restarted.
STALL=${AGENT_WORKER_STALL_MINUTES:-60}
for _n in "$GRACE" "$LOCK_WAIT" "$LAUNCH_WAIT" "$STALL"; do [[ $_n =~ ^[0-9]{1,5}$ ]] || die "a minute or second count is not a number: '$_n'"; done
unset _n
# A launch holds the lock until its session is listed: a wait too short to see it would let the next start count
# without it (review 1 of #643), so there is a floor.
(( LAUNCH_WAIT >= 5 && LAUNCH_WAIT <= 600 )) || die "AGENT_WORKER_LAUNCH_WAIT must be 5 to 600 seconds"
(( STALL >= 5 && STALL <= 1440 )) || die "AGENT_WORKER_STALL_MINUTES must be 5 to 1440"
# Every call made as the worker while the lock is held has a limit (seconds): a call that hangs (a FIFO the worker put
# where a file was expected, a claude that does not answer) must not keep the lock for ever.
CALL_LIMIT=60
[[ $LOCK == /* && $LOCK != *[[:cntrl:]]* && $LOCK != */ ]] || die "AGENT_WORKER_LOCK must be an absolute file path"
# The notice a worker gets to look at its work: fixed text, no task detail (#643). The dispatcher sends the same words.
NOTICE="Check your assigned work packages and execute the next actionable one."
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
# OOMPolicy=continue (#1066): when the kernel kills a process of the scope (a browser first: dokulab-browser raises its
# processes' oom_score_adj to 800), the scope and the sessions in it go on; the default (stop) would end them all. The
# first `claude --bg` leaves the sessions' supervisor in its scope, so every later session runs there too: this reaches
# them when the supervisor starts again, and dokulab-browser refuses to start a browser while its scope says stop. No
# MemoryMax: it would be one cap for every session in that one scope (the slice's MemoryHigh reclaims).
in_slice=(sudo -n systemd-run --quiet --scope --expand-environment=no --slice="$SLICE" -p OOMPolicy=continue --)
need_slice() {  # the slice must be installed: refuse otherwise (one line, naming the role)
  local state
  state=$(systemctl show -p LoadState --value -- "$SLICE" 2>/dev/null || true)
  [[ $state == loaded ]] || die "the workers' slice $SLICE is not installed (LoadState '${state:-unknown}'): apply the agent_worker role (make agent-worker-configure); no worker command runs outside the budget"
}
# fd 9 (the launch lock) is never passed on: a worker process that kept it would hold the lock.
as_worker() { "${in_slice[@]}" sudo -n -u "$WORKER" -H bash -lc "$1" 9>&-; }
# as_worker_t <seconds> <command>: the same, killed after that many seconds (calls made while the lock is held).
as_worker_t() { timeout -k 5 "$1" "${in_slice[@]}" sudo -n -u "$WORKER" -H bash -lc "$2" 9>&-; }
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
# WORKER_GIT_LIMIT: empty, or a time limit worker_git_t sets for its call (bash's dynamic scope).
WORKER_GIT_LIMIT=()
worker_git() { "${WORKER_GIT_LIMIT[@]}" "${in_slice[@]}" sudo -n -u "$WORKER" -H -- git -c core.fsmonitor=false "$@"; }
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
# The clones: <root>/<slug>, and <root>/<organization>/<repository> below a directory of the work area that is no
# clone itself (#643). An organization's directory (structure.yaml) is always descended into, and a .git in it is
# listed in ORG_GIT (check_configs fails on it: it would hide the clones below). Sets CLONES and ORG_GIT; no link is
# followed.
clone_dirs() {
  local d e orgs
  CLONES=() ORG_GIT=()
  orgs=$(organizations)
  for d in "$ROOT"/*/; do
    d=${d%/}
    [[ -L $d ]] && continue
    if grep -qxF -- "${d##*/}" <<<"$orgs"; then
      [[ ! -e $d/.git && ! -L $d/.git ]] || ORG_GIT+=("$d")
    elif [[ -e $d/.git || -L $d/.git ]]; then CLONES+=("$d"); continue; fi
    for e in "$d"/*/; do
      e=${e%/}
      [[ ! -L $e && ( -e $e/.git || -L $e/.git ) ]] && CLONES+=("$e")
    done
  done
  return 0
}
check_configs() {  # prints one FAIL line per offending clone config; returns the number of them
  local cfg names bad found=0 d content
  local -a configs=()
  clone_dirs
  for d in "${ORG_GIT[@]}"; do
    echo "FAIL $d/.git: an organization's directory holds a .git (it would hide the clones below)"; found=$((found + 1))
  done
  for d in "${CLONES[@]}"; do
    if [[ -L $d/.git || ( -e $d/.git && ! -d $d/.git ) ]]; then
      echo "FAIL $d/.git is not a directory (a gitdir file or link can point anywhere)"; found=$((found + 1))
    fi
    configs+=("$d/.git/config" "$d/.git/config.worktree" "$d"/.git/worktrees/*/config.worktree)
  done
  for cfg in "${configs[@]}"; do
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
# 2026-12-08: a send to a clone started twenty minutes earlier was refused as "Workspace not trusted"). Under the launch
# lock (launch): two launches at once would race on the one temporary name (#643).
record_trust() {
  as_worker_t "$CALL_LIMIT" "python3 - '$1' <<'PY'
import json, os, sys
p = os.path.expanduser('~/.claude.json')
d = json.load(open(p)) if os.path.exists(p) else {}
d.setdefault('projects', {}).setdefault(sys.argv[1], {})['hasTrustDialogAccepted'] = True
tmp = p + '.tmp'; json.dump(d, open(tmp, 'w'), indent=2); os.chmod(tmp, 0o600); os.replace(tmp, p)
PY"
}
agents_json() { as_worker_t "$CALL_LIMIT" "claude agents --json --all" </dev/null; }
# sessions <mode>: reads `claude agents --json --all` on stdin; the worker's rows are those named $name or whose
# directory is the clone $dir or below it (a Claude worktree), resolved. Live: a row with a pid (observed on 2.1.347:
# only a running session has one; the supervisor's spare process is not listed). Modes: status (the worker's busy or
# waiting session, else its newest), resume (the newest conversation id of the worker), live ("<short id> <status>
# <pid>" per live session of the worker), shorts (the short id of each of the worker's rows), count (live worker
# sessions in all), idle ("<short id> <started, epoch s> <name>" per live idle session of another worker),
# check <short id> (the state of that live session, of any worker, or "gone": read again right before a stop),
# liveid ("<short id> <conversation id> <clone|other>" per live session of the worker: clone when its directory is the
# clone itself, other for a Claude worktree below it or anything else), pick ("<short id> <status> <started, epoch s>"
# of the worker's busy or waiting live session, else its newest live one; empty without), rows (the worker's rows).
# idle prints "<short id> <started> <claimed 0|1> <clone|outside|independent> <name>" (idle_rows): claimed when the row
# belongs to a worker of
# $WORKER_CLAIMS (lines "<session name>\t<clone>" made by parse_claimed; the single line "*": every row).
SESSIONS_PY='
import json, os, re, sys
mode, name, clone, wanted = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
try:
    rows = json.load(sys.stdin)
except ValueError:
    sys.exit("agent-worker: the session list is not JSON")
if not isinstance(rows, list):
    sys.exit("agent-worker: the session list is not a list")
rows = [r for r in rows if isinstance(r, dict)]
clone = os.path.realpath(clone) if clone else ""
def mine(r):
    if name and r.get("name") == name:
        return True
    cwd = r.get("cwd")
    if not clone or not isinstance(cwd, str):
        return False
    cwd = os.path.realpath(cwd)
    return cwd == clone or cwd.startswith(clone + "/")
def live(r):
    pid = r.get("pid")
    return isinstance(pid, int) and not isinstance(pid, bool) and pid > 0
def status(r):
    if r.get("status"):
        return r["status"]
    if "state" not in r and "waitingFor" not in r:
        return "unknown"   # nothing says idle: kept, never reaped (#688 review)
    return "busy" if r.get("state") == "working" else "waiting" if r.get("waitingFor") else "idle"
def short(r):
    for value in (r.get("id"), str(r.get("sessionId") or "")[:8]):
        if isinstance(value, str) and re.fullmatch(r"[0-9a-f]{8}", value):
            return value
    return "?"
def started(r):
    value = r.get("startedAt")
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0 else 0
word = lambda text, extra="": re.sub(r"[^A-Za-z0-9_." + extra + "-]", "?", str(text))[:40]
claims = [line.split("\t", 1) for line in os.environ.get("WORKER_CLAIMS", "").splitlines() if line]
def claimed(r):
    for claim in claims:
        if claim == ["*"]:
            return True
        cname, cdir = (claim + [""])[:2]
        cwd = r.get("cwd")
        if r.get("name") == cname:
            return True
        if cdir and isinstance(cwd, str):
            cdir, cwd = os.path.realpath(cdir), os.path.realpath(cwd)
            if cwd == cdir or cwd.startswith(cdir + "/"):
                return True
    return False
own = sorted((r for r in rows if mine(r)), key=started)
if mode == "status":
    active = [r for r in own if status(r) in ("busy", "waiting")]
    print(word(status((active or own)[-1])) if own else "")
elif mode == "resume":
    ids = [r["sessionId"] for r in own if isinstance(r.get("sessionId"), str)
           and re.fullmatch(r"[A-Za-z0-9-]{1,80}", r["sessionId"])]
    print(ids[-1] if ids else "")
elif mode == "live":
    for r in own:
        if live(r):
            print(short(r), word(status(r)), r["pid"])
elif mode == "shorts":
    print("\n".join(sorted({short(r) for r in own} - {"?"})))
elif mode == "count":
    print(sum(live(r) for r in rows))
elif mode == "idle":
    area = os.path.realpath(os.environ["WORKER_AREA"])
    prefixes = [p for p in os.environ.get("WORKSPACE_PREFIXES", "").split() if p]
    def clone_of(r):
        """The clone under the work area the row runs in (its directory or a Claude worktree below it), or why the row
        belongs to no worker of the program: outside (not below the work area, or no clone there) or independent (a
        workspace prefix of an independent project, structure.yaml)."""
        cwd = r.get("cwd")
        if not isinstance(cwd, str) or not cwd.startswith("/"):
            return "outside"
        cwd = os.path.realpath(cwd)
        if not cwd.startswith(area + "/"):
            return "outside"
        parts = cwd[len(area) + 1:].split("/")
        if any(parts[0].startswith(p) for p in prefixes):
            return "independent"
        for depth in (1, 2):
            candidate = os.path.join(area, *parts[:depth])
            if len(parts) >= depth and os.path.isdir(os.path.join(candidate, ".git")) \
                    and not os.path.islink(os.path.join(candidate, ".git")) and not os.path.islink(candidate) \
                    and re.fullmatch(r"[A-Za-z0-9/._-]{1,300}", candidate):
                return candidate
        return "outside"
    for r in rows:
        if live(r) and status(r) == "idle" and short(r) != "?" and not mine(r):
            print(short(r), int(started(r) // 1000), int(claimed(r)), clone_of(r), word(r.get("name") or "-", " "))
elif mode == "check":
    found = [r for r in rows if live(r) and short(r) == wanted]
    print(word(status(found[-1])) if found else "gone")
elif mode == "pick":
    alive = [r for r in own if live(r)]
    active = [r for r in alive if status(r) in ("busy", "waiting")]
    if alive:
        r = (active or alive)[-1]
        print(short(r), word(status(r)), int(started(r) // 1000))
elif mode == "rows":
    print(len(own))
elif mode == "liveid":
    for r in own:
        if live(r):
            sid = r.get("sessionId")
            cwd = r.get("cwd")
            at = "clone" if isinstance(cwd, str) and clone and os.path.realpath(cwd) == clone else "other"
            print(short(r), sid if isinstance(sid, str) and re.fullmatch(r"[A-Za-z0-9-]{1,80}", sid) else "-", at)
else:
    sys.exit("agent-worker: unknown sessions mode " + mode)
'
sessions() { python3 -I -c "$SESSIONS_PY" "$1" "${name:-}" "${dir:-}" "${2:-}"; }
# still_idle <short id>: the session is live and idle in a list read now (the lead's message can make it busy at any
# time without the lock: review 1 of #643), so a stop decided on an older list is checked again first.
still_idle() { [[ $(agents_json | sessions check "$1") == idle ]]; }
session_status() { agents_json | sessions status; }
# The workspace prefixes of the independent projects (structure.yaml `independent_projects`, the one-line flow form
# `<name>: {workspaces: [<prefix>, ...]}` that file uses): their sessions are not ours to stop (#585, #688 review).
# The file unreadable, or a prefix not a slug: refused (nothing is stopped).
workspace_prefixes() {
  local f=$REPO/services/openproject/structure.yaml list one
  [[ -f $f && -r $f ]] || return 1
  list=$(sed -nE 's/.*[{ ,]workspaces: *\[([^]]*)\].*/\1/p' -- "$f" | tr ',' '\n' | tr -d ' ') || return 1
  for one in $list; do [[ $one =~ ^[A-Za-z0-9][A-Za-z0-9._-]{0,62}$ ]] || return 1; done
  printf '%s\n' $list
}
# idle_rows: the idle mode of sessions (stdin: the session list) with the work area and the prefixes it needs.
idle_rows() {
  local prefixes
  prefixes=$(workspace_prefixes) || { echo "agent-worker: the independent projects' workspaces (structure.yaml) could not be read" >&2; return 1; }
  WORKER_AREA=$ROOT WORKSPACE_PREFIXES=$prefixes sessions idle
}
# has_work <clone>: why the clone must be kept, or nothing. Read as the worker (its clone, time-limited): every worktree
# of it (`git worktree list`, the clone itself and the Claude worktrees), `git status --porcelain` with untracked files;
# any output, or any failure to read one, is work that a stop could strand (#688 review: an idle session whose work
# package left Implementation can hold uncommitted edits).
worker_git_t() { local WORKER_GIT_LIMIT=(timeout -k 5 "$CALL_LIMIT"); worker_git "$@" 9>&-; }
has_work() {
  local list wt out
  list=$(worker_git_t -C "$1" worktree list --porcelain </dev/null 2>/dev/null) && [[ -n $list ]] \
    || { echo "its clone could not be read"; return 0; }
  while IFS= read -r wt; do
    out=$(worker_git_t -C "$wt" status --porcelain </dev/null 2>/dev/null) || { echo "${wt#"$ROOT"/} could not be read"; return 0; }
    [[ -z $out ]] || { echo "uncommitted work in ${wt#"$ROOT"/}"; return 0; }
  done < <(sed -n 's/^worktree //p' <<<"$list")
  return 0
}
# claude stop takes the short id (2.1.347: the full session id is answered "No session matching"); the conversation
# stays resumable.
stop_short() {
  [[ $1 =~ ^[0-9a-f]{8}$ ]] || { echo "agent-worker: no short id to stop ('$1')" >&2; return 1; }
  as_worker_t "$CALL_LIMIT" "claude stop '$1'" </dev/null >/dev/null
}
# forget_copy <short id> <clone|other>: after a refused resume, the copy's record is removed (claude rm, time-limited,
# no other option) so that the worker's newest conversation is the original's again and the next send resumes it.
# `claude rm --help` (2.1.347): "remove a background session from the list and delete its worktree. Its conversation
# is kept": it acts on the copy's id alone, and keeps even the copy's transcript. Only for a copy whose directory is the
# clone itself: a copy in a Claude worktree could share the original's worktree, which rm would delete. Prints what
# the next send resumes.
forget_copy() {
  if [[ $2 == clone && $1 =~ ^[0-9a-f]{8}$ ]] && as_worker_t "$CALL_LIMIT" "claude rm '$1'" </dev/null >/dev/null 2>&1; then
    echo "its record removed (claude rm $1; every conversation kept): the next send resumes ${resume:0:8} again"
  else
    echo "its record kept ($([[ $2 == clone ]] && echo "claude rm $1 failed" || echo "it is not in the clone itself")): the next send resumes the copy's conversation"
  fi
}
# idle_seen <short id>: when the lead first saw that session idle without a readable state.json (review 2 of #643), kept
# in a file of the lead's beside the lock (its own 0700 directory, checked by take_lock; called under the lock): the
# first look records now. reap keeps only the sessions it sees idle, so a session seen busy starts again from now.
IDLE_SEEN=${LOCK%/*}/idle-seen
idle_seen() {
  local t=""
  [[ -f $IDLE_SEEN && ! -L $IDLE_SEEN ]] && t=$(awk -v s="$1" '$1 == s && $2 ~ /^[0-9]+$/ {print $2; exit}' "$IDLE_SEEN")
  if [[ ! $t =~ ^[0-9]{1,12}$ ]]; then
    t=$(date +%s)
    [[ -L $IDLE_SEEN ]] || printf '%s %s\n' "$1" "$t" >> "$IDLE_SEEN"
  fi
  echo "$t"
}
# idle_since <short id> <started, epoch s>: the job's last state change (its state.json updatedAt, read as the worker, a
# regular file only, at most 64 KiB, within 10 s, as data) in epoch seconds; when it cannot be read, the first time the
# lead saw the session idle without it (idle_seen: never the start, which would reap a long session the moment it goes
# idle, and not "now" on every look, which a worker that deletes the file would turn into never). A time in the future
# (the worker writes that file) is not believed: the session's start counts then (never later than now), so it cannot
# make itself unreapable.
# last_change <short id>: its job's state.json updatedAt in epoch seconds (read as the worker: a regular file only, at
# most 64 KiB, within 10 s, as data), or nothing when it cannot be read. Records nothing (status uses it without the lock).
last_change() {
  [[ $1 =~ ^[0-9a-f]{8}$ ]] || return 0
  as_worker_t 10 "f=~/.claude/jobs/$1/state.json; [ -f \"\$f\" ] && [ ! -L \"\$f\" ] && head -c 65536 -- \"\$f\"" </dev/null 2>/dev/null | python3 -I -c '
import datetime, json, re, sys
try:
    doc = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    value = doc.get("updatedAt") if isinstance(doc, dict) else None
except ValueError:
    value = None
if isinstance(value, str) and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d{1,9})?Z", value):
    when = datetime.datetime.strptime(value[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=datetime.timezone.utc)
    print(int(when.timestamp()))' 2>/dev/null || true
}
idle_since() {
  local out="" now start=${2:-0}
  now=$(date +%s)
  out=$(last_change "$1")
  [[ $start =~ ^[0-9]{1,12}$ ]] && (( start <= now )) || start=$now
  if [[ ! $out =~ ^[0-9]{1,12}$ ]]; then idle_seen "$1"
  elif (( out > now )); then echo "$start"
  else echo "$out"; fi
}
# parse_claimed <value>: the workers whose repository has a work package in Implementation claimed by the worker
# account (#688), as the lead read them in OpenProject (the launcher never reads OpenProject and never uses the worker's
# token): `none`, `all` (fails closed: no session is stopped), or <worker>[,<worker>...], each an address as for every
# command. Exports WORKER_CLAIMS for the session modes: "<session name>\t<clone>" per worker, or "*".
parse_claimed() {
  local value=$1 one lines=""
  case $value in
    none) ;;
    all) lines="*" ;;
    *) [[ $value =~ ^[A-Za-z0-9][A-Za-z0-9._/,-]{0,2000}$ && $value != *,,* && $value != *, ]] \
         || die "--claimed takes none, all, or <worker>[,<worker>...]"
       # in a subshell: address sets the command's own worker variables
       lines=$(IFS=,; for one in $value; do address "$one"; printf '%s\t%s\n' "$name" "$dir"; done) || exit 2 ;;
  esac
  export WORKER_CLAIMS=$lines
  CLAIMS_GIVEN=1
}
need_claims() {
  [[ -n ${CLAIMS_GIVEN:-} ]] || die "$1 needs --claimed <workers>|none|all: the workers whose repository has a work package in Implementation claimed by the worker account, read on the lead's side (make agent-worker-reap; the dispatcher passes it). A session of such a worker is never stopped (#688)"
}
# The worker states (#688): one classification for status and, through it, the dispatcher. Arguments: the picked live
# session ("<short> <status> <started>" or empty), its job's last change (epoch s or empty), the number of the worker's
# rows, now, the stall minutes, the work classes (--work, or empty: not read). Prints "state <state>: <facts>" and exits
# 0, or 4 (stalled), or 5 (crashed).
STATE_PY='
import re, sys
session, change, rows, now, stall, work = sys.argv[1:7]
now, stall, rows = int(now), int(stall) * 60, int(rows)
classes = {}
if work and work != "none":
    for part in work.split("/"):
        kind, ids = part.split(":")
        classes.setdefault(kind, []).extend(ids.split(","))
ids = lambda *kinds: ", ".join("#" + i for k in kinds for i in classes.get(k, []))
def say(state, facts, code=0):
    print(f"state {state}: {facts}")
    sys.exit(code)
known = bool(work)
impl_ids, ci_ids, review_ids, operator_ids, ready_ids = (ids(k) for k in ("impl", "ci", "review", "operator", "ready"))
if session:
    short, status, started = session.split()
    change = int(change) if change.isdigit() and int(change) <= now else None
    quiet = None if change is None else (now - change) // 60
    since = "its job unchanged for unknown time (no readable state.json)" if quiet is None else f"its job unchanged for {quiet} min"
    if status not in ("busy", "waiting", "idle"):
        say("unknown", f"live session {short} in state {status!r}, {since}; kept, never reaped")
    if status in ("busy", "waiting"):
        what = "busy" if status == "busy" else "waiting for a permission"
        if quiet is not None and now - change >= stall:
            say("stalled", f"live session {short} {what}, {since} (stall after {stall // 60} min); reported, not restarted", 4)
        say("executing", f"live session {short} {what}, {since}" + (f"; {impl_ids} in Implementation" if classes.get("impl") else ""))
    if not known:
        say("idle", f"live session {short} idle, {since}; work not read (--work): reap needs --claimed")
    if classes.get("impl"):
        if quiet is not None and now - change >= stall:
            say("stalled", f"live session {short} idle while {impl_ids} in Implementation, {since}; never reaped, reported", 4)
        say("executing", f"live session {short} idle between turns while {impl_ids} in Implementation, {since}; never reaped")
    prefix = f"live session {short} idle, {since}"
else:
    if not known:
        say("none", f"no live session ({rows} row(s) without a process); work not read (--work)")
    if classes.get("impl"):
        why = f"{rows} session row(s), none with a live process" if rows else "no session row"
        say("crashed", f"{why} while {impl_ids} in Implementation; reported, not restarted", 5)
    prefix = "no live session"
if classes.get("ci"):
    say("waiting-ci", f"{prefix}; {ci_ids} waiting for the gate, CI or publication")
if classes.get("review"):
    say("waiting-review", f"{prefix}; {review_ids} in Review")
if classes.get("operator"):
    say("waiting-operator", f"{prefix}; {operator_ids} waiting for the operator (Waiting for Approval or Blocked)")
say("idle", f"{prefix}; nothing in progress" + (f" ({ready_ids} Ready, for the next launch)" if classes.get("ready") else ", nothing assigned"))
'
WORK_RE='^(none|(impl|ci|review|operator|ready):[0-9]{1,9}(,[0-9]{1,9}){0,99}(/(impl|ci|review|operator|ready):[0-9]{1,9}(,[0-9]{1,9}){0,99}){0,4})$'
# The launch lock: a file in the lead's home (no other account can reach or plant it), one per lead account, so the
# dispatcher's starts and the lead's own serialize. Held on fd 9 until the script ends.
take_lock() {
  local d=${LOCK%/*}
  mkdir -p -m 0700 -- "$d" || die "cannot create $d"
  # Only the lead may reach the lock (review 1 of #643): a directory another account can enter or write (the work area)
  # would let it hold or swap the lock. Owned by the lead, no permission bit for group or others; the setgid, setuid and
  # sticky bits grant nobody access (a directory made below a setgid parent inherits setgid: 2700, seen in the merge
  # gate's run directory).
  local owner mode
  read -r owner mode < <(stat -c '%u %a' -- "$d" 2>/dev/null) || true
  [[ -d $d && ! -L $d && $owner == "$(id -u)" && $mode =~ ^[0-7]{3,4}$ && $(( 8#$mode & 8#077 )) == 0 ]] \
    || die "the launch lock's directory $d is not the lead's own without access for group and others: refusing"
  [[ ! -L $LOCK && ( ! -e $LOCK || ( -f $LOCK && -O $LOCK ) ) ]] || die "the launch lock $LOCK is not a regular file of the lead's: refusing"
  exec 9>>"$LOCK" || die "cannot open the launch lock $LOCK"
  flock -w "$LOCK_WAIT" 9 || die "another launch held $LOCK for ${LOCK_WAIT}s: nothing started"
}
# gate <stop live idle: 0|1>, under the lock: the worker has no live session (send --resume: its live idle sessions
# are stopped first), and fewer than MAX_LIVE live worker sessions run (--make-room: the other worker's session idle
# the longest is stopped first).
gate() {
  local json mine total short state pid since started label stopped=""
  json=$(agents_json) || die "the session list could not be read: $slug not started"
  mine=$(sessions live <<<"$json") || die "the session list could not be read: $slug not started"
  if [[ -n $mine ]]; then
    [[ $1 == 1 ]] || die "$slug has a live session ($(head -n 1 <<<"$mine")): one live session per worker; a follow-up to a live session is the lead's message (agent-worker.sh status $slug), and send --resume stops an idle one first"
    while read -r -u 3 short state pid; do
      [[ $state == idle ]] || die "$slug's live session $short is $state: not stopped; send when it is idle"
    done 3<<<"$mine"
    while read -r -u 3 short state pid; do
      still_idle "$short" || die "$slug's live session $short is no longer idle: not stopped, nothing started"
      stop_short "$short" || die "$slug's live session $short could not be stopped: nothing started"
      echo "agent-worker: stopped $slug's idle session $short (its conversation is resumed)" >&2
    done 3<<<"$mine"
    json=$(agents_json) || die "the session list could not be read: $slug not started"
    [[ -z $(sessions live <<<"$json") ]] || die "$slug still has a live session after the stop: nothing started"
  fi
  total=$(sessions count <<<"$json")
  if (( total >= MAX_LIVE )) && [[ -n ${make_room:-} ]]; then
    need_claims --make-room
    # the other workers' idle sessions, the one idle the longest first; each is checked again right before its stop
    # (it may have gone busy since the list was read), and the first still idle is stopped; a session of a claimed
    # worker (its repository has a work package in Implementation, #688) never is
    rows=$(idle_rows <<<"$json") || die "the session list could not be read: $slug not started"
    while read -r -u 3 since short claimed clone label; do
      [[ -n $short ]] || continue
      [[ $claimed == 0 ]] || { echo "agent-worker: $label's session $short is idle but its repository has a work package in Implementation: not stopped" >&2; continue; }
      [[ $clone == /* ]] || { echo "agent-worker: $label's session $short is idle but not a worker's clone of the work area ($clone): not stopped" >&2; continue; }
      work=$(has_work "$clone")
      [[ -z $work ]] || { echo "agent-worker: $label's session $short is idle but $work: not stopped" >&2; continue; }
      still_idle "$short" || { echo "agent-worker: $label's session $short is no longer idle: not stopped" >&2; continue; }
      stop_short "$short" || die "the idle session $short could not be stopped: $slug not started"
      echo "agent-worker: stopped $label's idle session $short (idle since $(date -u -d "@$since" +%H:%MZ)) to make room for $slug" >&2
      stopped=1
      break
    done 3< <(while read -r short started claimed clone label; do
                [[ -n $short ]] && printf '%s %s %s %s %s\n' "$(idle_since "$short" "$started")" "$short" "$claimed" "$clone" "$label"
              done <<<"$rows" | sort -n -k1,1)
    [[ -n $stopped ]] || die "$total live worker session(s), the limit is $MAX_LIVE, and none of another worker is idle without work (in Implementation, or uncommitted in its clone): $slug not started"
    json=$(agents_json) || die "the session list could not be read: $slug not started"
    total=$(sessions count <<<"$json")
  fi
  (( total < MAX_LIVE )) || die "$total live worker session(s), the limit is $MAX_LIVE: $slug not started (--make-room stops the session idle the longest)"
}
# launch <start|resume> <stop live idle: 0|1> <prompt>: under the lock, the gate, then claude --bg as the worker with its
# Remote Control name (resume: the worker's newest conversation, read under the lock after the gate); the lock is held
# until the new session is listed live, so the next launch counts it, and a launch not listed in time fails (exit 3).
# The prompt reaches the worker's shell on stdin (sudo passes it): the lead writes nothing into the clone, which the
# worker can write (a name there could be a link the worker planted). A resumed session is given no option at all
# (#687): not the permission mode (as before #643), a model, an effort, its name or its Remote Control name, which it
# keeps from its start; any of them makes 2.1.347 start a copy. It is the same conversation, or it is refused.
launch() {
  local resume="" i rc rows copy conv cwd
  take_lock
  need_unique_key
  record_trust "$dir" || die "the workspace trust could not be recorded: $slug not started"
  gate "$2"
  if [[ $1 == resume ]]; then
    resume=$(agents_json | sessions resume) || die "the session list could not be read"
    [[ -n $resume ]] || die "no session of $slug to resume (start it)"
    # Its transcript, where Claude Code keeps it (~/.claude/projects/<directory>/<conversation id>.jsonl): without it
    # claude --resume has nothing to continue. The id comes from the list, checked against [A-Za-z0-9-] (sessions).
    as_worker_t "$CALL_LIMIT" "test -n \"\$(find \"\$HOME/.claude/projects\" -mindepth 2 -maxdepth 2 -type f -name '$resume.jsonl' -print -quit 2>/dev/null)\"" </dev/null \
      || die "$slug's conversation ${resume:0:8} cannot be resumed (no transcript of it): refused rather than started fresh under the worker's name; start a new conversation with agent-worker.sh start"
  fi
  # The lock's descriptor is closed for the session (9>&-): a background session that kept it would hold the lock for
  # its whole life (sudo's closefrom would drop it too, but nothing here depends on sudo's configuration).
  rc=0
  if [[ -n $resume ]]; then
    printf '%s\n' "$3" | as_worker_t 120 "cd '$dir' && msg=\$(cat) && exec claude --bg --resume '$resume' \"\$msg\" </dev/null" 9>&- || rc=$?
  else
    printf '%s\n' "$3" | as_worker_t 120 "cd '$dir' && brief=\$(cat) && exec claude --bg --name '$name' --remote-control '$name' --permission-mode auto --model '$MODEL' --effort '$EFFORT' \"\$brief\" </dev/null" 9>&- || rc=$?
  fi
  case $rc in
    0) ;;
    124|137) die "claude --bg for $slug did not return within 120 s and was stopped (exit $rc): look at agent-worker.sh status $slug before starting again" ;;
    *) die "claude --bg for $slug failed (exit $rc)" ;;
  esac
  for ((i = 0; i <= LAUNCH_WAIT; i++)); do
    rows=$(agents_json 2>/dev/null | sessions liveid 2>/dev/null) || rows=""
    if [[ -n $rows ]]; then
      [[ -z $resume ]] && return 0
      # The same conversation, or a copy (another id): a copy is stopped, its record removed, and refused (#687).
      while read -r copy conv cwd; do
        [[ $conv == "$resume" ]] && return 0
      done <<<"$rows"
      read -r copy conv cwd <<<"$rows"
      stop_short "$copy" || echo "agent-worker: the copy $copy could not be stopped: stop it (agent-worker.sh stop $slug)" >&2
      die "$slug's conversation ${resume:0:8} was not continued: claude started a copy ($copy, conversation ${conv:0:8}), now stopped; nothing is live under the worker's name; $(forget_copy "$copy" "$cwd") (agent-worker.sh status $slug)"
    fi
    (( i < LAUNCH_WAIT )) && sleep 1
  done
  echo "agent-worker: $slug was started but is not listed live after ${LAUNCH_WAIT}s: the lock is released, the next start may not count it (agent-worker.sh status $slug)" >&2
  exit 3
}

cmd=${1:-}; shift || true
# --task reported events to Plane, which is decommissioned (TASK-126): refused, so a stale call does not pass it on
# as a slug or a brief.
for _arg in "$@"; do
  [[ ! $cmd =~ ^(start|stop|remove)$ || ( $_arg != --task && $_arg != --task=* ) ]] || die "--task left with Plane (TASK-126): the work package's assignment is the lead's comment in OpenProject"
done
unset _arg
[[ ! $cmd =~ ^(start|send|status|reap|sync|list|wait|logs|fetch|stop|remove|probe)$ ]] || need_slice
case "$cmd" in
  prepare)
    address "${1:?worker}"; src=${2:?source repository}; base=${3:-HEAD}
    src_real=$(cd -- "$src" && pwd -P) || die "$src is not a directory"
    # A repository's clone lies in <root>/<organization>, the agent_worker role's directory (root's, sticky): never one
    # the worker made (the work area is the group's to write), and never through a link.
    if [[ -n $org ]]; then
      parent=$ROOT/$org
      [[ -d $parent && ! -L $parent ]] || die "$parent does not exist: the organization directories are the agent_worker role's (make agent-worker-configure)"
      # The lead's, writable by nobody else (review 1 of #643: a worker that can create entries there could plant a
      # .git that hides the clones from configs and probe).
      read -r owner mode < <(stat -c '%U %a' -- "$parent")
      [[ $owner == "$(id -un)" && $(( 8#$mode & 8#022 )) == 0 ]] \
        || die "$parent is not the role's directory (owner $owner, mode $mode; the lead's, not group- or other-writable): refusing"
      need_unique_key
    fi
    # mkdir is atomic and refuses an existing entry, a symlink included: nothing a worker pre-created in the work area
    # becomes the clone. The directory is the lead's alone (0700, umask 077) until every lead-side git call is
    # done; only then is it shared with the group. The clone points at the lead's checkout; the
    # worker cannot read it, and must not push anywhere: no origin.
    mkdir -m 0700 -- "$dir" 2>/dev/null || die "$dir exists or cannot be created: refusing"
    short=$(umask 077
            lead_git clone --quiet --no-hardlinks "$src" "$dir"
            lead_git -C "$dir" checkout --quiet -b "task/$key" "$base"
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
    remove_records "$fkey"
    record=$(mktemp "$ROOT/.source.$fkey.XXXXXX")
    printf 'source %s\nbase %s\n' "$src_real" "$head" > "$record"
    chmod 0640 -- "$record"
    echo "$dir (branch task/$key from $short)"
    ;;
  start)
    address "${1:?worker}"; shift; brief="" project="" make_room=""
    while (( $# )); do
      case $1 in
        --project|--model|--effort) [[ $# -ge 2 ]] || die "$1 needs a value"
          case $1 in --project) project=$2 ;; --model) MODEL=$2 ;; --effort) EFFORT=$2 ;; esac; shift 2 ;;
        --make-room) make_room=1; shift ;;
        --claimed) [[ $# -ge 2 ]] || die "--claimed needs a value"; parse_claimed "$2"; shift 2 ;;
        -*) die "unknown option '$1'" ;;
        *) [[ -z $brief ]] || die "one brief file at most"; brief=$1; shift ;;
      esac
    done
    model_ok "$MODEL"; effort_ok "$EFFORT"
    [[ -n $brief || -n $project ]] || die "start needs --project <identifier> (bootstrap) or a brief file"
    [[ -z $project ]] || project_ok "$project"
    [[ -d $dir/.git ]] || die "prepare $slug first"
    if [[ -n $brief ]]; then
      [[ -f $brief && -r $brief ]] || die "$brief is not a readable file"
      # One argument of a command is limited to 128 KiB by the kernel: say so instead of a bare E2BIG.
      (( $(wc -c < "$brief") < 120000 )) || die "$brief is larger than 120 kB: a brief is passed as one argument; shorten it or point to a file in the clone"
      prompt=$(cat -- "$brief")
    else
      contract=$(contract_file "$fkey")
      prompt="You are the project agent $key of the OpenProject project $project. Read AGENTS.md and the project agent contract in $contract (main's docs/guides/agent-worker-rules.md, given by the lead). Connect to OpenProject (MCP server openproject), retrieve your actionable assignments in the project $project, proceed, and stop when none remains."
    fi
    launch start 0 "$prompt"
    ;;
  send)
    address "${1:?worker}"; msg=${2:?message (or --notify)}; shift 2; resume_live=0 make_room=""
    [[ $msg != --notify ]] || msg=$NOTICE
    while (( $# )); do
      case $1 in
        --model|--effort) die "send resumes the same conversation, which keeps the model and effort it was started with (#687): $1 is refused; a new conversation is agent-worker.sh start" ;;
        --resume) resume_live=1; shift ;;
        --make-room) make_room=1; shift ;;
        --claimed) [[ $# -ge 2 ]] || die "--claimed needs a value"; parse_claimed "$2"; shift 2 ;;
        *) die "unknown argument '$1'" ;;
      esac
    done
    # On stdin, like the brief: nothing written into the work area.
    (( ${#msg} < 120000 )) || die "the message is larger than 120 kB: it is passed as one argument; shorten it"
    [[ -d $dir/.git ]] || die "no clone $dir"
    # The worker's newest conversation (read under the lock) continues under the worker's name with neither model nor
    # effort (#687: with them, 2.1.347 starts a copy under a new id and a new entry in the operator's app); only while no
    # session of the worker is live (the gate): a live one gets the lead's message.
    launch resume "$resume_live" "$msg"
    ;;
  status)  # status <worker> [--work <classes>] [--stall <minutes>]: its live sessions, then its state (#688)
    address "${1:?worker}"; shift; work="" stall=$STALL
    while (( $# )); do
      case $1 in
        --work) [[ $# -ge 2 && $2 =~ $WORK_RE ]] || die "--work takes none or <class>:<id>[,<id>...][/<class>:...] (classes impl, ci, review, operator, ready)"; work=$2; shift 2 ;;
        --stall) [[ $# -ge 2 && $2 =~ ^[0-9]{1,4}$ ]] && (( $2 >= 5 && $2 <= 1440 )) || die "--stall takes 5 to 1440 minutes"; stall=$2; shift 2 ;;
        *) die "unknown argument '$1'" ;;
      esac
    done
    json=$(agents_json) || die "the session list could not be read"
    live=$(sessions live <<<"$json")
    if [[ -n $live ]]; then
      while read -r -u 3 short state pid; do echo "$name: live $short $state pid $pid ($dir)"; done 3<<<"$live"
    else
      id=$(sessions resume <<<"$json")
      echo "$name: no live session${id:+ (send resumes conversation ${id:0:8})}"
    fi
    picked=$(sessions pick <<<"$json") count=$(sessions rows <<<"$json") change=""
    [[ -z $picked ]] || change=$(last_change "${picked%% *}")
    rc=0
    state=$(python3 -I -c "$STATE_PY" "$picked" "$change" "$count" "$(date +%s)" "$stall" "$work") || rc=$?
    [[ -n $state ]] || die "the state could not be classified"
    echo "$name: $state"
    exit "$rc"
    ;;
  reap)  # reap --claimed <workers>|none|all [--grace <minutes>]: stop every live idle worker session idle longer than
    # the grace, never one of a claimed worker (its repository has a work package in Implementation, #688)
    grace=$GRACE name="" dir=""
    while (( $# )); do
      case $1 in
        --grace) [[ $# -ge 2 && $2 =~ ^[0-9]{1,5}$ ]] || die "--grace needs a number of minutes"; grace=$2; shift 2 ;;
        --claimed) [[ $# -ge 2 ]] || die "--claimed needs a value"; parse_claimed "$2"; name="" dir=""; shift 2 ;;
        *) die "unknown argument '$1'" ;;
      esac
    done
    need_claims reap
    take_lock   # no launch counts a session while it is being stopped
    json=$(agents_json) || die "the session list could not be read: nothing stopped"
    idle=$(idle_rows <<<"$json") || die "the session list could not be read: nothing stopped"
    now=$(date +%s) stopped=0 rc=0
    while read -r -u 3 short started claimed clone label; do
      [[ -n $short ]] || continue
      since=$(idle_since "$short" "$started")
      minutes=$(( (now - since) / 60 ))
      if [[ $claimed != 0 ]]; then echo "kept    $short ($label): idle $minutes min, its repository has a work package in Implementation"
      elif [[ $clone != /* ]]; then echo "kept    $short ($label): idle $minutes min, not a worker's clone of the work area ($clone)"
      elif (( minutes < grace )); then echo "kept    $short ($label): idle $minutes min, the grace is $grace min"
      elif work=$(has_work "$clone") && [[ -n $work ]]; then echo "kept    $short ($label): idle $minutes min, $work"
      elif ! still_idle "$short"; then echo "kept    $short ($label): no longer idle"
      elif stop_short "$short"; then
        echo "stopped $short ($label): idle $minutes min; clone, branches and conversation stay"; stopped=$((stopped + 1))
      else echo "FAILED  $short ($label): claude stop"; rc=1; fi
    done 3<<<"$idle"
    # the first-seen-idle record keeps only the sessions idle now (one seen busy, or gone, starts again from now)
    if [[ -f $IDLE_SEEN && ! -L $IDLE_SEEN ]]; then
      awk 'NR == FNR { if ($1 != "") keep[$1] = 1; next } ($1 in keep)' <(printf '%s\n' "$idle") "$IDLE_SEEN" > "$IDLE_SEEN.new" \
        && mv -f -- "$IDLE_SEEN.new" "$IDLE_SEEN"
    fi
    echo "reap: $stopped session(s) stopped"
    exit "$rc"
    ;;
  sync)  # sync <worker> <repository> [<ref>]: the worker's base/main follows the lead's <ref>
    address "${1:?worker}"; src=${2:?repository}; ref=${3:-main}; ref_ok "$ref"
    clone=$dir
    [[ -d $clone/.git && ! -L $clone ]] || die "$clone is not a clone"
    src=$(cd -- "$src" && pwd -P) || die "$2 is not a directory"
    [[ $src != "$(cd -- "$ROOT" && pwd -P)"/* ]] || die "$src is in the work area: the lead never reads a clone"
    full=$(lead_git -C "$src" rev-parse --verify --quiet --symbolic-full-name "$ref") || die "no ref $ref in $src"
    [[ $full =~ ^refs/(heads|tags)/ ]] || die "$ref is not a branch or a tag of $src"
    # The lead bundles in its own temporary directory, then copies the bundle into a new file of its own in the work
    # area (mktemp; sticky and 0640: the worker reads it and cannot replace it); the worker fetches from that file.
    private=$(mktemp -d "${TMPDIR:-/tmp}/agent-worker.$fkey.sync.XXXXXX")
    shared=$(mktemp "$ROOT/.sync.$fkey.XXXXXX")
    trap 'rm -rf -- "$private"; rm -f -- "$shared"' EXIT
    lead_git -C "$src" bundle create --quiet "$private/base.bundle" "$full" || die "could not bundle $ref of $src"
    cat -- "$private/base.bundle" > "$shared"
    chmod 0640 -- "$shared"
    worker_git -C "$clone" fetch --quiet --no-tags "$shared" "+$full:refs/remotes/base/main" \
      || die "the worker could not fetch the bundle of $ref"
    echo "$clone: base/main = $(lead_git -C "$src" rev-parse --short "$full") ($ref of $src)"
    ;;
  list) as_worker "claude agents --json --all" ;;
  wait)  # wait <worker> [<seconds>]: return when the worker's session is no longer busy
    address "${1:?worker}"; limit=${2:-7200}; waited=0
    # "waiting" (a permission prompt) resolves itself: an unattended session denies it after two minutes.
    while [[ $(session_status) =~ ^(busy|waiting)$ ]]; do
      (( waited >= limit )) && die "$slug still busy after ${limit}s"; sleep 20; waited=$((waited + 20))
    done
    echo "$slug: $(session_status)"
    ;;
  logs)  # by the newest session's short id (a name with spaces is no argument to trust)
    address "${1:?worker}"
    id=$(agents_json | sessions resume) || die "the session list could not be read"
    [[ ${id:0:8} =~ ^[0-9a-f]{8}$ ]] || die "no session of $slug"
    as_worker "claude logs '${id:0:8}'" | sed -E 's/\x1b\[[0-9;?]*[A-Za-z]//g'
    ;;
  fetch)
    address "${1:?worker}"; shift; repo=. wp="" repo_given=""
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
    clone=$dir
    [[ -d $clone && ! -L $clone ]] || die "$clone is not a clone"
    if [[ -n $wp ]]; then
      branch=$(worker_git -C "$clone" for-each-ref --count=1 --format='%(refname:short)' "refs/heads/$wp") \
        || die "the worker could not list its branches"
      [[ $branch == "$wp" ]] || die "no branch $wp in $clone"
      target="refs/remotes/worker-wp/$key/${wp#wp/}"
    else
      branch=$(worker_git -C "$clone" for-each-ref --sort=-committerdate --count=1 --format='%(refname:short)' \
               "refs/heads/task/$key" "refs/heads/worktree-$key") || die "the worker could not list its branches"
      [[ $branch == "task/$key" || $branch == "worktree-$key" ]] || die "no branch task/$key or worktree-$key in $clone"
      target="refs/remotes/worker/$key"
    fi
    base_sha=$(lead_git -C "$repo" rev-parse --verify HEAD)
    bundle=$(mktemp "${TMPDIR:-/tmp}/agent-worker.$fkey.XXXXXX")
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
    check=$(mktemp -d "${TMPDIR:-/tmp}/agent-worker.$fkey.check.XXXXXX")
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
    address "${1:?worker}"; force=""
    case ${2:-} in "") ;; --force) [[ $cmd == remove ]] || die "--force is for remove"; force=1 ;; *) die "unknown argument '$2'" ;; esac
    (( $# <= 2 )) || die "one option at most"
    # stop: any worker's live sessions, even when its clone is gone or has no record; never an organization's directory.
    # remove: a clone only (review 2 of #643).
    if [[ $cmd == stop ]]; then not_organization; else need_clone; fi
    take_lock   # no launch decides on a list this changes
    # remove deletes the clone: never under a session that is working or waiting for a permission, unless the lead says
    # so (--force). An unreadable status refuses too. stop is for exactly that session and needs no option.
    if ! json=$(agents_json) || ! sessions status <<<"$json" >/dev/null 2>&1; then
      [[ $cmd == remove && -n $force ]] || die "the session status of $slug could not be read: nothing done$([[ $cmd == remove ]] && echo ' (--force removes anyway)')"
      json="[]"
    fi
    if [[ $cmd == remove && -z $force ]]; then
      status=$(sessions status <<<"$json")
      [[ ! $status =~ ^(busy|waiting)$ ]] || die "$slug's session is $status: nothing removed (stop it first, or --force)"
    fi
    # Every live session of the worker, by its short id (2.1.347 answers the full id "No session matching"); stop keeps
    # the clone, the branches and the conversation.
    live=$(sessions live <<<"$json") stopped=0 rc=0
    while read -r -u 3 short state pid; do
      [[ -n $short ]] || continue
      if stop_short "$short"; then echo "$name: stopped $short (was $state)"; stopped=$((stopped + 1))
      else echo "agent-worker: $name: $short could not be stopped" >&2; rc=1; fi
    done 3<<<"$live"
    if [[ $cmd == stop ]]; then
      (( stopped || rc )) || echo "$name: no live session"
      exit "$rc"
    fi
    while read -r -u 3 short; do
      [[ -n $short ]] && { as_worker_t "$CALL_LIMIT" "claude rm '$short'" </dev/null >/dev/null || true; }
    done 3< <(sessions shorts <<<"$json")
    if [[ -d $dir && ! -L $dir ]]; then
      # Under the lock, the lead moves the clone out of its name into a directory of its own (no start finds it there),
      # then releases the lock before the delete, which can take long (review 2 of #643). The worker deletes the
      # contents (a tree it can change while anyone walks it: its own rights only), then the lead removes the empty
      # directories, which no other account can rename or replace.
      [[ $(stat -c %d -- "$dir") == $(stat -c %d -- "$ROOT") ]] || die "$dir is on another filesystem than $ROOT: nothing removed"
      hold=$(mktemp -d "$ROOT/.removing.$fkey.XXXXXX")
      chmod 0750 -- "$hold"
      mv -T -- "$dir" "$hold/clone" || { rmdir -- "$hold"; die "$dir could not be moved aside: nothing removed"; }
      exec 9>&-
      as_worker "find '$hold/clone' -mindepth 1 -delete" || die "the worker could not delete the contents of $dir (moved to $hold/clone)"
      rmdir -- "$hold/clone" "$hold" || die "$hold is not empty after the worker's delete: nothing more removed"
    fi
    # Files of the former start/send, if any, and the clone's source records: unlink only, never followed.
    rm -f -- "$ROOT/.$fkey.brief.md" "$ROOT/.$fkey.msg.md" 2>/dev/null || true
    remove_records "$fkey"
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
