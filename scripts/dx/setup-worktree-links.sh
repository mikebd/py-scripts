#!/usr/bin/env bash

set -euo pipefail

# Keep path resolution predictable, including inside the shared engine.
unset CDPATH

scripts_worktree_links_usage() {
  cat <<'USAGE'
Usage: scripts/dx/setup-worktree-links.sh [--target <worktree-path>] [--dry-run]

Creates a missing .context symlink from the primary Git worktree into a
secondary worktree. Defaults to the current Git worktree.

Existing files, directories, and symlinks are preserved. Use --dry-run to
preview the link without creating it.
USAGE
}

# Recognize help before loading the optional dependency, while treating a
# target argument as a path even when it resembles an option.
scripts_worktree_links_help_requested() {
  while [ "$#" -gt 0 ]; do
    case "$1" in
      -h|--help) return 0 ;;
      -t|--target)
        [ "$#" -ge 2 ] || return 1
        shift 2
        ;;
      -n|--dry-run) shift ;;
      *) return 1 ;;
    esac
  done
  return 1
}

if scripts_worktree_links_help_requested "$@"; then
  scripts_worktree_links_usage
  exit 0
fi

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
# shellcheck source=shared-bash.sh disable=SC1091
source "$script_dir/shared-bash.sh"
scripts_dx_source_shared git/worktree-links.sh

scripts_worktree_link_rules() {
  mikebd_worktree_links_add_relative .context
}

mikebd_worktree_links_main scripts_worktree_link_rules "$@"
