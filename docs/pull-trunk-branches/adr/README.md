# Pull trunk branches decision records

These scoped architecture decision records preserve consequential choices
that apply only to `pull-trunk-branches`.

## Relationship to repository ADRs

The [repository ADR directory](../../adr/README.md) is reserved for reusable
repository-wide policy. If a decision becomes repository-wide, record that
policy there and add reciprocal related-record links where material.

This directory adopts the root ADR [lifecycle](../../adr/README.md#lifecycle),
[record structure](../../adr/README.md#record-structure), and
[generic-framing](../../adr/README.md#generic-framing) rules. The root
[authoring guide](../../adr/AGENTS.md) governs durable wording and maintenance
unless the scoped [authoring guide](AGENTS.md) states otherwise.

## Numbering and index

Numbers are local to this directory and are never reused or renumbered. Before
allocating a number, inspect this directory's numbered records in every
non-bare Git worktree and use the integer immediately after the highest
claimed number. Keep the index current with each scoped record.

## Index

| Record | Status | Decision |
| --- | --- | --- |
| [0001](0001-refresh-permanent-branch-context-branches.md) | Accepted | Refresh permanent Branch Context branches with a global cleanliness gate. |
