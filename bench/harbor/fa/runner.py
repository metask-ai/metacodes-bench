"""Shared plumbing for the `metacodes-bench fa` analyses: the subscription
harness and its environment, the result directory and the trials to analyse."""
from __future__ import annotations

import datetime as dt
import os
from contextlib import closing
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from bench.harbor.bench.data import VALID
from bench.harbor.bench.fa_board import HARNESSES
from bench.harbor.bench.runner import atomic_json
from bench.harbor.bench.workbench import open_local
from bench.harbor.store import export
from bench.harbor.store.backend import Store

SCHEMA = "bench-fa-v1"
MODES = ("discover", "detect", "classify")
GROUPS = ("flaky", "others_pass", "none_pass", "no_run")
API_KEY_VARIABLES = ("ANTHROPIC_API_KEY", "CLAUDE_CODE_API_KEY", "CLAUDE_API_KEY", "OPENAI_API_KEY", "CODEX_API_KEY")


def subscription_env(base: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    source = os.environ if base is None else base
    return {name: value for name, value in source.items() if name not in API_KEY_VARIABLES}


def subscription_settings(harness: str):
    """AutoFA settings that run `harness` on its signed-in subscription. AutoFA rereads
    its config file during a run, so the Codex login route is saved there."""
    import tomlkit
    from autofa.config import ensure_default_config, load_config

    if harness not in HARNESSES:
        raise ValueError(f"未知的分析引擎：{harness}（可选 {'、'.join(HARNESSES)}）")
    path = ensure_default_config(require_harness=False)
    document = tomlkit.parse(path.read_text(encoding="utf-8"))
    if document.get("codex_auth") != "login":
        document["codex_auth"] = "login"
        path.write_text(tomlkit.dumps(document), encoding="utf-8")
    settings = load_config()
    settings.harness = harness
    settings.behavior_judge_harness = harness
    return settings


def use_autofa_home(state_dir: Path) -> Path:
    home = Path(os.environ.setdefault("AUTOFA_HOME", str(Path(state_dir) / "fa" / "autofa")))
    home.mkdir(parents=True, exist_ok=True)
    return home


def utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def results_dir(state_dir: Path, mode: str, job: str, *, group: Optional[str] = None,
                tasks: Sequence[str] = (), trials: Sequence[str] = (), harness: Optional[str] = None) -> Path:
    if mode not in MODES:
        raise ValueError(f"未知的分析模式：{mode}")
    started = utc_now()
    analysis_id = f"{mode}-{job}-{started.strftime('%Y%m%d-%H%M%S')}"
    directory = Path(state_dir) / "fa" / analysis_id
    directory.mkdir(parents=True, exist_ok=False)
    atomic_json(directory / "analysis.json", {
        "schema": SCHEMA, "id": analysis_id, "mode": mode, "job": job, "group": group,
        "tasks": list(tasks), "trials": list(trials), "harness": harness, "status": "running",
        "started_at": started.isoformat(), "finished_at": None, "error": None, "autofa_run_dir": None,
    })
    return directory


def autofa_skip_reason(cell: Dict[str, Any]) -> Optional[str]:
    reward = cell.get("reward")
    if cell.get("exception") and cell.get("status") not in VALID:
        return f"Harbor 记录了异常 {cell['exception']}"
    if isinstance(reward, bool) or not isinstance(reward, (int, float)):
        return "没有得分"
    if reward > 0:
        return f"得分 {reward:g}"
    return None


def select_trials(job_view: Dict[str, Any], group: Optional[str], tasks: Sequence[str],
                  limit: Optional[int], autofa_failures: bool = False) -> Dict[str, Any]:
    wanted = set(tasks)
    chosen_tasks: List[str] = []
    chosen_trials: List[str] = []
    skipped: List[Dict[str, str]] = []
    for entry in job_view["groups"]:
        if group and entry["kind"] != group:
            continue
        for task in entry["tasks"]:
            if wanted and task["task"] not in wanted:
                continue
            trials = []
            for cell in task["cells"][0]:
                if not cell.get("trial") or (autofa_failures and cell.get("status") in ("pass", "running")):
                    continue
                reason = autofa_skip_reason(cell) if autofa_failures else None
                if reason:
                    skipped.append({"trial": cell["trial"], "reason": reason})
                else:
                    trials.append(cell["trial"])
            if limit is not None:
                trials = trials[:max(0, limit - len(chosen_trials))]
            if trials:
                chosen_tasks.append(task["task"])
                chosen_trials.extend(trials)
    return {"tasks": chosen_tasks, "trials": chosen_trials, "skipped": skipped}


def export_trials(job: str, group: Optional[str], tasks: Sequence[str], limit: Optional[int], *,
                  store, jobs_dir: Path, out: Path, autofa_failures: bool = False) -> Dict[str, Any]:
    if group is not None and group not in GROUPS:
        raise ValueError(f"未知的分组：{group}（可选 {'、'.join(GROUPS)}）")
    workbench = open_local(store, jobs_dir)
    try:
        view = workbench.triage([job], job)
    finally:
        workbench.close()
    if view is None:
        raise ValueError(f"没有这个作业：{job}")
    selection = select_trials(view, group, tasks, limit, autofa_failures)
    if not selection["trials"]:
        raise ValueError(f"{job} 中没有符合条件的 trial")
    with closing(Store(store)) as opened:
        export.export_jobs(opened, Path(out), [job], [], selection["trials"], False)
    return {"dir": Path(out) / job, **selection}
