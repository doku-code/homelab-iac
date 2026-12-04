#!/usr/bin/env bash
# lead-integrate.sh <worker-ref|branch> [--message M] [--no-push]: the lead's only path from a worker branch to main
# (TASK-064, docs/guides/engineering-orchestration.md "Integrating a change").
#
#  1. a fresh worktree from the current origin/main, `git merge --no-ff` of the ref (a conflict stops here and
#     leaves the worktree for the lead);
#  2. `harness docs index` and `make docs-maps` there, regenerated files folded into the merge commit;
#  3. the candidate published to the group-readable bare repository (MERGE_GATE_LEAD_GIT, default
#     /srv/agent-work/.lead.git) and scripts/merge-gate.sh of that exact commit run there as claude-worker
#     (`sudo -n -u`), output in .local/merge-gate/<sha>.log;
#  4. only on PASS: the stamp .local/merge-gate/<sha>.ok (sha, tree, the gate's summary), a fast-forward of main
#     in this checkout and, unless --no-push, `git push origin main` (which .githooks/pre-push checks against the
#     stamp).
# Any failure stops the chain before main moves or anything is pushed. Run it from the lead's main checkout, on main.
set -euo pipefail

die() { echo "lead-integrate: $*" >&2; exit 1; }
ref="" message="" push=1
while [[ $# -gt 0 ]]; do
  case $1 in
    --message) [[ $# -ge 2 ]] || die "--message needs a value"; message=$2; shift 2 ;;
    --message=*) message=${1#--message=}; shift ;;
    --no-push) push=0; shift ;;
    -h|--help) sed -n '2,15p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    -*) die "unknown option $1" ;;
    *) [[ -z $ref ]] || die "one ref only"; ref=$1; shift ;;
  esac
done
[[ -n $ref ]] || die "usage: lead-integrate.sh <worker-ref|branch> [--message M] [--no-push]"

lead_git=${MERGE_GATE_LEAD_GIT:-/srv/agent-work/.lead.git}
gate_user=${MERGE_GATE_USER:-claude-worker}
remote=${LEAD_INTEGRATE_REMOTE:-origin}

repo=$(git rev-parse --show-toplevel)
cd "$repo"
[[ $(git rev-parse --path-format=absolute --git-dir) == "$(git rev-parse --path-format=absolute --git-common-dir)" ]] \
  || die "run it from the main checkout, not from a worktree"
[[ $(git symbolic-ref -q --short HEAD || true) == main ]] || die "the checkout is not on main"
git diff --quiet HEAD -- || die "the main checkout has uncommitted changes to tracked files"
[[ -x $repo/.venv/bin/harness ]] || die "$repo/.venv/bin/harness missing (README: controller setup)"
[[ -d $lead_git ]] || die "$lead_git does not exist"

git fetch -q "$remote" main
base=$(git rev-parse "refs/remotes/$remote/main")
git merge-base --is-ancestor main "$base" || die "local main has commits that $remote/main does not; reconcile first"
source_sha=$(git rev-parse --verify --quiet "$ref^{commit}") || die "unknown ref '$ref'"
git merge-base --is-ancestor "$source_sha" "$base" && die "$ref is already in $remote/main"

stamps=$repo/.local/merge-gate
mkdir -p "$stamps" "$repo/.local/integrate"
wt=$repo/.local/integrate/$(printf '%s' "$ref" | tr -c 'A-Za-z0-9._-' '-')-$(date +%Y%m%d%H%M%S)
git worktree add -q --detach "$wt" "$base"
echo "lead-integrate: worktree $wt from $remote/main $(git rev-parse --short "$base")"

if ! git -C "$wt" merge -q --no-ff --no-edit -m "${message:-merge: $ref}" "$source_sha"; then
  git -C "$wt" status --short >&2 || true
  die "merge conflict: resolve it in $wt (left in place); nothing was committed to main or pushed"
fi

# Regenerated indexes and maps belong to the merge commit itself.
(cd "$wt" && "$repo/.venv/bin/harness" docs index >/dev/null && make -s --no-print-directory docs-maps VENV="$repo/.venv" >/dev/null) \
  || die "harness docs index / make docs-maps failed in $wt"
if [[ -n $(git -C "$wt" status --porcelain) ]]; then
  echo "lead-integrate: regenerated files folded into the merge commit:"
  git -C "$wt" status --short | sed 's/^/  /'
  git -C "$wt" add -A
  git -C "$wt" commit -q --amend --no-edit
fi
sha=$(git -C "$wt" rev-parse HEAD)
tree=$(git -C "$wt" rev-parse 'HEAD^{tree}')
echo "lead-integrate: candidate $sha tree $tree"

# Publish the candidate where the worker can read it, then gate it as the worker on that exact commit.
git -C "$wt" push -q "$lead_git" "$sha:refs/heads/gate/$sha"
log=$stamps/$sha.log
set +e
sudo -n -u "$gate_user" -H bash -lc \
  'set -euo pipefail; f=$(mktemp); trap "rm -f \"\$f\"" EXIT; git --git-dir="$1" show "$2:scripts/merge-gate.sh" >"$f"; bash "$f" "$1" "$2"' \
  merge-gate "$lead_git" "$sha" 2>&1 | tee "$log"
gate_rc=${PIPESTATUS[0]}
set -e
[[ $gate_rc == 0 ]] || die "the merge gate failed (exit $gate_rc, log $log); main unchanged, nothing pushed; worktree kept: $wt"
summary=$(grep '^merge-gate: PASS ' "$log" | tail -n 1 || true)
[[ $summary == *" sha=$sha "* && $summary == *" tree=$tree "* ]] \
  || die "the gate's summary does not name $sha / $tree ($log); main unchanged, nothing pushed"

stamp=$stamps/$sha.ok
printf 'sha=%s\ntree=%s\nref=%s\nsource=%s\nbase=%s\ndate=%s\nsummary=%s\n' \
  "$sha" "$tree" "$ref" "$source_sha" "$base" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$summary" > "$stamp.tmp"
mv "$stamp.tmp" "$stamp"
echo "lead-integrate: stamp $stamp"

git merge -q --ff-only "$sha"
echo "lead-integrate: main fast-forwarded to $(git rev-parse --short HEAD)"
git worktree remove --force "$wt"
git push -q "$lead_git" ":refs/heads/gate/$sha" || echo "lead-integrate: could not delete gate/$sha in $lead_git (harmless)" >&2
if [[ $push == 1 ]]; then
  git push "$remote" main
  echo "lead-integrate: pushed main $sha to $remote"
else
  echo "lead-integrate: --no-push: main is at $sha locally; 'git push $remote main' when ready (the stamp covers it)"
fi
