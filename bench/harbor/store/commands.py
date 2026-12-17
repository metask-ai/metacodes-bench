"""`metacodes-bench db status | import | export | migrate`."""
from __future__ import annotations

import json
from argparse import Namespace
from contextlib import closing
from pathlib import Path
from typing import Any, Dict, List, Optional

from bench.harbor.store import config as store_config
from bench.harbor.store import export, ingest, migrate as migration
from bench.harbor.store.backend import Store


def _print(value: Dict[str, Any], as_json: bool, lines: List[str]) -> None:
    if as_json:
        print(json.dumps(value, ensure_ascii=False))
    else:
        for line in lines:
            print(line)


def status(active: store_config.StoreConfig, as_json: bool) -> int:
    store = Store(active)
    try:
        counts = store.counts()
        with store.read() as tx:
            stale = int(tx.one("SELECT COUNT(*) FROM trials WHERE projection <> ?", (ingest.PROJECTION,))[0])
            latest = tx.one("SELECT MAX(ingested_at) FROM jobs")[0]
        value = {**store.describe(), "counts": counts, "stale_projections": stale, "last_ingested_at": latest}
    finally:
        store.close()
    lines = [f"数据库：{value['format']} {value['location']}（schema v{value['schema_version']}）",
             "评测配置 {profiles}，作业 {jobs}，单题 {trials}，请求 {requests}，文件 {files}，内容块 {blobs}，启动记录 {runs}".format(**counts)]
    if latest:
        lines.append("最近导入：" + latest)
    _print(value, as_json, lines)
    return 0


def import_dirs(active: store_config.StoreConfig, roots: List[Path], verify: bool, as_json: bool) -> int:
    store = Store(active)
    try:
        results = [ingest.ingest_root(store, root, verify=verify, log=ingest.stderr_log) for root in roots]
        ingest.refresh_projections(store, ingest.stderr_log)
    finally:
        store.close()
    value = {"database": active.describe(), "imports": [r.to_json() for r in results]}
    lines = []
    for result in results:
        outcomes: Dict[str, int] = {}
        for job in result.jobs:
            outcomes[job.outcome] = outcomes.get(job.outcome, 0) + 1
        summary = "，".join(f"{k} {v}" for k, v in sorted(outcomes.items())) or "没有作业"
        lines.append(f"{result.root}：{summary}；启动记录 {result.runs_written}")
        lines += [f"  跳过 {job.name}：{job.reason}" for job in result.jobs if job.outcome == "skipped"]
    _print(value, as_json, lines)
    return 0


def export_jobs(active: store_config.StoreConfig, jobs: List[str], tasks: List[str], trials: List[str],
                out: Optional[Path], replace: bool, as_json: bool) -> int:
    if not jobs:
        raise ValueError("bench db export 需要 --job，可重复")
    if out is None:
        raise ValueError("bench db export 需要 --out <DIR>")
    out = out.expanduser().resolve()
    with closing(Store(active)) as store:
        reports = export.export_jobs(store, out, jobs, tasks, trials, replace)
    lines = [f"导出目录：{out}"]
    for report in reports:
        lines.append("{job}：{trials} 个 trial，{files} 个文件，{bytes} 字节".format(**report))
        for warning in report["oversize"]:
            action = "仅还原末尾，其余为零" if warning["action"] == "sparse_tail" else "无末尾数据，已跳过"
            lines.append(f"  警告：{warning['path']} (oversize)，{action}")
    _print({"out": str(out), "jobs": reports}, as_json, lines)
    return 0


def migrate(active: store_config.StoreConfig, target: store_config.StoreConfig, as_json: bool,
            switch: bool, config_path: Path, settings: Dict[str, Any], save) -> int:
    source = Store(active)
    try:
        destination = Store(target)
        try:
            report = migration.migrate(source, destination,
                                       progress=(lambda m: None) if as_json else (lambda m: print("  " + m)))
        finally:
            destination.close()
    finally:
        source.close()
    value = report.to_json()
    if switch:
        save(config_path, {**settings, "store": target.to_json()})
        value["switched"] = True
    lines = [f"已迁移并校验：{active.describe()['location']} → {target.describe()['location']}"]
    for name, table in report.tables.items():
        lines.append(f"  {name}: 源 {table.source}，已校验 {table.verified}，目标共 {table.target_total}")
    if switch:
        lines.append("已切换工作台数据库；重启服务后生效：metacodes-bench stop && metacodes-bench")
    _print(value, as_json, lines)
    return 0


def run(args: Namespace, *, active: store_config.StoreConfig, config_path: Path, settings: Dict[str, Any], save) -> int:
    if args.db_command == "status":
        return status(active, args.json)
    if args.db_command == "import":
        root = args.jobs_dir.expanduser() if args.jobs_dir else Path(settings.get("jobs_dir") or config_path.parent / "jobs")
        return import_dirs(active, [root.resolve()], args.verify, args.json)
    if args.db_command == "export":
        return export_jobs(active, args.job, args.task, args.trial, args.out, args.replace, args.json)
    if args.db_command == "migrate":
        if not args.to:
            raise ValueError("bench db migrate 需要 --to <SQLite 路径 | postgresql://...>")
        return migrate(active, store_config.from_target(args.to, args.password_env), args.json, args.switch,
                       config_path, settings, save)
    raise ValueError("bench db 需要子命令：status、import、export 或 migrate")
