# Metacodes — Model interaction

**At a glance:** A neutral `Provider` (Anthropic Messages, OpenAI chat/completions or
Responses, Gemini, Bedrock Converse) sits over a per-vendor `Dialect` that shapes
thinking, tools and system text. All requests stream; connect retry, mid-stream
re-issue, `max_tokens` continuation and overflow recovery are separate mechanisms.

## How it works

Bench splits Harbor's `provider/model` at the first `/` into `--provider`/`--model`,
runs `--permission bypassPermissions`, and may add `--reasoning-effort`, `--max-tokens`
and a relay `--base-url`. The route declares the dialect, else it is inferred by name.

Reasoning: the Anthropic wire sends `output_config.effort` + `thinking:{"type":"adaptive"}`
only when an effort is set, and never echoes thinking blocks back. OpenAI chat sends
`reasoning_effort`; Responses sends `reasoning.effort`, `store:false`, and replays
`reasoning` items. Thinking is a separate `thinking` stream event, not answer text.

Output cap: Anthropic `max_tokens` = `--max-tokens` > `/v1/models` catalog > built-in
table > 16384. The OpenAI serializers send no output-token field (server default).
Stops normalize to `StopReason` (`end_turn`, `tool_use`, `max_tokens`, `stop_sequence`,
`pause_turn`, `refusal`, `unknown`); OpenAI `length` and Responses `max_output_tokens`
map to `max_tokens`. A truncated turn gets a host continuation prompt
(`CONTINUE_AFTER_TRUNCATION`, or `RESPOND_AFTER_SILENT_TRUNCATION` if nothing visible),
at most `MAX_CONTINUATIONS=3` in a row, then the run stops `max_tokens_exhausted`. A
stream ending with no stop report is `StreamIncomplete`, not a finish.

Retries: (1) connect/header phase, `isRetriableError` (network, 429, 500/502/503/529,
head stall), `defaultMaxRetries()`=10 (`CLAUDE_CODE_MAX_RETRIES`; 3 when
evaluation-gated), backoff 500 ms doubling to 32 s + ≤25% jitter, `Retry-After`
honored; its `retry_notice` UI event is not in headless NDJSON. (2) One mid-stream re-issue
(`STREAM_RETRIES_PER_REQUEST`) after `StreamStalled`/`StreamIncomplete`/`RequestFailed`
if no tool call had started; partial output is discarded. A server error frame
(`ApiError`) is not re-sent. (3) `ContextWindowExceeded` (text match) runs
`recoverContextWindowExceeded`: learn the cap, compact once, else `api_error`.

Idle limits: 120 s before headers; body `bodyIdleLimitMs` = 100 ms × `max_tokens`,
clamped to 600–1800 s. Usage comes as `usage` events (`input_tokens`,
`output_tokens`, `cache_read_input_tokens`, `cache_creation_input_tokens`).

## Where errors can originate

Separate provider errors (status, error frame), relay/gateway faults (TLS, 5xx,
silent stream) and model behavior (`refusal`, repeated `max_tokens`). A retried request
that later succeeds is not a failure. Discarded attempts and compaction summaries
cost tokens without adding turns. See `error-taxonomy.md` and `trace-format.md`.

## Sources

Inspected on 2026-12-17 at `04caf2b0b3289231fb585b863c6129829405f499`.
- [Dialect](https://github.com/metask-ai/metacodes/blob/04caf2b0b3289231fb585b863c6129829405f499/packages/ai/src/api/dialect.zig),
  [Claude](https://github.com/metask-ai/metacodes/blob/04caf2b0b3289231fb585b863c6129829405f499/packages/ai/src/api/dialects/claude.zig),
  [OpenAI](https://github.com/metask-ai/metacodes/blob/04caf2b0b3289231fb585b863c6129829405f499/packages/ai/src/api/openai_client.zig),
  [stream](https://github.com/metask-ai/metacodes/blob/04caf2b0b3289231fb585b863c6129829405f499/packages/ai/src/api/stream.zig).
- [Retry client](https://github.com/metask-ai/metacodes/blob/04caf2b0b3289231fb585b863c6129829405f499/packages/ai/src/client.zig),
  [agent loop](https://github.com/metask-ai/metacodes/blob/04caf2b0b3289231fb585b863c6129829405f499/packages/coding/src/core/agent_loop.zig).
- [Bench flags](https://github.com/metask-ai/metacodes-bench/blob/main/bench/harbor/command.py),
  [adapter](https://github.com/metask-ai/metacodes-bench/blob/main/bench/harbor/metacodes_agent.py).
