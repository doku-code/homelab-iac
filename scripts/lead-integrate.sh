#!/usr/bin/env bash
# lead-integrate.sh <worker-ref|branch> [--message M] [--no-push] [--accept-gate-change] [--accept-removed-steps]
#                   [--accept-scan-exception <fingerprint>]... [--gate-host local|<name>]:
# the lead's only path from a worker branch to main (TASK-064, docs/guides/engineering-orchestration.md
# "Integrating a change"). Run it from the lead's main checkout, on main.
#
#  1. a fresh worktree from the current origin/main, `git merge --no-ff` of the ref (a conflict stops here and
#     leaves the worktree for the lead). Nothing of the candidate runs as the lead: no hook (core.hooksPath=
#     /dev/null), no generator, no script; its workflows and harness.yaml are read as data by main's parser.
#  2. a candidate that touches the gate is refused unless --accept-gate-change: scripts/merge-gate* (with the report),
#     scripts/job_metrics.py (the report's push),
#     scripts/lead-integrate.sh, scripts/install-hooks.sh, .githooks/, the Makefile's install-hooks target,
#     harness.yaml, the workflows the gate does not run, an added workflow, a changed `on:` or `runs-on:`. With it,
#     main's gate runs first and the candidate's second; both must pass. While origin/main has no gate (bootstrap),
#     the flag is required before any file of the candidate is parsed.
#  3. main's parser derives the plan from the candidate's workflows (removed steps refused without
#     --accept-removed-steps; changed and reordered steps shown and stamped) into a lead-owned code directory with
#     main's merge-gate.sh and tools/agent-harness (read-only 2550/0440, checked with stat and find before each run).
#  4. two transient systemd units as claude-gate (`sudo -n systemd-run --wait --pipe --collect ...`: private /tmp
#     and /dev, no new privileges, no setuid/setgid files, read-only system, no /home, no other processes, only its
#     own 0700 run directory writable, cgroup killed, caps, a fixed environment): first the trusted checks (the
#     secret scan of a bare copy of the candidate, nothing of the candidate executed), then the plan's steps. Both are
#     refused while a process of the account runs or a file of it exists outside its runs directory. Everything the
#     units print is stripped of control characters; only the gate's own result lines are parsed.
#  5. stale generated docs (main's `harness docs index`, the candidate's `make docs-maps`, in the steps unit): the gate
#     returns a patch, applied only when it modifies generated files or creates exactly the harness's generated
#     names (all 100644, no rename, deletion or link; git apply's own reading must agree), committed into the merge,
#     and the candidate is gated again.
#     A secret-scan false positive is accepted in the same run with --accept-scan-exception <fingerprint> (repeatable;
#     the refusal prints each finding's fingerprint, file, rule and line, never its value): only when the candidate's
#     own .gitleaksignore is main's plus exactly those lines, each naming a commit of the candidate. The trusted checks
#     then use main's list plus those lines (no file of the candidate configures the scanner), and the stamp names them.
#  6. only on PASS: the stamp .local/merge-gate/<sha>.ok, a fast-forward of main and, unless --no-push,
#     `git push origin main` (which the installed pre-push hook checks against the stamp).
# Any failure stops the chain before main moves or anything is pushed.
#
# Its worktrees (work package 590, scripts/lead-worktrees.sh): each is recorded in .local/merge-gate/worktrees.tsv
# (running, then integrated, failed: <step> or interrupted). After a pass the worktree is recorded integrated and
# removed by the same checked `git worktree remove` as lead-cleanup.sh's, without --force (#831: main removed it at the
# end of every pass, and a kept full checkout per integration fills the workstation's disk); a check that refuses keeps
# it, recorded, never failing the run. LEAD_INTEGRATE_RELEASE_WORKTREE=no keeps it (any other value but yes too, with a
# note). A failed run keeps its worktree. At its start a run records an interrupted one and counts the recorded
# worktrees of earlier runs; it removes none (make lead-cleanup shows them, make lead-cleanup-apply removes).
#
# --gate-host <name> (TASK-118, work package 312): the steps units (main's, and the candidate's when its executor
# differs) run on a validation guest named in the lead-owned .local/merge-gate/gate-hosts.conf (never in the candidate,
# never from the environment); its `default <name>` line sets the host when the flag is absent; without the file, or
# with --gate-host local, everything runs here exactly as before. The trusted checks unit always runs here, first: it
# decides whether the candidate leaves this machine. For each remote unit, over SSH with the host's own key and pinned
# host key (no agent, no forwarding, no configuration file, no environment sent): main's scripts/merge-gate-remote.sh
# as the session's command, the code copy (plan.tsv pointing into the guest's copy) and a bundle of the commit as a tar
# stream, checked there against the manifest's sha256, the sha and the tree before anything runs; then the unit, the
# same `sudo -n systemd-run` command line with the guest's paths, its exit status observed over this SSH session; then
# the guest's cleanup and full search. MAPS-STALE from a remote unit is a failure (the lead regenerates locally, with
# --gate-host local). An unreachable guest, a host key mismatch, a transfer mismatch, a timeout or a killed unit each
# stops the run with its own message; nothing falls back to local by itself. The stamp and the report record the host,
# the code copy's and the plan's sha256 and the tools check.
set -euo pipefail
# bash reads a script while it runs it, and this one fast-forwards the checkout it is read from (and a lead may edit
# it during a two-hour run): everything below is one function, parsed whole before anything runs, called on the last
# line together with the exit, so no later change to this file reaches the running integration.
main() {

die() { die_reason=$*; echo "lead-integrate: $*" >&2; exit 1; }
# Everything derived from the candidate (names, paths, unit output) passes through this before a terminal or a stamp.
# C0 controls and DEL (tr), and C1 controls in UTF-8 (U+0080 to U+009F: the bytes C2 80 to C2 9F; GNU sed under LC_ALL=C
# matches bytes, so no locale decides it; -u: unit output passes through line by line).
# Repeated until nothing changes: C2 C2 9B 9B would otherwise leave C2 9B.
clean() { LC_ALL=C tr -d '\000-\010\013-\037\177' | LC_ALL=C sed -u ':a; s/\xc2[\x80-\x9f]//g; ta'; }
# The lead runs it, never root: as root every check of an owner below would hold trivially and sudo would add nothing.
(( EUID != 0 )) && [[ $(id -u) != 0 ]] || die "refusing to run as root: run it as the lead (it uses sudo -n itself for the units and the run directories)"
# Every MERGE_GATE_* and LEAD_INTEGRATE_* variable set for this run changes what it checks or where (the gate's PATH
# and interpreter, the roots searched for strays, the addresses the steps unit may not reach, ...): named in a NOTE
# and in the stamp (env_override=<name>), never with its value (MERGE_GATE_PUBLIC_IPV4 is the site's address).
# LEAD_WORKTREES_ROOT (#595: where the integration worktrees go) and LEAD_WORKTREES_MOUNTINFO / LEAD_WORKTREES_PIDNS
# (#831: what the release's process scan believes about /proc) are recorded the same way.
env_overrides=()
mapfile -t env_overrides < <(compgen -e | LC_ALL=C grep -E '^((MERGE_GATE|LEAD_INTEGRATE)_[A-Za-z0-9_]*|LEAD_WORKTREES_(ROOT|MOUNTINFO|PIDNS))$' | LC_ALL=C sort || true)
[[ ${#env_overrides[@]} == 0 ]] \
  || echo "lead-integrate: NOTE environment overrides for this run (names only, recorded in the stamp): ${env_overrides[*]}"
# Git's own environment changes what every git call below sees (GIT_DIR, GIT_WORK_TREE, GIT_INDEX_FILE, GIT_NAMESPACE,
# the object directories, GIT_*_PATHSPECS, GIT_CONFIG_GLOBAL/SYSTEM/COUNT, GIT_EXEC_PATH, GIT_EXTERNAL_DIFF,
# GIT_DIFF_OPTS, GIT_ATTR_SOURCE, ...): a run is refused while any GIT_* variable is set, named, never its value, except
# these, none of which can change a read that decides something:
#   GIT_EDITOR, GIT_PAGER: replaced below (GIT_EDITOR=true, GIT_MERGE_AUTOEDIT=no, GIT_PAGER=cat) before any git call;
#     every merge and amend is --no-edit, and the output the script reads is never a terminal anyway.
#   GIT_TERMINAL_PROMPT, GIT_ASKPASS: only whether and how git asks the lead for a credential (the fetch and the final
#     push to origin); the program is the lead's own, and what is fetched is checked by sha.
#   GIT_CONFIG_NOSYSTEM: drops the system scope for every git call alike; the core.hooksPath and driver checks below read
#     the same scopes git then uses, and it adds no setting (the offline tests set it).
# The script's own exports (GIT_CONFIG_COUNT/KEY/VALUE, GIT_LFS_SKIP_SMUDGE, GIT_ATTR_NOSYSTEM, and those three) come
# after this check.
git_env_allowed=" GIT_EDITOR GIT_PAGER GIT_TERMINAL_PROMPT GIT_ASKPASS GIT_CONFIG_NOSYSTEM "
git_env_refused=()
while IFS= read -r name; do
  [[ $git_env_allowed == *" $name "* ]] || git_env_refused+=("$name")
done < <(compgen -e | LC_ALL=C grep -E '^GIT_' | LC_ALL=C sort || true)
[[ ${#git_env_refused[@]} == 0 ]] \
  || die "refusing to run with git's environment set: ${git_env_refused[*]} (unset it; allowed:${git_env_allowed% })"
export GIT_EDITOR=true GIT_MERGE_AUTOEDIT=no GIT_PAGER=cat
# The drivers' overrides and the hooks check (why: where the integration calls them, after the configuration).
refuse_hooks_path() {  # refuse_hooks_path <git dir option...>
  local hooks_path
  hooks_path=$(git "$@" config --get-all core.hooksPath 2>/dev/null | clean | tr '\n' ' ' || true)
  [[ -z $hooks_path ]] || die "core.hooksPath is set for the lead${1:+ in the integration worktree} (${hooks_path% }): unset it in every scope (git config --show-origin --get-all core.hooksPath) before integrating; the pre-push hook lives in .git/hooks (make install-hooks)"
}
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

# The worktrees' record and judgement (work package 590): scripts/lead-worktrees.sh, the one implementation shared with
# lead-cleanup.sh, read now with the rest of this script (a later change to it does not reach this run). Changed only as
# the gate is (gate_paths).
lw_lib=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)/lead-worktrees.sh
[[ -f $lw_lib ]] || die "$lw_lib is missing"
# shellcheck source=scripts/lead-worktrees.sh
. "$lw_lib"

# lead-integrate.sh prepare <ref> [--wp <n>] [--purpose review|candidate]: a review or preparation worktree of the
# lead's, made the way the gate makes its own (added detached without a checkout, the hooks check and the drivers'
# overrides for it, then checked out with hooks off) in the integration directory (lw_integrate_root), recorded in .local/merge-gate/worktrees.tsv
# with its purpose and work package (--wp, else what the ref names: wp-N, wp/N or #N), its path printed. No lock: it is
# added locked (`git worktree add --lock`) and unlocked only once its record is written, so a cleanup never judges it
# without its record; its record line is one atomic append. lead-cleanup.sh releases it like any other worktree, after
# the retention delay.
prepare_worktree() {
  local pref="" pwp="" purpose=review commit label path repo
  prepared=0
  while [[ $# -gt 0 ]]; do
    case $1 in
      --wp) [[ $# -ge 2 && $2 =~ ^[0-9]{1,6}$ ]] || die "prepare: --wp needs a work package number"; pwp=$((10#$2)); shift 2 ;;
      --purpose) [[ $# -ge 2 && ( $2 == review || $2 == candidate ) ]] || die "prepare: --purpose is review or candidate"; purpose=$2; shift 2 ;;
      -h|--help) sed -n '/^# lead-integrate.sh prepare/,/^prepare_worktree/p' "$0" | sed '$d; s/^# \{0,1\}//'; return 0 ;;
      -*) die "prepare: unknown option $(clean <<<"$1")" ;;
      *) [[ -z $pref ]] || die "prepare: one ref only"; pref=$1; shift ;;
    esac
  done
  [[ -n $pref ]] || die "usage: lead-integrate.sh prepare <ref> [--wp <n>] [--purpose review|candidate]"
  repo=$(git rev-parse --show-toplevel) || die "run it in the lead's main checkout"
  cd "$repo"
  refuse_hooks_path
  neutralize
  [[ $(git rev-parse --path-format=absolute --git-dir) == "$(git rev-parse --path-format=absolute --git-common-dir)" ]] \
    || die "run it from the main checkout, not from a worktree"
  integrate_root=$(lw_integrate_root "$repo" 2>&1) || die "$integrate_root"
  lw_init "$repo" "$integrate_root" || die "no branch main in $repo"
  commit=$(git rev-parse --verify --quiet "$pref^{commit}") || die "prepare: unknown ref '$(clean <<<"$pref")'"
  [[ -n $pwp ]] || pwp=$(lw_wp_of "$pref")
  [[ $pwp != - ]] || pwp=""
  label=$(printf '%s' "$pref" | tr -c 'A-Za-z0-9._-' '-')
  path=$integrate_root/$purpose-${pwp:+wp$pwp-}${label:0:60}-$(date +%Y%m%d%H%M%S)
  mkdir -p -- "$integrate_root"
  [[ ! -e $path && ! -L $path ]] || die "prepare: $path exists"
  git -c core.hooksPath=/dev/null -c core.fsmonitor=false worktree add -q --no-checkout --detach --lock \
    --reason "lead-integrate.sh prepare: being recorded" "$path" "$commit"
  # whatever happens from here: recorded, and unlocked (a failed one stays for the lead, judged like any other)
  prepare_path=$path prepare_purpose=$purpose prepare_ref=$pref prepare_commit=$commit prepare_wp=${pwp:--}
  # the commit is recorded as '-': a failed prepare made no commit of the gate's, whatever its purpose (#831)
  trap 'if ((prepared == 0)); then lw_record "$prepare_path" "failed: prepare: ${die_reason:-interrupted}" "$prepare_purpose" "$prepare_ref" "$lw_main" - "$prepare_wp" "$$" >&2 || true
          git worktree unlock "$prepare_path" 2>/dev/null || true; fi' EXIT
  refuse_hooks_path -C "$path"
  neutralize -C "$path"
  git -C "$path" -c core.hooksPath=/dev/null -c core.fsmonitor=false reset -q --hard "$commit"
  lw_record "$path" prepared "$purpose" "$pref" "$lw_main" "$commit" "${pwp:--}" "$$" >&2 || die "prepare: the record could not be written"
  git worktree unlock "$path"
  prepared=1
  printf '%s\n' "$path"
}
if [[ ${1:-} == prepare ]]; then shift; prepare_worktree "$@"; return; fi
ref="" message="" push=1 accept_gate=0 accept_removed=0 scan_exceptions=() gate_host=""
while [[ $# -gt 0 ]]; do
  case $1 in
    --message) [[ $# -ge 2 ]] || die "--message needs a value"; message=$2; shift 2 ;;
    --message=*) message=${1#--message=}; shift ;;
    --no-push) push=0; shift ;;
    --accept-gate-change) accept_gate=1; shift ;;
    --accept-removed-steps) accept_removed=1; shift ;;
    --accept-scan-exception) [[ $# -ge 2 ]] || die "--accept-scan-exception needs a fingerprint"; scan_exceptions+=("$2"); shift 2 ;;
    --accept-scan-exception=*) scan_exceptions+=("${1#--accept-scan-exception=}"); shift ;;
    --gate-host) [[ $# -ge 2 ]] || die "--gate-host needs local or a host's name"; gate_host=$2; shift 2 ;;
    --gate-host=*) gate_host=${1#--gate-host=}; shift ;;
    -h|--help) sed -n '2,/^set -euo pipefail$/p' "$0" | sed '$d; s/^# \{0,1\}//'; exit 0 ;;
    -*) die "unknown option $1" ;;
    *) [[ -z $ref ]] || die "one ref only"; ref=$1; shift ;;
  esac
done
[[ -n $ref ]] || die "usage: lead-integrate.sh <worker-ref|branch> [--message M] [--no-push] [--accept-gate-change] [--accept-removed-steps] [--accept-scan-exception <fingerprint>]... [--gate-host local|<name>]"
host_re='^[a-z0-9][a-z0-9.-]{0,62}$'
[[ -z $gate_host || $gate_host =~ $host_re ]] || die "--gate-host: '$(clean <<<"$gate_host")' is not local or a host's name ([a-z0-9.-])"
# A gitleaks fingerprint of a history scan: <commit>:<file>:<rule>:<line>, one line of .gitleaksignore.
for fp in "${scan_exceptions[@]}"; do
  [[ $fp =~ ^[0-9a-f]{40}:[^[:cntrl:]]+:[A-Za-z0-9_.-]+:[0-9]+$ ]] \
    || die "--accept-scan-exception: '$(clean <<<"$fp")' is not a gitleaks fingerprint (<commit>:<file>:<rule>:<line>)"
done

# Fixed configuration (environment overrides exist for the offline tests and for a relocated install).
gate_user=${MERGE_GATE_USER:-claude-gate}
gate_group=${MERGE_GATE_GROUP:-claude-gate}
gate_root=${MERGE_GATE_ROOT:-/srv/merge-gate}
gate_runs=$gate_root/runs
# The gate account's home in the password database. Tools that ask the database rather than $HOME (Ansible's
# `echo ~user` for its temporary directory over the local connection) would write there, and it is read-only in the
# unit: each run's own home directory is mounted over it for that unit.
gate_entry=$(getent passwd "$gate_user") || die "the gate account $gate_user has no passwd entry (the role creates it): refusing to gate"
gate_home=$(cut -d: -f6 <<<"$gate_entry")
gate_tools=${MERGE_GATE_TOOLS:-/opt/merge-gate-tools}
gate_path=${MERGE_GATE_PATH:-/usr/bin:/bin}
gate_python=${MERGE_GATE_PYTHON:-/usr/bin/python3}
# Concurrent steps in the steps unit (TASK-112): unset, the gate's default (4, fewer on fewer cores).
gate_jobs=${MERGE_GATE_JOBS:-}
[[ -z $gate_jobs || $gate_jobs =~ ^[1-9][0-9]?$ ]] || die "MERGE_GATE_JOBS must be a number from 1 to 99"
# The run report's bound (the push included), checked before anything is created.
report_timeout=${LEAD_INTEGRATE_REPORT_TIMEOUT:-60}
[[ $report_timeout =~ ^[1-9][0-9]{0,3}$ ]] || die "LEAD_INTEGRATE_REPORT_TIMEOUT must be a number of seconds from 1 to 9999"
stray_roots=${MERGE_GATE_STRAY_ROOTS:-/ /tmp /var/tmp /dev/shm /run}
stray_prune=${MERGE_GATE_STRAY_PRUNE-/var/lib/containerd /var/lib/docker /var/lib/containers}  # empty: nothing left out
# What a steps or checks unit can write outside its run directory, from its properties in run_unit's gate_argv
# (TASK-118 correction 5): ProtectSystem=strict and ProtectHome=yes make every path read-only but ReadWritePaths=$run
# and BindPaths=$run/home:<the gate's home> (both below $gate_runs, removed after the unit); PrivateTmp=yes puts /tmp
# and /var/tmp in the unit's own directories below the host's /tmp and /var/tmp (removed when it stops);
# PrivateDevices=yes leaves the host's /dev/shm writable. RemoveIPC=yes removes its IPC objects. Between units only
# these are searched; the full search runs before the first unit and after the last, before main moves.
write_set=${MERGE_GATE_WRITE_SET:-/tmp /var/tmp /dev/shm}  # an override for the offline tests
keep_days=${MERGE_GATE_KEEP_DAYS:-14}
runtime_max=2h memory_max=5G tasks_max=4096
# The kernel keyrings (TASK-124): systemd's default KeyringMode=private gives each unit a session keyring of its own, but
# the gate account's user keyring and persistent keyring are shared by all its units and no search between units sees
# them. No step uses keyrings, so both units refuse the three calls that reach them (EPERM, not a SIGSYS kill): no unit
# can leave a key there for a later one. A deny-list keeps every other call as it was (systemd.exec(5)).
keyring_calls="add_key keyctl request_key"
# The steps unit shares this machine with the lead and the workers: above MemoryHigh the kernel reclaims the unit's own
# memory and slows it down, so the machine keeps room before the unit reaches MemoryMax (TASK-112, review round 1).
# From the measured peaks (TASK-118, 2026-12-07, the steps unit under the CPU budget: 2.3, 1.9 and 1.7 GiB, page cache
# included, 4 jobs; the budget allows 5 at most): MemoryHigh about 1.7 times the highest, MemoryMax one more GiB. Past
# MemoryMax the kernel kills inside the unit and OOMPolicy=stop (pinned below, not left to the manager's default) stops
# the whole unit, which fails: a failed gate run, main does not move. Never just the killed process with the unit going
# on, where a step waiting for a subprocess to fail could take the kill for the failure it expected. The workers'
# slice (the agent_worker role) keeps MemoryHigh=6G: 4 + 6 GiB of high marks leave 5.4 of the workstation's 15.4 GiB.
memory_high=4G
# The units' resource figures for the report (TASK-118): the lead reads each unit's cgroup counters every few seconds
# while it runs (sample_unit below); LEAD_INTEGRATE_CGROUP_ROOT exists for the offline tests' fake tree.
sample_every=${LEAD_INTEGRATE_SAMPLE_SECONDS:-2}
[[ $sample_every =~ ^[1-9][0-9]?$ ]] || die "LEAD_INTEGRATE_SAMPLE_SECONDS must be a number of seconds from 1 to 99"
cgroup_root=${LEAD_INTEGRATE_CGROUP_ROOT:-/sys/fs/cgroup}
output_max=$(( ${MERGE_GATE_OUTPUT_MAX_MIB:-64} * 1024 * 1024 ))  # unit output kept and shown; the rest is cut
remote=${LEAD_INTEGRATE_REMOTE:-origin}
lead_user=$(id -un)
nohooks=(-c core.hooksPath=/dev/null -c core.fsmonitor=false)
gate_files=(scripts/merge-gate.sh scripts/merge-gate-steps.py)
# The report and its push helper run as the lead at the end of every integration (main's copies), and the guest's
# helper runs as the lead's account on a validation guest (main's copy): changed only as the gate is, with
# --accept-gate-change.
gate_paths=(scripts/merge-gate.sh scripts/merge-gate-steps.py scripts/lead-integrate.sh scripts/lead-worktrees.sh scripts/install-hooks.sh .githooks
            scripts/merge-gate-report.py scripts/job_metrics.py scripts/merge-gate-remote.sh
            harness.yaml .forgejo/workflows/deploy.yml .forgejo/workflows/harness-wiki-publish.yml
            .forgejo/workflows/publish-ci-base.yml .forgejo/workflows/publish-vulnerability-lookup.yml .gitleaksignore .gitleaks.toml)
# What the trusted generators and checks need from main: the harness, its configuration, docs-maps' page list, the
# workflows to compare with.
trusted_paths=(tools/agent-harness harness.yaml scripts/docs-maps.py .forgejo/workflows)

# The setgid group of what the lead creates below $gate_root survives only for a member of that group.
id -nG | tr ' ' '\n' | grep -qx -- "$gate_group" \
  || die "$lead_user is not in group $gate_group in this session (the role adds it): log in again, or run it under 'sg $gate_group'"
for value in "$gate_root" "$gate_tools" "$gate_path" "$gate_python"; do
  [[ $value =~ ^[A-Za-z0-9/._:-]+$ ]] || die "unexpected characters in '$value' (it becomes a systemd property)"
done
[[ -x $gate_python ]] || die "$gate_python missing (the role installs python3-yaml)"
# PrivatePIDs= (systemd 257 and later): each unit's processes in a PID namespace of their own. The service manager
# (PID 1), not the systemd-run client on PATH, decides whether it applies: its version is read from the manager, and
# below 257 or unreadable the run is refused, unless the lead sets MERGE_GATE_ALLOW_NO_PRIVATE_PIDS=1 (then a NOTE
# and the stamp's private_pids=no say so).
systemctl_bin=${MERGE_GATE_SYSTEMCTL:-/usr/bin/systemctl}  # an override for the offline tests
[[ $systemctl_bin =~ ^/[A-Za-z0-9/._-]+$ ]] || die "unexpected characters in '$systemctl_bin'"
manager_version=$("$systemctl_bin" show -p Version --value 2>/dev/null | sed -n '1s/^\([0-9][0-9]*\).*/\1/p' || true)
pid_props=() pid_note=""
if [[ $manager_version =~ ^[0-9]{1,6}$ ]] && (( 10#$manager_version >= 257 )); then pid_props=(-p PrivatePIDs=yes)
else
  pid_note="the service manager reports version '${manager_version:-unreadable}': the units run without PrivatePIDs= (systemd 257 or later)"
  [[ ${MERGE_GATE_ALLOW_NO_PRIVATE_PIDS:-0} == 1 ]] \
    || die "$pid_note: refusing to gate (MERGE_GATE_ALLOW_NO_PRIVATE_PIDS=1 runs without it, recorded in the stamp)"
fi

repo=$(git rev-parse --show-toplevel)
cd "$repo"
# Where the integration worktrees go (#595): lead-worktrees.sh's lw_integrate_root, the derivation lead-cleanup.sh uses.
integrate_root=$(lw_integrate_root "$repo" 2>&1) || die "$integrate_root"
# Drivers off for every git call of this script (exported once: helper functions and the worktree's git inherit it).
# The worktree merge, the fast-forward and any diff of this script handle the candidate's content as the lead, and a
# .gitattributes can name any driver that some scope configures (on the workstation /etc/gitconfig configures git-lfs
# for every repository): each configured filter, textconv, external diff and merge driver, from every scope this
# repository sees (system, global, local, worktree, includes, the environment), is overridden for these calls:
# clean, smudge and process empty (git then runs no filter), required false, textconv and command empty (a diff that
# would need one fails, nothing runs), a merge driver replaced by git's own text merge (git merge-file). The refusal of
# such attributes in the candidate (below) is the main line; this is the second. GIT_LFS_SKIP_SMUDGE, GIT_ATTR_NOSYSTEM
# and core.attributesFile=/dev/null are belt and braces: no filter of git-lfs runs once its filter config is empty,
# and the attributes of /etc/gitattributes or the lead's own attributes file name no driver the candidate chose.
# core.hooksPath set in any scope (or the environment) would make the push, the one call that runs hooks, use a hooks
# directory other than .git/hooks, possibly one inside a working tree the candidate's files reach: refused. (The
# script's own -c core.hooksPath=/dev/null per call is not config and is not seen here.)
# Both run here and again in the integration worktree before anything is checked out or merged there (a conditional
# include on the worktree's gitdir loads only for git calls there): a driver first seen there is overridden too, like
# any other (refusing it would stop runs on a workstation whose includes are legitimate, and the override is the same
# protection), a core.hooksPath first seen there refuses the run.
# (refuse_hooks_path and neutralize are defined at the top of main: `prepare` uses them too.)
refuse_hooks_path
neutralize
[[ $(git rev-parse --path-format=absolute --git-dir) == "$(git rev-parse --path-format=absolute --git-common-dir)" ]] \
  || die "run it from the main checkout, not from a worktree"
[[ $(git symbolic-ref -q --short HEAD || true) == main ]] || die "the checkout is not on main"
git diff --quiet HEAD -- || die "the main checkout has uncommitted changes to tracked files"
stamps=$repo/.local/merge-gate
mkdir -p "$stamps" "$integrate_root"
# One integration at a time: runs are cleaned up between them. The time until both locks are held is the run's queue
# time in the report (both are taken without waiting today: another run stops this one).
queue_start=${EPOCHREALTIME//[.,]/}
exec 9>>"$stamps/.integrate.lock"
flock -n 9 || die "another lead-integrate.sh is running"

# owner:group:mode:type of a path, never following a symlink.
expect_stat() {  # expect_stat <path> <owner> <group> <mode regex> <type>
  local got
  got=$(stat -c '%U:%G:%a:%F' -- "$1" 2>/dev/null) || die "$1 does not exist"
  [[ $got =~ ^$2:$3:($4):$5$ ]] || die "$1 is $got, expected $2:$3:$4:$5 (refusing to run the gate)"
}
check_gate_root() {
  expect_stat "$gate_root" "$lead_user" "$gate_group" 2750 directory
  expect_stat "$gate_root/candidates.git" "$lead_user" "$gate_group" '2750|750' directory
  expect_stat "$gate_runs" "$lead_user" "$gate_group" 2750 directory
}

expect_stat "$gate_root" "$lead_user" "$gate_group" 2750 directory
if [[ ! -e $gate_root/candidates.git ]]; then
  (umask 027; git init -q --bare --shared=0640 "$gate_root/candidates.git")
  chmod 2750 "$gate_root/candidates.git"
fi
if [[ ! -e $gate_runs ]]; then mkdir -m 2750 -- "$gate_runs"; chmod 2750 -- "$gate_runs"; fi
check_gate_root
cgit() { git --git-dir="$gate_root/candidates.git" "${nohooks[@]}" "$@"; }
# One integration per gate tree, whichever checkout starts it (the lock above is per checkout): what an earlier run
# left below $gate_root, and the units it started, can then only be an interrupted run's (TASK-118).
# The lock and the units' record: made with umask 027 (the gate root is setgid to the gate's group, which must not
# write them) and checked like the gate root's other entries.
units_record=$gate_root/.units
for entry in "$gate_root/.integrate.lock" "$units_record"; do
  [[ ! -L $entry ]] || die "$entry is a link"
  (umask 027; : >> "$entry")
  expect_stat "$entry" "$lead_user" "$gate_group" '640|600' 'regular (empty )?file'
done
exec 8>>"$gate_root/.integrate.lock"
flock -n 8 || die "another integration is using $gate_root"
queue_us=$(( ${EPOCHREALTIME//[.,]/} - queue_start ))

# The validation guests (TASK-118, work package 312): the lead's own file beside the stamps, never the candidate's and
# never the environment. One line per guest, `host <name> key=value...`, and at most one `default <name>` (the host
# when --gate-host is not given; without the file or the line: local). Read only when the host is not `local` by the
# flag: --gate-host local never depends on it. Keys: ssh=<account>@<address> (required), identity=<private key file>
# and known_hosts=<file pinning the guest's host key under <name>> (required; the lead's own, the key 0600 or 0400,
# neither writable by anyone else), memory_max and memory_high (required: the steps unit's MemoryMax= and MemoryHigh=
# on that host, at most what it has; e.g. 3G and 2560M), port (22), root (/srv/merge-gate), user and group
# (claude-gate), tools (/opt/merge-gate-tools), python (/usr/bin/python3), path (the unit's PATH: /usr/bin:/bin),
# session_path (the PATH of the lead's sessions there, set with env -i: /usr/bin:/bin), roots (the stray search's
# roots, colon-separated: /:/tmp:/var/tmp:/dev/shm:/run), unit_timeout (7500 s: the unit's RuntimeMaxSec= and a
# margin) and session_timeout (900 s: each SSH session around a unit). One lead per guest: two leads (or two clones)
# using the same guest would reap each other's units (the guest's lock is held per session, not across the unit).
hosts_file=$stamps/gate-hosts.conf
gh_default="" gh_hosts=" "
declare -A gh_set=()
if [[ $gate_host != local ]] && [[ -e $hosts_file || -L $hosts_file ]]; then
  [[ ! -L $hosts_file ]] || die "$hosts_file is a link"
  hosts_stat=$(stat -c '%U:%a:%F' -- "$hosts_file")
  [[ $hosts_stat =~ ^$lead_user:[0-7][0145][0145]:regular( empty)?\ file$ ]] \
    || die "$hosts_file is $hosts_stat: it must be $lead_user's regular file, writable by nobody else"
  while IFS= read -r line || [[ -n $line ]]; do
    line=${line%%#*}
    read -r -a words <<<"$line"
    [[ ${#words[@]} -gt 0 ]] || continue
    case ${words[0]} in
      default)
        [[ ${#words[@]} == 2 && ${words[1]} =~ $host_re ]] || die "$hosts_file: malformed default line"
        gh_default=${words[1]} ;;
      host)
        [[ ${#words[@]} -ge 3 && ${words[1]} =~ $host_re && ${words[1]} != local && ${words[1]} != default ]] \
          || die "$hosts_file: malformed host line"
        gh_hosts+="${words[1]} "
        for word in "${words[@]:2}"; do
          [[ $word =~ ^(ssh|port|identity|known_hosts|root|user|group|tools|python|path|session_path|roots|unit_timeout|session_timeout|memory_max|memory_high)=([A-Za-z0-9/._:@-]+)$ ]] \
            || die "$hosts_file: host ${words[1]}: malformed or unknown setting '$(clean <<<"${word%%=*}")'"
          gh_set[${words[1]}/${BASH_REMATCH[1]}]=${BASH_REMATCH[2]}
        done ;;
      *) die "$hosts_file: unknown line '$(clean <<<"${words[0]}")' (default <name>, or host <name> key=value...)" ;;
    esac
  done < "$hosts_file"
fi
[[ -n $gate_host ]] || gate_host=${gh_default:-local}
if [[ $gate_host != local ]]; then
  [[ $gh_hosts == *" $gate_host "* ]] || die "--gate-host $gate_host: no such host in $hosts_file"
  hs() { printf '%s' "${gh_set[$gate_host/$1]:-$2}"; }
  r_ssh=$(hs ssh) r_port=$(hs port 22) r_identity=$(hs identity) r_known=$(hs known_hosts)
  r_root=$(hs root /srv/merge-gate) r_user=$(hs user claude-gate) r_group=$(hs group claude-gate)
  r_tools=$(hs tools /opt/merge-gate-tools) r_python=$(hs python /usr/bin/python3) r_path=$(hs path /usr/bin:/bin)
  r_session_path=$(hs session_path /usr/bin:/bin) r_roots=$(hs roots /:/tmp:/var/tmp:/dev/shm:/run)
  r_unit_timeout=$(hs unit_timeout 7500) r_session_timeout=$(hs session_timeout 900)
  r_memory_max=$(hs memory_max) r_memory_high=$(hs memory_high)
  [[ $r_ssh =~ ^[a-z_][a-z0-9_-]{0,31}@[A-Za-z0-9][A-Za-z0-9.:-]*$ ]] || die "$hosts_file: host $gate_host needs ssh=<account>@<address>"
  [[ $r_port =~ ^[1-9][0-9]{0,4}$ && $r_unit_timeout =~ ^[1-9][0-9]{0,5}$ && $r_session_timeout =~ ^[1-9][0-9]{0,4}$ ]] \
    || die "$hosts_file: host $gate_host: port, unit_timeout and session_timeout are numbers"
  [[ $r_user =~ ^[a-z_][a-z0-9_-]{0,31}$ && $r_group =~ ^[a-z_][a-z0-9_-]{0,31}$ ]] || die "$hosts_file: host $gate_host: user and group are account names"
  # The memory of the steps unit there: the lead's figures for that host, never the workstation's defaults.
  mem_bytes() { [[ $1 =~ ^([1-9][0-9]{0,6})([KMG])$ ]] || return 1
    case ${BASH_REMATCH[2]} in K) echo $(( BASH_REMATCH[1] << 10 )) ;; M) echo $(( BASH_REMATCH[1] << 20 )) ;; G) echo $(( BASH_REMATCH[1] << 30 )) ;; esac; }
  r_memory_max_b=$(mem_bytes "$r_memory_max") && r_memory_high_b=$(mem_bytes "$r_memory_high") \
    || die "$hosts_file: host $gate_host needs memory_max=<n>K|M|G and memory_high=<n>K|M|G (the steps unit's limits there, at most what the host has)"
  (( r_memory_high_b <= r_memory_max_b )) || die "$hosts_file: host $gate_host: memory_high is above memory_max"
  for value in "$r_root" "$r_python" "$r_identity" "$r_known" ${r_tools/#none/} ${r_path//:/ } ${r_session_path//:/ } ${r_roots//:/ }; do
    [[ $value == / || ( $value =~ ^/[A-Za-z0-9._/-]*[A-Za-z0-9._-]$ && $value != *..* && $value != *//* ) ]] \
      || die "$hosts_file: host $gate_host: '$(clean <<<"$value")' is not a plain absolute path (identity and known_hosts are required)"
  done
  # The key and the pinned host key: the lead's own files, nobody else can change them. The pin is copied into the
  # run's private directory (below) and ssh reads only that copy: a later change of the file does not reach this run.
  [[ ! -L $r_identity && $(stat -c '%U:%a:%F' -- "$r_identity" 2>/dev/null) =~ ^$lead_user:[46]00:regular\ file$ ]] \
    || die "$r_identity (host $gate_host's identity) must be $lead_user's regular file, mode 0600 or 0400"
  [[ ! -L $r_known && $(stat -c '%U:%a:%F' -- "$r_known" 2>/dev/null) =~ ^$lead_user:[0-7][0145][0145]:regular\ file$ ]] \
    || die "$r_known (host $gate_host's pinned host key) must be $lead_user's non-empty regular file, writable by nobody else"
  echo "lead-integrate: the steps units run on $gate_host ($r_ssh, host key pinned in $r_known); the trusted checks run here"
fi
# An interrupted run (the lead's script killed, the machine rebooted) never reached its cleanup: what it left of its
# own kind goes now, and nothing else. A gate unit still running (only after a kill that skipped the cleanup: a
# reboot ends them all, and KillMode=control-group ends every process of a unit with it) is stopped first, and only
# a unit this gate root started: run_unit records each name in $units_record (under this lock) before it starts the
# unit, so a unit of another gate root (a relocated install), one run by hand, the role's proof unit or anything
# else named merge-gate-* is never stopped. A recorded name must also be of the form run_unit gives it
# (merge-gate-<sha12>-<label>-<mode>-<pid>-<attempt>). Stopped as cleanup() does: root's systemctl, never the
# override of the offline tests. Then the code copies: directories named as mktemp names them (code.XXXXXX), the
# lead's own, not links. The private directories go below (they live beside the stamps).
# A failed listing stops the run before the record is emptied: the next run can still stop a unit left running.
leftover_list=$("$systemctl_bin" list-units --all --plain --no-legend --type=service 'merge-gate-*' 2>/dev/null) \
  || die "could not list the merge-gate units (systemctl list-units failed): nothing stopped, the record $units_record kept; retry"
while read -r leftover_unit _; do
  [[ $leftover_unit =~ ^merge-gate-[0-9a-f]{12}-(trusted|main|candidate)-(checks|steps)-[0-9]+-[0-9]+\.service$ ]] || continue
  grep -qxF -- "$leftover_unit" "$units_record" || continue
  sudo -n systemctl stop -- "$leftover_unit" || die "could not stop $leftover_unit, left running by an interrupted integration"
  echo "lead-integrate: stopped the leftover unit $leftover_unit"
done <<<"$leftover_list"
: > "$units_record"
for leftover in "$gate_root"/code.*; do
  [[ $leftover =~ /code\.[A-Za-z0-9]{6}$ && -d $leftover && ! -L $leftover && -O $leftover ]] || continue
  chmod -R u+w -- "$leftover" && rm -rf -- "$leftover" || die "could not remove the leftover $leftover"
  echo "lead-integrate: removed the leftover $leftover"
done

# Gate refs of failed candidates are kept for inspection, removed $keep_days days after the lead recorded them.
refs_record=$stamps/gate-refs.tsv
touch "$refs_record"
cutoff=$(( $(date +%s) - keep_days * 86400 ))
: > "$refs_record.new"
while IFS=$'\t' read -r when name; do
  [[ $when =~ ^[0-9]+$ && $name == refs/heads/gate/* ]] || continue
  if (( when < cutoff )); then cgit update-ref -d "$name" 2>/dev/null || true
  else printf '%s\t%s\n' "$when" "$name" >> "$refs_record.new"; fi
done < "$refs_record"
mv -- "$refs_record.new" "$refs_record"

# The worktrees of earlier runs (work package 590), under this lock, through lead-worktrees.sh (lead-cleanup.sh's own
# judgement), in reporting mode: a run recorded as running can only be an interrupted one now (recorded so, a line of
# the record, nothing removed); then the recorded worktrees of the gate (integrated, interrupted, failed, or whose
# release failed) are assessed and counted, never removed here: `make lead-cleanup` shows them and
# `make lead-cleanup-apply` removes them. Whatever happens here never stops the integration.
release_earlier() {
  local p i n=0 kept=0
  lw_init "$repo" "$integrate_root" || { echo "lead-integrate: NOTE no branch main: earlier worktrees not examined"; return 0; }
  lw_load_records
  for p in "${lw_r_paths[@]}"; do
    [[ ${lw_r_state[$p]} == running ]] || continue
    lw_record "$p" interrupted || true
    echo "lead-integrate: NOTE the run of $(clean <<<"$p") was interrupted: recorded"
  done
  lw_load_records
  lw_list_worktrees
  local -a mine=() idx=()
  for ((i = 0; i < ${#lw_w_path[@]}; i++)); do
    p=${lw_w_path[i]}
    [[ ${lw_r_purpose[$p]:-} == candidate ]] || continue
    case ${lw_r_state[$p]} in integrated|interrupted|failed:*|release-failed:*) mine+=("$p"); idx+=("$i") ;; esac
  done
  ((${#mine[@]})) || return 0
  lw_scan_processes "${mine[@]}"
  for i in "${idx[@]}"; do
    lw_assess "$i" || true
    if [[ $lw_class == releasable ]]; then n=$((n + 1)); else kept=$((kept + 1)); fi
  done
  echo "lead-integrate: worktrees of earlier runs: releasable $n, kept $kept (nothing removed here: make lead-cleanup shows them, make lead-cleanup-apply removes)"
  return 0
}
release_earlier || echo "lead-integrate: NOTE the earlier worktrees could not be examined"

git "${nohooks[@]}" fetch -q "$remote" main
base=$(git rev-parse "refs/remotes/$remote/main")
git merge-base --is-ancestor main "$base" || die "local main has commits that $remote/main does not; reconcile first"
source_sha=$(git rev-parse --verify --quiet "$ref^{commit}") || die "unknown ref '$ref'"
git merge-base --is-ancestor "$source_sha" "$base" && die "$ref is already in $remote/main"

# The run's private files beside the stamps (the lead's own, under the lock), so that the next run finds what an
# interrupted one left: .private.XXXXXX directories of the lead's, never links.
for leftover in "$stamps"/.private.*; do
  [[ $leftover =~ /\.private\.[A-Za-z0-9]{6}$ && -d $leftover && ! -L $leftover && -O $leftover ]] || continue
  rm -rf -- "$leftover" || die "could not remove the leftover $leftover"
  echo "lead-integrate: removed the leftover $leftover"
done
private=$(mktemp -d "$stamps/.private.XXXXXX")
copies=() current_unit="" current_run="" sampler="" remote_pending=()
printf 'queue\t%s\n' "$(awk -v us="$queue_us" 'BEGIN { printf "%.1f", us / 1e6 }')" > "$private/lead.tsv"
if [[ $gate_host != local ]]; then
  # The pinned host key as this run reads it: a copy in the private directory (0700), checked and hashed there. ssh
  # reads the file again at every session; the copy is what it reads, so the stamp's sha256 is the key it trusted.
  install -m 0400 -T -- "$r_known" "$private/known_hosts"
  [[ -s $private/known_hosts ]] || die "$r_known (host $gate_host's pinned host key) is empty"
  r_known_sha=$(sha256sum < "$private/known_hosts" | cut -c1-64)
  # No configuration file (-F /dev/null: no SendEnv, no ProxyCommand, no Match), no agent and no forwarding of any
  # kind, the host key only from the pinned copy (checked under the host's name), a key only from the identity file.
  ssh_argv=(ssh -F /dev/null -T -x -a -k -p "$r_port" -i "$r_identity"
    -o BatchMode=yes -o IdentitiesOnly=yes -o IdentityAgent=none -o StrictHostKeyChecking=yes
    -o "UserKnownHostsFile=$private/known_hosts" -o GlobalKnownHostsFile=/dev/null -o "HostKeyAlias=$gate_host" -o CheckHostIP=no
    -o UpdateHostKeys=no -o VerifyHostKeyDNS=no -o ForwardAgent=no -o ForwardX11=no -o ClearAllForwardings=yes
    -o PermitLocalCommand=no -o ControlMaster=no -o ControlPath=none -o ConnectTimeout=15 -o ServerAliveInterval=15
    -o ServerAliveCountMax=4 -o LogLevel=ERROR -- "$r_ssh")
fi
# The run's report (TASK-112): every unit's lead-measured time and exit code in units.tsv, written into
# $stamps/<sha>.report.json and .md by main's merge-gate-report.py when the integration ends, whatever the result.
us_now() { local t=${EPOCHREALTIME//[.,]/}; echo $((10#$t)); }
integrate_start=$(us_now) outcome=fail
: > "$private/units.tsv"
report() {  # report <exit status>: never changes it (the caller ignores this function's status)
  [[ -s $private/units.tsv && -f $private/report/merge-gate-report.py && -n ${sha:-} ]] || return 0
  local push=() status
  [[ ${LEAD_INTEGRATE_REPORT_PUSH:-1} == 1 ]] || push=(--no-push)
  # Bounded as a whole (the push included): an unreachable metrics endpoint never holds the integration's end.
  timeout -k 5 "$report_timeout" "$gate_python" -I -B "$private/report/merge-gate-report.py" --units "$private/units.tsv" \
    --stamps "$stamps" --sha "$sha" --tree "${tree:-}" --base "$base" --result "$outcome" --exit "$1" \
    --started "$integrate_start" --finished "$(us_now)" --log "${log:-}" "${push[@]}" 2>&1 </dev/null \
    | clean | sed 's/^/lead-integrate: /' >&2
  status=${PIPESTATUS[0]}
  [[ $status != 124 && $status != 137 ]] \
    || echo "lead-integrate: NOTE the run report did not finish within ${report_timeout}s and was stopped (the result stands)" >&2
  return 0
}
cleanup() {
  local rc=$? d
  # The cgroup sampler of a unit (run_unit) ends with the run: nothing of it outlives an interrupted integration.
  if [[ -n $sampler ]]; then kill "$sampler" 2>/dev/null || true; wait "$sampler" 2>/dev/null || true; fi
  # The unit first: an interrupted run's gate must not keep running while the report (and its push) is written.
  if [[ -n $current_unit ]]; then sudo -n systemctl stop -- "$current_unit" 2>/dev/null || true; fi
  # A remote unit: stopped and its directories removed on the guest, bounded; what fails here the next run's prepare
  # does (it stops a recorded unit and removes what an earlier run left).
  if [[ ${#remote_pending[@]} -gt 0 ]]; then
    remote_session 60 /dev/null "$private/abort.err" abort "root=$r_root" "${remote_pending[@]}" </dev/null 2>/dev/null \
      || echo "lead-integrate: NOTE could not clean up on $gate_host now ($(head -n 1 "$private/abort.err" 2>/dev/null | clean)): its next run does (and RuntimeMaxSec= bounds the unit)" >&2
  fi
  # The run's worktree, kept on any end but success: its outcome recorded (work package 590), with the commit it holds
  if [[ -n ${wt_recorded:-} && $outcome != pass ]]; then
    local wt_head wt_state
    wt_head=$(git -C "$wt" rev-parse -q --verify 'HEAD^{commit}' 2>/dev/null) || wt_head=-
    if ((rc == 130)); then wt_state=interrupted; else wt_state="failed: ${die_reason:-exit $rc}"; fi
    lw_record "$wt" "$wt_state" - - - "$wt_head" >&2 || true
  fi
  report "$rc" || true
  if [[ -n $current_run ]]; then sudo -n rm -rf --one-file-system -- "$current_run" 2>/dev/null || true; fi
  for d in "${copies[@]}"; do [[ $d == "$gate_root"/code.* ]] && { chmod -R u+w -- "$d"; rm -rf -- "$d"; }; done
  rm -rf -- "$private"
}
trap cleanup EXIT
trap 'exit 130' INT TERM

has_gate() { local f; for f in "${gate_files[@]}"; do git cat-file -e "$1:$f" 2>/dev/null || return 1; done; }
# Does the candidate's steps unit run other code than main's (TASK-118, correction 1)? The two steps units get the same
# inputs except the executor: the same candidate commit (the steps run in its checkout), the same plan (main's
# parser, lead-side, on the candidate's workflows against main's: copy_gate's --emit has no input from the copied
# commit), main's harness, main's .gitleaksignore with the accepted exceptions, the same network (main's parser) and
# the same properties (run_unit: only the unit's and the run directory's names carry the label). What copy_gate takes
# from the commit it copies is gate_files, and nothing else: the executor. Identical entries (mode and blob) in base
# and candidate: the candidate's unit would repeat main's. Anything unreadable counts as different: the unit runs.
executor_differs() {  # executor_differs <base> <candidate>
  local f a b
  for f in "${gate_files[@]}"; do
    a=$(git ls-tree --full-tree "$1" -- "$f" 2>/dev/null) || return 0
    b=$(git ls-tree --full-tree "$2" -- "$f" 2>/dev/null) || return 0
    [[ -n $a && $a == "$b" ]] || return 0
  done
  return 1
}
bootstrap=0
has_gate "$base" || bootstrap=1

# Files of a commit as their blobs say, for every read that decides something: ls-tree and cat-file blob, which apply
# no attribute (git archive takes export-ignore, export-subst, ident, eol and working-tree-encoding from the commit's
# own .gitattributes, so a candidate could hide a workflow from the check or show main's parser other text than the
# blob Forgejo runs). Regular files only: a link or a submodule is printed and refused by the caller.
blobs_to() {  # blobs_to <rev> <dir> <path>...
  local rev=$1 dir=$2 entry meta path mode oid
  shift 2
  while IFS= read -r -d '' entry; do
    meta=${entry%%$'\t'*} path=${entry#*$'\t'}
    mode=${meta%% *} oid=${meta##* }
    if [[ $mode != 100644 && $mode != 100755 ]] || [[ /$path/ == *//* || /$path/ == */./* || /$path/ == */../* ]]; then
      printf '%s (mode %s)\n' "$path" "$mode" | clean >&2
      return 1
    fi
    mkdir -p -- "$dir/$(dirname -- "$path")"
    git cat-file blob "$oid" > "$dir/$path" || return 1
    if [[ $mode == 100755 ]]; then chmod +x -- "$dir/$path"; fi
  done < <(git ls-tree -r -z --full-tree "$rev" -- "$@")
}

# One file of a commit, the same way: regular_blob <rev> <path> prints the blob of a 100644 or 100755 entry and returns
# 0, returns 1 when the path is absent, and refuses anything else (a link would yield its target string, a submodule
# or a tree nothing usable). The refusal exits the run only when called outside a command substitution: callers that
# capture the output check the entry first (check_regular).
regular_blob() {
  local entry oid
  entry=$(git ls-tree "$1" -- "$2")
  [[ -n $entry ]] || return 1
  [[ $entry =~ ^100(644|755)\ blob\ ([0-9a-f]{40,64})$'\t' ]] \
    || die "refused: $(clean <<<"$2") in $( [[ $1 == "$base" ]] && echo "$remote/main" || echo "the candidate" ) is not a regular file (mode ${entry%% *}); main unchanged, nothing pushed"
  oid=${BASH_REMATCH[2]}
  git cat-file blob "$oid"
}
check_regular() { regular_blob "$1" "$2" > /dev/null || true; }  # check_regular <rev> <path>: refuses as above

# main's trusted files: from the commit's blobs, never from a working tree.
mkdir -p "$private/base" "$private/cand"
for path in "${trusted_paths[@]}"; do
  git cat-file -e "$base:$path" 2>/dev/null || die "$remote/main lacks $path"
done
blobs_to "$base" "$private/base" "${trusted_paths[@]}" \
  || die "$remote/main's trusted files contain a symbolic link or a submodule (above)"
# The trusted harness must import under the gate's interpreter (the role's python3 with PyYAML).
"$gate_python" -I -B - "$private/base/tools/agent-harness" <<'PY' || die "main's harness does not import under $gate_python"
import importlib, pkgutil, sys
sys.path.insert(0, sys.argv[1])
import harness
for module in pkgutil.walk_packages(harness.__path__, "harness."):
    importlib.import_module(module.name)
PY

wt=$integrate_root/$(printf '%s' "$ref" | tr -c 'A-Za-z0-9._-' '-')-$(date +%Y%m%d%H%M%S)
# Hooks: every git call that checks out or merges (this one's post-checkout, the merge, the amend, the fast-forward's
# post-merge) runs with core.hooksPath=/dev/null; only the final push runs the installed pre-push hook, which requires
# the stamp.
# Added without a checkout: git sees the worktree's own configuration only once it exists, and its first checkout
# (main's files) already runs with it; checked out after the hooks check and the drivers' override for it.
git "${nohooks[@]}" worktree add -q --no-checkout --detach "$wt" "$base"
# Recorded at once (under the lock): running until the run ends, then integrated, failed: <step> or interrupted (the
# exit trap), or found running by the next run's start, which records it interrupted.
lw_record "$wt" running candidate "$ref" "$base" - "$(lw_wp_of "$ref" "$message")" "$$" && wt_recorded=1 \
  || echo "lead-integrate: NOTE the worktree $wt is not recorded"
refuse_hooks_path -C "$wt"
neutralize -C "$wt"
git -C "$wt" "${nohooks[@]}" reset -q --hard "$base"
echo "lead-integrate: worktree $wt from $remote/main $(git rev-parse --short "$base")"
if ! git -C "$wt" "${nohooks[@]}" merge -q --no-ff --no-edit -m "${message:-merge: $ref}" "$source_sha"; then
  git -C "$wt" status --short >&2 || true
  die "merge conflict: resolve it in $wt (left in place); nothing was committed to main or pushed"
fi
merge=$(git -C "$wt" rev-parse HEAD)

# Attributes that select a program (filter, diff, merge), rewrite content on export or checkout (ident, export-subst)
# or hide a file from an export (export-ignore), and .lfsconfig, which points git-lfs at a server of its own: the
# repository uses none of them, so a merge result that adds one is refused outright, --accept-gate-change or not (a
# line already at the same path on main, exactly, stays). Read from the tree, every depth; a .gitattributes that is not
# a regular file is refused too. Matched on the raw line, never split into tokens (git reads attributes right after a
# quoted pattern's closing quote, "*"filter=lfs, which a shell split keeps as one word), under LC_ALL=C: a comment is
# git's (# after spaces, tabs, CRs only; a vertical tab or a Unicode space before it makes it a pattern); the plain
# unsets (-name or !name, no value) select nothing and are dropped first; anything else that names one of these
# attributes after the start, a blank, a quote or [attr] is refused, a pattern that only looks like one included (fail
# closed). Every other change of a .gitattributes is a gate change (below).
attr_drivers() {  # attr_drivers: the lines of stdin that set, or might set, one of those attributes
  LC_ALL=C awk '/^[ \t\r]*#/ { next }
    { rest = $0
      while (match(rest, /(^|[ \t\r"]|\[attr\])[-!](filter|diff|merge|ident|export-subst|export-ignore)([ \t\r]|$)/))
        rest = substr(rest, 1, RSTART - 1) " " substr(rest, RSTART + RLENGTH)
      if (rest ~ /(^|[ \t\r"]|\[attr\])[-!]?(filter|diff|merge|ident|export-subst|export-ignore)(=|[ \t\r]|$)/) print }'
}
attr_refusals=()
while IFS= read -r -d '' entry; do
  path=${entry#*$'\t'} meta=${entry%%$'\t'*}
  case /$path in
    */.lfsconfig) attr_refusals+=("$path: a .lfsconfig (git-lfs's own server and settings)") ;;
    */.gitattributes)
      if [[ $meta != "100644 blob "* ]]; then attr_refusals+=("$path: not a regular file (${meta%% *})"); continue; fi
      while IFS= read -r line || [[ -n $line ]]; do
        git cat-file blob "$base:$path" 2>/dev/null | grep -qxF -- "$line" && continue
        attr_refusals+=("$path: $line")
      done < <(git cat-file blob "$merge:$path" | attr_drivers) ;;
  esac
done < <(git ls-tree -r -z --full-tree "$merge")
if [[ ${#attr_refusals[@]} -gt 0 ]]; then
  printf '%s\n' "${attr_refusals[@]}" | clean | cut -c1-300 | sed 's/^/  /' >&2
  die "refused: the candidate adds .lfsconfig or attributes that select a filter, diff or merge driver or rewrite or hide content (ident, export-subst, export-ignore) (above); --accept-gate-change does not waive this; main unchanged, nothing pushed"
fi

if [[ $bootstrap == 1 ]]; then
  # The only parser is the candidate's: nothing of it is read or run before the lead has reviewed and accepted it.
  [[ $accept_gate == 1 ]] || die "refused: $remote/main has no merge gate yet (bootstrap): the candidate's gate would judge itself; review it and re-run with --accept-gate-change"
  echo "lead-integrate: WARNING: $remote/main has no merge gate yet (bootstrap): the candidate's parser and gate are used"
  parser_rev=$merge
else
  parser_rev=$base
fi
regular_blob "$parser_rev" scripts/merge-gate-steps.py > "$private/merge-gate-steps.py" \
  || die "no merge-gate-steps.py in $parser_rev"
steps() { "$gate_python" -I -B "$private/merge-gate-steps.py" "$@"; }
# The report and the metric push run as the lead, from the same commit as the parser: main's copies, or in bootstrap
# mode (main has no gate yet) the candidate's, which the lead reviewed and accepted with --accept-gate-change.
mkdir -p -- "$private/report"
for f in scripts/merge-gate-report.py scripts/job_metrics.py; do
  regular_blob "$parser_rev" "$f" > "$private/report/$(basename "$f")" || rm -f -- "$private/report/$(basename "$f")"
done
[[ -f $private/report/merge-gate-report.py ]] \
  || echo "lead-integrate: NOTE no scripts/merge-gate-report.py in $parser_rev: this run writes no report"
# The guest's helper (TASK-118, work package 312): main's copy, as the parser; a candidate's copy never runs there.
if [[ $gate_host != local ]]; then
  remote_helper=$(regular_blob "$parser_rev" scripts/merge-gate-remote.sh) \
    || die "no scripts/merge-gate-remote.sh in $parser_rev: --gate-host $gate_host needs main's helper (--gate-host local runs here)"
  remote_helper_sha=$(regular_blob "$parser_rev" scripts/merge-gate-remote.sh | sha256sum | cut -c1-64)
fi

# Workflows: Forgejo reads every *.yml below .forgejo/workflows (recursively), or .gitea/ or .github/workflows. Only
# top-level regular files of .forgejo/workflows may exist; checked on the commit's tree, not on extracted files.
git ls-tree -r -z --full-tree "$merge" > "$private/tree"
steps --check-workflow-tree "$private/tree" 2> >(clean >&2) \
  || die "the candidate has workflow files Forgejo may read that the gate cannot check (above); main unchanged, nothing pushed"

# The candidate's workflows and harness.yaml, as data for main's parser.
blobs_to "$merge" "$private/cand" .forgejo/workflows || die "the candidate's workflows contain a symbolic link (above)"
[[ -d $private/cand/.forgejo/workflows ]] || die "the candidate has no .forgejo/workflows"
regular_blob "$merge" harness.yaml > "$private/candidate-harness.yaml" || rm -f -- "$private/candidate-harness.yaml"

# Does the candidate touch the gate?
install_hooks_target() { { regular_blob "$1" Makefile || true; } | sed -n '/^install-hooks:/,/^$/p'; }
check_regular "$base" Makefile
check_regular "$merge" Makefile
changed=$(git -C "$wt" diff --no-renames --no-color --name-only "$base" HEAD -- "${gate_paths[@]}" | clean | tr '\n' ' ')
changed=${changed% }
[[ $(install_hooks_target "$base") == "$(install_hooks_target "$merge")" ]] \
  || changed+=${changed:+ }"Makefile(install-hooks)"
harness_keys=$(steps --harness-config-diff "$private/base/harness.yaml" "$private/candidate-harness.yaml" | clean | tr '\n' ' ') \
  || die "cannot read the candidate's harness.yaml"
harness_keys=${harness_keys% }
if [[ -n $harness_keys ]]; then
  echo "lead-integrate: !!! the candidate's harness.yaml changes where the harness reads and writes: $harness_keys"
  changed+=${changed:+ }"harness.yaml($harness_keys)"
fi
workflow_changes=$(steps --workflow-changes "$private/base" "$private/cand" 2> >(clean >&2) | clean | tr '\n' ' ') \
  || die "cannot compare the candidate's workflows with $remote/main's"
workflow_changes=${workflow_changes% }
if [[ -n $workflow_changes ]]; then
  echo "lead-integrate: !!! the candidate adds workflows or changes their triggers, runners, env or job conditions: $workflow_changes"
  changed+=${changed:+ }$workflow_changes
fi
# .gitleaksignore is what CI's own scan reads: on main and in the candidate it is a regular, non-executable file or
# absent, never a link (whose target string git shows as its text), an executable or a directory. Checked in every run.
ignore_re=$'^100644 blob [0-9a-f]{40,64}\t\\.gitleaksignore$'
for rev in "$base" "$merge"; do
  entry=$(git ls-tree "$rev" -- .gitleaksignore)
  [[ -z $entry || $entry =~ $ignore_re ]] \
    || die "refused: .gitleaksignore in $( [[ $rev == "$base" ]] && echo "$remote/main" || echo "the candidate" ) is not a regular file (mode 100644): $(clean <<<"$entry"); main unchanged, nothing pushed"
done
# Accepted secret-scan exceptions: the candidate's .gitleaksignore must be main's with exactly the accepted lines
# added, besides comment lines (no line removed or changed, no mode or type change), each naming a commit of the
# candidate. The trusted copy for the run is main's text plus the accepted lines, without the candidate's comments. Then that change
# of .gitleaksignore is the exception, reviewed by fingerprint, and not a gate change; any other change of it still is.
if [[ ${#scan_exceptions[@]} -gt 0 ]]; then
  ignore_diff() { git "${nohooks[@]}" -c diff.external= -c core.attributesFile=/dev/null diff --no-ext-diff --no-textconv \
                    --no-renames --no-color --src-prefix=a/ --dst-prefix=b/ "$@" "$base" "$merge" -- .gitleaksignore; }
  raw=$(ignore_diff --raw)
  [[ $raw =~ ^:(100644|000000)\ 100644\ [0-9a-f]+\ [0-9a-f]+\ [AM]$'\t'\.gitleaksignore$ ]] \
    || die "refused: --accept-scan-exception needs the candidate to change .gitleaksignore as a regular file, content only ($(clean <<<"${raw:-no change}")); main unchanged, nothing pushed"
  [[ $(ignore_diff --numstat -a) =~ ^[0-9]+$'\t'0$'\t' ]] \
    || die "refused: --accept-scan-exception: the candidate removes or changes lines of main's .gitleaksignore; main unchanged, nothing pushed"
  [[ $(git cat-file blob "$merge:.gitleaksignore" | LC_ALL=C tr -d '\000' | wc -c) == $(git cat-file -s "$merge:.gitleaksignore") ]] \
    || die "refused: --accept-scan-exception: the candidate's .gitleaksignore holds a NUL byte; main unchanged, nothing pushed"
  git cat-file blob "$base:.gitleaksignore" > "$private/ignore.main" 2>/dev/null || : > "$private/ignore.main"
  # The added lines, from the hunks only (a line of the file may itself start with "+++").
  ignore_diff -a -U0 | LC_ALL=C awk '/^@@/ { hunk = 1; next } hunk && /^\+/ { print substr($0, 2) }' > "$private/ignore.added"
  added_ok=1
  declare -A accepted_seen=()
  while IFS= read -r line; do
    if [[ -z $line ]]; then continue; fi
    # A comment (gitleaks skips a line that starts with # after trimming; a fingerprint starts with 40 hex digits): at
    # column 1 only, at most 400 bytes, no control character. A carriage return anywhere refuses the line.
    if [[ $line == *$'\r'* ]]; then
      echo "lead-integrate: the candidate's .gitleaksignore adds a line with a carriage return: $(clean <<<"$line" | cut -c1-200)" >&2
      added_ok=0; continue
    fi
    if [[ $line == '#'* ]]; then
      if (( $(printf '%s' "$line" | LC_ALL=C wc -c) > 400 )) || LC_ALL=C grep -q '[[:cntrl:]]' <<<"$line"; then
        echo "lead-integrate: the candidate's .gitleaksignore adds a comment longer than 400 bytes or with a control character: $(clean <<<"$line" | cut -c1-200)" >&2
        added_ok=0
      fi
      continue
    fi
    is_accepted=0
    for fp in "${scan_exceptions[@]}"; do [[ $line == "$fp" ]] && { is_accepted=1; accepted_seen[$fp]=1; }; done
    if [[ $is_accepted == 0 ]]; then
      echo "lead-integrate: the candidate's .gitleaksignore adds a line that is not an accepted fingerprint: $(clean <<<"$line" | cut -c1-200)" >&2
      added_ok=0
    elif grep -qxF -- "$line" "$private/ignore.main"; then
      echo "lead-integrate: already on main: $(clean <<<"$line")" >&2
      added_ok=0
    fi
  done < "$private/ignore.added"
  for fp in "${scan_exceptions[@]}"; do
    [[ -n ${accepted_seen[$fp]:-} ]] || { echo "lead-integrate: the candidate's .gitleaksignore does not add: $(clean <<<"$fp")" >&2; added_ok=0; }
  done
  [[ $added_ok == 1 ]] \
    || die "refused: --accept-scan-exception needs the candidate's own .gitleaksignore to be main's plus exactly the accepted lines (above); main unchanged, nothing pushed"
  for fp in "${scan_exceptions[@]}"; do
    git merge-base --is-ancestor "${fp%%:*}" "$merge" 2>/dev/null && ! git merge-base --is-ancestor "${fp%%:*}" "$base" \
      || die "--accept-scan-exception: ${fp%%:*} is not a commit of the candidate; main unchanged, nothing pushed"
    echo "lead-integrate: !!! secret-scan exception accepted for this run and recorded in the stamp: $(clean <<<"$fp")"
  done
  changed=$(tr ' ' '\n' <<<"$changed" | grep -vx '\.gitleaksignore' | tr '\n' ' ' || true)
  changed=${changed% }
fi
# Files whose added lines contain a word: every file read as text (--text: an attribute such as -diff or binary would
# otherwise print "Binary files differ"), and a "+++ " line counts as a file header only before the file's first hunk
# (an added line "++ x" shows as "+++ x" inside one).
added_in() {  # added_in <word>
  git -C "$wt" "${nohooks[@]}" -c diff.external= diff --no-ext-diff --no-textconv --text --no-color --no-renames \
      --src-prefix=a/ --dst-prefix=b/ -U0 "$base" HEAD \
    | LC_ALL=C awk -v word="$1" '/^diff --git / { header = 1; next }
                                 header && /^\+\+\+ / { file = substr($0, 5); sub(/^b\//, "", file); next }
                                 /^@@/ { header = 0; next }
                                 !header && /^\+/ && index($0, word) && !seen[file]++ { print file }' | clean | tr '\n' ' '
}
# An inline `gitleaks:allow` the candidate adds silences CI's secret scan for that line from then on.
gitleaks_allow=$(added_in gitleaks:allow)
gitleaks_allow=${gitleaks_allow% }
if [[ -n $gitleaks_allow ]]; then
  echo "lead-integrate: !!! the candidate adds gitleaks:allow in: $gitleaks_allow"
  changed+=${changed:+ }"gitleaks:allow($gitleaks_allow)"
fi
# MERGE_GATE_NO_LOOPBACK makes test cases skip themselves: a candidate that names it anywhere new could make CI skip
# them after the merge (a job-level env:, say). Only the gate sets it.
no_loopback=$(added_in MERGE_GATE_NO_LOOPBACK)
no_loopback=${no_loopback% }
if [[ -n $no_loopback ]]; then
  echo "lead-integrate: !!! the candidate adds MERGE_GATE_NO_LOOPBACK in: $no_loopback"
  changed+=${changed:+ }"MERGE_GATE_NO_LOOPBACK($no_loopback)"
fi
# Every change of a .gitattributes (added, changed, removed, any depth) is a gate change: attributes change what git
# does with the files on every later checkout and diff. Its changed lines are shown, cleaned.
# The names from an unfiltered list, kept here (a pathspec's magic is not parsed under GIT_LITERAL_PATHSPECS, refused
# above anyway); each then shown through a literal pathspec.
attributes=() attribute_specs=()
while IFS= read -r -d '' path; do
  [[ $path == .gitattributes || $path == */.gitattributes ]] || continue
  attributes+=("$path") attribute_specs+=(":(literal)$path")
done < <(git -C "$wt" diff --no-renames --no-color --name-only -z "$base" HEAD)
if [[ ${#attributes[@]} -gt 0 ]]; then
  echo "lead-integrate: !!! the candidate changes .gitattributes:"
  git -C "$wt" "${nohooks[@]}" -c diff.external= diff --no-ext-diff --no-textconv --text --no-renames --no-color \
      --src-prefix=a/ --dst-prefix=b/ -U0 "$base" HEAD -- "${attribute_specs[@]}" \
    | LC_ALL=C awk '/^diff --git / { header = 1; next } /^@@/ { header = 0; next } !header && /^[-+]/' \
    | clean | cut -c1-300 | sed 's/^/  /'
  changed+=${changed:+ }".gitattributes($(printf '%s ' "${attributes[@]}" | clean | sed 's/ $//'))"
fi
if [[ -n $changed ]]; then
  echo "lead-integrate: THE GATE ITSELF CHANGED in this candidate: $changed"
  [[ $accept_gate == 1 ]] || die "refused: the candidate touches the gate; review it and re-run with --accept-gate-change (main's gate and then the candidate's must pass)"
  echo "lead-integrate: --accept-gate-change: main's gate runs first, then the candidate's; both must pass"
fi

# The plan: main's parser on the candidate's workflows, compared with main's. Shown and stamped as it says.
plan_args=(--root "$private/cand" --base-root "$private/base")
[[ $accept_removed == 1 ]] && plan_args+=(--accept-removed)
plan_rc=0
steps "${plan_args[@]}" --list > "$private/plan.out" 2>&1 || plan_rc=$?
clean < "$private/plan.out" | sed 's/^/  /'
[[ $plan_rc == 0 ]] || die "main's parser refuses the candidate's workflows (above); main unchanged, nothing pushed"
plan_notes=$(grep -aE '^merge-gate-steps: !!! (CHANGED|MOVED|REMOVED|ADDED) RUN STEP' "$private/plan.out" \
               | clean | sed 's/^merge-gate-steps: !!! //' || true)

# The units' network, from the same trusted parser. The checks unit takes the inaccessible paths from --gate-network;
# the steps unit takes everything from --unit-network (in copy_gate): the denied ranges with this host's global IPv6
# addresses and the site's public IPv4, the allowed homelab hosts resolved now, and its own resolv.conf and hosts.
declare -gA net=()
while read -r key value; do
  [[ $key =~ ^(deny|resolvers|hosts|families|inaccessible)$ && $value =~ ^[A-Za-z0-9.:/_\ -]+$ ]] \
    || die "unexpected network configuration line from the parser: $(clean <<<"$key $value")"
  net[$key]=$value
done < <(steps --gate-network)
for key in deny resolvers families inaccessible; do [[ -n ${net[$key]:-} ]] || die "the parser's network configuration lacks $key"; done
# Stated with every steps unit and in the stamp (GATE_NETWORK hosts in merge-gate-steps.py; the guide's follow-up).
edge_limit="every name and port on the edge pair's shared address is reachable from the steps unit (IPAddressAllow= is per address)"

# One word for a POSIX shell (the guest's login shell reads the SSH session's command line): single-quoted, each
# quote as '\''.
sq() { printf "'%s'" "${1//\'/\'\\\'\'}"; }
# Every file of a code copy, relative to it, sorted bytewise, with its sha256 ("<sha256>  <path>"): its sha256 is the
# code copy's, and the lines below plan/ the plan's (TASK-118, work package 312).
manifest_of() { (cd "$1" && find . -type f -printf '%P\0' | LC_ALL=C sort -z | xargs -0 -r sha256sum --); }
copy_gate() {  # copy_gate <commit>: gate_dir= a lead-owned, read-only (2550/0440) directory with that commit's gate, main's harness,
               # main's .gitleaksignore and the plan for $sha
  local f name
  gate_dir=$(mktemp -d "$gate_root/code.XXXXXX")
  copies+=("$gate_dir")
  # Staged in a directory of their own: "$private/merge-gate-steps.py" is the parser steps() runs on the lead's side
  # (main's outside bootstrap) and is never overwritten by the commit copied here, the candidate's included.
  rm -rf -- "$private/gate-copy"
  mkdir -m 0700 -- "$private/gate-copy"
  for f in "${gate_files[@]}"; do
    name=$(basename "$f")
    regular_blob "$1" "$f" > "$private/gate-copy/$name" || die "no $f in $1"
    install -m 0640 -T "$private/gate-copy/$name" "$gate_dir/$name"
  done
  cp -R --no-dereference --no-preserve=all -- "$private/base/tools/agent-harness" "$gate_dir/agent-harness"
  git cat-file blob "$base:.gitleaksignore" > "$private/gitleaksignore" 2>/dev/null || rm -f -- "$private/gitleaksignore"
  # The accepted exceptions, for this run only: appended to the trusted copy of main's list (checked above).
  if [[ ${#scan_exceptions[@]} -gt 0 ]]; then
    [[ ! -s $private/gitleaksignore || -z $(tail -c1 "$private/gitleaksignore") ]] || echo >> "$private/gitleaksignore"
    printf '%s\n' "${scan_exceptions[@]}" >> "$private/gitleaksignore"
  fi
  if [[ -f $private/gitleaksignore ]]; then
    install -m 0640 -T "$private/gitleaksignore" "$gate_dir/gitleaksignore"
  fi
  steps "${plan_args[@]}" --emit "$gate_dir/plan" > /dev/null 2> >(clean | tail -n 3 >&2) \
    || die "the parser of $1 cannot write the plan (its last lines are above)"
  steps --unit-network "$gate_dir/net" > "$private/unit-network" 2> >(clean >&2) \
    || die "main's parser cannot write the steps unit's network (resolv.conf, hosts, properties)"
  printf '%s\n' "$sha" > "$gate_dir/plan/sha"
  # Read-only to everyone, the lead included: nothing writes the plan or the code once it is checked.
  find "$gate_dir" -type f -exec chmod 0440 {} +
  find "$gate_dir" -depth -type d -exec chmod 2550 {} +
}
check_gate_dir() {  # every entry the lead's, group gate, directories 2550, files 0440, nothing else
  local odd
  expect_stat "$1" "$lead_user" "$gate_group" 2550 directory
  expect_stat "$1/merge-gate.sh" "$lead_user" "$gate_group" 440 'regular file'
  expect_stat "$1/merge-gate-steps.py" "$lead_user" "$gate_group" 440 'regular file'
  expect_stat "$1/plan/plan.tsv" "$lead_user" "$gate_group" 440 'regular file'
  odd=$(find "$1" \( ! -user "$lead_user" -o ! -group "$gate_group" -o \( -type d ! -perm 2550 \) \
              -o \( -type f ! -perm 440 \) -o \( ! -type d ! -type f \) \) -print -quit)
  [[ -z $odd ]] || die "$odd in the gate's code copy is not $lead_user:$gate_group 2550/0440 (refusing to run the gate)"
}
# A steps unit on the guest (TASK-118, work package 312). Every SSH session runs main's merge-gate-remote.sh as its
# command line (`bash -c <its text>`) in an empty environment (env -i: only PATH, the host's session_path, and
# LC_ALL=C; no BASH_ENV, nothing the login session set), and the unit's session `sudo -n systemd-run ...` the same
# way. What the account's login itself runs first (its shell's startup files, ~/.ssh/rc, sshd's ForceCommand) is the
# guest's configuration: the role gives the account /bin/sh and none of them (docs/guides/engineering-orchestration.md).
remote_env() { printf '%s' "exec /usr/bin/env -i $(sq "PATH=$r_session_path") LC_ALL=C"; }
remote_session() {  # remote_session <seconds> <out> <err> <action> key=value...: the helper's session, ssh's status
  local limit=$1 out=$2 err=$3 cmd w
  shift 3
  cmd="$(remote_env) bash --noprofile --norc -c $(sq "$remote_helper") merge-gate-remote"
  for w; do cmd+=" $(sq "$w")"; done
  timeout -k 10 "$limit" "${ssh_argv[@]}" "$cmd" > "$out" 2> "$err"
}
remote_failure() {  # remote_failure <status> <err file> <what>: stops the run with the message for that status
  local rc=$1 err=$2 what=$3
  [[ ! -s $err ]] || head -n 20 "$err" | clean | sed 's/^/  /' >&2
  case $rc in
    124|137) die "$what on $gate_host did not end within its time limit (timeout, exit $rc): stopped; the guest is cleaned up now or at the next run; main unchanged, nothing pushed" ;;
    255) if LC_ALL=C grep -qE 'Host key verification failed|REMOTE HOST IDENTIFICATION HAS CHANGED|host key .*(differs|has changed)|No [A-Za-z0-9-]+ host key is known' "$err"; then
           die "$what: the host key of $gate_host does not match the one pinned in $r_known (ssh refused to connect): nothing was sent; check the guest before changing the pin; main unchanged, nothing pushed"
         fi
         die "$what: cannot reach $gate_host, or the connection was lost (ssh exit 255; its message above); main unchanged, nothing pushed (--gate-host local runs here, by the lead's choice)" ;;
    98) die "$what: the transfer to $gate_host does not match what the lead sent (above): nothing ran there; main unchanged, nothing pushed" ;;
    90) die "$what: $gate_host is not fit to run a unit (above); main unchanged, nothing pushed" ;;
    *) die "$what on $gate_host failed (exit $rc, above); main unchanged, nothing pushed" ;;
  esac
}
remote_scans() {  # remote_scans <out> <when>: the guest's searches for files of the gate account, into lead.tsv
  local seconds
  while read -r seconds; do
    printf 'scan\tfull\t%s\t%s\n' "on $gate_host $2" "$seconds" >> "$private/lead.tsv"
    echo "lead-integrate: $gate_host: searched ${r_roots//:/ } for files of $r_user (full, $2): ${seconds}s"
  done < <(LC_ALL=C sed -n 's/^merge-gate-remote: scan full \([0-9]\{1,7\}\.[0-9]\)$/\1/p' "$1")
}
remote_prepare() {  # remote_prepare <code dir> <label> <unit> <run dir>: the transfer and the guest's checks; sets
                    # r_dir, r_home, r_systemd, r_tools_check, transfer_s, code_sha, plan_sha
  local dir=$1 label=$2 unit=$3 run=$4 name stage=$private/remote-stage rc t0 line checker_sha
  name=$(basename -- "$dir")
  r_dir=$r_root/$name
  t0=$(us_now)
  # The copy as it runs there: the same files, plan.tsv's run rows pointing into the guest's copy.
  rm -rf -- "$stage"
  mkdir -m 0700 -- "$stage"
  cp -R --no-dereference --no-preserve=all -- "$dir" "$stage/code"
  chmod -R u+w -- "$stage/code"
  LC_ALL=C awk -F'\t' -v OFS='\t' -v from="$dir/plan/" -v to="$r_dir/plan/" \
    '$2 == "run" && index($4, from) == 1 { $4 = to substr($4, length(from) + 1) } { print }' \
    "$dir/plan/plan.tsv" > "$stage/code/plan/plan.tsv"
  manifest_of "$stage/code" > "$stage/manifest"
  code_sha=$(sha256sum < "$stage/manifest" | cut -c1-64)
  plan_sha=$(grep -E '^[0-9a-f]{64}  plan/' "$stage/manifest" | sha256sum | cut -c1-64)
  # The commit with its whole history (as the candidates repository here holds it), once per commit.
  [[ -s $private/bundle.$sha ]] || cgit bundle create -q "$private/bundle.$sha" "refs/heads/gate/$sha" \
    || die "could not bundle $sha for $gate_host"
  ln -- "$private/bundle.$sha" "$stage/candidate.bundle"
  # The tools check there runs main's parser (the one steps() runs here), sent beside the copy and checked by its
  # sha256: never the copy's merge-gate-steps.py, which for the candidate's unit is the candidate's.
  install -m 0400 -T -- "$private/merge-gate-steps.py" "$stage/checker.py"
  checker_sha=$(sha256sum < "$stage/checker.py" | cut -c1-64)
  remote_pending=("name=$name" "unit=$unit" "run=$run")
  echo "lead-integrate: sending the $label gate's code copy ($code_sha) and $sha to $gate_host" | tee -a "$log"
  set +e
  tar -C "$stage" -cf - manifest code candidate.bundle checker.py \
    | remote_session "$r_session_timeout" "$private/remote.out" "$private/remote.err" prepare "root=$r_root" "name=$name" \
        "manifest=$code_sha" "sha=$sha" "tree=$tree" "unit=$unit" "run=$run" "user=$r_user" "group=$r_group" \
        "tools=$r_tools" "python=$r_python" "roots=$r_roots" "checker=$checker_sha"
  rc=${PIPESTATUS[1]}
  set -e
  rm -rf -- "$stage"
  transfer_s=$(awk -v us=$(( $(us_now) - t0 )) 'BEGIN { printf "%.1f", us / 1e6 }')
  clean < "$private/remote.out" | { grep -v '^merge-gate-remote: scan full ' || true; } | sed 's/^/  /' | tee -a "$log"
  [[ $rc == 0 ]] || remote_failure "$rc" "$private/remote.err" "preparing the $label unit"
  remote_scans "$private/remote.out" "before the $label unit"
  line=$(LC_ALL=C grep -a '^merge-gate-remote: READY ' "$private/remote.out" | tail -n 1 || true)
  [[ $line =~ ^merge-gate-remote:\ READY\ code=([^\ ]+)\ tools_check=([A-Za-z0-9:()]+)\ home=([^\ ]*)\ systemd=([^\ ]+)$ \
     && ${BASH_REMATCH[1]} == "$r_dir" ]] || die "the helper on $gate_host did not report READY for $r_dir; main unchanged, nothing pushed"
  r_tools_check=${BASH_REMATCH[2]} r_home=${BASH_REMATCH[3]} r_systemd=${BASH_REMATCH[4]}
  [[ $r_tools != none ]] || [[ $r_tools_check == "unverified(none)" ]] || die "unexpected tools check from $gate_host"
  [[ $r_tools == none ]] || [[ $r_tools_check =~ ^verified:[0-9a-f]{16}$ ]] || die "$gate_host did not verify its tools"
  [[ -z $r_home || $r_home =~ ^/[A-Za-z0-9/._-]+$ ]] || die "unexpected home from $gate_host"
  echo "lead-integrate: $gate_host verified the transfer (manifest $code_sha, $sha, tree $tree) in ${transfer_s}s; tools: $r_tools_check" | tee -a "$log"
}
remote_unit_end() {  # remote_unit_end <label> <unit> <run> <systemd-run's stderr>: after the unit's SSH session
  local label=$1 unit=$2 run=$3 sys=$4 result rc
  # The manager's verdict when systemd-run printed one (the unit ended there): a kill is reported as a kill, whatever
  # the session's status (systemd-run --wait may itself exit 255 for a unit ended by a signal or a limit).
  result=$(LC_ALL=C sed -n 's/^Finished with result: \([a-z-]*\)$/\1/p' "$sys" | tail -n 1)
  # A lost session or the lead's own bound: the guest is cleaned up by cleanup() (abort), or by the next run.
  case $unit_rc in
    124|137) die "the $label steps unit on $gate_host did not end within ${r_unit_timeout}s (timeout, exit $unit_rc): stopped; main unchanged, nothing pushed; worktree kept: $wt" ;;
    255) [[ -z $result || $result == exit-code || $result == success ]] \
           || die "the $label steps unit on $gate_host was killed (systemd: result $result, exit $unit_rc); main unchanged, nothing pushed; worktree kept: $wt"
         [[ $result != exit-code ]] \
           || die "the $label merge gate on $gate_host failed (the unit exited 255; its lines above); main unchanged, nothing pushed; worktree kept: $wt"
         die "the SSH session of the $label steps unit on $gate_host ended with 255: the connection failed or was lost (its lines above); main unchanged, nothing pushed; worktree kept: $wt" ;;
  esac
  set +e
  remote_session "$r_session_timeout" "$private/remote.out" "$private/remote.err" finish "root=$r_root" \
    "name=$(basename -- "$r_dir")" "unit=$unit" "run=$run" "user=$r_user" "roots=$r_roots" </dev/null
  rc=$?
  set -e
  clean < "$private/remote.out" | { grep -v '^merge-gate-remote: scan full ' || true; } | sed 's/^/  /' >> "$log"
  [[ $rc == 0 ]] || remote_failure "$rc" "$private/remote.err" "cleaning up after the $label unit"
  remote_pending=()
  remote_scans "$private/remote.out" "after the $label unit"
  # The patch a remote unit printed is output of candidate code on a machine the lead does not watch: never applied.
  [[ $unit_rc != 3 ]] \
    || die "the $label gate on $gate_host reported stale generated docs (MAPS-STALE): a remote unit's patch is never applied; regenerate them here (re-run with --gate-host local, which applies the patch of a local unit); main unchanged, nothing pushed; worktree kept: $wt"
  [[ $unit_rc == 0 || -z $result || $result == exit-code ]] \
    || die "the $label steps unit on $gate_host was killed (systemd: result $result, exit $unit_rc); main unchanged, nothing pushed; worktree kept: $wt"
}
gate_idle() {  # gate_idle full|write-set|none <when>: nothing may run as the gate account, and it may own nothing
               # outside its runs directory (full: the stray roots; write-set: what a unit can write; none: pgrep only)
  local rc=0 roots kind=$1 when=$2 scan_start
  pgrep -u "$gate_user" >/dev/null || rc=$?
  [[ $rc == 1 ]] || die "processes of $gate_user are running (pgrep exit $rc): refusing to gate"
  [[ $kind != none ]] || return 0
  scan_start=$(us_now)
  if [[ $kind == full ]]; then read -r -a roots <<<"$stray_roots"; else read -r -a roots <<<"$write_set"; fi
  # Each root a plain absolute path (as the prune list: find takes a leading dash as an expression) and an existing
  # directory (a typo would be skipped by find with exit 1, which is also its exit status for a vanished file).
  local root
  [[ ${#roots[@]} -gt 0 ]] || die "no root to search for files of $gate_user ($kind)"
  for root in "${roots[@]}"; do
    [[ $root == / || ( $root =~ ^/[A-Za-z0-9._/-]*[A-Za-z0-9._-]$ && $root != *..* && $root != *//* && $root != */. && $root != */./* ) ]] \
      || die "a root of the search for files of $gate_user is not a plain absolute path: $(clean <<<"$root")"
    [[ -d $root && ! -L $root ]] || die "a root of the search for files of $gate_user is not an existing directory: $(clean <<<"$root")"
  done
  # A container engine's storage holds image layers whose files carry numeric owners from inside the images; one of
  # them can equal the gate account's uid without being its file. Such a directory is left out only while it is a
  # real directory of root:root that no other account can enter (700 or 710, so the gate account cannot have put
  # anything there); each one left out is named. A name is a plain absolute path: find's -path takes a pattern.
  local dir dirs=() prune=()
  [[ $kind != full ]] || read -r -a dirs <<<"$stray_prune"
  for dir in "${dirs[@]}"; do
    [[ $dir =~ ^/[A-Za-z0-9._/-]*[A-Za-z0-9._-]$ && $dir != *..* && $dir != *//* && $dir != */. && $dir != */./* ]] \
      || die "MERGE_GATE_STRAY_PRUNE: $dir is not a plain absolute path"
    [[ -d $dir && ! -L $dir && $(stat -c '%U:%G:%a' -- "$dir") =~ ^root:root:7[01]0$ ]] || continue
    prune+=(-o -path "$dir")
    echo "lead-integrate: not searched for files of $gate_user: $dir (root-only container storage)"
  done
  rc=0
  sudo -n find "${roots[@]}" -mindepth 1 -xdev \( -path "$gate_runs" "${prune[@]}" \) -prune -o -user "$gate_user" -print \
    > "$private/strays" 2> "$private/strays.err" || rc=$?
  # find's error output: a file that vanished below a root during the walk (a live host's /tmp and /run) is no
  # failure; any other line is (a root's own error, a directory it could not read, sudo's refusal).
  local line others=""
  while IFS= read -r line; do
    if [[ $line =~ ^find:\ (\'|‘)(/.+)(\'|’):\ No\ such\ file\ or\ directory$ ]]; then
      local path=${BASH_REMATCH[2]} below=0
      for root in "${roots[@]}"; do
        [[ $path == "${root%/}"/* && $path != "$root" ]] && below=1
      done
      [[ $below == 1 ]] && continue
    fi
    others+=$line$'\n'
  done < "$private/strays.err"
  if [[ -n $others || $rc -gt 1 ]]; then
    head -n 20 <<<"$others" | clean >&2
    die "cannot search for files of $gate_user (find exit $rc; its errors above)"
  fi
  local seconds
  seconds=$(awk -v us=$(( $(us_now) - scan_start )) 'BEGIN { printf "%.1f", us / 1e6 }')
  echo "lead-integrate: searched ${roots[*]} for files of $gate_user ($kind, $when): ${seconds}s"
  printf 'scan\t%s\t%s\t%s\n' "$kind" "$when" "$seconds" >> "$private/lead.tsv"
  if [[ -s $private/strays ]]; then
    head -n 20 "$private/strays" | LC_ALL=C tr -d '\000-\010\013-\037\177' | sed 's/^/  /' >&2
    die "files of $gate_user exist outside $gate_runs (above; $(wc -l < "$private/strays") in all): remove them before gating"
  fi
}
full_scans=0
# The unit's resource figures, read by the lead from the kernel (TASK-118): the unit's cgroup (the manager's
# ControlGroup property) has cpu.stat (usage_usec, throttled_usec: time its quota held it back), pids.peak and
# memory.peak, readable by any account and writable by none of the unit's processes. They exist only while the unit
# does (--collect removes it when it ends), so they are read every $sample_every s and the last reading is kept: the
# throttled time and the process peak miss at most the last interval. The CPU time and the memory peak come complete
# from the manager's summary that systemd-run prints when the unit has ended. The budget of the steps (main's parser's
# --cpu-budget on the unit's cgroup, with the lead's CPU affinity: a recomputation of what the gate inside derives; the
# report warns when the gate printed another) is computed once, from the first reading.
read_usage() {  # read_usage <cgroup> <file>: the counters now, as key=value words, into <file> (replaced whole)
  local dir=$cgroup_root$1 key value words="" line
  [[ -r $dir/cpu.stat ]] || return 1
  while read -r key value; do
    case $key in usage_usec|throttled_usec|nr_periods|nr_throttled) [[ $value =~ ^[0-9]+$ ]] && words+=" $key=$value" ;; esac
  done < "$dir/cpu.stat"
  for key in pids.peak memory.peak; do
    value=""
    read -r value < "$dir/$key" 2>/dev/null || true
    [[ $value =~ ^[0-9]+$ ]] && words+=" ${key/./_}=$value"
  done
  line=""
  read -r line < "$dir/cpu.max" 2>/dev/null || true
  [[ $line =~ ^(max|[0-9]+)\ [0-9]+$ ]] && words+=" cpu_max=${line/ /_}"
  printf '%s\n' "${words# }" > "$2.tmp" && mv -f -- "$2.tmp" "$2"
}
read_budget() {  # read_budget <cgroup> <file>: once, into <file>.budget, the bound the gate inside derives there
  local line
  [[ ! -e $2.budget ]] || return 0
  line=$(steps --cpu-budget --cgroup "$1" --cgroup-root "$cgroup_root" ${gate_jobs:+--jobs "$gate_jobs"} 2>/dev/null || true)
  [[ ! $line =~ ^cpus=[0-9]+\ jobs=[0-9]+\ test_jobs=[0-9]+\ source=[^[:space:]]+$ ]] || printf '%s\n' "$line" > "$2.budget"
}
sample_unit() {  # sample_unit <unit> <file>: in the background while the unit runs; <file>.cgroup and .budget once
  local unit=$1 file=$2 cg="" nap="" lead=$$ parent stat seen=0 state
  # Stopped (TERM: run_unit after the unit, or cleanup() when the run is interrupted) it ends its sleep too. It also
  # ends by itself when the lead's process is gone (killed without its cleanup: the sampler is no longer its child)
  # or when the unit is: its cgroup removed, or the unit no longer loaded after it was. Nothing of it outlives the run.
  trap 'kill $nap 2>/dev/null; exit 0' TERM
  printf '%s\n' "$BASHPID" > "$file.sampler"
  while :; do
    read -r stat < "/proc/$BASHPID/stat" || exit 0  # read, not $( ): no child whose pid would be read instead
    read -r _ parent _ <<<"${stat##*) }"
    [[ $parent == "$lead" ]] || exit 0
    if [[ -z $cg ]]; then
      cg=$("$systemctl_bin" show -p ControlGroup --value -- "$unit" 2>/dev/null || true)
      if [[ $cg =~ ^/[A-Za-z0-9@._:/-]+$ ]]; then printf '%s\n' "$cg" > "$file.cgroup"; else cg=""; fi
    fi
    if [[ -n $cg ]]; then
      read_usage "$cg" "$file" || exit 0
      read_budget "$cg" "$file"
    else
      state=$("$systemctl_bin" show -p LoadState --value -- "$unit" 2>/dev/null || true)
      if [[ $state == loaded ]]; then seen=1; elif [[ $seen == 1 ]]; then exit 0; fi
    fi
    sleep "$sample_every" & nap=$!
    wait "$nap" || true
  done
}
run_unit() {  # run_unit <mode> <label> <code-dir>: unit_rc, unit_out (this run's output, control characters removed)
  local mode=$1 label=$2 dir=$3 run unit old
  # Where the unit runs (TASK-118, work package 312): here, or for a steps unit on the --gate-host guest, with the
  # guest's paths and accounts (x_dir: the code copy as the unit sees it; the same directory here).
  local remote=0 x_dir=$dir u_user=$gate_user u_group=$gate_group u_root=$gate_root u_tools=$gate_tools u_path=$gate_path
  local u_python=$gate_python u_pid_props=("${pid_props[@]}") u_host=local transfer_s="" code_sha="" plan_sha=""
  local u_tools_check="" u_memory_max=$memory_max u_memory_high=$memory_high
  [[ $mode == steps && $gate_host != local ]] && remote=1
  unit_out=$private/$label.$mode.$sha.out
  unit=merge-gate-${sha:0:12}-$label-$mode-$$-$attempt
  local home_props=()
  if [[ $remote == 1 ]]; then
  check_gate_dir "$dir"
  run=$r_root/runs/run.${sha:0:12}.${mode:0:1}${label:0:1}.$(date +%H%M%S).$$
  remote_prepare "$dir" "$label" "$unit" "$run"
  x_dir=$r_dir u_user=$r_user u_group=$r_group u_root=$r_root u_tools=$r_tools u_path=$r_path u_python=$r_python
  u_host=$gate_host u_tools_check=$r_tools_check u_memory_max=$r_memory_max u_memory_high=$r_memory_high
  if [[ -n $r_home ]]; then home_props=(-p BindPaths="$run/home:$r_home")
  else echo "lead-integrate: NOTE the home of $r_user on $gate_host is not an existing plain directory: nothing is mounted over it" | tee -a "$log"; fi
  # PrivatePIDs= as here: the guest's service manager decides, read there by the helper.
  if [[ $r_systemd =~ ^[0-9]{1,6}$ ]] && (( 10#$r_systemd >= 257 )); then u_pid_props=(-p PrivatePIDs=yes)
  else
    u_pid_props=()
    local r_pid_note="the service manager on $gate_host reports version '$r_systemd': the units there run without PrivatePIDs= (systemd 257 or later)"
    [[ ${MERGE_GATE_ALLOW_NO_PRIVATE_PIDS:-0} == 1 ]] \
      || die "$r_pid_note: refusing to gate (MERGE_GATE_ALLOW_NO_PRIVATE_PIDS=1 runs without it, recorded in the stamp)"
    [[ $pid_note == *"$r_pid_note"* ]] || pid_note+=${pid_note:+; }$r_pid_note
  fi
  else
  check_gate_root
  check_gate_dir "$dir"
  # The full search once, before the first unit; before a later one pgrep only: the unit before it was followed by
  # a search of its write set, and nothing has run as the gate account since.
  if [[ $full_scans == 0 ]]; then gate_idle full "before the first unit"; full_scans=1
  else gate_idle none "before the $label $mode unit"; fi
  # No run may read an earlier one: leftovers of an interrupted run go (the lock and gate_idle say none is live).
  for old in "$gate_runs"/run.*; do
    [[ -e $old ]] && { sudo -n rm -rf --one-file-system -- "$old"; echo "lead-integrate: removed the leftover $old"; }
  done
  # A short name: the steps' TMPDIR is below it, and a Unix socket's path (a provider plugin of terraform or tofu
  # opens one in TMPDIR) is limited to 107 bytes; with the label and the mode in the name the first real run failed
  # there. The mode and the gate are one letter each (c or s: checks, steps; t, m or c: the trusted checks, main's gate, the candidate's); the unit's
  # name and the log have them in full.
  run=$gate_runs/run.${sha:0:12}.${mode:0:1}${label:0:1}.$(date +%H%M%S).$$
  sudo -n install -d -o "$gate_user" -g "$gate_group" -m 0700 -- "$run" "$run/home"
  current_run=$run
  # The runs directory is setgid: whether install keeps that bit on the new directory depends on the tool (GNU keeps
  # it, uutils clears it). Either way the directory is the gate account's alone, with the gate's own group.
  expect_stat "$run" "$gate_user" "$gate_group" '2700|700' directory
  # The run directory is the gate account's alone (0700): the lead looks inside it as root.
  local home_stat
  home_stat=$(sudo -n stat -c '%U:%G:%a:%F' -- "$run/home") || die "$run/home does not exist"
  [[ $home_stat =~ ^$gate_user:$gate_group:(2700|700):directory$ ]] \
    || die "$run/home is $home_stat, expected $gate_user:$gate_group:700:directory (refusing to run the gate)"
  local home_props=()
  if [[ $gate_home =~ ^/[A-Za-z0-9/._-]+$ && -d $gate_home && ! -L $gate_home ]]; then
    home_props=(-p BindPaths="$run/home:$gate_home")
  else
    echo "lead-integrate: NOTE the home of $gate_user ('$gate_home') is not an existing plain directory: nothing is mounted over it" | tee -a "$log"
  fi
  code_sha=$(manifest_of "$dir" | sha256sum | cut -c1-64)
  plan_sha=$(manifest_of "$dir" | grep -E '^[0-9a-f]{64}  plan/' | sha256sum | cut -c1-64)
  fi
  local inaccessible net_props path
  read -r -a inaccessible <<<"${net[inaccessible]}"
  net_props=()
  for path in "${inaccessible[@]}"; do net_props+=(-p "InaccessiblePaths=$path"); done
  if [[ $mode == checks ]]; then
    # Nothing to reach: no network namespace of the host, so no loopback listener and no abstract socket either.
    net_props+=(-p PrivateNetwork=yes -p RestrictAddressFamilies=AF_UNIX)
  else
    # Every property --unit-network wrote into the read-only code copy, checked line by line.
    net_props=()
    local prop
    while IFS= read -r prop; do
      [[ $prop =~ ^(InaccessiblePaths|IPAddressDeny|IPAddressAllow|RestrictAddressFamilies|BindReadOnlyPaths|Environment)=[A-Za-z0-9.:/_=\ -]+$ ]] \
        || die "unexpected steps-unit property from the parser: ${prop%%[^A-Za-z]*} (only the leading letters of the line; its value is not shown: the address properties hold this host's and the site's addresses; $dir/net/props)"
      # On a guest the copy's network files are at the guest's path of the copy (a no-op here).
      [[ $x_dir == "$dir" ]] || prop=${prop//"$dir/net/"/"$x_dir/net/"}
      net_props+=(-p "$prop")
    done < "$dir/net/props"
    [[ " ${net_props[*]} " == *" IPAddressDeny="* && " ${net_props[*]} " == *" BindReadOnlyPaths=$x_dir/net/hosts:/etc/hosts "* ]] \
      || die "the steps unit's network properties are incomplete ($dir/net/props)"
    echo "lead-integrate: NOTE $edge_limit" | tee -a "$log"
  fi
  # RestrictSUIDSGID= refuses every chmod with a set-id bit, directories included, and the steps make setgid
  # directories (tests/agent-worker.py builds some): the
  # steps units run without it, the checks unit (nothing of the candidate runs) keeps it. A set-id file of the gate
  # account must then never be executable by anyone outside the unit. What holds instead, each asserted here or in
  # the properties below (removing one breaks the argument):
  # - inside the unit no process gains anything from a set-id file (NoNewPrivileges=);
  # - the unit writes only to its run directory (removed after the unit; below $gate_runs, 2750, which only the lead
  #   and the gate's group can enter: the group's members are checked here), to its private /tmp and /var/tmp (below
  #   a root-only directory of the host) and to /dev/shm, which with PrivateDevices= is the host's own /dev/shm bound
  #   into the private /dev: steps are refused unless the host (PID 1's view) mounts it nosuid;
  # - the unit shares the host's network namespace, so it can hand a file descriptor to a process outside over a Unix
  #   socket: executing through it ignores set-id bits, because the kernel treats a mount of another mount namespace
  #   as nosuid, and the unit has its own mount namespace (PrivateTmp=, ProtectSystem=; never JoinsNamespaceOf=).
  local setid_props=(-p RestrictSUIDSGID=yes)
  # On a guest the helper checks the same conditions there (merge-gate-remote.sh prepare).
  if [[ $mode == steps ]]; then setid_props=(); fi
  if [[ $mode == steps && $remote == 0 ]]; then
    [[ ,$(findmnt --task 1 -n -o OPTIONS --target /dev/shm), == *,nosuid,* ]] \
      || die "/dev/shm is not mounted nosuid: refusing to run steps without RestrictSUIDSGID="
    local group_entry member others
    group_entry=$(getent group "$gate_group") || die "no group $gate_group"
    while IFS= read -r member; do
      [[ -z $member || $member == "$lead_user" || $member == "$gate_user" ]] \
        || die "group $gate_group has the member $(clean <<<"$member"): only $lead_user may enter $gate_runs; refusing to run steps without RestrictSUIDSGID="
    done < <(cut -d: -f4 <<<"$group_entry" | tr ',' '\n')
    others=$(getent passwd | awk -F: -v gid="$(cut -d: -f3 <<<"$group_entry")" -v gate="$gate_user" -v lead="$lead_user" \
      '$4 == gid && $1 != gate && $1 != lead { printf "%s ", $1 }')
    [[ -z $others ]] \
      || die "accounts with $gate_group as their primary group: $(clean <<<"$others"); refusing to run steps without RestrictSUIDSGID="
  fi
  local mem_props=()
  [[ $mode == steps ]] && mem_props=(-p MemoryHigh="$u_memory_high")
  # Without --quiet systemd-run prints, after the unit has ended, the manager's summary of it on its own stderr, with
  # "Memory peak:" (systemd 256 and later). The unit's stderr is redirected into its stdout first (the bash -c below,
  # before the gate's script runs), so no process of the unit holds that stderr: the summary is the manager's alone.
  gate_argv=(systemd-run --wait --pipe --collect --expand-environment=no --unit="$unit"
    -p User="$u_user" -p Group="$u_group"
    -p PrivateTmp=yes -p PrivateDevices=yes -p NoNewPrivileges=yes "${setid_props[@]}" -p RemoveIPC=yes
    -p SystemCallFilter="~$keyring_calls" -p SystemCallErrorNumber=EPERM
    -p ProtectSystem=strict -p ProtectHome=yes -p ProtectProc=invisible -p ProcSubset=pid "${u_pid_props[@]}"
    "${net_props[@]}" -p ReadWritePaths="$run" "${home_props[@]}"
    -p KillMode=control-group -p RuntimeMaxSec="$runtime_max" -p MemoryMax="$u_memory_max" "${mem_props[@]}" -p OOMPolicy=stop
    -p TasksMax="$tasks_max"
    -p UMask=0077 -p WorkingDirectory="$run"
    -p Environment=PATH="$u_path" -p Environment=HOME="$run/home" -p Environment=LANG=C.UTF-8
    -p Environment=TMPDIR="$run" -p Environment=MERGE_GATE_TMPDIR="$run" -p Environment=MERGE_GATE_MODE="$mode"
    -p Environment=MERGE_GATE_PYTHON="$u_python" -p Environment=MERGE_GATE_TOOLS="$u_tools"
    -p Environment=MERGE_GATE_HARNESS="$x_dir/agent-harness" -p Environment=MERGE_GATE_PLAN="$x_dir/plan"
    -p Environment=MERGE_GATE_GITLEAKSIGNORE="$( [[ -f $dir/gitleaksignore ]] && echo "$x_dir/gitleaksignore" )"
    -p Environment=MERGE_GATE_BASE="$base" -p Environment=MERGE_GATE_TAIL=200
    ${gate_jobs:+-p} ${gate_jobs:+Environment=MERGE_GATE_JOBS=$gate_jobs}
    /bin/bash --noprofile --norc -c 'exec 2>&1; exec /bin/bash --noprofile --norc "$@"' merge-gate
    "$x_dir/merge-gate.sh" "$u_root/candidates.git" "$sha")
  [[ -z $pid_note ]] || echo "lead-integrate: NOTE $pid_note" | tee -a "$log"
  # Shown and logged as run, except the addresses that are this host's and the site's (its global IPv6 addresses and the
  # public IPv4, from MERGE_GATE_PUBLIC_IPV4 or learned by DNS): counted, never printed.
  local shown_argv=() arg a kept extra
  for arg in "${gate_argv[@]}"; do
    if [[ $arg == IPAddressDeny=* ]]; then
      kept="" extra=0
      for a in ${arg#IPAddressDeny=}; do
        if [[ " ${net[deny]} " == *" $a "* ]]; then kept+=${kept:+ }$a; else extra=$((extra + 1)); fi
      done
      arg="IPAddressDeny=$kept (+$extra of this host and the site, not shown)"
    fi
    shown_argv+=("$arg")
  done
  { echo "lead-integrate: running the $label gate ($mode) from $x_dir as $u_user in unit $unit$( [[ $remote == 0 ]] || echo " on $gate_host" )"
    printf 'lead-integrate: sudo -n'; printf ' %q' "${shown_argv[@]}"; echo; } | tee -a "$log"
  local unit_start usage=$private/$label.$mode.$sha.$attempt.usage remote_cmd="" w
  rm -f -- "$usage" "$usage.cgroup" "$usage.budget" "$usage.sampler"
  if [[ $remote == 1 ]]; then
    # The guest's helper recorded the unit in its own record (prepare). The command line one word per argument, each
    # single-quoted for the guest's login shell.
    remote_cmd="$(remote_env) sudo -n"
    for w in "${gate_argv[@]}"; do remote_cmd+=" $(sq "$w")"; done
  else
  current_unit=$unit
  # Recorded before it starts, under the gate root's lock: what the next run may stop if this one is killed.
  printf '%s.service\n' "$unit" >> "$units_record"
  # Without the locks' descriptors: a sampler (or its sleep) still alive must never hold the integration's locks.
  # Closed with exec in its own subshell: a redirection such as `cmd 8>&-` makes bash keep a saved copy of the
  # descriptor (above 9), which a forked subshell inherits; only an exec'd program loses it.
  ( exec 8>&- 9>&-; sample_unit "$unit" "$usage" ) </dev/null >/dev/null 2>&1 &
  sampler=$!
  fi
  unit_start=$(us_now)
  set +e
  # Control characters out, long lines folded, and nothing kept past output_max (a marker says so; a cut PASS line
  # fails the gate). The unit's own exit code is what counts. Every process of the pipeline runs without the locks'
  # descriptors: when the lead is killed (KILL skips cleanup()) they live on until the unit ends, and the next run
  # must still get the locks to stop that unit. Closed with exec in a subshell of its own, as for the sampler above (a
  # redirection on a group would leave bash's saved copies to the pipeline's subshells).
  local unit_sys=$private/$label.$mode.$sha.systemd-run
  # On a guest: the same command line in an SSH session of the lead's; its exit status is the unit's (ssh's own 255
  # aside), bounded by the host's unit_timeout on this side too.
  ( exec 8>&- 9>&-
    if [[ $remote == 0 ]]; then sudo -n "${gate_argv[@]}"
    else timeout -k 30 "$r_unit_timeout" "${ssh_argv[@]}" "$remote_cmd"; fi </dev/null 2>"$unit_sys" | clean | fold -b -w 8192 \
      | LC_ALL=C awk -v max="$output_max" '{ n += length($0) + 1 } n <= max { print; fflush(); next }
          !cut { print "lead-integrate: [unit output cut after " max " bytes]"; fflush(); cut = 1 }' \
      | tee "$unit_out" | tee -a "$log"
    exit "${PIPESTATUS[0]}" )
  unit_rc=$?
  set -e
  local unit_end peak cpu_time usage_words=""
  unit_end=$(us_now)
  if [[ -n $sampler ]]; then
    kill "$sampler" 2>/dev/null || true
    wait "$sampler" 2>/dev/null || true
  fi
  sampler=""
  # A last reading, in case the manager has not collected the unit yet (it usually has: then the sampler's stands).
  if [[ -s $usage.cgroup ]]; then
    read_usage "$(cat "$usage.cgroup")" "$usage" 2>/dev/null && read_budget "$(cat "$usage.cgroup")" "$usage" || true
  fi
  [[ ! -s $usage ]] || usage_words=$(head -n 1 "$usage")
  [[ ! -s $usage.budget ]] || usage_words+="${usage_words:+ }$(head -n 1 "$usage.budget")"
  [[ -n $usage_words || $remote == 1 ]] \
    || echo "lead-integrate: NOTE no cgroup reading of $unit (it ended before the first one, or its cgroup was not found): the report records no throttling, process peak or budget for it" | tee -a "$log"
  # systemd-run's own lines (and sudo's errors): shown and logged, never part of the unit's output.
  [[ ! -s $unit_sys ]] || head -c 65536 "$unit_sys" | clean | sed 's/^/lead-integrate: systemd-run | /' | tee -a "$log"
  peak=$(LC_ALL=C sed -n 's/^[[:space:]]*Memory peak: \([0-9][0-9]*\(\.[0-9][0-9]*\)\{0,1\}[BKMGTPE]\{0,1\}\)\([[:space:]].*\)\{0,1\}$/\1/p' \
    "$unit_sys" | tail -n 1)
  [[ -n $peak ]] || echo "lead-integrate: NOTE systemd-run reported no memory peak for $unit (it prints one from systemd 256 on): the report records none" | tee -a "$log"
  # The manager's CPU time of the unit ("CPU time consumed: 1min 2.345s", systemd's format_timespan), as printed.
  cpu_time=$(LC_ALL=C sed -n 's/^[[:space:]]*CPU time consumed: \([0-9][0-9a-z. ]*[0-9a-z]\)[[:space:]]*$/\1/p' "$unit_sys" | tail -n 1)
  # Where it ran, the time its transfer and the guest's checks took, the sha256 of the code copy and of its plan as they
  # ran, the tools check on that host (TASK-118, work package 312).
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$label" "$mode" "$attempt" "$unit_rc" "$unit_start" \
    "$unit_end" "$unit_out" "$peak" "$cpu_time" "$usage_words" "$u_host" "$transfer_s" "$code_sha" "$plan_sha" \
    "$u_tools_check" >> "$private/units.tsv"
  [[ $mode != steps ]] \
    || unit_codes[$label]="gate_code=$label host=$u_host code_sha256=$code_sha plan_sha256=$plan_sha${u_tools_check:+ tools_check=$u_tools_check}"
  last_unit_tools=$u_tools
  if [[ $remote == 1 ]]; then
    remote_unit_end "$label" "$unit" "$run" "$unit_sys"
    return 0
  fi
  current_unit=""
  # The output above is all that is kept: the run directory goes, so no later run can read it.
  sudo -n rm -rf --one-file-system -- "$run" || die "could not remove $run"
  current_run=""
  gate_idle write-set "after the $label $mode unit"
}
only_result() {  # only_result <result word> <what>: exactly one "merge-gate: <word> " line, and no gate line after it
  # A step runs as the same account as the gate's bash and can write to the unit's output (/proc/<pid>/fd/1), also
  # after the real result line, from a process left in the background: lines are told apart only by their prefix. The
  # exit code alone decides pass or fail; a forged second result, or a gate line after the result, refuses the run.
  local n after
  n=$(grep -ac "^merge-gate: $1 " "$unit_out" || true)
  [[ $n == 0 ]] && return 0  # none: the caller's own check refuses it, with its own message
  [[ $n == 1 ]] || die "the $2 printed $n '$1' lines ($log): its output is forged or garbled; main unchanged, nothing pushed"
  after=$(LC_ALL=C awk -v p="merge-gate: $1 " 'seen && /^merge-gate: / { c++ } index($0, p) == 1 { seen = 1 } END { print c + 0 }' "$unit_out")
  [[ $after == 0 ]] || die "the $2 printed $after gate line(s) after its '$1' line ($log): its output is forged; main unchanged, nothing pushed"
}
check_checks() {  # the trusted checks' result line for this sha and tree
  local line
  if [[ $unit_rc != 0 ]]; then
    if grep -aq '^merge-gate: finding ' "$unit_out"; then
      echo "lead-integrate: the secret scan's findings (fingerprint, file, rule, line; never the value):" >&2
      grep -a '^merge-gate: finding ' "$unit_out" | sed 's/^merge-gate: finding /  /' >&2
      echo "lead-integrate: a false positive: add its fingerprint line to the candidate's .gitleaksignore (in a later commit than the finding) and re-run with --accept-scan-exception <fingerprint> (the fingerprint is printed as a JSON string: give it without the quotes)" >&2
    fi
    die "the trusted checks failed (exit $unit_rc, log $log); main unchanged, nothing pushed; worktree kept: $wt"
  fi
  only_result CHECKS-PASS "trusted checks"
  line=$(grep -a '^merge-gate: CHECKS-PASS ' "$unit_out" | tail -n 1 || true)
  [[ $line == *" sha=$sha "* && $line == *" tree=$tree "* && $line == *" secret-scan=clean "* ]] \
    || die "the trusted checks exited 0 without a CHECKS-PASS line naming $sha / $tree ($log); main unchanged, nothing pushed"
  [[ $line == *" tools=verified "* || $gate_tools == none ]] \
    || die "the trusted checks did not verify their tools ($log); main unchanged, nothing pushed"
  checks_summary=$line
}
check_pass() {  # check_pass <label>: gate_summary= the PASS line of the last steps unit for this sha, tree and base
  local line
  only_result PASS "$1 gate"
  line=$(grep -a '^merge-gate: PASS ' "$unit_out" | tail -n 1 || true)
  [[ $line == *" sha=$sha "* && $line == *" tree=$tree "* && $line == *" base=$base "* && $line == *" plan=lead" ]] \
    || die "the $1 gate exited 0 without a PASS line naming $sha / $tree / base $base / plan=lead ($log); main unchanged, nothing pushed"
  [[ $line == *" tools=verified "* || ${last_unit_tools:-$gate_tools} == none ]] \
    || die "the $1 gate did not verify its tools ($log); main unchanged, nothing pushed"
  gate_summary=$line
}
collect_skipped() {  # collect_skipped <stamp key>: the test cases that skipped themselves in the last steps unit, named
  # in the stamp under <stamp key> and counted: the names plus the skipped-more counts must add up to cases_skipped.
  local key=$1 names more=0 n counted
  # Numbers as merge-gate.sh prints them: a step index and a count from 1, no leading zero (010 would be octal to
  # bash), at most nine digits; a skipped-more line of any other shape refuses the run.
  names=$(grep -aE '^merge-gate: skipped-case [1-9][0-9]{0,8} \| ' "$unit_out" | sed "s/^merge-gate: skipped-case /$key=/" | clean || true)
  ! grep -a '^merge-gate: skipped-more' "$unit_out" | grep -qavE '^merge-gate: skipped-more [1-9][0-9]{0,8} [1-9][0-9]{0,8}$' \
    || die "the $key run printed a malformed skipped-more line ($log); main unchanged, nothing pushed"
  while read -r n; do more=$((more + 10#$n)); done < <(grep -aE '^merge-gate: skipped-more [1-9][0-9]{0,8} [1-9][0-9]{0,8}$' "$unit_out" | cut -d' ' -f4)
  counted=$(sed -nE 's/.* cases_skipped=(0|[1-9][0-9]{0,8}) .*/\1/p' <<<"$gate_summary")
  [[ -n $counted ]] || die "the PASS line of the $key run has no cases_skipped= ($log); main unchanged, nothing pushed"
  n=$(( $(grep -c . <<<"$names" || true) + more ))
  [[ $n == "$counted" ]] \
    || die "the gate counted $counted skipped test cases but named $n ($log): the record would not say what did not run; main unchanged, nothing pushed"
  [[ -z $names ]] || skipped_cases+=$names$'\n'
  (( more == 0 )) || skipped_cases+="$key=and $more more (in the gate's output, $log)"$'\n'
  skipped_total=$((skipped_total + counted))
}
apply_maps_patch() {  # the gate's generated-docs patch, only onto generated files, as plain 100644 text
  local patch=$stamps/$sha.maps.patch p mode touched=() applied=() line
  only_result MAPS-STALE "gate"
  grep -a '^merge-gate: maps-patch | ' "$unit_out" | sed 's/^merge-gate: maps-patch | //' > "$patch" || true
  grep -aq "^merge-gate: MAPS-STALE sha=$sha tree=$tree" "$unit_out" && [[ -s $patch ]] \
    || die "the gate reported stale generated docs without a usable patch ($patch)"
  git -C "$wt" ls-files -s > "$private/ls-files"
  steps --check-maps-patch "$patch" "$private/base/tools/agent-harness" "$private/base" "$private/ls-files" \
    > "$private/touched" || die "the generated-docs patch is refused ($patch); main unchanged, nothing pushed"
  mapfile -t touched < "$private/touched"
  git -C "$wt" apply --check "$patch" || die "the generated-docs patch does not apply ($patch)"
  # git apply's own reading must agree with the parser's: the same paths, and nothing created but generated names.
  mapfile -d '' -t applied < <(git -C "$wt" apply --numstat -z "$patch" | sed -z 's/^[0-9-]*\t[0-9-]*\t//')
  [[ $(printf '%s\n' "${applied[@]}" | sort) == "$(printf '%s\n' "${touched[@]}" | sort)" ]] \
    || die "git apply reads other paths in the patch than the check did ($(printf '%s ' "${applied[@]}" | clean)); refused ($patch)"
  while IFS= read -r line; do
    [[ $line =~ ^\ create\ mode\ 100644\ (.+)$ ]] && grep -qxF -- "${BASH_REMATCH[1]}" "$private/touched" \
      || die "git apply would do more than modify or create generated files: '$(clean <<<"$line")' ($patch)"
  done < <(git -C "$wt" apply --summary "$patch")
  git -C "$wt" apply --stat "$patch" | clean > "$private/maps.stat"
  echo "lead-integrate: applying the gate's generated-docs patch ($patch):"
  sed 's/^/  /' "$private/maps.stat"
  git -C "$wt" apply "$patch"
  git -C "$wt" add -- "${touched[@]}"
  while read -r p; do
    [[ -z $p ]] || grep -qxF -- "$p" "$private/touched" || die "after the patch, $(clean <<<"$p") changed too (not in the patch)"
  done < <(git -C "$wt" status --porcelain --ignored --untracked-files=all | cut -c4-)
  while read -r mode _ _ p; do
    [[ $mode == 100644 && -f $wt/$p && ! -L $wt/$p ]] || die "after the patch, $(clean <<<"$p") has index mode $mode"
  done < <(git -C "$wt" ls-files -s -- "${touched[@]}")
  git -C "$wt" "${nohooks[@]}" commit -q --amend --no-edit
  maps_stat+=$(sed 's/^ *//; s/^/maps_patch=/' "$private/maps.stat")$'\n'
}

log=$stamps/integrate.$(date +%Y%m%d%H%M%S).log
summary="" summary_candidate="" checks_summary="" maps_stat="" skipped_cases="" skipped_total=0 candidate_gate=""
declare -A unit_codes=()
for attempt in 1 2; do
  sha=$(git -C "$wt" rev-parse HEAD)
  tree=$(git -C "$wt" rev-parse 'HEAD^{tree}')
  echo "lead-integrate: candidate $sha tree $tree (attempt $attempt)" | tee -a "$log"
  git -C "$wt" "${nohooks[@]}" push -q "$gate_root/candidates.git" "$sha:refs/heads/gate/$sha"
  printf '%s\trefs/heads/gate/%s\n' "$(date +%s)" "$sha" >> "$refs_record"
  stale=0
  if [[ $bootstrap == 0 ]]; then copy_gate "$base"; else copy_gate "$sha"; fi
  trusted_dir=$gate_dir
  run_unit checks trusted "$trusted_dir"
  check_checks
  run_unit steps main "$trusted_dir"
  if [[ $unit_rc == 3 ]]; then stale=1
  elif [[ $unit_rc != 0 ]]; then die "the main merge gate failed (exit $unit_rc, log $log); main unchanged, nothing pushed; worktree kept: $wt"
  else check_pass main; summary=$gate_summary; skipped_cases="" skipped_total=0; collect_skipped skipped_case
  fi
  if [[ $stale == 0 && -n $changed && $bootstrap == 0 ]]; then
    has_gate "$sha" || die "the candidate removes the merge gate; main unchanged, nothing pushed"
    if executor_differs "$base" "$sha"; then
      candidate_gate=""
      copy_gate "$sha"; run_unit steps candidate "$gate_dir"
      [[ $unit_rc == 3 ]] && stale=1
      [[ $unit_rc == 0 || $unit_rc == 3 ]] || die "the candidate merge gate failed (exit $unit_rc, log $log); main unchanged, nothing pushed; worktree kept: $wt"
      if [[ $unit_rc == 0 ]]; then check_pass candidate; summary_candidate=$gate_summary; collect_skipped skipped_case_candidate; fi
    else
      # Every other check of a gate change stands (--accept-gate-change, the workflow and harness.yaml checks above).
      candidate_gate="skipped (executor identical)"
      # For the report at once (main's merge-gate-report.py reads lead.tsv beside units.tsv; an older one ignores it):
      # a run that fails later still reports the skip.
      printf 'candidate_gate\t%s\n' "$candidate_gate" >> "$private/lead.tsv"
      echo "lead-integrate: the candidate's gate is not run: ${gate_files[*]} are main's, so its steps unit would repeat main's" | tee -a "$log"
    fi
  fi
  [[ $stale == 1 ]] || break
  [[ $attempt == 1 ]] || die "the generated docs are still stale after applying the gate's patch; worktree kept: $wt"
  apply_maps_patch
done
# The full search again after the last unit, before anything is stamped or main moves: what a unit could have left
# outside its write set (a misconfigured property) is found here.
gate_idle full "after the last unit"
cp -- "$log" "$stamps/$sha.log"
if [[ -n $plan_notes ]]; then
  echo "lead-integrate: !!! this candidate changes main's CI steps (the gate ran the candidate's version):"
  sed 's/^/  !!! /' <<<"$plan_notes"
fi

if [[ -n $skipped_cases ]]; then
  echo "lead-integrate: $skipped_total test case(s) skipped themselves in the gate and did not run there (CI runs them; recorded in the stamp):"
  sed 's/^/  /' <<<"${skipped_cases%$'\n'}"
fi

stamp=$stamps/$sha.ok
{
  printf 'sha=%s\ntree=%s\nref=%s\nsource=%s\nbase=%s\ndate=%s\nchecks=%s\nsummary=%s\n' \
    "$sha" "$tree" "$ref" "$source_sha" "$base" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$checks_summary" "$summary"
  [[ -z $summary_candidate ]] || printf 'summary_candidate_gate=%s\n' "$summary_candidate"
  [[ -z $changed ]] || printf 'gate_change=%s\n' "$changed"
  [[ -z $candidate_gate ]] || printf 'candidate_gate=%s\n' "$candidate_gate"
  [[ -z $plan_notes ]] || sed -E 's/^CHANGED RUN STEP \(same name, other body\): /changed_step=/;
                                  s/^MOVED RUN STEP \(another order than main\): /moved_step=/;
                                  s/^REMOVED RUN STEP \(main runs it, the candidate does not\): /removed_step=/;
                                  s/^ADDED RUN STEP \(the candidate runs it, main does not\): /added_step=/' <<<"$plan_notes"
  [[ -z $gitleaks_allow ]] || printf 'gitleaks_allow=%s\n' "$gitleaks_allow"
  [[ ${#scan_exceptions[@]} == 0 ]] || printf 'scan_exception=%s\n' "${scan_exceptions[@]}" | clean
  [[ -z $no_loopback ]] || printf 'no_loopback_env=%s\n' "$no_loopback"
  printf '%s' "$skipped_cases"
  printf 'network_limit=%s\n' "$edge_limit"
  printf 'syscall_deny=%s (EPERM, both units)\n' "$keyring_calls"
  [[ -z $pid_note ]] || printf 'private_pids=no (%s)\n' "$pid_note"
  [[ ${#env_overrides[@]} == 0 ]] || printf 'env_override=%s\n' "${env_overrides[@]}"
  printf '%s' "$maps_stat"
  [[ $bootstrap == 0 ]] || printf 'gate=bootstrap (candidate gate; %s/main had none)\n' "$remote"
  [[ $gate_tools != none ]] || printf 'tools=unverified (MERGE_GATE_TOOLS=none)\n'
  # Where the steps units ran and what ran there (TASK-118, work package 312; the guide says what each binds).
  printf 'host=%s\n' "$gate_host"
  [[ $gate_host == local ]] \
    || printf 'host_ssh=%s known_hosts_sha256=%s helper_sha256=%s\n' "$r_ssh" "$r_known_sha" "$remote_helper_sha"
  [[ $gate_host == local ]] || printf 'host_memory=MemoryMax=%s MemoryHigh=%s (the steps units there)\n' "$r_memory_max" "$r_memory_high"
  [[ $gate_host == local || $r_tools != none ]] || printf 'tools=unverified (%s: tools=none)\n' "$gate_host"
  for label in main candidate; do [[ -z ${unit_codes[$label]:-} ]] || printf '%s\n' "${unit_codes[$label]}"; done
} > "$stamp.tmp"
mv -- "$stamp.tmp" "$stamp"
echo "lead-integrate: stamp $stamp"

git "${nohooks[@]}" merge -q --ff-only "$sha"
echo "lead-integrate: main fast-forwarded to $(git rev-parse --short HEAD)"
cgit update-ref -d "refs/heads/gate/$sha" || true
if [[ $push == 1 ]]; then
  git push "$remote" main
  echo "lead-integrate: pushed main $sha to $remote"
else
  echo "lead-integrate: --no-push: main is at $sha locally; 'git push $remote main' when ready (the stamp covers it)"
fi
# Only now: a fast-forward or a push that fails ends the run with its exit status, and the report says fail.
outcome=pass

# The run's own worktree (work package 590): recorded integrated, then released (#831: the default, as main removed
# it; LEAD_INTEGRATE_RELEASE_WORKTREE=no keeps it), by the same checked removal as lead-cleanup.sh's (clean but for the
# caches, no process in it, its HEAD and reflog in main; `git worktree remove` without --force). Otherwise, or when
# the removal fails, it is kept and recorded, and nothing of the result changes: the change is integrated; make
# lead-cleanup-apply releases it.
release_own() {
  local i
  lw_record "$wt" integrated - - - "$sha" || true
  case ${LEAD_INTEGRATE_RELEASE_WORKTREE:-yes} in
    yes) ;;
    no) echo "lead-integrate: worktree kept: $wt (LEAD_INTEGRATE_RELEASE_WORKTREE=no; recorded integrated, make lead-cleanup-apply releases it)"
        return 0 ;;
    *) echo "lead-integrate: NOTE worktree kept: $wt (LEAD_INTEGRATE_RELEASE_WORKTREE is neither yes nor no; recorded integrated)"
       return 0 ;;
  esac
  lw_init "$repo" "$integrate_root" && lw_load_records && lw_list_worktrees || { echo "lead-integrate: NOTE worktree kept: $wt (the worktrees could not be listed)"; return 0; }
  for ((i = 0; i < ${#lw_w_path[@]}; i++)); do
    [[ ${lw_w_path[i]} == "$wt" ]] || continue
    lw_scan_processes "$wt"
    lw_assess "$i" || true
    if [[ $lw_class == releasable ]]; then
      if lw_release "$wt" "${lw_w_head[i]}"; then echo "lead-integrate: worktree $wt removed"; return 0; fi
    else
      lw_error="kept: $lw_why"
      lw_record "$wt" "release-failed: $lw_error" - - - "${lw_w_head[i]}" || true
    fi
    echo "lead-integrate: NOTE worktree kept: $wt: $(clean <<<"$lw_error") (recorded; make lead-cleanup-apply releases it)"
    return 0
  done
  echo "lead-integrate: NOTE the worktree $wt is no longer registered"
  return 0
}
release_own || true

}
main "$@"; exit $?
