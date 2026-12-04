#!/usr/bin/env bash
# merge-gate.sh <git-dir> <ref>: validate one merge candidate with the complete CI suite (TASK-064).
#
# Checks out the exact commit <ref> of <git-dir> with its full history in a fresh directory, then runs every `run:`
# step of the workflows a push to main triggers (validate.yml, then harness-docs-validate.yml), in order, as the
# merge-gate-steps.py BESIDE THIS SCRIPT derives them from the candidate's own workflow YAML. Steps that only set up
# the CI machine are skipped (SKIPS there, keyed on the step's sha256); the tools they would install must be on PATH
# and, with MERGE_GATE_TOOLS, match the CI pins byte for byte. The first failing step stops the gate with its name
# and the tail of its output.
#
# lead-integrate.sh runs main's trusted copy of this script as the dedicated account claude-gate in a transient
# systemd unit (`systemd-run --wait --pipe ...`, a fixed environment); every option arrives as an Environment=:
#   MERGE_GATE_BASE              base commit (in <git-dir>) planned with the same parser; removed run steps refused
#   MERGE_GATE_ACCEPT_REMOVED=1  accept them (lead-integrate.sh --accept-removed-steps)
#   MERGE_GATE_TOOLS             root-owned tool directory to verify (ansible/roles/agent_worker); "none": skip
#                                the verification, the PASS line then says tools=unverified
#   MERGE_GATE_PYTHON            interpreter with PyYAML for the plan (default /usr/bin/python3; run with -I)
#   MERGE_GATE_CONTROLLER_PYTHON Python 3.14 for the controller venv (default <tools>/python/bin/python3.14)
#   MERGE_GATE_HARNESS           the trusted agent harness (main's tools/agent-harness) for `harness docs index`;
#                                default: the candidate's own copy (local use only)
#   MERGE_GATE_TMPDIR            parent of the work directory; MERGE_GATE_TAIL lines of output on failure (40);
#   MERGE_GATE_KEEP=1            keep the work directory after a pass (always kept after a failure)
#
# Output: "merge-gate: candidate <sha> tree <tree>" first; last, one of
#   merge-gate: PASS sha=<sha> tree=<tree> ran=<n> skipped=<n> total=<n> tools=<verified|unverified> base=<sha|none>
#   (ran/skipped/total count the workflows' steps; the gate's own generated-docs step is not among them)
#   merge-gate: FAIL step <n>/<total> <workflow>: <name> ...         (exit 1, with the output tail)
#   merge-gate: MAPS-STALE sha=<sha> tree=<tree> (exit 3; the patch as "merge-gate: maps-patch | " lines before it)
set -euo pipefail
[[ -z ${HOME:-} || -d $HOME ]] || mkdir -p -- "$HOME"

die() { echo "merge-gate: $*" >&2; exit 2; }
[[ $# -eq 2 ]] || die "usage: merge-gate.sh <git-dir> <ref>"
src=$1 ref=$2
[[ -d $src ]] || die "$src is not a directory"
plan_python=${MERGE_GATE_PYTHON:-/usr/bin/python3}
tail_lines=${MERGE_GATE_TAIL:-40}
tools_dir=${MERGE_GATE_TOOLS:-none}
base_ref=${MERGE_GATE_BASE:-}
steps_parser=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/merge-gate-steps.py
[[ -f $steps_parser ]] || die "$steps_parser missing: the gate needs its own step parser beside it"
harness_dir=${MERGE_GATE_HARNESS:-}

parent=${MERGE_GATE_TMPDIR:-${TMPDIR:-/tmp}}
work=$(mktemp -d "$parent/merge-gate.XXXXXX")
co=$work/checkout
mkdir -p "$work/tmp" "$work/logs"
cleanup() { chmod -R u+w "$work" 2>/dev/null || true; rm -rf "$work"; }
fail() { echo "merge-gate: FAIL: $*"; echo "merge-gate: work directory kept: $work"; exit 1; }

# A fresh repository and a fetch of exactly <ref>: no state from an earlier run, full history for the secret scan.
git init -q "$co"
git -C "$co" fetch -q --no-tags "$src" "$ref" || { cleanup; die "cannot fetch '$ref' from $src"; }
git -C "$co" checkout -q --detach FETCH_HEAD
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

# Tools: the role's verified copies first on PATH, its Python last: `python3` stays the distribution's, as in CI
# (the docs workflow builds its venv with it); the controller step gets the pinned one by name.
if [[ $tools_dir != none ]]; then
  "$plan_python" -I "$steps_parser" --check-tools "$tools_dir" > "$work/logs/tools.log" 2>&1 \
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
# Steps' mktemp and the docs workflow's harness venv stay in the gate's directory, not the shared /tmp.
MERGE_GATE_TMP=$work/tmp TMPDIR=$work/tmp
export PATH MERGE_GATE_CONTROLLER_PYTHON MERGE_GATE_TMP TMPDIR

# The plan of the candidate, compared with the base's when there is one.
plan_args=(--root "$co" --emit "$work/plan")
base_sha=none
if [[ -n $base_ref ]]; then
  git -C "$co" fetch -q --no-tags "$src" "$base_ref" || fail "cannot fetch the base '$base_ref'"
  base_sha=$(git -C "$co" rev-parse FETCH_HEAD)
  mkdir -p "$work/base"
  git -C "$co" archive "$base_sha" .forgejo/workflows | tar -x -C "$work/base"
  plan_args+=(--base-root "$work/base")
  [[ ${MERGE_GATE_ACCEPT_REMOVED:-0} == 1 ]] && plan_args+=(--accept-removed)
  echo "merge-gate: base $base_sha"
fi
if ! "$plan_python" -I "$steps_parser" "${plan_args[@]}" >"$work/logs/plan.log" 2>&1; then
  cat "$work/logs/plan.log"
  fail "cannot derive an acceptable plan from the workflows"
fi
cat "$work/logs/plan.log"

# Every tool a skipped step stands for must be there before anything runs.
missing=0
while IFS=$'\t' read -r _ action label tool; do
  [[ $action == require ]] || continue
  if [[ $tool == \$* ]]; then var=${tool#\$}; found=${!var:-}; [[ -n $found && -x $found ]] || found=""
  else found=$(command -v "$tool" || true); fi
  [[ -n $found ]] || { echo "merge-gate: missing tool '$tool' (stands in for the skipped step $label)"; missing=1; }
done < "$work/plan/plan.tsv"
[[ $missing == 0 ]] || fail "tools missing; nothing was run"

total=$(awk -F'\t' '$2 == "run" || $2 == "skip" { print $1 }' "$work/plan/plan.tsv" | sort -un | wc -l)
steps=$(cut -f1 "$work/plan/plan.tsv" | sort -un | wc -l)
ran=0 skipped=0
while IFS=$'\t' read -r index action label detail; do
  case $action in
    skip) skipped=$((skipped + 1)); printf 'merge-gate: skip %2d/%d %s (%s)\n' "$index" "$steps" "$label" "$detail" ;;
    run|maps)
      log=$work/logs/$(printf '%03d' "$index").log
      start=$SECONDS
      if [[ $action == run ]]; then
        # The shell CI uses for `run:` with bash: bash --noprofile --norc -eo pipefail {0}.
        (cd "$co" && bash --noprofile --norc -eo pipefail "$detail") >"$log" 2>&1 </dev/null && rc=0 || rc=$?
      else
        # The trusted harness indexes, then the candidate's docs-maps rewrites its blocks; the result is a patch.
        (cd "$co" && "$plan_python" -I -B -c 'import sys; sys.path.insert(0, sys.argv[1]); from harness.cli import main
sys.exit(main(["docs", "index"]))' "$harness_dir" && make -s --no-print-directory docs-maps) >"$log" 2>&1 </dev/null && rc=0 || rc=$?
      fi
      if [[ $rc != 0 ]]; then
        printf 'merge-gate: FAIL step %d/%d %s (exit %d, %ds)\n' "$index" "$steps" "$label" "$rc" "$((SECONDS - start))"
        echo "merge-gate: --- last $tail_lines lines of its output ---"
        tail -n "$tail_lines" "$log" | sed 's/^/  | /'
        echo "merge-gate: --- end of output; full log: $log ---"
        echo "merge-gate: candidate $sha tree $tree NOT validated; work directory kept: $work"
        exit 1
      fi
      [[ $action == maps ]] || ran=$((ran + 1))
      printf 'merge-gate: ok   %2d/%d %s (%ds)\n' "$index" "$steps" "$label" "$((SECONDS - start))"
      if [[ $action == maps && -n $(git -C "$co" status --porcelain) ]]; then
        git -C "$co" add -A
        echo "merge-gate: the generated docs are stale; patch for lead-integrate.sh (allowed paths: $detail):"
        git -C "$co" diff --cached --binary | sed 's/^/merge-gate: maps-patch | /'
        echo "merge-gate: MAPS-STALE sha=$sha tree=$tree"
        cleanup
        exit 3
      fi ;;
  esac
done < "$work/plan/plan.tsv"

[[ $ran -gt 0 ]] || fail "no step ran"
[[ $((ran + skipped)) == "$total" ]] || fail "ran ($ran) + skipped ($skipped) != total ($total)"
echo "merge-gate: PASS sha=$sha tree=$tree ran=$ran skipped=$skipped total=$total tools=$tools_state base=$base_sha"
if [[ ${MERGE_GATE_KEEP:-} == 1 ]]; then echo "merge-gate: work directory kept: $work"; else cleanup; fi
