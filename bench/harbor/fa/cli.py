"""`metacodes-bench fa`: AutoFA failure analysis over Bench jobs."""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path
from typing import List, Optional, Sequence
from unittest import mock

from bench.harbor.fa import runner


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="metacodes-bench fa", description="用 AutoFA 分析 Bench 作业的失败轨迹。")
    commands = parser.add_subparsers(dest="command", required=True)
    for mode in runner.MODES:
        command = commands.add_parser(mode)
        add_selection(command)
        command.add_argument("--workers", type=int, default=1)
        if mode != "detect":
            command.add_argument("--harness", choices=runner.HARNESSES, default="claude",
                                 help="用哪个本机已登录的订阅分析：claude（Claude Code）或 codex（Codex）")
        if mode == "discover":
            command.add_argument("--rounds", type=int, default=3, help="探索员最多探索几轮；轮数越多，消耗的订阅额度越多")
        if mode == "detect":
            command.add_argument("--from", dest="source", metavar="ANALYSIS_ID",
                                 help="运行哪次 discover 分析产出的检测器；省略时用最近一次已完成的")
    classify = commands.choices["classify"]
    classify.set_defaults(limit=20)
    classify.add_argument("--resume", metavar="ANALYSIS_ID", help="续跑这次归因，已出结果的 trial 不再重跑")
    recheck = commands.add_parser("recheck", help="把重跑作业的失败归因与基线作业的逐题对比")
    recheck.add_argument("--job", required=True, help="重跑作业")
    recheck.add_argument("--baseline", help="基线作业；省略时取重跑作业记录里的 baseline_job")
    recheck.add_argument("--task", action="append", default=[], help="只比较这些题；省略时比较重跑作业的全部题目")
    recheck.add_argument("--run", action="store_true", help="先归因重跑里还没有归因的失败 trial（消耗订阅额度）")
    recheck.add_argument("--fill-baseline", action="store_true", help="--run 时同时归因基线里还没有归因的失败 trial")
    recheck.add_argument("--harness", choices=runner.HARNESSES, default="claude")
    recheck.add_argument("--json", action="store_true", help="输出完整的比较结果 JSON")
    recheck.add_argument("--full", action="store_true", help="输出完整的归因说明，不截断")
    recheck.add_argument("--state-dir", type=Path)
    preflight = commands.add_parser("preflight", help="用 AutoFA 的作弊规则初筛（不调用模型），检验轨迹能否被完整解析")
    source = preflight.add_mutually_exclusive_group(required=True)
    source.add_argument("--job", help="从评测数据库导出这个作业再初筛")
    source.add_argument("--input", type=Path, help="直接初筛已导出的 Harbor 作业目录")
    preflight.add_argument("--group", choices=runner.GROUPS)
    preflight.add_argument("--task", action="append", default=[])
    preflight.add_argument("--limit", type=int)
    preflight.add_argument("--state-dir", type=Path)
    return parser


def add_selection(command: argparse.ArgumentParser) -> None:
    command.add_argument("--job", required=True)
    command.add_argument("--group", choices=runner.GROUPS)
    command.add_argument("--task", action="append", default=[])
    command.add_argument("--limit", type=int)
    command.add_argument("--state-dir", type=Path)


def workbench(state_dir: Optional[Path]):
    from bench.harbor.bench.runner import settings
    from bench.harbor.cli import default_state_dir, read_env
    from bench.harbor.store import config as store_config
    state = (state_dir or default_state_dir()).expanduser().resolve()
    read_env(state / ".env")
    root = state / "bench"
    config = root / "workbench.json"
    cfg = settings(config)
    store = store_config.for_workbench(cfg, config)
    jobs_dir = Path(cfg.get("jobs_dir") or root / "jobs").resolve()
    runner.use_autofa_home(root)
    return root, store, jobs_dir


def trial_dirs(job_dir: Path) -> List[Path]:
    return sorted(path.parent for path in job_dir.glob("*/result.json"))


def screen(job_dir: Path, output: Path) -> int:
    from autofa.preflight.cheating import cli as cheating
    expected = len(trial_dirs(job_dir))
    with mock.patch.object(cheating, "_open_report", lambda page: None):
        status = cheating.main(["--input", str(job_dir), "--screen-only", "--output", str(output)])
    if status != 0:
        return status
    parsed = json.loads((output / "cheating_check.json").read_text(encoding="utf-8"))["summary"]["rollouts"]
    rate = parsed / expected if expected else 0.0
    print(f"解析率：{parsed}/{expected}（{rate:.0%}）；结果目录：{output}")
    return 0 if expected and parsed == expected else 1


def preflight(args: argparse.Namespace) -> int:
    root, store, jobs_dir = workbench(args.state_dir)
    stamp = runner.utc_now().strftime("%Y%m%d-%H%M%S")
    if args.input:
        job_dir = args.input.expanduser().resolve()
        return screen(job_dir, root / "fa" / f"preflight-{job_dir.name}-{stamp}")
    with tempfile.TemporaryDirectory(prefix="bench-fa-") as temp:
        exported = runner.export_trials(args.job, args.group, args.task, args.limit,
                                        store=store, jobs_dir=jobs_dir, out=Path(temp))
        print(f"已导出 {len(exported['trials'])} 个 trial（{len(exported['tasks'])} 道任务）")
        return screen(exported["dir"], root / "fa" / f"preflight-{args.job}-{stamp}")


def main(argv: Sequence[str]) -> int:
    args = build_parser().parse_args(list(argv))
    try:
        if args.command == "preflight":
            return preflight(args)
        if args.command == "classify":
            from bench.harbor.fa import classify
            return classify.run(args, *workbench(args.state_dir))
        if args.command == "recheck":
            from bench.harbor.fa import recheck
            return recheck.run(args, *workbench(args.state_dir))
        from bench.harbor.fa import discover
        command = discover.discover if args.command == "discover" else discover.detect
        return command(args, *workbench(args.state_dir))
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
