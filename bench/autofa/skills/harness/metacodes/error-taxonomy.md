# Metacodes — Error taxonomy

**At a glance:** These are candidate mechanisms for investigation, not metacodes
error codes or automatic labels. A failed tool call or retried request can
recover without causing the final task failure.

## How to use this file

| Candidate category | Observable symptom | Confirm before attribution | Control/source |
|---|---|---|---|
| Provider failure | `api_error`, exit 1, `discarded` segments | stderr next-step line, relay 429/5xx in `.bench-metrics` | [Model interaction](model-interaction.md) |
| No TLS trust | Every request fails `TlsInitializationFailed` | Image CA bundle, install CA step | Bench `ensure_ca_bundle` |
| Output truncation | `continuations>0`, `max_tokens_exhausted`, `text_kind:"partial"` | `--max-tokens`, effort, thinking volume of cut turns | `MAX_CONTINUATIONS` |
| Malformed tool call | `invalid_args` result, `_raw_json` in ATIF | Raw `input` in transcript, next call | [Parsing](parsing-and-output.md) |
| Lost observation | `*_truncated:true`, `*_artifact_id` in Bash JSON | Did the model read the artifact? NDJSON 2 KB preview is not model-visible | [Tool contracts](tool-calling.md) |
| Permission or tool policy | `permission_denied` (`safety`), tool absent | `bypassPermissions`, `--disallowed-tools` default list | [Configuration](configuration.md) |
| Bash timeout or background | `code:"timeout"`; `auto_backgrounded` after 15 s | `timeout` arg (120 s default), later `BashOutput` | Bash tool |
| Environment breaker | `tool_loop` after 3 unrecoverable `system_error` | `working_dir_unavailable`, `spawn_failed` results | Agent loop |
| Run without result | `killed_no_result`, one `system` step | Exit code, stderr, `exception.txt`; the step text names timeout even for crashes | Headless runner, adapter |
| Install failure | Exception before any agent output | SHA-256 check, `--version --json`, glibc floor | Bench `install` |
| Harbor limit or cancel | `AgentTimeoutError` or `CancelledError`, killed trace | Agent timeout vs work done, job cancellation | Harbor trial |
| Ended after edit | `ended_after_edit`, ignored verification nudges | Verifier output, enabled gate features | Bench symptoms |
| Missing dependency | `command not found`, `No module named` | Image contents, network, install attempts | Task environment |
| Compaction loss | `auto_compact`, `context_warning`, re-reading known facts | `meta.json` not collected; transcript keeps old rows | [Context](prompt-and-context.md) |
| Conversion artifact | Host text as `user` steps, missing transcript | Raw NDJSON and transcript | [Trace format](trace-format.md) |

## Where errors can originate

- **Model:** wrong plan, unverified finish, bad arguments, ignoring errors.
- **Metacodes harness:** retry and continuation limits, breaker and stall stops,
  host nudges, output truncation, tool timeouts, `api_error` classification.
- **Bench wrapper:** install, CA and relay setup, wrapper exits 70–73,
  default disallowed tools, ATIF conversion.
- **Task environment:** missing packages, no CA bundle, old glibc, network.
- **Verifier:** errors in its own output (`verifier_errors`); a `Verifier*`
  exception is invalid, not an agent failure.

Retain trial, session id, call ids, `stop_reason`, exit code and raw files.

## Sources

Inspected on 2026-12-17 at `04caf2b0b3289231fb585b863c6129829405f499`.
- [agent_loop.zig](https://github.com/metask-ai/metacodes/blob/04caf2b0b3289231fb585b863c6129829405f499/packages/coding/src/core/agent_loop.zig),
  [bash.zig](https://github.com/metask-ai/metacodes/blob/04caf2b0b3289231fb585b863c6129829405f499/packages/coding/src/tools/bash.zig),
  [HEADLESS_RUNNER.md](https://github.com/metask-ai/metacodes/blob/04caf2b0b3289231fb585b863c6129829405f499/doc/HEADLESS_RUNNER.md).
- [metacodes_agent.py](https://github.com/metask-ai/metacodes-bench/blob/main/bench/harbor/metacodes_agent.py),
  [data.py](https://github.com/metask-ai/metacodes-bench/blob/main/bench/harbor/bench/data.py),
  [BENCH_WORKBENCH.md](https://github.com/metask-ai/metacodes-bench/blob/main/bench/BENCH_WORKBENCH.md).
