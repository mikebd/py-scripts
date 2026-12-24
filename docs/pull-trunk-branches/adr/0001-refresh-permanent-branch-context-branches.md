# 0001: Refresh permanent Branch Context branches

## Status

Accepted

## Context

Branch Context repositories maintain durable working context on named
branches that may differ from normal product trunk branches. They may be
nested within product worktrees, stored beside them, or shared by multiple
worktrees through directory symlinks. Updating a shared context affects
developers using those source worktrees, so their local changes matter when
determining whether a batch update is safe.

## Decision

Identify a Branch Context repository by an exact, validated Git worktree root
named `.context` or ending in `-context`. Treat its checked-out named branch
as eligible for refresh regardless of branch name. Ordinary repositories use
the trunk branch allowlist. Detached HEADs are ineligible for updates.

Recognize directory symlinks when either the symlink name or canonical
repository target name matches the Branch Context naming convention. Resolve
relative and chained links, including targets outside the supplied search
roots. Update each canonical target once and retain each discovered symlink's
nearest enclosing Git worktree for cleanliness checks. Recursive discovery
includes hidden and nested repositories and excludes Git metadata and ordinary
directory symlinks during recursion. An explicitly supplied ordinary symlink
is searched at its resolved root. Skip missing paths, dangling links and
nonrepository targets. Skip empty `.git` directories and continue searching
their containing directories for nested repositories. Other Git markers
require validation. An unreadable marker or an apparent Git repository root
that fails validation blocks the batch. Include Git's diagnostic when Git
validation fails. If permissions prevent scanning an incidental directory and
there is no evidence of a Git repository there, warn and continue discovery.
Check for a visible `.git` marker when the directory listing is unavailable.
Permission failures at search roots, apparent repositories, and required
worktrees block the batch. Other unexpected scan errors also block the batch.

Require all selected repositories, discovered Branch Context targets and
enclosing source worktrees to be clean, including untracked files, regardless
of source branch eligibility. Complete this global gate before inspecting or
contacting remotes. Validation failures, dirty worktrees and failed status
checks reject the batch, including status warnings that indicate an incomplete
inspection. Status inspection suppresses optional index writes.
Dry-run applies the same discovery, selection and gate, with isolated
temporary Git storage for remote inspection.

## Alternatives considered

- Restrict every repository to the trunk branch allowlist.
- Traverse all directory symlinks recursively.
- Check only the selected update targets for cleanliness.

## Consequences

- Durable context branches can be refreshed alongside product trunk branches.
- Shared targets receive a single update even when several search paths
  discover them.
- A dirty source worktree can block the batch even when its own branch is
  ineligible for refresh.
- Preview and real execution share the same eligibility and safety policy.

## References

- [Branch Context guidance](https://github.com/mikebd/ai-agent-skills/tree/main/shared/references/branch-context)

## Related ADRs

None.
