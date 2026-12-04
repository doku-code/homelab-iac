#!/usr/bin/env bash
# merge-gate.sh <git-dir> <ref>: validate one merge candidate with the complete CI suite (TASK-064).
#
# Checks out the exact commit <ref> of <git-dir> (a repository path or bare repository) with its full history in a
# fresh directory, then runs every `run:` step of the workflows a push to main triggers (validate.yml, then
# harness-docs-validate.yml), in order, as the merge-gate-steps.py beside this script derives them from the
# candidate's own workflow YAML. The gate code is the caller's choice: scripts/lead-integrate.sh runs the trusted copy
# from origin/main, so a candidate is never validated only by its own (possibly weakened) gate.
# Steps that only set up the CI machine are skipped with their reason (SKIPS there); the tools they would install
# must be on PATH. The first failing step stops the gate with its name and the tail of its output.
#
# Needs no credentials; meant to run as claude-worker (scripts/lead-integrate.sh runs it with sudo -n -u). Like
# CI, it downloads the pinned public packages, tools and collection release anonymously.
#
# Environment: MERGE_GATE_PYTHON (interpreter with PyYAML for the plan, default /usr/bin/python3),
# MERGE_GATE_CONTROLLER_PYTHON (default python3.14), MERGE_GATE_GITLEAKS (default /srv/agent-work/.gitleaks),
# MERGE_GATE_TMPDIR (parent of the work directory), MERGE_GATE_TAIL (lines of output on failure, default 40),
# MERGE_GATE_KEEP=1 (keep the work directory after a pass; it is always kept after a failure).
#
# Output: "merge-gate: candidate <sha> tree <tree>" first; "merge-gate: PASS sha=<sha> tree=<tree> ..." last on
# success, "merge-gate: FAIL step <n>/<total> <workflow>: <name> ..." and the output tail on failure (exit 1).
set -euo pipefail

die() { echo "merge-gate: $*" >&2; exit 2; }
[[ $# -eq 2 ]] || die "usage: merge-gate.sh <git-dir> <ref>"
src=$1 ref=$2
[[ -d $src ]] || die "$src is not a directory"
plan_python=${MERGE_GATE_PYTHON:-/usr/bin/python3}
tail_lines=${MERGE_GATE_TAIL:-40}

parent=${MERGE_GATE_TMPDIR:-${TMPDIR:-/tmp}}
work=$(mktemp -d "$parent/merge-gate.XXXXXX")
co=$work/checkout
mkdir -p "$work/tmp" "$work/bin" "$work/logs"
cleanup() { chmod -R u+w "$work" 2>/dev/null || true; rm -rf "$work"; }

# A fresh repository and a fetch of exactly <ref>: no state from an earlier run, full history for the secret scan.
git init -q "$co"
git -C "$co" fetch -q --no-tags "$src" "$ref" || { cleanup; die "cannot fetch '$ref' from $src"; }
git -C "$co" checkout -q --detach FETCH_HEAD
sha=$(git -C "$co" rev-parse HEAD)
tree=$(git -C "$co" rev-parse 'HEAD^{tree}')
echo "merge-gate: candidate $sha tree $tree"
git -C "$co" log -1 --format='merge-gate: %s' HEAD

# Tools that the skipped CI steps would have installed.
# Tests that isolate HOME break mise shims (no config found): put the tools' real directories first.
if command -v mise >/dev/null; then
  for tool in terraform opentofu kubectl; do
    d=$(mise where "$tool" 2>/dev/null) || continue
    for b in "$d/bin" "$d"; do [[ -x $b/${tool/opentofu/tofu} ]] && { PATH="$b:$PATH"; break; }; done
  done
fi
if ! command -v gitleaks >/dev/null && [[ -x ${MERGE_GATE_GITLEAKS:-/srv/agent-work/.gitleaks} ]]; then
  ln -s "${MERGE_GATE_GITLEAKS:-/srv/agent-work/.gitleaks}" "$work/bin/gitleaks"
fi
if ! command -v docker-compose >/dev/null && docker compose version >/dev/null 2>&1; then
  printf '#!/bin/sh\nexec docker compose "$@"\n' > "$work/bin/docker-compose"; chmod +x "$work/bin/docker-compose"
fi
PATH="$work/bin:$PATH"
MERGE_GATE_CONTROLLER_PYTHON=${MERGE_GATE_CONTROLLER_PYTHON:-$(command -v python3.14 || true)}
# Steps' mktemp and the docs workflow's harness venv stay in the gate's directory, not the shared /tmp.
MERGE_GATE_TMP=$work/tmp TMPDIR=$work/tmp
export PATH MERGE_GATE_CONTROLLER_PYTHON MERGE_GATE_TMP TMPDIR

steps_parser=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/merge-gate-steps.py
[[ -f $steps_parser ]] || { cleanup; die "$steps_parser missing: the gate needs its own step parser beside it"; }
echo "merge-gate: gate code $(dirname "$steps_parser")"
if ! "$plan_python" "$steps_parser" --root "$co" --emit "$work/plan" >"$work/logs/plan.log" 2>&1; then
  echo "merge-gate: FAIL: cannot derive the steps from the workflows" >&2
  cat "$work/logs/plan.log" >&2
  echo "merge-gate: work directory kept: $work" >&2
  exit 1
fi

# Every tool a skipped step stands for must be there before anything runs.
missing=0
while IFS=$'\t' read -r _ action label tool; do
  [[ $action == require ]] || continue
  if [[ $tool == \$* ]]; then var=${tool#\$}; found=${!var:-}; [[ -n $found && -x $found ]] || found=""
  else found=$(command -v "$tool" || true); fi
  [[ -n $found ]] || { echo "merge-gate: missing tool '$tool' (stands in for the skipped step $label)" >&2; missing=1; }
done < "$work/plan/plan.tsv"
[[ $missing == 0 ]] || { echo "merge-gate: FAIL: tools missing; nothing was run"; cleanup; exit 1; }

total=$(cut -f1 "$work/plan/plan.tsv" | sort -un | wc -l)
ran=0 skipped=0
while IFS=$'\t' read -r index action label detail; do
  case $action in
    skip) skipped=$((skipped + 1)); printf 'merge-gate: skip %2d/%d %s (%s)\n' "$index" "$total" "$label" "$detail" ;;
    run)
      log=$work/logs/$(printf '%03d' "$index").log
      start=$SECONDS
      # The shell CI uses for `run:` with bash: bash --noprofile --norc -eo pipefail {0}.
      if (cd "$co" && bash --noprofile --norc -eo pipefail "$detail") >"$log" 2>&1 </dev/null; then
        ran=$((ran + 1))
        printf 'merge-gate: ok   %2d/%d %s (%ds)\n' "$index" "$total" "$label" "$((SECONDS - start))"
      else
        rc=$?
        printf 'merge-gate: FAIL step %d/%d %s (exit %d, %ds)\n' "$index" "$total" "$label" "$rc" "$((SECONDS - start))"
        echo "merge-gate: --- last $tail_lines lines of its output ---"
        tail -n "$tail_lines" "$log" | sed 's/^/  | /'
        echo "merge-gate: --- end of output; full log: $log ---"
        echo "merge-gate: candidate $sha tree $tree NOT validated; work directory kept: $work"
        exit 1
      fi ;;
  esac
done < "$work/plan/plan.tsv"

echo "merge-gate: PASS sha=$sha tree=$tree ran=$ran skipped=$skipped workflows=validate.yml,harness-docs-validate.yml"
if [[ ${MERGE_GATE_KEEP:-} == 1 ]]; then echo "merge-gate: work directory kept: $work"; else cleanup; fi
