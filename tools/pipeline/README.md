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

It also repairs its own setup problems before it gives up (see "Self-healing" below). After 3 rounds without approval (configurable), or on `BLOCKED`, a CI failure, or anything unexpected, it **stops**, leaves the work on the branch, and prints what to do next. Nothing is merged without either the reviewer's approval or yours.

## Before you start

- Python 3.11 or newer (`python3` on a Mac is fine). You don't need a venv: if no Python with the backend's dependencies is found, the pipeline creates `.venv/` in the repo and installs `requirements.txt` into it. The builder and reviewer are told to use that interpreter. To pick a different one, pass `--python /path/to/python`.
- `claude` (Claude Code) signed in, and `gh` signed in (`gh auth status`).
- Node 22 for the frontend checks. The pipeline runs `npm ci` in `frontend/` if `node_modules` is missing.
- A clean working tree. The pipeline checks out `main` and fast-forwards it from `origin` before it starts.

## Running it

One command, from the repository root. `run.sh` finds a Python 3.11+, keeps a Mac awake with `caffeinate`, and passes options through:

```bash
# Everything that is left, start to finish. Merged prompts are skipped.
tools/pipeline/run.sh

# Or step by step:
tools/pipeline/run.sh --dry-run     # show the plan; no claude calls, no git changes, no GitHub
tools/pipeline/run.sh --only P01    # one prompt, to watch it the first time
tools/pipeline/run.sh --status      # where is everything?
```

`python3 tools/pipeline/pipeline.py ...` does the same without `caffeinate`.

Useful options:

| Option | What it does |
|---|---|
| `--from P05` / `--to P08` / `--only P05` | Pick the range. Merged prompts are always skipped. |
| `--dry-run` | Show the plan and write the prompts out, change nothing. |
| `--confirm-merge` | Ask `y/N` in the terminal before each merge (a human gate on top of the reviewer). |
| `--no-push` | Commit locally after approval and stop. Nothing leaves your machine. |
| `--ship P05` | You finished P05 by hand on its branch: run the checks, then commit, push, open and merge the PR, and continue with P06. |
| `--resume P05` | P05 stopped with its work on the branch (usage limit, no verdict, Ctrl-C). Keep that work, run the checks and the review on it, then carry on with the usual rounds and the rest of the prompts. |
| `--restart P05` | Throw away P05's branch and uncommitted work, and run it from scratch. |
| `--builder-model`, `--reviewer-model` | Any name `claude --model` accepts. Keep them different. |
| `--max-rounds N` | Review rounds before stopping for a human (default 3). |
| `--no-wait-ci` | Merge without waiting for GitHub checks. |

## Self-healing

- **No Python environment.** The pipeline creates `.venv/` and installs the requirements.
- **A setup step fails** (venv, `pip install`, `npm ci`). A fixer Claude session (default `sonnet`) reads the error and repairs the local environment, for example by reinstalling packages or rebuilding `node_modules`. Then the step is retried, up to 2 times. The fixer may not change tracked files: the pipeline checks `git status` before and after, and stops if anything changed. If the fix needs you (installing Node, signing in), it says what to run.
- **Tests already fail on `main`.** Before the next prompt, the pipeline runs a "P00: Fix failing tests on main" task through the same builder, review and PR steps. The fix is reviewed and merged on its own, then the prompt continues.
- **The builder breaks the tests.** The failing output goes back to the builder in the next round.
- **A step that hangs.** Every command runs with a hard wall-clock timeout (builder 60 min, reviewer 20 min, each check 20 min). The timeout still fires after the Mac wakes from sleep. When it fires, the pipeline stops the command and every process it started. Output goes to files rather than pipes, so a server the builder leaves running in the background can't freeze the pipeline. Background processes are cleaned up when a step ends. While a builder, reviewer or check runs, the terminal prints `... still running, N min so far` every 10 minutes (`loop.heartbeat_min`), so a silent terminal means the pipeline itself is stuck, not just busy.
- **Claude API errors.** If a builder, reviewer or fixer call fails at the API rather than on the task, the pipeline logs the real error. Overloads and other temporary errors are retried after 30 s, 2 min and 5 min. When the plan's usage limit is hit ("You've hit your 5-hour limit · resets 3:50am"), it waits for the reset if that is under 6 hours away and tries again. If the error persists, it stops, keeps the work on the branch, and tells you to run `--resume PNN` later. Tune this in `[retry]` in `config.toml`.

Each of these can be turned off in `config.toml` (`setup.auto_venv`, `fixer.max_attempts = 0`, `fixer.fix_red_main`).

## When it stops

The last lines always say why and what to type next. The usual cases:

- **Not approved after 3 rounds, or BLOCKED.** The work is left uncommitted on the prompt's branch. Read the last `verdict.json`, fix things yourself, then `--ship PNN`. Or `--restart PNN` to let it try again from scratch.
- **Claude unavailable (usage limit, outage) or no reviewer verdict.** The work is left uncommitted on the branch. Once Claude works again, `--resume PNN` runs the checks and the review on it without rebuilding. If `main` moved on in the meantime, it fast-forwards the branch first.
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
python3 -m pytest tools/pipeline/tests -q
```

They are outside `tests/`, so the app's normal test run does not include them.
