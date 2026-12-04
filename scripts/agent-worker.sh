#!/usr/bin/env bash
# Lead-side helper for delegated worker sessions that run as the unprivileged account claude-worker (TASK-048,
# docs/guides/engineering-orchestration.md). Run by the lead (operator account) only; it uses sudo -u to act
# as the worker and never the other way round.
#
#   agent-worker.sh prepare <slug> <source-repo> [<base-ref>]  clone into the work area on branch task/<slug>
#   agent-worker.sh start <slug> <brief-file> [--task TASK-x]  start a background Claude session there
#   agent-worker.sh send <slug> <message>                      continue the worker's session with a message
#   agent-worker.sh list | logs <slug> | wait <slug> [sec]     worker sessions / recent output / until idle
#   agent-worker.sh fetch <slug> [<repo>]                      fetch task/<slug> into <repo> as worker/<slug>
#   agent-worker.sh stop <slug> | remove <slug> [--task TASK-x]  stop the session / delete the clone (the spool stays)
#   agent-worker.sh probe                                      negative-access tests: exit 1 if one access works
#
# With --task, start reports `assign` and stop/remove report `release` to Plane (scripts/plane-task.py, key from
# Phase /plane through doku-secrets). A Plane failure never fails the worker command: the event is queued in
# .local/plane-sync/pending.jsonl and a warning is printed.
#
# prepare also creates the Plane worker interface (docs/guides/plane.md "Worker operations"): the slug's directory
# /srv/plane-relay/spool/<slug>/ (the lead's, group agent-work, 2770: the worker appends its outbox, the lead's broker
# publishes inbox, rejected and status 0640) and <clone>/.plane/slug (git-ignored), from which the worker's commands
# learn the slug. The relay lives outside the work area and only the agent_worker role creates it: the relay root
# root's 0755 with lead-uid (the lead's uid), the spool root and the mirror the lead's, 2750 in the work group.
# prepare refuses any other layout before it clones anything.
set -euo pipefail
# Nothing this script starts needs the Plane key or an event spec (plane_event fetches the key itself).
unset PLANE_API_KEY PLANE_TASK_SPEC PLANE_TASK_CHILD

WORKER=${AGENT_WORKER_USER:-claude-worker}
ROOT=${AGENT_WORKER_ROOT:-/srv/agent-work}
LEAD_HOME=$(getent passwd "$(id -un)" | cut -d: -f6)
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
GROUP=${AGENT_WORKER_GROUP:-agent-work}
RELAY=${PLANE_RELAY_ROOT:-/srv/plane-relay}
RELAY_OWNER=${PLANE_RELAY_OWNER_UID:-0}   # root; the offline tests, which cannot create root's directories, set it
SPOOL=$RELAY/spool
MIRROR=$RELAY/mirror
umask 007
# A lead session started before it joined the work group does not have it yet: re-run with it.
if ! id -nG | tr ' ' '\n' | grep -qx agent-work && [[ -z ${AGENT_WORKER_REEXEC:-} ]]; then
  exec sudo -n -u "$(id -un)" -g agent-work AGENT_WORKER_REEXEC=1 AGENT_WORKER_USER="$WORKER" AGENT_WORKER_ROOT="$ROOT" -- "$0" "$@"
fi

die() { echo "agent-worker: $*" >&2; exit 2; }
slug_ok() { [[ $1 =~ ^[a-z0-9][a-z0-9._-]{0,62}$ ]] || die "invalid slug '$1'"; }
as_worker() { sudo -n -u "$WORKER" -H bash -lc "$1"; }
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

# plane_event <event> <TASK> [args]: report an orchestration event to Plane; never fails the caller.
plane_event() {
  local py=${PLANE_TASK_PYTHON:-$REPO/.venv/bin/python} rc=0
  local secrets=${DOKU_SECRETS:-$REPO/.venv/bin/doku-secrets --config $REPO/doku-secrets.toml --store-file $REPO/.local/secret-store}
  "$py" "$REPO/scripts/plane-task.py" --secrets "$secrets" "$@" >/dev/null || rc=$?
  if [[ $rc -ne 0 ]]; then
    echo "agent-worker: warning: Plane event '$1 $2' not applied (plane-task exit $rc); the worker command is unaffected" >&2
  fi
  return 0
}

cmd=${1:-}; shift || true
TASK=""
if [[ $cmd =~ ^(start|stop|remove)$ ]]; then
  rest=()
  while (($#)); do
    case $1 in
      --task) TASK=${2:-}; shift 2 || shift ;;
      --task=*) TASK=${1#--task=}; shift ;;
      *) rest+=("$1"); shift ;;
    esac
  done
  set -- ${rest[@]+"${rest[@]}"}
  [[ -z $TASK || $TASK =~ ^TASK-[0-9]+$ ]] || die "--task needs a task id (TASK-<n>), not '$TASK'"
fi
case "$cmd" in
  prepare)
    slug=${1:?slug}; src=${2:?source repository}; base=${3:-HEAD}; slug_ok "$slug"
    dir="$ROOT/$slug"; [[ -e $dir ]] && die "$dir exists"
    # The relay as the agent_worker role makes it, or nothing: the root root's 0755 with lead-uid naming this account;
    # the spool root and the mirror the lead's, 2750 in the work group; no link anywhere (the broker refuses them too).
    [[ ! -L $RELAY && -d $RELAY && $(stat -c '%u %a' "$RELAY") == "$RELAY_OWNER 755" ]] \
      || die "$RELAY must be root's directory with mode 0755, not a link (apply the agent_worker role)"
    [[ ! -L $RELAY/lead-uid && -f $RELAY/lead-uid && $(stat -c '%u %a' "$RELAY/lead-uid") == "$RELAY_OWNER 644" \
       && $(cat "$RELAY/lead-uid") == "$(id -u)" ]] \
      || die "$RELAY/lead-uid must be root's, mode 0644, naming this account's uid $(id -u) (apply the agent_worker role)"
    for root in "$SPOOL" "$MIRROR"; do
      [[ ! -L $root && -d $root && -O $root && $(stat -c '%a %G' "$root") == "2750 $GROUP" ]] \
        || die "$root must be the lead's directory, group $GROUP, mode 2750, not a link (apply the agent_worker role)"
    done
    git clone --quiet --no-hardlinks --config core.sharedRepository=group "$src" "$dir"
    git -C "$dir" checkout --quiet -b "task/$slug" "$base"
    # The clone points at the lead's checkout; the worker cannot read it, and must not push anywhere.
    git -C "$dir" remote remove origin
    # The Plane worker interface: spool (the worker's), mirror (the lead's), and the slug for the worker's commands.
    [[ -d $SPOOL/$slug ]] || install -d -m 2770 -g "$GROUP" "$SPOOL/$slug"
    mkdir -p "$dir/.plane"; printf '%s\n' "$slug" > "$dir/.plane/slug"
    grep -qxF '.plane/' "$dir/.git/info/exclude" 2>/dev/null || printf '.plane/\n' >> "$dir/.git/info/exclude"
    chmod -R g+rwX "$dir"
    echo "$dir (branch task/$slug from $(git -C "$dir" rev-parse --short HEAD))"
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
    if [[ -n $TASK ]]; then
      plane_event assign "$TASK" --agent "$slug" --branch "$(git -C "$dir" branch --show-current 2>/dev/null || echo "task/$slug")"
    fi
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
    branch=$(git -C "$ROOT/$slug" for-each-ref --sort=-committerdate --count=1 --format='%(refname:short)' \
             "refs/heads/task/$slug" "refs/heads/worktree-$slug")
    git -C "$repo" fetch --quiet "$ROOT/$slug" "+$branch:refs/remotes/worker/$slug"
    git -C "$repo" log --oneline "HEAD..worker/$slug"
    ;;
  stop|remove)
    slug=${1:?slug}; slug_ok "$slug"; id=$(session_id "$slug")
    [[ -n $id ]] && { as_worker "claude stop '$id'" || true; as_worker "claude rm '$id'" || true; }
    # remove keeps the slug's spool (outbox, relayed, rejected, inbox): the record of what the worker reported.
    if [[ $cmd == remove ]]; then rm -rf "${ROOT:?}/$slug" "$ROOT/.$slug.brief.md" "$ROOT/.$slug.msg.md"; fi
    if [[ -n $TASK ]]; then plane_event release "$TASK" --agent "$slug"; fi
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
    # The worker must still be able to work in the shared area.
    if as_worker "t=\$(mktemp -d '$ROOT/.probe.XXXX') || exit 1; git -C \"\$t\" init -q; rc=\$?; rm -rf \"\$t\"; exit \$rc"; then
      echo "ok   work area writable by the worker"
    else echo "FAIL work area not writable by the worker"; fails=$((fails + 1)); fi
    echo "probe: $fails failure(s)"
    [[ $fails -eq 0 ]]
    ;;
  *) sed -n '2,25p' "$0" | sed 's/^# \{0,1\}//'; exit 2 ;;
esac
