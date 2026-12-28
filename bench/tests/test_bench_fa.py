import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

from bench.harbor.bench import data, fa_board, triage
from bench.harbor.bench.runner import atomic_json
from bench.harbor.fa import batch, classify, cli, discover, peers, run_record, runner, session, translate
from bench.tests.posix_only import POSIX

AUTOFA_RUN = Path(__file__).resolve().parent / "fixtures" / "autofa_run"
CUT_OFF = "run_cut_off_with_deliverable_unfinished"
REQUIREMENT_GAP = "ships_with_self_reported_requirement_gap"


def run(task, status, attempt, reward=None, exception=None):
    if reward is None:
        reward = 1.0 if status == "pass" else 0.0
    return {"task": task, "trial": f"{task}__{attempt}", "status": status, "cause": None, "reward": reward,
            "exception": exception, "tests": None, "attempt_number": attempt}


VIEW = triage.triage([{"name": "job", "rows": [
    run("flaky", "pass", 1), run("flaky", "fail", 2), run("flaky", "fail", 3),
    run("wobbly", "fail", 1), run("wobbly", "pass", 2),
    run("hard", "fail", 1), run("hard", "timeout", 2, exception="AgentTimeoutError"),
    run("hard", "partial", 3, reward=0.5), run("solid", "pass", 1),
]}], "job")


class FaBoardTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.wb = mock.Mock(can_launch=True)
        self.wb.manager.config_path = self.root / "workbench.json"
        self.wb._fa_dirs.return_value = [self.root / "fa"]
        self.wb.fa_analyses.return_value = {"analyses": [{"id": "old", "job": "pi"}]}
        self.wb.fa_analysis.return_value = {"classifications": [{"trial": "t__1", "code": "OWN-IF"}], "detectors": []}
        self.records = [{"id": a, "harness": {"name": a},
                         "items": [{"model": "m", "suite": "tb", "status": "finished", "run": a}]}
                        for a in fa_board.AGENTS]
        self.views = {a: {"name": a, "rows": [run("t", "fail", 1)]} for a in fa_board.AGENTS}
        self.views["claude-code"]["rows"][0].update(status="invalid", cause="provider: 429")
        self.views["claude-code"]["rows"].append(run("t", "pass", 2))
        self.views["codex"]["rows"].append(run("t", "invalid", 2))
        self.views["metacodes"]["rows"][0].update(status="pass")
        self.wb.profile_records.return_value = self.records
        self.wb.result_records.return_value = {}
        self.wb.library.stored_views.side_effect = lambda names: {a: (a, self.views[a]) for a in names}
        self.wb.job_view.side_effect = lambda name, **_: self.views[name]
        self.board = fa_board.Board(self.wb)

    def test_preview_keeps_critical_step_or_tail_and_limits_output(self):
        self.wb.trial.return_value = {"steps": [{"id": i, "source": "agent", "message": "a" * 800} for i in range(10)]}
        preview = self.board.preview("job", "t__1", "3")["steps"]
        self.assertEqual([step["id"] for step in preview], [2, 3, 4, 5])
        self.assertEqual(len(preview[0]["text"]), 501)
        self.assertEqual(self.board.preview("job", "t__1", None)["steps"][0]["id"], 6)

    def test_nested_trial_export_is_read_by_autofa_at_the_job_root(self):
        out = self.root / "input"
        write_trial(out / "job" / data.NESTED_RUNS / "resumed", "t__1", 0, [])
        with mock.patch.object(batch.export, "export_jobs", return_value=[{"trials": 1}]):
            exported = batch.materialize(None, out, "job", [run("t", "fail", 1)])
        self.assertEqual(cli.trial_dirs(exported["dir"]), [out / "job" / "t__1"])

    def test_review_does_not_mix_trials_with_the_same_name(self):
        def codes():
            return [r["code"] for r in self.board.matrix()["trials"]]

        self.assertEqual(codes(), ["EXT-SF", "pass", "wait", "review", "OWN-IF", "pass"])
        self.wb.trial.return_value = {"row": {"status": "fail"}}
        review = {"job": "pi", "trial": "t__1", "code": "TOOL-MT"}
        self.board.review(review)
        self.assertEqual(codes()[2:5], ["wait", "review", "TOOL-MT"])
        self.board.review({**review, "code": None})
        self.assertEqual(codes()[4], "OWN-IF")

    def test_every_classification_waits_for_a_person_and_a_revision_reopens_it(self):
        def reviewed():
            row = next(r for r in self.board.matrix()["trials"] if r["agent"] == "pi")
            return row["code"], row["source"], row["needs_review"]

        self.wb.trial.return_value = {"row": {"status": "fail"}}
        review = {"job": "pi", "trial": "t__1", "code": "OWN-IF"}
        self.assertEqual(reviewed(), ("OWN-IF", "autofa", True))
        self.board.review(review)
        self.assertEqual(reviewed(), ("OWN-IF", "manual", False))
        atomic_json(fa_board.revision_path(self.root / "fa", "pi", "t__1"), {"id": "r1", "finding": {"code": "TOOL-MT"}})
        self.assertEqual(reviewed(), ("TOOL-MT", "claude", True))
        with self.assertRaisesRegex(ValueError, "已更新"):
            self.board.review(review)
        self.board.review({**review, "code": "TOOL-MT", "revision": "r1"})
        self.assertEqual(reviewed(), ("TOOL-MT", "manual", False))

    def test_a_decision_saved_before_revisions_existed_still_counts(self):
        atomic_json(self.root / "fa" / "reviews.json", {"pi": {"t__1": "TOOL-MT"}})
        row = next(r for r in self.board.matrix()["trials"] if r["agent"] == "pi")
        self.assertEqual((row["code"], row["source"]), ("TOOL-MT", "manual"))

    def test_board_shows_the_recorded_limit_that_ended_a_trial(self):
        self.views["pi"]["rows"][0].update(stop_reason="max_turns", phases={"agent": 12302.5})
        trial = next(r for r in self.board.matrix()["trials"] if r["agent"] == "pi" and r["trial"] == "t__1")
        self.assertEqual((trial["run_end"], trial["agent_seconds"]), ("max_turns", 12302.5))

    def test_board_keeps_only_tasks_every_agent_has_a_valid_result_for(self):
        self.records[0]["items"][0]["status"] = "running"
        self.views["codex"]["rows"].append(run("ahead", "pass", 1))
        for agent in fa_board.AGENTS:
            status = "running" if agent == "pi" else "invalid" if agent == "metacodes" else "pass"
            self.views[agent]["rows"].append(run("unfinished", status, 1))
        board = self.board.matrix()
        self.assertEqual({r["task"] for r in board["trials"]}, {"t"})
        self.assertEqual(board["grades"]["t"]["agents"]["claude-code"], {"level": "all", "passes": 1, "scored": 1})
        self.assertEqual(board["incomplete"],
                         {"ahead": ["claude-code", "pi", "metacodes"], "unfinished": ["pi", "metacodes"]})
        self.assertNotIn("等待", board["blocked"])

    def test_priority_compares_metacodes_with_the_stable_agents(self):
        def priority(metacodes, *peers):
            results = dict(zip(fa_board.AGENTS, (*peers, metacodes)))
            grades, _ = fa_board.grade_tasks([{"task": "t", "agent": agent, "status": status}
                                              for agent, statuses in results.items() for status in statuses])
            return grades["t"]["priority"]

        stable, flaky, failing = ("pass", "pass"), ("pass", "fail"), ("timeout", "partial")
        self.assertEqual(priority(failing, stable, stable, stable), "P0")
        self.assertEqual(priority(flaky, stable, stable, flaky), "P0")
        self.assertEqual(priority(failing, stable, flaky, failing), "P1")
        self.assertEqual(priority(failing, flaky, flaky, failing), "P2")
        self.assertEqual(priority((*stable, "invalid", "running"), failing, failing, failing), "P3")

    def test_tuning_queue_is_the_tasks_metacodes_never_passed_and_a_peer_did(self):
        stable, flaky, failing = ("pass", "pass"), ("pass", "fail"), ("timeout", "partial")
        results = {  # task: MetaCodes, then the three peers
            "peer-stable": (failing, stable, failing, failing),
            "peer-once": (failing, failing, (*failing, "invalid"), flaky),
            "nobody": (failing, failing, failing, ("fail", "invalid")),
            "ours-flaky": (flaky, stable, stable, stable),
            "ours-stable": (stable, failing, failing, failing),
            "peer-unrun": (failing, stable, stable, ("invalid", "running")),
        }
        grades, incomplete = fa_board.grade_tasks([
            {"task": task, "agent": agent, "status": status}
            for task, (metacodes, *peers) in results.items()
            for agent, statuses in zip(fa_board.AGENTS, (*peers, metacodes)) for status in statuses])
        self.assertEqual({task: (grade["group"], grade["peer"]) for task, grade in grades.items()}, {
            "peer-stable": ("others_pass", "others_pass"), "peer-once": ("others_pass", "others_pass"),
            "nobody": ("none_pass", "none_pass"), "ours-flaky": ("flaky", "others_pass"),
            "ours-stable": ("stable", "none_pass")})
        self.assertEqual(fa_board.tuning_queue(grades), ["peer-once", "peer-stable"])
        self.assertEqual(incomplete, {"peer-unrun": ["pi"]})
        self.assertEqual(fa_board.QUEUE_GROUP, "others_pass")
        self.assertIn(fa_board.QUEUE_GROUP, [kind for kind, _, _ in triage.GROUPS])

    def test_peer_status_separates_a_passing_peer_from_none_and_from_no_data(self):
        self.assertEqual(fa_board.peer_status(["fail", "pass", "invalid"]), "others_pass")
        self.assertEqual(fa_board.peer_status(["fail", "timeout", "partial"]), "none_pass")
        self.assertEqual(fa_board.peer_status(["invalid", "running"]), "no_data")
        self.assertEqual(fa_board.peer_status([]), "no_data")

    def failing_board(self):
        """MetaCodes fails `t` (a peer passed it) and `nobody` (no agent passed it)."""
        self.views["metacodes"]["rows"][0].update(status="fail")
        for agent in fa_board.AGENTS:
            self.views[agent]["rows"].append(run("nobody", "fail", 1))
        self.wb.fa_analysis.return_value = {"classifications": [], "detectors": []}
        return self.board.matrix()

    def test_board_marks_the_tuning_queue_and_keeps_tasks_nobody_passed(self):
        board = self.failing_board()
        self.assertEqual(board["queue"], ["t"])
        self.assertEqual({task: (grade["group"], grade["peer"]) for task, grade in board["grades"].items()},
                         {"t": ("others_pass", "others_pass"), "nobody": ("none_pass", "none_pass")})
        self.assertEqual({r["task"] for r in board["trials"] if r["agent"] == "metacodes" and r["code"] == "wait"},
                         {"t", "nobody"})

    @unittest.skipUnless(POSIX, "AutoFA 依赖 fcntl")
    @mock.patch("bench.harbor.bench.fa_board.subprocess.Popen")
    @mock.patch("bench.harbor.bench.fa_board.engine_problem", return_value="")
    def test_batch_limited_to_the_tuning_queue_classifies_only_its_tasks(self, _, popen):
        popen.return_value.poll.return_value = None
        self.failing_board()
        request = {"jobs": {"metacodes": ["t__1", "nobody__1"]}, "harness": "claude", "discover": True}
        state = self.board.start({**request, "queue_only": True})
        self.assertEqual((state["total"], state["queue_only"]), (1, True))
        plan = fa_board.read(self.root / "fa" / "batches" / state["id"] / "plan.json")
        self.assertEqual([(r["task"], r["code"], r["queue"], r["peer"]) for r in plan["jobs"]["metacodes"]],
                         [("t", "wait", True, "others_pass"), ("nobody", "wait", False, "none_pass")])
        self.assertEqual([r["task"] for r in fa_board.classified(plan, plan["jobs"]["metacodes"])], ["t"])
        self.assertEqual([r["task"] for r in fa_board.classified({**plan, "queue_only": False}, plan["jobs"]["metacodes"])],
                         ["t", "nobody"])
        self.assertEqual(len(fa_board.classified({}, [{"code": "wait"}, {"code": "pass"}])), 1)
        atomic_json(self.root / "analysis.json", {"autofa_run_dir": str(self.root)})
        atomic_json(self.root / "detectors.json", [{"name": "pattern"}])
        with mock.patch.object(batch, "classify_job", return_value=True) as classify_job, \
                mock.patch.object(batch, "materialize") as materialize, \
                mock.patch.object(discover, "run_discovery", return_value=self.root):
            self.assertEqual(batch.execute(None, self.root, plan, lambda stage: None, print), [])
        self.assertEqual([r["task"] for r in classify_job.call_args.args[3]], ["t"])
        self.assertEqual([r["task"] for r in materialize.call_args.args[3]], ["t", "nobody"])
        self.board.process = None
        atomic_json(self.root / "fa" / "batch.json", {})
        with self.assertRaisesRegex(ValueError, "没有待分析的失败 Trace"):
            self.board.start({"jobs": {"metacodes": ["nobody__1"]}, "harness": "claude", "queue_only": True})
        self.assertEqual(self.board.start({"jobs": {"metacodes": ["nobody__1"]}, "harness": "claude"})["total"], 1)

    def test_batch_records_each_task_s_peer_status_on_the_analysis(self):
        rows = [{"trial": "t__1", "task": "t", "code": "wait", "queue": True, "peer": "others_pass", "peers": []},
                {"trial": "n__1", "task": "n", "code": "wait", "queue": False, "peer": "none_pass", "peers": []}]
        exported = {"dir": self.root, "tasks": ["n", "t"], "trials": ["t__1", "n__1"]}
        with mock.patch.object(batch, "materialize", return_value=exported), mock.patch.object(batch, "export_peers"), \
                mock.patch.object(classify, "run_prepared", return_value=1):
            self.assertFalse(batch.classify_job(None, self.root, "job", rows, "claude", lambda name: None))
        (directory,) = (self.root / "fa").glob("classify-job-*")
        self.assertEqual(fa_board.read(directory / "analysis.json")["peer_status"], {"t": "others_pass", "n": "none_pass"})

    @unittest.skipUnless(POSIX, "AutoFA 依赖 fcntl")
    @mock.patch("bench.harbor.bench.fa_board.subprocess.Popen")
    @mock.patch("bench.harbor.bench.fa_board.engine_problem", return_value="")
    def test_batch_classifies_only_pending_and_scans_existing_labels_and_passes(self, _, popen):
        popen.return_value.poll.return_value = None
        request = {"jobs": {"codex": ["t__1"], "pi": ["t__1"], "metacodes": ["t__1"]}, "discover": True}
        with self.assertRaisesRegex(ValueError, "未知的分析引擎"):
            self.board.start(request)
        request["harness"] = "codex"
        for stale in ({"codex": ["t__2"]}, {"codex": ["t__1", "t__1"]}, {"gone": ["t__1"]}):
            with self.assertRaisesRegex(ValueError, "已变化"):
                self.board.start({**request, "jobs": stale})
        state = self.board.start(request)
        self.assertEqual(state["harness"], "codex")
        with self.assertRaisesRegex(ValueError, "已有分析"):
            self.board.start(request)
        popen.assert_called_once()
        plan = fa_board.read(self.root / "fa" / "batches" / state["id"] / "plan.json")
        self.assertEqual(set(plan["jobs"]), {"codex", "pi", "metacodes"})
        self.assertEqual(len(plan["jobs"]["codex"]), 1)
        self.assertEqual({p["agent"]: (p["trial"], p["status"]) for p in plan["jobs"]["codex"][0]["peers"]},
                         {"claude-code": ("t__2", "pass"), "pi": ("t__1", "fail"), "metacodes": ("t__1", "pass")})
        self.assertEqual(plan["harness"], "codex")
        atomic_json(self.root / "analysis.json", {"autofa_run_dir": str(self.root)})
        atomic_json(self.root / "detectors.json", [{"name": "pattern"}])
        with mock.patch.object(batch, "classify_job", return_value=False) as classify_job, \
                mock.patch.object(batch, "materialize"), \
                mock.patch.object(discover, "run_discovery", return_value=self.root) as explore, \
                mock.patch.object(discover, "run_detection") as detect:
            self.assertEqual(batch.execute(None, self.root, plan, lambda stage: None, print), ["codex"])
            classify_job.assert_called_once_with(None, self.root, "codex", plan["jobs"]["codex"], "codex", print)
            self.assertEqual(explore.call_args.args[-1], "codex")
            self.assertEqual(detect.call_count, 2)


    @unittest.skipUnless(POSIX, "AutoFA 依赖 fcntl")
    def test_signed_out_engine_is_refused_before_a_batch_is_created(self):
        request = {"jobs": {"codex": ["t__1"]}, "harness": "claude"}
        signed_out = mock.Mock(returncode=1, stdout="Claude Code is unavailable: not signed in\n", stderr="")
        with mock.patch.object(fa_board.subprocess, "run", return_value=signed_out), \
                self.assertRaisesRegex(ValueError, "Claude Code 未登录.*claude auth login"):
            self.board.start(request)
        self.assertFalse((self.root / "fa" / "batch.json").exists())

    def test_status_lists_the_results_the_batch_has_so_far(self):
        atomic_json(self.root / "fa" / "batch.json", {"total": 2, "analyses": ["now"]})
        self.wb.fa_analysis.return_value = {"analysis": {"job": "codex"}, "classifications": [{"trial": "t__1"}]}
        status = self.board.status()
        self.wb.fa_analysis.assert_called_once_with("now")
        self.assertEqual((status["total"], status["results"]), (2, [{"job": "codex", "trial": "t__1"}]))


@unittest.skipUnless(POSIX, "AutoFA 依赖 fcntl")
class FaSessionTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="bench fa ")
        self.addCleanup(tmp.cleanup)
        self.config = Path(tmp.name).resolve() / "workbench.json"
        self.config.write_text("{}", encoding="utf-8")
        self.peer = {"agent": "pi", "job": "peer", "trial": "t__9", "status": "pass"}
        self.row = {"agent": "metacodes", "job": "job", "trial": "t__1", "task": "t", "status": "fail",
                    "finding": {"code": "OWN-IF", "rationale": "stopped early", "critical_step": 2}}
        self.directory = self.config.parent / "fa" / "sessions" / "job" / "t__1"

    def prepare(self):
        def export(store, out, jobs, tasks, trials, replace):
            for trial in trials:
                write_trial(out / jobs[0], trial, 0, [{"step_id": i, "source": "agent", "message": f"step {i}"} for i in (1, 2)])
            return [{"trials": len(trials)}]

        with mock.patch.object(session, "Store"), mock.patch.object(batch.export, "export_jobs", side_effect=export):
            return session.prepare(self.config, self.row, [self.peer])

    def edit(self, **fields):
        path = self.directory / "finding.json"
        atomic_json(path, {**fa_board.read(path), **fields})

    def test_the_command_resumes_the_same_session_and_keeps_the_draft(self):
        command = self.prepare()
        launcher = (self.directory / "continue.sh").read_text(encoding="utf-8")
        self.edit(rationale="改过的分析")
        self.assertEqual(self.prepare(), command)
        self.assertEqual((self.directory / "continue.sh").read_text(encoding="utf-8"), launcher)
        self.assertEqual(fa_board.read(self.directory / "finding.json")["rationale"], "改过的分析")
        self.assertIn("### STEP 2 · agent", (self.directory / "evidence" / "trace.md").read_text(encoding="utf-8"))
        self.assertIn("evidence/peer-pi.md", (self.directory / "context.md").read_text(encoding="utf-8"))

    def test_the_session_command_writes_a_revision_the_board_reads(self):
        self.prepare()
        self.edit(code="TOOL-MT", rationale="工具缺失")
        saved = subprocess.run(["./job/t__1/save.sh"], cwd=self.directory.parents[1], capture_output=True, encoding="utf-8",
                               env={**os.environ, "PYTHONIOENCODING": "utf-8"})
        self.assertEqual((saved.returncode, saved.stderr), (0, ""))
        path = fa_board.revision_path(self.config.parent / "fa", "job", "t__1")
        revision = fa_board.read(path)
        self.assertEqual((revision["finding"]["code"], revision["finding"]["abstained"]), ("TOOL-MT", False))
        session.save(self.directory)
        self.assertEqual(fa_board.read(path), revision)

    def test_an_invalid_draft_is_refused(self):
        self.prepare()
        valid = fa_board.read(self.directory / "finding.json")
        for change, reason in (({"code": "NOPE"}, "分类码"), ({"code": None}, "abstention_reason"),
                               ({"critical_step": 7}, "步骤编号"), ({"rationale": " "}, "rationale"),
                               ({"citations": [{"step": 9, "artifact": None, "quote": "x"}]}, "不存在的步骤"),
                               ({"extra": 1}, "恰好包含")):
            atomic_json(self.directory / "finding.json", {**valid, **change})
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, reason):
                session.save(self.directory)
        self.assertFalse((self.config.parent / "fa" / "revisions").exists())


class FaTranslateTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name) / "translations"
        cli_path = mock.patch("autofa.harness.claude_cli.find_claude_cli", return_value="claude")
        cli_path.start()
        self.addCleanup(cli_path.stop)

    def reply(self, translation=None, **fields):
        output = {"is_error": False, "structured_output": {"chinese": translation}, **fields}
        finished = mock.Mock(stdout=json.dumps(output), stderr="")
        return mock.patch.object(translate.subprocess, "run", return_value=finished)

    def test_a_saved_translation_is_reused_without_the_engine(self):
        with self.reply("证明没有完成。") as engine:
            for _ in range(2):
                self.assertEqual(translate.translate(self.directory, "The proof is unfinished."), "证明没有完成。")
        self.assertEqual(engine.call_count, 1)
        self.assertIn("\nThe proof is unfinished.\n", engine.call_args.kwargs["input"])

    def test_account_details_the_engine_adds_are_never_shown_or_saved(self):
        for leaked in ("邮箱是 someone@example.com", f"主工作目录：{Path.home()}/work", "<system-reminder> 上下文"):
            with self.reply("证明没有完成。" + leaked), self.assertRaisesRegex(ValueError, "已丢弃"):
                translate.translate(self.directory, "The proof is unfinished.")
        self.assertFalse(self.directory.exists())
        with self.reply("联系 someone@example.com"):
            self.assertEqual(translate.translate(self.directory, "Contact someone@example.com"), "联系 someone@example.com")

    def test_text_the_fast_model_leaves_in_english_goes_to_the_thorough_one(self):
        with mock.patch.object(translate, "ask_claude", side_effect=["Unfinished proof.", "证明没有完成。"]) as engine:
            self.assertEqual(translate.translate(self.directory, "Unfinished proof."), "证明没有完成。")
        self.assertEqual([call.args[0] for call in engine.call_args_list],
                         [translate.FAST_MODEL, translate.THOROUGH_MODEL])

    def test_a_step_summary_and_a_translation_of_the_same_text_are_kept_apart(self):
        with mock.patch.object(translate, "ask_claude", side_effect=["译文", "说明"]):
            self.assertEqual(translate.translate(self.directory, "Run it."), "译文")
            self.assertEqual(translate.translate(self.directory, "Run it.", "summary"), "说明")
        self.assertEqual(translate.translate(self.directory, "Run it."), "译文")

    def test_an_engine_error_is_reported_and_not_saved(self):
        with self.reply(is_error=True, structured_output=None, result="Not logged in"), self.assertRaisesRegex(ValueError, "Not logged in"):
            translate.translate(self.directory, "The proof is unfinished.")
        self.assertFalse(self.directory.exists())


class FaRunnerTest(unittest.TestCase):
    def test_subscription_env_drops_api_keys(self):
        env = runner.subscription_env({"PATH": "/bin", "ANTHROPIC_API_KEY": "a", "CLAUDE_CODE_API_KEY": "b",
                                       "CLAUDE_API_KEY": "c", "OPENAI_API_KEY": "d", "CODEX_API_KEY": "e"})
        self.assertEqual(env, {"PATH": "/bin"})

    @unittest.skipUnless(POSIX, "AutoFA 的配置加载器依赖 fcntl")
    def test_subscription_switches_a_saved_claude_profile_to_the_codex_login(self):
        from autofa.config import load_config
        from autofa.harness.settings import behavior_judge_settings, harness_model, validate_harness_settings
        with tempfile.TemporaryDirectory() as temp, mock.patch.dict(os.environ, {"AUTOFA_HOME": temp}):
            (Path(temp) / "config.toml").write_text(
                'harness = "claude"\nmodel = "claude-opus-5-5"\ncodex_auth = "endpoint"\n'
                'behavior_judge_model = "claude-sonnet-5-5"\nbehavior_judge_thinking = "adaptive"\n', encoding="utf-8")
            settings = runner.subscription_settings("codex")
            reread = load_config()
            with self.assertRaisesRegex(ValueError, "未知的分析引擎"):
                runner.subscription_settings("pi")
        validate_harness_settings(settings)
        self.assertEqual(harness_model(settings.harness, settings.model, cfg=settings), "gpt-6-astra")
        reread.behavior_judge_harness = "codex"
        for config in (settings, reread):
            judge = behavior_judge_settings(config)
            self.assertEqual((judge["harness"], judge["model"], judge["endpoint"]), ("codex", "gpt-6.1-sol", None))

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
                         {"tasks": ["flaky", "wobbly"], "trials": ["flaky__1", "flaky__2", "flaky__3", "wobbly__1", "wobbly__2"],
                          "skipped": []})
        self.assertEqual(runner.select_trials(VIEW, "flaky", [], 4)["trials"], ["flaky__1", "flaky__2", "flaky__3", "wobbly__1"])
        self.assertEqual(runner.select_trials(VIEW, None, ["hard", "solid"], None)["trials"],
                         ["hard__1", "hard__2", "hard__3", "solid__1"])

    def test_select_failed_trials_only(self):
        self.assertEqual(runner.select_trials(VIEW, "flaky", [], None, autofa_failures=True),
                         {"tasks": ["flaky", "wobbly"], "trials": ["flaky__2", "flaky__3", "wobbly__1"], "skipped": []})

    def test_limit_counts_only_failures_autofa_classifies(self):
        view = triage.triage([{"name": "job", "rows": [
            run("hard", "timeout", 1, exception="AgentTimeoutError"), run("hard", "partial", 2, reward=0.5),
            run("hard", "fail", 3), run("other", "fail", 1), run("other", "fail", 2),
        ]}], "job")
        self.assertEqual(runner.select_trials(view, None, [], 2, autofa_failures=True), {
            "tasks": ["hard"], "trials": ["hard__1", "hard__3"],
            "skipped": [{"trial": "hard__2", "reason": "得分 0.5"}]})


def analysis(fa_dir, analysis_id, mode, status, finished_at, run_dir=None):
    atomic_json(fa_dir / analysis_id / "analysis.json", {
        "id": analysis_id, "mode": mode, "status": status, "finished_at": finished_at,
        "autofa_run_dir": str(run_dir or f"/runs/{analysis_id}")})


def write_trial(job_dir, trial, reward, steps, task="layout"):
    """A Harbor trial as `db export` materializes it, cut down to what AutoFA and the triage row read."""
    atomic_json(job_dir / trial / "config.json", {"trial_name": trial})
    atomic_json(job_dir / trial / "result.json", {
        "task_name": f"terminal-bench/{task}", "trial_name": trial, "verifier_result": {"rewards": {"reward": reward}},
        "started_at": "2026-12-10T10:00:00Z", "finished_at": "2026-12-10T11:00:00Z",
        "agent_execution": {"started_at": "2026-12-10T10:10:00Z", "finished_at": "2026-12-10T10:40:00Z"}})
    atomic_json(job_dir / trial / "agent" / "trajectory.json", {
        "schema_version": "ATIF-v1.8", "session_id": trial,
        "agent": {"name": "metacodes", "version": "0", "model_name": "model"}, "steps": steps})
    (job_dir / trial / "verifier").mkdir()
    (job_dir / trial / "verifier" / "reward.txt").write_text(str(reward), encoding="utf-8")


def export_two_trials(job, group, tasks, limit, *, store, jobs_dir, out, once=False):
    work = [{"step_id": 1, "source": "user", "message": "Write /app/output/config.json."},
            {"step_id": 2, "source": "agent", "model_name": "model", "message": "", "tool_calls": [
                {"tool_call_id": "call_1", "function_name": "Bash", "arguments": {"command": "python solve.py"}}],
             "observation": {"results": [{"source_call_id": "call_1", "content": "TOTAL mismatch 91636"}]}}]
    closing = {"step_id": 3, "source": "agent", "model_name": "model", "message": "Done. The config is written."}
    atomic_json(out / job / "config.json", {"job_name": job, "jobs_dir": "jobs"})
    write_trial(out / job, "layout__cutoff", 0, work)
    write_trial(out / job, "layout__done", 1, work + [closing])
    if once:
        write_trial(out / job, "solo__cutoff", 0, work, task="solo")
        return {"dir": out / job, "tasks": ["layout", "solo"], "trials": ["layout__cutoff", "layout__done", "solo__cutoff"]}
    return {"dir": out / job, "tasks": ["layout"], "trials": ["layout__cutoff", "layout__done"]}


def export_with_a_task_run_once(*args, **kwargs):
    return export_two_trials(*args, **kwargs, once=True)


class FaDiscoverTest(unittest.TestCase):
    def setUp(self):
        self.library = json.loads((AUTOFA_RUN / "library.json").read_text(encoding="utf-8"))
        self.trials = {f"unknown|unknown|{trial}|0": trial for trial in (
            "layout-config-recreation2__oPYUqmW", "lake-temp-glm__ekwh6t9", "biped-contact-dynamics__gfgj2N8",
            "sound-change-cascade__uFnvvPN", "sound-change-cascade__zoSfcfp", "sound-change-cascade__cei4HUY")}
        self.hits = {CUT_OFF: [{"trial": "lake-temp-glm__ekwh6t9", "task": "lake-temp-glm",
                                "outcome": "fail"}], REQUIREMENT_GAP: []}

    def test_detector_entries_from_a_real_autofa_run(self):
        reviews = discover.judge_reviews(AUTOFA_RUN, self.library, self.trials)
        cut_off, gap = discover.detector_entries(self.library, self.hits, reviews)
        json.dumps([cut_off, gap], allow_nan=False)
        self.assertEqual(list(cut_off), ["name", "description", "mechanism", "source", "rating", "precision", "recall",
                                         "ppv_at_pi0", "n_items", "n_flagged", "n_fail_caught", "judge", "hits"])
        self.assertEqual(
            {key: cut_off[key] for key in ("name", "rating", "precision", "recall", "ppv_at_pi0", "n_items",
                                           "n_flagged", "n_fail_caught", "hits")},
            {"name": CUT_OFF, "rating": "GOOD", "precision": 1.0, "recall": 1 / 3, "ppv_at_pi0": 1.0, "n_items": 26,
             "n_flagged": 6, "n_fail_caught": 6, "hits": self.hits[CUT_OFF]})
        self.assertIn("def detect(item, llm_client=None):", cut_off["source"])
        self.assertTrue(cut_off["description"].startswith("Run is cut off mid-iteration"))
        self.assertTrue(cut_off["mechanism"].startswith("The agent is still iterating when the run stops"))
        self.assertEqual({key: cut_off["judge"][key] for key in ("adherence", "n_judged", "n_yes")},
                         {"adherence": 1.0, "n_judged": 3, "n_yes": 3})
        self.assertEqual([(verdict["trial"], verdict["verdict"]) for verdict in cut_off["judge"]["verdicts"]],
                         [("layout-config-recreation2__oPYUqmW", "yes"), ("lake-temp-glm__ekwh6t9", "yes"),
                          ("biped-contact-dynamics__gfgj2N8", "yes")])
        self.assertTrue(cut_off["judge"]["verdicts"][0]["rationale"].startswith("description: supported"))
        self.assertEqual((gap["rating"], gap["n_items"], gap["n_flagged"], gap["hits"]), ("WEAK", 28, 4, []))
        self.assertEqual({key: gap["judge"][key] for key in ("adherence", "n_judged", "n_yes")},
                         {"adherence": 1 / 3, "n_judged": 3, "n_yes": 1})
        self.assertEqual([verdict["verdict"] for verdict in gap["judge"]["verdicts"]], ["uncertain", "uncertain", "yes"])

    def test_detector_without_a_current_review_or_grade(self):
        revised, unscored = self.library["functions"]
        revised["scores"]["claim_hash"] = "revised-after-the-review"
        unscored["scores"] = {"verdict": {"code": "UNSCORED"}, "precision": None, "recall": float("nan")}
        reviews = discover.judge_reviews(AUTOFA_RUN, self.library, self.trials)
        self.assertEqual(reviews, {})
        revised, unscored = discover.detector_entries(self.library, self.hits, reviews)
        self.assertEqual((revised["rating"], revised["judge"]), ("GOOD", None))
        self.assertEqual({key: unscored[key] for key in ("rating", "precision", "recall", "n_items", "n_flagged", "judge")},
                         {"rating": None, "precision": None, "recall": None, "n_items": 0, "n_flagged": 0, "judge": None})

    @unittest.skipUnless(POSIX, "AutoFA 的配置加载器依赖 fcntl")
    def test_run_config_is_an_autofa_discovery_config(self):
        from autofa.run_spec import load_run_spec
        with tempfile.TemporaryDirectory() as temp:
            job_dir = Path(temp).resolve() / "job"
            job_dir.mkdir()
            config = Path(temp) / "discover.yaml"
            config.write_text(yaml.safe_dump(discover.run_config(job_dir, 2, "codex")), encoding="utf-8")
            spec = load_run_spec(config)
        self.assertEqual((spec.source.local_folder, spec.config.harness, spec.config.max_rounds, spec.config.model),
                         (job_dir, "codex", 2, None))
        self.assertEqual((spec.execution.publish, spec.execution.require_llm_detectors), (False, False))

    def test_source_analysis_is_the_named_or_latest_finished_discover(self):
        with tempfile.TemporaryDirectory() as temp:
            fa_dir = Path(temp)
            with self.assertRaisesRegex(ValueError, "还没有已完成的 discover 分析"):
                discover.source_analysis(fa_dir, None)
            analysis(fa_dir, "discover-job-20261217-010000", "discover", "done", "2026-12-17T01:30:00+00:00")
            analysis(fa_dir, "discover-job-20261217-020000", "discover", "done", "2026-12-17T02:30:00+00:00")
            analysis(fa_dir, "discover-job-20261217-030000", "discover", "failed", "2026-12-17T03:30:00+00:00")
            analysis(fa_dir, "discover-job-20261217-040000", "discover", "running", None)
            analysis(fa_dir, "detect-job-20261217-050000", "detect", "done", "2026-12-17T05:30:00+00:00")
            self.assertEqual(discover.source_analysis(fa_dir, None)["id"], "discover-job-20261217-020000")
            self.assertEqual(discover.source_analysis(fa_dir, "discover-job-20261217-010000")["autofa_run_dir"],
                             "/runs/discover-job-20261217-010000")
            for refused in ("discover-job-20261217-030000", "detect-job-20261217-050000"):
                with self.assertRaisesRegex(ValueError, "不是已完成的 discover 分析"):
                    discover.source_analysis(fa_dir, refused)
            for missing in ("discover-job-20261217-990000", "../" + fa_dir.name + "/discover-job-20261217-010000"):
                with self.assertRaisesRegex(ValueError, "没有这个分析"):
                    discover.source_analysis(fa_dir, missing)

    @unittest.skipUnless(POSIX, "AutoFA 的数据导入依赖 fcntl")
    def test_detect_reruns_a_discover_library_without_an_agent(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            analysis(root / "fa", "discover-old-20261217-010000", "discover", "done", "2026-12-17T01:30:00+00:00",
                     run_dir=AUTOFA_RUN)
            args = cli.build_parser().parse_args(["detect", "--job", "job"])
            with mock.patch.dict(os.environ, {"AUTOFA_HOME": str(root / "fa" / "autofa")}), \
                    mock.patch.object(runner, "export_trials", export_two_trials), \
                    contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(discover.detect(args, root, None, root / "jobs"), 0)
            (directory,) = (root / "fa").glob("detect-job-*")
            record = json.loads((directory / "analysis.json").read_text(encoding="utf-8"))
            cut_off, gap = json.loads((directory / "detectors.json").read_text(encoding="utf-8"))
            scan_run = Path(record["autofa_run_dir"])
            self.assertTrue((scan_run / "library.json").is_file())
        self.assertEqual((record["mode"], record["status"], record["error"], record["tasks"], record["trials"]),
                         ("detect", "done", None, ["layout"], ["layout__cutoff", "layout__done"]))
        self.assertEqual(scan_run.parent, root / "fa" / "autofa" / "runs")
        self.assertEqual(
            {key: cut_off[key] for key in ("name", "rating", "precision", "recall", "n_items", "n_flagged",
                                           "n_fail_caught", "judge", "hits")},
            {"name": CUT_OFF, "rating": "GOOD", "precision": 1.0, "recall": 1.0, "n_items": 2, "n_flagged": 1,
             "n_fail_caught": 1, "judge": None,
             "hits": [{"trial": "layout__cutoff", "task": "layout", "outcome": "fail"}]})
        self.assertEqual((gap["name"], gap["rating"], gap["n_flagged"], gap["judge"], gap["hits"]),
                         (REQUIREMENT_GAP, "WEAK", 0, None, []))
        self.assertIn(f"{CUT_OFF}：评级 GOOD，命中 1/2（其中失败 1）", output.getvalue())

    @unittest.skipUnless(POSIX, "AutoFA 的数据导入依赖 fcntl")
    def test_scan_finds_the_trial_of_a_task_the_job_ran_once(self):
        """AutoFA names the rollout of a task with one run after the task, not the trial."""
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            analysis(root / "fa", "discover-old-20261217-010000", "discover", "done", "2026-12-17T01:30:00+00:00",
                     run_dir=AUTOFA_RUN)
            args = cli.build_parser().parse_args(["detect", "--job", "job"])
            with mock.patch.dict(os.environ, {"AUTOFA_HOME": str(root / "fa" / "autofa")}), \
                    mock.patch.object(runner, "export_trials", export_with_a_task_run_once), \
                    contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(discover.detect(args, root, None, root / "jobs"), 0)
            (directory,) = (root / "fa").glob("detect-job-*")
            record = json.loads((directory / "analysis.json").read_text(encoding="utf-8"))
            cut_off, _gap = json.loads((directory / "detectors.json").read_text(encoding="utf-8"))
        self.assertEqual((record["status"], record["error"]), ("done", None))
        self.assertNotIn("unmatched_rollouts", record)
        self.assertEqual(cut_off["hits"], [{"trial": "layout__cutoff", "task": "layout", "outcome": "fail"},
                                           {"trial": "solo__cutoff", "task": "solo", "outcome": "fail"}])

    def test_scan_lists_a_rollout_that_is_no_exported_trial_and_keeps_the_rest(self):
        from autofa.core.sandbox import NullLLM

        function = mock.Mock(scores={})
        function.name = "detector"
        items = [{"problem_id": name, "_item_id": f"unknown|unknown|{name}|0", "correct": False}
                 for name in ("terminal-bench/solo", "pair__a", "terminal-bench/gone", "terminal-bench/gone")]
        runtime = mock.Mock()
        runtime.library.functions = [function]
        runtime.dataset.iter_batches.return_value = [items]
        tasks = {"solo__x": "solo", "pair__a": "pair", "pair__b": "pair"}
        rollouts = {"solo__x": "solo__x", "pair__a": "pair__a", "pair__b": "pair__b", "terminal-bench/solo": "solo__x"}
        scored = [(function, item, True, None) for item in items]
        with mock.patch("autofa.mcp.tools_eval._iter_scored_items", return_value=scored) as score, \
                mock.patch("autofa.metrics.association.selected_bucket", return_value="flag"), \
                mock.patch("autofa.metrics.association.matches_selected_bucket", return_value=True), \
                mock.patch("autofa.data.outcomes.discovery_is_correct", return_value=False):
            hits, trials, unmatched = discover.scan(runtime, tasks, rollouts)
        self.assertIsInstance(score.call_args.kwargs["llm"], NullLLM)
        self.assertEqual(hits, {"detector": [{"trial": "solo__x", "task": "solo", "outcome": "fail"},
                                             {"trial": "pair__a", "task": "pair", "outcome": "fail"}]})
        self.assertEqual(trials, {"unknown|unknown|terminal-bench/solo|0": "solo__x", "unknown|unknown|pair__a|0": "pair__a"})
        self.assertEqual(unmatched, ["terminal-bench/gone"])
        record = {}
        with mock.patch.object(discover, "scan", return_value=(hits, trials, unmatched)), \
                mock.patch.object(discover, "trial_tasks"), mock.patch.object(classify, "rollout_trials"), \
                contextlib.redirect_stderr(io.StringIO()) as warning:
            self.assertEqual(discover.scan_job(runtime, Path("job"), record), (hits, trials))
        self.assertEqual(record, {"unmatched_rollouts": ["terminal-bench/gone"]})
        self.assertIn("terminal-bench/gone", warning.getvalue())
        review = {"claim_hash": "c", "behavior_purity": 1.0, "n_judged": 1, "n_yes": 1, "verdicts": [
            {"item_id": "unknown|unknown|terminal-bench/gone|0", "verdict": "yes", "rationale": "r"}]}
        library = {"functions": [{"name": "detector", "scores": {"claim_hash": "c"}}]}
        with tempfile.TemporaryDirectory() as temp:
            atomic_json(Path(temp) / "behavior_judge" / "detector.verdict.json", review)
            reviews = discover.judge_reviews(Path(temp), library, trials)
        self.assertEqual(reviews["detector"]["verdicts"], [{"trial": None, "verdict": "yes", "rationale": "r"}])

    def test_detect_refuses_a_discover_analysis_whose_library_is_gone(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            analysis(root / "fa", "discover-old-20261217-010000", "discover", "done", "2026-12-17T01:30:00+00:00")
            args = cli.build_parser().parse_args(["detect", "--job", "job"])
            with self.assertRaisesRegex(ValueError, "检测器库已不存在"):
                discover.detect(args, root, None, root / "jobs")
            self.assertEqual([path.name for path in (root / "fa").iterdir()], ["discover-old-20261217-010000"])

    def test_recorded_closes_the_analysis_however_it_ends(self):
        with tempfile.TemporaryDirectory() as temp:
            finished = runner.results_dir(Path(temp), "discover", "job")
            with discover.recorded(finished) as record:
                record["autofa_run_dir"] = "/runs/one"
            closed = json.loads((finished / "analysis.json").read_text(encoding="utf-8"))
            self.assertEqual((closed["status"], closed["error"], closed["autofa_run_dir"], closed["job"]),
                             ("done", None, "/runs/one", "job"))
            self.assertGreaterEqual(closed["finished_at"], closed["started_at"])
            broken = runner.results_dir(Path(temp), "detect", "job")
            with self.assertRaises(KeyboardInterrupt):
                with discover.recorded(broken) as record:
                    record["autofa_run_dir"] = "/runs/two"
                    raise KeyboardInterrupt()
            closed = json.loads((broken / "analysis.json").read_text(encoding="utf-8"))
            self.assertEqual((closed["status"], closed["error"], closed["autofa_run_dir"]),
                             ("failed", "KeyboardInterrupt: ", "/runs/two"))
            self.assertIsNotNone(closed["finished_at"])

    def test_cli_options(self):
        parser = cli.build_parser()
        explore = parser.parse_args(["discover", "--job", "job", "--group", "flaky"])
        self.assertEqual((explore.rounds, explore.workers, explore.group, explore.harness), (3, 1, "flaky", "claude"))
        self.assertEqual(parser.parse_args(["discover", "--job", "job", "--harness", "codex"]).harness, "codex")
        self.assertEqual(parser.parse_args(["detect", "--job", "job"]).source, None)
        self.assertEqual(parser.parse_args(["detect", "--job", "job", "--from", "discover-job-1"]).source, "discover-job-1")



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


DIRECT_DIAGNOSIS = {
    "observed_system_failure": "reward 0",
    "causal_chain": [{"source_type": "other", "event_ref": None, "artifact_ref": None, "claim": "c", "evidence": "e"}],
    "critical_event": {"event_ref": None, "failure": "f", "why_earliest_unrecovered": "w"},
    "counterfactual_edit": {"target_event_ref": None, "minimal_edit": "m", "expected_effect": "x", "support": "unknown"},
    "evidence_support": "insufficient",
}


@unittest.skipUnless(POSIX, "AutoFA 的配置加载器依赖 fcntl")
class FaPeersTest(unittest.TestCase):
    def test_reviewer_compares_peers_before_submitting_through_the_autofa_workflow(self):
        from autofa.taxonomy import agentic_review
        with tempfile.TemporaryDirectory() as temp, mock.patch.dict(os.environ, {"AUTOFA_HOME": f"{temp}/home"}):
            directory = runner.results_dir(Path(temp), "classify", "job")
            exported = export_two_trials("job", None, [], None, store=None, jobs_dir=None, out=directory / "input")
            shutil.rmtree(exported["dir"] / "layout__done")
            export_two_trials("peer", None, [], None, store=None, jobs_dir=None, out=directory / "peers")
            peer = {"agent": "codex", "job": "peer", "trial": "layout__done", "status": "pass"}
            unread = {**peer, "agent": "pi", "trial": "layout__cutoff", "status": "fail"}
            peers.save(directory, [{"trial": "layout__cutoff", "peers": [peer, unread]}])
            run_record.save(directory, exported["dir"], ["layout__cutoff"])
            work = directory / "autofa"
            work.mkdir()
            config = work / "classify.yaml"
            config.write_text(yaml.safe_dump(classify.autofa_config(exported["dir"], work, 1, 1, "claude")),
                              encoding="utf-8")

            def session(*, review, system_prompt, **_):
                tools = {name: call for name, _, _, call in review.specs()}
                self.assertTrue(system_prompt.endswith(peers.INSTRUCTIONS))
                tools["update_review_status"](
                    task_context_checked=True, outcome_checked=True, recovery_checked=True,
                    counterevidence_checked=True, candidate_leaves=["no_supported_failure"], unresolved_questions=[])
                submission = {"selected_code": "no_supported_failure", "rationale": "codex finished the file",
                              "diagnosis": DIRECT_DIAGNOSIS, "citation_ids": [],
                              "abstention_reason": "insufficient_evidence"}
                with self.assertRaisesRegex(ValueError, "list_peer_traces"):
                    tools["submit_classification"](**submission)
                overview = tools["list_peer_traces"]()["peers"]
                self.assertEqual(overview[0]["run"]["agent_seconds"], 1800)
                with self.assertRaisesRegex(ValueError, "read_run_record"):
                    tools["submit_classification"](**submission)
                tools["read_run_record"]()
                self.assertEqual([(p["peer"], p["result"], p["steps"]) for p in overview],
                                 [("codex", "pass", 3), ("pi", "fail", 2)])
                self.assertIn("Done. The config is written.", tools["read_peer_trace"](peer="codex")["content"])
                self.assertEqual(tools["search_peer_trace"](peer="codex", query="total MISMATCH")["matches"][0]["step"], 1)
                with self.assertRaisesRegex(ValueError, "requires inspected evidence"):
                    tools["submit_classification"](**submission)
                tools["read_evidence"](field="incident")
                tools["submit_classification"](**submission)
                return {"status": "success", "usage": {}}

            with mock.patch.object(agentic_review, "_run_restricted_session", session), \
                    mock.patch.object(agentic_review, "_preflight_harness", return_value=None), \
                    contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(classify.run_autofa(config, "claude"), 0)
            self.assertEqual(classify.write_classifications(directory, exported["dir"], ["layout__cutoff"]), 1)
            row = json.loads((directory / "classifications.jsonl").read_text(encoding="utf-8"))
            self.assertEqual(row["rationale"], "codex finished the file")
            self.assertEqual(row["peers"], [peer])

    def test_reviewer_of_a_timed_out_trial_reads_the_time_limit_before_submitting(self):
        from autofa.taxonomy import agentic_review
        with tempfile.TemporaryDirectory() as temp, mock.patch.dict(os.environ, {"AUTOFA_HOME": f"{temp}/home"}):
            directory = runner.results_dir(Path(temp), "classify", "job")
            exported = export_two_trials("job", None, [], None, store=None, jobs_dir=None, out=directory / "input")
            timed_out, crashed = exported["dir"] / "layout__cutoff", exported["dir"] / "layout__done"
            for trial, exception in ((timed_out, "AgentTimeoutError"), (crashed, "RuntimeError")):
                result = json.loads((trial / "result.json").read_text(encoding="utf-8"))
                atomic_json(trial / "result.json", {**result, "exception_info": {
                    "exception_type": exception, "exception_message": "stopped after 1800 seconds"}})
                (trial / "exception.txt").write_text(exception, encoding="utf-8")
            trials = [timed_out.name, crashed.name]
            for _ in range(2):
                run_record.save(directory, exported["dir"], trials)
                run_record.admit_scored(exported["dir"], trials)
            self.assertTrue((crashed / "exception.txt").is_file())
            work = directory / "autofa"
            work.mkdir()
            config = work / "classify.yaml"
            config.write_text(yaml.safe_dump(classify.autofa_config(exported["dir"], work, 2, 1, "claude")),
                              encoding="utf-8")
            read = []

            def session(*, review, system_prompt, **_):
                tools = {name: call for name, _, _, call in review.specs()}
                self.assertTrue(system_prompt.endswith(run_record.INSTRUCTIONS))
                with self.assertRaisesRegex(ValueError, "read_run_record"):
                    tools["submit_classification"]()
                read.append(tools["read_run_record"]())
                tools["update_review_status"](
                    task_context_checked=True, outcome_checked=True, recovery_checked=True,
                    counterevidence_checked=True, candidate_leaves=["no_supported_failure"], unresolved_questions=[])
                tools["read_evidence"](field="incident")
                tools["submit_classification"](
                    selected_code="no_supported_failure", rationale="cut off at 1800 s", diagnosis=DIRECT_DIAGNOSIS,
                    citation_ids=[], abstention_reason="insufficient_evidence")
                return {"status": "success", "usage": {}}

            with mock.patch.object(agentic_review, "_run_restricted_session", session), \
                    mock.patch.object(agentic_review, "_preflight_harness", return_value=None), \
                    contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(classify.run_autofa(config, "claude"), 0)
            self.assertEqual([(r["ended_by"], r["exception_message"], r["agent_seconds"]) for r in read],
                             [("timeout", "stopped after 1800 seconds", 1800)])

    def test_run_end_separates_limits_from_a_run_that_stopped_by_itself(self):
        rows = [
            ({"stop_reason": "max_turns"}, "max_turns"),
            ({"cause": "limit: output_tokens", "exception": "NonZeroAgentExitCodeError"}, "output_tokens"),
            ({"exception": "ContextLengthExceededError"}, "context_length"),
            ({"status": "timeout", "exception": "AgentTimeoutError"}, "timeout"),
            ({"stop_reason": "teamwork_budget_exhausted"}, "budget"),
            ({"stop_reason": "end_turn", "empty_final": True}, "empty_reply"),
            ({"stop_reason": "end_turn", "empty_final": True,
              "symptoms": ["ended_without_action", "unexecuted_tool_call"]}, "unexecuted_tool_call"),
            ({"stop_reason": "max_turns", "symptoms": ["unexecuted_tool_call"]}, "max_turns"),
            ({"stop_reason": "end_turn"}, "completed"),
            ({"exception": "RuntimeError", "stop_reason": "end_turn"}, "other"),
            ({}, "unrecorded"),
            ({"status": "running"}, None),
        ]
        self.assertEqual([data.run_end({"status": "fail", **row}) for row, _ in rows], [end for _, end in rows])
        self.assertLessEqual({end for _, end in rows if end}, set(run_record.MEANINGS))

    def test_run_record_shows_the_tool_call_lost_in_the_final_reasoning(self):
        def leaked(command, mark="｜DSML｜"):
            return (f'Check the goal first.</think>\n\n<{mark} calls>\n<{mark} invoke name="Bash">\n'
                    f'<{mark} parameter name="command" string="true">{command}</{mark} parameter>')

        def step(number, reasoning, message="", command=None):
            calls = [{"tool_call_id": f"c{number}", "function_name": "Bash", "arguments": {"command": command}}]
            return {"step_id": number, "source": "agent", "message": message, "reasoning_content": reasoning,
                    "tool_calls": calls if command else []}

        recovered = [step(1, leaked("ls")), step(2, "Send it again.", command="ls")]
        lost = {
            "lost": ([*recovered, step(3, leaked("coqtop"))], "Bash"),
            "lost_other_mark": ([*recovered, step(3, leaked("coqtop", "｜｜DSML｜｜"))], "Bash"),
            "lost_without_opening": ([*recovered, step(3, "coqtop < a.v</｜DSML｜ parameter>")], None),
        }
        ended_otherwise = {
            "recovered": [*recovered, step(3, "All goals closed.", "Done.")],
            "reasoning_only": [*recovered, step(3, "Still thinking about")],
            "mentioned": [*recovered, step(3, leaked("coqtop") + "\nThat markup is only an example")],
            "announced": [*recovered, step(3, "", "Let me test this next.")],
            "executed": [*recovered, step(3, leaked("coqtop"), command="coqtop")],
        }
        with tempfile.TemporaryDirectory() as temp:
            def record(name, steps):
                write_trial(Path(temp), name, 0, steps)
                return run_record.describe(Path(temp) / name)

            for name, (steps, tool) in lost.items():
                with self.subTest(name):
                    found = record(name, steps)
                    self.assertEqual((found["ended_by"], found["unexecuted_tool_call"]["tool"]),
                                     ("unexecuted_tool_call", tool))
                    self.assertIn("coqtop", found["unexecuted_tool_call"]["text"])
            for name, steps in ended_otherwise.items():
                with self.subTest(name):
                    found = record(name, steps)
                    self.assertNotEqual(found["ended_by"], "unexecuted_tool_call")
                    self.assertIsNone(found["unexecuted_tool_call"])

    def test_long_peer_traces_are_paged_without_losing_steps(self):
        traces = peers.PeerTraces(Path(), [{"agent": "pi"}])
        traces.details["pi"] = {"rendered": [f"[{i}]" + "x" * 9000 for i in range(5)]}
        seen, start = [], 0
        while start is not None:
            page = traces.read("pi", start)
            self.assertLessEqual(len(page["content"]), peers.PAGE_CHARACTERS)
            seen.extend(part[:3] for part in page["content"].split("\n\n"))
            start = page["next_start"]
        self.assertEqual(seen, [f"[{i}]" for i in range(5)])
        with self.assertRaisesRegex(ValueError, "unknown peer"):
            traces.read("codex")

    def test_peers_are_exported_outside_the_classified_job(self):
        peer = {"agent": "pi", "job": "peer", "trial": "t__9", "status": "pass"}
        rows = [{"trial": trial, "task": "t", "code": "wait", "peers": [peer]} for trial in ("t__1", "t__2")]
        with tempfile.TemporaryDirectory() as temp, mock.patch.object(batch, "materialize") as materialize:
            batch.export_peers(None, Path(temp), rows)
            materialize.assert_called_once_with(None, Path(temp) / "peers", "peer", [{**peer, "task": "t"}])
            self.assertEqual(peers.load(Path(temp)), {"t__1": [peer], "t__2": [peer]})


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
        trial_of = {"cad__a": "cad__a", "cad__b": "cad__b", "other__c": "other__c"}
        rows = classify.convert(records, trial_of, {"cad__a": "cad", "cad__b": "cad", "cad__z": "cad"}, {"cad__a": {23: 8}})
        self.assertEqual(rows, [
            {"trial": "cad__a", "task": "cad", "code": "RSN-UAI", "abstained": False, "abstention_reason": None,
             "causal_chain": ["assumed the oracle is forward", "hidden tests disagree"], "critical_step": 8,
             "counterfactual": "check both paths", "rationale": "cad__a rationale",
             "citations": [{"step": 8, "artifact": None, "quote": "verifier likely calls forward"},
                           {"step": None, "artifact": "ctrf.json", "quote": "4 of 5 tests failed"}], "peers": []},
            {"trial": "cad__b", "task": "cad", "code": None, "abstained": True,
             "abstention_reason": "insufficient_evidence", "causal_chain": [], "critical_step": None,
             "counterfactual": None, "rationale": "cad__b rationale", "citations": [], "peers": []},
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

    def test_each_result_is_readable_while_the_engine_is_still_running(self):
        with tempfile.TemporaryDirectory() as temp, mock.patch.object(classify, "RESULT_POLL_S", 0.02):
            directory = Path(temp)
            (directory / "autofa").mkdir()
            for trial in ("cad__a", "cad__b"):
                (directory / "input" / "job" / trial).mkdir(parents=True)
                (directory / "input" / "job" / trial / "result.json").write_text("{}", encoding="utf-8")
            engine = (
                "import sys, time\n"
                "from pathlib import Path\n"
                "root, first, second = Path(sys.argv[1]), sys.argv[2], sys.argv[3]\n"
                "with (root / 'autofa' / 'classifications.jsonl').open('a') as out:\n"
                "    print(first, file=out, flush=True)\n"
                "    deadline = time.monotonic() + 20\n"
                "    shown = root / 'classifications.jsonl'\n"
                "    while not (shown.exists() and 'cad__a' in shown.read_text()):\n"
                "        if time.monotonic() > deadline: sys.exit(3)\n"
                "        time.sleep(0.02)\n"
                "    print(second, file=out)\n")
            command = [sys.executable, "-c", engine, temp, *(json.dumps(record(t)) for t in ("cad__a", "cad__b"))]
            job_dir = directory / "input" / "job"
            self.assertEqual(classify.classify_live(command, directory, job_dir, ["cad__a", "cad__b"]), 0)
            self.assertEqual(classify.write_classifications(directory, job_dir, ["cad__a", "cad__b"]), 2)

    def test_maps_rollout_ids_back_to_trials(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            job = directory / "input" / "job"
            for trial, task in (("dna__a", "dna"), ("cad__a", "cad"), ("cad__b", "cad")):
                (job / trial).mkdir(parents=True)
                (job / trial / "result.json").write_text(json.dumps({"task_name": f"terminal-bench/{task}"}),
                                                         encoding="utf-8")
            self.assertEqual(classify.rollout_trials(job), {
                "cad__a": "cad__a", "cad__b": "cad__b", "dna__a": "dna__a", "terminal-bench/dna": "dna__a"})
            cache = directory / "autofa" / "evidence" / "ab"
            cache.mkdir(parents=True)
            (cache / "ab.json").write_text(json.dumps({"task_id": "terminal-bench/dna", "artifact_source": {"trace": {
                "steps": [{"metadata": {"event_idx": 23, "source_event_id": "8"}}]}}}), encoding="utf-8")
            (directory / "autofa" / "classifications.jsonl").write_text("".join(
                json.dumps(record(trial, diagnosis=DIAGNOSIS)) + "\n" for trial in ("terminal-bench/dna", "cad__b")),
                encoding="utf-8")
            self.assertEqual(classify.write_classifications(directory, job, ["dna__a", "cad__a", "cad__b"]), 2)
            rows = [json.loads(line) for line in (directory / "classifications.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertEqual([(row["trial"], row["task"], row["critical_step"]) for row in rows],
                             [("dna__a", "dna", 8), ("cad__b", "cad", None)])

    def test_autofa_config_runs_agentic_first_pass_only(self):
        config = classify.autofa_config(Path("/in/job"), Path("/out"), 3, 1, "codex")
        run = config["taxonomy"]["runs"][0]
        self.assertEqual((run["first_pass"], run["second_pass"]), ("agentic", "off"))
        self.assertEqual((run["judges"][0]["name"], run["judges"][0]["harness"]), ("codex-agentic-v1", "codex"))
        self.assertEqual((config["selection"]["per_run"], run["judges"][0]["workers"]), (3, 1))
        self.assertEqual(cli.build_parser().parse_args(["classify", "--job", "job"]).limit, 20)


if __name__ == "__main__":
    unittest.main()
