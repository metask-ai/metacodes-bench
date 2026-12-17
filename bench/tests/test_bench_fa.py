import json
import tempfile
import unittest
from pathlib import Path

from bench.harbor.bench import triage
from bench.harbor.fa import cli, runner


def run(task, status, attempt):
    return {"task": task, "trial": f"{task}__{attempt}", "status": status, "cause": None,
            "tests": None, "attempt_number": attempt}


VIEW = triage.triage([{"name": "job", "rows": [
    run("flaky", "pass", 1), run("flaky", "fail", 2), run("flaky", "fail", 3),
    run("wobbly", "fail", 1), run("wobbly", "pass", 2),
    run("hard", "fail", 1), run("solid", "pass", 1),
]}], "job")


class FaRunnerTest(unittest.TestCase):
    def test_claude_env_drops_api_keys(self):
        env = runner.claude_env({"PATH": "/bin", "ANTHROPIC_API_KEY": "a", "CLAUDE_CODE_API_KEY": "b",
                                 "CLAUDE_API_KEY": "c"})
        self.assertEqual(env, {"PATH": "/bin"})

    def test_results_dir_writes_initial_analysis(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = runner.results_dir(Path(temp), "classify", "job", group="flaky", tasks=["flaky"])
            analysis = json.loads((directory / "analysis.json").read_text(encoding="utf-8"))
            self.assertEqual(directory.parent, Path(temp) / "fa")
            self.assertEqual(analysis["id"], directory.name)
            self.assertRegex(analysis["id"], r"^classify-job-\d{8}-\d{6}$")
            self.assertEqual(
                {k: analysis[k] for k in ("schema", "mode", "job", "group", "tasks", "trials", "status",
                                          "finished_at", "error", "autofa_run_dir")},
                {"schema": "bench-fa-v1", "mode": "classify", "job": "job", "group": "flaky", "tasks": ["flaky"],
                 "trials": [], "status": "running", "finished_at": None, "error": None, "autofa_run_dir": None})
            with self.assertRaises(ValueError):
                runner.results_dir(Path(temp), "preflight", "job")

    def test_select_trials_by_group_task_and_limit(self):
        self.assertEqual(runner.select_trials(VIEW, "flaky", [], None),
                         {"tasks": ["flaky", "wobbly"], "trials": ["flaky__1", "flaky__2", "flaky__3", "wobbly__1", "wobbly__2"]})
        self.assertEqual(runner.select_trials(VIEW, "flaky", [], 4)["trials"], ["flaky__1", "flaky__2", "flaky__3", "wobbly__1"])
        self.assertEqual(runner.select_trials(VIEW, None, ["hard", "solid"], None),
                         {"tasks": ["hard", "solid"], "trials": ["hard__1", "solid__1"]})

    def test_unimplemented_modes_fail_clearly(self):
        self.assertEqual(cli.main(["discover", "--job", "job"]), 2)


if __name__ == "__main__":
    unittest.main()
