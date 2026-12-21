"""Sort the tasks of compared jobs into triage groups from one primary job's attempts."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence

from bench.harbor.bench.data import VALID, cause_code

GROUPS = (
    ("no_run", "主 agent 没有完整运行", "全部无效且有 agent 或接口原因：先修 harness"),
    ("others_pass", "未通过，别人能过", "有完整运行但 0 次通过，对照 agent 至少通过 1 次：有成功轨迹可对照"),
    ("flaky", "不稳定", "至少通过 1 次，但不是每次有效运行都过：对比成功和失败轨迹找分叉点"),
    ("none_pass", "未通过，谁都没过", "所有 agent 都没通过：先查题目和判分"),
    ("stable", "稳定通过", "每次有效运行都通过"),
    ("env", "环境问题，排除", "全部无效且都是环境、安装或判分原因"),
)
NEAR_MISS = 0.8


def harness_invalid(row: Dict[str, Any]) -> bool:
    if row.get("status") != "invalid":
        return False
    code = cause_code("invalid", row.get("cause")) or ""
    return code.startswith(("provider:", "agent:")) or code == "other:NonZeroAgentExitCodeError"


def failure_kind(row: Dict[str, Any]) -> Optional[str]:
    status = row.get("status")
    if status in ("pass", "running"):
        return None
    if status == "timeout" or (row.get("cause") or "").startswith("limit:"):
        return "limit"
    if status != "invalid":
        return "judged"
    return "harness" if harness_invalid(row) else "env"


def _ratio(tests: Optional[Dict[str, Any]]) -> float:
    return tests["passed"] / tests["total"] if tests and tests.get("total") else -1.0


def classify(own: Sequence[Dict[str, Any]], others: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    valid = [r for r in own if r.get("status") in VALID]
    passed = sum(1 for r in own if r.get("status") == "pass")
    other_passed = sum(1 for r in others if r.get("status") == "pass")
    failures = {"judged": 0, "limit": 0, "harness": 0, "env": 0}
    for r in own:
        kind = failure_kind(r)
        if kind:
            failures[kind] += 1
    scored = [t for t in (r.get("tests") for r in valid if r.get("status") != "pass") if t and t.get("total") and t["passed"] < t["total"]]
    best = max(scored, key=_ratio, default=None)
    if not own or (not valid and failures["harness"]):
        kind = "no_run"
    elif not valid:
        kind = "env"
    elif passed == len(valid):
        kind = "stable"
    elif passed:
        kind = "flaky"
    else:
        kind = "others_pass" if other_passed else "none_pass"
    return {
        "kind": kind,
        "passed": passed,
        "valid": len(valid),
        "runs": len(own),
        "other_passed": other_passed,
        "failures": failures,
        "best_tests": best,
        "near_miss": _ratio(best) >= NEAR_MISS,
    }


def _cell(row: Dict[str, Any]) -> Dict[str, Any]:
    return {key: row.get(key) for key in ("trial", "status", "cause", "reward", "exception", "tests", "attempt_number", "stop_reason")}


def triage(jobs: List[Dict[str, Any]], primary: Optional[str] = None) -> Dict[str, Any]:
    names = [job["name"] for job in jobs]
    if primary in names:
        jobs = [jobs[names.index(primary)]] + [job for job in jobs if job["name"] != primary]
    attempts: List[Dict[str, List[Dict[str, Any]]]] = []
    for job in jobs:
        by_task: Dict[str, List[Dict[str, Any]]] = {}
        for row in job.get("rows") or []:
            by_task.setdefault(row["task"], []).append(row)
        for rows in by_task.values():
            rows.sort(key=lambda r: r.get("attempt_number") or 0)
        attempts.append(by_task)
    tasks = sorted({task for by_task in attempts for task in by_task})
    order = {key: i for i, (key, _, _) in enumerate(GROUPS)}
    entries = []
    for task in tasks:
        runs = [by_task.get(task, []) for by_task in attempts]
        verdict = classify(runs[0], [r for rows in runs[1:] for r in rows])
        entries.append({"task": task, **verdict, "cells": [[_cell(r) for r in rows] for rows in runs]})
    entries.sort(key=lambda e: (order[e["kind"]], -e["other_passed"], -_ratio(e["best_tests"]), e["task"]))
    return {
        "primary": jobs[0]["name"] if jobs else None,
        "jobs": [{key: job.get(key) for key in ("name", "profile_name", "agent", "model", "suite_name")} for job in jobs],
        "groups": [
            {"kind": key, "label": label, "hint": hint, "tasks": [e for e in entries if e["kind"] == key]}
            for key, label, hint in GROUPS
        ],
    }
