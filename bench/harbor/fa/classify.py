"""`metacodes-bench fa classify`: one read-only agent review per failed trial,
picking the earliest unrecovered root cause from AutoFA's 53-code taxonomy."""
from __future__ import annotations

import json
import subprocess
import sys
import time
from collections import Counter
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Optional, Tuple

import yaml

from bench.harbor.bench.runner import atomic_json
from bench.harbor.fa import peers, run_record, runner

NO_FAILURE = "no_supported_failure"
RESULT_POLL_S = 2.0


def autofa_config(job_dir: Path, work: Path, n_trials: int, workers: int, harness: str) -> Dict[str, Any]:
    return {
        "version": 2,
        "workflow": "classification",
        "source": {"local_folder": str(job_dir)},
        "selection": {"per_run": max(1, n_trials), "sample": "first", "seed": 0, "cache": str(work / "evidence")},
        "taxonomy": {"runs": [{
            "first_pass": "agentic",
            "second_pass": "off",
            "judges": [{"name": f"{harness}-agentic-v1", "harness": harness, "workers": workers,
                        "output": str(work / "classifications.jsonl")}],
            "report": {"output": str(work / "report.html")},
        }]},
    }


@lru_cache(maxsize=None)
def rollout_steps(evidence: Path) -> Tuple[str, Dict[int, int]]:
    row = json.loads(evidence.read_text(encoding="utf-8"))
    trace = ((row.get("artifact_source") or {}).get("trace") or {}).get("steps") or []
    mapping = {}
    for step in trace:
        meta = step.get("metadata") or {}
        atif_step = str(meta.get("source_event_id") or "").split(".")[0]
        if isinstance(meta.get("event_idx"), int) and atif_step.isdigit():
            mapping[meta["event_idx"]] = int(atif_step)
    return str(row.get("task_id")), mapping


def event_steps(cache: Path) -> Dict[str, Dict[int, int]]:
    return dict(rollout_steps(path) for path in sorted(cache.glob("*/*.json")))


def event_index(ref: Any) -> Optional[int]:
    if isinstance(ref, dict):
        ref = ref.get("event_idx")
    return ref if isinstance(ref, int) else None


def harbor_task_name(trial_dir: Path) -> Optional[str]:
    result = trial_dir / "result.json"
    return json.loads(result.read_text(encoding="utf-8")).get("task_name") if result.is_file() else None


def task_of(trial_dir: Path, trial: str) -> str:
    name = harbor_task_name(trial_dir) or trial.rsplit("__", 1)[0]
    return name.split("/", 1)[1] if "/" in name else name


def rollout_trials(job_dir: Path) -> Dict[str, str]:
    names = {path.parent.name: harbor_task_name(path.parent) for path in sorted(job_dir.glob("*/result.json"))}
    runs = Counter(names.values())
    trials = {trial: trial for trial in names}
    trials.update({name: trial for trial, name in names.items() if name and runs[name] == 1})
    return trials


def classification(record: Dict[str, Any], trial: str, task: str, steps: Dict[int, int]) -> Dict[str, Any]:
    def step(ref: Any) -> Optional[int]:
        index = event_index(ref)
        return None if index is None else steps.get(index)

    diagnosis = record.get("diagnosis") or {}
    first = record.get("first_pass") or {}
    chain = diagnosis.get("causal_chain") or []
    artifacts = {ref["artifact_idx"]: ref.get("name") for ref in (item.get("artifact_ref") for item in chain)
                 if isinstance(ref, dict) and ref.get("artifact_idx") is not None}
    code = record.get("selected_code")
    abstained = code in (None, NO_FAILURE)
    counterfactual = (diagnosis.get("counterfactual_edit") or {}).get("minimal_edit")
    citations = []
    for cited in (first.get("receipts") or {}).get("citations") or []:
        artifact = cited.get("artifact_idx")
        citations.append({
            "step": step(cited.get("source_event") or cited.get("event_idx")),
            "artifact": None if artifact is None else artifacts.get(artifact) or cited.get("locator") or f"#{artifact}",
            "quote": cited.get("quote") or "",
        })
    return {
        "trial": trial,
        "task": task,
        "code": None if abstained else code,
        "abstained": abstained,
        "abstention_reason": (record.get("abstention_reason") or first.get("abstention_reason")) if abstained else None,
        "causal_chain": [item.get("claim") or "" for item in chain],
        "critical_step": step((diagnosis.get("critical_event") or {}).get("event_ref")),
        "counterfactual": counterfactual or None,
        "rationale": first.get("rationale") or "",
        "citations": citations,
        "peers": ((first.get("receipts") or {}).get("session") or {}).get("peer_traces") or [],
    }


def convert(records: Iterable[Dict[str, Any]], trial_of: Dict[str, str], tasks: Dict[str, str],
            steps: Dict[str, Dict[int, int]]) -> List[Dict[str, Any]]:
    latest: Dict[str, Dict[str, Any]] = {}
    for record in records:
        rollout = str((record.get("source") or {}).get("task_id"))
        trial = trial_of.get(rollout)
        if record.get("status") == "ok" and trial in tasks:
            latest[trial] = classification(record, trial, tasks[trial], steps.get(rollout, {}))
    return list(latest.values())


def write_classifications(directory: Path, job_dir: Path, trials: List[str]) -> int:
    from autofa.taxonomy.record import read_classifications
    work = directory / "autofa"
    records = read_classifications(work / "classifications.jsonl", tolerate_truncated_final=True)
    tasks = {trial: task_of(job_dir / trial, trial) for trial in trials}
    rows = convert(records, rollout_trials(job_dir), tasks, event_steps(work / "evidence"))
    output = directory / "classifications.jsonl"
    temporary = output.with_suffix(".jsonl.tmp")
    temporary.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")
    temporary.replace(output)
    return len(rows)


def run_autofa(config: Path, harness: str) -> int:
    directory = config.parents[1]
    job = json.loads((directory / "analysis.json").read_text(encoding="utf-8"))["job"]
    from autofa.run_spec import load_autofa_config
    from autofa.taxonomy.cli import run_taxonomy_workflow
    with peers.reviewing_with_peers(directory, rollout_trials(directory / "input" / job)):
        return run_taxonomy_workflow(load_autofa_config(config, runner.subscription_settings(harness)))


def prepare(args, root: Path, store, jobs_dir: Path) -> Path:
    if args.resume:
        directory = root / "fa" / args.resume
        analysis = json.loads((directory / "analysis.json").read_text(encoding="utf-8"))
        if analysis.get("mode") != "classify" or analysis.get("job") != args.job:
            raise ValueError(f"{args.resume} 不是作业 {args.job} 的归因结果")
        return directory
    directory = runner.results_dir(root, "classify", args.job, group=args.group, tasks=args.task)
    try:
        exported = runner.export_trials(args.job, args.group, args.task, args.limit, store=store,
                                        jobs_dir=jobs_dir, out=directory / "input", autofa_failures=True)
    except (OSError, ValueError) as exc:
        finish(directory, error=str(exc))
        raise
    update(directory, tasks=exported["tasks"], trials=exported["trials"], skipped=exported["skipped"])
    if exported["skipped"]:
        listed = "、".join(f"{entry['trial']}（{entry['reason']}）" for entry in exported["skipped"])
        print(f"跳过 {len(exported['skipped'])} 个失败 trial：AutoFA 只归因得分 ≤ 0 且不是因基础设施异常失效的 trial。{listed}")
    return directory


def update(directory: Path, **fields: Any) -> Dict[str, Any]:
    path = directory / "analysis.json"
    analysis = {**json.loads(path.read_text(encoding="utf-8")), **fields}
    atomic_json(path, analysis)
    return analysis


def finish(directory: Path, error: Optional[str] = None) -> None:
    update(directory, status="failed" if error else "done", error=error,
           finished_at=runner.utc_now().isoformat())


def run(args, root: Path, store, jobs_dir: Path) -> int:
    directory = prepare(args, root, store, jobs_dir)
    return run_prepared(directory, args.job, args.workers, args.harness)


def growth(process: subprocess.Popen, output: Path) -> Iterator[int]:
    written = 0
    while process.poll() is None:
        size = output.stat().st_size if output.exists() else 0
        if size != written:
            written = size
            yield size
        time.sleep(RESULT_POLL_S)


def classify_live(command: List[str], directory: Path, job_dir: Path, trials: List[str]) -> int:
    with subprocess.Popen(command, env=runner.subscription_env()) as process:
        try:
            for _ in growth(process, directory / "autofa" / "classifications.jsonl"):
                write_classifications(directory, job_dir, trials)
        except BaseException:
            process.kill()
            raise
    return process.returncode


def run_prepared(directory: Path, job: str, workers: int, harness: str) -> int:
    analysis = update(directory, status="running", error=None, finished_at=None, harness=harness,
                      autofa_run_dir=str(directory / "autofa"))
    job_dir = directory / "input" / job
    run_record.save(directory, job_dir, analysis["trials"])
    run_record.admit_scored(job_dir, analysis["trials"])
    work = directory / "autofa"
    work.mkdir(parents=True, exist_ok=True)
    config = work / "classify.yaml"
    config.write_text(yaml.safe_dump(autofa_config(job_dir, work, len(analysis["trials"]), workers, harness),
                                     allow_unicode=True, sort_keys=False), encoding="utf-8")
    print(f"用 {runner.HARNESSES[harness]} 归因 {len(analysis['trials'])} 个失败 trial；结果目录：{directory}", flush=True)
    status = classify_live([sys.executable, "-m", "bench.harbor.fa.classify", str(config), harness],
                           directory, job_dir, analysis["trials"])
    done = write_classifications(directory, job_dir, analysis["trials"])
    error = None if status == 0 else f"AutoFA 分类退出码 {status}；已完成 {done} 条，可用 --resume {directory.name} 续跑"
    finish(directory, error)
    print(f"已写入 {done}/{len(analysis['trials'])} 条归因：{directory / 'classifications.jsonl'}")
    if error:
        print(f"错误：{error}", file=sys.stderr)
    return 0 if status == 0 else 1


if __name__ == "__main__":
    sys.exit(run_autofa(Path(sys.argv[1]), sys.argv[2]))
