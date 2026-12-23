from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bench.harbor.bench import egress_guard, executors


ISSUE = {"workspace": "11111111-1111-4111-8111-111111111111", "agent": "22222222-2222-4222-8222-222222222222"}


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

    def limit(self, **gateway):
        config = json.loads(self.guard.manager.config_path.read_text())
        config["executors"][0]["gateway"] = {"overseas_daily_gb": 10, **gateway}
        self.guard.manager.config_path.write_text(json.dumps(config))

    def used(self, size):
        today = egress_guard.monitor.dt.datetime.now(egress_guard.monitor.QUOTA_TIMEZONE).date().isoformat()
        return {"targets": {"source.pypi": {"ok": True}},
                "caches": {"gateway": {"overseas_days": {"2026-01-01": 10 ** 12, today: size},
                                       "overseas_top_hosts": {today: [["codeload.github.com", 7 * 10 ** 9]]}}}}

    def restart(self):
        self.guard = egress_guard.EgressGuard(self.guard.manager, self.paused.append, self.guard.runner)

    def test_reaching_the_daily_overseas_limit_pauses_once_a_day(self):
        self.limit()
        self.answers = [self.used(9 * 10 ** 9), self.used(10 * 10 ** 9), self.used(11 * 10 ** 9)]
        self.assertIsNone(self.guard.check())
        reason = self.guard.check()
        self.assertIn("relay 的境外流量到了每日上限（今天 10.0 GB / 每日上限 10 GB", reason)
        self.restart()
        self.assertIsNone(self.guard.check())
        self.assertEqual(self.paused, [reason])

    def test_an_overseas_alert_becomes_one_issue_and_is_retried_after_the_queue_paused(self):
        self.limit(overseas_issue=ISSUE)
        calls, created, online = [], [], [False]

        def multica(command, **_):
            calls.append(command)
            if not online[0]:
                return subprocess.CompletedProcess(command, 1, "", "offline")
            if command[2] == "search":
                return subprocess.CompletedProcess(command, 0, json.dumps({"issues": created}), "")
            created.append({"identifier": "META-1", "title": command[command.index("--title") + 1]})
            return subprocess.CompletedProcess(command, 0, json.dumps(created[-1]), "")
        self.guard.runner = multica
        self.restart()
        self.answers = [self.used(8 * 10 ** 9), self.used(10 * 10 ** 9)]
        with patch("shutil.which", return_value="multica"):
            self.assertIsNone(self.guard.check())
            self.assertIsNotNone(self.guard.check())
            self.guard.manager._runs[0]["status"] = "paused"
            online[0] = True
            self.assertIsNone(self.guard.check())
            self.guard.manager._runs[0]["status"] = "running"
            self.answers = [self.used(12 * 10 ** 9)]
            self.restart()
            self.assertIsNone(self.guard.check())
        self.assertEqual(len(created), 1)
        command = calls[-1]
        self.assertEqual(command[command.index("--assignee-id") + 1], ISSUE["agent"])
        self.assertEqual(command[command.index("--workspace-id") + 1], ISSUE["workspace"])
        description = command[command.index("--description") + 1]
        for text in ("评测队列已自动暂停", "| codeload.github.com | 7.00 |", "今天 10.0 GB", "`a`"):
            self.assertIn(text, description)

    def test_an_issue_created_by_a_call_that_timed_out_is_not_created_again(self):
        self.limit(overseas_issue=ISSUE)
        created = []

        def multica(command, **_):
            if command[2] == "search":
                return subprocess.CompletedProcess(command, 0, json.dumps({"issues": created}), "")
            created.append({"identifier": "META-1", "title": command[command.index("--title") + 1]})
            raise subprocess.TimeoutExpired(command, 60)
        self.guard.runner = multica
        self.restart()
        self.answers = [self.used(8 * 10 ** 9), self.used(8 * 10 ** 9), self.used(9 * 10 ** 9)]
        with patch("shutil.which", return_value="multica"):
            for _ in range(3):
                self.assertIsNone(self.guard.check())
        self.assertEqual(len(created), 1)
        self.assertEqual(self.guard.alerts.load()["relay"]["issue"], "META-1")

    def test_the_issue_setting_survives_a_configuration_rewrite_and_rejects_incomplete_values(self):
        gateway = {"overseas_daily_gb": 10, "overseas_issue": ISSUE}
        entry = {"name": "relay", "kind": "ssh", "host": "10.0.0.2", "user": "bench"}
        executor = executors.configured({"executors": [{**entry, "gateway": gateway}]})[0][0]
        self.assertEqual(executor.gateway_value(), gateway)
        for wrong in ({"overseas_issue": ISSUE}, {"overseas_daily_gb": 10, "overseas_issue": {"agent": ISSUE["agent"]}},
                      {"overseas_daily_gb": 10, "overseas_issue": "agent"}):
            with self.assertRaisesRegex(ValueError, "overseas_issue"):
                executors.gateway_fields("relay", wrong)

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
