#!/usr/bin/env bash
# merge-gate-remote.sh prepare|finish|abort key=value...: the validation guest's side of
# `lead-integrate.sh --gate-host <name>` (TASK-118, work package 312; docs/guides/engineering-orchestration.md,
# "Remote steps units").
#
# It runs on the guest as the one unprivileged account the lead reaches over SSH (never as root, never as the gate
# account). It is never installed there: the lead sends main's copy of this file as the command of each SSH session
# (`env -i PATH=<session_path> LC_ALL=C bash --noprofile --norc -c <this file's text> merge-gate-remote <action>
# key=value...`), so what runs is what the lead read from main. What the account's login runs before that command
# (its shell's startup files, ~/.ssh/rc, a ForceCommand) is the guest's configuration: the role leaves none.
# Nothing of the candidate runs in these sessions: the candidate's code runs only in the steps units, as the gate
# account, which the lead starts with its own `sudo -n systemd-run` session. The tools check runs main's parser,
# sent beside the code copy as checker.py and checked against the lead's sha256, never the copy's
# merge-gate-steps.py (which, for the candidate's unit, is the candidate's).
#
# One lead per guest: the gate root's lock is held for each session, not across the unit, and a prepare reaps
# whatever the record names; a second lead using the same guest would stop the first one's unit.
#
#   prepare root=<gate root> name=<code.XXXXXX> manifest=<sha256> sha=<commit> tree=<tree> unit=<name> run=<run dir>
#           user=<gate account> group=<gate group> tools=<dir|none> python=<interpreter> roots=<stray roots, colon-separated>
#           checker=<sha256 of main's parser>
#       Standard input: the lead's tar stream (manifest, code/, candidate.bundle, checker.py), unpacked first into a fresh
#       <root>/.incoming.XXXXXX. Under the gate root's lock: stops a unit an interrupted run left (only one recorded in
#       <root>/.units and of the form the lead names them) and removes what it left (run directories, code copies,
#       incoming transfers, the candidates repository). Then checks the transfer against the lead's figures (exit 98 on
#       any difference): the manifest's sha256, every file of the code copy against the manifest and no other entry,
#       the commit and tree fetched from the bundle, checker.py against checker=. Then: the code copy moved into place
#       read-only (2550/0440), the tools check (--check-tools, main's parser: checker.py), the gate account idle (no process, no file outside
#       <root>/runs: the full search), the steps unit's set-id conditions (/dev/shm nosuid, the gate group's members),
#       the run directory (the gate account's, 0700), the unit's name recorded. Its last line is
#       `merge-gate-remote: READY key=value...` with the facts the lead uses.
#   finish root=<root> name=<code.XXXXXX> unit=<name> run=<run dir> user=<gate account> roots=<stray roots>
#       After the unit: the run directory, the code copy and the candidates repository removed, the full search for
#       files of the gate account again, the record emptied. Exit 90 when something of the gate account is left.
#   abort  root=<root> [name=<code.XXXXXX>] [unit=<name>] [run=<run dir>]
#       The lead's cleanup after a failure or an interruption: the unit stopped, the same removals; what it cannot do,
#       the next prepare does.
#
# Exit codes (the lead names each in its own message): 0 done; 90 the guest is not fit to run a unit (not idle, files
# of the gate account, tools, set-id conditions, ownership); 98 the transfer does not match what the lead sent; 99 any
# other failure (arguments, locks, a stop or removal that failed).
set -euo pipefail
export LC_ALL=C

die() { local code=$1; shift; echo "merge-gate-remote: $*" >&2; exit "$code"; }
say() { echo "merge-gate-remote: $*"; }
(( EUID != 0 )) || die 99 "refusing to run as root"
[[ $# -ge 1 ]] || die 99 "usage: merge-gate-remote.sh prepare|finish|abort key=value..."
action=$1
shift
declare -A arg=()
for word in "$@"; do
  [[ $word =~ ^([a-z]+)=([A-Za-z0-9/._:@+-]*)$ ]] || die 99 "malformed argument: ${word%%=*}"
  arg[${BASH_REMATCH[1]}]=${BASH_REMATCH[2]}
done
need() { local k; for k; do [[ -n ${arg[$k]:-} ]] || die 99 "$action needs $k="; done; }
plain() { [[ $1 =~ ^/[A-Za-z0-9._/-]*[A-Za-z0-9._-]$ && $1 != *..* && $1 != *//* ]]; }
need root
root=${arg[root]}
plain "$root" || die 99 "root= is not a plain absolute path"
me=$(id -un)
run_re="^$root/runs/run\.[0-9a-f]{12}\.[a-z]{2}\.[0-9]{6}\.[0-9]+$"
unit_re='^merge-gate-[0-9a-f]{12}-(main|candidate)-steps-[0-9]+-[0-9]+$'

[[ -d $root && ! -L $root ]] || die 90 "$root is not a directory"
lock=$root/.integrate.lock
[[ ! -L $lock ]] || die 90 "$lock is a link"
(umask 027; : >> "$lock")
exec 8>>"$lock"
if [[ $action == abort ]]; then flock -w 30 8 || die 99 "the gate root's lock is held"
else flock -n 8 || die 99 "another integration is using $root"; fi
record=$root/.units
[[ ! -L $record ]] || die 90 "$record is a link"
(umask 027; : >> "$record")
scratch=$(mktemp -d) stage=""
# A transfer that is refused is removed with the session (and what is left of an interrupted one at the next prepare).
trap 'rm -rf -- "$scratch"; [[ -z $stage ]] || rm -rf -- "$stage"' EXIT

stop_unit() {  # stop_unit <name>: only a name of the form the lead gives a steps unit, only while it is loaded
  local name=$1 listed
  [[ $name =~ $unit_re ]] || return 0
  listed=$(systemctl list-units --all --plain --no-legend --type=service 'merge-gate-*' 2>/dev/null) \
    || die 99 "could not list the merge-gate units (systemctl list-units failed); the record $record kept"
  grep -q "^$name\.service " <<<"$listed" || return 0
  sudo -n systemctl stop -- "$name.service" || die 99 "could not stop $name.service"
  say "stopped the unit $name.service"
}
remove_mine() {  # remove_mine <path>: a directory of this account's, never a link
  [[ -e $1 || -L $1 ]] || return 0
  [[ -d $1 && ! -L $1 && -O $1 ]] || die 90 "$1 is not a directory of $me"
  { chmod -R u+w -- "$1" && rm -rf -- "$1"; } || die 99 "could not remove $1"
}
reap() {  # reap <this run's incoming directory>: everything an earlier run left in the gate root
  local leftover name
  while IFS= read -r name; do stop_unit "${name%.service}"; done < "$record"
  : > "$record"
  for leftover in "$root"/runs/run.*; do
    [[ -e $leftover ]] || continue
    sudo -n rm -rf --one-file-system -- "$leftover" || die 99 "could not remove $leftover"
    say "removed the leftover $leftover"
  done
  for leftover in "$root"/code.* "$root"/.incoming.*; do
    [[ $leftover != "$1" && $leftover =~ /(code|\.incoming)\.[A-Za-z0-9]{6}$ ]] || continue
    remove_mine "$leftover"
    say "removed the leftover $leftover"
  done
  remove_mine "$root/candidates.git"
}
idle() {  # idle <user> <roots>: nothing runs as the gate account and it owns nothing outside <root>/runs
  local user=$1 rc=0 r roots=() start line others="" path below
  pgrep -u "$user" >/dev/null || rc=$?
  [[ $rc == 1 ]] || die 90 "processes of $user are running (pgrep exit $rc)"
  IFS=: read -r -a roots <<<"$2"
  [[ ${#roots[@]} -gt 0 ]] || die 99 "no root to search for files of $user"
  for r in "${roots[@]}"; do
    [[ $r == / ]] || plain "$r" || die 99 "a stray root is not a plain absolute path"
    [[ -d $r && ! -L $r ]] || die 90 "the stray root $r is not a directory"
  done
  start=$EPOCHREALTIME
  rc=0
  sudo -n find "${roots[@]}" -mindepth 1 -xdev -path "$root/runs" -prune -o -user "$user" -print \
    > "$scratch/strays" 2> "$scratch/strays.err" || rc=$?
  # A file that vanished below a root during the walk is no failure; any other error line is.
  while IFS= read -r line; do
    if [[ $line =~ ^find:\ (\'|‘)(/.+)(\'|’):\ No\ such\ file\ or\ directory$ ]]; then
      path=${BASH_REMATCH[2]} below=0
      for r in "${roots[@]}"; do [[ $path == "${r%/}"/* && $path != "$r" ]] && below=1; done
      [[ $below == 1 ]] && continue
    fi
    others+=$line$'\n'
  done < "$scratch/strays.err"
  if [[ -n $others || $rc -gt 1 ]]; then
    head -n 20 <<<"$others" >&2
    die 90 "cannot search for files of $user (find exit $rc)"
  fi
  if [[ -s $scratch/strays ]]; then
    head -n 20 "$scratch/strays" | tr -d '\000-\010\013-\037\177' | sed 's/^/  /' >&2
    die 90 "files of $user exist outside $root/runs ($(wc -l < "$scratch/strays") in all): remove them before gating"
  fi
  say "scan full $(awk -v a="${start/,/.}" -v b="${EPOCHREALTIME/,/.}" 'BEGIN { printf "%.1f", b - a }')"
}

case $action in
prepare)
  need name manifest sha tree unit run user group tools python roots checker
  # The transfer first: nothing else reads standard input.
  stage=$(umask 077; mktemp -d "$root/.incoming.XXXXXX") || die 99 "cannot create an incoming directory in $root"
  tar -x -f - -C "$stage" --no-same-owner --no-same-permissions || die 98 "the transfer could not be unpacked"
  name=${arg[name]} user=${arg[user]} group=${arg[group]} run=${arg[run]} unit=${arg[unit]}
  [[ $name =~ ^code\.[A-Za-z0-9]{6}$ ]] || die 99 "name= is not a code copy's name"
  [[ ${arg[manifest]} =~ ^[0-9a-f]{64}$ && ${arg[checker]} =~ ^[0-9a-f]{64}$ && ${arg[sha]} =~ ^[0-9a-f]{40}([0-9a-f]{24})?$ && ${arg[tree]} =~ ^[0-9a-f]{40}([0-9a-f]{24})?$ ]] \
    || die 99 "manifest=, checker=, sha= or tree= is malformed"
  [[ $run =~ $run_re ]] || die 99 "run= is not a run directory below $root/runs"
  [[ $unit =~ $unit_re ]] || die 99 "unit= is not a steps unit's name"
  [[ ${arg[tools]} == none ]] || plain "${arg[tools]}" || die 99 "tools= is not a plain absolute path"
  { plain "${arg[python]}" && [[ -x ${arg[python]} ]]; } || die 90 "python= is not an executable"
  got=$(stat -c '%U:%G:%a:%F' -- "$root")
  [[ $got == "$me:$group:2750:directory" ]] || die 90 "$root is $got, expected $me:$group:2750:directory"
  id -nG | tr ' ' '\n' | grep -qx -- "$group" || die 90 "$me is not in the group $group"
  getent passwd "$user" >/dev/null || die 90 "no account $user"
  reap "$stage"
  if [[ ! -e $root/runs ]]; then mkdir -m 2750 -- "$root/runs"; chmod 2750 -- "$root/runs"; fi
  got=$(stat -c '%U:%G:%a:%F' -- "$root/runs")
  [[ $got == "$me:$group:2750:directory" ]] || die 90 "$root/runs is $got, expected $me:$group:2750:directory"

  # The transfer, against the lead's figures: the manifest's sha256, then every file of the copy as the manifest names
  # it and nothing else (no link, no device, no file it does not name), then the commit and its tree.
  [[ -f $stage/manifest && ! -L $stage/manifest ]] || die 98 "the transfer has no manifest"
  [[ $(sha256sum < "$stage/manifest" | cut -d' ' -f1) == "${arg[manifest]}" ]] \
    || die 98 "the manifest differs from the lead's (sha256)"
  [[ -d $stage/code && ! -L $stage/code ]] || die 98 "the transfer has no code copy"
  odd=$(find "$stage/code" -mindepth 1 ! -type f ! -type d -print -quit)
  [[ -z $odd ]] || die 98 "the code copy holds an entry that is neither a file nor a directory: ${odd#"$stage/"}"
  ! grep -qvE '^[0-9a-f]{64}  [A-Za-z0-9._/-]+$' "$stage/manifest" || die 98 "the manifest has a malformed line"
  cmp -s <(cut -c67- "$stage/manifest") <(cd "$stage/code" && find . -type f -printf '%P\n' | sort) \
    || die 98 "the code copy's files differ from the manifest's list"
  (cd "$stage/code" && sha256sum --check --strict --quiet ../manifest) >/dev/null 2>&1 \
    || die 98 "a file of the code copy differs from the manifest"
  [[ -f $stage/candidate.bundle && ! -L $stage/candidate.bundle ]] || die 98 "the transfer has no bundle"
  # Main's parser for the tools check: out of the stage into this session's own directory, then checked there.
  [[ -f $stage/checker.py && ! -L $stage/checker.py ]] || die 98 "the transfer has no checker.py (main's parser)"
  install -m 0400 -T -- "$stage/checker.py" "$scratch/checker.py"
  [[ $(sha256sum < "$scratch/checker.py" | cut -d' ' -f1) == "${arg[checker]}" ]] \
    || die 98 "checker.py differs from main's parser as the lead sent it (sha256)"
  (umask 027; git init -q --bare --shared=0640 "$root/candidates.git")
  chmod 2750 -- "$root/candidates.git"
  cg() { GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null git --git-dir="$root/candidates.git" -c core.hooksPath=/dev/null "$@"; }
  (umask 027; cg fetch -q --no-tags "$stage/candidate.bundle" "refs/heads/gate/${arg[sha]}:refs/heads/gate/${arg[sha]}") \
    || die 98 "the bundle does not hold refs/heads/gate/${arg[sha]}"
  [[ $(cg rev-parse --verify --quiet "refs/heads/gate/${arg[sha]}^{commit}") == "${arg[sha]}" ]] \
    || die 98 "the bundle's commit is not ${arg[sha]}"
  [[ $(cg rev-parse --verify --quiet "refs/heads/gate/${arg[sha]}^{tree}") == "${arg[tree]}" ]] \
    || die 98 "the bundle's commit has another tree than ${arg[tree]}"
  dir=$root/$name
  [[ ! -e $dir && ! -L $dir ]] || die 99 "$dir exists"
  mv -T -- "$stage/code" "$dir"
  rm -rf -- "$stage"
  stage=""
  chgrp -R -- "$group" "$dir"
  find "$dir" -type f -exec chmod 0440 {} +
  find "$dir" -depth -type d -exec chmod 2550 {} +
  odd=$(find "$dir" \( ! -user "$me" -o ! -group "$group" -o \( -type d ! -perm 2550 \) -o \( -type f ! -perm 440 \) \
              -o \( ! -type d ! -type f \) \) -print -quit)
  [[ -z $odd ]] || die 90 "$odd in the code copy is not $me:$group 2550/0440"

  # The tools on this host, checked by main's parser (checker.py, verified above; never the copy's parser). The unit
  # checks them again itself. The result names the digest of the parser's listing (the pinned versions it verified).
  if [[ ${arg[tools]} == none ]]; then tools_check="unverified(none)"
  else
    out=$("${arg[python]}" -I -B "$scratch/checker.py" --check-tools "${arg[tools]}" 2>&1) \
      || { printf '%s\n' "$out" | tail -n 20 >&2; die 90 "the tools in ${arg[tools]} do not match the pins of main's parser"; }
    tools_check="verified:$(printf '%s\n' "$out" | sha256sum | cut -c1-16)"
    printf '%s\n' "$out" | sed 's/^/merge-gate-remote: /'
  fi
  idle "$user" "${arg[roots]}"
  # The steps unit runs without RestrictSUIDSGID= (lead-integrate.sh says why): the same conditions as on the lead's.
  [[ ,$(findmnt --task 1 -n -o OPTIONS --target /dev/shm), == *,nosuid,* ]] \
    || die 90 "/dev/shm is not mounted nosuid: refusing to run steps without RestrictSUIDSGID="
  group_entry=$(getent group "$group") || die 90 "no group $group"
  while IFS= read -r member; do
    [[ -z $member || $member == "$me" || $member == "$user" ]] || die 90 "group $group has the member $member"
  done < <(cut -d: -f4 <<<"$group_entry" | tr ',' '\n')
  others=$(getent passwd | awk -F: -v gid="$(cut -d: -f3 <<<"$group_entry")" -v gate="$user" -v lead="$me" \
    '$4 == gid && $1 != gate && $1 != lead { printf "%s ", $1 }')
  [[ -z $others ]] || die 90 "accounts with $group as their primary group: $others"
  home=$(getent passwd "$user" | cut -d: -f6)
  [[ $home =~ ^/[A-Za-z0-9/._-]+$ && -d $home && ! -L $home ]] || home=""
  version=$(systemctl show -p Version --value 2>/dev/null | sed -n '1s/^\([0-9][0-9]*\).*/\1/p' || true)

  sudo -n install -d -o "$user" -g "$group" -m 0700 -- "$run" "$run/home" || die 99 "could not create $run"
  for d in "$run" "$run/home"; do
    got=$(sudo -n stat -c '%U:%G:%a:%F' -- "$d") || die 99 "$d does not exist"
    [[ $got =~ ^$user:$group:(2700|700):directory$ ]] || die 90 "$d is $got, expected $user:$group:700:directory"
  done
  printf '%s.service\n' "$unit" >> "$record"
  say "READY code=$dir tools_check=$tools_check home=$home systemd=${version:-unreadable}"
  ;;
finish|abort)
  [[ $action == abort ]] || need name unit run user roots
  name=${arg[name]:-} unit=${arg[unit]:-} run=${arg[run]:-}
  [[ -z $unit ]] || stop_unit "$unit"
  if [[ -n $run ]]; then
    [[ $run =~ $run_re ]] || die 99 "run= is not a run directory below $root/runs"
    [[ ! -e $run ]] || sudo -n rm -rf --one-file-system -- "$run" || die 99 "could not remove $run"
  fi
  if [[ -n $name ]]; then
    [[ $name =~ ^code\.[A-Za-z0-9]{6}$ ]] || die 99 "name= is not a code copy's name"
    remove_mine "$root/$name"
  fi
  remove_mine "$root/candidates.git"
  for leftover in "$root"/.incoming.*; do
    [[ $leftover =~ /\.incoming\.[A-Za-z0-9]{6}$ ]] && remove_mine "$leftover"
  done
  : > "$record"
  [[ $action == abort ]] || idle "${arg[user]}" "${arg[roots]}"
  say "DONE $action"
  ;;
*) die 99 "unknown action $action" ;;
esac
