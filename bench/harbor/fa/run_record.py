"""How each reviewed run ended, for `fa classify`: Harbor and the harness record it outside
the trace AutoFA reads, so the reviewer gets it through a tool of its own."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable, Dict, List

from bench.harbor.bench import data
from bench.harbor.bench.runner import atomic_json

FILENAME = "runs.json"
MESSAGE_CHARACTERS = 600
MEANINGS = {
    "max_turns": "Cut off: the harness stopped the agent at its turn limit.",
    "timeout": "Cut off: Harbor stopped the agent at the task's time limit.",
    "output_tokens": "Cut off: the agent reached its output token limit.",
    "context_length": "Cut off: the conversation no longer fit the model's context window.",
    "budget": "Cut off: the run spent its cost budget.",
    "unexecuted_tool_call": "Not cut off, and not a decision by the model to stop: the model's last reply was a tool "
                            "call, but its text arrived inside the reasoning. The harness did not recognize or "
                            "execute it, took the reply as empty and ended the run. A null tool means the model "
                            "left out the call's opening tag.",
    "empty_reply": "Not cut off: the model returned a reply with neither text nor a tool call, and the harness "
                   "accepted it as the final answer.",
    "completed": "Not cut off: the agent gave its final answer by itself.",
    "unrecorded": "No limit or exception was recorded, and this harness does not record why it stopped.",
    "other": "Stopped for the recorded stop_reason or exception.",
}

INSTRUCTIONS = (
    " read_run_record returns how this run ended, as recorded by Harbor and the harness: whether a turn, time, token "
    "or cost limit cut it off, how many turns and how much time it used, and where the time went. The trace does not "
    "show this, so read it before you decide, and begin the rationale by stating how the run ended with those numbers. "
    "Never call the ending unknown or guess at truncation when the record states it. A limit is not by itself the root "
    "cause: when the run was cut off, inspect the trace for what consumed the turns or time, such as repeated failed "
    "attempts, an abandoned approach or slow commands, and attribute the failure to that; if the run was still making "
    "sound progress and no earlier error explains the shortfall, say so and abstain. When it was not cut off, do not "
    "cite a limit as a possible cause. When ended_by is unexecuted_tool_call, the run ended because the call shown in "
    "unexecuted_tool_call was never executed while the model was still working: attribute the ending to that lost call, "
    "not to the model stopping early, giving up or only partially completing the task. Find it with search_trace, using a "
    "line of its text; it is in the reasoning of the trace's last event, which is the critical event to cite. Earlier lost calls that the run recovered from did not end it. Causal claims "
    "and citations still come from the trace."
)


def describe(trial_dir: Path) -> Dict[str, Any]:
    row = data.trial_row(trial_dir)
    split = data.time_split(row, trial_dir, data.tool_events(trial_dir))
    result = data.read_json(trial_dir / "result.json") or {}
    config = data.read_json(trial_dir / "config.json") or {}
    ended_by = data.run_end(row)
    lost_call = data.unexecuted_tool_call(data.read_json(trial_dir / "agent" / "trajectory.json"))
    configured = ((config.get("agent") or {}).get("kwargs") or {}).get("max_turns")
    return {
        "ended_by": ended_by,
        "meaning": MEANINGS[ended_by],
        "unexecuted_tool_call": lost_call,
        "stop_reason": row["stop_reason"],
        "exception": row["exception"],
        "exception_message": str((result.get("exception_info") or {}).get("exception_message") or "")[:MESSAGE_CHARACTERS],
        "turns": row["turns"],
        "turn_limit": row["turns"] if ended_by == "max_turns" and configured is None else configured,
        "tool_calls": row["tool_calls"],
        "agent_seconds": split["agent_s"],
        "waiting_for_model_seconds": split["model_s"],
        "running_tools_seconds": split["tool_s"],
        "output_tokens": row["output_tokens"],
        "total_tokens": row["total_tokens"],
        "failed_model_requests": row["request_service_errors"],
    }


def load(directory: Path) -> Dict[str, Dict[str, Any]]:
    path = directory / FILENAME
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def save(directory: Path, job_dir: Path, trials: List[str]) -> None:
    records = load(directory)
    for trial in trials:
        if trial not in records and (job_dir / trial / "result.json").is_file():
            records[trial] = describe(job_dir / trial)
    atomic_json(directory / FILENAME, records)


def admit_scored(job_dir: Path, trials: List[str]) -> None:
    """AutoFA skips every trial with an exception, including one the verifier scored after a
    limit stopped the agent. Clear it in the exported copy; the run record keeps it."""
    for trial in trials:
        path = job_dir / trial / "result.json"
        result = data.read_json(path)
        if result and result.get("exception_info") and data.trial_row(path.parent)["status"] in data.VALID:
            atomic_json(path, {**result, "exception_info": None})
            (path.parent / "exception.txt").unlink(missing_ok=True)


class RunRecord:
    def __init__(self, record: Dict[str, Any]):
        self.record = record
        self.seen = False

    def read(self) -> Dict[str, Any]:
        self.seen = True
        return self.record

    def gated(self, submit: Callable[..., Dict[str, Any]]) -> Callable[..., Dict[str, Any]]:
        def invoke(**arguments: Any) -> Dict[str, Any]:
            if not self.seen:
                raise ValueError("call read_run_record before submitting")
            return submit(**arguments)

        return invoke

    def tools(self, specs: List[Any]) -> List[Any]:
        own = [(name, description, schema, self.gated(call) if name == "submit_classification" else call)
               for name, description, schema, call in specs]
        return [*own, ("read_run_record", "Read how this run ended, its limits, and the turns and time it used.",
                       {"type": "object", "properties": {}, "required": [], "additionalProperties": False}, self.read)]
