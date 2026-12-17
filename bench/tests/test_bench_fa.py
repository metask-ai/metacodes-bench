import json
import tempfile
import unittest
from pathlib import Path

from bench.harbor.bench import triage
from bench.harbor.fa import classify, cli, runner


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

    def test_select_failed_trials_only(self):
        self.assertEqual(runner.select_trials(VIEW, "flaky", [], None, failed_only=True),
                         {"tasks": ["flaky", "wobbly"], "trials": ["flaky__2", "flaky__3", "wobbly__1"]})

    def test_unimplemented_modes_fail_clearly(self):
        self.assertEqual(cli.main(["discover", "--job", "job"]), 2)



def record(trial, status="ok", code="RSN-UAI", abstention=None, citations=(), diagnosis=None):
    return {"kind": "taxonomy_classification", "status": status, "selected_code": code,
            "abstention_reason": abstention, "source": {"task_id": trial},
            "first_pass": {"rationale": f"{trial} rationale", "receipts": {"citations": list(citations)}},
            "diagnosis": diagnosis or {}}


DIAGNOSIS = {
    "causal_chain": [
        {"claim": "assumed the oracle is forward", "event_ref": 23, "artifact_ref": None},
        {"claim": "hidden tests disagree", "event_ref": None, "artifact_ref": {"artifact_idx": 34, "name": "ctrf.json"}},
    ],
    "critical_event": {"event_ref": {"lane": "trace", "event_idx": 23}},
    "counterfactual_edit": {"minimal_edit": "check both paths"},
}


class FaClassifyTest(unittest.TestCase):
    def test_converts_autofa_records(self):
        citations = [
            {"kind": "trace", "quote": "verifier likely calls forward", "source_event": {"event_idx": 23, "lane": "trace"}},
            {"kind": "text", "artifact_idx": 34, "locator": "text", "quote": "4 of 5 tests failed"},
        ]
        records = [
            record("cad__a", status="error", code=None),
            record("cad__a", citations=citations, diagnosis=DIAGNOSIS),
            record("cad__b", code="no_supported_failure", abstention="insufficient_evidence",
                   diagnosis={"causal_chain": [], "critical_event": {"event_ref": None}}),
            record("other__c"),
        ]
        rows = classify.convert(records, {"cad__a": "cad", "cad__b": "cad", "cad__z": "cad"}, {"cad__a": {23: 8}})
        self.assertEqual(rows, [
            {"trial": "cad__a", "task": "cad", "code": "RSN-UAI", "abstained": False, "abstention_reason": None,
             "causal_chain": ["assumed the oracle is forward", "hidden tests disagree"], "critical_step": 8,
             "counterfactual": "check both paths", "rationale": "cad__a rationale",
             "citations": [{"step": 8, "artifact": None, "quote": "verifier likely calls forward"},
                           {"step": None, "artifact": "ctrf.json", "quote": "4 of 5 tests failed"}]},
            {"trial": "cad__b", "task": "cad", "code": None, "abstained": True,
             "abstention_reason": "insufficient_evidence", "causal_chain": [], "critical_step": None,
             "counterfactual": None, "rationale": "cad__b rationale", "citations": []},
        ])

    def test_writes_classifications_from_autofa_run(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            trial = directory / "input" / "job" / "cad__a"
            trial.mkdir(parents=True)
            (trial / "result.json").write_text(json.dumps({"task_name": "terminal-bench/cad"}), encoding="utf-8")
            cache = directory / "autofa" / "evidence" / "ab"
            cache.mkdir(parents=True)
            (cache / "ab.json").write_text(json.dumps({"task_id": "cad__a", "artifact_source": {"trace": {"steps": [
                {"metadata": {"event_idx": 22, "source_event_id": "7.001a"}},
                {"metadata": {"event_idx": 23, "source_event_id": "8"}},
            ]}}}), encoding="utf-8")
            (directory / "autofa" / "classifications.jsonl").write_text(
                json.dumps(record("cad__a", diagnosis=DIAGNOSIS)) + "\n", encoding="utf-8")
            self.assertEqual(classify.write_classifications(directory, directory / "input" / "job", ["cad__a"]), 1)
            row = json.loads((directory / "classifications.jsonl").read_text(encoding="utf-8"))
            self.assertEqual((row["task"], row["code"], row["critical_step"]), ("cad", "RSN-UAI", 8))

    def test_autofa_config_runs_agentic_first_pass_only(self):
        config = classify.autofa_config(Path("/in/job"), Path("/out"), 3, 1)
        run = config["taxonomy"]["runs"][0]
        self.assertEqual((run["first_pass"], run["second_pass"]), ("agentic", "off"))
        self.assertEqual((config["selection"]["per_run"], run["judges"][0]["workers"]), (3, 1))
        self.assertEqual(cli.build_parser().parse_args(["classify", "--job", "job"]).limit, 20)


if __name__ == "__main__":
    unittest.main()
