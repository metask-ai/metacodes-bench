"""Rerun with a change: the same tasks on another metacodes build, compared.

The tuning loop is: run a round, analyse the tasks metacodes failed, change
metacodes, run the same tasks again with the change, compare with the first
run. A plain rerun stays on its profile, so it runs the profile's frozen
bundle again and measures no change. A change rerun starts from a finished
job (the baseline), takes some of its tasks and queues them on the profile of
another build and/or other features; the new job's record names the baseline
in `baseline_job`.

This module holds what needs no workbench state: which tasks to take, the
target list format, which build a short name means, the refusal of a rerun
identical to its baseline, and the per-task comparison. Counts only: with a
few attempts per task a percentage or a verdict would claim more than the
sample holds.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from bench.harbor.bench import builds, data

BASELINE_FIELD = "baseline_job"
SELECT_FAILED = "failed"
SELECT_UNSOLVED = "unsolved"
SELECT_ALL = "all"
SELECTIONS = {
    SELECT_FAILED: "有未通过的有效尝试的题",
    SELECT_UNSOLVED: "有有效尝试但一次都没通过的题",
    SELECT_ALL: "基线作业的全部题",
}
NEWEST = "newest"
COMMIT_PREFIX = re.compile(r"^[0-9a-f]{7,40}$")
TASK_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/@+-]{0,199}$")
MAX_TARGET_TEXT = 64 * 1024
COUNT_KEYS = ("trials", "valid", "passed", "invalid", "running")


# ------------------------------------------------------------------ targets


def _target_line(raw: str) -> str:
    """A line without its `#` comment, list bullet and Markdown backticks."""
    return raw.split("#", 1)[0].replace("`", "").strip().lstrip("-*").strip()


def parse_targets(text: Any) -> Dict[str, List[str]]:
    """Task names per suite from a target list, the format a metacodes PR
    declares its targets in (the `- targets:` lines of its "Bench targets"
    section), or the same as a block:

        - targets: `terminal-bench-4.1`: `distributed-dedup`, `heat-pump-warranty`

        targets:
          terminal-bench-4.1: distributed-dedup, heat-pump-warranty
          swe-bench-pro: some-task

    One line per suite, `<suite id>: <task>, <task> ...` (commas or spaces).
    List bullets, Markdown backticks, blank lines and `#` comments are
    ignored. When some line is `targets: <suite>: ...`, only such lines are
    read, so the whole section or body of a PR can be given as it is;
    otherwise every line is an entry, and one without `<suite>:` names tasks
    of whichever suite the list is used for (key "")."""
    if not isinstance(text, str) or len(text) > MAX_TARGET_TEXT:
        raise ValueError(f"targets 必须是文本（不超过 {MAX_TARGET_TEXT // 1024}KB）")
    lines = [(number, _target_line(raw)) for number, raw in enumerate(text.splitlines(), 1)]
    keyed = [(number, line[len("targets:"):].strip()) for number, line in lines if line.lower().startswith("targets:")]
    if any(line for _, line in keyed):
        lines = keyed
    else:
        lines = [(number, line) for number, line in lines if not line.lower().startswith("targets:")]
    found: Dict[str, List[str]] = {}
    for number, line in lines:
        if not line:
            continue
        suite, sep, names = line.partition(":")
        if not sep:
            suite, names = "", line
        suite = suite.strip()
        if sep and not suite:
            raise ValueError(f"targets 第 {number} 行缺少评测集 id")
        tasks = [name for name in re.split(r"[,\s]+", names.strip()) if name]
        if not tasks:
            raise ValueError(f"targets 第 {number} 行没有题目名")
        for task in tasks:
            if not TASK_NAME.fullmatch(task):
                raise ValueError(f"targets 第 {number} 行的题目名无效：{task[:80]}")
            if task not in found.setdefault(suite, []):
                found[suite].append(task)
    if not found:
        raise ValueError("targets 里没有题目")
    return found


def target_tasks(text: Any, suite_id: str) -> List[str]:
    """The tasks a target list names for one suite."""
    parsed = parse_targets(text)
    tasks = list(parsed.get(suite_id, []))
    tasks += [task for task in parsed.get("", []) if task not in tasks]
    if not tasks:
        raise ValueError(f"targets 里没有评测集 {suite_id} 的题（列出的评测集：" +
                         "、".join(sorted(key for key in parsed if key)) + "）")
    return tasks


# -------------------------------------------------------------------- tasks


def task_counts(view: Optional[Dict[str, Any]]) -> Dict[str, Dict[str, int]]:
    """Per task, how a job's attempts ended: all of them, the valid ones
    (scored; an invalid attempt is no result), the passed ones, the invalid
    ones and those still running. Read from a job view's trial rows, or from
    the per-task summaries an SSH worker keeps."""
    counts: Dict[str, Dict[str, int]] = {}
    if not isinstance(view, dict):
        return counts
    if isinstance(view.get("rows"), list):
        for row in view["rows"]:
            task = row.get("task")
            if not task:
                continue
            entry = counts.setdefault(task, dict.fromkeys(COUNT_KEYS, 0))
            status = row.get("status")
            entry["trials"] += 1
            entry["valid"] += status in data.VALID
            entry["passed"] += status == "pass"
            entry["invalid"] += status == "invalid"
            entry["running"] += status == "running"
        return counts
    for task, summary in (view.get("task_summaries") or {}).items():
        if not isinstance(summary, dict):
            continue
        by_status = summary.get("counts") or {}
        valid = int(summary.get("valid") or 0)
        invalid = int(by_status.get("invalid") or 0)
        running = int(by_status.get("running") or 0)
        counts[task] = {"trials": int(summary.get("trials", valid + invalid + running)), "valid": valid,
                        "passed": int(by_status.get("pass") or 0), "invalid": invalid, "running": running}
    return counts


def select_tasks(tasks: Iterable[str], counts: Dict[str, Dict[str, int]], select: Any = SELECT_FAILED) -> List[str]:
    """The baseline tasks a change rerun takes when none are named. A task
    with only invalid attempts has no result to improve on and is left to
    the plain rerun of invalid tasks."""
    if select not in SELECTIONS:
        raise ValueError("select 只能是 " + "、".join(SELECTIONS))
    chosen = []
    for task in tasks:
        entry = counts.get(task) or dict.fromkeys(COUNT_KEYS, 0)
        if select == SELECT_ALL \
                or (select == SELECT_FAILED and entry["valid"] > entry["passed"]) \
                or (select == SELECT_UNSOLVED and entry["valid"] > 0 and entry["passed"] == 0):
            chosen.append(task)
    return chosen


def checked_tasks(value: Any) -> List[str]:
    if not isinstance(value, list) or not value or not all(isinstance(t, str) and TASK_NAME.fullmatch(t) for t in value):
        raise ValueError("tasks 必须是题目名的非空列表")
    return list(dict.fromkeys(value))


# ------------------------------------------------------------------- builds


def pick_build(choices: List[Dict[str, Any]], wanted: Any) -> Dict[str, Any]:
    """The bundle a `build` value names among the workbench's choices: the id
    the page lists, `newest` (the git build made last), or a commit prefix of
    at least 7 hex digits. Nothing is built here: a commit without a bundle
    is built first with `bench build --ref`."""
    if not isinstance(wanted, str) or not wanted.strip():
        raise ValueError("build 必须是工作台列出的 metacodes 版本 id、commit 前缀（至少 7 位）或 newest")
    wanted = wanted.strip()
    exact = next((c for c in choices if c["id"] == wanted), None)
    if exact:
        return exact
    if wanted == NEWEST:
        built = []
        for choice in choices:
            if choice.get("downloaded") and builds.is_git_unit(choice["path"]):
                info = builds.build_info(Path(choice["path"]), executable=choice.get("executable")) or {}
                built.append((str(info.get("built_at") or ""), str(info.get("committed_at") or ""), choice["id"], choice))
        if not built:
            raise ValueError("还没有用 bench build --ref 编译的 metacodes 版本")
        return max(built, key=lambda entry: entry[:3])[3]
    prefix = wanted.lower()
    if COMMIT_PREFIX.fullmatch(prefix):
        matched = [c for c in choices if c.get("downloaded")
                   and str(c.get("commit") or "").lower().startswith(prefix)]
        if not matched:
            # A stored commit may be shorter than what was asked for.
            matched = [c for c in choices if c.get("downloaded") and len(str(c.get("commit") or "")) >= 7
                       and prefix.startswith(str(c["commit"]).lower())]
        if len(matched) == 1:
            return matched[0]
        if matched:
            raise ValueError(f"commit {wanted} 对应多个 metacodes 版本，请用其中一个的 id：" +
                             "、".join(c["id"] for c in matched))
        raise ValueError(f"没有 commit {wanted} 的 metacodes 版本，请先运行 bench build --ref {wanted}")
    raise ValueError(f"没有 metacodes 版本 {wanted}；build 接受工作台列出的版本 id、commit 前缀（至少 7 位）或 newest")


# -------------------------------------------------------------------- guard


def build_side(run: Dict[str, Any]) -> Dict[str, Any]:
    """Which build and features a job ran, as its launch record names them."""
    metacodes = run.get("metacodes") if isinstance(run.get("metacodes"), dict) else {}
    return {"job": run.get("name"), "status": run.get("status"), "suite": run.get("suite"),
            "model": run.get("model"), "executor": run.get("executor"), "attempts": run.get("attempts"),
            "profile": run.get("profile"),
            "metacodes": {key: metacodes.get(key) for key in ("label", "commit", "digest", "executable")},
            "features": list(run.get("features") or [])}


def same_build(left: Dict[str, Any], right: Dict[str, Any]) -> Optional[bool]:
    """Whether two sides ran the same bundle; None when either side's
    record has no content digest to tell."""
    a, b = left["metacodes"], right["metacodes"]
    if not a.get("digest") or not b.get("digest"):
        return None
    return a["digest"] == b["digest"] and (a.get("executable") or "") == (b.get("executable") or "")


def same_features(left: Dict[str, Any], right: Dict[str, Any]) -> bool:
    return set(left["features"]) == set(right["features"])


def identical_problem(baseline: Dict[str, Any], digest: str, executable: str, features: List[str],
                      label: Optional[str] = None) -> Optional[str]:
    """Why a change rerun would measure nothing: the bundle it resolved to
    and its features are the ones the baseline ran."""
    planned = {"metacodes": {"digest": digest, "executable": executable}, "features": features}
    if same_build(baseline, planned) and same_features(baseline, planned):
        shown = "、".join(features) or "无"
        return (f"选中的 metacodes 版本（{label or digest}，digest {digest}）和高级功能（{shown}）与基线作业 "
                f"{baseline['job']} 完全相同，这次重跑测不出任何改动，没有排队。请用 build 选包含改动的版本"
                "（先 bench build --ref <commit>），或换一组高级功能；只想补跑无效的题，请用 Profile 页原来的重跑。")
    return None


# --------------------------------------------------------------- comparison


def _total(counts: List[Optional[Dict[str, int]]]) -> Dict[str, int]:
    return {key: sum(entry[key] for entry in counts if entry) for key in COUNT_KEYS}


def comparison(baseline_run: Dict[str, Any], baseline_view: Optional[Dict[str, Any]],
               rerun_run: Dict[str, Any], rerun_view: Optional[Dict[str, Any]], linked: bool) -> Dict[str, Any]:
    """Baseline and rerun side by side, per task of the rerun. Attempts are
    counted, never turned into rates or verdicts."""
    before, after = build_side(baseline_run), build_side(rerun_run)
    old, new = task_counts(baseline_view), task_counts(rerun_view)
    names = list(rerun_run.get("tasks") or [])
    names += sorted(task for task in new if task not in names)
    tasks = [{"task": task, "baseline": old.get(task), "rerun": new.get(task)} for task in names]
    both = [entry for entry in tasks if entry["baseline"] and entry["rerun"]]
    build_same = same_build(before, after)
    features_same = same_features(before, after)
    notes = []
    if build_same and features_same:
        notes.append("两边是同一个 metacodes 版本和同一组高级功能：这次对比测不出任何改动，差异只来自运行间的波动。")
    elif build_same is None:
        notes.append("有一边的作业记录没有发行包 digest，无法确认两边的 metacodes 版本是否不同。")
    for key, label in (("model", "模型"), ("executor", "执行机器")):
        if before[key] != after[key]:
            notes.append(f"两边的{label}不同（{before[key]} / {after[key]}），差异不只来自 metacodes 的改动。")
    missing = [entry["task"] for entry in tasks if not entry["baseline"]]
    if missing:
        notes.append(f"{len(missing)} 道题在基线作业里没有结果，无从对比。")
    if any(view and view.get("running") for view in (baseline_view, rerun_view)) \
            or any(entry and entry["running"] for task in tasks for entry in (task["baseline"], task["rerun"])):
        notes.append("有尝试还在运行，数字会变。")
    notes.append("每题只有几次尝试，表里只给次数（通过/有效尝试）；单题的变化可能只是波动，不能据此下结论。")
    return {"job": after["job"], BASELINE_FIELD: before["job"], "linked": linked,
            "baseline": before, "rerun": after,
            "same_build": build_same, "same_features": features_same,
            "features_added": [f for f in after["features"] if f not in before["features"]],
            "features_removed": [f for f in before["features"] if f not in after["features"]],
            "tasks": tasks,
            "totals": {"tasks": len(tasks), "tasks_compared": len(both),
                       "baseline": _total([entry["baseline"] for entry in both]),
                       "rerun": _total([entry["rerun"] for entry in both])},
            "notes": notes}
