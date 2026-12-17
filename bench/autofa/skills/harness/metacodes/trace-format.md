# Metacodes — Trace format

**At a glance:** A Harbor trial keeps two native streams in `agent/`: the live
NDJSON event log ending in one `result` line, and the session transcript of
committed messages. Bench builds ATIF `trajectory.json` from the transcript and
takes totals from `result`; ATIF is a lossy projection.

## How it works

| File in `agent/` | Shape | Authoritative for |
|---|---|---|
| `metacodes-output.jsonl` | stdout of `metacodes-runner … - --json --stream-json` | Stop reason, totals, timeline, discarded attempts |
| `metacodes-transcript.jsonl` | `{role, delivered, blocks, origin?}`; blocks `text`, `thinking`, `tool_use` (`id`, `name`, `input` as JSON string), `tool_result` (`tool_use_id`, `content`, `is_error`) | Full tool inputs and outputs the model saw |
| `metacodes-stderr.log` | warnings, `error: …` lines | Crash and setup causes |
| `metacodes-session-id` | session dir name, written only if exactly one transcript exists | Identity |
| `trajectory.json` | ATIF written by the adapter | Derived view only |

NDJSON types: `turn_begin`, `turn_end{tool_calls}`, `text`/`thinking` deltas,
`tool_start{id,name,input,input_bytes}`, `tool_result{id,name,is_error,elapsed_ms,content_bytes,content}`,
`usage` (per-stream increments of input, output, cache read/creation tokens),
`output_segment_begin/end{index,turn,group,disposition}`, `context_warning`,
`auto_compact{dropped,kept}`, `run_end{stop_reason}`, then `result`. `input` and
`content` are previews cut at 2048 bytes with `"truncated":true`; the transcript
keeps the full bytes. Retry notices are not emitted.

Conversion (`transcript_ir`): each row with text, thinking or tool calls is one
step (`assistant`→`agent`, `user`→`user`), so normally one agent step per model
turn. `thinking`→`reasoning_content`; `tool_use`→`tool_calls` (non-object input
kept as `{"_raw_json":…}`); each `tool_result` attaches to its call's step as
`observation.results[]` with `extra.is_error`; an unmatched result becomes a
`user` step with `extra.orphan_tool_result`. `final_metrics`: prompt tokens =
`input_tokens` + cache read + cache creation; `extra.metacodes_stop_reason`,
`metacodes_turns`, `metacodes_tool_calls`.

With no `result` line the adapter writes `killed_trace`: steps from any transcript
copy, then a `system` step "stopped before it reported a result (timeout, SIGTERM
or OOM)", `metacodes_stop_reason:"killed_no_result"`, counts summed from streamed
`turn_begin`, `tool_start` and `usage`. Observed cancelled trials had no
transcript, so the trajectory was that one step.

## Where errors can originate

Host-injected rows (`origin:"host"`, or text riding with tool results, such as
verification nudges and continuation prompts) become `source:"user"` steps: not
task input. Steps have no timestamps or per-step usage; `model_name` is the
Harbor `-m` string and `agent_info.model_info.provider` is null. Lost in ATIF:
`delivered`, `origin`, `continuations`, `usage_status`, `text_kind`,
`file_changes`, discarded segments. Never collected: `meta.json` (compaction
boundary and summary), `spans.jsonl` (request attempts), tool-result artifacts.
Request timing lives in the job's `.bench-metrics/<trial>.jsonl`. Unknown block
types (`image`, `reasoning_item`) or duplicate call ids make conversion raise.

## Sources

Inspected on 2026-12-17 at `04caf2b0b3289231fb585b863c6129829405f499`.
- [stream_json_backend.zig](https://github.com/metask-ai/metacodes/blob/04caf2b0b3289231fb585b863c6129829405f499/packages/runner/src/stream_json_backend.zig),
  [SAVED_SESSION_CONTRACT.md](https://github.com/metask-ai/metacodes/blob/04caf2b0b3289231fb585b863c6129829405f499/doc/SAVED_SESSION_CONTRACT.md).
- [command.py](https://github.com/metask-ai/metacodes-bench/blob/main/bench/harbor/command.py),
  [trace.py](https://github.com/metask-ai/metacodes-bench/blob/main/bench/workbuddy/trace.py),
  [metacodes_agent.py](https://github.com/metask-ai/metacodes-bench/blob/main/bench/harbor/metacodes_agent.py).
