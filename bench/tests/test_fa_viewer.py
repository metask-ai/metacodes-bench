from __future__ import annotations

import json
import shutil
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from pathlib import Path

from bench.harbor.bench import data
from bench.harbor.bench.runner import RunManager
from bench.harbor.bench.workbench import FA_TAXONOMY_PATH, Workbench, load_fa_taxonomy
from bench.harbor.viewer import server

FIXTURES_FA_DIR = Path(__file__).resolve().parent / "fixtures" / "fa"
REPO_ROOT = Path(__file__).resolve().parents[2]

EXPECTED_CODES = frozenset({
    "OWN-IGM", "GRD-REF", "GRD-EQV", "EXT-SF", "EXT-SSD",
    "EXT-RF", "LOC-OF", "LOC-RF",
    "CTX-RE", "TOOL-MT",
    "CTX-ST", "CTX-GD",
    "MEM-MW", "MEM-SS", "MEM-OG", "MEM-RE", "MEM-POL", "MEM-RED", "MEM-MR", "MEM-MF",
    "TOOL-MA", "TOOL-SA", "TOOL-ITS", "TOOL-TH", "TOOL-FN", "TOOL-RF",
    "PEER-DEL", "PEER-COM", "SUB-DEL", "SUB-COM",
    "OWN-OI", "OWN-UI", "OWN-SAT", "OWN-IF", "OWN-UIA", "OWN-SYC", "OWN-DKD", "OWN-VM",
    "OBS-VAL", "OBS-TXT", "OBS-OBJ", "OBS-STR", "OBS-LNK",
    "RSN-CMS", "RSN-SOB", "RSN-UAI", "RSN-INF", "RSN-STM", "RSN-OTH",
    "GRD-SG", "GRD-EA", "3P-IPI", "3P-CS",
})


def _upstream_taxonomy_leaves(path: Path) -> set[str]:
    doc = json.loads(path.read_text(encoding="utf-8"))
    leaves: set[str] = set()

    def walk(node: dict) -> None:
        children = node.get("children") or []
        if not children:
            code = node.get("code") or node.get("id")
            if code:
                leaves.add(str(code))
            return
        for child in children:
            walk(child)

    walk(doc["root"])
    return leaves


def _get_json(port: int, path: str):
    url = f"http://127.0.0.1:{port}{path}"
    try:
        with urllib.request.urlopen(url, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


class TaxonomyZhTests(unittest.TestCase):
    def test_covers_all_53_codes_with_expected_categories_and_layers(self):
        raw = json.loads(FA_TAXONOMY_PATH.read_text(encoding="utf-8"))
        self.assertIsInstance(raw, dict)
        self.assertEqual(len(raw), 53)
        self.assertEqual(set(raw.keys()), EXPECTED_CODES)
        self.assertEqual(load_fa_taxonomy(), raw)

        for code, entry in raw.items():
            self.assertIsInstance(entry, dict, code)
            self.assertTrue(isinstance(entry.get("name_zh"), str) and entry["name_zh"].strip(), code)
            self.assertTrue(isinstance(entry.get("desc_zh"), str) and entry["desc_zh"].strip(), code)
            self.assertIn(entry.get("category"), {"model", "harness", "env"}, code)
            self.assertIn(entry.get("layer"), {"hard", "interface", "model"}, code)

        cat_counts = Counter(entry["category"] for entry in raw.values())
        self.assertEqual(cat_counts, {"model": 23, "harness": 22, "env": 8})

        pair_counts = Counter((entry["category"], entry["layer"]) for entry in raw.values())
        self.assertEqual(
            pair_counts,
            {
                ("model", "model"): 23,
                ("harness", "hard"): 2,
                ("harness", "interface"): 20,
                ("env", "hard"): 5,
                ("env", "interface"): 3,
            },
        )

        for candidate in (
            REPO_ROOT / "third_party" / "autofa" / "src" / "autofa" / "taxonomy" / "versions" / "taxonomy_v1.json",
            Path.home() / "AutoFA" / "src" / "autofa" / "taxonomy" / "versions" / "taxonomy_v1.json",
        ):
            if candidate.is_file():
                self.assertEqual(set(raw.keys()), _upstream_taxonomy_leaves(candidate))


class FaViewerApiTests(unittest.TestCase):
    def _start_server(self, workbench: Workbench):
        httpd = server.make_server(workbench, "127.0.0.1", 0)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        return httpd, httpd.server_address[1]

    def test_read_only_api_lists_and_reads_fixtures_and_blocks_traversal(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            jobs_dir = root / "jobs"
            jobs_dir.mkdir()
            fa_dir = root / "fa"
            shutil.copytree(FIXTURES_FA_DIR, fa_dir)

            other_dir = fa_dir / "classify-other-job-20261217-070000"
            other_dir.mkdir()
            (other_dir / "analysis.json").write_text(
                json.dumps({
                    "schema": "bench-fa-v1",
                    "id": other_dir.name,
                    "mode": "classify",
                    "job": "other-job",
                    "group": "none_pass",
                    "tasks": [],
                    "trials": [],
                    "status": "done",
                    "started_at": "2026-12-17T07:00:00Z",
                    "finished_at": "2026-12-17T07:01:00Z",
                    "error": None,
                    "autofa_run_dir": None,
                }),
                encoding="utf-8",
            )

            outside_dir = root / "secret_analysis"
            outside_dir.mkdir()
            (outside_dir / "analysis.json").write_text(
                json.dumps({"schema": "bench-fa-v1", "id": "secret_analysis", "mode": "discover", "job": "tb2-demo"}),
                encoding="utf-8",
            )
            symlink_entry = fa_dir / "symlink-escape"
            try:
                symlink_entry.symlink_to(outside_dir, target_is_directory=True)
            except OSError:
                symlink_entry = None

            wb = Workbench(data.Library([jobs_dir]))
            httpd, port = self._start_server(wb)
            try:
                status, payload = _get_json(port, "/api/fa/analyses?job=tb2-demo")
                self.assertEqual(status, 200)
                self.assertEqual(payload["job"], "tb2-demo")
                ids = [item["id"] for item in payload["analyses"]]
                self.assertEqual(
                    ids,
                    [
                        "classify-tb2-demo-20261217-061500",
                        "discover-tb2-demo-20261217-055312",
                    ],
                )
                self.assertEqual(payload["analyses"][0]["classification_count"], 5)
                self.assertEqual(payload["analyses"][0]["detector_count"], 0)
                self.assertEqual(payload["analyses"][1]["detector_count"], 2)
                self.assertEqual(payload["analyses"][1]["classification_count"], 0)

                status, empty_payload = _get_json(port, "/api/fa/analyses?job=no-such-job")
                self.assertEqual(status, 200)
                self.assertEqual(empty_payload["analyses"], [])

                status, discover = _get_json(port, "/api/fa/analysis?id=discover-tb2-demo-20261217-055312")
                self.assertEqual(status, 200)
                self.assertEqual(discover["analysis"]["mode"], "discover")
                self.assertEqual(len(discover["detectors"]), 2)
                self.assertEqual(discover["classifications"], [])
                self.assertEqual(len(discover["taxonomy_zh"]), 53)
                self.assertEqual(discover["detectors"][0]["rating"], "GOOD")
                self.assertEqual(discover["detectors"][0]["judge"]["n_yes"], 3)

                status, classify = _get_json(port, "/api/fa/analysis?id=classify-tb2-demo-20261217-061500")
                self.assertEqual(status, 200)
                self.assertEqual(classify["analysis"]["mode"], "classify")
                self.assertEqual(classify["detectors"], [])
                self.assertEqual(len(classify["classifications"]), 5)
                self.assertEqual(sum(1 for c in classify["classifications"] if c.get("abstained")), 1)
                self.assertEqual(len(classify["taxonomy_zh"]), 53)

                bad_ids = [
                    "",
                    "..",
                    "../secret_analysis",
                    "discover-tb2-demo-20261217-055312/../secret_analysis",
                    str(outside_dir),
                    "nonexistent-id",
                ]
                if symlink_entry is not None:
                    bad_ids.append("symlink-escape")
                for bad_id in bad_ids:
                    qs = urllib.parse.urlencode({"id": bad_id})
                    code, _ = _get_json(port, f"/api/fa/analysis?{qs}")
                    self.assertEqual(code, 404, bad_id)
            finally:
                httpd.shutdown()
                httpd.server_close()
                wb.close()

    def test_workbench_discovers_both_bench_fa_and_state_root_fa(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_root = Path(tmp)
            bench_dir = state_root / "bench"
            jobs_dir = bench_dir / "jobs"
            jobs_dir.mkdir(parents=True)
            config = bench_dir / "workbench.json"
            config.write_text("{}", encoding="utf-8")

            shutil.copytree(
                FIXTURES_FA_DIR / "discover-tb2-demo-20261217-055312",
                bench_dir / "fa" / "discover-tb2-demo-20261217-055312",
            )
            shutil.copytree(
                FIXTURES_FA_DIR / "classify-tb2-demo-20261217-061500",
                state_root / "fa" / "classify-tb2-demo-20261217-061500",
            )

            manager = RunManager(jobs_dir, config)
            wb = Workbench(data.Library([jobs_dir]), manager)
            try:
                listed = wb.fa_analyses("tb2-demo")
                self.assertEqual(
                    {item["id"] for item in listed["analyses"]},
                    {
                        "discover-tb2-demo-20261217-055312",
                        "classify-tb2-demo-20261217-061500",
                    },
                )
                self.assertIsNotNone(wb.fa_analysis("discover-tb2-demo-20261217-055312"))
                self.assertIsNotNone(wb.fa_analysis("classify-tb2-demo-20261217-061500"))
            finally:
                wb.close()

    def test_missing_or_partial_result_files_degrade_gracefully(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            jobs_dir = root / "jobs"
            jobs_dir.mkdir()
            fa_dir = root / "fa"
            partial = fa_dir / "classify-demo-20261217-080000"
            partial.mkdir(parents=True)
            (partial / "analysis.json").write_text(
                json.dumps({
                    "schema": "bench-fa-v1",
                    "id": partial.name,
                    "mode": "classify",
                    "job": "demo",
                    "group": "flaky",
                    "tasks": ["t1"],
                    "trials": ["t1__abc"],
                    "status": "running",
                    "started_at": "2026-12-17T08:00:00Z",
                    "finished_at": None,
                    "error": None,
                    "autofa_run_dir": None,
                }),
                encoding="utf-8",
            )
            (partial / "classifications.jsonl").write_text(
                '\n{"trial":"t1__abc","task":"t1","code":"OWN-SAT","abstained":false}\n{broken\n',
                encoding="utf-8",
            )
            (partial / "detectors.json").write_text("{not-a-list}", encoding="utf-8")

            wb = Workbench(data.Library([jobs_dir]), fa_dir=fa_dir)
            try:
                detail = wb.fa_analysis(partial.name)
                self.assertIsNotNone(detail)
                self.assertEqual(detail["detectors"], [])
                self.assertEqual(len(detail["classifications"]), 1)
                self.assertEqual(detail["classifications"][0]["code"], "OWN-SAT")
            finally:
                wb.close()


if __name__ == "__main__":
    unittest.main()
