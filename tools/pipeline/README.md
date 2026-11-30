# Prompt pipeline

Runs the 18 IBPS improvement prompts (`prompts/P01.md` to `prompts/P18.md`) one at a time, in order, with an independent review before anything reaches `main`.

For each prompt:

1. **Build.** A builder Claude Code session (`claude -p`, default model `opus`) gets the shared preamble plus the prompt, works on a fresh branch `pipeline/pNN-...`, and writes a report. It cannot commit, push, switch branches or use `gh`.
2. **Check.** The pipeline runs the tests itself (`python -m pytest -q`, plus `tsc`, `oxlint` and `vite build` when the diff touches `frontend/`). If they fail, the output goes straight back to the builder.
3. **Review.** A reviewer session on a different model (default `sonnet`) reads the prompt, the report, the full diff and the check results. It can read files and run tests, but cannot edit. It returns a structured verdict:
   - `APPROVE`: every acceptance check is met and nothing must change.
   - `CHANGES`: a list of must-fix items, which go back to the builder (same session, so it keeps its context).
   - `BLOCKED`: it needs you (a permission, a credential, a product decision).
4. **Ship.** On `APPROVE` with green checks, the pipeline commits, pushes the branch, opens a PR whose description is the builder's report plus the reviewer's acceptance table, waits for GitHub checks, squash-merges it, pulls `main`, and moves on to the next prompt.

After 3 rounds without approval (configurable), or on `BLOCKED`, a CI failure, or anything unexpected, it **stops**, leaves the work on the branch, and prints what to do next. Nothing is merged without either the reviewer's approval or yours.

## Before you start

- Python 3.11 or newer to run the script, and a Python with the backend's dependencies for the tests. The pipeline looks for one by itself: the Python you start it with, then `.venv/` or `venv/` in the repo (or in `backend/`). If you don't have one yet:

  ```bash
  python3 -m venv .venv
  .venv/bin/pip install -r requirements.txt
  ```

  The builder and reviewer are told to use the same interpreter. To pick a different one, pass `--python /path/to/python`.
- `claude` (Claude Code) signed in, and `gh` signed in (`gh auth status`).
- Node 22 for the frontend checks. The pipeline runs `npm ci` in `frontend/` if `node_modules` is missing.
- A clean working tree. The pipeline checks out `main` and fast-forwards it from `origin` before it starts.

## Running it

From the repository root:

```bash
# 1. See what would happen. No claude calls, no git changes, no GitHub.
#    The full builder prompt for each step is saved under .pipeline/runs/<time>/.
python tools/pipeline/pipeline.py --dry-run

# 2. Do the first prompt only, and watch it.
python tools/pipeline/pipeline.py --only P01

# 3. Let it run the rest. It skips prompts that are already merged.
python tools/pipeline/pipeline.py

# Where is everything?
python tools/pipeline/pipeline.py --status
```

Useful options:

| Option | What it does |
|---|---|
| `--from P05` / `--to P08` / `--only P05` | Pick the range. Merged prompts are always skipped. |
| `--dry-run` | Show the plan and write the prompts out, change nothing. |
| `--confirm-merge` | Ask `y/N` in the terminal before each merge (a human gate on top of the reviewer). |
| `--no-push` | Commit locally after approval and stop. Nothing leaves your machine. |
| `--ship P05` | You finished P05 by hand on its branch: run the checks, then commit, push, open and merge the PR, and continue with P06. |
| `--restart P05` | Throw away P05's branch and uncommitted work, and run it from scratch. |
| `--builder-model`, `--reviewer-model` | Any name `claude --model` accepts. Keep them different. |
| `--max-rounds N` | Review rounds before stopping for a human (default 3). |
| `--no-wait-ci` | Merge without waiting for GitHub checks. |

On a Mac, keep it awake for a long run with `caffeinate -i python tools/pipeline/pipeline.py`.

## When it stops

The last lines always say why and what to type next. The usual cases:

- **Not approved after 3 rounds, or BLOCKED.** The work is left uncommitted on the prompt's branch. Read the last `verdict.json`, fix things yourself, then `--ship PNN`. Or `--restart PNN` to let it try again from scratch.
- **PR left open.** P17 is marked `auto_merge: false` because its step 4 asks you before moving files out of the repo. A CI failure also leaves the PR open. Merge it yourself on GitHub, then rerun; the pipeline notices the merge and continues.
- **Baseline red.** The tests already fail on `main` before a prompt starts. Fix `main` first.

To change what a prompt asks, edit its file in `prompts/` before that prompt runs. To make a prompt stop at an open PR, add `auto_merge: false` to its front matter.

## Logs

Everything goes to `.pipeline/` in the repo root (git-ignored):

```
.pipeline/
  state.json                       # status of every prompt, PR links
  runs/<time>/pipeline.log         # what you saw in the terminal
  runs/<time>/P05/
    report.md                      # builder's latest report (becomes the PR description)
    pr-body.md
    round-1/
      builder.prompt.md  builder.out.json   # exact prompt and claude's JSON output (cost, session id)
      diff.patch  checks.md  report.md
      reviewer.prompt.md reviewer.out.json  verdict.json
    round-2/ ...
```

The pipeline prints the dollar cost of each call and the run total. Prompts like P10, P11 and P14 are big, so expect several dollars each with `opus`. To cap a single call, set `max_budget_usd_per_call` in `config.toml`.

## Settings

`config.toml` holds the defaults: models, rounds, timeouts, the tools each session may use, the check commands and the merge method. Two things you may want to change as the project grows:

- After P16 adds Vitest, add `"npx vitest run"` to `checks.frontend`.
- If you turn on branch protection that requires an approving review, `gh pr merge` will refuse. The pipeline then stops with the PR open; approve and merge it on GitHub and rerun to continue.

## Safety notes

- The builder is denied `git commit`, `push`, `checkout`, `reset`, `stash`, `rebase`, `merge`, `branch`, `clean` and every `gh` command. The pipeline also checks after each round that the builder is still on its branch and made no commits.
- The reviewer runs in `dontAsk` mode with read-only tools. The pipeline fingerprints the working tree before and after the review and stops if anything changed.
- An `APPROVE` that still lists a must-fix item is treated as `CHANGES`.
- The pipeline never pushes to `main` directly. Every change goes through a PR, so each one can be reverted from GitHub.
- Only one run at a time: `.pipeline/lock` blocks a second one.

## Tests

The pipeline has its own tests, which use stand-in `claude` and `gh` scripts and a throwaway git remote, so they cost nothing:

```bash
python -m pytest tools/pipeline/tests -q
```

They are outside `tests/`, so the app's normal test run does not include them.
