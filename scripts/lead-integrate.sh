#!/usr/bin/env bash
# lead-integrate.sh <worker-ref|branch> [--message M] [--no-push] [--accept-gate-change] [--accept-removed-steps]:
# the lead's only path from a worker branch to main (TASK-064, docs/guides/engineering-orchestration.md
# "Integrating a change"). Run it from the lead's main checkout, on main.
#
#  1. a fresh worktree from the current origin/main, `git merge --no-ff` of the ref (a conflict stops here and
#     leaves the worktree for the lead). No hook of the candidate ever runs: every git command on the candidate
#     runs with core.hooksPath=/dev/null.
#  2. a candidate that touches the gate (scripts/merge-gate*, scripts/lead-integrate.sh, scripts/install-hooks.sh,
#     .githooks/, the Makefile's install-hooks target) is refused unless --accept-gate-change; then main's gate runs
#     first and the candidate's second, and both must pass.
#  3. `harness docs index` (the lead's trusted venv); what it writes must lie in the generated-docs allowlist, and is
#     folded into the merge commit.
#  4. the candidate is pushed to the lead-owned bare repository $MERGE_GATE_ROOT/candidates.git and gated as the
#     dedicated account claude-gate: `sudo -n -u claude-gate env -i PATH=<fixed> HOME=<fresh> LANG=C.UTF-8 ...
#     /bin/bash --noprofile --norc <main's merge-gate.sh>`, its code copied from origin/main into a lead-owned 2750
#     directory, ownership and modes checked with stat right before the sudo, every claude-gate process killed
#     before and after. Stale docs maps: the gate returns a patch, applied only to the allowlisted generated files,
#     committed into the merge, and the candidate is gated again.
#  5. only on PASS: the stamp .local/merge-gate/<sha>.ok, a fast-forward of main and, unless --no-push,
#     `git push origin main` (which the installed pre-push hook checks against the stamp).
# Any failure stops the chain before main moves or anything is pushed.
set -euo pipefail

die() { echo "lead-integrate: $*" >&2; exit 1; }
ref="" message="" push=1 accept_gate=0 accept_removed=0
while [[ $# -gt 0 ]]; do
  case $1 in
    --message) [[ $# -ge 2 ]] || die "--message needs a value"; message=$2; shift 2 ;;
    --message=*) message=${1#--message=}; shift ;;
    --no-push) push=0; shift ;;
    --accept-gate-change) accept_gate=1; shift ;;
    --accept-removed-steps) accept_removed=1; shift ;;
    -h|--help) sed -n '2,26p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    -*) die "unknown option $1" ;;
    *) [[ -z $ref ]] || die "one ref only"; ref=$1; shift ;;
  esac
done
[[ -n $ref ]] || die "usage: lead-integrate.sh <worker-ref|branch> [--message M] [--no-push] [--accept-gate-change] [--accept-removed-steps]"

# Fixed configuration (environment overrides exist for the offline tests and for a relocated install).
gate_user=${MERGE_GATE_USER:-claude-gate}
gate_group=${MERGE_GATE_GROUP:-claude-gate}
gate_root=${MERGE_GATE_ROOT:-/srv/merge-gate}
gate_runs=${MERGE_GATE_RUNS:-/var/lib/claude-gate/runs}
gate_tools=${MERGE_GATE_TOOLS:-/opt/merge-gate-tools}
gate_path=${MERGE_GATE_PATH:-/usr/bin:/bin}
gate_python=${MERGE_GATE_PYTHON:-/usr/bin/python3}
remote=${LEAD_INTEGRATE_REMOTE:-origin}
lead_user=$(id -un)
nohooks=(-c core.hooksPath=/dev/null)
gate_files=(scripts/merge-gate.sh scripts/merge-gate-steps.py)
gate_paths=(scripts/merge-gate.sh scripts/merge-gate-steps.py scripts/lead-integrate.sh scripts/install-hooks.sh .githooks)
allowlist=("docs/home.md" "docs/hubs/*" "docs/knowledge-map.*" "docs/dashboard.md")

# The setgid group of what the lead creates below $gate_root survives only for a member of that group.
id -nG | tr ' ' '\n' | grep -qx -- "$gate_group" \
  || die "$lead_user is not in group $gate_group in this session (the role adds it): log in again, or run it under 'sg $gate_group'"

repo=$(git rev-parse --show-toplevel)
cd "$repo"
[[ $(git rev-parse --path-format=absolute --git-dir) == "$(git rev-parse --path-format=absolute --git-common-dir)" ]] \
  || die "run it from the main checkout, not from a worktree"
[[ $(git symbolic-ref -q --short HEAD || true) == main ]] || die "the checkout is not on main"
git diff --quiet HEAD -- || die "the main checkout has uncommitted changes to tracked files"
[[ -x $repo/.venv/bin/harness ]] || die "$repo/.venv/bin/harness missing (README: controller setup)"

# owner:group:mode:type of a path, never following a symlink.
expect_stat() {  # expect_stat <path> <owner> <group> <mode regex> <type>
  local got
  got=$(stat -c '%U:%G:%a:%F' -- "$1" 2>/dev/null) || die "$1 does not exist"
  [[ $got =~ ^$2:$3:($4):$5$ ]] || die "$1 is $got, expected $2:$3:$4:$5 (refusing to run the gate)"
}
check_gate_root() {
  expect_stat "$gate_root" "$lead_user" "$gate_group" 2750 directory
  expect_stat "$gate_root/candidates.git" "$lead_user" "$gate_group" '2750|750' directory
}
in_allowlist() { local p=$1 g; for g in "${allowlist[@]}"; do [[ $p == $g ]] && return 0; done; return 1; }

expect_stat "$gate_root" "$lead_user" "$gate_group" 2750 directory
if [[ ! -e $gate_root/candidates.git ]]; then
  (umask 027; git init -q --bare --shared=0640 "$gate_root/candidates.git")
  chmod 2750 "$gate_root/candidates.git"
fi
check_gate_root

git fetch -q "$remote" main
base=$(git rev-parse "refs/remotes/$remote/main")
git merge-base --is-ancestor main "$base" || die "local main has commits that $remote/main does not; reconcile first"
source_sha=$(git rev-parse --verify --quiet "$ref^{commit}") || die "unknown ref '$ref'"
git merge-base --is-ancestor "$source_sha" "$base" && die "$ref is already in $remote/main"

stamps=$repo/.local/merge-gate
mkdir -p "$stamps" "$repo/.local/integrate"
private=$(mktemp -d)
copies=()
cleanup() {
  local d
  for d in "${copies[@]}"; do rm -f -- "$d/merge-gate.sh" "$d/merge-gate-steps.py"; rmdir -- "$d" 2>/dev/null || true; done
  rm -rf -- "$private"
}
trap cleanup EXIT

wt=$repo/.local/integrate/$(printf '%s' "$ref" | tr -c 'A-Za-z0-9._-' '-')-$(date +%Y%m%d%H%M%S)
git worktree add -q --detach "$wt" "$base"
echo "lead-integrate: worktree $wt from $remote/main $(git rev-parse --short "$base")"
if ! git -C "$wt" "${nohooks[@]}" merge -q --no-ff --no-edit -m "${message:-merge: $ref}" "$source_sha"; then
  git -C "$wt" status --short >&2 || true
  die "merge conflict: resolve it in $wt (left in place); nothing was committed to main or pushed"
fi

# Does the candidate touch the gate?
install_hooks_target() { git show "$1:Makefile" 2>/dev/null | sed -n '/^install-hooks:/,/^$/p'; }
changed=$(git -C "$wt" diff --name-only "$base" HEAD -- "${gate_paths[@]}")
[[ $(install_hooks_target "$base") == "$(install_hooks_target "$(git -C "$wt" rev-parse HEAD)")" ]] \
  || changed+=${changed:+ }"Makefile(install-hooks)"
if [[ -n $changed ]]; then
  echo "lead-integrate: THE GATE ITSELF CHANGED in this candidate:" $changed
  [[ $accept_gate == 1 ]] || die "refused: the candidate touches the gate; review it and re-run with --accept-gate-change (main's gate and then the candidate's must pass)"
  echo "lead-integrate: --accept-gate-change: main's gate runs first, then the candidate's; both must pass"
fi

# Regenerated indexes (trusted harness) belong to the merge commit; only generated files may change.
fold_generated() {  # fold_generated <what>: amend the merge with the allowlisted changes in the worktree
  local p status
  status=$(git -C "$wt" status --porcelain --untracked-files=all)
  [[ -n $status ]] || return 0
  while read -r _ p; do in_allowlist "$p" || die "$1 changed $p, outside the generated-docs allowlist (${allowlist[*]})"; done <<<"$status"
  echo "lead-integrate: $1: folded into the merge commit:"
  git -C "$wt" status --short --untracked-files=all | sed 's/^/  /'
  git -C "$wt" add -A
  git -C "$wt" "${nohooks[@]}" commit -q --amend --no-edit
}
(cd "$wt" && "$repo/.venv/bin/harness" docs index >/dev/null) || die "harness docs index failed in $wt"
fold_generated "harness docs index"

has_gate() { local f; for f in "${gate_files[@]}"; do git cat-file -e "$1:$f" 2>/dev/null || return 1; done; }
copy_gate() {  # copy_gate <commit>: gate_dir= a lead-owned 2750 directory with that commit's gate
  local f name
  gate_dir=$(mktemp -d "$gate_root/code.XXXXXX")
  copies+=("$gate_dir")
  chmod 2750 "$gate_dir"
  for f in "${gate_files[@]}"; do
    name=$(basename "$f")
    git show "$1:$f" > "$private/$name"
    install -m 0640 -T "$private/$name" "$gate_dir/$name"
  done
}
gate_quiet() {  # no process of the gate account may survive or pre-exist a run
  local rc=0
  sudo -n -u "$gate_user" pkill -KILL -u "$gate_user" || true
  pgrep -u "$gate_user" >/dev/null || rc=$?
  [[ $rc == 1 ]] || die "processes of $gate_user are still running (pgrep exit $rc): refusing to gate"
}
run_gate() {  # run_gate <label> <code-dir>: gate_rc, gate_summary (its PASS line), gate_out (this run's output)
  local label=$1 dir=$2 home line
  gate_out=$private/$label.$sha.out
  check_gate_root
  expect_stat "$dir" "$lead_user" "$gate_group" 2750 directory
  expect_stat "$dir/merge-gate.sh" "$lead_user" "$gate_group" 640 'regular file'
  expect_stat "$dir/merge-gate-steps.py" "$lead_user" "$gate_group" 640 'regular file'
  gate_quiet
  home=$(sudo -n -u "$gate_user" mktemp -d "$gate_runs/run.XXXXXX")
  echo "lead-integrate: running $label gate ($dir) as $gate_user, HOME $home" | tee -a "$log"
  set +e
  sudo -n -u "$gate_user" env -i PATH="$gate_path" HOME="$home" LANG=C.UTF-8 TMPDIR="$home" \
    MERGE_GATE_PYTHON="$gate_python" MERGE_GATE_TOOLS="$gate_tools" MERGE_GATE_TMPDIR="$home" \
    MERGE_GATE_BASE="$base" MERGE_GATE_ACCEPT_REMOVED="$accept_removed" MERGE_GATE_TAIL=40 \
    /bin/bash --noprofile --norc "$dir/merge-gate.sh" "$gate_root/candidates.git" "$sha" 2>&1 | tee "$gate_out" | tee -a "$log"
  gate_rc=${PIPESTATUS[0]}
  set -e
  gate_quiet
  if [[ $gate_rc == 0 || $gate_rc == 3 ]]; then
    sudo -n -u "$gate_user" rm -rf -- "$home" || echo "lead-integrate: could not remove $home" >&2
  else
    echo "lead-integrate: the failed run's HOME is kept for inspection (as $gate_user): $home" | tee -a "$log"
  fi
  gate_summary=""
  if [[ $gate_rc == 0 ]]; then
    line=$(grep '^merge-gate: PASS ' "$gate_out" | tail -n 1 || true)
    [[ $line == *" sha=$sha "* && $line == *" tree=$tree "* && $line == *" base=$base"* ]] \
      || die "the $label gate exited 0 without a PASS line naming $sha / $tree / base $base ($log); main unchanged, nothing pushed"
    [[ $line == *" tools=verified "* || $gate_tools == none ]] \
      || die "the $label gate did not verify its tools ($log); main unchanged, nothing pushed"
    gate_summary=$line
  fi
}
apply_maps_patch() {  # the maps patch from the last gate run, only onto allowlisted generated files
  local patch=$stamps/$sha.maps.patch p
  sed -n 's/^merge-gate: maps-patch | //p' "$gate_out" > "$patch"
  grep -q "^merge-gate: MAPS-STALE sha=$sha tree=$tree" "$gate_out" && [[ -s $patch ]] \
    || die "the gate reported stale maps without a usable patch ($patch)"
  git -C "$wt" apply --check "$patch" || die "the maps patch does not apply ($patch)"
  if git -C "$wt" apply --summary "$patch" | grep -v -E '^ create mode 100644 ' | grep -q .; then
    die "the maps patch changes modes, deletes or links files ($patch)"
  fi
  while read -r _ _ p; do in_allowlist "$p" || die "the maps patch touches $p, outside ${allowlist[*]} ($patch)"; done \
    < <(git -C "$wt" apply --numstat "$patch")
  git -C "$wt" apply "$patch"
  fold_generated "make docs-maps (in the gate)"
}

log=$stamps/integrate.$(date +%Y%m%d%H%M%S).log
summary="" summary_candidate="" gate_mode=main
for attempt in 1 2; do
  sha=$(git -C "$wt" rev-parse HEAD)
  tree=$(git -C "$wt" rev-parse 'HEAD^{tree}')
  echo "lead-integrate: candidate $sha tree $tree (attempt $attempt)" | tee -a "$log"
  git -C "$wt" "${nohooks[@]}" push -q "$gate_root/candidates.git" "$sha:refs/heads/gate/$sha"
  stale=0
  if has_gate "$base"; then
    copy_gate "$base"; run_gate main "$gate_dir"
    if [[ $gate_rc == 3 ]]; then stale=1
    elif [[ $gate_rc != 0 ]]; then die "the main merge gate failed (exit $gate_rc, log $log); main unchanged, nothing pushed; worktree kept: $wt"
    else summary=$gate_summary; fi
    if [[ $stale == 0 && -n $changed ]]; then
      has_gate "$sha" || die "the candidate removes the merge gate; main unchanged, nothing pushed"
      copy_gate "$sha"; run_gate candidate "$gate_dir"
      [[ $gate_rc == 3 ]] && stale=1
      [[ $gate_rc == 0 || $gate_rc == 3 ]] || die "the candidate merge gate failed (exit $gate_rc, log $log); main unchanged, nothing pushed; worktree kept: $wt"
      summary_candidate=$gate_summary
    fi
  else
    gate_mode=bootstrap
    echo "lead-integrate: WARNING: $remote/main has no merge gate yet (bootstrap): validating with the candidate's own gate" | tee -a "$log"
    has_gate "$sha" || die "neither $remote/main nor the candidate has a merge gate"
    copy_gate "$sha"; run_gate candidate "$gate_dir"
    if [[ $gate_rc == 3 ]]; then stale=1
    elif [[ $gate_rc != 0 ]]; then die "the candidate merge gate failed (exit $gate_rc, log $log); main unchanged, nothing pushed; worktree kept: $wt"
    else summary=$gate_summary; fi
  fi
  [[ $stale == 1 ]] || break
  [[ $attempt == 1 ]] || die "the docs maps are still stale after applying the gate's patch; worktree kept: $wt"
  apply_maps_patch
done
cp -- "$log" "$stamps/$sha.log"

stamp=$stamps/$sha.ok
{
  printf 'sha=%s\ntree=%s\nref=%s\nsource=%s\nbase=%s\ndate=%s\nsummary=%s\n' \
    "$sha" "$tree" "$ref" "$source_sha" "$base" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$summary"
  [[ -z $summary_candidate ]] || printf 'summary_candidate_gate=%s\n' "$summary_candidate"
  [[ $gate_mode != bootstrap ]] || printf 'gate=bootstrap (candidate gate; %s/main had none)\n' "$remote"
  [[ $gate_tools != none ]] || printf 'tools=unverified (MERGE_GATE_TOOLS=none)\n'
} > "$stamp.tmp"
mv -- "$stamp.tmp" "$stamp"
echo "lead-integrate: stamp $stamp"

git merge -q --ff-only "$sha"
echo "lead-integrate: main fast-forwarded to $(git rev-parse --short HEAD)"
git worktree remove --force "$wt"
git "${nohooks[@]}" push -q "$gate_root/candidates.git" ":refs/heads/gate/$sha" || true
if [[ $push == 1 ]]; then
  git push "$remote" main
  echo "lead-integrate: pushed main $sha to $remote"
else
  echo "lead-integrate: --no-push: main is at $sha locally; 'git push $remote main' when ready (the stamp covers it)"
fi
