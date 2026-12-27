"""`metacodes-bench fa recheck`: after a change, the tasks that failed in a
baseline job are rerun. This compares, task by task, how the rerun's trials
ended and were classified with how the baseline's were, so a task that still
fails can be told apart by whether it fails for the same recorded reason.

Every status is computed from counts and classification codes alone. A rerun
is a handful of attempts per task: the comparison reports counts and never
rates, and a trial that was not classified, or that the reviewer abstained on,
is reported as such and never folded into a code.

Standard library only: the workbench imports this module to serve the board."""
from __future__ import annotations

import datetime as dt
import json
import traceback
from collections import Counter
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Optional, Sequence

from bench.harbor.bench import data, fa_board
from bench.harbor.bench.runner import atomic_json
from bench.harbor.store import ingest

SCHEMA = "bench-fa-recheck-v1"
BRIEF_CHARACTERS = 220
# How a failed trial is labelled when it has no code to compare.
UNCODED = {
    "unanalysed": "未归因",
    "abstained": "分析器弃权",
    "review": "待人工复核",
    "env": "环境问题",
    "no_trace": "无 Trace",
}
STATUSES = {
    "all_pass": "重跑全部通过",
    "some_pass": "重跑部分通过",
    "fail_same": "仍失败 · 归因代码相同",
    "fail_overlap": "仍失败 · 归因代码部分相同",
    "fail_different": "仍失败 · 归因代码不同",
    "fail_new": "重跑失败 · 基线无失败",
    "fail_no_code": "仍失败 · 无明确归因可比",
    "fail_not_analysed": "仍失败 · 有失败未归因",
    "fail_no_baseline": "重跑失败 · 基线无有效结果",
    "running": "重跑未结束",
    "no_scored_rerun": "重跑无有效结果",
    "not_rerun": "未重跑",
}
CODE_RELATIONS = {
    "same": "代码相同",
    "overlap": "代码部分相同",
    "different": "代码不同",
    "new": "基线无失败",
    "no_code": "无明确归因可比",
    "not_analysed": "有失败未归因",
    "no_baseline": "基线无有效结果",
}
NOTE = (
    "每题只有几次尝试，以下只列次数，不代表通过率或显著变化。状态只按通过次数和归因代码机械计算："
    "代码相同不等于失败原因没变，请对照两侧说明。归因由模型给出，未标“人工”的尚未经人确认。"
)


def baseline_of(record: Optional[Dict[str, Any]], explicit: Optional[str] = None) -> Optional[str]:
    """The job a rerun is compared against: the one the caller names, else the
    one its job record names."""
    return explicit or (record or {}).get("baseline_job") or None


def brief(text: Any) -> str:
    line = " ".join(str(text or "").split())
    return line if len(line) <= BRIEF_CHARACTERS else line[:BRIEF_CHARACTERS - 1] + "…"


def trial_label(row: Dict[str, Any]) -> Dict[str, Any]:
    """One finished, not passing trial as the board labels it."""
    finding = row.get("finding") or {}
    code, source = row["code"], row["source"]
    if code == "wait":
        kind = "unanalysed"
    elif code == "env":
        kind = "env"
    elif code == "review":
        kind = "no_trace" if source == "missing" else "abstained" if finding.get("abstained") else "review"
    else:
        kind = "code"
    described = kind != "unanalysed" and source in ("autofa", "claude", "manual")
    return {
        "trial": row["trial"],
        "status": row["status"],
        "kind": kind,
        "code": code if kind == "code" else None,
        "source": source,
        "analysis": row.get("analysis"),
        "finding_code": finding.get("code"),
        "rationale": str(finding.get("rationale") or "") if described else "",
        "brief": brief(finding.get("rationale") or finding.get("abstention_reason")) if described else "",
    }


def side(job: str, rows: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """One job's trials of one task. Attempts are the scored trials, as on the
    board; trials Bench could not score are listed apart and never compared."""
    scored = [r for r in rows if r["status"] in data.VALID]
    failures = [trial_label(r) for r in scored if r["status"] != "pass"]
    unscored = [trial_label(r) for r in rows if r["status"] not in data.VALID and r["status"] != "running"]
    return {
        "job": job,
        "attempts": len(scored),
        "passes": sum(r["status"] == "pass" for r in scored),
        "running": sum(r["status"] == "running" for r in rows),
        "codes": dict(sorted(Counter(f["code"] for f in failures if f["code"]).items())),
        "uncoded": dict(sorted(Counter(f["kind"] for f in failures if not f["code"]).items())),
        "failures": failures,
        "unscored": unscored,
    }


def code_relation(baseline: Dict[str, Any], rerun: Dict[str, Any]) -> Optional[str]:
    if not rerun["failures"]:
        return None
    if not baseline["attempts"]:
        return "no_baseline"
    if not baseline["failures"]:
        return "new"
    if baseline["uncoded"].get("unanalysed") or rerun["uncoded"].get("unanalysed"):
        return "not_analysed"
    before, after = set(baseline["codes"]), set(rerun["codes"])
    if not before or not after:
        return "no_code"
    if before == after:
        return "same"
    return "overlap" if before & after else "different"


def task_status(rerun: Dict[str, Any], relation: Optional[str], trials: int) -> str:
    if not trials:
        return "not_rerun"
    if rerun["running"]:
        return "running"
    if not rerun["attempts"]:
        return "no_scored_rerun"
    if rerun["passes"] == rerun["attempts"]:
        return "all_pass"
    return "some_pass" if rerun["passes"] else "fail_" + relation


def compare(baseline: str, baseline_rows: Iterable[Dict[str, Any]], rerun: str, rerun_rows: Iterable[Dict[str, Any]],
            tasks: Sequence[str]) -> Dict[str, Any]:
    """The comparison of two labelled jobs over `tasks`. Rows are trial rows
    carrying the board's `code` and `source`."""
    by_task: Dict[str, Dict[str, List[Dict[str, Any]]]] = {task: {"baseline": [], "rerun": []} for task in tasks}
    for name, rows in (("baseline", baseline_rows), ("rerun", rerun_rows)):
        for row in rows:
            if row["task"] in by_task:
                by_task[row["task"]][name].append(row)
    entries = []
    for task in sorted(by_task):
        before, after = side(baseline, by_task[task]["baseline"]), side(rerun, by_task[task]["rerun"])
        relation = code_relation(before, after)
        entries.append({"task": task, "status": task_status(after, relation, len(by_task[task]["rerun"])),
                        "code_relation": relation, "baseline": before, "rerun": after})
    order = list(STATUSES)
    entries.sort(key=lambda entry: (order.index(entry["status"]), entry["task"]))
    counted = Counter(entry["status"] for entry in entries)
    return {
        "schema": SCHEMA,
        "baseline": baseline,
        "rerun": rerun,
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "note": NOTE,
        "statuses": STATUSES,
        "code_relations": CODE_RELATIONS,
        "uncoded": UNCODED,
        "summary": {status: counted[status] for status in order if counted[status]},
        "unanalysed": {name: sum(len(pending(entry[name])) for entry in entries) for name in ("baseline", "rerun")},
        "tasks": entries,
    }


def pending(one_side: Dict[str, Any]) -> List[str]:
    """The trials of one side that still wait for a classification."""
    return [f["trial"] for f in one_side["failures"] + one_side["unscored"] if f["kind"] == "unanalysed"]


def labelled(board, job: str) -> List[Dict[str, Any]]:
    """A job's trial rows with the code the board shows for each: a person's
    decision, else a Claude Code revision, else the latest AutoFA finding."""
    from bench.harbor.bench.workbench import load_fa_taxonomy

    view = board.wb.job_view(job) if ingest.safe_name(job) else None
    if not view:
        raise ValueError(f"没有这个作业：{job}")
    rows = [{**{k: r.get(k) for k in fa_board.TRIAL_FIELDS}, "job": job, "agent": None}
            for r in view.get("rows") or []]
    fa_board.load_results(board.wb, rows)
    board.label(rows, load_fa_taxonomy())
    return rows


def build(board, rerun: Any, baseline: Any = None, tasks: Sequence[str] = ()) -> Dict[str, Any]:
    """Compare `rerun` with its baseline over the rerun's tasks, or over `tasks`."""
    if not isinstance(rerun, str) or not rerun:
        raise ValueError("需要重跑作业名")
    board.wb.library.maybe_sync()
    record = board.wb.result_records().get(rerun) or {}
    baseline = baseline_of(record, baseline if isinstance(baseline, str) else None)
    if not baseline:
        raise ValueError(f"{rerun} 没有记录基线作业，请指定基线作业")
    if baseline == rerun:
        raise ValueError("基线作业和重跑作业不能相同")
    rerun_rows, baseline_rows = labelled(board, rerun), labelled(board, baseline)
    own = [t for t in record.get("tasks") or [] if isinstance(t, str)] + [r["task"] for r in rerun_rows]
    chosen = list(dict.fromkeys(t for t in tasks if isinstance(t, str) and t)) or list(dict.fromkeys(own))
    if not chosen:
        raise ValueError(f"{rerun} 还没有题目可比较")
    result = compare(baseline, baseline_rows, rerun, rerun_rows, chosen)
    result["suite"], result["model"] = record.get("suite"), record.get("model")
    return result


def reference_peers(board, comparison: Dict[str, Any]) -> Dict[str, List[Dict[str, Any]]]:
    """The other agents' traces each task's baseline trials were reviewed
    against, so both sides of the comparison are judged against the same ones.
    A trace that is no longer stored is left out."""
    task_of = {failure["trial"]: entry["task"] for entry in comparison["tasks"]
               for failure in entry["baseline"]["failures"] + entry["baseline"]["unscored"]}
    by_task: Dict[str, List[Dict[str, Any]]] = {}
    stored: Dict[str, set] = {}
    for summary in board.wb.fa_analyses(comparison["baseline"])["analyses"]:
        saved = fa_board.read(board.root / summary["id"] / "peers.json")
        for trial, peers in saved.items() if isinstance(saved, dict) else ():
            task = task_of.get(trial)
            if task is None or task in by_task or not isinstance(peers, list) or not peers:
                continue
            kept = []
            for peer in peers:
                job = peer.get("job")
                if job not in stored:
                    view = board.wb.job_view(job) if ingest.safe_name(job) else None
                    stored[job] = {r.get("trial") for r in (view or {}).get("rows") or []}
                if peer.get("trial") in stored[job]:
                    kept.append({k: peer.get(k) for k in ("agent", "job", "trial", "status")})
            by_task[task] = kept
    return by_task


def plan_jobs(board, comparison: Dict[str, Any], fill_baseline: bool = False) -> Dict[str, List[Dict[str, Any]]]:
    """The batch plan that classifies what the comparison still lacks: the
    rerun's unclassified failures of the compared tasks, and the baseline's too
    when asked."""
    peers = reference_peers(board, comparison)
    jobs: Dict[str, List[Dict[str, Any]]] = {}
    for name in ("rerun", "baseline") if fill_baseline else ("rerun",):
        rows = [{"trial": trial, "task": entry["task"], "code": "wait", "peers": peers.get(entry["task"], [])}
                for entry in comparison["tasks"] for trial in pending(entry[name])]
        if rows:
            jobs[comparison[name]] = rows
    return jobs


def artifact_path(fa_root: Path, rerun: str, baseline: str) -> Path:
    return Path(fa_root) / "rechecks" / rerun / f"{baseline}.json"


def save(fa_root: Path, comparison: Dict[str, Any]) -> Path:
    path = artifact_path(fa_root, comparison["rerun"], comparison["baseline"])
    atomic_json(path, comparison)
    return path


def listed(board) -> List[Dict[str, Any]]:
    """The rerun and baseline pairs to offer: every saved comparison, and every
    job whose record names a baseline."""
    pairs: Dict[tuple, Dict[str, Any]] = {}
    records = board.wb.result_records()

    def pair(rerun: str, baseline: str) -> Dict[str, Any]:
        record = records.get(rerun) or {}
        return pairs.setdefault((rerun, baseline), {
            "rerun": rerun, "baseline": baseline, "created_at": record.get("created_at"),
            "job_status": record.get("status"), "generated_at": None, "summary": None})

    for name, record in records.items():
        if baseline_of(record):
            pair(name, baseline_of(record))
    root = board.root
    for path in sorted((root / "rechecks").glob("*/*.json")) if root else []:
        saved = fa_board.read(path)
        if saved.get("schema") != SCHEMA or (saved.get("rerun"), saved.get("baseline")) != (path.parent.name, path.stem):
            continue
        pair(saved["rerun"], saved["baseline"]).update(generated_at=saved.get("generated_at"),
                                                       summary=saved.get("summary"))
    return sorted(pairs.values(), key=lambda e: (e.get("created_at") or e.get("generated_at") or "", e["rerun"]),
                  reverse=True)


def codes_text(one_side: Dict[str, Any]) -> str:
    parts = [f"{code}×{n}" for code, n in one_side["codes"].items()]
    parts += [f"{UNCODED[kind]}×{n}" for kind, n in one_side["uncoded"].items()]
    return "、".join(parts) or "—"


def render(comparison: Dict[str, Any], full: bool = False) -> str:
    lines = [f"重跑复核：基线 {comparison['baseline']} → 重跑 {comparison['rerun']}，{len(comparison['tasks'])} 题",
             comparison["note"],
             "汇总：" + "；".join(f"{STATUSES[s]} {n} 题" for s, n in comparison["summary"].items())]
    for entry in comparison["tasks"]:
        before, after = entry["baseline"], entry["rerun"]
        lines.append("")
        lines.append(f"[{STATUSES[entry['status']]}] {entry['task']}")
        for name, one in (("基线", before), ("重跑", after)):
            extra = "".join(f"，{label} {one[key]}" for key, label in (("running", "运行中"),) if one[key])
            if one["unscored"]:
                extra += f"，无效 {len(one['unscored'])}"
            lines.append(f"  {name} 通过 {one['passes']}/{one['attempts']}{extra} · 失败归因：{codes_text(one)}")
            for failure in one["failures"] + one["unscored"]:
                label = failure["code"] or UNCODED[failure["kind"]]
                who = "未经人工确认" if failure["kind"] == "code" else ""
                if failure["source"] == "manual":
                    changed = failure["finding_code"] not in (None, failure["code"])
                    who = f"人工改判，模型原判 {failure['finding_code']}" if changed else "人工"
                text = failure["rationale"] if full else failure["brief"]
                state = "" if failure["status"] in data.VALID else f"（{failure['status']}，不计入比较）"
                lines.append(f"    {failure['trial']}{state} {label}{'（' + who + '）' if who else ''}"
                             + (f"：{text}" if text else ""))
    waiting = comparison["unanalysed"]
    if waiting["rerun"] or waiting["baseline"]:
        lines.append("")
        lines.append(f"尚未归因：重跑 {waiting['rerun']} 条，基线 {waiting['baseline']} 条。"
                     "加 --run 归因重跑的失败（会消耗订阅额度），加 --fill-baseline 同时补齐基线。")
    return "\n".join(lines)


@contextmanager
def local_board(root: Path, store, jobs_dir: Path) -> Iterator[Any]:
    """The board of this machine's workbench without its service."""
    from bench.harbor.bench.workbench import open_local

    workbench = open_local(store, jobs_dir)
    try:
        workbench.fa_dir = Path(root) / "fa"
        yield workbench.fa_board
    finally:
        workbench.close()


def refresh(config: Path, scope: Dict[str, Any]) -> Path:
    """Save the comparison again once the batch that classified for it has ended."""
    from bench.harbor.bench.runner import settings
    from bench.harbor.store import config as store_config

    root = Path(config).parent
    cfg = settings(config)
    jobs_dir = Path(cfg.get("jobs_dir") or root / "jobs").resolve()
    with local_board(root, store_config.for_workbench(cfg, config), jobs_dir) as board:
        return save(board.root, build(board, scope["rerun"], scope["baseline"], scope["tasks"]))


def refresh_after_batch(config: Path, scope: Dict[str, Any]) -> None:
    try:
        refresh(config, scope)
    except Exception:
        traceback.print_exc()


def run(args, root: Path, store, jobs_dir: Path) -> int:
    config = Path(root) / "workbench.json"
    with local_board(root, store, jobs_dir) as board:
        comparison = build(board, args.job, args.baseline, args.task)
        path = save(board.root, comparison)
        state = None
        if args.run and plan_jobs(board, comparison, args.fill_baseline):
            state = board.recheck_queue({"job": args.job, "baseline": comparison["baseline"], "tasks": args.task,
                                         "harness": args.harness, "fill_baseline": args.fill_baseline}, config)
    if state:
        from bench.harbor.fa import batch

        print(f"归因 {state['total']} 条失败 Trace（批次 {state['id']}）", flush=True)
        batch.main(config, state["id"])
        ended = fa_board.read(Path(root) / "fa" / "batch.json")
        if ended.get("id") == state["id"] and ended.get("error"):
            print(f"错误：{ended['error']}")
        with local_board(root, store, jobs_dir) as board:
            comparison = build(board, args.job, comparison["baseline"], args.task)
            path = save(board.root, comparison)
    print(json.dumps(comparison, ensure_ascii=False, indent=2) if args.json else render(comparison, args.full))
    if not args.json:
        print(f"\n比较结果：{path}")
    return 1 if state and comparison["unanalysed"]["rerun"] else 0
