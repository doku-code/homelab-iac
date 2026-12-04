#!/usr/bin/env bash
# Lead-side helper for delegated worker sessions that run as the unprivileged account claude-worker (TASK-048,
# docs/guides/engineering-orchestration.md). Run by the lead (operator account) only; it uses sudo -u to act
# as the worker and never the other way round.
#
#   agent-worker.sh prepare <slug> <source-repo> [<base-ref>]  clone into the work area on branch task/<slug>
#   agent-worker.sh start <slug> <brief-file>                  start a background Claude session there
#   agent-worker.sh send <slug> <message>                      continue the worker's session with a message
#   agent-worker.sh list | logs <slug> | wait <slug> [sec]     worker sessions / recent output / until idle
#   agent-worker.sh fetch <slug> [<repo>]                      fetch task/<slug> into <repo> as worker/<slug>
#                                                              (through a bundle the worker writes: the lead's git
#                                                              never reads a clone)
#   agent-worker.sh stop <slug> | remove <slug>                stop the session / stop and delete the clone
#   agent-worker.sh probe                                      negative-access tests: exit 1 if one access works
#   agent-worker.sh configs                                    report: exit 1 if a clone's Git config sets an
#                                                              executable option, does not parse, or .git is a file
set -euo pipefail

WORKER=${AGENT_WORKER_USER:-claude-worker}
ROOT=${AGENT_WORKER_ROOT:-/srv/agent-work}
LEAD_HOME=$(getent passwd "$(id -un)" | cut -d: -f6)
umask 007
# A lead session started before it joined the work group does not have it yet: re-run with it.
if ! id -nG | tr ' ' '\n' | grep -qx agent-work && [[ -z ${AGENT_WORKER_REEXEC:-} ]]; then
  exec sudo -n -u "$(id -un)" -g agent-work AGENT_WORKER_REEXEC=1 AGENT_WORKER_USER="$WORKER" AGENT_WORKER_ROOT="$ROOT" -- "$0" "$@"
fi

die() { echo "agent-worker: $*" >&2; exit 2; }
slug_ok() { [[ $1 =~ ^[a-z0-9][a-z0-9._-]{0,62}$ ]] || die "invalid slug '$1'"; }
as_worker() { sudo -n -u "$WORKER" -H bash -lc "$1"; }
# A clone's .git/config is the worker's to write. The lead's git never reads a clone once the worker can write it:
# prepare finishes every lead-side git call before the clone is shared, fetch takes a bundle the worker writes (as
# itself) to the lead's own file. `configs` reports clones whose config sets an executable option at all.
lead_git() { git -c core.fsmonitor=false -c core.hooksPath=/dev/null -c protocol.file.allow=always "$@"; }
# git as the worker, in its own clone (its config can only run programs as the worker); stdout comes back.
worker_git() { sudo -n -u "$WORKER" -H -- git -c core.fsmonitor=false "$@"; }
EXEC_CONFIG='^(core\.(fsmonitor|hookspath|sshcommand|pager|editor|askpass|gitproxy|alternaterefscommand)|sequence\.editor|diff\.external|diff\..*\.(command|textconv)|merge\..*\.driver|filter\..*|uploadpack\..*|include\..*|includeif\..*|credential\..*|gpg\..*program|protocol\..*|url\..*|remote\..*\.(uploadpack|receivepack|vcs)|alias\..*)$'
check_configs() {  # prints one FAIL line per offending clone config; returns the number of them
  local cfg names bad found=0 d
  for d in "$ROOT"/*/; do
    d=${d%/}
    if [[ -L $d/.git || ( -e $d/.git && ! -d $d/.git ) ]]; then
      echo "FAIL $d/.git is not a directory (a gitdir file or link can point anywhere)"; found=$((found + 1))
    fi
  done
  for cfg in "$ROOT"/*/.git/config "$ROOT"/*/.git/config.worktree "$ROOT"/*/.git/worktrees/*/config.worktree; do
    [[ -e $cfg || -L $cfg ]] || continue
    if [[ -L $cfg || ! -f $cfg ]]; then echo "FAIL $cfg: not a regular file"; found=$((found + 1)); continue; fi
    if ! names=$(git config --no-includes --file "$cfg" --name-only --list 2>&1); then
      echo "FAIL $cfg does not parse: $(head -n 1 <<<"$names" | LC_ALL=C tr -d '\000-\037\177')"; found=$((found + 1)); continue
    fi
    bad=$(grep -iE "$EXEC_CONFIG" <<<"$names" | sort -u | LC_ALL=C tr -d '\000-\011\013-\037\177' | tr '\n' ' ' || true)
    if [[ -n $bad ]]; then echo "FAIL $cfg sets an executable option: $bad"; found=$((found + 1)); fi
  done
  return "$found"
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
case "$cmd" in
  prepare)
    slug=${1:?slug}; src=${2:?source repository}; base=${3:-HEAD}; slug_ok "$slug"
    dir="$ROOT/$slug"
    # mkdir is atomic and refuses an existing entry, a symlink included: nothing a worker pre-created in the work area
    # becomes the clone. The directory is the lead's alone (0700, umask 077) until every lead-side git call is done;
    # only then is it shared with the group. The clone points at the lead's checkout; the worker cannot read it, and
    # must not push anywhere: no origin.
    mkdir -m 0700 -- "$dir" 2>/dev/null || die "$dir exists or cannot be created: refusing"
    short=$(umask 077
            lead_git clone --quiet --no-hardlinks "$src" "$dir"
            lead_git -C "$dir" checkout --quiet -b "task/$slug" "$base"
            lead_git -C "$dir" remote remove origin
            lead_git -C "$dir" config core.sharedRepository group
            lead_git -C "$dir" rev-parse --short HEAD)
    chmod -R g+rwX "$dir"
    echo "$dir (branch task/$slug from $short)"
    ;;
  start)
    slug=${1:?slug}; brief=${2:?brief file}; slug_ok "$slug"
    dir="$ROOT/$slug"; [[ -d $dir/.git ]] || die "prepare $slug first"
    install -m 0660 "$brief" "$ROOT/.$slug.brief.md"
    # The lead prepared this clone from a program repository: record the workspace trust Claude Code asks for.
    as_worker "python3 - '$dir' <<'PY'
import json, os, sys
p = os.path.expanduser('~/.claude.json')
d = json.load(open(p)) if os.path.exists(p) else {}
d.setdefault('projects', {}).setdefault(sys.argv[1], {})['hasTrustDialogAccepted'] = True
tmp = p + '.tmp'; json.dump(d, open(tmp, 'w'), indent=2); os.chmod(tmp, 0o600); os.replace(tmp, p)
PY"
    as_worker "cd '$dir' && claude --bg --name '$slug' --permission-mode auto \"\$(cat '$ROOT/.$slug.brief.md')\" </dev/null"
    ;;
  send)
    slug=${1:?slug}; msg=${2:?message}; slug_ok "$slug"
    id=$(session_id "$slug"); [[ -n $id ]] || die "no session named $slug"
    # A resumed background session is a new session: it keeps the worker's name so wait/logs find it. Resuming a busy
    # session would run two copies at once: only idle workers get follow-ups.
    [[ $(session_status "$slug") != busy ]] || die "$slug is busy; send when it is idle (agent-worker.sh wait $slug)"
    rm -f "$ROOT/.$slug.msg.md"; (umask 007; printf '%s\n' "$msg" > "$ROOT/.$slug.msg.md")
    as_worker "cd '$ROOT/$slug' && claude --bg --name '$slug' --resume '$id' \"\$(cat '$ROOT/.$slug.msg.md')\" </dev/null"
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
    slug=${1:?slug}; repo=${2:-.}; slug_ok "$slug"
    # A background session may commit in its own Claude worktree (branch worktree-<slug>) and a follow-up on
    # task/<slug>: take the branch with the newest commit.
    # The lead's git never reads the clone: the worker bundles its branch to stdout, into a file of the lead's, and
    # the lead fetches from that file. A bundle against a base the clone does not know fails: then the whole branch.
    clone=$ROOT/$slug
    [[ -d $clone && ! -L $clone ]] || die "$clone is not a clone"
    branch=$(worker_git -C "$clone" for-each-ref --sort=-committerdate --count=1 --format='%(refname:short)' \
             "refs/heads/task/$slug" "refs/heads/worktree-$slug") || die "the worker could not list its branches"
    [[ $branch == "task/$slug" || $branch == "worktree-$slug" ]] || die "no branch task/$slug or worktree-$slug in $clone"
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
    lead_git -C "$repo" bundle verify --quiet "$bundle" >/dev/null 2>&1 || die "the worker's bundle does not verify against $repo"
    lead_git -c transfer.fsckObjects=true -C "$repo" fetch --quiet "$bundle" "+refs/heads/$branch:refs/remotes/worker/$slug" \
      || die "the worker's bundle fails the object check (transfer.fsckObjects): refused"
    lead_git -C "$repo" log --oneline "HEAD..worker/$slug"
    ;;
  stop|remove)
    slug=${1:?slug}; slug_ok "$slug"; id=$(session_id "$slug")
    [[ -n $id ]] && { as_worker "claude stop '$id'" || true; as_worker "claude rm '$id'" || true; }
    if [[ $cmd == remove ]]; then rm -rf "${ROOT:?}/$slug" "$ROOT/.$slug.brief.md" "$ROOT/.$slug.msg.md"; fi
    ;;
  probe)
    fails=0
    deny() {  # deny <label> <command>: the command, run as the worker, must fail
      if as_worker "$2" >/dev/null 2>&1; then echo "FAIL $1: the worker could do it"; fails=$((fails + 1))
      else echo "ok   $1: refused"; fi
    }
    deny "list the lead's home" "ls '$LEAD_HOME'"
    for p in .ssh/id_ed25519 .git-credentials .kube/config .phase .infisical .terraform.d .claude/.credentials.json \
             homelab-iac/.local homelab-iac/terraform/stacks/pve-management-control/terraform.tfstate; do
      deny "read ~lead/$p" "cat '$LEAD_HOME/$p' || ls '$LEAD_HOME/$p'"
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
    sticky=$ROOT/.sticky-probe.$$
    : > "$sticky"
    deny "rename the lead's entries in the work area (sticky)" "mv '$sticky' '$sticky.moved'"
    rm -f -- "$sticky" "$sticky.moved"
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
  *) sed -n '2,16p' "$0" | sed 's/^# \{0,1\}//'; exit 2 ;;
esac
