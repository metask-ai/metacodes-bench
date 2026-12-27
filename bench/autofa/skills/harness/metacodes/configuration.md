# Metacodes — Configuration

**At a glance:** Effective settings come from CLI flags, the process
environment, `<state root>/.env`, `<state root>/config.json` and Claude-style
`settings.json` permission layers. Bench gives each trial a fresh state root,
so its flags and uploaded `config.json` dominate.

## How it works

The state root is a leading `--state-dir <dir>`, else `METACODES_HOME`, else
`~/.metacodes`; sessions live in `projects/<cwd hash>/<session id>/`
(or `--sessions-dir`). `file_config.zig` states the
order: CLI > environment > file > default. Parsing fails closed:
unknown flags and missing values exit 2; bad `--permission`,
`--reasoning-effort` or `--max-tokens` values are parse errors.

| Setting/interface | Meaning | Analysis use |
|---|---|---|
| `--provider`, `--model`, `--offer`, `--preset`, `METACODES_PROVIDER/MODEL/PRESET` | Route; flags/shell first, `.env` only if nothing above decides | Unresolved route stops headless |
| `--base-url`, `custom_providers` | Endpoint; `.env` may not set any `*_URL` | Relay errors |
| `--reasoning-effort` | `none`…`max` | Thinking budget |
| `--permission` | `default`, `acceptEdits`, `auto`, `dontAsk`, `bypassPermissions` | Denied calls |
| `--allowed-tools`, `--disallowed-tools` | Headless removes exact bare denied names from the schema | Missing tools |
| `preview`, `--preview=<f>` | e.g. `execute_code`, `comment_guard`, `task_verification`, `task_evidence` | Extra tools/rules |
| `--stall-gate`, `--verification-final-gate`, `--requirement-ledger`, `--test-integrity`, `--delivery-cadence` | Opt-in gates | Host-injected nudges |
| `mcpServers`, `.mcp.json`, `~/.claude.json` | MCP sources, state root first | Tool inventory |
| `model_prices` | USD/M tokens; unknown models at Sonnet fallback rates | `cost_usd` accuracy |

Permission mode without `--permission`: `permissions.defaultMode` from the
managed file, `--settings`, `settings.local.json`, project `settings.json`,
`~/.claude/settings.json`, else `bypassPermissions`. Any layer's
`disableBypassPermissionsMode: true` downgrades bypass to `default`, even when
explicit. Deny/ask rules and protected paths apply in every mode. Headless
sets `no_interactive_prompt`: unanswerable prompts deny with a reason.

## What bench sets for a trial

`-m provider/model` splits at the first `/` into `--provider`/`--model`.
Flags: `--permission bypassPermissions --no-theme --disallowed-tools
Agent,Task,TaskBatch,TeamCreate,TeamDelete,SendMessage,EnterPlanMode,ExitPlanMode`
(`disallowed_tools` replaces it; empty enables all), optional
`--reasoning-effort`, `--max-tokens`, feature flags and a relay `--base-url`.
Agent `config`, task `mcpServers` and `model_prices` form
`$state/config.json`. TinyKG runs `METACODES_KG_TRANSPORT=cli-exclusive` with
autostart off and remote KG variables unset. `HOME` is unchanged; task skills
are copied to `$HOME/.agents/skills`.

## Where errors can originate

The image's own `~/.claude/settings.json`, project `.claude/` files or
`.mcp.json` can alter permissions and tools. A wrong `-m` prefix changes
the route. The trial's wall-clock limit is Harbor's agent timeout
(3x for teamwork, `TEAMWORK_TIMEOUT_MULTIPLIER`).

## Sources

Inspected on 2026-12-17 at `04caf2b0b3289231fb585b863c6129829405f499`.

- [LOCAL_CONFIG](https://github.com/metask-ai/metacodes/blob/04caf2b0b3289231fb585b863c6129829405f499/doc/LOCAL_CONFIG.md),
  [API.md](https://github.com/metask-ai/metacodes/blob/04caf2b0b3289231fb585b863c6129829405f499/doc/API.md),
  [SKILLS_AND_MCP](https://github.com/metask-ai/metacodes/blob/04caf2b0b3289231fb585b863c6129829405f499/doc/SKILLS_AND_MCP.md),
  [arguments.zig](https://github.com/metask-ai/metacodes/blob/04caf2b0b3289231fb585b863c6129829405f499/packages/runner/src/arguments.zig),
  [file_config.zig](https://github.com/metask-ai/metacodes/blob/04caf2b0b3289231fb585b863c6129829405f499/packages/coding/src/core/file_config.zig).
- [command.py](https://github.com/metask-ai/metacodes-bench/blob/main/bench/harbor/command.py),
  [metacodes_agent.py](https://github.com/metask-ai/metacodes-bench/blob/main/bench/harbor/metacodes_agent.py).
