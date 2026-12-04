#!/usr/bin/env bash
# install-hooks.sh (make install-hooks): install the pre-push hook of origin/main, as a copy with mode 0755, into
# this checkout's hooks directory (shared by its worktrees). Never a link into the working tree: a checkout of a
# candidate branch cannot change the hook that guards main. A different pre-push hook is never overwritten;
# `harness hooks install` keeps managing pre-commit in the same directory, so nothing sets core.hooksPath.
# Re-run it after a reviewed change of .githooks/pre-push reached origin/main.
set -euo pipefail
remote=${INSTALL_HOOKS_REMOTE:-origin}
hooks=$(git rev-parse --path-format=absolute --git-path hooks)
marker='merge-gate stamp'
src=$(mktemp)
trap 'rm -f -- "$src"' EXIT
git show "refs/remotes/$remote/main:.githooks/pre-push" > "$src" \
  || { echo "install-hooks: $remote/main has no .githooks/pre-push (git fetch $remote?)" >&2; exit 1; }
grep -q "$marker" "$src" || { echo "install-hooks: $remote/main:.githooks/pre-push is not the merge-gate hook" >&2; exit 1; }
mkdir -p "$hooks"
target=$hooks/pre-push
# An earlier install (a copy, or the link the first version made) is replaced; anything else is left alone.
if [[ -L $target ]]; then
  [[ $(readlink "$target") == */.githooks/pre-push ]] || { echo "install-hooks: $target is a foreign link: move it away first" >&2; exit 1; }
  rm -f -- "$target"
elif [[ -e $target ]] && ! grep -q "$marker" "$target"; then
  echo "install-hooks: $target exists and is not the merge-gate hook: move it away first" >&2
  exit 1
fi
install -m 0755 -T "$src" "$target"
echo "install-hooks: $target <- $remote/main:.githooks/pre-push ($(git rev-parse --short "refs/remotes/$remote/main"))"
