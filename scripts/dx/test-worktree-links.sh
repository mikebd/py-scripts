#!/usr/bin/env bash

set -euo pipefail

unset CDPATH

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
# shellcheck source=shared-bash.sh disable=SC1091
source "$script_dir/shared-bash.sh"

fail() {
  echo "FAIL: $*" >&2
  exit 1
}

assert_missing() {
  [ ! -e "$1" ] && [ ! -L "$1" ] || fail "unexpected path: $1"
}

assert_link() {
  [ -L "$1" ] && [ "$(readlink "$1")" = "$2" ] || fail "expected $1 -> $2"
}

shared_root="$(scripts_dx_shared_bash_root)"
tmp_root="$(mktemp -d "${TMPDIR:-/tmp}/scripts-dx-test.XXXXXX")"
trap 'rm -rf "$tmp_root"' EXIT

# Exercise a symlinked shared checkout and the missing-checkout diagnostics.
ln -s "$shared_root" "$tmp_root/shared checkout"
export MIKEBD_BASH_SCRIPTS_ROOT="$tmp_root/shared checkout"
[ "$(scripts_dx_shared_bash_root)" = "$shared_root" ] || fail "override did not resolve canonically"
(
  cd "$tmp_root"
  export CDPATH=. MIKEBD_BASH_SCRIPTS_ROOT='shared checkout'
  [ "$(scripts_dx_shared_bash_root)" = "$shared_root" ] || fail "relative override did not resolve with CDPATH"
  scripts_dx_source_shared git/worktree-links.sh
  declare -F mikebd_worktree_links_main >/dev/null || fail "shared engine was not sourced"
)
mkdir -p "$tmp_root/home/src/mikebd/bash"
ln -s "$shared_root" "$tmp_root/home/src/mikebd/bash/scripts"
resolved="$(HOME="$tmp_root/home" MIKEBD_BASH_SCRIPTS_ROOT='' scripts_dx_shared_bash_root)"
[ "$resolved" = "$shared_root" ] || fail "default checkout did not resolve canonically"
mkdir -p "$tmp_root/incomplete/git"
cp "$shared_root/git/worktree-links.sh" "$tmp_root/incomplete/git/"
mkdir -p "$tmp_root/missing-engine/lib"
cp "$shared_root/lib/requirements.sh" "$tmp_root/missing-engine/lib/"
for invalid_root in "$tmp_root/missing" "$tmp_root/incomplete" "$tmp_root/missing-engine"; do
  if MIKEBD_BASH_SCRIPTS_ROOT="$invalid_root" "$script_dir/setup-worktree-links.sh" >"$tmp_root/error" 2>&1; then
    fail "setup succeeded with unavailable shared checkout"
  fi
  grep -Fq "$invalid_root" "$tmp_root/error" || fail "missing checkout path in diagnostic"
  grep -Fq MIKEBD_BASH_SCRIPTS_ROOT "$tmp_root/error" || fail "missing override hint"
done
for help_option in -h --help; do
  MIKEBD_BASH_SCRIPTS_ROOT="$tmp_root/missing" "$script_dir/setup-worktree-links.sh" "$help_option" >"$tmp_root/help"
  grep -Fq 'Usage: scripts/dx/setup-worktree-links.sh' "$tmp_root/help" || fail "incorrect help usage"
done
MIKEBD_BASH_SCRIPTS_ROOT="$tmp_root/missing" "$script_dir/setup-worktree-links.sh" --dry-run --help >"$tmp_root/help"
grep -Fq -- '--target' "$tmp_root/help" || fail "help did not describe target"
grep -Fq -- '--dry-run' "$tmp_root/help" || fail "help did not describe dry-run"
grep -Fq '.context' "$tmp_root/help" || fail "help did not describe the link rule"
MIKEBD_BASH_SCRIPTS_ROOT="$tmp_root/missing" "$script_dir/setup-worktree-links.sh" --target "$tmp_root" --help >"$tmp_root/help"
if MIKEBD_BASH_SCRIPTS_ROOT="$tmp_root/missing" "$script_dir/setup-worktree-links.sh" --target --help >"$tmp_root/error" 2>&1; then
  fail "target value was interpreted as help"
fi

# Commit only fixture files to an isolated repository with a linked worktree.
primary="$tmp_root/primary checkout"
target="$tmp_root/secondary worktree"
mkdir -p "$primary/scripts/dx"
git -C "$primary" init -q -b main
git -C "$primary" config user.email test@example.invalid
git -C "$primary" config user.name 'DX Test'
cp "$script_dir/shared-bash.sh" "$script_dir/setup-worktree-links.sh" "$primary/scripts/dx/"
printf '/.context\n/.venv\n' >"$primary/.gitignore"
git -C "$primary" add .gitignore scripts
git -C "$primary" -c commit.gpgsign=false commit -q -m initial
git -C "$primary" worktree add -q -b feature/test "$target" HEAD
helper="$target/scripts/dx/setup-worktree-links.sh"

# Missing source, then a primary-target no-op with a real source directory.
"$helper" --target "$target" >"$tmp_root/output"
grep -Fq 'skipped_missing_source=1' "$tmp_root/output" || fail "missing source not reported"
assert_missing "$target/.context"
mkdir -p "$primary/.context" "$primary/.venv"
printf 'context marker\n' >"$primary/.context/marker"
"$helper" --target "$primary" >"$tmp_root/output"
grep -Fq 'noop_primary_target=1' "$tmp_root/output" || fail "primary target not reported as no-op"
[ ! -L "$primary/.context" ] || fail "primary context replaced"

# Dry-run and actual preparation from outside the worktree.
(cd "$tmp_root" && "$helper" --target "$target" --dry-run) >"$tmp_root/output"
grep -Fq "DRY-RUN link: $target/.context -> $primary/.context" "$tmp_root/output" || fail "missing dry-run link"
assert_missing "$target/.context"
(cd "$target" && CDPATH=. scripts/dx/setup-worktree-links.sh --dry-run) >"$tmp_root/output"
grep -Fq "DRY-RUN link: $target/.context -> $primary/.context" "$tmp_root/output" || fail "relative helper invocation failed with CDPATH"
(cd "$tmp_root" && CDPATH=. "$helper" --target 'secondary worktree' --dry-run) >"$tmp_root/output"
grep -Fq "DRY-RUN link: $target/.context -> $primary/.context" "$tmp_root/output" || fail "relative target failed with CDPATH"
assert_missing "$target/.context"
(cd "$tmp_root" && "$helper" --target "$target")
assert_link "$target/.context" "$primary/.context"
assert_missing "$target/.venv"
"$helper" --target "$target" >"$tmp_root/output"
grep -Fq 'skipped_existing=1' "$tmp_root/output" || fail "repeat run did not skip existing link"
assert_link "$target/.context" "$primary/.context"

# Preserve every type of existing target path.
rm "$target/.context"
printf 'existing file\n' >"$target/.context"
"$helper" --target "$target"
[ ! -L "$target/.context" ] && [ "$(cat "$target/.context")" = 'existing file' ] || fail "existing file replaced"
rm "$target/.context"
mkdir "$target/.context"
printf 'existing directory\n' >"$target/.context/marker"
"$helper" --target "$target"
[ ! -L "$target/.context" ] && [ "$(cat "$target/.context/marker")" = 'existing directory' ] || fail "existing directory replaced"
rm "$target/.context/marker"
rmdir "$target/.context"
ln -s "$tmp_root/missing-context" "$target/.context"
"$helper" --target "$target"
assert_link "$target/.context" "$tmp_root/missing-context"
rm "$target/.context"
ln -s "$primary/.venv" "$target/.context"
"$helper" --target "$target"
assert_link "$target/.context" "$primary/.venv"
rm "$target/.context"

# Default target is the current Git worktree, even from a subdirectory.
(cd "$target/scripts" && "$helper")
assert_link "$target/.context" "$primary/.context"
[ "$(cat "$primary/.context/marker")" = 'context marker' ] || fail "source changed"

echo 'PASS: shared checkout and worktree-link tests'
