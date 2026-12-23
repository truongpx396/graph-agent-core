# Where this repository comes from

`finance-agent` was created on 2026-12-10 from [graph-agent-core](https://github.com/truongpx396/graph-agent-core) `main` at commit `09b64578`,
by cloning it and pushing the whole history to a new repository. Nothing was squashed or rewritten: `git log` here shows the same 569 commits,
with their authors and dates.

## What was and was not carried over

| | |
|---|---|
| Commits, authors, dates | Carried (git history). |
| Pull requests (384) | **Not copied.** GitHub keeps them with the repository they were opened in, so `(#N)` in an older commit message is a graph-agent-core PR: `https://github.com/truongpx396/graph-agent-core/pull/N`. Pull requests here are numbered from #1. |
| Issues, labels, releases, Actions history, secrets, settings | Not copied. (graph-agent-core had no issues, tags or releases.) |
| `docs/PRODUCTION_REVIEW.md`, `specs/` | Carried as files; they describe graph-agent-core's own work and numbering (specs 001 to 037). A finance spec here continues the numbering. |

## Taking later upstream fixes

```bash
git remote add upstream https://github.com/truongpx396/graph-agent-core.git   # already set in the first clone
git fetch upstream
git log --oneline HEAD..upstream/main                                        # what is new
git switch -c chore/sync-upstream && git merge upstream/main                 # a topic branch, then a PR to main, as for any change
```

The domains the two repositories share (`ecorp`, `support`, `ops`, `sales`) stay as they are here, so a runtime fix merges cleanly as long as the finance
work stays in `app/domains/finance/` and its own tests; a change to a shared file (`app/domains/registry.py`, `app/core/config.py`) is the likely conflict.
