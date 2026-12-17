# Metacodes — Overview

**At a glance:** metacodes is a Zig coding-agent harness built as a library: one
fixed agent loop with permissions, budgets and formal checks that plugins cannot
bypass. Bench runs it headless inside Harbor task containers through the
`metacodes-runner` executable of a Linux release or AgentCore bundle.

## How it works

- Packages depend downward only (`layers.zon`): `base`, `ai` (provider clients
  and wire dialects), `kernel` (conversation, minimal loop, sequential/parallel
  executor), `guard` (permissions, sandbox, output semantics), `coding`
  (`core/agent_loop.zig`, `core/tool_exec.zig`, tools, MCP, skills), `session`,
  `teamwork`, `agentcore` (C ABI), `runner`, then the `cli` TUI.
- `metacodes-runner` (`packages/runner/`) is the kernel's headless executable;
  `metacodes -p` calls the same `startup.start` and runs the same code. Its
  argv and stdout are a contract held by `zig build test:contract`.
- Attribution layers: kernel loop and stop logic; extensions (static, data,
  process and provider-dialect plugins, Skills, MCP servers), which may only
  narrow policy; built-in tools; provider routes; the runner/CLI surface; and
  the bench wrapper (`bench/harbor/metacodes_agent.py`, `command.py`), which
  installs the bundle, writes the trial script and converts output to ATIF.
- A trial runs `metacodes-runner --state-dir /tmp/metacodes-state-<id>
  <flags> - --json --stream-json` with the instruction on stdin. The optional
  `teamwork` feature replaces this with `teamwork run` (a multi-seat pipeline).

## Instructions for the analysis agent

Record the bundle version (`--version --json`, manifest `release.version`),
executable (`metacodes-runner` or `metacodes`), entry (headless or teamwork),
`--provider`/`--model`, `--reasoning-effort`, `--max-tokens`,
`--disallowed-tools`, feature flags and any trial `config.json`. Then read
[architecture-and-loop.md](architecture-and-loop.md),
[configuration.md](configuration.md),
[model-interaction.md](model-interaction.md),
[prompt-and-context.md](prompt-and-context.md),
[tool-calling.md](tool-calling.md),
[parsing-and-output.md](parsing-and-output.md),
[trace-format.md](trace-format.md) and [error-taxonomy.md](error-taxonomy.md).

## Where errors can originate

Install-time failures (bundle glibc floor, missing CA bundle giving
`TlsInitializationFailed`) are environment faults, not model faults. Wrapper
exits 70–73 (state dir exists, config install, log dir, not exactly one
transcript) are bench faults. `stop_reason` `killed_no_result` is synthesized by
the adapter after a Harbor timeout or OOM kill. Only the single `result` event
reports the harness's own stop; task success is the verifier's verdict.

## Sources

Inspected on 2026-12-17 at `04caf2b0b3289231fb585b863c6129829405f499`.

- [README](https://github.com/metask-ai/metacodes/blob/04caf2b0b3289231fb585b863c6129829405f499/README.md),
  [AGENTS.md](https://github.com/metask-ai/metacodes/blob/04caf2b0b3289231fb585b863c6129829405f499/AGENTS.md),
  [layers.zon](https://github.com/metask-ai/metacodes/blob/04caf2b0b3289231fb585b863c6129829405f499/layers.zon),
  [HEADLESS_RUNNER](https://github.com/metask-ai/metacodes/blob/04caf2b0b3289231fb585b863c6129829405f499/doc/HEADLESS_RUNNER.md),
  [PLUGIN_ARCHITECTURE](https://github.com/metask-ai/metacodes/blob/04caf2b0b3289231fb585b863c6129829405f499/doc/PLUGIN_ARCHITECTURE.md).
- Bench: [metacodes_agent.py](https://github.com/metask-ai/metacodes-bench/blob/main/bench/harbor/metacodes_agent.py),
  [command.py](https://github.com/metask-ai/metacodes-bench/blob/main/bench/harbor/command.py),
  [README](https://github.com/metask-ai/metacodes-bench/blob/main/bench/harbor/README.md).
