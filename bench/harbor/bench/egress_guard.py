"""Pause the profile queue when an execution machine with active runs loses the internet
or reaches its daily overseas traffic limit."""

from __future__ import annotations

import subprocess
from typing import Callable, Dict, Optional

from bench.harbor.bench import executors, monitor, overseas_alert
from bench.harbor.bench.executors import SshExecutor
from bench.harbor.bench.runner import ACTIVE, settings

CHECK_SECONDS = 120.0
FAILED_CHECKS = 2
TARGETS = {"source." + key: url for key, _, url in monitor.SOURCES}
LABELS = "、".join(label for _, label, _ in monitor.SOURCES)


def probe(executor: SshExecutor, manager, runner=subprocess.run) -> Optional[Dict]:
    options = monitor.probe_options(executor, manager.config_path.parent, manager.jobs_dir, TARGETS,
                                    docker_usage=False)
    probed, _ = monitor.run_probe(executor, options, runner)
    return probed


def reachable(probed: Dict) -> bool:
    found = probed.get("targets") or {}
    return any((found.get(key) or {}).get("ok") for key in TARGETS)


def overseas(executor: SshExecutor, probed: Dict) -> Optional[Dict]:
    return monitor.overseas_usage(executor, (probed.get("caches") or {}).get("gateway") or {})


class EgressGuard:
    def __init__(self, manager, pause: Callable[[str], object], runner=subprocess.run):
        self.manager = manager
        self.pause = pause
        self.runner = runner
        self.failures: Dict[str, int] = {}
        self.alerts = overseas_alert.OverseasAlerts(manager.config_path.with_name("overseas-alerts.json"), runner)

    def check(self) -> Optional[str]:
        try:
            return self.watch()
        finally:
            self.alerts.dispatch()

    def watch(self) -> Optional[str]:
        configured, default = executors.configured(settings(self.manager.config_path))
        active: Dict[str, list] = {}
        for run in self.manager.runs():
            if run.get("status") in ACTIVE:
                active.setdefault(run.get("executor") or default, []).append(run["name"])
        for executor in configured:
            if executor.name not in active or not isinstance(executor, SshExecutor):
                self.failures.pop(executor.name, None)
                continue
            probed = probe(executor, self.manager, self.runner)
            if probed is None:
                continue
            usage = overseas(executor, probed)
            if usage and usage["state"] != "ok" and self.alerts.raised(executor, usage, active[executor.name]):
                reason = f"执行机器 {executor.name} 的境外流量到了每日上限（{monitor.overseas_text(usage)}）"
                self.pause(reason)
                return reason
            found = reachable(probed)
            self.failures[executor.name] = 0 if found else self.failures.get(executor.name, 0) + 1
            if self.failures[executor.name] >= FAILED_CHECKS:
                self.failures.clear()
                reason = f"执行机器 {executor.name} 连不上外网（{LABELS} 连续 {FAILED_CHECKS} 次全部不可达）"
                self.pause(reason)
                return reason
        return None
