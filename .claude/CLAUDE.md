**PRIMARY REQUEST**
ONE SONNET SUBAGENT PER COMMIT (Top agent is for orchestration only!, SONNET for writing code! If it's extemely complex, Opus subagent with lean context is ok)
SCOPE: the rule above binds ONLY the top-level orchestrator. If you are a subagent, it does not apply to you — implement your task directly and NEVER spawn implementation subagents.
Prioritize spawning out lightweight subagents (haiku, sonnet, or opus depending on task complexity) for routine work and codebase discovery whenever possible in order to keep orchestrator context lean.

## Version control (maintain it — don't let it lapse)

This repo is git-tracked (`main` → `origin` on GitHub). Keep history clean and meaningful:

- **Commit discrete units of work.** One commit = one self-contained feature or fix. Don't bundle unrelated changes; don't split one logical change across commits. If a task touches several concerns, make several commits.
- **Commit as you go, not in one dump at the end.** When a feature/fix is complete and verified, commit it before moving to the next.
- **Never commit on a denied/unfinished change.** Build (and where it matters, UI-verify per above) before committing.
- **Trunk-based: commit straight to `main`, no PRs, no feature branches.** Push commits to `origin` as you make them to keep `origin/main` current. Because every commit lands on the trunk, keep each one self-contained and working — build/verify before committing so `main` stays releasable.
- **Keep regenerable artifacts out of history** (already gitignored: `verification/`, `catalog/data/`, `*.db`, `node_modules/`, `__pycache__/`, root `bundle.json`). Verify `git status`/staged set before committing so nothing bulky or secret slips in.
- **Messages:** concise imperative subject describing the change + why; end commit messages with the `Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>` trailer.
- **`git rm --cached` + `git commit -- <pathspec>` silently no-ops the untrack.** A pathspec commit (`--only` mode) commits the *working-tree* state of those paths, so a still-on-disk file overrides the staged deletion → "nothing to commit." To commit a `--cached` removal, stage it then `git commit` with NO pathspec (commits the index).

## Style Guide
Keep it concise. FAANG Production grade.
Think reusable, flexible, clean, easy to read.
Keep comments concise, strong word efficency
Less is more. Always think through this checklist before implementing:
1. Does this need to exist?   → no: skip it (and call out the choice)
2. Stdlib does it?            → use it
3. Native platform feature?   → use it
4. Installed dependency?      → use it
5. Only then: write the feature

**Golden rule:** The code you touch should improve as you build