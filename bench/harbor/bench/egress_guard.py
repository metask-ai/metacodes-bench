"""Pause the profile queue when an execution machine with active runs loses the internet."""

from __future__ import annotations

import subprocess
from typing import Callable, Dict, Optional

from bench.harbor.bench import executors, monitor
from bench.harbor.bench.executors import SshExecutor
from bench.harbor.bench.runner import ACTIVE, settings

CHECK_SECONDS = 120.0
FAILED_CHECKS = 2
TARGETS = {"source." + key: url for key, _, url in monitor.SOURCES}
LABELS = "、".join(label for _, label, _ in monitor.SOURCES)


def reachable(executor: SshExecutor, manager, runner=subprocess.run) -> Optional[bool]:
    options = monitor.probe_options(executor, manager.config_path.parent, manager.jobs_dir, TARGETS,
                                    docker_usage=False)
    probed, _ = monitor.run_probe(executor, options, runner)
    if probed is None:
        return None
    found = probed.get("targets") or {}
    return any((found.get(key) or {}).get("ok") for key in TARGETS)


class EgressGuard:
    def __init__(self, manager, pause: Callable[[str], object], runner=subprocess.run):
        self.manager = manager
        self.pause = pause
        self.runner = runner
        self.failures: Dict[str, int] = {}

    def check(self) -> Optional[str]:
        configured, default = executors.configured(settings(self.manager.config_path))
        busy = {run.get("executor") or default for run in self.manager.runs() if run.get("status") in ACTIVE}
        for executor in configured:
            if executor.name not in busy or not isinstance(executor, SshExecutor):
                self.failures.pop(executor.name, None)
                continue
            found = reachable(executor, self.manager, self.runner)
            if found is None:
                continue
            self.failures[executor.name] = 0 if found else self.failures.get(executor.name, 0) + 1
            if self.failures[executor.name] >= FAILED_CHECKS:
                self.failures.clear()
                reason = f"执行机器 {executor.name} 连不上外网（{LABELS} 连续 {FAILED_CHECKS} 次全部不可达）"
                self.pause(reason)
                return reason
        return None
