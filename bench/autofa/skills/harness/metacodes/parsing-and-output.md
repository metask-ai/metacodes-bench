# Metacodes — Parsing and output

**At a glance:** Provider streams become `text`, `thinking` and `tool_use`
blocks; the loop, not the consumer, classifies visible output. The single
`result` line has no `subtype` or `is_error`: `stop_reason` and the exit code
are the outcome.

## How it works

Tool arguments are stored as sent, then canonicalized before hooks, permission
and execution. Unparsable or non-object JSON returns `{"error":{"code":"invalid_args",
"category":"user_error",…}}` (`InvalidArgumentsJson`); a repeated key returns
`DuplicateArgumentKey`; the call does not run. Tool errors share the envelope
`{code, category, detail, recoverable}`, categories `user_error`, `system_error`,
`safety`, `interrupted`. Bash returns `metacodes.bash-result.v2` JSON; a non-zero
`exit_code` is still `is_error:false`.

A mid-stream failure discards the partial turn (segment `discarded`, nothing
committed) and re-issues it: one silent re-issue per request when the connection
gave no answer and no tool call started, plus bounded transient and overload
retries. Discarded deltas stay in the NDJSON only. A turn cut at `max_tokens`
without a tool call gets a host continuation prompt (segment `continued`), at most
3 in a row; one more cut ends `max_tokens_exhausted`. Other dispositions:
`commentary` (text before tools or a refused final), `final`, `partial`.

`result` fields: `stop_reason`, `turns`, `tool_calls`, `continuations`,
`input_tokens` (excluding cache), `output_tokens`, `cache_read_input_tokens`,
`cache_creation_input_tokens`, `cost_usd` (price-table estimate), `usage_status`
(`unknown`: numbers are placeholders), `text`, `text_kind` (`final`, `partial`,
`unclassified`, `none`), optional `file_changes`, `test_integrity`,
`mcp_unavailable`. Provider error detail is not in `result` (stderr only).

| `stop_reason` | Exit | Meaning |
|---|---|---|
| `end_turn` | 0 | model ended, possibly after host nudges |
| `max_turns` | 0 | 400-turn default |
| `budget` | 0 | cost or request gate |
| `tool_loop` | 0 | 3 unrecoverable `system_error` results, or a failed host repair |
| `stalled` | 0 | stall gate (`--stall-gate`) |
| `suspended` | 2 | a UI tool is waiting for `--resume-response` |
| `api_error`, `tool_error`, `aborted`, `max_tokens_exhausted` | 1 | failure |

A run that errors before its result prints `error: <Name>` and exits 1 with no
`result`; usage errors exit 2.

## Where errors can originate

The wrapper returns metacodes' status, 70–72 for its own setup, or 73 when
metacodes exited 0 but not exactly one transcript exists. Harbor reports a
non-zero exit as the trial exception; triage counts `NonZeroAgentExitCodeError`
as harness-invalid. Bench reads `stop_reason` from `result`: `max_turns` →
`limit: max_turns`, `api_error` → invalid `provider:`; `end_turn` with empty text
is `empty_final`. Exit 1 with a `result` keeps a full trajectory; no `result`
gives `killed_trace` (any transcript steps plus one `system` step).

## Sources

Inspected on 2026-12-17 at `04caf2b0b3289231fb585b863c6129829405f499`.
- [headless.zig](https://github.com/metask-ai/metacodes/blob/04caf2b0b3289231fb585b863c6129829405f499/packages/runner/src/headless.zig),
  [agent_loop.zig](https://github.com/metask-ai/metacodes/blob/04caf2b0b3289231fb585b863c6129829405f499/packages/coding/src/core/agent_loop.zig),
  [tool_error.zig](https://github.com/metask-ai/metacodes/blob/04caf2b0b3289231fb585b863c6129829405f499/packages/coding/src/core/tool_error.zig),
  [output_semantics.zig](https://github.com/metask-ai/metacodes/blob/04caf2b0b3289231fb585b863c6129829405f499/packages/guard/src/core/output_semantics.zig).
- [command.py](https://github.com/metask-ai/metacodes-bench/blob/main/bench/harbor/command.py),
  [data.py](https://github.com/metask-ai/metacodes-bench/blob/main/bench/harbor/bench/data.py),
  [triage.py](https://github.com/metask-ai/metacodes-bench/blob/main/bench/harbor/bench/triage.py).
