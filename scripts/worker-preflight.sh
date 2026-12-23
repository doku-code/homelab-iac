#!/usr/bin/env bash
# worker-preflight.sh [--base <ref>] [<ref>]: before "Review requested", a worker runs, in its own clone and
# without any credential, what the merge gate would find from the environment alone (#689, decision #680 A: two of the
# three gate runs of #643 failed on a umask and a setgid parent that a worker's shell does not have).
#
# The candidate is <ref> (default HEAD), compared with --base (default base/main, the lead's main as `sync` brings it).
# Everything runs under the gate's conditions that differ from a worker's shell:
#   - umask 077 (the gate's units: UMask=0077);
#   - TMPDIR below a setgid directory (the gate's run directories carry the setgid bit, and a directory made below one
#     inherits it: a mode reads 2700, not 700);
#   - a clean checkout of the candidate commit in that directory (nothing uncommitted, nothing untracked, no build
#     output of the working tree); the clone's .venv is linked in, so the tests find the same tools.
# What runs there:
#   - the changed test files: each tests/<name>.py the candidate changes, and each one that names a changed path
#     literally (scripts/agent-worker.sh is named by tests/agent-worker.py), every one with its own temporary directory;
#     one that fails and that the candidate does not change runs again at the base under the same conditions: failing
#     there too, it is inherited (a tool or package the clone lacks and the gate has, or main's own failure), named on
#     the result line and not counted; the gate still runs it;
#   - the checks of the gate that need no secret and are cheap: `git diff --check <base> <candidate>`, `harness check`
#     (indexes included), scripts/check-quality.py.
# Changed paths select tests by their path, and a changed Python module of scripts/ or tests/fixtures/ also by its
# module name (a test that loads it by name).
# It is not the gate and stands for no gate result: the candidate's own copy of this script runs, so it is the worker's
# check, never the lead's.
#
# Who: only the worker account (claude-worker; exit 2 for any other caller, root included). The candidate's tests run
# with the caller's reach: the lead never runs it on a candidate (review 1 of #689). No sudo, no network credential.
# Never beside a merge gate: a merge-gate-* unit in any state but inactive or failed (starting and stopping included)
# gives exit 4, a listing that fails exit 2 (unknown is not idle; report it, do not work around it). The check covers
# the moment of start only.
#
# Output: one line per test and check ("ok", "FAIL", with the tail of a failure's output), then one of
#   preflight: PASS sha=<12> base=<12> tests=<n> checks=<n> umask=077 tmp=setgid checkout=clean
#   preflight: PASS-INHERITED sha=<12> base=<12> tests=<n> checks=<n> umask=077 tmp=setgid checkout=clean inherited=<names>
#   preflight: FAIL sha=<12> base=<12> failed=<names>[ inherited=<names>]                              (exit 1)
#   preflight: ERROR <what failed>                                                                      (exit 3)
# PASS-INHERITED (exit 0) is never plain PASS: an inherited test exercises a changed path, and it did not run green
# here, so a regression could hide behind the base's failure. The worker quotes the result line in its review request
# as it is (docs/guides/agent-worker-rules.md). Usage errors and refusals exit 2, an unexpected failure of the
# preflight itself exits 3.
#
# Environment: PREFLIGHT_PYTHON (default <clone>/.venv/bin/python), PREFLIGHT_HARNESS (<clone>/.venv/bin/harness),
# PREFLIGHT_TEST_TIMEOUT (seconds per test, 900), PREFLIGHT_TAIL (lines of a failure's output, 30), PREFLIGHT_KEEP=1
# (keep the work directory).
set -Eeuo pipefail
# The only account that runs it (agent-worker.sh's AGENT_WORKER_USER default). The offline test rewrites this line in
# its own copy; nothing at run time changes it.
worker_account=claude-worker
die() { echo "preflight: $*" >&2; exit 2; }
# Anything that fails unexpectedly (set -e) says so and exits 3, never 1 like a FAIL without a result line.
trap 'rc=$?; trap - ERR; echo "preflight: ERROR line $LINENO: $BASH_COMMAND (exit $rc)" >&2; exit 3' ERR
error() { trap - ERR; echo "preflight: ERROR $*" >&2; exit 3; }

base=base/main ref=""
while (( $# )); do
  case $1 in
    --base) [[ $# -ge 2 ]] || die "--base needs a ref"; base=$2; shift 2 ;;
    -h|--help) sed -n '2,/^set -euo/p' "$0" | sed '$d; s/^# \{0,1\}//'; exit 0 ;;
    -*) die "unknown option '$1'" ;;
    *) [[ -z $ref ]] || die "one candidate ref only"; ref=$1; shift ;;
  esac
done
ref=${ref:-HEAD}
(( EUID != 0 )) || die "not as root: the worker runs it as itself"
caller=$(id -un) || error "id -un failed"
[[ $caller == "$worker_account" ]] \
  || die "only the worker account $worker_account runs it ($caller is not): the candidate's tests run with the caller's reach, and the lead never runs it on a candidate"
repo=$(git rev-parse --show-toplevel 2>/dev/null) || die "not inside a git checkout"
sha=$(git -C "$repo" rev-parse --verify --quiet "$ref^{commit}") || die "no commit $ref"
base_tip=$(git -C "$repo" rev-parse --verify --quiet "$base^{commit}") || die "no base $base (agent-worker.sh sync brings base/main)"
base_sha=$(git -C "$repo" merge-base "$base_tip" "$sha") || die "$ref and $base share no history"
python=${PREFLIGHT_PYTHON:-$repo/.venv/bin/python}
harness=${PREFLIGHT_HARNESS:-$repo/.venv/bin/harness}
[[ -x $python ]] || die "no interpreter $python (the clone's .venv: make setup-controller)"
[[ -x $harness ]] || die "no harness $harness (the clone's .venv: pip install -r requirements-agents.txt)"
timeout_s=${PREFLIGHT_TEST_TIMEOUT:-900} tail_lines=${PREFLIGHT_TAIL:-30}
[[ $timeout_s =~ ^[1-9][0-9]*$ && $tail_lines =~ ^[1-9][0-9]*$ ]] || die "PREFLIGHT_TEST_TIMEOUT and PREFLIGHT_TAIL must be positive integers"

# Not beside a running gate: every merge-gate-* unit whatever its state, busy unless inactive or failed (activating and
# deactivating count). A listing that fails stops here too: unknown is not idle.
units=$(systemctl list-units --plain --no-legend --type=service --all 'merge-gate-*' 2>/dev/null) \
  || die "could not list the merge-gate units (systemctl list-units failed): not started; report it, do not work around it"
units=$(awk '{ sub(/^[^[:alnum:]]+[[:space:]]+/, "") } NF >= 3 && $3 != "inactive" && $3 != "failed" { print $1 "(" $3 ")" }' <<<"$units")
if [[ -n $units ]]; then
  echo "preflight: a merge gate is running on this host ($(paste -sd ' ' <<<"$units")): not started; run it again when the gate has finished" >&2
  exit 4
fi

umask 077
parent=$(mktemp -d "${TMPDIR:-/tmp}/preflight.XXXXXX")
# A test may leave a read-only directory behind: write permission back first, as merge-gate.sh does.
cleanup() {
  if [[ ${PREFLIGHT_KEEP:-} == 1 ]]; then echo "preflight: kept $parent" >&2
  else chmod -R u+w -- "$parent" 2>/dev/null || true; rm -rf -- "$parent" || true; fi
}
trap cleanup EXIT
chmod 2700 -- "$parent"
[[ $(stat -c %a -- "$parent") == 2700 ]] || die "could not set the setgid bit on $parent (mode $(stat -c %a -- "$parent"))"

# The clean checkout: a clone of the candidate's history (HEAD and the branches), the commit checked out detached.
co=$parent/checkout
git clone --quiet --no-hardlinks --no-checkout -- "$repo" "$co" || die "could not clone $repo"
git -C "$co" cat-file -e "$sha^{commit}" 2>/dev/null || die "$ref ($sha) is on no branch of the clone and not its HEAD: commit it on your branch"
git -C "$co" -c advice.detachedHead=false checkout --quiet --detach "$sha"
# link_venv <checkout>: the clone's .venv, linked in; a candidate that tracks .venv is said, not a silent abort.
link_venv() {
  [[ -e $repo/.venv ]] || return 0
  [[ ! -e $1/.venv && ! -L $1/.venv ]] || error "the commit checked out in $1 tracks .venv: remove it from the commit"
  ln -s -- "$repo/.venv" "$1/.venv" || error "could not link the clone's .venv into $1"
}
link_venv "$co"
echo "/.venv" >> "$co/.git/info/exclude"

# The tests: changed ones, those that name a changed path, and those that load a changed module of scripts/ or
# tests/fixtures/ by its name (the word, e.g. openproject_dispatch or scratch). Paths are read NUL-separated, so a
# name with any character is one path.
mapfile -d '' -t changed < <(git -C "$repo" diff -z --name-only --no-renames "$base_sha" "$sha")
declare -A pick=()
for path in "${changed[@]}"; do
  [[ $path =~ ^tests/[A-Za-z0-9_.-]+\.py$ && -f $co/$path ]] && pick[$path]=1
done
for test in "$co"/tests/*.py; do
  [[ -f $test ]] || continue
  rel=tests/${test##*/}
  [[ -n ${pick[$rel]:-} ]] && continue
  for path in "${changed[@]}"; do
    [[ $path == "$rel" ]] && continue
    if [[ $path != tests/fixtures/* ]] && grep -qF -- "$path" "$test"; then pick[$rel]=1; break; fi
    if [[ $path =~ ^(scripts|tests/fixtures)/([A-Za-z_][A-Za-z0-9_]*)\.py$ ]] && grep -qwF -- "${BASH_REMATCH[2]}" "$test"; then
      pick[$rel]=1; break
    fi
  done
done
mapfile -t tests < <(printf '%s\n' "${!pick[@]}" | sed '/^$/d' | sort)

failed=() inherited=() ran=0 checks=0
attempt() {  # attempt <directory> <command...>: there, with a temporary directory of its own below the setgid parent
  local dir=$1 tmp; shift
  # One assignment per substitution: on one line, only the last substitution's status would count.
  tmp=$(mktemp -d "$parent/tmp.XXXXXX") || error "could not create a temporary directory in $parent"
  log=$(mktemp "$parent/log.XXXXXX") || error "could not create a log file in $parent"
  rc=0 start=$SECONDS
  (cd "$dir" && TMPDIR=$tmp timeout -k 10 "$timeout_s" "$@") >"$log" 2>&1 || rc=$?
}
report() {  # report <label>: the line of the last attempt; on a failure its output tail
  if (( rc == 0 )); then
    echo "ok   $1 ($(( SECONDS - start ))s)"
    return 0
  fi
  echo "FAIL $1 (exit $rc$( (( rc == 124 )) && echo ", over ${timeout_s}s" ))"
  tail -n "$tail_lines" -- "$log" | sed 's/^/     | /'
  return 1
}
run() {  # run <label> <command...>: in the checkout of the candidate
  local label=$1; shift
  attempt "$co" "$@"
  report "$label" || failed+=("$label")
}
# A failing test the candidate does not change runs again at the base, under the same conditions: failing there too, it
# is inherited (the clone lacks a tool or package the gate has, or main fails it itself), not this change's: named on
# the result line, not counted. A test the candidate changes is always the candidate's.
base_co=""
test_run() {  # test_run <tests/x.py>
  local t=$1
  attempt "$co" "$python" "$t"
  report "$t" && return 0
  if git -C "$co" cat-file -e "$base_sha:$t" 2>/dev/null && git -C "$co" diff --quiet "$base_sha" "$sha" -- "$t"; then
    if [[ -z $base_co ]]; then
      base_co=$parent/base
      git -C "$co" worktree add --quiet --detach "$base_co" "$base_sha" >/dev/null 2>&1 || error "could not check out the base $base_sha"
      link_venv "$base_co"
    fi
    attempt "$base_co" "$python" "$t"
    if (( rc != 0 )); then
      echo "     also fails at the base $(git -C "$co" rev-parse --short=12 "$base_sha") (exit $rc): inherited, not this change's"
      inherited+=("$t")
      return 0
    fi
    echo "     passes at the base $(git -C "$co" rev-parse --short=12 "$base_sha"): this change's"
  fi
  failed+=("$t")
}
echo "preflight: candidate $(git -C "$repo" rev-parse --short=12 "$sha") base $(git -C "$repo" rev-parse --short=12 "$base_sha"): ${#changed[@]} changed path(s), ${#tests[@]} test file(s); umask 077, tmp below a setgid directory, clean checkout"
for t in "${tests[@]}"; do
  test_run "$t"
  ran=$(( ran + 1 ))
done
run "git diff --check" git -C "$repo" diff --check "$base_sha" "$sha"; checks=$(( checks + 1 ))
run "harness check" "$harness" check; checks=$(( checks + 1 ))
run "check-quality" "$python" scripts/check-quality.py; checks=$(( checks + 1 ))

short=$(git -C "$repo" rev-parse --short=12 "$sha")
short_base=$(git -C "$repo" rev-parse --short=12 "$base_sha")
names() { local IFS=,; echo "$*" | tr ' ' '_'; }
also=""
(( ${#inherited[@]} == 0 )) || also=" inherited=$(names "${inherited[@]}")"
if (( ${#failed[@]} )); then
  echo "preflight: FAIL sha=$short base=$short_base failed=$(names "${failed[@]}")$also"
  exit 1
fi
word=PASS
(( ${#inherited[@]} == 0 )) || word=PASS-INHERITED
echo "preflight: $word sha=$short base=$short_base tests=$ran checks=$checks umask=077 tmp=setgid checkout=clean$also"
