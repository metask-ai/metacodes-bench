# Metacodes — Architecture and loop

**At a glance:** A headless run is one call to `agent_loop.run` driven by
`packages/runner/src/headless.zig`. Turns repeat until the model ends without
tool calls or a limit, gate or failure stops the run; the process then prints
one `result` event and exits by `stop_reason`.

## How it works

1. Each turn streams the conversation to the provider, collects text and
   `tool_use` blocks, decides permissions serially, then runs tools through
   `tool_exec.executeSlots`. Consecutive concurrency-safe calls
   (`isConcurrencySafeInput`, e.g. Read/Glob/Grep) run in parallel threads;
   unsafe ones run serially. Results are committed in original call order.
2. No `tool_use` means `end_turn`, unless an enabled gate (e.g.
   `verification_final_gate`, `requirement_ledger`) appends a bounded host
   nudge (`MAX_HOST_INJECTIONS_PER_RUN`) and continues, or a
   background job is pending: the loop then waits for its exit notice
   (headless timeout 30 min, at most 20 wakeups) and runs another turn.
3. Before sampling, auto-compaction summarizes history when the estimated
   request exceeds a threshold derived from the context window (floor
   `MIN_AUTO_COMPACT_THRESHOLD`). A provider `ContextWindowExceeded` triggers
   `recoverContextWindowExceeded`: summary compaction, then trimming the
   oldest pair, then `api_error`.
4. A reply cut at `max_tokens` is continued up to `MAX_CONTINUATIONS` (3) in
   a row; still cut and no tool call gives `max_tokens_exhausted`. A silent
   stream failure before any tool call gets `STREAM_RETRIES_PER_REQUEST` (1)
   re-issue; headless adds `max_stream_turn_retries = 2` per run. Discarded
   attempts stay in NDJSON as `discarded` output segments.

`StopReason`: `end_turn`, `max_turns`, `aborted`, `tool_error`, `api_error`,
`tool_loop`, `suspended`, `backgrounded`, `budget`, `max_tokens_exhausted`,
`stalled`. Headless leaves `max_turns` at the default 400 and sets no
`cost_budget_usd`. `tool_loop` fires after `MAX_ENVIRONMENT_FAULTS` (3)
non-recoverable `system_error` tool results. `stalled` needs `--stall-gate`
in headless.

Subagents (`Agent`/`Task`, `core/subagent.zig`) run their own conversation
with a default 20-turn cap; their output is the parent's tool result. Bench
disables them by default via `--disallowed-tools`.

## Run end and exit code

`exitCodeFor`: 0 for `end_turn`, `max_turns`, `budget`, `tool_loop`,
`stalled`; 2 for `suspended` (and usage errors); 1 otherwise. The `result`
line carries `stop_reason`, `turns`, `tool_calls`, `continuations`, token
counts, `cost_usd`, `usage_status` and the final text and its kind
(`final`/`partial`/`unclassified`/`none`).

## Where errors can originate

Exit 0 is not success: `max_turns` or `tool_loop` also exit 0. Separate
harness retries/compactions from model behavior before judging a turn. A
missing `result` line means the process was killed (see
[trace-format.md](trace-format.md)).

## Sources

Inspected on 2026-12-17 at `04caf2b0b3289231fb585b863c6129829405f499`.

- [agent_loop.zig](https://github.com/metask-ai/metacodes/blob/04caf2b0b3289231fb585b863c6129829405f499/packages/coding/src/core/agent_loop.zig),
  [tool_exec.zig](https://github.com/metask-ai/metacodes/blob/04caf2b0b3289231fb585b863c6129829405f499/packages/coding/src/core/tool_exec.zig),
  [subagent.zig](https://github.com/metask-ai/metacodes/blob/04caf2b0b3289231fb585b863c6129829405f499/packages/coding/src/core/subagent.zig).
- [headless.zig](https://github.com/metask-ai/metacodes/blob/04caf2b0b3289231fb585b863c6129829405f499/packages/runner/src/headless.zig),
  [CORE_REFERENCE §4](https://github.com/metask-ai/metacodes/blob/04caf2b0b3289231fb585b863c6129829405f499/doc/CORE_REFERENCE.md).
