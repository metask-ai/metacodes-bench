"""The exploration route. `fa discover` has AutoFA's explorer session write
detectors from a job's passing and failing trials, scores them on every trial
and has its independent judge review what they flag. `fa detect` reruns the
detectors of a finished discover analysis on another job without calling a model."""
from __future__ import annotations

import json
import math
import os
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple
from unittest import mock

import yaml

from bench.harbor.bench import data
from bench.harbor.bench.runner import atomic_json
from bench.harbor.fa import classify, runner

RATINGS = ("OUTSTANDING", "GOOD", "OK", "WEAK")


def run_config(job_dir: Path, rounds: int, harness: str) -> Dict[str, Any]:
    return {
        "version": 2,
        "source": {"local_folder": str(job_dir)},
        "config": {"harness": harness, "analysis_focus": "both", "optimization": "recall",
                   "min_failure_modes": 0, "max_rounds": rounds, "top_x": 5, "default_eval_limit": 5000},
        "execution": {"publish": False, "require_llm_detectors": False},
    }


def explore(job_dir: Path, rounds: int, workers: int, harness: str):
    """Run AutoFA discovery over an exported job and return its AutoFA run."""
    from autofa.cli import run_autofa
    from autofa.run_spec import load_autofa_config

    config = job_dir.parent / "discover.yaml"
    config.write_text(yaml.safe_dump(run_config(job_dir, rounds, harness)), encoding="utf-8")
    with mock.patch.dict(os.environ, runner.subscription_env(), clear=True):
        settings = runner.subscription_settings(harness)
        # AutoFA's default demands a detector LLM endpoint at startup, and the run
        # config can only raise that demand; the subscription route has none.
        settings.require_llm_detectors = False
        settings.judge_workers = workers
        return run_autofa(load_autofa_config(config, settings))


def rerun(job_dir: Path, library: Path):
    """Score a saved detector library on an exported job; no agent session starts."""
    from autofa.config import RunConfig, ensure_default_config, load_config
    from autofa.mcp import tools_eval
    from autofa.mcp.runtime import load_runtime_from_run
    from autofa.run_config import AutoFAConfig, AutoFAExecution, SourceSpec
    from autofa.run_spec import materialize_autofa_config

    ensure_default_config(require_harness=False)
    settings = load_config()
    prepared = materialize_autofa_config(AutoFAConfig(
        settings=settings, source=SourceSpec(local_folder=job_dir), execution=AutoFAExecution(mode="session")))
    run = RunConfig.create(
        prepared.parquet_paths, prepared.model_id, prepared.benchmarks, settings, seed_library_path=str(library),
        source_paths=prepared.source_paths, source_kind=prepared.source_kind,
        source_harness=prepared.source_harness, reference_data=prepared.reference_data)
    runtime = load_runtime_from_run(run, settings)
    ratings = {function.name: rating(function.scores) for function in runtime.library.functions}
    result = tools_eval.evaluate_functions(mode="full")
    if not result["ok"]:
        raise ValueError(f"检测器没有跑完（AutoFA 运行目录 {run.run_dir()}）：{result['error']}")
    return runtime, ratings


def scan(runtime, tasks: Dict[str, str], rollouts: Dict[str, str],
         ) -> Tuple[Dict[str, List[Dict[str, str]]], Dict[str, str], List[str]]:
    """Run each detector of the runtime's library on each of its trials. Return the
    trials each detector flags, the trial behind every AutoFA item id, and the
    AutoFA rollout ids that name no exported trial.

    AutoFA names a rollout after its task when the job ran that task once and
    after its trial otherwise; `rollouts` maps both forms to the trial."""
    from autofa.core.sandbox import NullLLM
    from autofa.data.outcomes import discovery_is_correct
    from autofa.mcp import tools_eval
    from autofa.metrics.association import matches_selected_bucket, selected_bucket

    functions = runtime.library.functions
    flagging = {function.name: selected_bucket(function.scores) for function in functions}
    hits: Dict[str, List[Dict[str, str]]] = {function.name: [] for function in functions}
    trials: Dict[str, str] = {}
    unmatched: List[str] = []
    pairs = ((function, item) for batch in runtime.dataset.iter_batches() for item in batch for function in functions)
    for function, item, label, _error in tools_eval._iter_scored_items(pairs, workers=1, llm=NullLLM()):
        rollout = str(item["problem_id"])
        trial = rollouts.get(rollout)
        if trial not in tasks:
            if rollout not in unmatched:
                unmatched.append(rollout)
            continue
        trials[item["_item_id"]] = trial
        if matches_selected_bucket(label, flagging[function.name]):
            hits[function.name].append({"trial": trial, "task": tasks[trial],
                                        "outcome": "pass" if discovery_is_correct(item) else "fail"})
    return hits, trials, unmatched


def trial_tasks(job_dir: Path) -> Dict[str, str]:
    return {path.name: data.trial_row(path)["task"] for path in data.trial_dirs(job_dir)}


def number(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return value


def rating(scores: Dict[str, Any]) -> Optional[str]:
    code = (scores.get("verdict") or {}).get("code")
    return code if code in RATINGS else None


def judge_reviews(run_dir: Path, library: Dict[str, Any], trials: Dict[str, str]) -> Dict[str, Dict[str, Any]]:
    """The judge's review of each detector, kept only when it reviewed the claim
    the library now holds: a detector revised after its review has none."""
    reviews = {}
    for function in library["functions"]:
        path = run_dir / "behavior_judge" / f"{function['name']}.verdict.json"
        claim = function["scores"].get("claim_hash")
        if not claim or not path.is_file():
            continue
        review = json.loads(path.read_text(encoding="utf-8"))
        if review.get("claim_hash") != claim:
            continue
        reviews[function["name"]] = {
            "adherence": number(review["behavior_purity"]), "n_judged": review["n_judged"], "n_yes": review["n_yes"],
            "verdicts": [{"trial": trials.get(verdict["item_id"]),
                          "verdict": verdict["verdict"] if verdict["verdict"] in ("yes", "no") else "uncertain",
                          "rationale": verdict["rationale"]} for verdict in review["verdicts"]],
        }
    return reviews


def detector_entries(library: Dict[str, Any], hits: Dict[str, List[Dict[str, str]]],
                     reviews: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    entries = []
    for function in library["functions"]:
        name, scores = function["name"], function["scores"]
        entries.append({
            "name": name, "description": function["description"], "mechanism": function["mechanism"],
            "source": function["source"], "rating": rating(scores),
            "precision": number(scores.get("precision")), "recall": number(scores.get("recall")),
            "ppv_at_pi0": number(scores.get("ppv_at_pi0")),
            "n_items": int(number(scores.get("n_items")) or 0), "n_flagged": int(number(scores.get("n_flagged")) or 0),
            "n_fail_caught": int(number(scores.get("n_fail_caught")) or 0),
            "judge": reviews.get(name), "hits": hits[name],
        })
    return entries


def source_analysis(fa_dir: Path, analysis_id: Optional[str]) -> Dict[str, Any]:
    """The finished discover analysis whose detectors to rerun: the named one, else the latest."""
    if analysis_id:
        path = fa_dir / analysis_id / "analysis.json"
        if Path(analysis_id).name != analysis_id or not path.is_file():
            raise ValueError(f"没有这个分析：{analysis_id}")
        analysis = json.loads(path.read_text(encoding="utf-8"))
        if analysis["mode"] != "discover" or analysis["status"] != "done":
            raise ValueError(f"{analysis_id} 不是已完成的 discover 分析（模式 {analysis['mode']}，状态 {analysis['status']}）")
        return analysis
    finished = [analysis for analysis in (json.loads(path.read_text(encoding="utf-8"))
                                          for path in fa_dir.glob("discover-*/analysis.json"))
                if analysis["status"] == "done"]
    if not finished:
        raise ValueError("还没有已完成的 discover 分析：先运行 fa discover，或用 --from 指定")
    return max(finished, key=lambda analysis: analysis["finished_at"])


@contextmanager
def recorded(directory: Path) -> Iterator[Dict[str, Any]]:
    """Close the analysis record with how the analysis ended, whatever ended it."""
    changes: Dict[str, Any] = {"status": "failed"}
    try:
        yield changes
        changes["status"] = "done"
    except BaseException as exc:
        changes["error"] = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        path = directory / "analysis.json"
        analysis = json.loads(path.read_text(encoding="utf-8"))
        atomic_json(path, {**analysis, **changes, "finished_at": runner.utc_now().isoformat()})


def scan_job(runtime, job_dir: Path, record: Dict[str, Any]):
    """Scan an exported job. A rollout AutoFA names that is not one of the job's
    trials is left out of the hits and listed on the analysis record."""
    hits, trials, unmatched = scan(runtime, trial_tasks(job_dir), classify.rollout_trials(job_dir))
    if unmatched:
        record["unmatched_rollouts"] = unmatched
        print(f"警告：AutoFA 的 {len(unmatched)} 条记录对不上导出的 trial，已从命中列表中略去：{'、'.join(unmatched)}",
              file=sys.stderr)
    return hits, trials


def summarize(directory: Path, entries: List[Dict[str, Any]]) -> None:
    if not entries:
        print("没有产出检测器")
    for entry in entries:
        judge = entry["judge"]
        print(f"{entry['name']}：评级 {entry['rating'] or '无'}，命中 {entry['n_flagged']}/{entry['n_items']}"
              f"（其中失败 {entry['n_fail_caught']}）"
              + (f"，裁判确认 {judge['n_yes']}/{judge['n_judged']}" if judge else ""))
    print(f"结果目录：{directory}")


def discover(args, root: Path, store, jobs_dir: Path) -> int:
    with tempfile.TemporaryDirectory(prefix="bench-fa-") as temp:
        exported = runner.export_trials(args.job, args.group, args.task, args.limit,
                                        store=store, jobs_dir=jobs_dir, out=Path(temp))
        run_discovery(root, args.job, exported, args.group, args.rounds, args.workers, args.harness)
    return 0


def run_discovery(root, job, exported, group, rounds, workers, harness):
    from autofa.mcp.runtime import load_runtime_from_run

    print(f"已导出 {len(exported['trials'])} 个 trial（{len(exported['tasks'])} 道任务），用 {runner.HARNESSES[harness]} 探索（最多 {rounds} 轮）")
    directory = runner.results_dir(root, "discover", job, group=group,
                                   tasks=exported["tasks"], trials=exported["trials"], harness=harness)
    with recorded(directory) as record:
        run = explore(exported["dir"], rounds, workers, harness)
        run_dir = run.run_dir()
        record["autofa_run_dir"] = str(run_dir)
        hits, trials = scan_job(load_runtime_from_run(run), exported["dir"], record)
        library = json.loads((run_dir / "library.json").read_text(encoding="utf-8"))
        entries = detector_entries(library, hits, judge_reviews(run_dir, library, trials))
        atomic_json(directory / "detectors.json", entries)
    summarize(directory, entries)
    return directory


def detect(args, root: Path, store, jobs_dir: Path) -> int:
    source = source_analysis(root / "fa", args.source)
    library = Path(source["autofa_run_dir"]) / "library.json"
    if not library.is_file():
        raise ValueError(f"{source['id']} 的检测器库已不存在：{library}")
    with tempfile.TemporaryDirectory(prefix="bench-fa-") as temp:
        exported = runner.export_trials(args.job, args.group, args.task, args.limit,
                                        store=store, jobs_dir=jobs_dir, out=Path(temp))
        run_detection(root, args.job, exported, args.group, source, library)
    return 0


def run_detection(root, job, exported, group, source, library):
    print(f"已导出 {len(exported['trials'])} 个 trial（{len(exported['tasks'])} 道任务），运行 {source['id']} 的检测器")
    directory = runner.results_dir(root, "detect", job, group=group,
                                   tasks=exported["tasks"], trials=exported["trials"])
    with recorded(directory) as record:
        runtime, ratings = rerun(exported["dir"], library)
        record["autofa_run_dir"] = str(runtime.run.run_dir())
        hits, _trials = scan_job(runtime, exported["dir"], record)
        entries = detector_entries(runtime.library.to_dict(), hits, {})
        for entry in entries:
            entry["rating"] = ratings[entry["name"]]
        atomic_json(directory / "detectors.json", entries)
    summarize(directory, entries)
    return directory
