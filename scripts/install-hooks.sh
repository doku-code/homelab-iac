#!/usr/bin/env bash
# install-hooks.sh (make install-hooks): link .githooks/pre-push of the current checkout into its hooks directory,
# which its worktrees share. A different pre-push hook is never overwritten; `harness hooks install` keeps managing
# pre-commit in the same directory, so nothing sets core.hooksPath.
set -euo pipefail
top=$(git rev-parse --show-toplevel)
hooks=$(git rev-parse --path-format=absolute --git-path hooks)
target=$top/.githooks/pre-push
[[ -x $target ]] || { echo "install-hooks: $target missing or not executable" >&2; exit 1; }
mkdir -p "$hooks"
if [[ -e $hooks/pre-push || -L $hooks/pre-push ]] && [[ $(readlink -f "$hooks/pre-push") != "$(readlink -f "$target")" ]]; then
  echo "install-hooks: $hooks/pre-push exists and is not $target: move it away first" >&2
  exit 1
fi
ln -sfn "$target" "$hooks/pre-push"
echo "install-hooks: $hooks/pre-push -> $target"
