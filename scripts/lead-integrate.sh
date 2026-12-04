#!/usr/bin/env bash
# lead-integrate.sh <worker-ref|branch> [--message M] [--no-push] [--accept-gate-change] [--accept-removed-steps]:
# the lead's only path from a worker branch to main (TASK-064, docs/guides/engineering-orchestration.md
# "Integrating a change"). Run it from the lead's main checkout, on main.
#
#  1. a fresh worktree from the current origin/main, `git merge --no-ff` of the ref (a conflict stops here and
#     leaves the worktree for the lead). No hook of the candidate ever runs (core.hooksPath=/dev/null), and nothing
#     of the candidate runs as the lead: no generator, no script.
#  2. a candidate that touches the gate (scripts/merge-gate*, scripts/lead-integrate.sh, scripts/install-hooks.sh,
#     .githooks/, the Makefile's install-hooks target, harness.yaml, the workflows the gate does not run) is refused
#     unless --accept-gate-change; then main's gate runs first and the candidate's second, and both must pass.
#  3. the candidate is pushed to the lead-owned bare repository $MERGE_GATE_ROOT/candidates.git and gated by main's
#     trusted merge-gate.sh, merge-gate-steps.py and tools/agent-harness, copied into a lead-owned 2750 directory and
#     checked with stat and find right before the run, in a transient systemd unit as the account claude-gate:
#     `sudo -n systemd-run --wait --pipe --collect ... -p User=claude-gate ... /bin/bash --noprofile --norc ...`
#     (private /tmp and /dev, no new privileges, no setuid/setgid files, read-only system and no /home, writable only
#     its run directory, the whole cgroup killed at the end, runtime/memory/task caps, a fixed environment). It is
#     refused while a process of the account runs or a file of the account exists outside its runs directory.
#  4. stale generated docs (main's `harness docs index`, the candidate's `make docs-maps`, both in the gate): the gate
#     returns a patch, applied only when it modifies generated files or creates exactly the harness's generated
#     names (all 100644, no rename, deletion or link), committed into the merge, and the candidate is gated again.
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
    -h|--help) sed -n '2,27p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    -*) die "unknown option $1" ;;
    *) [[ -z $ref ]] || die "one ref only"; ref=$1; shift ;;
  esac
done
[[ -n $ref ]] || die "usage: lead-integrate.sh <worker-ref|branch> [--message M] [--no-push] [--accept-gate-change] [--accept-removed-steps]"

# Fixed configuration (environment overrides exist for the offline tests and for a relocated install).
gate_user=${MERGE_GATE_USER:-claude-gate}
gate_group=${MERGE_GATE_GROUP:-claude-gate}
gate_root=${MERGE_GATE_ROOT:-/srv/merge-gate}
gate_runs=$gate_root/runs
gate_tools=${MERGE_GATE_TOOLS:-/opt/merge-gate-tools}
gate_path=${MERGE_GATE_PATH:-/usr/bin:/bin}
gate_python=${MERGE_GATE_PYTHON:-/usr/bin/python3}
stray_roots=${MERGE_GATE_STRAY_ROOTS:-/ /tmp /var/tmp /dev/shm /run}
keep_days=${MERGE_GATE_KEEP_DAYS:-14}
runtime_max=2h memory_max=8G tasks_max=4096
remote=${LEAD_INTEGRATE_REMOTE:-origin}
lead_user=$(id -un)
nohooks=(-c core.hooksPath=/dev/null -c core.fsmonitor=false)
gate_files=(scripts/merge-gate.sh scripts/merge-gate-steps.py)
gate_paths=(scripts/merge-gate.sh scripts/merge-gate-steps.py scripts/lead-integrate.sh scripts/install-hooks.sh .githooks
            harness.yaml .forgejo/workflows/deploy.yml .forgejo/workflows/harness-wiki-publish.yml
            .forgejo/workflows/publish-ci-base.yml)
# What the trusted generators need from main: the harness, its configuration, docs-maps' page list.
trusted_paths=(tools/agent-harness harness.yaml scripts/docs-maps.py)

# The setgid group of what the lead creates below $gate_root survives only for a member of that group.
id -nG | tr ' ' '\n' | grep -qx -- "$gate_group" \
  || die "$lead_user is not in group $gate_group in this session (the role adds it): log in again, or run it under 'sg $gate_group'"
for value in "$gate_root" "$gate_tools" "$gate_path" "$gate_python"; do
  [[ $value =~ ^[A-Za-z0-9/._:-]+$ ]] || die "unexpected characters in '$value' (it becomes a systemd property)"
done
[[ -x $gate_python ]] || die "$gate_python missing (the role installs python3-yaml)"

repo=$(git rev-parse --show-toplevel)
cd "$repo"
[[ $(git rev-parse --path-format=absolute --git-dir) == "$(git rev-parse --path-format=absolute --git-common-dir)" ]] \
  || die "run it from the main checkout, not from a worktree"
[[ $(git symbolic-ref -q --short HEAD || true) == main ]] || die "the checkout is not on main"
git diff --quiet HEAD -- || die "the main checkout has uncommitted changes to tracked files"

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

# Old failed runs and gate refs: kept for inspection, removed after $keep_days days.
while IFS= read -r old; do
  [[ $old == "$gate_runs"/run.* ]] || continue
  sudo -n rm -rf --one-file-system -- "$old" && echo "lead-integrate: removed the old run $old"
done < <(find "$gate_runs" -mindepth 1 -maxdepth 1 -name 'run.*' -mtime "+$keep_days" -print)
cutoff=$(( $(date +%s) - keep_days * 86400 ))
while read -r name when; do
  [[ $when -ge $cutoff ]] || cgit update-ref -d "$name"
done < <(cgit for-each-ref --format='%(refname) %(committerdate:unix)' refs/heads/gate/)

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
  for d in "${copies[@]}"; do [[ $d == "$gate_root"/code.* ]] && rm -rf -- "$d"; done
  rm -rf -- "$private"
}
trap cleanup EXIT

# main's trusted generators and, when main has one, its gate: extracted from the commit, never from a working tree.
mkdir -p "$private/base"
git archive "$base" -- "${trusted_paths[@]}" | tar -x -C "$private/base" \
  || die "$remote/main lacks one of ${trusted_paths[*]}"
[[ -z $(find "$private/base" -type l -print -quit) ]] || die "$remote/main's trusted files contain a symbolic link"
has_gate() { local f; for f in "${gate_files[@]}"; do git cat-file -e "$1:$f" 2>/dev/null || return 1; done; }

wt=$repo/.local/integrate/$(printf '%s' "$ref" | tr -c 'A-Za-z0-9._-' '-')-$(date +%Y%m%d%H%M%S)
git worktree add -q --detach "$wt" "$base"
echo "lead-integrate: worktree $wt from $remote/main $(git rev-parse --short "$base")"
if ! git -C "$wt" "${nohooks[@]}" merge -q --no-ff --no-edit -m "${message:-merge: $ref}" "$source_sha"; then
  git -C "$wt" status --short >&2 || true
  die "merge conflict: resolve it in $wt (left in place); nothing was committed to main or pushed"
fi
merge=$(git -C "$wt" rev-parse HEAD)

# The parser the lead itself runs: main's; only while main has none (bootstrap, reviewed), the candidate's.
if has_gate "$base"; then parser_rev=$base; else parser_rev=$merge; fi
git show "$parser_rev:scripts/merge-gate-steps.py" > "$private/merge-gate-steps.py" \
  || die "no merge-gate-steps.py in $parser_rev"
steps() { "$gate_python" -I "$private/merge-gate-steps.py" "$@"; }

# Does the candidate touch the gate?
install_hooks_target() { git show "$1:Makefile" 2>/dev/null | sed -n '/^install-hooks:/,/^$/p'; }
changed=$(git -C "$wt" diff --name-only "$base" HEAD -- "${gate_paths[@]}" | tr '\n' ' ')
changed=${changed% }
[[ $(install_hooks_target "$base") == "$(install_hooks_target "$merge")" ]] \
  || changed+=${changed:+ }"Makefile(install-hooks)"
git show "$merge:harness.yaml" > "$private/candidate-harness.yaml" 2>/dev/null || rm -f -- "$private/candidate-harness.yaml"
harness_keys=$(steps --harness-config-diff "$private/base/harness.yaml" "$private/candidate-harness.yaml" | tr '\n' ' ')
harness_keys=${harness_keys% }
if [[ -n $harness_keys ]]; then
  echo "lead-integrate: !!! the candidate's harness.yaml changes where the harness reads and writes: $harness_keys"
  changed+=${changed:+ }"harness.yaml($harness_keys)"
fi
if [[ -n $changed ]]; then
  echo "lead-integrate: THE GATE ITSELF CHANGED in this candidate: $changed"
  [[ $accept_gate == 1 ]] || die "refused: the candidate touches the gate; review it and re-run with --accept-gate-change (main's gate and then the candidate's must pass)"
  echo "lead-integrate: --accept-gate-change: main's gate runs first, then the candidate's; both must pass"
fi

copy_gate() {  # copy_gate <commit>: gate_dir= a lead-owned 2750 directory with that commit's gate and main's harness
  local f name
  gate_dir=$(mktemp -d "$gate_root/code.XXXXXX")
  copies+=("$gate_dir")
  chmod 2750 "$gate_dir"
  for f in "${gate_files[@]}"; do
    name=$(basename "$f")
    git show "$1:$f" > "$private/$name"
    install -m 0640 -T "$private/$name" "$gate_dir/$name"
  done
  cp -R --no-dereference --no-preserve=all -- "$private/base/tools/agent-harness" "$gate_dir/agent-harness"
  find "$gate_dir/agent-harness" \( -type d -exec chmod 2750 {} + \) -o \( -type f -exec chmod 0640 {} + \)
}
check_gate_dir() {  # every entry the lead's, group gate, directories 2750, files 0640, nothing else
  local odd
  expect_stat "$1" "$lead_user" "$gate_group" 2750 directory
  expect_stat "$1/merge-gate.sh" "$lead_user" "$gate_group" 640 'regular file'
  expect_stat "$1/merge-gate-steps.py" "$lead_user" "$gate_group" 640 'regular file'
  odd=$(find "$1" \( ! -user "$lead_user" -o ! -group "$gate_group" -o \( -type d ! -perm 2750 \) \
              -o \( -type f ! -perm 640 \) -o \( ! -type d ! -type f \) \) -print -quit)
  [[ -z $odd ]] || die "$odd in the gate's code copy is not $lead_user:$gate_group 2750/0640 (refusing to run the gate)"
}
gate_idle() {  # nothing may run as the gate account, and it may own nothing outside its runs directory
  local rc=0 roots
  pgrep -u "$gate_user" >/dev/null || rc=$?
  [[ $rc == 1 ]] || die "processes of $gate_user are running (pgrep exit $rc): refusing to gate"
  read -r -a roots <<<"$stray_roots"
  rc=0
  sudo -n find "${roots[@]}" -mindepth 1 -xdev \( -path "$gate_runs" -prune \) -o -user "$gate_user" -print \
    > "$private/strays" 2> "$private/strays.err" || rc=$?
  if grep -q '^sudo:' "$private/strays.err" || [[ $rc -gt 1 ]]; then
    cat "$private/strays.err" >&2
    die "cannot search for files of $gate_user (find exit $rc)"
  fi
  if [[ -s $private/strays ]]; then
    head -n 20 "$private/strays" | sed 's/^/  /' >&2
    die "files of $gate_user exist outside $gate_runs (above; $(wc -l < "$private/strays") in all): remove them before gating"
  fi
}
run_gate() {  # run_gate <label> <code-dir>: gate_rc, gate_summary (its PASS line), gate_out (this run's output)
  local label=$1 dir=$2 run line unit
  gate_out=$private/$label.$sha.out
  check_gate_root
  check_gate_dir "$dir"
  gate_idle
  run=$gate_runs/run.${sha:0:12}.$label.$(date +%Y%m%d%H%M%S).$$
  sudo -n install -d -o "$gate_user" -g "$gate_group" -m 0750 -- "$run"
  expect_stat "$run" "$gate_user" "$gate_group" 750 directory
  unit=merge-gate-${sha:0:12}-$label-$$-$attempt
  gate_argv=(systemd-run --wait --pipe --collect --quiet --expand-environment=no --unit="$unit"
    -p User="$gate_user" -p Group="$gate_group"
    -p PrivateTmp=yes -p PrivateDevices=yes -p NoNewPrivileges=yes -p RestrictSUIDSGID=yes -p RemoveIPC=yes
    -p ProtectSystem=strict -p ProtectHome=yes -p ReadWritePaths="$run"
    -p KillMode=control-group -p RuntimeMaxSec="$runtime_max" -p MemoryMax="$memory_max" -p TasksMax="$tasks_max"
    -p UMask=0027 -p WorkingDirectory="$run"
    -p Environment=PATH="$gate_path" -p Environment=HOME="$run/home" -p Environment=LANG=C.UTF-8
    -p Environment=TMPDIR="$run" -p Environment=MERGE_GATE_TMPDIR="$run"
    -p Environment=MERGE_GATE_PYTHON="$gate_python" -p Environment=MERGE_GATE_TOOLS="$gate_tools"
    -p Environment=MERGE_GATE_HARNESS="$dir/agent-harness" -p Environment=MERGE_GATE_BASE="$base"
    -p Environment=MERGE_GATE_ACCEPT_REMOVED="$accept_removed" -p Environment=MERGE_GATE_TAIL=40
    /bin/bash --noprofile --norc "$dir/merge-gate.sh" "$gate_root/candidates.git" "$sha")
  { echo "lead-integrate: running the $label gate ($dir) as $gate_user in unit $unit, run directory $run"
    printf 'lead-integrate: sudo -n'; printf ' %q' "${gate_argv[@]}"; echo; } | tee -a "$log"
  set +e
  sudo -n "${gate_argv[@]}" 2>&1 | tee "$gate_out" | tee -a "$log"
  gate_rc=${PIPESTATUS[0]}
  set -e
  gate_idle
  if [[ $gate_rc == 0 || $gate_rc == 3 ]]; then
    sudo -n rm -rf --one-file-system -- "$run" || echo "lead-integrate: could not remove $run" >&2
  else
    echo "lead-integrate: the failed run's directory is kept for inspection ($keep_days days): $run" | tee -a "$log"
  fi
  grep '^merge-gate-steps: !!! CHANGED RUN STEP' "$gate_out" >> "$private/changed-steps" || true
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
apply_maps_patch() {  # the gate's generated-docs patch, only onto generated files, as plain 100644 text
  local patch=$stamps/$sha.maps.patch p mode touched=()
  sed -n 's/^merge-gate: maps-patch | //p' "$gate_out" > "$patch"
  grep -q "^merge-gate: MAPS-STALE sha=$sha tree=$tree" "$gate_out" && [[ -s $patch ]] \
    || die "the gate reported stale generated docs without a usable patch ($patch)"
  git -C "$wt" ls-files -s > "$private/ls-files"
  steps --check-maps-patch "$patch" "$private/base/tools/agent-harness" "$private/base" "$private/ls-files" \
    > "$private/touched" || die "the generated-docs patch is refused ($patch); main unchanged, nothing pushed"
  mapfile -t touched < "$private/touched"
  git -C "$wt" apply --check "$patch" || die "the generated-docs patch does not apply ($patch)"
  git -C "$wt" apply --stat "$patch" > "$private/maps.stat"
  echo "lead-integrate: applying the gate's generated-docs patch ($patch):"
  sed 's/^/  /' "$private/maps.stat"
  git -C "$wt" apply "$patch"
  git -C "$wt" add -- "${touched[@]}"
  while read -r p; do
    [[ -z $p ]] || grep -qxF -- "$p" "$private/touched" || die "after the patch, $p changed too (not in the patch)"
  done < <(git -C "$wt" status --porcelain --untracked-files=all | cut -c4-)
  while read -r mode _ _ p; do
    [[ $mode == 100644 && -f $wt/$p && ! -L $wt/$p ]] || die "after the patch, $p has index mode $mode"
  done < <(git -C "$wt" ls-files -s -- "${touched[@]}")
  git -C "$wt" "${nohooks[@]}" commit -q --amend --no-edit
  maps_stat+=$(sed 's/^ *//; s/^/maps_patch=/' "$private/maps.stat")$'\n'
}

log=$stamps/integrate.$(date +%Y%m%d%H%M%S).log
summary="" summary_candidate="" gate_mode=main maps_stat=""
: > "$private/changed-steps"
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
  [[ $attempt == 1 ]] || die "the generated docs are still stale after applying the gate's patch; worktree kept: $wt"
  apply_maps_patch
done
cp -- "$log" "$stamps/$sha.log"
changed_steps=$(sed 's/^merge-gate-steps: !!! CHANGED RUN STEP (same name, other body): //' "$private/changed-steps" | sort -u)
if [[ -n $changed_steps ]]; then
  echo "lead-integrate: !!! this candidate changes the body of these CI steps (the gate ran the new bodies):"
  sed 's/^/  !!! /' <<<"$changed_steps"
fi

stamp=$stamps/$sha.ok
{
  printf 'sha=%s\ntree=%s\nref=%s\nsource=%s\nbase=%s\ndate=%s\nsummary=%s\n' \
    "$sha" "$tree" "$ref" "$source_sha" "$base" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$summary"
  [[ -z $summary_candidate ]] || printf 'summary_candidate_gate=%s\n' "$summary_candidate"
  [[ -z $changed ]] || printf 'gate_change=%s\n' "$changed"
  [[ -z $changed_steps ]] || sed 's/^/changed_step=/' <<<"$changed_steps"
  printf '%s' "$maps_stat"
  [[ $gate_mode != bootstrap ]] || printf 'gate=bootstrap (candidate gate; %s/main had none)\n' "$remote"
  [[ $gate_tools != none ]] || printf 'tools=unverified (MERGE_GATE_TOOLS=none)\n'
} > "$stamp.tmp"
mv -- "$stamp.tmp" "$stamp"
echo "lead-integrate: stamp $stamp"

git merge -q --ff-only "$sha"
echo "lead-integrate: main fast-forwarded to $(git rev-parse --short HEAD)"
git worktree remove --force "$wt"
cgit update-ref -d "refs/heads/gate/$sha" || true
if [[ $push == 1 ]]; then
  git push "$remote" main
  echo "lead-integrate: pushed main $sha to $remote"
else
  echo "lead-integrate: --no-push: main is at $sha locally; 'git push $remote main' when ready (the stamp covers it)"
fi
