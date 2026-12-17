import base64
import json
import os
import ssl
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from unittest.mock import patch

from bench.harbor import suites
from bench.harbor.adapters.graders.swe_atlas_aa_grader import grade, vote
from bench.harbor.profiling import StaticCredential, TimingRelay
from bench.harbor.suites import artificial_analysis as aa
from bench.tests.http_fixture import BoundedThreadingHTTPServer as ThreadingHTTPServer


class UpstreamBenchTest(unittest.TestCase):
    def test_sync_publishes_only_after_all_pages_validate(self):
        with tempfile.TemporaryDirectory() as directory:
            sync = aa.LeaderboardSync(Path(directory))
            self.assertEqual(sync.board()["status"], "unconfigured")
            sync.key_file.write_text("example")

            def page(key, n):
                return {"coding_agent_index_version": "2.1", "pagination": {"page": n, "total_pages": 2},
                        "data": [{"id": str(n), "agent": {"name": "test"}, "model_label": str(n)}]}

            with patch.object(aa, "_api_page", side_effect=page) as fetch:
                sync.refresh()
                self.assertEqual(fetch.call_count, 2)
            saved = sync.cache.read_bytes()
            self.assertEqual(len(sync.board()["rows"]), 2)
            with patch.object(aa, "_api_page", side_effect=[page("", 1), page("", 1)]), self.assertRaises(ValueError):
                sync.refresh()
            self.assertEqual(sync.cache.read_bytes(), saved)
            self.assertNotIn("example", saved.decode())

    def test_registry_task_selection_and_default_judge(self):
        suite = suites.get("terminal-bench-4.1")
        ctx = suites.Context({}, Path("."))
        self.assertEqual(suites.harbor_dataset_args(suite, ctx), ["-d", "terminal-bench/terminal-bench@4.1.0"])
        tasks = suites.validate_tasks(suite, ctx, ["coq-block-bound"])
        self.assertEqual(suites.task_filters(suite, tasks), ["terminal-bench/coq-block-bound"])
        self.assertEqual(suites.infer(suite.dataset), suite.id)
        with self.assertRaises(ValueError):
            suites.validate_tasks(suite, ctx, ["*"])
        atlas = suites.get("swe-atlas-qna-aa")
        self.assertEqual(suites.judge(atlas, {}, imported_model="other")["model"], "gpt-6-luna")
        custom = suites.judge(atlas, {"judges": {atlas.id: {"model": "other"}}})
        self.assertTrue(suites.routed_judge_label(custom)["custom_judge"])

    def test_five_judge_votes_and_negative_polarity(self):
        spec = {"prompt": "Q", "rubric": [
            {"id": "pos", "title": "1.2: x", "annotations": {"type": "positive hli verifier"}},
            {"id": "neg", "title": "2: y", "annotations": {"type": "negative hli verifier"}}],
            "judge": {"model_id": "openai/gpt-6-luna", "max_completion_tokens": 16384, "reasoning_effort": "xhigh",
                      "votes_per_criterion": 5, "max_retries": 0, "system_prompt": "grade", "response_format": {},
                      "user_prompt_template": "{problem_statement} {model_answer} {answer_date} {title}"}}
        votes = iter([True, True, True, False, False, True, True, False, False, False])

        def cast(request):
            self.assertIn("2026-12-09", request["messages"][1]["content"])
            self.assertEqual(request["reasoning_effort"], "xhigh")
            return next(votes)

        score, ballots = grade(spec, "gpt-6-luna", "answer", "2026-12-09", cast)
        self.assertEqual(score, 1)
        self.assertEqual([len(v) for v in ballots.values()], [5, 5])
        self.assertEqual(grade(spec, "gpt-6-luna", "answer", "today", lambda _: True)[0], 0)
        requests = []
        grade(spec, "other", "answer", "today", lambda r: requests.append(r) or True)
        self.assertEqual([r["model"] for r in requests], ["other"] * 10)
        self.assertNotIn("reasoning_effort", requests[0])

    def test_swe_atlas_dockerfile_clears_base_image_entrypoint(self):
        import json
        from bench.harbor.adapters import swe_atlas_aa as atlas

        row = {
            "task_id": "6905333b74f22949d97baa25",
            "prompt": "Explain how k6 schedules VUs.",
            "repository_url": "grafana/k6",
            "repository_base_commit": "ddc3b0b1d23c128e34e2792fc9075f9126e32375",
            "docker_image": "ghcr.io/scaleapi/swe-atlas:swe_atlas_QnA_grafana_k6_1.0",
            "category": "Architecture",
            "rubric": "[]",
        }
        payload = json.dumps([[row], {"model_id": "openai/gpt-6-luna"}]).encode("utf-8")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            inputs = {}
            for pin in (atlas.DATA, atlas.CONFIG, atlas.LICENSE, atlas.NOTICE):
                path = root / pin.name
                path.write_text("stub", encoding="utf-8")
                inputs[pin.name] = path
            scratch = root / "out"
            scratch.mkdir()
            with patch.object(atlas.shutil, "which", return_value="/usr/bin/uv"), \
                 patch.object(atlas.subprocess, "check_output", return_value=payload):
                atlas._build(inputs, scratch)
            dockerfile = (scratch / row["task_id"] / "environment" / "Dockerfile").read_text(encoding="utf-8")
            self.assertIn("FROM ghcr.io/scaleapi/swe-atlas:swe_atlas_QnA_grafana_k6_1.0\n", dockerfile)
            self.assertIn("\nENTRYPOINT []\n", dockerfile)

    def test_swe_atlas_vote_trusts_judge_ca_pem_over_tls(self):
        class JudgeUpstream(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length") or "0")
                self.rfile.read(length)
                body = json.dumps({"choices": [{"finish_reason": "stop", "message": {
                    "content": json.dumps({"reason": "ok", "evidence": ["line 1"], "verdict": "YES"})}}]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args):
                pass

        upstream = ThreadingHTTPServer(("127.0.0.1", 0), JudgeUpstream)
        threading.Thread(target=upstream.serve_forever, daemon=True).start()
        self.addCleanup(upstream.server_close)
        self.addCleanup(upstream.shutdown)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            upstream_url = f"http://127.0.0.1:{upstream.server_port}"
            with TimingRelay(upstream_url, StaticCredential("agent-real"), root / "metrics",
                             bind="127.0.0.1", tls=True, token="mcb-agent",
                             judge_token="mcb-judge", judge_credential=StaticCredential("judge-real"),
                             judge_route={"model": "glm-5.3-flash", "upstream": upstream_url,
                                          "auth_header": "Authorization", "auth_prefix": "Bearer "}) as relay:
                ca_pem = relay.ca_path.read_text(encoding="utf-8")
                ca_b64 = base64.b64encode(ca_pem.encode("utf-8")).decode("ascii")
                base_env = {"JUDGE_BASE_URL": relay.url.rstrip("/") + "/bench-judge/v1",
                            "JUDGE_API_KEY": "mcb-judge"}
                with patch.dict(os.environ, base_env, clear=True):
                    with self.assertRaises(ssl.SSLCertVerificationError):
                        vote({"model": "glm-5.3-flash", "messages": []})
                for value in (ca_b64, ca_pem):
                    with patch.dict(os.environ, {**base_env, "JUDGE_CA_PEM": value}, clear=True):
                        self.assertTrue(vote({"model": "glm-5.3-flash", "messages": []}))

    def test_swe_atlas_validate_judge_tasks_requires_current_grader(self):
        from bench.harbor.adapters import swe_atlas_aa as atlas
        with tempfile.TemporaryDirectory() as directory:
            dataset = Path(directory)
            grader = dataset / "sample" / "tests" / "grade.py"
            grader.parent.mkdir(parents=True)
            grader.write_text("# stale grader without JUDGE_CA_PEM\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "重新准备数据集"):
                atlas.validate_judge_tasks(dataset, ["sample"], {"model": atlas.JUDGE["published_model"]})
            grader.write_bytes(atlas.GRADER.read_bytes())
            atlas.validate_judge_tasks(dataset, ["sample"], {"model": atlas.JUDGE["published_model"]})

