from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bench.harbor.bench import egress_guard


class FakeManager:
    def __init__(self, root, runs):
        self.config_path = Path(root) / "workbench.json"
        self.jobs_dir = Path(root) / "jobs"
        self.config_path.write_text(json.dumps({"executors": [
            {"name": "relay", "kind": "ssh", "host": "10.0.0.2", "user": "bench"},
            {"name": "idle", "kind": "ssh", "host": "10.0.0.3", "user": "bench"},
        ], "default_executor": "relay"}))
        self._runs = runs

    def runs(self):
        return self._runs


class EgressGuardTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.paused = []
        self.probed = []
        self.answers = []
        manager = FakeManager(self.tmp.name, [{"name": "a", "status": "running", "executor": "relay"},
                                              {"name": "b", "status": "finished", "executor": "idle"}])
        self.guard = egress_guard.EgressGuard(manager, self.paused.append)
        patcher = patch.object(egress_guard, "reachable", self.reachable)
        patcher.start()
        self.addCleanup(patcher.stop)

    def reachable(self, executor, manager, runner=None):
        self.probed.append(executor.name)
        return self.answers.pop(0)

    def test_two_checks_without_internet_pause_the_queue(self):
        self.answers = [False, None, True, False, False]
        self.assertIsNone(self.guard.check())
        self.assertIsNone(self.guard.check())
        self.assertIsNone(self.guard.check())
        self.assertIsNone(self.guard.check())
        reason = self.guard.check()
        self.assertIn("relay 连不上外网", reason)
        self.assertEqual(self.paused, [reason])
        self.assertEqual(set(self.probed), {"relay"})

    def test_a_probe_reads_reachable_when_any_origin_answers(self):
        manager = FakeManager(self.tmp.name, [])
        (executor, _), _ = egress_guard.executors.configured(egress_guard.settings(manager.config_path))
        answers = {key: {"ok": False} for key in egress_guard.TARGETS}
        with patch.object(egress_guard.monitor, "run_probe", return_value=({"targets": answers}, None)):
            self.assertFalse(REACHABLE(executor, manager))
        answers["source.pypi"] = {"ok": True}
        with patch.object(egress_guard.monitor, "run_probe", return_value=({"targets": answers}, None)):
            self.assertTrue(REACHABLE(executor, manager))
        with patch.object(egress_guard.monitor, "run_probe", return_value=(None, "连接执行机器失败")):
            self.assertIsNone(REACHABLE(executor, manager))


REACHABLE = egress_guard.reachable


if __name__ == "__main__":
    unittest.main()
