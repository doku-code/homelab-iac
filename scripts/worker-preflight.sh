#!/usr/bin/env bash
# worker-preflight.sh [--base <ref>] [--full] [<ref>]: before "Review requested", a worker runs, in its own clone and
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
#     (indexes included), scripts/check-quality.py;
#   - with --full, the whole gate in its local mode (scripts/merge-gate.sh, MERGE_GATE_TOOLS=none) on that checkout,
#     which needs the CI tools on PATH and takes as long as the gate.
# Never while a merge-gate-* unit is active on this host (exit 4: a second heavy validation beside the gate's would
# slow both and race for the same CPUs); never as root; no sudo, no network credential, no account but the caller's.
#
# Output: one line per test and check ("ok", "FAIL", with the tail of a failure's output), then one of
#   preflight: PASS sha=<12> base=<12> tests=<n> checks=<n> full=<yes|no> umask=077 tmp=setgid checkout=clean[ inherited=<names>]
#   preflight: FAIL sha=<12> base=<12> failed=<names>[ inherited=<names>]                              (exit 1)
# The worker quotes the result line in its review request (docs/guides/agent-worker-rules.md). Usage errors exit 2.
#
# Environment: PREFLIGHT_PYTHON (default <clone>/.venv/bin/python), PREFLIGHT_HARNESS (<clone>/.venv/bin/harness),
# PREFLIGHT_SYSTEMCTL (systemctl; the offline tests' stub), PREFLIGHT_TEST_TIMEOUT (seconds per test, 900),
# PREFLIGHT_TAIL (lines of a failure's output, 30), PREFLIGHT_KEEP=1 (keep the work directory).
set -euo pipefail
die() { echo "preflight: $*" >&2; exit 2; }

base=base/main ref="" full=no
while (( $# )); do
  case $1 in
    --base) [[ $# -ge 2 ]] || die "--base needs a ref"; base=$2; shift 2 ;;
    --full) full=yes; shift ;;
    -h|--help) sed -n '2,/^set -euo/p' "$0" | sed '$d; s/^# \{0,1\}//'; exit 0 ;;
    -*) die "unknown option '$1'" ;;
    *) [[ -z $ref ]] || die "one candidate ref only"; ref=$1; shift ;;
  esac
done
ref=${ref:-HEAD}
(( EUID != 0 )) || die "not as root: the worker runs it as itself"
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

# Not beside a running gate. A listing that fails stops here too: unknown is not idle.
units=$("${PREFLIGHT_SYSTEMCTL:-systemctl}" list-units --plain --no-legend --type=service --state=active 'merge-gate-*' 2>/dev/null) \
  || die "could not list the merge-gate units (systemctl list-units failed): not started"
units=$(awk 'NF { print $1 }' <<<"$units")
if [[ -n $units ]]; then
  echo "preflight: a merge gate is running on this host ($(paste -sd ' ' <<<"$units")): not started; run it again when the gate has finished" >&2
  exit 4
fi

umask 077
parent=$(mktemp -d "${TMPDIR:-/tmp}/preflight.XXXXXX")
cleanup() { [[ ${PREFLIGHT_KEEP:-} == 1 ]] && echo "preflight: kept $parent" >&2 || rm -rf -- "$parent"; }
trap cleanup EXIT
chmod 2700 -- "$parent"
[[ $(stat -c %a -- "$parent") == 2700 ]] || die "could not set the setgid bit on $parent (mode $(stat -c %a -- "$parent"))"

# The clean checkout: a clone of the candidate's history (HEAD and the branches), the commit checked out detached.
co=$parent/checkout
git clone --quiet --no-hardlinks --no-checkout -- "$repo" "$co" || die "could not clone $repo"
git -C "$co" cat-file -e "$sha^{commit}" 2>/dev/null || die "$ref ($sha) is on no branch of the clone and not its HEAD: commit it on your branch"
git -C "$co" -c advice.detachedHead=false checkout --quiet --detach "$sha"
[[ ! -e $repo/.venv ]] || { ln -s -- "$repo/.venv" "$co/.venv"; echo "/.venv" >> "$co/.git/info/exclude"; }

# The tests: changed ones, and those that name a changed path.
mapfile -t changed < <(git -C "$repo" diff --name-only --no-renames "$base_sha" "$sha")
declare -A pick=()
for path in "${changed[@]}"; do
  [[ $path =~ ^tests/[A-Za-z0-9_.-]+\.py$ && -f $co/$path ]] && pick[$path]=1
done
for test in "$co"/tests/*.py; do
  [[ -f $test ]] || continue
  rel=tests/${test##*/}
  [[ -n ${pick[$rel]:-} ]] && continue
  for path in "${changed[@]}"; do
    [[ $path == "$rel" || $path == tests/fixtures/* ]] && continue
    if grep -qF -- "$path" "$test"; then pick[$rel]=1; break; fi
  done
done
mapfile -t tests < <(printf '%s\n' "${!pick[@]}" | sed '/^$/d' | sort)

failed=() inherited=() ran=0 checks=0
attempt() {  # attempt <directory> <command...>: there, with a temporary directory of its own below the setgid parent
  local dir=$1 tmp; shift
  tmp=$(mktemp -d "$parent/tmp.XXXXXX") log=$(mktemp "$parent/log.XXXXXX") rc=0 start=$SECONDS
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
      git -C "$co" worktree add --quiet --detach "$base_co" "$base_sha" >/dev/null 2>&1 || die "could not check out the base $base_sha"
      [[ ! -e $repo/.venv ]] || ln -s -- "$repo/.venv" "$base_co/.venv"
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
if [[ $full == yes ]]; then
  run "merge-gate (local, tools unverified)" env MERGE_GATE_TMPDIR="$parent" MERGE_GATE_TOOLS=none scripts/merge-gate.sh . HEAD
  checks=$(( checks + 1 ))
fi

short=$(git -C "$repo" rev-parse --short=12 "$sha") short_base=$(git -C "$repo" rev-parse --short=12 "$base_sha")
names() { local IFS=,; echo "$*" | tr ' ' '_'; }
also=""
(( ${#inherited[@]} == 0 )) || also=" inherited=$(names "${inherited[@]}")"
if (( ${#failed[@]} )); then
  echo "preflight: FAIL sha=$short base=$short_base failed=$(names "${failed[@]}")$also"
  exit 1
fi
echo "preflight: PASS sha=$short base=$short_base tests=$ran checks=$checks full=$full umask=077 tmp=setgid checkout=clean$also"
