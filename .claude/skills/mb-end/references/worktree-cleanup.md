# Finished worktree cleanup

Used by `/mb-end` Step 6. Lane worktrees pile up on disk after the work is
done. This closes them out safely.

1. Run `mb status --json` and read `linked_worktrees`. Each entry has `path`,
   `branch`, `age_days`, `size_gb` (null when it could not be measured),
   `merged` (`yes`, `no` or `unknown`) and `prunable`.
2. For each worktree whose pull request merged, apply
   [branch completion](https://github.com/dmthepm/mainbranch/blob/main/docs/operating-principles.md#branch-completion).
   `merged: yes` is only a hint: a squash or rebase merge reads `unknown`, so
   confirm with the merged pull request.
3. Ask the owner before touching any worktree that is not merged or cannot be
   verified. Use owner words: "This lane's work is not saved in the main
   business area yet. Keep it, or discard it?" Keep git plumbing out of the
   question.
4. Never force a removal. If git refuses, report why and stop.
5. Keep the branch unless the owner says to delete it.
6. Report the space freed in GB, and which worktrees remain and why.
