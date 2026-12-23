#!/usr/bin/env bash

# Sourceable resolver for the local checkout that owns reusable DX primitives.

scripts_dx_shared_bash_root() {
  local shared_root

  shared_root="${MIKEBD_BASH_SCRIPTS_ROOT:-$HOME/src/mikebd/bash/scripts}"
  if [ ! -r "$shared_root/lib/requirements.sh" ] || \
    [ ! -f "$shared_root/lib/requirements.sh" ] || \
    [ ! -r "$shared_root/git/worktree-links.sh" ] || \
    [ ! -f "$shared_root/git/worktree-links.sh" ]; then
    echo "error: shared mikebd/bash-scripts checkout is unavailable: $shared_root" >&2
    echo "hint: set MIKEBD_BASH_SCRIPTS_ROOT to a checkout containing the shared DX scripts" >&2
    return 1
  fi
  # Ignore CDPATH so relative overrides resolve from the current directory
  # and cd cannot print an extra path before the canonical path from pwd.
  (CDPATH='' cd -- "$shared_root" && pwd -P)
}

scripts_dx_source_shared() {
  local relative_path="$1"
  local shared_root

  shared_root="$(scripts_dx_shared_bash_root)" || return 1
  # shellcheck source=/dev/null
  source "$shared_root/$relative_path"
}
