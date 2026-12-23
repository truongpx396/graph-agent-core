# Where the finance domain comes from

The finance domain (`app/domains/finance/`, its tests, the finance and vendor-mail migrations in `postgres-init/` (39 to 49), the Controls page, the demo) was built in **`finance-agent`**
(https://github.com/truongpx396/finance-agent), a copy of this repository. It was created on 2026-12-10 from this repository's `main` at commit
`09b64578` by cloning it and pushing the whole history to a new repository. It built the finance domain on the same runtime in 46 commits (45 of them its pull
requests #6 to #50, and one edit made on GitHub), and on 2026-12-23 those commits were merged back here with a real merge, not a copy of the files.

## What came back, and what did not

| | |
|---|---|
| Commits, authors, dates, SHAs | **Kept.** The 46 commits are in this history as they were written, so `git log --follow`, `git blame` and `git log -- <file>` on any finance file reach the commit that wrote it. Merging with GitHub's "Squash and merge" would fold them into one commit and lose this: use "Create a merge commit". |
| Pull requests | **Not copied.** GitHub keeps them with the repository they were opened in. A `(#N)` in the subject of a commit made after `09b64578` and before the merge is a pull request **of finance-agent**: `https://github.com/truongpx396/finance-agent/pull/N`. A `(#N)` anywhere else is a pull request of this repository. |
| The finance README | Kept as [FINANCE_OVERVIEW.md](FINANCE_OVERVIEW.md): the copy's front page is the finance domain's overview here, and this repository's README keeps describing the runtime. |
| The interview documents | [BRIEF.md](BRIEF.md), [BRIEF_SOURCES.md](BRIEF_SOURCES.md), [DEMO.md](DEMO.md) and [DEMO_REFERENCE.md](DEMO_REFERENCE.md) were written for one reader (a one-page brief and a walk through the demo). They are kept as written. |
| Image names, CI badge, the name in `CLAUDE.md` | **Not taken** (the next section). |

To list the commits whose `(#N)` is a finance-agent number:

```bash
git fetch https://github.com/truongpx396/finance-agent main
git log --oneline 09b64578..FETCH_HEAD          # the 46 commits, in finance-agent's own order
```

## What stays different in each repository, on purpose

A few files say which repository they are in. Each side keeps its own; a merge in either direction must not carry them across.

| File | In `graph-agent-core` | In `finance-agent` |
|---|---|---|
| `.github/workflows/ci.yml`, `deploy.yml`, `security.yml`, `deploy/prod/prod.env.example`, `deploy/README.md` | the four images are `graph-agent-core`, `-ml-service`, `-authlimit`, `-web` | the same four, named `finance-agent…` (pattern 182: a copy that keeps the original's names pushes to packages it does not own, and every merge to main goes red on `denied: permission_denied: write_package`) |
| `README.md` | the runtime's front page, CI badge of this repository | the finance agent's front page (here it is [FINANCE_OVERVIEW.md](FINANCE_OVERVIEW.md)) |
| `CLAUDE.md`, first paragraph and the `app/domains/finance/` bullet | "Graph Agent Core", six domains | "finance-agent", the rest of the file as the runtime it inherited |
| `docs/ORIGIN.md` | this file | "Where this repository comes from" |
| the cron path in `scripts/jobs/finance_daily_check.py`'s docstring | `/path/to/graph-agent-core` | `/path/to/finance-agent` |

## Moving changes between the two

**From finance-agent to here** (more finance work): a topic branch, a merge, then put this column's files back and open a pull request.

```bash
git remote add finance https://github.com/truongpx396/finance-agent.git     # once
git fetch finance && git log --oneline HEAD..finance/main                    # what is new
git switch -c chore/sync-finance && git merge --no-ff --no-commit finance/main
git checkout HEAD -- README.md .github/workflows deploy/prod/prod.env.example deploy/README.md docs/ORIGIN.md
# CLAUDE.md: keep this repository's first paragraph and the finance bullet's opening words, take the rest
git commit
```

**From here to finance-agent** (a runtime fix): the same in the other direction with `git merge --no-ff --no-commit upstream/main`, and `git checkout HEAD -- …`
on the same files. Do not fast-forward: since the merge back, `main` here contains finance-agent's whole history, so a plain `git merge upstream/main`
there is a fast-forward and carries this repository's image names with it.

The domains the two share (`ecorp`, `support`, `ops`, `sales`) stay as they are in both, so a runtime fix merges cleanly as long as the finance work stays in
`app/domains/finance/` and its own tests; a change to a shared file (`app/domains/registry.py`, `app/core/config.py`) is the likely conflict.
