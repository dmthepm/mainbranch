# Finished worktree cleanup

Used by `/mb-end` Step 6. Lane worktrees pile up on disk after the work is
done. This closes them out safely.

1. Run `mb status --json --worktree-sizes` and read `linked_worktrees`. Each
   entry has `path`, `branch`, `age_days`, `size_gb` (null when not measured),
   `merged` (`yes`, `no` or `unknown`), `current`, `prunable` and `locked`.
2. Skip the worktree marked `current`, and any a running lane still uses.
   Never remove either.
3. `merged` is only a hint. `yes` can mean a new branch with no work of its
   own. A squash or rebase merge reads `no`. For every entry, look for a merged
   pull request whose head equals the branch tip. If one matches, apply
   [branch completion](https://github.com/dmthepm/mainbranch/blob/main/docs/operating-principles.md#branch-completion).
4. Ask the owner only about worktrees with no matching merged pull request.
   Use owner words: "This lane's work is not saved in the main business area
   yet. Keep it, or discard it?" Keep git plumbing out of the question.
5. Never force a removal. A `locked` worktree is refused on purpose: report it.
   A `prunable` entry's folder is already gone: report it. `git worktree prune`
   acts on every missing worktree. First run `git worktree prune --dry-run
   --verbose` and show the owner its output; run the real prune only after
   they approve it.
6. Keep the branch unless the owner says to delete it.
7. Report the space freed in GB, and which worktrees remain and why.
