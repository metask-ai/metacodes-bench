from __future__ import annotations

import shutil
import tempfile
import uuid
import zlib
from pathlib import Path
from typing import Any, Dict, Iterator, List, Set

from bench.harbor.store import ingest
from bench.harbor.store.backend import Store, StoreError, Tx


def _entries(tx: Tx, job: str, batch: Dict[str, ingest.StoredFile]) -> Iterator[ingest.Entry]:
    try:
        blobs = ingest.get_blobs(tx, (file.sha256 or file.tail_sha256 for file in batch.values()))
    except zlib.error as exc:
        raise StoreError(f"{job}：文件解压失败，{exc}") from exc
    for path, file in batch.items():
        digest = file.sha256 or file.tail_sha256
        content = blobs.get(digest)
        if content is None or ingest.sha256(content) != digest:
            raise StoreError(f"{job}/{path}：文件内容缺失或校验失败")
        if file.state == "stored" and len(content) != file.size:
            raise StoreError(f"{job}/{path}：文件大小不一致")
        yield ingest.Entry(path, content, file.mtime_ns, file.size if file.state == "oversize" else None)


def _job_files(tx: Tx, job: str, tasks: Set[str], trials: Set[str], report: Dict[str, Any]) -> Iterator[ingest.Entry]:
    query = """SELECT f.relpath, f.size, f.mtime_ns, f.state, f.sha256, f.tail_sha256, f.trial, t.task
               FROM files f LEFT JOIN trials t ON t.job = f.job AND t.name = f.trial
               WHERE f.job = ? ORDER BY f.relpath"""
    selected = set()
    for rows in tx.stream(query, (job,), size=200):
        batch = {}
        pending_bytes = 0
        for path, size, mtime, state, digest, tail, trial, task in rows:
            if trial is not None:
                if tasks and task not in tasks:
                    continue
                if trials and trial not in trials and trial.split("/")[-1] not in trials:
                    continue
                selected.add(trial)
            if state == "oversize":
                report["oversize"].append({"path": path, "state": state, "action": "sparse_tail" if tail else "skipped"})
                if not tail:
                    continue
            cost = ingest.OVERSIZE_TAIL_BYTES if state == "oversize" else size
            if batch and pending_bytes + cost > ingest.BATCH_BYTES:
                yield from _entries(tx, job, batch)
                batch = {}
                pending_bytes = 0
            batch[path] = ingest.StoredFile(size, mtime, state, digest, tail_sha256=tail)
            pending_bytes += cost
            report["files"] += 1
            report["bytes"] += size
        if batch:
            yield from _entries(tx, job, batch)
    report["trials"] = len(selected)


def _check_target(target: Path, replace: bool) -> None:
    if target.is_symlink() or (target.exists() and not target.is_dir()):
        raise StoreError(f"拒绝替换符号链接或非目录：{target}")
    if target.exists() and not replace:
        raise StoreError(f"目录已存在：{target}，如需替换请使用 --replace")


def _publish(staged: Path, target: Path, replace: bool) -> None:
    _check_target(target, replace)
    if not target.exists():
        staged.rename(target)
        return
    backup = target.with_name(".bench-backup-" + uuid.uuid4().hex)
    target.rename(backup)
    try:
        staged.rename(target)
    except BaseException:
        backup.rename(target)
        raise
    shutil.rmtree(backup)


def export_jobs(store: Store, out: Path, jobs: List[str], tasks: List[str], trials: List[str],
                replace: bool) -> List[Dict[str, Any]]:
    names = list(dict.fromkeys(jobs))
    reports = []
    for job in names:
        if not ingest.safe_name(job):
            raise StoreError(f"无效的作业名：{job!r}")
        _check_target(out / job, replace)
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out, prefix=".bench-export-") as temp:
        with store.read() as tx:
            for job in names:
                if not tx.one("SELECT 1 FROM jobs WHERE name = ?", (job,)):
                    raise StoreError(f"没有这个作业：{job}")
            for job in names:
                report = {"job": job, "files": 0, "bytes": 0, "oversize": []}
                entries = _job_files(tx, job, set(tasks), set(trials), report)
                staged = ingest.materialize(Path(temp), job, entries)
                if not ingest.is_job_dir(staged):
                    raise StoreError(f"{job}：缺少 config.json 或 result.json")
                reports.append(report)
        for job in names:
            _publish(Path(temp) / job, out / job, replace)
    return reports
