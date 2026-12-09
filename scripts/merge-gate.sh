#!/usr/bin/env bash
# merge-gate.sh <git-dir> <ref>: validate one merge candidate with the complete CI suite (TASK-064).
#
# Three modes (MERGE_GATE_MODE):
#   checks  the trusted checks, before any candidate code runs: fetch exactly <ref> into a fresh bare repository
#           (no checkout, so no file of the candidate can configure the scanner) and run the verified gitleaks over
#           its whole history with main's .gitleaksignore. Nothing of the candidate is executed.
#   steps   run the plan lead-integrate.sh derived with main's parser (MERGE_GATE_PLAN: a lead-owned directory,
#           read-only to the gate, bound to <ref> by its `sha` file): every `run:` step of validate.yml, then
#           harness-docs-validate.yml, in order, plus the generated-docs step. The plan is read once, before any step.
#   local   (default, `scripts/merge-gate.sh . HEAD`) as steps, with the plan derived by the parser beside this script.
# Steps that only set up the CI machine are skipped (SKIPS in the parser, keyed on the step's sha256); the tools they
# would install must be on PATH and, with MERGE_GATE_TOOLS, match the CI pins byte for byte. The steps run in the plan's
# order; those the parser marks concurrent (offline checks, concurrent.tsv) overlap, at most MERGE_GATE_JOBS at a time,
# and every other step is a barrier (TASK-112). The first failing step stops the gate with its name and the tail of its
# output: nothing new starts, running steps are stopped, and each step that did not finish is named as cancelled.
#
# The candidate's own steps run candidate code: what they check binds only as far as the candidate's tests do. The
# gate guarantees the trusted checks and that the published steps ran in order; it does not prove a hostile candidate
# harmless.
#
# lead-integrate.sh runs main's trusted copy of this script as the account claude-gate in a transient systemd unit;
# every option arrives as an Environment=:
#   MERGE_GATE_MODE              checks | steps | local (above)
#   MERGE_GATE_PLAN              steps: the plan directory (plan.tsv, the rendered step scripts, sha)
#   MERGE_GATE_GITLEAKSIGNORE    checks: main's .gitleaksignore (absent: none)
#   MERGE_GATE_BASE              base commit (local: planned too, removed run steps refused; always named in PASS)
#   MERGE_GATE_ACCEPT_REMOVED=1  local: accept removed run steps
#   MERGE_GATE_TOOLS             root-owned tool directory to verify (ansible/roles/agent_worker); "none": skip
#                                the verification, the result line then says tools=unverified. With it, the steps'
#                                providers come only from its mirror (<tools>/providers, TASK-119): the candidate's
#                                lock files are checked against it before any step, and TF_CLI_CONFIG_FILE is set to
#                                <tools>/providers.tfrc; with "none", the environment's own CLI configuration decides
#   MERGE_GATE_PYTHON            interpreter with PyYAML for the parser and the harness (default /usr/bin/python3)
#   MERGE_GATE_CONTROLLER_PYTHON Python 3.14 for the controller venv (default <tools>/python/bin/python3.14)
#   MERGE_GATE_HARNESS           the trusted agent harness (main's tools/agent-harness) for `harness docs index`;
#                                default: the candidate's own copy (local use only)
#   MERGE_GATE_TMPDIR            parent of the work directory; MERGE_GATE_TAIL lines of output on failure (40);
#   MERGE_GATE_KEEP=1            keep the work directory after a pass (always kept after a failure)
#   MERGE_GATE_JOBS              concurrent steps at most (default 4, fewer on fewer CPUs granted; 1: every step alone)
#   MERGE_GATE_CGROUP_ROOT       where the cgroup files are read (default /sys/fs/cgroup; the offline tests' fake tree)
#   TEST_JOBS                    inherited: caps the CPUs (a gate inside a step of another gate); always exported to the
#                                steps as the workers per step (TASK-118, the budget line below)
#   MERGE_GATE_STOP_GRACE        seconds between TERM and KILL for steps stopped after a failure (10)
#
# Output: "merge-gate: candidate <sha> tree <tree>" first; last, one of
#   merge-gate: CHECKS-PASS sha=<sha> tree=<tree> secret-scan=clean commits=<n> tools=<verified|unverified> ignore=<main|none>
#   merge-gate: PASS sha=<sha> tree=<tree> ran=<n> skipped=<n> cases_skipped=<n> total=<n> tools=<verified|unverified> base=<sha|none> plan=<lead|own>
#   (ran/skipped/total count the workflows' steps; the gate's own generated-docs step is not among them)
#   Before it, per step in the plan's order: "ok N/M <label> (<s>s)", "skip N/M <label> (<reason>)", "cancel N/M ...",
#   "merge-gate: budget cpus=<n> jobs=<n> test_jobs=<n> source=<processors|cpu.max_of_<cgroup>|TEST_JOBS_handed_down>"
#   after the jobs line, and "merge-gate: timing steps=<wall>s summed=<s>s jobs=<n> concurrent=<n> memory_high=<n> memory_max=<n>"
#   (the last two: the high and max counters of the gate's cgroup's memory.events, or "memory_events=unavailable";
#   scripts/merge-gate-report.py reads them).
#   merge-gate: FAIL step <n>/<total> <workflow>: <name> ...         (exit 1, with the output tail)
#   merge-gate: MAPS-STALE sha=<sha> tree=<tree> (exit 3; the patch as "merge-gate: maps-patch | " lines before it)
#
# bash 5.2 or later (CI's image has 5.2.15, the workstation 5.3): EPOCHREALTIME, associative arrays and `wait <pid>`
# for a child bash has already reaped are what the gate relies on. It never uses `wait -n`, whose set of children
# differs between 5.2 and 5.3 (see collect below).
set -euo pipefail
(( BASH_VERSINFO[0] > 5 || (BASH_VERSINFO[0] == 5 && BASH_VERSINFO[1] >= 2) )) \
  || { echo "merge-gate: bash ${BASH_VERSION} is older than 5.2, the oldest the gate supports" >&2; exit 2; }
[[ -z ${HOME:-} || -d $HOME ]] || mkdir -p -- "$HOME"

die() { echo "merge-gate: $*" >&2; exit 2; }
[[ $# -eq 2 ]] || die "usage: merge-gate.sh <git-dir> <ref>"
src=$1 ref=$2
[[ -d $src ]] || die "$src is not a directory"
src=$(cd "$src" && pwd)  # the fetches run inside the gate's own directories
mode=${MERGE_GATE_MODE:-local}
[[ $mode == checks || $mode == steps || $mode == local ]] || die "MERGE_GATE_MODE must be checks, steps or local"
plan_python=${MERGE_GATE_PYTHON:-/usr/bin/python3}
tail_lines=${MERGE_GATE_TAIL:-40}
tools_dir=${MERGE_GATE_TOOLS:-none}
base_ref=${MERGE_GATE_BASE:-}
steps_parser=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/merge-gate-steps.py
[[ -f $steps_parser ]] || die "$steps_parser missing: the gate needs its own step parser beside it"
harness_dir=${MERGE_GATE_HARNESS:-}
# Concurrent steps at most (TASK-112): 4 by default, not more than the CPUs granted. The unit's MemoryMax and TasksMax
# hold for all steps together, and the gate shares its machine with the lead and the workers: with 6 steps at once the
# whole machine reached 7.9 of 9 GB (review of TASK-112), so the default stays at 4 until the reports' memory peaks say
# more.
# One bound for the parallelism nested inside the gate (TASK-118): the parser's --cpu-budget derives the CPUs the
# gate may use (its processors, lowered by the tightest cpu.max of its cgroup and the parents it sees: the unit's
# CPUQuota=, a CI container's limit; an inherited TEST_JOBS caps it, for a gate run inside a step of another gate),
# the concurrent steps (MERGE_GATE_JOBS by hand, else at most 4 and never more than the CPUs) and the workers each
# step's own pool may start: TEST_JOBS = CPUs / jobs, at least 1, exported to every step. jobs x TEST_JOBS stays within
# the CPUs (by hand above the CPUs: TEST_JOBS 1). Each step gets its own copy: nothing a step does changes another's.
[[ -z ${MERGE_GATE_JOBS:-} || $MERGE_GATE_JOBS =~ ^[1-9][0-9]?$ ]] || die "MERGE_GATE_JOBS must be a number from 1 to 99"
[[ -z ${TEST_JOBS:-} || $TEST_JOBS =~ ^[1-9][0-9]{0,3}$ ]] || die "TEST_JOBS must be a number from 1 to 9999"
budget_line=$("$plan_python" -I -B "$steps_parser" --cpu-budget \
                --cgroup-root "${MERGE_GATE_CGROUP_ROOT:-/sys/fs/cgroup}" ${MERGE_GATE_JOBS:+--jobs "$MERGE_GATE_JOBS"} \
                ${TEST_JOBS:+--cap "$TEST_JOBS"}) || die "the parser could not derive the CPU budget"
[[ $budget_line =~ ^cpus=([0-9]+)\ jobs=([0-9]+)\ test_jobs=([0-9]+)\ source=([^[:space:]]+)$ ]] \
  || die "unexpected CPU budget from the parser: $budget_line"
cpus=${BASH_REMATCH[1]} jobs=${BASH_REMATCH[2]} budget_source=${BASH_REMATCH[4]}
export TEST_JOBS=${BASH_REMATCH[3]}
[[ ${MERGE_GATE_STOP_GRACE:-10} =~ ^[0-9]{1,3}$ ]] || die "MERGE_GATE_STOP_GRACE must be a number of seconds from 0 to 999"
# The gate's own git: no configuration but its own, no hook, no external diff, no LFS filter.
# (Only for the gate's own commands: the steps get the environment CI gives them.)
safe=(-c "safe.directory=$src" -c core.hooksPath=/dev/null -c core.fsmonitor=false)
ggit() { GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null git "${safe[@]}" "$@"; }
# A fetch from a local repository starts git upload-pack without the command line's configuration: git 2.47 (the
# validation guest's Debian) then refuses a repository of another owner ("dubious ownership"; seen on the first remote
# run, 2026-12-09; the workstation's 2.53 does not). The fetch names its upload-pack with the same exception.
fetch_from=()
if [[ -d $src ]]; then
  printf -v upload_pack 'git -c safe.directory=%q upload-pack' "$src"
  fetch_from=(--upload-pack="$upload_pack")
fi

parent=${MERGE_GATE_TMPDIR:-${TMPDIR:-/tmp}}
work=$(mktemp -d "$parent/merge-gate.XXXXXX")
mkdir -p "$work/tmp" "$work/logs"
# The steps' TMPDIR is $work/tmp. A Unix socket's path is limited to 107 bytes and tools create sockets in TMPDIR
# (terraform and tofu: one per provider plugin, about 17 more bytes; observed limit for TMPDIR: 88): a longer parent
# would fail a step with an error that names no cause.
# Bytes, not characters: ${#work} counts characters in a UTF-8 locale, and the kernel's limit is in bytes.
# The worst real case is 77 bytes (tests/merge-gate.py derives it from lead-integrate.sh's run name and this template).
if (( $(printf '%s/tmp' "$work" | LC_ALL=C wc -c) > ${MERGE_GATE_TMPDIR_MAX:-80} )); then
  rm -rf "$work"
  die "the work directory $work/tmp is longer than ${MERGE_GATE_TMPDIR_MAX:-80} bytes: steps that open a Unix socket in TMPDIR would fail; use a shorter MERGE_GATE_TMPDIR"
fi
cleanup() { chmod -R u+w "$work" 2>/dev/null || true; rm -rf "$work"; }
fail() { echo "merge-gate: FAIL: $*"; echo "merge-gate: work directory kept: $work"; exit 1; }

verify_tools() {  # PATH: the role's verified copies first, its Python last (`python3` stays the distribution's)
  if [[ $tools_dir != none ]]; then
    "$plan_python" -I -B "$steps_parser" --check-tools "$tools_dir" > "$work/logs/tools.log" 2>&1 \
      || { cat "$work/logs/tools.log"; fail "the gate's tools do not match the CI pins; nothing was run"; }
    cat "$work/logs/tools.log"
    PATH="$tools_dir/bin:$PATH:$tools_dir/python/bin"
    MERGE_GATE_CONTROLLER_PYTHON=${MERGE_GATE_CONTROLLER_PYTHON:-$tools_dir/python/bin/python3.14}
    tools_state=verified
  else
    echo "merge-gate: tools not verified (MERGE_GATE_TOOLS=none): using whatever PATH provides"
    MERGE_GATE_CONTROLLER_PYTHON=${MERGE_GATE_CONTROLLER_PYTHON:-$(command -v python3.14 || true)}
    tools_state=unverified
  fi
}

# ── checks: the trusted checks on a pristine bare repository ─────────────────────────────────────────────────────
if [[ $mode == checks ]]; then
  bare=$work/candidate.git
  ggit init -q --bare "$bare"
  ggit --git-dir="$bare" fetch -q --no-tags "${fetch_from[@]}" "$src" "$ref" || { cleanup; die "cannot fetch '$ref' from $src"; }
  sha=$(git --git-dir="$bare" rev-parse FETCH_HEAD)
  tree=$(git --git-dir="$bare" rev-parse 'FETCH_HEAD^{tree}')
  echo "merge-gate: candidate $sha tree $tree (trusted checks: nothing of the candidate runs)"
  verify_tools
  command -v gitleaks >/dev/null || fail "gitleaks missing; nothing was checked"
  ignore=${MERGE_GATE_GITLEAKSIGNORE:-}
  if [[ -n $ignore ]]; then ignore_state=main; else ignore=$work/no-ignore; mkdir -p "$ignore"; ignore_state=none; fi
  # No .gitleaks.toml of the candidate can apply: the scanned path is a bare repository without a working tree, and
  # no GITLEAKS_CONFIG reaches it. Findings stay in the log (CI does not publish them either).
  # The report is redacted (--redact=100); of each finding only the fingerprint, file, rule and line are printed, never
  # its match or secret: what the lead needs to review it and, for a false positive, to accept it by fingerprint.
  report=$work/logs/findings.json
  if ! (cd "$work" && env -u GITLEAKS_CONFIG -u GITLEAKS_CONFIG_TOML gitleaks git --log-opts="$sha" --redact=100 \
          --no-banner --log-level error --report-format json --report-path "$report" -i "$ignore" "$bare") \
          > "$work/logs/secret-scan.log" 2>&1; then
    echo "merge-gate: CHECKS-FAIL sha=$sha tree=$tree: the secret scan of the candidate's history found something"
    "$plan_python" -I -B -c 'import json, sys
try:
    findings = json.load(open(sys.argv[1]))
except (OSError, ValueError) as error:
    sys.exit(f"merge-gate: no readable findings report ({type(error).__name__})")
for f in findings[:100] if isinstance(findings, list) else []:
    if isinstance(f, dict):
        # Each field as JSON (ensure_ascii): a newline, an escape or a lone surrogate in a file name of the candidate
        # can neither start a line of its own nor stop the printing.
        fingerprint, path, rule, line = (json.dumps(f.get(key, "")) for key in ("Fingerprint", "File", "RuleID", "StartLine"))
        print(f"merge-gate: finding fingerprint={fingerprint} file={path} rule={rule} line={line}")
if isinstance(findings, list) and len(findings) > 100:
    print(f"merge-gate: finding ... and {len(findings) - 100} more")' "$report" 2>&1 \
      | LC_ALL=C tr -d '\000-\011\013-\037\177' | cut -c1-500 || true
    echo "merge-gate: review them locally with redaction (gitleaks git --redact); do not upload findings"
    echo "merge-gate: each field is a JSON string (non-ASCII as \\u escapes): to accept a false positive, pass the fingerprint's decoded value to --accept-scan-exception, exactly"
    cleanup
    exit 1
  fi
  echo "merge-gate: CHECKS-PASS sha=$sha tree=$tree secret-scan=clean commits=$(git --git-dir="$bare" rev-list --count "$sha") tools=$tools_state ignore=$ignore_state"
  cleanup
  exit 0
fi

# ── steps / local ────────────────────────────────────────────────────────────────────────────────────────────────
co=$work/checkout
# A fresh repository and a fetch of exactly <ref>: no state from an earlier run, full history for the secret scan.
ggit init -q "$co"
ggit -C "$co" fetch -q --no-tags "${fetch_from[@]}" "$src" "$ref" || { cleanup; die "cannot fetch '$ref' from $src"; }
ggit -C "$co" checkout -q --detach FETCH_HEAD
sha=$(git -C "$co" rev-parse HEAD)
tree=$(git -C "$co" rev-parse 'HEAD^{tree}')
echo "merge-gate: candidate $sha tree $tree"
git -C "$co" log -1 --format='merge-gate: %s' HEAD
echo "merge-gate: gate code $(dirname "$steps_parser")"
if [[ -z $harness_dir ]]; then
  harness_dir=$co/tools/agent-harness
  echo "merge-gate: harness: the candidate's own copy (MERGE_GATE_HARNESS unset; lead-integrate.sh passes main's)"
else
  echo "merge-gate: harness: $harness_dir"
fi
verify_tools
# The provider mirror (TASK-119): every provider version a lock file of the candidate names must be in the role's
# root-owned mirror with one of that lock file's zh hashes, before any step runs; then every step's tofu and terraform
# read this CLI configuration (a filesystem mirror, no `direct`: no registry) instead of a ~/.terraformrc or the
# environment the gate was started with. Each init still checks the zip against the lock file (-lockfile=readonly).
if [[ $tools_dir != none ]]; then
  "$plan_python" -I -B "$steps_parser" --check-providers "$co" "$tools_dir" > "$work/logs/providers.log" 2>&1 \
    || { cat "$work/logs/providers.log"; fail "the candidate's lock files name providers the gate's mirror does not serve; nothing was run"; }
  cat "$work/logs/providers.log"
  TF_CLI_CONFIG_FILE=$tools_dir/providers.tfrc
  export TF_CLI_CONFIG_FILE
  echo "merge-gate: providers: the mirror in $tools_dir/providers only (TF_CLI_CONFIG_FILE=$TF_CLI_CONFIG_FILE)"
else
  echo "merge-gate: providers: not from the gate's mirror (MERGE_GATE_TOOLS=none): this environment's CLI configuration decides"
fi
# Steps' mktemp and the docs workflow's harness venv stay in the gate's directory, not the shared /tmp.
MERGE_GATE_TMP=$work/tmp TMPDIR=$work/tmp
export PATH MERGE_GATE_CONTROLLER_PYTHON MERGE_GATE_TMP TMPDIR

base_sha=none
if [[ -n $base_ref ]]; then
  ggit -C "$co" fetch -q --no-tags "${fetch_from[@]}" "$src" "$base_ref" || fail "cannot fetch the base '$base_ref'"
  base_sha=$(git -C "$co" rev-parse FETCH_HEAD)
  echo "merge-gate: base $base_sha"
fi
if [[ $mode == steps ]]; then
  # The lead's plan: derived with main's parser, in a directory the gate cannot write, for exactly this commit.
  plan=${MERGE_GATE_PLAN:?MERGE_GATE_PLAN is required in steps mode}
  [[ -f $plan/plan.tsv && -f $plan/sha ]] || fail "$plan has no plan.tsv or sha"
  [[ $(< "$plan/sha") == "$sha" ]] || fail "the plan in $plan is for $(< "$plan/sha"), not $sha"
  [[ ! -w $plan && ! -w $plan/plan.tsv ]] || fail "the plan in $plan is writable by the gate"
  plan_source=lead
else
  # The workflows as their blobs say, as Forgejo reads them: not the checkout (ident, eol and working-tree-encoding
  # rewrite it) and not git archive (export-ignore, export-subst); the tree's rules are checked on the commit itself.
  blobs_to() {  # blobs_to <rev> <dir>: the regular files of .forgejo/workflows, no attribute applied
    local entry meta path mode
    while IFS= read -r -d '' entry; do
      meta=${entry%%$'\t'*} path=${entry#*$'\t'} mode=${entry%% *}
      [[ ($mode == 100644 || $mode == 100755) && /$path/ != *//* && /$path/ != */./* && /$path/ != */../* ]] \
        || fail "$(printf '%s' "$path" | tr -d '\000-\037\177') (mode $mode) in $1's workflows: not a regular file"
      mkdir -p "$2/$(dirname -- "$path")"
      git -C "$co" cat-file blob "${meta##* }" > "$2/$path"
    done < <(git -C "$co" ls-tree -r -z --full-tree "$1" -- .forgejo/workflows)
  }
  git -C "$co" ls-tree -r -z --full-tree "$sha" > "$work/tree"
  "$plan_python" -I -B "$steps_parser" --check-workflow-tree "$work/tree" \
    || fail "the candidate has workflow files Forgejo may read that the gate cannot check (above)"
  mkdir -p "$work/cand"
  blobs_to "$sha" "$work/cand"
  plan=$work/plan
  plan_args=(--root "$work/cand" --emit "$plan")
  if [[ $base_sha != none ]]; then
    mkdir -p "$work/base"
    blobs_to "$base_sha" "$work/base"
    plan_args+=(--base-root "$work/base")
    [[ ${MERGE_GATE_ACCEPT_REMOVED:-0} == 1 ]] && plan_args+=(--accept-removed)
  fi
  if ! "$plan_python" -I -B "$steps_parser" "${plan_args[@]}" >"$work/logs/plan.log" 2>&1; then
    cat "$work/logs/plan.log"
    fail "cannot derive an acceptable plan from the workflows"
  fi
  cat "$work/logs/plan.log"
  plan_source=own
fi
# Read once, before any step runs: nothing a step writes changes what runs after it.
mapfile -t rows < "$plan/plan.tsv"
# The steps main's parser marked concurrent (absent: none, every step a barrier). Bound to the plan like plan.tsv.
declare -A concurrent=() plan_action=()
if [[ -f $plan/concurrent.tsv ]]; then
  [[ $plan_source == own || ! -w $plan/concurrent.tsv ]] || fail "the plan's concurrent.tsv in $plan is writable by the gate"
  for row in "${rows[@]}"; do
    IFS=$'\t' read -r index action _ <<<"$row"
    [[ $action == require ]] || plan_action[$index]=$action
  done
  while IFS=$'\t' read -r index _; do
    [[ $index =~ ^[1-9][0-9]{0,3}$ ]] || fail "the plan's concurrent.tsv has a malformed line"
    # Only a run step can overlap: a skip, the generated-docs step or an index the plan lacks means another parser.
    [[ ${plan_action[$index]:-} == run ]] || fail "the plan's concurrent.tsv names step $index, which is not a run step of the plan"
    concurrent[$index]=1
  done < "$plan/concurrent.tsv"
fi
# setsid: a concurrent step gets a process group of its own, so a failure elsewhere can stop all of it.
launcher=()
if (( jobs > 1 )); then
  command -v setsid >/dev/null || fail "setsid missing (util-linux): needed to stop concurrent steps; MERGE_GATE_JOBS=1 runs serially"
  launcher=(setsid -w)
fi
echo "merge-gate: jobs $jobs (concurrent steps: ${#concurrent[@]}; MERGE_GATE_JOBS sets it, 1 runs every step alone)"
echo "merge-gate: budget cpus=$cpus jobs=$jobs test_jobs=$TEST_JOBS source=$budget_source"

# Every tool a skipped step stands for must be there before anything runs.
missing=0
for row in "${rows[@]}"; do
  IFS=$'\t' read -r _ action label tool <<<"$row"
  [[ $action == require ]] || continue
  if [[ $tool == \$* ]]; then var=${tool#\$}; found=${!var:-}; [[ -n $found && -x $found ]] || found=""
  else found=$(command -v "$tool" || true); fi
  [[ -n $found ]] || { echo "merge-gate: missing tool '$tool' (stands in for the skipped step $label)"; missing=1; }
done
[[ $missing == 0 ]] || fail "tools missing; nothing was run"

# The generated-docs patch comes from a repository of the gate's own (not the checkout's .git, which steps can
# configure): no external diff, no textconv, no filter, no configuration but this.
stale_patch() {  # stale_patch: 0 and the patch on stdout when the checkout differs from <sha>
  local pd
  pd=$(mktemp -d "$work/patch.XXXXXX")
  ggit init -q --bare "$pd"
  ggit --git-dir="$pd" fetch -q --no-tags "${fetch_from[@]}" "$src" "$sha"
  pg() { GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null git -c core.bare=false -c core.hooksPath=/dev/null -c core.fsmonitor=false -c diff.external= \
           -c core.attributesFile=/dev/null --git-dir="$pd" --work-tree="$co" "$@"; }
  pg read-tree "$sha"
  pg add -A
  if pg diff --cached --quiet --no-ext-diff --no-textconv "$sha"; then return 1; fi
  pg diff --cached --binary --no-ext-diff --no-textconv "$sha"
}

total=0 steps=0 nrows=0
r_index=() r_action=() r_label=() r_detail=()
for row in "${rows[@]}"; do
  IFS=$'\t' read -r index action label detail <<<"$row"
  [[ $action == run || $action == skip ]] && total=$((total + 1))
  [[ $action == require ]] && continue
  steps=$((steps + 1))
  r_index+=("$index") r_action+=("$action") r_label+=("$label") r_detail+=("$detail")
  nrows=$((nrows + 1))
done
ran=0 skipped=0 cases_skipped=0
skip_re='^[[:space:]]*SKIPPED([[:space:]:]|$)' skip_names=50

# ── the steps, in the plan's order; concurrent ones overlap, at most $jobs at a time (TASK-112) ─────────────────────
# A barrier (every step the parser did not mark concurrent, and the gate's own generated-docs step) starts when every
# step before it has ended, and no step after it starts before it ends. Results are printed in the plan's order, each
# step's output in its own log. After the first failure nothing new starts and the steps still running are stopped
# (their process group: TERM, KILL after $stop_grace s); each is named as cancelled, like every step not started.
# The process groups that were sent TERM are kept: after the last leader is reaped, whatever of them is still alive (a
# child that ignores TERM) gets KILL when the grace period ends. INT or TERM to the gate itself (Ctrl-C in local mode)
# stops every running step the same way before the gate exits.
declare -A st=() t0=() secs=() rcs=() pid_index=() termed=() started=()
stop_groups=() stop_at=0 launching="" bang_before=""
us_now() { local t=${EPOCHREALTIME//[.,]/}; echo $((10#$t)); }
fmt_secs() { printf '%d.%d' $(($1 / 1000000)) $((($1 / 100000) % 10)); }
gate_start=$(us_now) running=0 failed_at="" next=0 summed=0 watchdog="" watchdog_started=""
stop_grace=${MERGE_GATE_STOP_GRACE:-10}
log_of() { printf '%s/logs/%03d.log' "$work" "$1"; }
# bash starts every background command with SIGINT and SIGQUIT ignored (no job control), and an ignored signal stays
# ignored across exec: each step would differ from CI's even with MERGE_GATE_JOBS=1. The plan's Python puts them back
# to their default before it execs the step, and SIGPIPE and SIGXFSZ too (Python itself ignores those at startup).
signal_reset='import os, signal, sys
for number in (signal.SIGINT, signal.SIGQUIT, signal.SIGPIPE, signal.SIGXFSZ):
    signal.signal(number, signal.SIG_DFL)
os.execvp(sys.argv[1], sys.argv[1:])'

# ── collecting the steps that ended (bash 5.2 and 5.3 alike) ──────────────────────────────────────────────────────
# `wait -n` is not used: bash 5.2 does not hand out a child that ended while the shell ran a foreground command (a
# command substitution, flush, a sleep), and 5.3 does; a lost step then looked running until the end. Instead every
# recorded step is checked in /proc: it has ended when /proc/<pid> is gone, a zombie, or another process (its start
# time differs from the one read at launch, so a reused pid is never taken for the step). Its exit status then comes
# from `wait <pid>`, which both versions keep for a child they reaped and which cannot block for an ended child.
# Between checks the gate sleeps 50 ms in `read -t` on a FIFO of its own (no process started).
proc_start() {  # proc_start <pid>: REPLY="<state> <parent>:<start time>" from /proc/<pid>/stat, or "" when unread
  local stat="" fields
  REPLY=""
  # The whole file, not its first line: the command name is the step's to choose and may hold a newline.
  { IFS= read -r -d '' stat < "/proc/$1/stat" || [[ -n $stat ]]; } 2>/dev/null || return 0
  stat=${stat##*) }  # after "<pid> (<comm>) ": state (field 3), parent (4), ..., start time (22); no ")" after it
  read -r -d '' -a fields <<<"$stat" || true
  (( ${#fields[@]} >= 20 )) || return 0
  REPLY="${fields[0]} ${fields[1]}:${fields[19]}"
}
stop_watchdog() {  # TERM to the watchdog only while it is still the process started (it is never collected before)
  [[ -n $watchdog ]] || return 0
  proc_start "$watchdog"
  [[ -n $REPLY && ${REPLY%% *} != Z ]] || return 0
  # Its start time unread at its start: the gate's live child under that pid is taken for the watchdog (no step starts
  # after it). Under PrivatePIDs=yes the gate is the namespace's pid 1 and so also the parent of every orphan a step
  # left: one that reused the watchdog's pid would get this TERM. Harmless: it happens only after a failure.
  if [[ ${REPLY#* } == "$watchdog_started" || ( -z ${watchdog_started#*:} && ${REPLY#* } == "$$:"* ) ]]; then
    kill "$watchdog" 2>/dev/null || true
  fi
}
step_ended() {  # step_ended <pid>: 0 when the recorded step has ended
  # Ended: no /proc entry, a zombie, or another process under the pid (not the gate's child started then). An entry
  # that is there but could not be read (no memory, no descriptor) says nothing: the step is asked again at the next
  # check, never waited for while it may still run.
  [[ -e /proc/$1 ]] || return 0
  proc_start "$1"
  # Unreadable: still the gate's (kill -0 allowed) asks again at the next check; another account's process under
  # the pid (kill -0 refused, as for an entry /proc hides with hidepid=1) means the step ended.
  if [[ -z $REPLY ]]; then kill -0 "$1" 2>/dev/null && return 1; return 0; fi
  if [[ -z ${started[$1]-} ]]; then  # not read at launch: read now, as the gate's child or not at all
    [[ ${REPLY%% *} != Z && ${REPLY#* } == "$$:"* ]] || return 0
    started[$1]=${REPLY#* }
    return 1
  fi
  [[ ${REPLY%% *} == Z || ${REPLY#* } != "${started[$1]}" ]]
}
# What wait writes goes to a file that is opened and unlinked before any step runs: no step can plant it as a link
# (a step of the same account could still reach the descriptor through /proc: that only fails the gate), and whatever
# reaches the FAIL line is cleaned like the steps' other text. bash writes two things there: its notice for a child
# ended by a signal ("Killed", possibly another child's: the step's own status stands and the notice is dropped), and
# wait's complaint for a pid it does not know (status 127, "pid <pid> is not a child"): only a line that names the
# waited pid as a whole number means the step's status is lost; a 127 without one is the step's own (command not
# found). Only bash's two formats name it: "pid <pid> is not a child" and "<shell>: line <n>: <pid> <notice>"; digits
# elsewhere in a line (a line number, a path) never do. At most wait_err_lines reads of at most 1024 bytes each per
# wait: a writer that keeps the file growing (a step of the same account can reach the descriptor through /proc), with
# or without newlines, ends the gate instead of holding it in the loop. Two lines per running step are allowed beyond
# 20: after a mass cancel one wait may print a notice for each of them.
wait_err_lines=$(( 20 + 2 * jobs ))
wait_err=$(mktemp "$work/wait-err.XXXXXX")
exec {wait_err_w}>"$wait_err" {wait_err_r}<"$wait_err"
nap_fifo=$work/nap.$$
mkfifo -m 0600 "$nap_fifo"
exec {nap_fd}<>"$nap_fifo"
rm -f -- "$wait_err" "$nap_fifo"
collect() {  # record every step that has ended; 0 when there was one. Failures act after the whole batch.
  local pid i rc line="" said lines batch=() first=""
  for pid in "${!pid_index[@]}"; do step_ended "$pid" && batch+=("$pid"); done
  (( ${#batch[@]} > 0 )) || return 1
  for pid in "${batch[@]}"; do
    i=${pid_index[$pid]} rc=0
    wait "$pid" 2>&"$wait_err_w" || rc=$?
    said="" lines=0
    while IFS= read -r -n 1024 line <&"$wait_err_r" || [[ -n $line ]]; do
      lines=$((lines + 1))
      (( lines <= wait_err_lines )) || give_up "wait's error output after step $i keeps growing (more than $wait_err_lines lines)"
      [[ -n $said ]] || ! [[ $line =~ pid\ $pid\ is\ not\ a\ child || $line =~ ^[^:]*:\ line\ [0-9]+:\ $pid\  ]] \
        || said=$line
      line=""
    done
    if (( rc == 127 )) && [[ -n $said ]]; then
      give_up "lost the exit status of step $i: wait says '$(printf '%s' "$said" | LC_ALL=C tr -d '\000-\037\177' | cut -c1-200)'"
    fi
    unset 'pid_index[$pid]' 'started[$pid]'
    running=$((running - 1))
    secs[$i]=$(( $(us_now) - ${t0[$i]} ))
    summed=$((summed + secs[$i]))
    # Cancelled: only a step the gate sent TERM that ended by TERM or KILL (143, 137). Any other exit is its own
    # failure, printed with its output, whether or not another step failed first.
    if [[ $rc == 0 ]]; then st[$i]=ok
    elif [[ -n ${termed[$i]:-} ]] && (( rc == 143 || rc == 137 )); then st[$i]=cancelled rcs[$i]=$rc
    else st[$i]=failed rcs[$i]=$rc; [[ -n $first ]] && (( first < i )) || first=$i
    fi
  done
  # Every step of the batch is classified before any is stopped: a step that failed on its own in the same instant as
  # another is never called cancelled. The first failure is the batch's lowest step, in the plan's order.
  if [[ -n $first && -z $failed_at ]]; then failed_at=$first; stop_running; fi
  flush
  return 0
}
reap() {  # until at least one running step has ended
  until collect; do check_signal; read -r -t 0.05 -u "$nap_fd" _ || true; done
  check_signal
}
# INT and TERM are only recorded by their traps and acted on here, at the loop's points (every nap, every launch
# decision, before the result): a trap that ran inside `read -t` would be cut short when the read's timeout fires.
pending_signal=""
check_signal() { [[ -z $pending_signal ]] || on_signal "$pending_signal"; }

launch() {  # launch <row>: start the step in the background, its own process group when steps overlap
  local p=$1 i=${r_index[$1]} log
  log=$(log_of "$i")
  t0[$i]=$(us_now) st[$i]=running
  # A signal between the fork and pid_index below: on_signal finds the new step through $! (changed since here).
  bang_before=${!:-} launching=$i
  if [[ ${r_action[p]} == run ]]; then
    # The shell CI uses for `run:` with bash: bash --noprofile --norc -eo pipefail {0}.
    # The gate's own descriptors (wait's complaints, the nap FIFO) are closed first.
    (exec {wait_err_w}>&- {wait_err_r}<&- {nap_fd}<&-; cd "$co"
     exec "$plan_python" -I -B -c "$signal_reset" "${launcher[@]}" bash --noprofile --norc -eo pipefail "${r_detail[p]}"
    ) >"$log" 2>&1 </dev/null &
  else
    # The trusted harness indexes, then the candidate's docs-maps rewrites its blocks; the result is a patch.
    (exec {wait_err_w}>&- {wait_err_r}<&- {nap_fd}<&-; cd "$co"; "$plan_python" -I -B -c 'import sys; sys.path.insert(0, sys.argv[1]); from harness.cli import main
sys.exit(main(["docs", "index"]))' "$harness_dir" && make -s --no-print-directory docs-maps) >"$log" 2>&1 </dev/null &
  fi
  # A pid still recorded for a step that was not collected: two steps under one pid cannot be told apart.
  [[ -z ${pid_index[$!]+set} ]] || give_up "step $i was started under the pid of step ${pid_index[$!]}, which is not collected yet"
  pid_index[$!]=$i launching=""
  # Its parent (the gate) and start time identify it (a pid can be reused once it has ended); a step already gone, or
  # one whose entry could not be read, is settled by step_ended.
  proc_start "$!"
  started[$!]=""
  [[ -z $REPLY || ${REPLY#* } != "$$:"* ]] || started[$!]=${REPLY#* }
  running=$((running + 1))
}
stop_running() {  # after a failure: TERM to every running step's process group, KILL after the grace period
  local pid groups=()
  stop_at=$(us_now)
  for pid in "${!pid_index[@]}"; do
    kill -TERM -- "-$pid" 2>/dev/null || kill -TERM "$pid" 2>/dev/null || true
    groups+=("-$pid") stop_groups+=("$pid") termed[${pid_index[$pid]}]=1
  done
  (( ${#groups[@]} == 0 )) && return 0
  # A leader that ignores TERM would block the reap loop: the watchdog KILLs the groups when the grace period ends.
  # Only groups still alive: a group id whose processes are all gone may name another group by then.
  # Stopped itself (TERM), it ends its sleep too: no sleep of the gate outlives it.
  (trap 'kill "$nap" 2>/dev/null; exit 0' TERM; sleep "$stop_grace" & nap=$!; wait "$nap"
   for g in "${groups[@]}"; do kill -0 -- "$g" && kill -KILL -- "$g"; done) </dev/null >/dev/null 2>&1 &
  watchdog=$!
  # The watchdog is the gate's child too: under the pid of a step not collected yet, wait would take its status for
  # the step's (as launch refuses for a step).
  [[ -z ${pid_index[$watchdog]+set} ]] \
    || give_up "the watchdog was started under the pid of step ${pid_index[$watchdog]}, which is not collected yet"
  proc_start "$watchdog"
  watchdog_started=${REPLY#* }
}
# Alive: a process of the group that is not a zombie. Where the first process of the PID namespace reaps nothing (a CI
# job container), a killed orphan stays a zombie for good and kill -0 still finds its group: the gate would wait out
# the whole grace period for processes that are already dead.
group_alive() {
  local f rest state pgrp
  kill -0 -- "-$1" 2>/dev/null || return 1
  for f in /proc/[0-9]*/stat; do
    # read, never $(<file): bash 5.2 ends the whole shell (status 1, here silently) when $(<file) cannot open its
    # file, also inside a condition; a process that ended since the glob is the ordinary case on a busy host.
    rest=""
    { IFS= read -r -d '' rest < "$f" || [[ -n $rest ]]; } 2>/dev/null || continue
    rest=${rest##*) }                           # after the command name (spaces, newlines): state ppid pgrp ...
    read -r -d '' state _ pgrp _ <<<"$rest" || true
    if [[ $pgrp == "$1" && $state != Z ]]; then return 0; fi
  done
  return 1
}
groups_alive() { local g; for g in "${stop_groups[@]}"; do group_alive "$g" && return 0; done; return 1; }
kill_stopped() {  # the rest of the grace period for the stopped groups, then KILL to every one still alive
  local g deadline=$(( stop_at + stop_grace * 1000000 ))
  (( ${#stop_groups[@]} > 0 )) || return 0
  while groups_alive && (( $(us_now) < deadline )); do check_signal; sleep 0.1; done
  for g in "${stop_groups[@]}"; do kill -0 -- "-$g" 2>/dev/null && { kill -KILL -- "-$g" 2>/dev/null || true; }; done
  return 0
}
stop_everything() {  # every running step's process group: TERM, KILL when the grace period ends; then the watchdog
  local pid pids=("${!pid_index[@]}")
  [[ -z $launching || ${!:-} == "$bang_before" ]] || pids+=("$!")  # started, not recorded yet
  # Groups stopped after a failure already had their TERM: the signal ends their grace period now.
  for pid in "${stop_groups[@]}"; do kill -0 -- "-$pid" 2>/dev/null && { kill -KILL -- "-$pid" 2>/dev/null || true; }; done
  if (( ${#pids[@]} > 0 )); then
    stop_at=$(us_now)
    for pid in "${pids[@]}"; do
      kill -TERM -- "-$pid" 2>/dev/null || kill -TERM "$pid" 2>/dev/null || true
      stop_groups+=("$pid")
    done
  fi
  # Also when every leader is already reaped (a signal during the wait after a failure): every stopped group still gets
  # KILL (above, or when its grace period ends) before the watchdog that would have sent it is stopped.
  kill_stopped
  stop_watchdog
}
give_up() {  # give_up <message>: the gate cannot go on while steps run: stop them all, then fail
  trap '' INT TERM
  pending_signal=""
  stop_everything
  fail "$1"
}
on_signal() {  # INT or TERM to the gate: stop every running step (its process group), then exit
  trap '' INT TERM
  pending_signal=""
  stop_everything
  echo "merge-gate: interrupted ($1): the running steps were stopped; candidate $sha NOT validated; work directory kept: $work"
  if [[ $1 == INT ]]; then exit 130; fi
  exit 143
}
flush() {  # print every result that is final, in the plan's order, up to the first one that is not
  local i action label detail log n
  while (( next < nrows )); do
    i=${r_index[next]} action=${r_action[next]} label=${r_label[next]} detail=${r_detail[next]}
    log=$(log_of "$i")
    case ${st[$i]:-} in
      skip) printf 'merge-gate: skip %2d/%d %s (%s)\n' "$i" "$steps" "$label" "$detail" ;;
      failed)
        printf 'merge-gate: FAIL step %d/%d %s (exit %d, %ss)\n' "$i" "$steps" "$label" "${rcs[$i]}" "$(fmt_secs "${secs[$i]}")"
        echo "merge-gate: --- last $tail_lines lines of its output ---"
        tail -n "$tail_lines" "$log" | sed 's/^/  | /'
        echo "merge-gate: --- end of output; full log: $log ---" ;;
      cancelled) printf 'merge-gate: cancel %2d/%d %s (stopped after %ss: step %d failed)\n' "$i" "$steps" "$label" \
                   "$(fmt_secs "${secs[$i]}")" "$failed_at" ;;
      notrun) printf 'merge-gate: cancel %2d/%d %s (not started: step %d failed)\n' "$i" "$steps" "$label" "$failed_at" ;;
      ok)
        [[ $action == maps ]] || ran=$((ran + 1))
        printf 'merge-gate: ok   %2d/%d %s (%ss)\n' "$i" "$steps" "$label" "$(fmt_secs "${secs[$i]}")"
        # A test case that skipped itself here (no loopback in the steps unit, a missing tool) says so with a line that
        # starts with SKIPPED ("SKIPPED name: why", "SKIPPED: why", indented or not): counted into the PASS line and
        # named, control characters out, the first $skip_names of a step each, then one skipped-more line with the
        # rest's count. lead-integrate.sh checks that the names and the counts add up to cases_skipped and records them.
        n=$(grep -acE "$skip_re" "$log" || true)
        if (( n > 0 )); then
          cases_skipped=$((cases_skipped + n))
          grep -aE "$skip_re" "$log" | head -n "$skip_names" | LC_ALL=C tr -d '\000-\011\013-\037\177' \
            | sed 's/^[[:space:]]*//' | cut -c1-200 | sed "s/^/merge-gate: skipped-case $i | /"
          (( n <= skip_names )) || echo "merge-gate: skipped-more $i $((n - skip_names))"
        fi
        # The generated-docs step is a barrier: nothing else runs while its patch is taken.
        if [[ $action == maps ]] && stale_patch > "$work/maps.patch"; then
          echo "merge-gate: the generated docs are stale; patch for lead-integrate.sh ($detail):"
          sed 's/^/merge-gate: maps-patch | /' "$work/maps.patch"
          echo "merge-gate: MAPS-STALE sha=$sha tree=$tree"
          cleanup
          exit 3
        fi ;;
      *) break ;;
    esac
    next=$((next + 1))
  done
}

trap 'pending_signal=INT' INT
trap 'pending_signal=TERM' TERM
barrier() { [[ ${r_action[$1]} != run || -z ${concurrent[${r_index[$1]}]:-} ]] || (( jobs == 1 )); }
for ((p = 0; p < nrows; p++)); do
  [[ -z $failed_at ]] || break
  if [[ ${r_action[p]} == skip ]]; then
    st[${r_index[p]}]=skip skipped=$((skipped + 1))
    flush
    continue
  fi
  # Whatever ended meanwhile is recorded before a launch decides on a free slot (and a failure stops the launches).
  check_signal
  collect || true
  if barrier "$p"; then
    while (( running > 0 )); do reap; done
  else
    while (( running >= jobs )); do reap; done
  fi
  [[ -z $failed_at ]] || break
  launch "$p"
  if barrier "$p"; then
    while (( running > 0 )); do reap; done
  fi
done
while (( running > 0 )); do reap; done
check_signal
kill_stopped
[[ -z $watchdog ]] || { stop_watchdog; wait "$watchdog" 2>/dev/null || true; }
trap - INT TERM
check_signal  # one that came after the last check, before its trap was removed
if [[ -n $failed_at ]]; then
  for ((p = 0; p < nrows; p++)); do
    i=${r_index[p]}
    [[ -n ${st[$i]:-} ]] && continue
    if [[ ${r_action[p]} == skip ]]; then st[$i]=skip; else st[$i]=notrun; fi
  done
fi
flush
wall=$(( $(us_now) - gate_start ))
# MemoryHigh throttles without killing, and the unit is collected before the lead could read its memory.events: the
# gate reads its own cgroup's counters here (in the steps unit, the unit's cgroup). high > 0: the steps were throttled.
memory_events() {
  local path file key value high="" max=""
  path=$(sed -n 's/^0:://p' /proc/self/cgroup 2>/dev/null | head -n 1)
  file=${MERGE_GATE_CGROUP_ROOT:-/sys/fs/cgroup}$path/memory.events
  if [[ -n $path && -r $file ]]; then
    while read -r key value; do
      case $key in high) high=$value ;; max) max=$value ;; esac
    done < "$file"
  fi
  if [[ $high =~ ^[0-9]+$ && $max =~ ^[0-9]+$ ]]; then echo "memory_high=$high memory_max=$max"
  else echo "memory_events=unavailable"; fi
}
# Before the result line: nothing of the gate's may follow it (lead-integrate.sh refuses a gate line after it).
echo "merge-gate: timing steps=$(fmt_secs "$wall")s summed=$(fmt_secs "$summed")s jobs=$jobs concurrent=${#concurrent[@]} $(memory_events)"
if [[ -n $failed_at ]]; then
  echo "merge-gate: candidate $sha tree $tree NOT validated; work directory kept: $work"
  exit 1
fi

[[ $ran -gt 0 ]] || fail "no step ran"
[[ $((ran + skipped)) == "$total" ]] || fail "ran ($ran) + skipped ($skipped) != total ($total)"
echo "merge-gate: PASS sha=$sha tree=$tree ran=$ran skipped=$skipped cases_skipped=$cases_skipped total=$total tools=$tools_state base=$base_sha plan=$plan_source"
if [[ ${MERGE_GATE_KEEP:-} == 1 ]]; then echo "merge-gate: work directory kept: $work"; else cleanup; fi
