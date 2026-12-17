# metacodes-bench

Bench workbench for evaluating [AgentCore](https://github.com/metask-ai/metacodes) release bundles (`bin/metacodes-runner`), `metacodes` CLI bundles, and other coding agents (Claude Code, Codex, Pi) across containerized benchmark suites via [Harbor](https://harborframework.com).

Python 3.12, managed with [uv](https://docs.astral.sh/uv/) — no Zig, Rust, or `metacodes` source checkout is required. The workbench itself uses only the standard library; `uv sync` adds the vendored [AutoFA](third_party/autofa/UPSTREAM.md) analysis core for `metacodes-bench fa` and psycopg for a PostgreSQL store. SSH Bench nodes receive only the `bench/` package and still run on Python 3.9+.

## Install

From a checkout:

```sh
uv sync
uv run metacodes-bench
```

`python3 -m pip install "git+https://github.com/metask-ai/metacodes-bench.git"` still installs the workbench, without `metacodes-bench fa`.

## Documentation

- [Bench workbench guide](bench/BENCH_WORKBENCH.md) — CLI, profiles, remote SSH nodes, evaluation database, metrics, and code layout
- [Harbor adapter](bench/harbor/README.md) — bundle contract (`bin/metacodes-runner` default, `metacodes` compatibility), trial lifecycle, and zero-cost Docker smoke
- [Web viewer](bench/harbor/viewer/README.md) — browser UI views and leaderboard integration
- [Split origin & commit map](doc/SPLIT_ORIGIN.md) — provenance of the history extracted from `metask-ai/metacodes`

## Development & Verification

```sh
uv run ruff check .
uv run python bench/tests/run.py --jobs 4 -v
uv run --with pip python bench/bench_cli_smoke.py
```

## License

[MIT](LICENSE)
