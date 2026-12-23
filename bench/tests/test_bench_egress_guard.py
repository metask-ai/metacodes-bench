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
        patcher = patch.object(egress_guard, "probe", self.probe)
        patcher.start()
        self.addCleanup(patcher.stop)

    def probe(self, executor, manager, runner=None):
        self.probed.append(executor.name)
        answer = self.answers.pop(0)
        return {"targets": {"source.pypi": {"ok": answer}}} if isinstance(answer, bool) else answer

    def test_reaching_the_daily_overseas_limit_pauses_once_a_day(self):
        config = json.loads(self.guard.manager.config_path.read_text())
        config["executors"][0]["gateway"] = {"overseas_daily_gb": 10}
        self.guard.manager.config_path.write_text(json.dumps(config))

        def used(size):
            today = egress_guard.monitor.dt.datetime.now(egress_guard.monitor.QUOTA_TIMEZONE).date().isoformat()
            return {"targets": {"source.pypi": {"ok": True}},
                    "caches": {"gateway": {"overseas_days": {"2026-01-01": 10 ** 12, today: size}}}}
        self.answers = [used(9 * 10 ** 9), used(10 * 10 ** 9), used(11 * 10 ** 9)]
        self.assertIsNone(self.guard.check())
        reason = self.guard.check()
        self.assertIn("relay 的境外流量到了每日上限（今天 10.0 GB / 每日上限 10 GB", reason)
        self.assertIsNone(self.guard.check())
        self.assertEqual(self.paused, [reason])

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
        answers = {key: {"ok": False} for key in egress_guard.TARGETS}
        self.assertFalse(egress_guard.reachable({"targets": answers}))
        answers["source.pypi"] = {"ok": True}
        self.assertTrue(egress_guard.reachable({"targets": answers}))


if __name__ == "__main__":
    unittest.main()
