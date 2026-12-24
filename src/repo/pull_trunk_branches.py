"""Refresh trunk and permanent Branch Context branches in local Git repositories."""

from __future__ import annotations

import argparse
import errno
import os
import signal
import stat
import subprocess
import sys
import tempfile
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from types import FrameType

TRUNK_BRANCHES = ("dev", "develop", "development", "main", "master", "release/next")

_GIT_CONTEXT_ENVIRONMENT = (
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_COMMON_DIR",
    "GIT_DIR",
    "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_WORK_TREE",
)


@dataclass(frozen=True)
class _RemoteTip:
    remote: str
    tip: str
    incoming: int


@dataclass(frozen=True)
class _PullPlan:
    repository: Path
    branch: str
    tip: _RemoteTip
    old_head: str


@dataclass
class _Discovery:
    repositories: set[Path] = field(default_factory=set[Path])
    branch_contexts: set[Path] = field(default_factory=set[Path])
    sources: set[Path] = field(default_factory=set[Path])
    errors: dict[Path, str] = field(default_factory=dict[Path, str])
    warnings: dict[Path, str] = field(default_factory=dict[Path, str])

    def resolve(self, path: Path) -> Path | None:
        try:
            return path.resolve(strict=True)
        except (FileNotFoundError, NotADirectoryError):
            return None
        except OSError as error:
            if error.errno != errno.ELOOP:
                self.errors[path] = "unable to resolve discovery path"
            return None

    def validate(self, candidate: Path) -> bool:
        if candidate in self.repositories:
            return True
        marker = candidate / ".git"
        try:
            if stat.S_ISDIR(marker.lstat().st_mode):
                with os.scandir(marker) as entries:
                    if next(entries, None) is None:
                        return False
        except (FileNotFoundError, NotADirectoryError):
            return False
        except OSError as error:
            self.errors[candidate] = f"unable to inspect Git repository marker: {error}"
            return False
        try:
            root = _repository_root(candidate)
            if root == candidate:
                return True
            problem = f"Git reported worktree root {root}"
        except OSError as error:
            problem = str(error)
        self.errors[candidate] = f"unable to validate Git repository root: {problem}"
        return False

    def add_repository(self, candidate: Path) -> None:
        if self.validate(candidate):
            self.repositories.add(candidate)
            if _is_branch_context(candidate):
                self.branch_contexts.add(candidate)

    def scan_error(
        self,
        directory: Path,
        error: OSError,
        *,
        required: bool,
        has_marker: bool | None = None,
    ) -> None:
        if isinstance(error, (FileNotFoundError, NotADirectoryError)):
            return
        problem = f"unable to scan directory: {error}"
        if isinstance(error, PermissionError):
            if has_marker is None:
                try:
                    (directory / ".git").lstat()
                except (FileNotFoundError, NotADirectoryError, PermissionError):
                    has_marker = False
                except OSError as marker_error:
                    self.errors[directory] = (
                        f"unable to inspect Git repository marker: {marker_error}"
                    )
                    return
                else:
                    has_marker = True
                    self.add_repository(directory)
            if not (required or has_marker or directory in self.repositories):
                self.warnings.setdefault(directory, problem)
                return
        self.errors.setdefault(directory, problem)

    def add_context_symlink(self, link: Path, target: Path) -> None:
        try:
            is_directory = stat.S_ISDIR(target.stat().st_mode)
        except (FileNotFoundError, NotADirectoryError):
            return
        except OSError:
            self.errors[link] = "unable to inspect directory symlink target"
            return
        if not is_directory or not self.validate(target):
            return
        self.repositories.add(target)
        self.branch_contexts.add(target)

        # The source may be outside the search roots or be a linked worktree.
        # Skip empty .git directories and stop at the first validation failure.
        try:
            directory = link.parent.resolve(strict=True)
        except OSError:
            self.errors[link] = "unable to resolve symlink source directory"
            return
        for parent in (directory, *directory.parents):
            if self.validate(parent):
                self.sources.add(parent)
                break
            if parent in self.errors:
                break


def _git(repository: Path, arguments: list[str]) -> subprocess.CompletedProcess[str]:
    environment = {
        name: value for name, value in os.environ.items() if name not in _GIT_CONTEXT_ENVIRONMENT
    }
    return subprocess.run(
        ["git", *arguments],
        cwd=repository,
        capture_output=True,
        text=True,
        check=False,
        env=environment,
    )


def discover_repositories(search_roots: tuple[Path, ...] | list[Path]) -> tuple[Path, ...]:
    """Find validated, resolved local clone/worktree roots beneath search roots."""
    return tuple(sorted(_discover_repositories(search_roots).repositories))


def _is_branch_context(path: Path) -> bool:
    return path.name == ".context" or path.name.endswith("-context")


def _is_context_symlink(link: Path, target: Path) -> bool:
    return _is_branch_context(link) or _is_branch_context(target)


def _discover_repositories(search_roots: tuple[Path, ...] | list[Path]) -> _Discovery:
    discovery = _Discovery()
    visited: set[Path] = set()
    resolved_roots = [(supplied, discovery.resolve(supplied)) for supplied in search_roots]
    explicit_roots = {root for _, root in resolved_roots if root is not None}

    for supplied_root, root in resolved_roots:
        if root is None:
            continue
        try:
            if stat.S_ISLNK(supplied_root.lstat().st_mode) and _is_context_symlink(
                supplied_root, root
            ):
                discovery.add_context_symlink(supplied_root, root)
                continue
            if not stat.S_ISDIR(root.stat().st_mode):
                continue
        except OSError as error:
            discovery.scan_error(root, error, required=True)
            continue

        def on_walk_error(error: OSError, search_root: Path = root) -> None:
            directory = Path(error.filename) if error.filename is not None else search_root
            discovery.scan_error(directory, error, required=directory in explicit_roots)

        for current, directories, files in os.walk(
            root, topdown=True, onerror=on_walk_error, followlinks=False
        ):
            current_path = Path(current)
            if current_path in visited:
                directories.clear()
                continue
            visited.add(current_path)
            has_marker = ".git" in directories or ".git" in files
            if has_marker:
                discovery.add_repository(current_path)
            if ".git" in directories:
                directories.remove(".git")
            # os.walk can classify a symlink with an inaccessible target as
            # a file. Inspect BC-named entries in both lists.
            candidates = directories + [name for name in files if _is_branch_context(Path(name))]
            for name in candidates:
                link = current_path / name
                try:
                    is_symlink = stat.S_ISLNK(link.lstat().st_mode)
                except OSError as error:
                    discovery.scan_error(
                        current_path,
                        error,
                        required=current_path in explicit_roots,
                        has_marker=has_marker,
                    )
                    continue
                if is_symlink:
                    target = discovery.resolve(link)
                    if target is not None and _is_context_symlink(link, target):
                        discovery.add_context_symlink(link, target)
    return discovery


def _repository_root(candidate: Path) -> Path:
    result = _git(candidate, ["rev-parse", "--show-toplevel"])
    if result.returncode != 0:
        details = result.stderr.strip() or f"git rev-parse exited with status {result.returncode}"
        raise OSError(details)
    root = result.stdout.removesuffix("\n")
    if not root:
        raise OSError("Git did not report a worktree root")
    return Path(root).resolve()


def _branch(repository: Path) -> str | None:
    result = _git(repository, ["symbolic-ref", "--quiet", "HEAD"])
    if result.returncode == 1:
        return None
    reference = result.stdout.strip()
    if result.returncode != 0 or not reference.startswith("refs/heads/"):
        raise OSError("unable to inspect checked-out branch")
    return reference.removeprefix("refs/heads/")


def _head(repository: Path) -> str | None:
    result = _git(repository, ["rev-parse", "HEAD"])
    return result.stdout.strip() if result.returncode == 0 else None


def _preflight(repository: Path) -> str | None:
    result = _git(
        repository, ["--no-optional-locks", "status", "--porcelain", "--untracked-files=all"]
    )
    # Git can exit successfully while warning that it cannot read a directory.
    if result.returncode != 0 or result.stderr.strip():
        details = result.stderr.strip()
        return (
            f"unable to inspect worktree status: {details}"
            if details
            else ("unable to inspect worktree status")
        )
    return "worktree has local changes" if result.stdout else None


def _contains(repository: Path, ancestor: str, descendant: str) -> bool | None:
    result = _git(repository, ["merge-base", "--is-ancestor", ancestor, descendant])
    if result.returncode in (0, 1):
        return result.returncode == 0
    return None


def _remote_tips(
    repository: Path,
    branch: str,
    *,
    inspection_repository: Path | None = None,
) -> tuple[_RemoteTip, ...] | str:
    remotes_result = _git(repository, ["remote"])
    if remotes_result.returncode != 0:
        return "unable to inspect remotes"
    tips: list[_RemoteTip] = []
    remotes = sorted(line.strip() for line in remotes_result.stdout.splitlines() if line.strip())
    comparison_repository = inspection_repository or repository
    branch_ref = f"refs/heads/{branch}"
    branch_ref_column = f"\t{branch_ref}"
    for index, remote in enumerate(remotes):
        scratch_ref = f"refs/pull-trunk-branches/{index}"
        lookup = ["ls-remote", "--exit-code", remote, branch_ref]
        exists = _git(repository, lookup)
        if exists.returncode == 2:
            continue
        if exists.returncode != 0:
            return f"unable to inspect {remote}/{branch}"
        # ls-remote also matches ref-name suffixes, including those of tags.
        advertised = next(
            (line for line in exists.stdout.splitlines() if line.endswith(branch_ref_column)), None
        )
        if advertised is None:
            continue
        if inspection_repository is None:
            fetched = _git(repository, ["fetch", "--quiet", remote, branch_ref])
        else:
            remote_url = _git(repository, ["remote", "get-url", remote])
            if remote_url.returncode != 0:
                return f"unable to inspect {remote}/{branch}"
            fetched = _git(
                inspection_repository,
                [
                    "fetch",
                    "--quiet",
                    "--no-write-fetch-head",
                    remote_url.stdout.strip(),
                    f"{branch_ref}:{scratch_ref}",
                ],
            )
        if fetched.returncode != 0:
            return f"unable to fetch {remote}/{branch}"
        if inspection_repository is None:
            tip_result = _git(repository, ["rev-parse", "FETCH_HEAD"])
        else:
            tip_result = _git(inspection_repository, ["rev-parse", scratch_ref])
        if tip_result.returncode != 0:
            return f"unable to inspect fetched {remote}/{branch}"
        tip = tip_result.stdout.strip()
        # If the branch disappeared during fetch, Git can fall back to another ref.
        fetched_ref_line = f"{tip}{branch_ref_column}"
        if fetched_ref_line != advertised:
            current = _git(repository, lookup)
            if current.returncode != 0 or fetched_ref_line not in current.stdout.splitlines():
                return f"unable to verify fetched {remote}/{branch} as the remote branch tip"
        old_head = _head(repository)
        if old_head is None:
            return "unable to inspect HEAD"
        count_result = _git(
            comparison_repository,
            ["rev-list", "--count", f"{old_head}..{tip}"],
        )
        if count_result.returncode != 0:
            return f"unable to count incoming commits from {remote}/{branch}"
        try:
            incoming = int(count_result.stdout.strip())
        except ValueError:
            return f"invalid incoming commit count from {remote}/{branch}"
        if incoming:
            tips.append(_RemoteTip(remote, tip, incoming))
    return tuple(tips)


def _select_tip(repository: Path, tips: tuple[_RemoteTip, ...]) -> _RemoteTip | str | None:
    if not tips:
        return None
    for candidate in sorted(tips, key=lambda tip: tip.remote):
        relations = [_contains(repository, other.tip, candidate.tip) for other in tips]
        if all(relation is True for relation in relations):
            return candidate
        if any(relation is None for relation in relations):
            return "unable to compare incoming remote tips"
    return "incoming remote tips diverge"


def _inspect(
    repository: Path,
    branch: str,
    *,
    inspection_repository: Path | None = None,
) -> _PullPlan | str | None:
    old_head = _head(repository)
    if old_head is None:
        return "unable to inspect HEAD"
    tips = _remote_tips(repository, branch, inspection_repository=inspection_repository)
    if isinstance(tips, str):
        return tips
    selected = _select_tip(inspection_repository or repository, tips)
    if isinstance(selected, str):
        return selected
    if selected is None:
        return None
    return _PullPlan(repository, branch, selected, old_head)


def _report_success(plan: _PullPlan, new_head: str, incoming: int) -> str:
    return (
        f"{plan.repository}: {plan.tip.remote}/{plan.branch} updated {incoming} commits\n"
        f"  {plan.old_head[:7]}..{new_head[:7]}"
    )


def _report_preview(plan: _PullPlan) -> str:
    return (
        f"{plan.repository}: {plan.tip.remote}/{plan.branch} would update "
        f"{plan.tip.incoming} commits\n"
        f"  {plan.old_head[:7]}..{plan.tip.tip[:7]}"
    )


def _preview(repository: Path, branch: str) -> tuple[str | None, str | None]:
    try:
        temporary_directory = tempfile.TemporaryDirectory(prefix="pull-trunk-branches-dry-run-")
    except OSError:
        return None, "unable to create isolated inspection repository"
    try:
        with temporary_directory as temporary_path:
            inspection_repository = Path(temporary_path) / "inspection.git"
            cloned = _git(
                Path(temporary_path),
                [
                    "clone",
                    "--bare",
                    "--shared",
                    "--quiet",
                    str(repository),
                    str(inspection_repository),
                ],
            )
            if cloned.returncode != 0:
                return None, "unable to create isolated inspection repository"
            plan = _inspect(
                repository,
                branch,
                inspection_repository=inspection_repository,
            )
            if isinstance(plan, str):
                return None, plan
            if plan is None:
                return None, None
            return _report_preview(plan), None
    except OSError:
        return None, "unable to clean isolated inspection repository"


def _process(repository: Path, branch: str) -> tuple[str | None, str | None]:
    plan = _inspect(repository, branch)
    if isinstance(plan, str):
        return None, plan
    if plan is None:
        return None, None
    current_branch = _branch(repository)
    if current_branch != plan.branch:
        return None, "branch changed during inspection; refusing to pull"
    current_head = _head(repository)
    if current_head != plan.old_head:
        return None, "HEAD changed during inspection; refusing to pull"
    pulled = _git(repository, ["pull", ".", plan.tip.tip])
    if pulled.returncode != 0:
        details = pulled.stderr.strip() or pulled.stdout.strip() or "git pull failed"
        return None, details
    new_head = _head(repository)
    if new_head is None:
        return None, "unable to inspect HEAD after pull"
    if new_head == plan.old_head:
        return None, "pull completed without changing HEAD"
    count_result = _git(repository, ["rev-list", "--count", f"{plan.old_head}..FETCH_HEAD"])
    if count_result.returncode != 0:
        return None, "unable to count incoming commits after pull"
    try:
        incoming = int(count_result.stdout.strip())
    except ValueError:
        return None, "invalid incoming commit count after pull"
    return _report_success(plan, new_head, incoming), None


def _terminate(signum: int, _frame: FrameType | None) -> None:
    raise SystemExit(128 + signum)


@contextmanager
def _graceful_termination() -> Generator[None]:
    previous_handlers: dict[int, Callable[[int, FrameType | None], object] | int | None] = {}
    try:
        for termination_signal in (signal.SIGTERM, signal.SIGHUP):
            previous_handlers[termination_signal] = signal.signal(termination_signal, _terminate)
        yield
    finally:
        for termination_signal, previous_handler in previous_handlers.items():
            signal.signal(termination_signal, previous_handler)


def _run_selected(
    selected: list[tuple[Path, str]],
    processor: Callable[[Path, str], tuple[str | None, str | None]],
) -> int:
    diagnostics = False
    for repository, branch in selected:
        try:
            report, problem = processor(repository, branch)
        except OSError as error:
            report, problem = None, str(error)
        if problem is not None:
            print(f"error: {repository}: {problem}", file=sys.stderr)
            diagnostics = True
        elif report is not None:
            print(report)
    return 1 if diagnostics else 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pull-trunk-branches",
        description=(
            "Refresh common trunk branches in local Git worktrees and any named branch "
            "in Branch Context repositories (.context or *-context). "
            "Branch Context symlink targets and enclosing source worktrees must be clean."
        ),
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="inspect live remote tips without modifying selected repositories",
    )
    parser.add_argument("search_roots", nargs="*", type=Path, metavar="ROOT")
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run the trunk-branch refresh command."""
    arguments = _build_parser().parse_args(argv)
    roots = tuple(arguments.search_roots) or (Path.cwd(),)
    discovery = _discover_repositories(roots)
    selected: list[tuple[Path, str]] = []
    errors = discovery.errors
    required_clean = discovery.branch_contexts | discovery.sources
    for repository in sorted(discovery.repositories):
        try:
            branch = _branch(repository)
        except OSError as error:
            errors[repository] = str(error)
            continue
        if branch is not None and (
            branch in TRUNK_BRANCHES or repository in discovery.branch_contexts
        ):
            selected.append((repository, branch))
            required_clean.add(repository)

    for repository in sorted(required_clean):
        try:
            problem = _preflight(repository)
        except OSError as error:
            problem = str(error)
        if problem is not None:
            errors.setdefault(repository, problem)
    for directory, problem in sorted(discovery.warnings.items()):
        if directory not in errors:
            print(f"warning: {directory}: {problem}", file=sys.stderr)
    if errors:
        for repository, problem in sorted(errors.items()):
            print(f"error: {repository}: {problem}", file=sys.stderr)
        return 1

    if arguments.dry_run:
        with _graceful_termination():
            return _run_selected(selected, _preview)
    return _run_selected(selected, _process)


if __name__ == "__main__":
    raise SystemExit(main())
