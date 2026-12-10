# metacodes-bench

Bench workbench for evaluating [AgentCore](https://github.com/metask-ai/metacodes) release bundles (`bin/metacodes-runner`), `metacodes` CLI bundles, and other coding agents (Claude Code, Codex, Pi) across containerized benchmark suites via [Harbor](https://harborframework.com).

Pure Python 3.9+ standard library only — no Zig, Rust, or `metacodes` source checkout is required.

## Install

```sh
python3 -m pip install "git+https://github.com/metask-ai/metacodes-bench.git"
```

From a local checkout:

```sh
python3 -m pip install .
# or run without installing:
python3 -m bench
```

## Documentation

- [Bench workbench guide](bench/BENCH_WORKBENCH.md) — CLI, profiles, remote SSH nodes, evaluation database, metrics, and code layout
- [Harbor adapter](bench/harbor/README.md) — bundle contract (`bin/metacodes-runner` default, `metacodes` compatibility), trial lifecycle, and zero-cost Docker smoke
- [Web viewer](bench/harbor/viewer/README.md) — browser UI views and leaderboard integration
- [Split origin & commit map](doc/SPLIT_ORIGIN.md) — provenance of the history extracted from `metask-ai/metacodes`

## Development & Verification

```sh
python3 bench/tests/run.py --jobs 4 -v
python3 bench/bench_cli_smoke.py
ruff check .
```

## License

[MIT](LICENSE)
