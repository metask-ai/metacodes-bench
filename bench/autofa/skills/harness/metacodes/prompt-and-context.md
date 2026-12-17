# Metacodes — Prompt and context

**At a glance:** Each request is `system` + tools + a projection of the conversation:
a synthetic `<system-reminder>` user message, an optional compaction summary, the
active messages, then repair. Raw history keeps more than the model sees.

## How it works

`system_prompt.zig` renders ordered sections with stable ids: `metacodes:identity`
("You are MetaCode..."), `safety-policy` and `system` (locked), `doing-tasks`,
`validation`, `actions`, `using-tools` (built from the enabled tool names),
`deferred-tools` (names + one-line summaries only), `tone`, `output-efficiency`,
`progress`, then volatile `env` (cwd, git flag, platform, shell, OS, model id,
knowledge cutoff), `memory`, `skills` (`# Available skills`, only when `Skill` is
enabled), `agents`, `kg`. A host profile may replace or remove non-locked sections.

Project instructions are not in `system`. `claudemd.load` collects
`~/.claude/CLAUDE.md`, `<state root>/AGENTS.md`, then for every directory from `/` down
to cwd: `CLAUDE.md`, `.claude/CLAUDE.md`, `AGENTS.md`, `.metacodes/AGENTS.md`, then
each `CLAUDE.local.md` (later = higher priority). `@import`s are inlined; files over
4 MiB are skipped silently. `user_context.zig` wraps them, the `MEMORY.md` index
(cut to 200 lines / 25,000 bytes), any KG summary and `# currentDate` in one
`<system-reminder>` prepended as the first user message.
`CLAUDE_CODE_DISABLE_CLAUDE_MDS` drops all but the date.

`buildApiMessagesWithFeatures` sends `[user context] + [compact_summary as assistant]
+ activeMessages() + [synthetic input]`, then `normalizeApiMessages` strips orphan
`tool_result`s, fills missing results and merges same-role neighbors. Host notes of
disabled features are omitted; for non-vision models older images become a text stub.

Auto-compaction (`ContextPressure`): reserve = max(`max_tokens`, min(20,000,
window/2)); effective window = window − reserve (or a learned server cap, if lower);
threshold = effective − 13,000 (scaled above 200K), floor 32,000 ≤ blocking limit. The
model summarizes dropped messages (no tools, 9-section template) and the last
`auto_compact_keep_recent`=10 are kept; if summarization fails, only the recent ones
remain. Originals stay in the conversation but are no longer sent. Events:
`context_warning`, `auto_compact`, `diag_compact_begin`/`diag_compact_end`.

Tool output reaching history is bounded by `result_budget`: per result
window/8 bytes, clamped 8–64 KiB; per turn 1.2 bytes per window token, 16–200 KiB.
Overflow becomes a preview envelope with an `artifact_id` (see `tool-calling.md`).

## Where errors can originate

For a "forgotten" requirement, check whether it was in an instruction file on the
chain, fit the budgets, or was dropped by compaction (summary present, originals
inactive). Prompt sections and reminders are harness text, not user requests.
Volatile sections and the reminder change between runs; compare the submitted
request, not the files on disk. Overflow handling is in `model-interaction.md`.

## Sources

Inspected on 2026-12-17 at `04caf2b0b3289231fb585b863c6129829405f499`.
- [System prompt](https://github.com/metask-ai/metacodes/blob/04caf2b0b3289231fb585b863c6129829405f499/packages/coding/src/core/system_prompt.zig),
  [instruction chain](https://github.com/metask-ai/metacodes/blob/04caf2b0b3289231fb585b863c6129829405f499/packages/coding/src/core/memory/claudemd.zig),
  [user context](https://github.com/metask-ai/metacodes/blob/04caf2b0b3289231fb585b863c6129829405f499/packages/coding/src/core/memory/user_context.zig).
- [Agent loop](https://github.com/metask-ai/metacodes/blob/04caf2b0b3289231fb585b863c6129829405f499/packages/coding/src/core/agent_loop.zig),
  [context pressure](https://github.com/metask-ai/metacodes/blob/04caf2b0b3289231fb585b863c6129829405f499/packages/ai/src/core/context_pressure.zig),
  [result budget](https://github.com/metask-ai/metacodes/blob/04caf2b0b3289231fb585b863c6129829405f499/packages/kernel/src/result_budget.zig).
