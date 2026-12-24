import errno
import os
import signal
import subprocess
from collections.abc import Iterator
from contextlib import nullcontext
from pathlib import Path
from typing import Any

import pytest
from pytest_mock import MockerFixture

from repo import pull_trunk_branches as command


def _git(path: Path, *arguments: str) -> None:
    subprocess.run(["git", *arguments], cwd=path, check=True, capture_output=True)


def _git_text(path: Path, *arguments: str) -> str:
    result = subprocess.run(
        ["git", *arguments],
        cwd=path,
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


def _commit(path: Path, name: str = "file") -> None:
    (path / name).write_text(name, encoding="utf-8")
    _git(path, "add", name)
    _git(
        path,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.invalid",
        "commit",
        "-m",
        name,
    )


def _repository_with_incoming_commit(
    tmp_path: Path, name: str = "repository", branch: str = "main"
) -> tuple[Path, str]:
    tmp_path.mkdir(exist_ok=True)
    remote = tmp_path / "remote.git"
    _git(tmp_path, "init", "--bare", str(remote))
    _git(remote, "symbolic-ref", "HEAD", f"refs/heads/{branch}")
    repository = tmp_path / name
    repository.mkdir()
    _git(repository, "init", "-b", branch)
    _commit(repository, "base")
    _git(repository, "remote", "add", "origin", str(remote))
    _git(repository, "push", "-u", "origin", branch)
    updater = tmp_path / "updater"
    _git(tmp_path, "clone", str(remote), str(updater))
    _commit(updater, "incoming")
    tip = _git_text(updater, "rev-parse", "HEAD")
    _git(updater, "push", "origin", branch)
    return repository, tip


def _git_state(repository: Path) -> tuple[str, str, str, str, bytes | None]:
    fetch_head = Path(_git_text(repository, "rev-parse", "--git-path", "FETCH_HEAD"))
    if not fetch_head.is_absolute():
        fetch_head = repository / fetch_head
    return (
        _git_text(repository, "rev-parse", "HEAD"),
        _git_text(repository, "status", "--porcelain", "--untracked-files=all"),
        _git_text(repository, "for-each-ref", "--format=%(refname) %(objectname)"),
        _git_text(repository, "reflog", "show", "--format=%H"),
        fetch_head.read_bytes() if fetch_head.exists() else None,
    )


def test_git_clears_inherited_git_context(
    mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in command._GIT_CONTEXT_ENVIRONMENT:
        monkeypatch.setenv(name, "inherited")
    monkeypatch.setenv("UNRELATED_VARIABLE", "preserved")
    run = mocker.patch.object(
        command.subprocess,
        "run",
        return_value=subprocess.CompletedProcess([], 0, "", ""),
    )

    command._git(Path("repo"), ["status"])

    environment = run.call_args.kwargs["env"]
    assert "UNRELATED_VARIABLE" in environment
    assert all(name not in environment for name in command._GIT_CONTEXT_ENVIRONMENT)


def test_dry_run_reports_update_without_changing_repository(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    repository, tip = _repository_with_incoming_commit(tmp_path)
    old_head = _git_text(repository, "rev-parse", "HEAD")
    before = _git_state(repository)
    temporary_root = tmp_path / "temporary"
    temporary_root.mkdir()
    monkeypatch.setattr(command.tempfile, "tempdir", str(temporary_root))

    assert command.main(["--dry-run", str(repository)]) == 0

    assert capsys.readouterr().out == (
        f"{repository}: origin/main would update 1 commits\n  {old_head[:7]}..{tip[:7]}\n"
    )
    assert _git_state(repository) == before
    assert list(temporary_root.iterdir()) == []


def test_dry_run_supports_linked_worktree(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repository, tip = _repository_with_incoming_commit(tmp_path)
    _git(repository, "checkout", "-b", "side")
    worktree = tmp_path / "linked-worktree"
    _git(repository, "worktree", "add", str(worktree), "main")
    old_head = _git_text(worktree, "rev-parse", "HEAD")
    before = _git_state(worktree)

    assert command.main(["--dry-run", str(worktree)]) == 0

    assert f"  {old_head[:7]}..{tip[:7]}" in capsys.readouterr().out
    assert _git_state(worktree) == before


def test_dry_run_and_real_update_fetch_branch_when_tag_has_same_name(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repository, tip = _repository_with_incoming_commit(tmp_path)
    updater = tmp_path / "updater"
    _git(updater, "checkout", "--detach", "HEAD^")
    _commit(updater, "tag-only")
    _git(updater, "tag", "main")
    _git(updater, "push", "origin", "refs/tags/main")
    assert _git_text(updater, "rev-parse", "refs/tags/main") != tip
    before = _git_state(repository)

    assert command.main(["--dry-run", str(repository)]) == 0
    preview = capsys.readouterr().out
    assert preview == (
        f"{repository}: origin/main would update 1 commits\n  {before[0][:7]}..{tip[:7]}\n"
    )
    assert _git_state(repository) == before

    assert command.main([str(repository)]) == 0
    assert capsys.readouterr().out == preview.replace("would update", "updated")
    assert _git_text(repository, "rev-parse", "HEAD") == tip


def test_skips_missing_branch_when_tag_matches_ls_remote_pattern(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repository, _ = _repository_with_incoming_commit(tmp_path)
    updater = tmp_path / "updater"
    _git(updater, "tag", "refs/heads/main")
    _git(updater, "push", "origin", "refs/tags/refs/heads/main")
    _git(tmp_path / "remote.git", "update-ref", "-d", "refs/heads/main")
    before = _git_state(repository)

    for options in (["--dry-run"], []):
        assert command.main([*options, str(repository)]) == 0
        captured = capsys.readouterr()
        assert captured.out == captured.err == ""
        assert _git_state(repository) == before


@pytest.mark.parametrize("dry_run", [False, True])
def test_rejects_tag_fetched_after_remote_branch_disappears(
    tmp_path: Path, mocker: MockerFixture, capsys: pytest.CaptureFixture[str], dry_run: bool
) -> None:
    repository, _ = _repository_with_incoming_commit(tmp_path)
    remote = tmp_path / "remote.git"
    updater = tmp_path / "updater"
    _commit(updater, "tag-only")
    _git(updater, "tag", "refs/heads/main")
    _git(updater, "push", "origin", "refs/tags/refs/heads/main")
    before = _git_state(repository)
    original_git = command._git

    def delete_before_fetch(path: Path, arguments: list[str]) -> subprocess.CompletedProcess[str]:
        if arguments[0] == "fetch":
            _git(remote, "update-ref", "-d", "refs/heads/main")
        return original_git(path, arguments)

    mocker.patch.object(command, "_git", side_effect=delete_before_fetch)
    options = ["--dry-run"] if dry_run else []

    assert command.main([*options, str(repository)]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err in {
        f"error: {repository}: unable to verify fetched origin/main as the remote branch tip\n",
        f"error: {repository}: unable to fetch origin/main\n",
    }
    assert _git_text(repository, "rev-parse", "HEAD") == before[0]
    if dry_run:
        assert _git_state(repository) == before


def test_discover_repositories_includes_nested_clone_and_worktree(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.mkdir()
    _git(source, "init", "-b", "main")
    _commit(source)
    nested = tmp_path / "nested"
    nested.mkdir()
    _git(nested, "clone", str(source), str(nested / "clone"))
    worktree = nested / "worktree"
    _git(source, "worktree", "add", str(worktree), "-b", "worktree-branch")

    expected = tuple(sorted((source, nested / "clone", worktree)))
    assert command.discover_repositories([tmp_path]) == expected


def _init_repository(path: Path, branch: str = "main") -> Path:
    path.mkdir(parents=True)
    _git(path, "init", "-b", branch)
    _commit(path)
    return path


def test_discovery_and_selection_include_branch_contexts(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    ordinary = _init_repository(tmp_path / "ordinary")
    hidden = _init_repository(ordinary / ".context")
    sibling = _init_repository(tmp_path / "project-context", "project")
    feature = _init_repository(tmp_path / "feature", "feat/example")
    detached = _init_repository(tmp_path / "detached-context")
    _git(detached, "checkout", "--detach")
    # Ignore the nested repository in its containing worktree.
    (ordinary / ".git/info/exclude").write_text(".context/\n")
    process = mocker.patch.object(command, "_process", return_value=(None, None))

    assert command.discover_repositories([tmp_path]) == tuple(
        sorted((ordinary, hidden, sibling, feature, detached))
    )
    assert command.main([str(tmp_path)]) == 0
    assert {call.args for call in process.call_args_list} == {
        (ordinary, "main"),
        (hidden, "main"),
        (sibling, "project"),
    }


def test_symlink_discovery_recognizes_names_and_canonical_targets(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    search = tmp_path / "search"
    first = _init_repository(search / "first", "feature")
    second = _init_repository(search / "second", "feature")
    context = _init_repository(tmp_path / "external-context", "permanent")
    ordinary_named_target = _init_repository(tmp_path / "external", "other")
    ordinary = _init_repository(tmp_path / "ordinary")
    (first / ".context").symlink_to("../../external-context", target_is_directory=True)
    (second / "alias").symlink_to("../first/.context", target_is_directory=True)
    (second / "named-context").symlink_to("../../external", target_is_directory=True)
    (second / "ignored").symlink_to(ordinary, target_is_directory=True)
    for source in (first, second):
        (source / ".git/info/exclude").write_text(".context\nalias\nnamed-context\nignored\n")
    discovery = command._discover_repositories([search, first, context, first / ".context"])
    assert discovery.repositories == {first, second, context, ordinary_named_target}
    assert discovery.branch_contexts == {context, ordinary_named_target}
    assert discovery.sources == {first, second}
    assert discovery.errors == {}

    preflight = mocker.spy(command, "_preflight")
    process = mocker.patch.object(command, "_process", return_value=(None, None))
    assert command.main([str(search), str(first), str(context), str(first / ".context")]) == 0
    assert {call.args for call in process.call_args_list} == {
        (context, "permanent"),
        (ordinary_named_target, "other"),
    }
    assert process.call_count == 2
    assert {call.args[0] for call in preflight.call_args_list} == discovery.repositories
    assert preflight.call_count == 4


def test_explicit_ordinary_symlink_searches_its_resolved_root(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    ordinary = _init_repository(workspace / "repository")
    context = _init_repository(workspace / ".context", "permanent")
    alias = tmp_path / "alias"
    alias.symlink_to(workspace, target_is_directory=True)
    assert command.discover_repositories([alias]) == tuple(sorted((ordinary, context)))


@pytest.mark.parametrize("explicit", [False, True])
def test_inaccessible_context_symlink_blocks_updates(
    tmp_path: Path, mocker: MockerFixture, capsys: pytest.CaptureFixture[str], explicit: bool
) -> None:
    target = _init_repository(tmp_path / "private" / "target-context")
    root = tmp_path / "search"
    root.mkdir()
    link = root / ".context"
    link.symlink_to(target)
    valid = _init_repository(tmp_path / "valid")
    inspect = mocker.patch.object(command, "_inspect")
    target.parent.chmod(0)
    try:
        if os.access(target, os.F_OK):
            pytest.skip("filesystem permissions do not restrict this process")
        assert command.main([str(link if explicit else root), str(valid)]) == 1
        assert f"{link}: unable to resolve discovery path" in capsys.readouterr().err
        inspect.assert_not_called()
    finally:
        target.parent.chmod(0o700)


def test_symlink_source_resolution_failure_blocks_updates(
    tmp_path: Path, mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    source = _init_repository(tmp_path / "source", "feature")
    target = _init_repository(tmp_path / "target-context")
    link = source / ".context"
    link.symlink_to(target)
    original_resolve = Path.resolve

    def failing_resolve(path: Path, *, strict: bool = False) -> Path:
        if path == source:
            raise PermissionError("source unavailable")
        return original_resolve(path, strict=strict)

    mocker.patch.object(Path, "resolve", autospec=True, side_effect=failing_resolve)
    inspect = mocker.patch.object(command, "_inspect")
    assert command.main([str(link)]) == 1
    assert f"{link}: unable to resolve symlink source directory" in capsys.readouterr().err
    inspect.assert_not_called()


def test_nearest_linked_source_worktree_is_checked(
    tmp_path: Path, mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    primary = _init_repository(tmp_path / "primary")
    enclosing = _init_repository(tmp_path / "enclosing")
    source = enclosing / "linked"
    _git(primary, "worktree", "add", "-b", "feature", str(source))
    target = _init_repository(tmp_path / "target-context", "permanent")
    link = source / ".context"
    link.symlink_to(target)
    (primary / ".git/info/exclude").write_text(".context\n")
    (enclosing / "untracked").write_text("dirty outer repository")
    process = mocker.patch.object(command, "_process", return_value=(None, None))
    assert command.main([str(link)]) == 0
    process.assert_called_once_with(target, "permanent")
    process.reset_mock()
    (source / "untracked").write_text("dirty nearest source")
    assert command.main([str(link)]) == 1
    assert f"{source}: worktree has local changes" in capsys.readouterr().err
    process.assert_not_called()


def test_unreadable_source_directory_status_warning_blocks_updates(
    tmp_path: Path, mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    source = _init_repository(tmp_path / "source", "feature")
    target = _init_repository(tmp_path / "target-context", "permanent")
    link = source / ".context"
    link.symlink_to(target)
    (source / ".git/info/exclude").write_text(".context\n")
    private = source / "private"
    private.mkdir()
    (private / "untracked").write_text("dirty")
    private.chmod(0)
    inspect = mocker.patch.object(command, "_inspect")
    try:
        if os.access(private, os.R_OK):
            pytest.skip("filesystem permissions do not restrict this process")
        assert command.main([str(link)]) == 1
        errors = capsys.readouterr().err
        assert f"{source}: unable to inspect worktree status" in errors
        inspect.assert_not_called()
    finally:
        private.chmod(0o700)


@pytest.mark.parametrize("dry_run", [False, True])
@pytest.mark.parametrize("dirty", ["source", "target", "other-source", "detached-target"])
def test_dirty_branch_context_or_source_blocks_every_remote_operation(
    tmp_path: Path,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
    dry_run: bool,
    dirty: str,
) -> None:
    source = _init_repository(tmp_path / "source", "feature")
    other_source = _init_repository(tmp_path / "other-source", "feature")
    target = _init_repository(tmp_path / "target-context", "permanent")
    trunk = _init_repository(tmp_path / "trunk")
    for worktree in (source, other_source):
        nested = worktree / "nested"
        nested.mkdir()
        (nested / ".context").symlink_to(target, target_is_directory=True)
        (worktree / ".git/info/exclude").write_text("nested/.context\n")
    if dirty == "detached-target":
        _git(target, "checkout", "--detach")
    dirty_path = {
        "source": source,
        "target": target,
        "other-source": other_source,
        "detached-target": target,
    }[dirty]
    (dirty_path / "untracked").write_text("dirty")
    # Only the symlinks are supplied, leaving the source worktrees outside
    # the search roots.
    args = [str(source / "nested/.context"), str(other_source / "nested/.context"), str(trunk)]
    if dry_run:
        args.insert(0, "--dry-run")
    git = mocker.spy(command, "_git")

    assert command.main(args) == 1
    assert f"{dirty_path}: worktree has local changes" in capsys.readouterr().err
    assert all(
        call.args[1][0] in {"rev-parse", "symbolic-ref", "--no-optional-locks"}
        for call in git.call_args_list
    )


@pytest.mark.parametrize("dry_run", [False, True])
def test_empty_git_marker_allows_nested_repository_discovery(
    tmp_path: Path, mocker: MockerFixture, capsys: pytest.CaptureFixture[str], dry_run: bool
) -> None:
    (tmp_path / ".git").mkdir()
    nested = _init_repository(tmp_path / "nested")
    processor = mocker.patch.object(
        command, "_preview" if dry_run else "_process", return_value=(None, None)
    )
    args = ["--dry-run", str(tmp_path)] if dry_run else [str(tmp_path)]

    assert command.discover_repositories([tmp_path]) == (nested,)
    assert command.main(args) == 0
    assert capsys.readouterr().err == ""
    processor.assert_called_once_with(nested, "main")


def test_nonempty_invalid_git_directory_blocks_updates(
    tmp_path: Path, mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    marker = tmp_path / ".git"
    marker.mkdir()
    (marker / "leftover").touch()
    _init_repository(tmp_path / "nested")
    inspect = mocker.patch.object(command, "_inspect")

    assert command.main([str(tmp_path)]) == 1
    assert f"{tmp_path}: unable to validate Git repository root: fatal:" in capsys.readouterr().err
    inspect.assert_not_called()


def test_git_symlink_to_empty_directory_blocks_updates(
    tmp_path: Path, mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    (tmp_path / ".git").symlink_to(empty, target_is_directory=True)
    _init_repository(tmp_path / "nested")
    inspect = mocker.patch.object(command, "_inspect")

    assert command.main([str(tmp_path)]) == 1
    assert f"{tmp_path}: unable to validate Git repository root: fatal:" in capsys.readouterr().err
    inspect.assert_not_called()


def test_unreadable_git_directory_blocks_updates(
    tmp_path: Path, mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    marker = tmp_path / ".git"
    marker.mkdir()
    _init_repository(tmp_path / "nested")
    inspect = mocker.patch.object(command, "_inspect")
    marker.chmod(0)
    try:
        if os.access(marker, os.R_OK):
            pytest.skip("filesystem permissions do not restrict this process")
        assert command.main([str(tmp_path)]) == 1
        assert f"{tmp_path}: unable to inspect Git repository marker" in capsys.readouterr().err
        inspect.assert_not_called()
    finally:
        marker.chmod(0o700)


@pytest.mark.parametrize("explicit", [False, True])
def test_unlistable_directory_without_visible_git_marker(
    tmp_path: Path, mocker: MockerFixture, capsys: pytest.CaptureFixture[str], explicit: bool
) -> None:
    repository = _init_repository(tmp_path / "repository")
    private = tmp_path / "private"
    private.mkdir()
    process = mocker.patch.object(command, "_process", return_value=(None, None))
    roots = [str(tmp_path), str(private)] if explicit else [str(tmp_path)]
    private.chmod(0)
    try:
        if os.access(private, os.R_OK):
            pytest.skip("filesystem permissions do not restrict this process")
        assert command.main(roots) == int(explicit)
        severity = "error" if explicit else "warning"
        assert f"{severity}: {private}: unable to scan directory" in capsys.readouterr().err
        if explicit:
            process.assert_not_called()
        else:
            process.assert_called_once_with(repository, "main")
    finally:
        private.chmod(0o700)


def test_unlistable_worktree_with_visible_git_marker_blocks_updates(
    tmp_path: Path, mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    private = _init_repository(tmp_path / "private")
    _init_repository(tmp_path / "repository")
    validate = mocker.spy(command, "_repository_root")
    process = mocker.patch.object(command, "_process")
    private.chmod(0o100)
    try:
        if os.access(private, os.R_OK):
            pytest.skip("filesystem permissions do not restrict this process")
        assert (private / ".git").is_dir()
        assert command.main([str(tmp_path)]) == 1
        assert f"error: {private}: unable to scan directory" in capsys.readouterr().err
        validate.assert_any_call(private)
        process.assert_not_called()
    finally:
        private.chmod(0o700)


@pytest.mark.parametrize("git_marker", [False, True])
def test_listable_directory_with_unsearchable_entries(
    tmp_path: Path, mocker: MockerFixture, capsys: pytest.CaptureFixture[str], git_marker: bool
) -> None:
    repository = _init_repository(tmp_path / "repository")
    private = tmp_path / "private"
    private.mkdir()
    (private / ".context").symlink_to(tmp_path / "missing")
    if git_marker:
        (private / ".git").mkdir()
    process = mocker.patch.object(command, "_process", return_value=(None, None))
    private.chmod(0o400)
    try:
        if os.access(private, os.X_OK):
            pytest.skip("filesystem permissions do not restrict this process")
        assert ".context" in os.listdir(private)
        assert command.main([str(tmp_path)]) == int(git_marker)
        errors = capsys.readouterr().err
        if git_marker:
            assert f"error: {private}: unable to inspect Git repository marker" in errors
            process.assert_not_called()
        else:
            assert f"warning: {private}: unable to scan directory" in errors
            process.assert_called_once_with(repository, "main")
    finally:
        private.chmod(0o700)


def test_unexpected_scan_error_blocks_updates(
    tmp_path: Path, mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    _init_repository(tmp_path / "repository")
    incidental = tmp_path / "incidental"
    incidental.mkdir()
    original_scandir = os.scandir

    def failing_scandir(path: str | Path) -> Iterator[os.DirEntry[str]]:
        if Path(path) == incidental:
            raise OSError(errno.EIO, "I/O error", str(incidental))
        return original_scandir(path)

    mocker.patch.object(os, "scandir", side_effect=failing_scandir)
    process = mocker.patch.object(command, "_process")

    assert command.main([str(tmp_path)]) == 1
    assert f"error: {incidental}: unable to scan directory" in capsys.readouterr().err
    process.assert_not_called()


@pytest.mark.parametrize("dry_run", [False, True])
def test_invalid_targets_are_skipped_but_invalid_git_markers_block(
    tmp_path: Path, mocker: MockerFixture, capsys: pytest.CaptureFixture[str], dry_run: bool
) -> None:
    good = _init_repository(tmp_path / "good")
    subdirectory = good / "subdirectory"
    subdirectory.mkdir()
    links = tmp_path / "links"
    links.mkdir()
    (links / "dangling-context").symlink_to(tmp_path / "missing")
    (links / "subdir-context").symlink_to(subdirectory)
    (links / "loop-context").symlink_to("loop-context")
    assert command.discover_repositories([links, tmp_path / "missing"]) == ()
    broken = tmp_path / "broken-context"
    broken.mkdir()
    (broken / ".git").write_text("gitdir: missing")
    (links / ".context").symlink_to(broken)
    git_error = command._git(broken, ["rev-parse", "--show-toplevel"]).stderr.strip()
    assert git_error
    git = mocker.spy(command, "_git")
    args = [str(links), str(good)]
    if dry_run:
        args.insert(0, "--dry-run")
    assert command.main(args) == 1
    errors = capsys.readouterr().err
    assert f"{broken}: unable to validate Git repository root: {git_error}" in errors
    assert all(
        call.args[1][0] in {"rev-parse", "symbolic-ref", "--no-optional-locks"}
        for call in git.call_args_list
    )


def test_branch_and_status_inspection_failures_gate_updates(
    tmp_path: Path, mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    branch_failure = _init_repository(tmp_path / "branch-context")
    status_failure = _init_repository(tmp_path / "status-context")
    valid = _init_repository(tmp_path / "valid")
    original_git = command._git

    def failing_git(repository: Path, arguments: list[str]) -> subprocess.CompletedProcess[str]:
        if (
            repository == branch_failure and arguments[0] in {"symbolic-ref", "--no-optional-locks"}
        ) or (repository == status_failure and arguments[0] == "--no-optional-locks"):
            return subprocess.CompletedProcess([], 128, "", "failure")
        return original_git(repository, arguments)

    mocker.patch.object(command, "_git", side_effect=failing_git)
    inspect = mocker.patch.object(command, "_inspect")
    assert command.main([str(valid), str(branch_failure), str(status_failure)]) == 1
    errors = capsys.readouterr().err
    assert f"{branch_failure}: unable to inspect checked-out branch" in errors
    assert f"{status_failure}: unable to inspect worktree status" in errors
    inspect.assert_not_called()


def test_branch_context_dry_run_and_real_update(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    context, tip = _repository_with_incoming_commit(
        tmp_path / "remote-setup", "project-context", "permanent"
    )
    source = _init_repository(tmp_path / "source", "feature")
    link = source / ".context"
    link.symlink_to(context, target_is_directory=True)
    (source / ".git/info/exclude").write_text(".context\n")
    old_head = _git_text(context, "rev-parse", "HEAD")
    before = _git_state(context)
    source_before = _git_state(source)
    git_dir = context / ".git"
    index_before = (git_dir / "index").read_bytes()
    objects_before = {
        path.relative_to(git_dir): path.read_bytes()
        for path in (git_dir / "objects").rglob("*")
        if path.is_file()
    }
    # Force a stat-cache refresh opportunity without changing tracked content.
    (context / "base").touch()
    args = [str(link), str(source), str(context)]

    assert command.main(["--dry-run", *args]) == 0
    preview = capsys.readouterr().out
    assert preview == (
        f"{context}: origin/permanent would update 1 commits\n  {old_head[:7]}..{tip[:7]}\n"
    )
    assert (git_dir / "index").read_bytes() == index_before
    assert {
        path.relative_to(git_dir): path.read_bytes()
        for path in (git_dir / "objects").rglob("*")
        if path.is_file()
    } == objects_before
    assert _git_state(context) == before
    assert _git_state(source) == source_before

    assert command.main(args) == 0
    assert capsys.readouterr().out == preview.replace("would update", "updated")
    assert _git_text(context, "rev-parse", "HEAD") == tip
    assert _git_state(source) == source_before


def test_select_tip_prefers_containing_tip(mocker: MockerFixture) -> None:
    tips = (
        command._RemoteTip("origin", "ancestor", 1),
        command._RemoteTip("backup", "descendant", 2),
    )

    def contains_side_effect(_repository: Path, ancestor: str, descendant: str) -> bool:
        return (ancestor, descendant) in {
            ("ancestor", "ancestor"),
            ("ancestor", "descendant"),
            ("descendant", "descendant"),
        }

    contains = mocker.patch.object(
        command,
        "_contains",
        side_effect=contains_side_effect,
    )

    assert command._select_tip(Path("repo"), tips) == tips[1]
    contains.assert_any_call(Path("repo"), "ancestor", "descendant")


def test_select_tip_prefers_lexical_remote_for_equal_tips(mocker: MockerFixture) -> None:
    tips = (
        command._RemoteTip("zulu", "tip", 2),
        command._RemoteTip("alpha", "tip", 2),
    )

    mocker.patch.object(command, "_contains", return_value=True)

    assert command._select_tip(Path("repo"), tips) == tips[1]


def test_select_tip_rejects_divergence(mocker: MockerFixture) -> None:
    tips = (
        command._RemoteTip("origin", "left", 1),
        command._RemoteTip("backup", "right", 1),
    )
    mocker.patch.object(command, "_contains", return_value=False)
    assert command._select_tip(Path("repo"), tips) == "incoming remote tips diverge"


def test_remote_tips_silently_skips_missing_branch(mocker: MockerFixture) -> None:
    def fake_git(repository: Path, arguments: list[str]) -> subprocess.CompletedProcess[str]:
        if arguments == ["remote"]:
            return subprocess.CompletedProcess([], 0, "origin\nbackup\n", "")
        if arguments[:2] == ["ls-remote", "--exit-code"] and arguments[2] == "backup":
            return subprocess.CompletedProcess([], 2, "", "")
        if arguments[:2] == ["ls-remote", "--exit-code"]:
            return subprocess.CompletedProcess([], 0, "tip\trefs/heads/main\n", "")
        if arguments[:2] == ["fetch", "--quiet"]:
            return subprocess.CompletedProcess([], 0, "", "")
        if arguments == ["rev-parse", "FETCH_HEAD"]:
            return subprocess.CompletedProcess([], 0, "tip\n", "")
        if arguments == ["rev-parse", "HEAD"]:
            return subprocess.CompletedProcess([], 0, "old\n", "")
        return subprocess.CompletedProcess([], 0, "1\n", "")

    mocker.patch.object(command, "_git", side_effect=fake_git)

    result = command._remote_tips(Path("repo"), "main")

    assert result == (command._RemoteTip("origin", "tip", 1),)


def test_remote_tips_rejects_fetch_failure(mocker: MockerFixture) -> None:
    def fake_git(repository: Path, arguments: list[str]) -> subprocess.CompletedProcess[str]:
        if arguments == ["remote"]:
            return subprocess.CompletedProcess([], 0, "origin\n", "")
        if arguments[:2] == ["ls-remote", "--exit-code"]:
            return subprocess.CompletedProcess([], 0, "tip\trefs/heads/main\n", "")
        return subprocess.CompletedProcess([], 1, "", "network failure")

    mocker.patch.object(command, "_git", side_effect=fake_git)

    assert command._remote_tips(Path("repo"), "main") == "unable to fetch origin/main"


def test_remote_tips_fetches_live_branch_into_scratch(mocker: MockerFixture) -> None:
    repository = Path("repo")
    scratch = Path("scratch")
    advertised_tip = "advertised"

    def fake_git(path: Path, arguments: list[str]) -> subprocess.CompletedProcess[str]:
        nonlocal advertised_tip
        if path == repository and arguments == ["remote"]:
            return subprocess.CompletedProcess([], 0, "origin\n", "")
        if path == repository and arguments[:2] == ["ls-remote", "--exit-code"]:
            return subprocess.CompletedProcess([], 0, f"{advertised_tip}\trefs/heads/main\n", "")
        if path == repository and arguments == ["remote", "get-url", "origin"]:
            return subprocess.CompletedProcess([], 0, "remote-url\n", "")
        if path == scratch and arguments == [
            "fetch",
            "--quiet",
            "--no-write-fetch-head",
            "remote-url",
            "refs/heads/main:refs/pull-trunk-branches/0",
        ]:
            advertised_tip = "inspected"
            return subprocess.CompletedProcess([], 0, "", "")
        if path == scratch and arguments == ["rev-parse", "refs/pull-trunk-branches/0"]:
            return subprocess.CompletedProcess([], 0, "inspected\n", "")
        if path == repository and arguments == ["rev-parse", "HEAD"]:
            return subprocess.CompletedProcess([], 0, "old\n", "")
        if path == scratch and arguments == ["rev-list", "--count", "old..inspected"]:
            return subprocess.CompletedProcess([], 0, "1\n", "")
        raise AssertionError((path, arguments))

    mocker.patch.object(command, "_git", side_effect=fake_git)

    assert command._remote_tips(repository, "main", inspection_repository=scratch) == (
        command._RemoteTip("origin", "inspected", 1),
    )


def test_preview_reports_scratch_clone_failure(mocker: MockerFixture) -> None:
    mocker.patch.object(
        command,
        "_git",
        return_value=subprocess.CompletedProcess([], 1, "", "clone failed"),
    )

    report, problem = command._preview(Path("repo"), "main")

    assert report is None
    assert problem == "unable to create isolated inspection repository"


def test_process_pulls_inspected_tip_and_reports_short_shas(mocker: MockerFixture) -> None:
    repository = Path("repo")
    old = "1234567890abcdef"
    new = "fedcba0987654321"
    plan = command._PullPlan(repository, "main", command._RemoteTip("origin", "tip", 3), old)
    mocker.patch.object(command, "_inspect", return_value=plan)
    mocker.patch.object(command, "_branch", return_value="main")
    heads = iter((old, new))
    mocker.patch.object(command, "_head", side_effect=heads)
    fake_git = mocker.patch.object(command, "_git")
    fake_git.side_effect = [
        subprocess.CompletedProcess([], 0, "", ""),
        subprocess.CompletedProcess([], 0, "4\n", ""),
    ]

    report, problem = command._process(repository, "main")

    assert problem is None
    assert report is not None
    assert "origin/main updated 4 commits" in report
    assert report.endswith(f"  {old[:7]}..{new[:7]}")
    assert "changes:" not in report
    assert fake_git.call_args_list[0].args == (repository, ["pull", ".", "tip"])
    assert fake_git.call_args_list[1].args == (
        repository,
        ["rev-list", "--count", f"{old}..FETCH_HEAD"],
    )


def test_process_rejects_branch_change_before_pull(mocker: MockerFixture) -> None:
    repository = Path("repo")
    plan = command._PullPlan(
        repository,
        "main",
        command._RemoteTip("origin", "tip", 1),
        "1234567890abcdef",
    )
    mocker.patch.object(command, "_inspect", return_value=plan)
    mocker.patch.object(command, "_branch", return_value="develop")
    head = mocker.patch.object(command, "_head")
    git = mocker.patch.object(command, "_git")

    report, problem = command._process(repository, "main")

    assert report is None
    assert problem == "branch changed during inspection; refusing to pull"
    head.assert_not_called()
    git.assert_not_called()


def test_process_reports_count_failure_after_pull(mocker: MockerFixture) -> None:
    repository = Path("repo")
    old = "1234567890abcdef"
    new = "fedcba0987654321"
    plan = command._PullPlan(repository, "main", command._RemoteTip("origin", "tip", 1), old)
    mocker.patch.object(command, "_inspect", return_value=plan)
    mocker.patch.object(command, "_branch", return_value="main")
    mocker.patch.object(command, "_head", side_effect=(old, new))
    mocker.patch.object(
        command,
        "_git",
        side_effect=(
            subprocess.CompletedProcess([], 0, "", ""),
            subprocess.CompletedProcess([], 1, "", "count failed"),
        ),
    )

    report, problem = command._process(repository, "main")

    assert report is None
    assert problem == "unable to count incoming commits after pull"


def test_graceful_termination_restores_handlers(mocker: MockerFixture) -> None:
    original_handlers = {
        signal.SIGTERM: signal.SIG_DFL,
        signal.SIGHUP: signal.SIG_IGN,
    }
    calls: list[tuple[signal.Signals, Any]] = []

    def replace_handler(signum: signal.Signals, handler: Any) -> Any:
        calls.append((signum, handler))
        return original_handlers[signum]

    mocker.patch.object(command.signal, "signal", side_effect=replace_handler)

    with command._graceful_termination():
        installed = dict(calls)
        for termination_signal in original_handlers:
            with pytest.raises(SystemExit) as error:
                installed[termination_signal](termination_signal, None)
            assert error.value.code == 128 + termination_signal

    assert calls[2:] == list(original_handlers.items())


def test_main_dry_run_uses_preview(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    repository = Path("repository")
    mocker.patch.object(
        command, "_discover_repositories", return_value=command._Discovery({repository})
    )
    mocker.patch.object(command, "_branch", return_value="main")
    mocker.patch.object(command, "_preflight", return_value=None)
    preview = mocker.patch.object(command, "_preview", return_value=("would update", None))
    process = mocker.patch.object(command, "_process")
    mocker.patch.object(command, "_graceful_termination", return_value=nullcontext())

    assert command.main(["--dry-run", "root"]) == 0

    assert capsys.readouterr().out == "would update\n"
    preview.assert_called_once_with(repository, "main")
    process.assert_not_called()


def test_main_dirty_repository_gates_all_processing(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    first = Path("first")
    second = Path("second")
    mocker.patch.object(
        command, "_discover_repositories", return_value=command._Discovery({first, second})
    )
    mocker.patch.object(command, "_branch", side_effect=("main", "develop"))
    preflight = mocker.patch.object(command, "_preflight", side_effect=("dirty", None))
    process = mocker.patch.object(command, "_process")

    assert command.main(["root"]) == 1
    assert "first: dirty" in capsys.readouterr().err
    assert preflight.call_args_list[0].args == (first,)
    assert preflight.call_args_list[1].args == (second,)
    process.assert_not_called()


def test_main_continues_after_repository_pull_failure(
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    first = Path("first")
    second = Path("second")
    mocker.patch.object(
        command, "_discover_repositories", return_value=command._Discovery({first, second})
    )
    mocker.patch.object(command, "_branch", side_effect=("main", "main"))
    mocker.patch.object(command, "_preflight", return_value=None)
    process = mocker.patch.object(
        command,
        "_process",
        side_effect=((None, "pull failed"), ("second updated", None)),
    )

    assert command.main(["root"]) == 1
    captured = capsys.readouterr()
    assert "first: pull failed" in captured.err
    assert "second updated" in captured.out
    assert process.call_count == 2


def test_main_pulls_release_next_branch(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    branch = "release/next"
    remote = tmp_path / "remote.git"
    _git(tmp_path, "init", "--bare", str(remote))
    repository = tmp_path / "repository"
    repository.mkdir()
    _git(repository, "init", "-b", branch)
    _commit(repository, "base")
    _git(repository, "remote", "add", "origin", str(remote))
    _git(repository, "push", "-u", "origin", branch)
    updater = tmp_path / "updater"
    _git(tmp_path, "clone", "--branch", branch, str(remote), str(updater))
    _commit(updater, "incoming")
    tip = _git_text(updater, "rev-parse", "HEAD")
    _git(updater, "push", "origin", branch)

    assert command.main([str(repository)]) == 0

    assert _git_text(repository, "rev-parse", "HEAD") == tip
    assert f"origin/{branch} updated 1 commits" in capsys.readouterr().out
