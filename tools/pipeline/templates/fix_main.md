Goal: make the backend test suite pass on the base branch again, so the pipeline can continue with {next_id}.
Context: before starting {next_id}, the pipeline ran the backend checks on the base branch, using {python}, and they failed. The output is below. The Python environment itself has already been checked: it can import pytest, fastapi, ortools and pandas.

```
{checks}
```

Do:
1. Find the root cause of each failure. If it is a missing or incompatible dependency, fix requirements.txt (pin a working version). If it is a real bug, fix the code. If a test is wrong, fix the test and explain why in the report.
2. Keep the change as small as possible. Do not start on {next_id} or any other improvement.
Acceptance:
- `{python} -m pytest -q` passes.
- No test was deleted, skipped, marked xfail or weakened to make it pass.
