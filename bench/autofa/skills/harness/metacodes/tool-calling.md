# Metacodes — Tool calling

**At a glance:** Native `tool_use` calls are checked for permission, run in batches
and returned as `tool_result`s in call order. Failures are a JSON envelope
`{"error":{"code","category","detail","recoverable"}}`; Bash returns
`metacodes.bash-result.v2`.

## How it works

Built-ins include `Read`, `Write`, `Edit`, `ApplyPatch`, `Glob`, `Grep`, `Bash`,
`BashOutput`, `KillShell`, `Monitor`, `ReadArtifact`, `WebFetch`, `WebSearch`, `Task*`,
`Agent`, `ToolSearch`, `CallTool`, `Kg*`; team tools are swarm-gated, `ExecuteCode`
preview-gated, `Skill` added when skills exist. MCP tools are `mcp__<server>__<tool>`.
Deferred tools show only in `# Deferred tools`; the model needs `ToolSearch` for the
schema and `CallTool` to invoke. Bench passes
`--disallowed-tools` (default `Agent,Task,TaskBatch,TeamCreate,TeamDelete,SendMessage`
plus plan-mode names that are not built-ins here): exact names are removed from
the provider schema and still denied at dispatch.

Permission: deny rules win even in `bypassPermissions` (bench's mode); then settings
allow/ask; then the mode. Denials are `permission_denied`, category `safety`. `Edit`/
`Write` on an existing file need a prior `Read` (`not_read`) and an unchanged file
(`stale_file`). Bad JSON or arguments are `invalid_args`; unknown names `unknown_tool`.

| Boundary | Contract | Implication |
|---|---|---|
| `Bash` | `/bin/sh -c` in session cwd; `timeout` ms, default 120,000, max 24 h | At timeout the job is killed: `timeout` error |
| Auto-background | Still running after 15 s: `{"auto_backgrounded":true,"job_id"}` | Not finished; check `BashOutput`/exit notice |
| `bash-result.v2` | Per channel: `stdout`, `_encoding`, `_captured_bytes`, `_original_bytes`, `_sha256`, `_capture_complete`, `_truncated`, `_artifact_id`, `_recoverable`, `_read`; plus `exit_code` | Head+tail preview; rest via `ReadArtifact` |
| `Read` | 2,000 lines; 256 KiB whole-file cap; 2,000-byte lines; 100 KiB out | Partial view, not whole file |
| Other large results | `metacodes.tool-result-projection.v1` envelope | Budget in `prompt-and-context.md` |
| Sandbox | bubblewrap+seccomp/Seatbelt only if `SandboxSettings.enabled` (default false) | Do not assume isolation |

Parallelism: consecutive concurrency-safe calls (`Read`, `ReadArtifact`, `Glob`, `Grep`,
`WebFetch`, `BashOutput`, strictly read-only `Bash`) run on threads; others run
serially; results keep call order. Auto-allowed safe calls may start while the
response still streams (prefetch), before the assistant message is complete.

MCP (stdio, Streamable HTTP, SSE): bench maps task servers into `mcpServers`; closed,
crashed, auth-required or indeterminate calls are `system_error`, `recoverable:false`.

## Where errors can originate

A `system_error` with `recoverable:false` counts as an environment fault
(`environment_fault`); after `MAX_ENVIRONMENT_FAULTS`=3 the run stops `tool_loop`.
Separate `user_error` (model-fixable), `safety` denials, environment faults and
timeouts. Nonzero `exit_code` is a normal result; check `_truncated` and
`_capture_complete` before trusting output.

## Sources

Inspected on 2026-12-17 at `04caf2b0b3289231fb585b863c6129829405f499`.
- [Registry](https://github.com/metask-ai/metacodes/blob/04caf2b0b3289231fb585b863c6129829405f499/packages/coding/src/tools.zig),
  [Bash](https://github.com/metask-ai/metacodes/blob/04caf2b0b3289231fb585b863c6129829405f499/packages/coding/src/tools/bash.zig),
  [errors](https://github.com/metask-ai/metacodes/blob/04caf2b0b3289231fb585b863c6129829405f499/packages/coding/src/core/tool_error.zig).
- [Permission](https://github.com/metask-ai/metacodes/blob/04caf2b0b3289231fb585b863c6129829405f499/packages/guard/src/permission/decision.zig),
  [MCP](https://github.com/metask-ai/metacodes/blob/04caf2b0b3289231fb585b863c6129829405f499/doc/MCP_ARCHITECTURE.md),
  [sandbox](https://github.com/metask-ai/metacodes/blob/04caf2b0b3289231fb585b863c6129829405f499/doc/SANDBOX_DESIGN.md),
  [bench](https://github.com/metask-ai/metacodes-bench/blob/main/bench/harbor/command.py).
