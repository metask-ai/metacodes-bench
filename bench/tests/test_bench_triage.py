import unittest

from bench.harbor.bench import triage


def run(task, status, attempt, cause=None, tests=None):
    return {"task": task, "trial": f"{task}__{attempt}", "status": status, "cause": cause,
            "tests": tests, "attempt_number": attempt}


API = "provider: NonZeroAgentExitCodeError"
GPU = "environment: gpu_runtime"


class TriageTest(unittest.TestCase):
    def test_groups_follow_the_primary_agent_attempts(self):
        ours = {"name": "ours", "rows": [
            run("flaky", "fail", 2, tests={"passed": 14, "failed": 1, "total": 15}), run("flaky", "pass", 1),
            run("flaky", "fail", 3, "limit: max_turns"), run("flaky", "timeout", 4),
            run("behind", "fail", 1, tests={"passed": 10, "failed": 1, "total": 11}), run("behind", "invalid", 2, API),
            run("hard", "fail", 1, tests={"passed": 1, "failed": 0, "total": 1}),
            run("broken", "invalid", 1, API), run("broken", "invalid", 2, "agent: unsupported_skills"),
            run("gpu", "invalid", 1, GPU),
            run("solid", "pass", 1), run("solid", "invalid", 2, GPU),
        ]}
        other = {"name": "other", "rows": [
            run("behind", "pass", 1), run("broken", "pass", 1), run("hard", "fail", 1), run("gpu", "fail", 1),
            run("only-other", "pass", 1),
        ]}
        view = triage.triage([other, ours], primary="ours")
        self.assertEqual(view["primary"], "ours")
        kinds = {t["task"]: g["kind"] for g in view["groups"] for t in g["tasks"]}
        self.assertEqual(kinds, {"broken": "no_run", "only-other": "no_run", "behind": "others_pass", "flaky": "flaky",
                                 "hard": "none_pass", "solid": "stable", "gpu": "env"})
        behind = next(t for g in view["groups"] for t in g["tasks"] if t["task"] == "behind")
        self.assertTrue(behind["near_miss"])
        self.assertEqual(behind["failures"], {"judged": 1, "limit": 0, "harness": 1, "env": 0})
        self.assertEqual([[c["status"] for c in cells] for cells in behind["cells"]], [["fail", "invalid"], ["pass"]])
        flaky = next(t for g in view["groups"] for t in g["tasks"] if t["task"] == "flaky")
        self.assertEqual(flaky["failures"], {"judged": 1, "limit": 2, "harness": 0, "env": 0})
        hard = next(t for g in view["groups"] for t in g["tasks"] if t["task"] == "hard")
        self.assertIsNone(hard["best_tests"])


if __name__ == "__main__":
    unittest.main()
