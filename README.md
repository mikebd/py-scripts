# mikebd's Python Scripts

A personal collection of small Python tools.

For simpler shell-first utilities, also check [`mikebd/bash-scripts`](https://github.com/mikebd/bash-scripts).
That repo is the lighter-weight Bash companion to this one and can act as a staging ground for utilities that may later be promoted into Python when they need more structure, tests, or packaging.

Currently tested only on Linux ([Pop!_OS](https://system76.com/pop/) 22.04).  `brew` commands currently assume formulas
only, cask support for `macOS` may be added in the future.

## Table of Contents

- [Requirements](#requirements)
- [Running scripts](#running-scripts)
- [Available Scripts](#available-scripts)
- [Development](#development)
  - [Architecture Decisions](#architecture-decisions)
  - [Release Notes](#release-notes)

## Requirements

- Python 3.13+
- [`uv`](https://github.com/astral-sh/uv)

## Running scripts

Scripts are run directly from the repository using `uv`, without installing anything globally.

From the repo root:

```bash
uv run brew-update
```

To make this convenient from anywhere, add an alias to your `.bashrc` or `.zshrc`:

```bash
alias bu='uv --project $HOME/src/mikebd/py/scripts run brew-update'
```

## Available Scripts

### AI Agent Launcher (`ai-agent-launcher`)

Creates and runs local AI coding-agent workspaces through an agent-neutral
core. The currently supported adapters are `claude` and `codex`. See the
[AI agent launcher guide](docs/ai-agent-launcher/README.md) for tagged installation,
configuration, and release guidance. For AI-agent discovery, source selection,
and runtime-help usage, see the
[AI agent runtime activation guide](https://github.com/mikebd/ai-agent-skills/blob/main/shared/references/agent-runtime/AI_AGENT_LAUNCHER.md).

### Brew Diff (`brew-diff <remote_host>`)

Campares manually installed Homebrew formulas betweel the local and remote hosts.

### Brew Info New Formula (`brew-update`)

One way I keep track of the evolving developer ecosystem is by paying close
attention to new packages as they become available. This script simplifies that process by
automating the display of `brew info` output for newly added formulas.

Recommended environment variable to prevent implicit updates: `HOMEBREW_NO_AUTO_UPDATE=1`

Use `brew-update --dry-run` to sanity-check the command without mutating
Homebrew state or requiring `brew` to be installed; `--help` also exits
cleanly without running anything.

#### brew-update Examples

Already up to date:

![bu - no new formulas.png](docs/images/bu-no-new-formulas.png)

New formula + outdated packages:

![bu - one new formula](docs/images/bu-one-new-formula.png)

#### brew-update Inspiration

```bash
#!/bin/bash

old_formulas=$(brew search --formula / | sort)
old_casks=$(brew search --cask / | sort)

brew update

new_formulas=$(brew search --formula / | sort)
new_casks=$(brew search --cask / | sort)

newly_added_formulas=$(comm -13 <(echo "$old_formulas") <(echo "$new_formulas"))
newly_added_casks=$(comm -13 <(echo "$old_casks") <(echo "$new_casks"))

echo "New Formulas:"
echo "$newly_added_formulas" | xargs brew info --formula
echo
echo "New Casks:"
echo "$newly_added_casks" | xargs brew info --cask
```

### JetBrains Codex Fix (`codex_fix`)

JetBrains IDEs bundle a Codex binary that can fail on Linux because of GLIBC incompatibilities. This script inspects cache folders (default `~/.cache/JetBrains`), extracts the latest `Codex CLI version mismatch` entry from each `idea.log`, downloads the matching musl Codex release from SourceForge, and installs it as `codex-x86_64-unknown-linux-gnu` inside the IDE cache so the IDE uses a compatible executable.

It is not installed as a global console script; run it via
`uv run python -m jetbrains.codex_fix` from a checkout of this repository.
Useful flags:
- `--cache-root` to point at a different JetBrains cache directory.
- `--ide-dir` (repeatable) to target specific IDE caches directly.
- `--all` to operate on every cache directory that matches any include/exclude filters instead of just one.
- `--include` / `--exclude` regexes to filter which IDE caches are touched.
- `--version` to override the parsed version and always install a specific Codex release.
- `--timeout-s` to control the download timeout.

Backups of existing binaries are created before replacement, and each install is verified by running the installed binary with `--version` so failures are reported per-IDE in the summary.

### Pull Trunk Branches (`pull-trunk-branches [--dry-run] [ROOT ...]`)

Recursively finds local Git clones and worktrees beneath the given roots (or
the current directory when no roots are supplied), then refreshes checked-out
`dev`, `develop`, `development`, `main`, `master`, and `release/next`
branches in ordinary repositories. Branch Context repositories, identified by
a Git worktree root named `.context` or ending in `-context`, are eligible
on any checked-out named branch. Detached HEADs are skipped.

Nested and hidden repositories are included. Git metadata directories and
ordinary directory symlinks encountered during recursion are skipped. An
explicitly supplied ordinary symlink is searched at its resolved root.
A symlink whose name or canonical target name identifies a Branch Context
repository is followed to its validated repository root, even outside the
search roots. Each canonical repository is updated at most once.

Discovery skips empty `.git` directories and continues searching their
containing directories for nested repositories. When permissions prevent
scanning an incidental directory and discovery finds no evidence of a Git
repository there, the command warns and continues. Permission failures at
search roots, apparent repositories, and required worktrees block the batch.
Other unexpected scan errors also block the batch. Invalid Git metadata, such
as a worktree pointer to missing metadata, blocks the batch with Git's diagnostic.

The command first checks every selected repository, every discovered Branch
Context target, and the nearest enclosing Git worktree of each discovered
Branch Context symlink, including source worktrees on feature branches and
untracked files in all required worktrees. If any required worktree is dirty
or cannot be inspected, or a discovered Git root cannot be validated, it
performs no remote inspection, fetches or pulls. The command checks and fetches
the full `refs/heads/<branch>` ref and skips missing remote branches. If a
fetched tip differs from the initial advertisement, the command checks the
branch again before using that tip. When multiple remotes have incoming
changes, it chooses the tip containing all other incoming tips. Equal tips
use the lexicographically first remote name, while divergent tips reject that
repository. Pulls run serially as `git pull . <inspected-tip>` to
integrate the already-fetched inspected commit without requesting it from the
remote again, while respecting the user's existing Git pull configuration.
Each updated repository is reported with an abbreviated `old..new` SHA range
that can be pasted into `git log`.

`--dry-run` contacts live remotes and applies the same selection rules in an
isolated temporary Git repository. It reports `would update` results with an
abbreviated `old..new` SHA range, preserving the selected repositories'
worktrees, indexes, refs, reflogs, `FETCH_HEAD` and object stores. The normal
global dirty-worktree gate still applies, with the same discovery, eligibility
and source-worktree checks. Temporary inspection state is cleaned up on normal and
graceful termination; an uncatchable process stop or host failure can leave
harmless, uniquely prefixed storage in the system temporary directory.

A fetch or post-fetch inspection failure prevents a pull for its repository,
but earlier successful fetches may leave normal fetch state, including
`FETCH_HEAD` or remote-tracking refs.

See the [pull-trunk-branches decision records](docs/pull-trunk-branches/adr/README.md)
for the Branch Context selection and cleanliness policy.

## Development

### Architecture Decisions

Durable repository decisions are recorded as [architecture decision
records](docs/adr/README.md). ADRs preserve the current rule, rationale,
alternatives, and consequences without turning routine implementation work
into permanent architecture policy. Accepted records retain their original
decision; later clarifications are dated amendments, while material changes
use a new superseding record.

### Release Notes

Tagged distribution releases and their affected command-line entry points are
recorded in the reverse-chronological [changelog](CHANGELOG.md). Draft entries
accumulate the externally meaningful scope of a planned release; published
entries retain their factual release record.

### Branch Context

This repository's optional Branch Context is maintained on the [`py-scripts-context` branch](https://github.com/mikebd/public-branch-context/tree/py-scripts-context) of the public Branch Context repository. It provides branch-scoped working context for coding-agent workflows, including resumability, decision traceability, handoffs, and reproducible investigations.

See the [Branch Context guidance](https://github.com/mikebd/ai-agent-skills/tree/main/shared/references/branch-context) for the overall model and conventions.

### Worktree preparation

Run `scripts/dx/setup-worktree-links.sh` from a secondary Git worktree to
link its missing `.context` path to the primary worktree's `.context`.
Existing files, directories and symlinks (including dangling symlinks) are
preserved. A missing source or a primary-worktree target is a successful no-op.
Each worktree has its own Python environment.

```bash
scripts/dx/setup-worktree-links.sh --dry-run
scripts/dx/setup-worktree-links.sh --target /path/to/secondary-worktree
```

For automatic preparation, pass `--prepare scripts/dx/setup-worktree-links.sh`
to `ai-agent-launcher launcher create`, `worktree new`, or `worktree stack`.
The launcher invokes the helper with `--target` and the selected worktree's
path. See [preparation helpers](docs/ai-agent-launcher/README.md#preparation-helpers).

This optional local development helper requires Bash, Git and a checkout of
[`mikebd/bash-scripts`](https://github.com/mikebd/bash-scripts) containing
`git/worktree-links.sh` and `lib/requirements.sh`. The default checkout is
`$HOME/src/mikebd/bash/scripts`. Set `MIKEBD_BASH_SCRIPTS_ROOT` to use a
different checkout. The same dependency is needed to run the local integration
test with `scripts/dx/test-worktree-links.sh`.

### Setup

```bash
uv run pre-commit install
```

### Makefile

A `Makefile` is provided for common development tasks. These commands use `uv` to run `ruff`, `pyright` and `pytest`
within the project environment.

| Command              | Description                                   |
|:---------------------|:----------------------------------------------|
| `make`               | Show the help menu (default)                  |
| `make test`          | Run `pytest` tests with coverage              |
| `make test-parallel` | Run `pytest` tests with coverage, using xdist |
| `make lint`          | Run `ruff` linting checks                     |
| `make typecheck`     | Run `pyright` static type analysis            |
| `make check`         | Run both linting and type checking            |
| `make fix`           | Automatically fix linting issues              |
| `make format`        | Format code with `ruff`                       |
| `make fmt`           | Fix, format, and run all checks (convenience) |
| `make build`         | Build source and wheel distributions          |
| `make release-check` | Validate release notes and a clean Git-tagged distribution installation |
| `make release-lock VERSION=X.Y.Z` | Finalize, validate, commit, and conditionally push a release |
| `make all`           | Run all non-mutating checks                   |

`make release-lock` is repository-local release automation, not an installed
command-line entry point. See the [AI agent launcher release
procedure](docs/ai-agent-launcher/README.md#release-procedure) for its release
boundary and the manual tag and public-install smoke-test steps that follow it.
