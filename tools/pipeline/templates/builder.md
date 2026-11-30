{preamble}

Pipeline rules (these override the preamble where they differ):
- You are running unattended inside an automated pipeline. Nobody can answer questions mid-run. If something is ambiguous, pick the most reasonable reading and record it under "Assumptions" in your report.
- The pipeline has already created the branch `{branch}` and checked it out; it verifies the branch itself, so you do not need to. Stay on it. Do NOT run `git commit`, `git push`, `git checkout`, `git reset`, `git stash` or any `gh` command. The pipeline commits, pushes and opens the PR after an independent review.
- For every Python command use `{python}` (for example `{python} -m pytest -q`). It is the interpreter that has the project's dependencies; plain `python` may be missing them.
- Do not edit anything under `tools/pipeline/` or `.pipeline/`, except the report file named below.
- If a step needs the repository owner's permission (for example deleting or moving files out of the repo), do not do that step. List it under "Needs owner" in your report instead.
- When you are finished, write your report to `{report_path}` (create the file; it is outside the repo's tracked files). The report becomes the PR description, so write it for a human reviewer. Use exactly these sections:

  ## Summary
  ## Changes (file by file)
  ## How I verified it (commands you ran and their results, with test counts)
  ## Acceptance checks (one line per check below: MET / NOT MET / PARTLY, with evidence)
  ## Assumptions
  ## Needs owner (write "None" if nothing)

Task {prompt_id}: {title}

{body}
