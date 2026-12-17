# Contributor instructions

- Bench code reads a task's `task.toml` and compose files only through the
  shared task reader in `bench/harbor/bench/`. Pre-pull, egress, the ghcr
  mirror and container mirrors must agree on which images and services a task
  has, so a new form or field is added there with a test, never as another
  regex or parser beside it.
- Bench workbench state: a setting the user can change after queueing
  (concurrency, auto-rerun) is stored once, on the record that owns it, and
  resolved when a queued item launches. Do not copy it into queued items or
  their launch requests; copy only what must stay fixed once queued (the route,
  the features, the frozen bundle).
- The workbench runs on Python 3.12 with dependencies managed by uv (`uv sync`).
  `bench/` outside `bench/harbor/fa/` stays standard library only and Python
  3.9 compatible, because SSH Bench nodes run that package with their own
  Python. Only `bench/harbor/fa/` imports the vendored AutoFA in
  `third_party/autofa/` (see its `UPSTREAM.md`). Do not import from
  `metask-ai/metacodes` source trees; verify release-bundle contracts through
  `bench/bench_cli_smoke.py` and the unit suites (`uv run python bench/tests/run.py --jobs 4 -v`).
- Do not run paid or provider-backed benchmarks without explicit user
  authorization.
