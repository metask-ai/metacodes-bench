import argparse
import contextlib
import io
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from bench.harbor.bench import data, fa_board
from bench.harbor.bench.runner import atomic_json, settings
from bench.harbor.bench.workbench import Workbench
from bench.harbor.fa import batch, cli, recheck
from bench.harbor.store import config as store_config
from bench.harbor.viewer import server
from bench.tests.posix_only import POSIX
from bench.tests.test_harbor_viewer import _job, _trial

CASE = json.loads((Path(__file__).resolve().parent / "fixtures" / "fa_recheck" / "case.json").read_text(encoding="utf-8"))


class FaRecheckTest(unittest.TestCase):
    """A baseline job and a rerun of its tasks. Task names and codes follow a
    real pair; trial ids and rationales are synthetic."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.fa = self.root / "fa"
        self.case = json.loads(json.dumps(CASE))
        self.views = {name: {"name": name, "rows": rows} for name, rows in self.case["jobs"].items()}
        self.views["codex-job"] = {"name": "codex-job", "rows": [
            {"task": "react-lead-form", "trial": "react-lead-form__c1", "status": "pass"},
            {"task": "math-eval-grader", "trial": "math-eval-grader__c1", "status": "pass"}]}
        self.records = {"rerun": self.case["record"]}
        self.wb = mock.Mock(can_launch=True)
        self.wb.manager.config_path = self.root / "workbench.json"
        self.wb._fa_dirs.return_value = [self.fa]
        self.wb.result_records.side_effect = lambda: self.records
        self.wb.job_view.side_effect = lambda name, **_: self.views.get(name)
        self.wb.fa_analyses.side_effect = self.analyses
        self.wb.fa_analysis.side_effect = lambda name: {
            "analysis": {"id": name, "job": self.case["analyses"][name]["job"]}, "detectors": [],
            "classifications": self.case["analyses"][name]["classifications"]}
        for name, saved in self.case["peers"].items():
            atomic_json(self.fa / name / "peers.json", saved)
        self.board = fa_board.Board(self.wb)

    def analyses(self, job=None):
        found = [{"id": name, "job": entry["job"], "started_at": entry["started_at"]}
                 for name, entry in self.case["analyses"].items() if job in (None, entry["job"])]
        return {"analyses": sorted(found, key=lambda entry: entry["started_at"], reverse=True)}

    def compare(self, **options):
        return self.board.recheck("rerun", options.get("baseline", "base"), options.get("tasks"))

    def task(self, name, **options):
        return next(entry for entry in self.compare(**options)["tasks"] if entry["task"] == name)

    def test_each_task_gets_the_status_its_counts_and_codes_give(self):
        result = self.compare()
        self.assertEqual({entry["task"]: entry["status"] for entry in result["tasks"]}, self.case["expected"])
        self.assertEqual(result["summary"], {status: 1 for status in recheck.STATUSES if status != "running"})
        self.assertEqual(list(result["summary"]), [s for s in recheck.STATUSES if s != "running"])
        self.assertEqual((result["baseline"], result["rerun"], result["unanalysed"]),
                         ("base", "rerun", {"baseline": 1, "rerun": 2}))

    def test_sides_carry_counts_code_multisets_and_each_trials_rationale(self):
        entry = self.task("distributed-dedup")
        before, after = entry["baseline"], entry["rerun"]
        self.assertEqual((before["attempts"], before["passes"], before["codes"]), (2, 0, {"OWN-IF": 2}))
        self.assertEqual((after["attempts"], after["passes"], after["codes"]), (2, 0, {"OWN-IF": 2}))
        self.assertEqual(entry["code_relation"], "same")
        self.assertIn("without measuring memory", before["failures"][0]["rationale"])
        self.assertIn("Measured memory", after["failures"][0]["brief"])
        self.assertEqual(after["failures"][0]["analysis"], "classify-rerun-20261224-010000")
        # A trial Bench could not score is listed apart and is no attempt.
        self.assertEqual([(f["trial"], f["kind"], f["code"]) for f in before["unscored"]],
                         [("distributed-dedup__b3", "code", "EXT-SF")])
        mixed = self.task("vf2-speedup-networkx")
        self.assertEqual((mixed["baseline"]["passes"], mixed["baseline"]["attempts"], mixed["rerun"]["codes"]),
                         (1, 2, {"TOOL-MT": 2}))
        self.assertEqual(self.task("heat-pump-warranty")["code_relation"], "overlap")
        self.assertIsNone(self.task("coq-block-bound")["code_relation"])

    def test_abstentions_and_missing_analyses_are_labelled_not_guessed(self):
        abstained = self.task("freecad-impeller")
        self.assertEqual((abstained["baseline"]["codes"], abstained["baseline"]["uncoded"]), ({}, {"abstained": 2}))
        self.assertEqual((abstained["rerun"]["codes"], abstained["rerun"]["uncoded"]),
                         ({"RSN-INF": 1}, {"abstained": 1}))
        self.assertIn("single out", abstained["rerun"]["failures"][1]["brief"])
        missing = self.task("react-lead-form")
        self.assertEqual(missing["rerun"]["uncoded"], {"unanalysed": 1})
        self.assertEqual(missing["baseline"]["uncoded"], {"unanalysed": 1})
        self.assertEqual([(f["kind"], f["rationale"]) for f in missing["rerun"]["failures"]][1], ("unanalysed", ""))
        # Once every failure on both sides has a code, the same task compares by code.
        for name, trial in (("classify-base-20261223-030353", "b2"), ("classify-rerun-20261224-010000", "r2")):
            self.case["analyses"][name]["classifications"].append(
                {"trial": f"react-lead-form__{trial}", "task": "react-lead-form", "code": "OWN-IF", "rationale": "x"})
        self.assertEqual(self.task("react-lead-form")["status"], "fail_same")

    def test_a_running_rerun_is_reported_as_unfinished(self):
        self.views["rerun"]["rows"].append({"task": "coq-block-bound", "trial": "coq-block-bound__r3",
                                            "status": "running"})
        entry = self.task("coq-block-bound")
        self.assertEqual((entry["status"], entry["rerun"]["running"], entry["rerun"]["attempts"]), ("running", 1, 2))

    def test_a_persons_decision_replaces_the_models_code(self):
        atomic_json(self.fa / "reviews.json", {"rerun": {"distributed-dedup__r1": "OWN-SAT",
                                                         "distributed-dedup__r2": "OWN-SAT"}})
        entry = self.task("distributed-dedup")
        self.assertEqual((entry["status"], entry["rerun"]["codes"]), ("fail_different", {"OWN-SAT": 2}))
        failure = entry["rerun"]["failures"][0]
        self.assertEqual((failure["source"], failure["finding_code"]), ("manual", "OWN-IF"))
        self.assertIn("人工改判，模型原判 OWN-IF", recheck.render(self.compare()))

    def test_baseline_comes_from_the_job_record_unless_the_caller_names_one(self):
        with self.assertRaisesRegex(ValueError, "没有记录基线作业"):
            self.board.recheck("rerun")
        self.records["rerun"]["baseline_job"] = "base"
        self.assertEqual(self.board.recheck("rerun")["baseline"], "base")
        self.views["other"] = {"name": "other", "rows": []}
        self.assertEqual(self.board.recheck("rerun", "other")["baseline"], "other")
        self.assertEqual(recheck.baseline_of({"baseline_job": "a"}, "b"), "b")
        self.assertIsNone(recheck.baseline_of(None))
        for rerun, baseline, message in (("rerun", "rerun", "不能相同"), ("gone", "base", "没有这个作业：gone"),
                                         ("rerun", "gone", "没有这个作业：gone"), ("", "base", "需要重跑作业名")):
            with self.assertRaisesRegex(ValueError, message):
                self.board.recheck(rerun, baseline)

    def test_tasks_can_be_narrowed(self):
        result = self.compare(tasks="distributed-dedup,coq-block-bound")
        self.assertEqual([entry["task"] for entry in result["tasks"]], ["coq-block-bound", "distributed-dedup"])
        self.assertEqual(result["unanalysed"], {"baseline": 0, "rerun": 0})

    def test_plan_classifies_only_the_reruns_unanalysed_failures_of_the_compared_tasks(self):
        result = self.compare()
        jobs = recheck.plan_jobs(self.board, result)
        self.assertEqual(jobs, {"rerun": [
            {"trial": "react-lead-form__r2", "task": "react-lead-form", "code": "wait",
             # The baseline's reference traces of the task, without the one no longer stored.
             "peers": [{"agent": "codex", "job": "codex-job", "trial": "react-lead-form__c1", "status": "pass"}]},
            {"trial": "math-eval-grader__r1", "task": "math-eval-grader", "code": "wait",
             "peers": [{"agent": "codex", "job": "codex-job", "trial": "math-eval-grader__c1", "status": "pass"}]},
        ]})
        filled = recheck.plan_jobs(self.board, result, fill_baseline=True)
        self.assertEqual([r["trial"] for r in filled["base"]], ["react-lead-form__b2"])
        self.assertEqual(recheck.plan_jobs(self.board, self.compare(tasks="coq-block-bound")), {})

    @unittest.skipUnless(POSIX, "AutoFA 依赖 fcntl")
    @mock.patch("bench.harbor.bench.fa_board.subprocess.Popen")
    @mock.patch("bench.harbor.bench.fa_board.engine_problem", return_value="")
    def test_start_queues_one_classify_batch_and_saves_the_comparison(self, _, popen):
        popen.return_value.poll.return_value = None
        request = {"job": "rerun", "baseline": "base"}
        with self.assertRaisesRegex(ValueError, "未知的分析引擎"):
            self.board.recheck_start(request)
        request["harness"] = "claude"
        with self.assertRaisesRegex(ValueError, "没有待归因"):
            self.board.recheck_start({**request, "tasks": ["coq-block-bound"]})
        self.assertFalse((self.fa / "batch.json").exists())
        state = self.board.recheck_start(request)
        popen.assert_called_once()
        self.assertEqual(popen.call_args.args[0][-3:], ["bench.harbor.fa.batch", str(self.wb.manager.config_path), state["id"]])
        scope = {"rerun": "rerun", "baseline": "base", "tasks": sorted(self.case["expected"])}
        self.assertEqual((state["total"], state["suite"], state["model"], {**state["recheck"], "tasks": sorted(state["recheck"]["tasks"])}),
                         (2, "terminal-bench-4.1", "provider/model", scope))
        plan = fa_board.read(self.fa / "batches" / state["id"] / "plan.json")
        self.assertEqual((plan["discover"], plan["harness"], set(plan["jobs"]), plan["recheck"]),
                         (False, "claude", {"rerun"}, state["recheck"]))
        saved = fa_board.read(recheck.artifact_path(self.fa, "rerun", "base"))
        self.assertEqual((saved["schema"], saved["summary"]["fail_not_analysed"]), (recheck.SCHEMA, 1))
        with self.assertRaisesRegex(ValueError, "已有分析"):
            self.board.recheck_start(request)
        # The batch worker classifies the plan through the path every batch takes.
        with mock.patch.object(batch, "classify_job", return_value=True) as classify_job:
            self.assertEqual(batch.execute(None, self.root, plan, lambda stage: None, print), [])
        classify_job.assert_called_once_with(None, self.root, "rerun", plan["jobs"]["rerun"], "claude", print)
        self.wb.can_launch = False
        with self.assertRaisesRegex(ValueError, "只读"):
            self.board.recheck_start(request)

    def test_a_failed_snapshot_does_not_fail_the_batch(self):
        with mock.patch.object(recheck, "refresh", side_effect=ValueError("gone")), \
                contextlib.redirect_stderr(io.StringIO()) as errors:
            recheck.refresh_after_batch(self.root / "workbench.json", {})
        self.assertIn("ValueError: gone", errors.getvalue())

    def test_pairs_come_from_saved_comparisons_and_from_records_naming_a_baseline(self):
        self.assertEqual(self.board.rechecks()["rechecks"], [])
        recheck.save(self.fa, self.compare())
        self.records["later"] = {"name": "later", "baseline_job": "base", "status": "running",
                                 "created_at": "2026-12-24T09:00:00+00:00"}
        atomic_json(self.fa / "rechecks" / "x" / "y.json", {"schema": recheck.SCHEMA, "rerun": "other", "baseline": "y"})
        listed = self.board.rechecks()["rechecks"]
        self.assertEqual([(e["rerun"], e["baseline"], e["job_status"]) for e in listed],
                         [("later", "base", "running"), ("rerun", "base", "finished")])
        self.assertIsNone(listed[0]["summary"])
        self.assertEqual(listed[1]["summary"]["all_pass"], 1)

    def test_text_report_gives_counts_and_no_rates(self):
        text = recheck.render(self.compare())
        self.assertIn("[仍失败 · 归因代码相同] distributed-dedup", text)
        self.assertIn("  基线 通过 0/2，无效 1 · 失败归因：OWN-IF×2", text)
        self.assertIn("  重跑 通过 1/2 · 失败归因：RSN-INF×1", text)
        self.assertIn("分析器弃权×2", text)
        self.assertIn("react-lead-form__r2 未归因", text)
        self.assertIn("math-eval-grader__r1（invalid，不计入比较） 未归因", text)
        self.assertIn("尚未归因：重跑 2 条，基线 1 条", text)
        self.assertIn("未经人工确认", text)
        self.assertNotIn("%", text)

    def test_cli_prints_the_comparison_and_classifies_only_when_asked(self):
        parser = cli.build_parser()
        args = parser.parse_args(["recheck", "--job", "rerun"])
        self.assertEqual((args.baseline, args.task, args.run, args.fill_baseline, args.harness, args.json),
                         (None, [], False, False, "claude", False))

        @contextlib.contextmanager
        def board(*_):
            yield self.board

        args = parser.parse_args(["recheck", "--job", "rerun", "--baseline", "base", "--json"])
        with mock.patch.object(recheck, "local_board", board), mock.patch.object(batch, "main") as worker, \
                contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(recheck.run(args, self.root, None, None), 0)
        worker.assert_not_called()
        self.assertEqual(json.loads(out.getvalue())["summary"]["fail_same"], 1)
        self.assertTrue(recheck.artifact_path(self.fa, "rerun", "base").is_file())
        args = parser.parse_args(["recheck", "--job", "rerun", "--baseline", "base", "--run", "--harness", "codex"])
        with mock.patch.object(recheck, "local_board", board), mock.patch.object(batch, "main") as worker, \
                mock.patch.object(fa_board, "engine_problem", return_value="") as engine, \
                contextlib.redirect_stdout(io.StringIO()) as out:
            # Nothing was classified by the mocked worker, so the command reports what is still missing.
            self.assertEqual(recheck.run(args, self.root, None, None), 1)
        state = fa_board.read(self.fa / "batch.json")
        worker.assert_called_once_with(self.root / "workbench.json", state["id"])
        engine.assert_called_once_with(self.root / "workbench.json", "codex")
        self.assertIn("归因 2 条失败 Trace", out.getvalue())
        self.assertIsInstance(args, argparse.Namespace)


class FaRecheckStoredJobsTest(unittest.TestCase):
    def test_cli_compares_stored_jobs_using_the_baseline_the_record_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "bench"
            jobs_dir, fa = root / "jobs", root / "fa"
            jobs_dir.mkdir(parents=True)
            for job, trials in (("base-job", {"layout__b1": 0.0, "layout__b2": 0.0}),
                                ("rerun-job", {"layout__r1": 0.0, "layout__r2": 1.0, "added__r1": 0.0})):
                directory = _job(jobs_dir, job, "provider/model", planned=len(trials))
                for trial, reward in trials.items():
                    _trial(directory, trial, reward=reward)
            atomic_json(jobs_dir / ".bench-runs" / "rerun-job.json", {
                "name": "rerun-job", "status": "finished", "baseline_job": "base-job", "suite": "suite",
                "model": "provider/model", "created_at": "2026-12-23T00:00:00+00:00"})
            analysis = fa / "classify-base-job-20261223-030353"
            atomic_json(analysis / "analysis.json", {
                "id": analysis.name, "job": "base-job", "mode": "classify", "status": "finished",
                "started_at": "2026-12-23T03:03:53+00:00", "finished_at": "2026-12-23T03:10:00+00:00"})
            (analysis / "classifications.jsonl").write_text("".join(
                json.dumps({"trial": trial, "task": "layout", "code": "OWN-IF", "abstained": False,
                            "rationale": "Never measured memory."}) + "\n"
                for trial in ("layout__b1", "layout__b2")), encoding="utf-8")
            config = root / "workbench.json"
            store = store_config.for_workbench(settings(config), config)
            args = cli.build_parser().parse_args(["recheck", "--job", "rerun-job", "--json"])
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(recheck.run(args, root, store, jobs_dir), 0)
            result = json.loads(out.getvalue())
            self.assertEqual((result["baseline"], result["summary"], result["unanalysed"]),
                             ("base-job", {"some_pass": 1, "fail_no_baseline": 1}, {"baseline": 0, "rerun": 2}))
            layout = next(entry for entry in result["tasks"] if entry["task"] == "layout")
            self.assertEqual((layout["baseline"]["passes"], layout["baseline"]["attempts"], layout["baseline"]["codes"]),
                             (0, 2, {"OWN-IF": 2}))
            self.assertEqual((layout["rerun"]["passes"], layout["rerun"]["attempts"], layout["rerun"]["uncoded"]),
                             (1, 2, {"unanalysed": 1}))
            self.assertEqual(layout["code_relation"], "not_analysed")
            # What the batch worker does when its classification ends.
            path = recheck.artifact_path(fa, "rerun-job", "base-job")
            path.unlink()
            self.assertEqual(recheck.refresh(config, {"rerun": "rerun-job", "baseline": "base-job", "tasks": ["layout"]}), path)
            self.assertEqual([entry["task"] for entry in fa_board.read(path)["tasks"]], ["layout"])


class FaRecheckApiTest(unittest.TestCase):
    def test_api_reports_a_missing_job_and_lists_no_pairs(self):
        with tempfile.TemporaryDirectory() as tmp:
            jobs_dir = Path(tmp) / "jobs"
            jobs_dir.mkdir()
            (Path(tmp) / "fa").mkdir()
            wb = Workbench(data.Library([jobs_dir]))
            httpd = server.make_server(wb, "127.0.0.1", 0)
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
            base = f"http://127.0.0.1:{httpd.server_address[1]}"
            try:
                with urllib.request.urlopen(base + "/api/fa/rechecks", timeout=10) as response:
                    self.assertEqual(json.loads(response.read())["rechecks"], [])
                with self.assertRaises(urllib.error.HTTPError) as refused:
                    urllib.request.urlopen(base + "/api/fa/recheck?job=rerun&baseline=base", timeout=10)
                self.assertEqual(refused.exception.code, 400)
                self.assertEqual(json.loads(refused.exception.read())["error"], "没有这个作业：rerun")
            finally:
                httpd.shutdown()
                httpd.server_close()
                wb.close()


if __name__ == "__main__":
    unittest.main()
