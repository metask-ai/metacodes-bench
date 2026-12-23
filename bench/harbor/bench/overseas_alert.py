"""Hand an execution machine's overseas traffic alert to a Multica agent, once a day."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Dict, List, Optional

from bench.harbor.bench import data, monitor
from bench.harbor.bench.executors import SshExecutor
from bench.harbor.bench.runner import atomic_json

COMMAND_SECONDS = 60


def issue_title(executor: SshExecutor, usage: Dict) -> str:
    return f"排查 {executor.name} 的境外流量异常（{usage['date']}）"


def issue_description(executor: SshExecutor, usage: Dict, runs: List[str]) -> str:
    hosts = "\n".join(f"| {host} | {size / monitor.BYTES_PER_GB:.2f} |" for host, size in usage["top_hosts"])
    paused = usage["state"] == "exceeded"
    return f"""Bench 执行机器 `{executor.name}`（`{executor.user}@{executor.host}`，端口 {executor.port or 22}）的境外流量{"到了每日上限，评测队列已自动暂停" if paused else "接近每日上限，到上限时评测队列会自动暂停"}。请查清流量花在哪里、是否异常。

- 日期（北京时间）：{usage["date"]}
- 用量：{monitor.overseas_text(usage)}
- 告警时正在运行的评测：{"、".join(f"`{name}`" for name in runs)}

当天境外流量最多的域名：

| 域名 | GB |
| --- | ---: |
{hosts or "| 网关没有上报 | |"}

## 要做的事

1. 找出流量最多的域名对应哪些下载，来自哪些评测集和题目。
2. 判断这些下载为什么没有命中缓存，或为什么量这么大。
3. 在本 issue 里报告原因、证据和建议的改法。

## 线索

- 统计口径和没有计入的流量见 metacodes-bench 仓库 `bench/BENCH_WORKBENCH.md` 的 Overseas traffic 一节。
- 网关的 `/_stats` 里，`overseas_hosts` 是每天各域名的境外字节数，`domains` 是各域名累计的命中和回源。
- 排查时不要重复下载大文件，也不要自行恢复评测队列或调高上限。
"""


class OverseasAlerts:
    def __init__(self, path: Path, runner=subprocess.run):
        self.path = path
        self.runner = runner

    def load(self) -> Dict[str, Dict]:
        return data.read_json(self.path) or {}

    def raised(self, executor: SshExecutor, usage: Dict, runs: List[str]) -> bool:
        """Record the alert; True when it is the day's first to reach the limit."""
        alerts = self.load()
        alert = alerts.get(executor.name) or {}
        if alert.get("date") != usage["date"]:
            alert = {"date": usage["date"], "limit_reached": False, "issue": None}
        reached_now = usage["state"] == "exceeded" and not alert["limit_reached"]
        alert["limit_reached"] = alert["limit_reached"] or reached_now
        if executor.gateway_overseas_issue and not alert["issue"]:
            workspace, agent = executor.gateway_overseas_issue
            alert["pending_issue"] = {"title": issue_title(executor, usage),
                                      "description": issue_description(executor, usage, runs),
                                      "workspace": workspace, "agent": agent}
        atomic_json(self.path, {**alerts, executor.name: alert})
        return reached_now

    def dispatch(self) -> None:
        for name, alert in self.load().items():
            pending = alert.get("pending_issue")
            if not pending:
                continue
            try:
                issue = self.existing_issue(pending) or self.create_issue(pending)
            except (OSError, ValueError, KeyError) as exc:
                print(f"bench egress: 境外流量告警的 issue 没建成，稍后重试：{exc}", flush=True)
                continue
            del alert["pending_issue"]
            atomic_json(self.path, {**self.load(), name: {**alert, "issue": issue}})
            print(f"bench egress: 境外流量告警已派给 {issue}", flush=True)

    def existing_issue(self, pending: Dict) -> Optional[str]:
        found = self.multica(pending["workspace"], "issue", "search", pending["title"], "--include-closed")
        return next((issue["identifier"] for issue in found["issues"] if issue["title"] == pending["title"]), None)

    def create_issue(self, pending: Dict) -> str:
        return self.multica(pending["workspace"], "issue", "create", "--title", pending["title"],
                            "--description", pending["description"], "--assignee-id", pending["agent"],
                            "--status", "todo", "--priority", "high")["identifier"]

    def multica(self, workspace: str, *args: str) -> Dict:
        command = shutil.which("multica")
        if command is None:
            raise FileNotFoundError("工作台机器上没有 multica 命令")
        env = {key: value for key, value in os.environ.items() if not key.startswith("MULTICA_")}
        try:
            done = self.runner([command, *args, "--workspace-id", workspace, "--output", "json"], cwd=self.path.parent, env=env, text=True,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=COMMAND_SECONDS)
        except subprocess.TimeoutExpired:
            raise ValueError(f"multica {' '.join(args[:2])} 超过 {COMMAND_SECONDS} 秒没有返回") from None
        if done.returncode:
            raise ValueError((done.stderr or "").strip()[-300:] or f"multica 退出码 {done.returncode}")
        return json.loads(done.stdout)
