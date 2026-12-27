from __future__ import annotations

import sys
import tempfile
import traceback
from collections import defaultdict
from pathlib import Path

from bench.harbor.bench import data
from bench.harbor.bench.fa_board import classified, read
from bench.harbor.bench.runner import acquire_worker_lock, atomic_json, release_worker_lock, settings
from bench.harbor.fa import classify, discover, peers, runner
from bench.harbor.store import config as store_config
from bench.harbor.store import export
from bench.harbor.store.backend import Store


def materialize(store, out, job, rows):
    trials = [r["trial"] for r in rows]
    tasks = sorted({r["task"] for r in rows})
    (report,) = export.export_jobs(store, out, [job], [], trials, False)
    directory = out / job
    folders = data.trial_dirs(directory)
    if report["trials"] != len(trials) or sorted(p.name for p in folders) != sorted(trials):
        raise ValueError(f"{job} 的 Trace 已改变，请重新选择")
    for folder in folders:
        if folder.parent != directory:
            folder.rename(directory / folder.name)
    if not all((directory / t / "result.json").is_file() for t in trials):
        raise ValueError(f"{job} 的 Trace 已改变，请重新选择")
    return {"dir": directory, "tasks": tasks, "trials": trials}


def export_peers(store, directory, rows):
    traces = defaultdict(dict)
    for row in rows:
        for peer in row["peers"]:
            traces[peer["job"]][peer["trial"]] = {**peer, "task": row["task"]}
    for job, chosen in traces.items():
        materialize(store, directory / "peers", job, list(chosen.values()))
    peers.save(directory, rows)


def classify_job(store, root, job, rows, harness, started):
    directory = runner.results_dir(root, "classify", job)
    started(directory.name)
    try:
        exported = materialize(store, directory / "input", job, rows)
        export_peers(store, directory, rows)
        classify.update(directory, tasks=exported["tasks"], trials=exported["trials"],
                        peer_status={row["task"]: row["peer"] for row in rows if "peer" in row})
        if classify.run_prepared(directory, job, 2, harness) != 0:
            return False
        with (directory / "classifications.jsonl").open(encoding="utf-8") as result:
            if sum(1 for line in result if line.strip()) != len(rows):
                classify.finish(directory, "部分 Trace 未返回归因，可在矩阵重试")
                return False
        return True
    except Exception:
        classify.finish(directory, "归因失败，请检查批次日志")
        raise


def execute(store, root, plan, progress, started):
    failures = []
    jobs = plan["jobs"]
    harness = plan["harness"]
    pending = {job: classified(plan, rows) for job, rows in jobs.items()}
    pending = {job: rows for job, rows in pending.items() if rows}
    for i, (job, rows) in enumerate(pending.items(), 1):
        progress(f"{runner.HARNESSES[harness]} 归因 · 作业 {i}/{len(pending)}")
        try:
            if not classify_job(store, root, job, rows, harness, started):
                failures.append(job)
        except Exception:
            traceback.print_exc()
            failures.append(job)
    if plan["discover"]:

        def priority(job):
            passing = sum(r["code"] == "pass" for r in jobs[job])
            failed = len(jobs[job]) - passing
            return min(passing, failed), failed, len(jobs[job])

        source = None
        for i, job in enumerate(sorted(jobs, key=priority, reverse=True), 1):
            progress(f"探索与扫描 · 作业 {i}/{len(jobs)}")
            with tempfile.TemporaryDirectory(prefix="bench-fa-") as temp:
                exported = materialize(store, Path(temp), job, jobs[job])
                if source is None:
                    directory = discover.run_discovery(root, job, exported, None, 1, 2, harness)
                    source = read(directory / "analysis.json")
                    if not read(directory / "detectors.json"):
                        raise ValueError("未生成检测器")
                else:
                    library = Path(source["autofa_run_dir"]) / "library.json"
                    discover.run_detection(root, job, exported, None, source, library)
    return failures


def main(config, batch):
    root = config.parent
    path = root / "fa" / "batch.json"
    lock = acquire_worker_lock(path.parent, "batch")
    try:
        state = read(path)
        if state.get("id") != batch or not state.get("running"):
            return

        def progress(stage):
            state["stage"] = stage
            atomic_json(path, state)

        def started(analysis):
            state["analyses"].append(analysis)
            atomic_json(path, state)

        plan = read(path.parent / "batches" / batch / "plan.json")
        runner.use_autofa_home(root)
        store = Store(store_config.for_workbench(settings(config), config))
        try:
            failures = execute(store, root, plan, progress, started)
        finally:
            store.close()
        if plan.get("recheck"):
            from bench.harbor.fa import recheck

            recheck.refresh_after_batch(config, plan["recheck"])
        if failures:
            state["error"] = f"{len(failures)} 个作业归因未完成，请检查批次日志后重试"
        state.update(running=False, stage="分析结束")
        atomic_json(path, state)
    except BaseException:
        state.update(running=False, error="分析中断，请检查分析引擎的登录、依赖和批次日志")
        atomic_json(path, state)
        raise
    finally:
        release_worker_lock(lock)


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2])
