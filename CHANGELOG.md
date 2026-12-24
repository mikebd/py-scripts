# Changelog

This file records externally meaningful changes in tagged `mikebd-py-scripts`
distribution releases. Entries are newest first. Each entry identifies whether
it applies repository-wide, to one or more command-line entry points, or both.

Draft entries are updated as their release scope changes. Published entries
may be corrected when needed.

Its human-facing, reverse-chronological structure and change categories are
informed by [Keep a Changelog](https://keepachangelog.com/en/1.1.0/); this
repository applies its own scoped release-note policy.

## [v0.1.7] - 2026-12-23

### Scope

- `pull-trunk-branches`

### Added

- Discover Branch Context repositories named `.context` or ending in
  `-context` and update any checked-out named branch, including through
  symlinks to external repositories.
- Deduplicate updates by canonical repository path and require all selected
  repositories, Branch Context targets and enclosing symlink source worktrees
  to be clean before any remote inspection, including in dry-run mode.

### Fixed

- Reject uninspectable Git roots or required worktree status checks before
  contacting remotes, and suppress optional index writes during status checks.

## [v0.1.6] - 2026-11-19

### Scope

- `pull-trunk-branches`

### Changed

- `pull-trunk-branches` reports each updated repository's abbreviated
  `old..new` SHA range, ready to paste into `git log`, and no longer prints a
  separate `changes:` line. `--dry-run` output uses the same format.
- `pull-trunk-branches` also refreshes a checked-out `release/next` branch.

## [v0.1.5] - 2026-09-28

### Scope

- repository release workflow
- `pull-trunk-branches`

### Added

- `pull-trunk-branches` discovers local clones and worktrees, safely gates
  updates on a clean selection, chooses a containing remote tip, and pulls
  incoming common trunk branches serially.
- `pull-trunk-branches --dry-run` previews live remote updates without
  changing selected repositories.

### Fixed

- `make release-lock` preserves the validated dependency lock during a
  version-only release and restores its own release files when a pre-commit
  check fails.

## [v0.1.4] - 2026-09-14

### Scope

- `ai-agent-launcher`
- `codex_fix`
- `bu`, `brew_diff`

### Added

- `ai-agent-launcher` supports Claude Code as a second agent adapter alongside
  Codex, configured through `[agents.claude]`. It supports `run`, persisted
  writable directories, a persisted permission-mode override, and session
  resume/fork/find using Claude Code's own session transcripts.
- `brew-update --dry-run` prints what would run without invoking `brew`;
  `--help` also now exits cleanly without running anything.

### Changed

- `bu` is renamed to `brew-update`; the name was insufficiently distinct for a
  global executable.
- `brew_diff` is renamed to `brew-diff` for kebab-case naming consistency with
  the other global executables.

### Removed

- `codex_fix` is no longer installed as a global console script; it is an
  infrequently used utility with a name too generic for a global executable.
  Run it from a checkout with `uv run python -m jetbrains.codex_fix` instead.

## [v0.1.3] - 2026-08-27

### Scope

- repository release workflow
- `ai-agent-launcher`

### Added

- `make release-lock VERSION=X.Y.Z` finalizes a matching Draft entry, updates
  release-version examples, validates the tagged distribution, commits the
  bounded release state, and pushes only a safe one-commit-ahead branch.
- `make release-lock` validates each actual Git push destination before
  publishing; if any destination is unsafe, it does not publish to that remote.
- `ai-agent-launcher launcher create --session-id` atomically creates a
  launcher pinned to a known existing session without a separate pin command.

### Changed

- Preparation helpers are best-effort runtime workspace setup. Relative helper
  paths resolve from their target worktree, and later helper loss or failure
  warns without blocking launcher execution, session forking, or worktree
  creation.

### Fixed

- `launcher create`, `launcher pin`, and `launcher adopt` reject empty session
  IDs with a command-line usage error.

## [v0.1.2] - 2026-08-26

### Scope

- `ai-agent-launcher`

### Added

- `worktree new --source-worktree-dir` selects a Git repository without
  requiring the command to run from that checkout.
- Launcher-creating commands accept `--sandbox-mode`; `launcher fork` and
  `launcher adopt` can also add or remove inherited launcher-local writable
  directories. `launcher sandbox` updates those settings on an existing
  launcher.
- Generated launchers change to their selected worktree before delegating to
  the installed runtime, so terminal multiplexer panes inherit that directory.

### Removed

- Launcher creation no longer accepts `--marker`. Existing v1 launcher
  metadata that contains a marker remains supported but is ignored and removed
  when the launcher is rewritten.

### Fixed

- The Codex adapter omits a configured writable root when it would overlap
  automatic Git metadata for the launched worktree, avoiding a Codex sandbox
  conflict with that metadata while retaining configured roots for unrelated
  worktrees.

## [v0.1.1] - 2026-08-26

### Scope

- `ai-agent-launcher`

### Added

- Root command help and installation documentation link to the AI-agent
  runtime activation guide.

## [v0.1.0] - 2026-08-25

### Scope

- `ai-agent-launcher`

### Added

- Initial Codex-backed workspace launcher, with generated-launcher lifecycle,
  Git-worktree creation, XDG configuration, static shell completion, and
  Git-tagged installation support.
