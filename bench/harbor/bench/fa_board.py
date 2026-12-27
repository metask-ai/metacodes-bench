from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import uuid
from collections import defaultdict

from bench.harbor.bench import data, triage
from bench.harbor.bench.runner import ACTIVE, atomic_json, worker_lock_held
from bench.harbor.store import ingest

TRIAL_FIELDS = ("task", "job", "trial", "attempt_number", "status", "cause", "turns", "tool_calls")
AGENTS = ("claude-code", "codex", "pi", "metacodes")
BASELINE = "metacodes"
HARNESSES = {"claude": "Claude Code", "codex": "Codex"}
LOGIN_COMMANDS = {"claude": "claude auth login", "codex": "codex login"}
ENGINE_CHECK_TIMEOUT_S = 30
UNCODED = ("review", "env")
AWAITING_HUMAN = ("autofa", "claude", "rule", "missing")
# The triage group that makes up the tuning queue: MetaCodes has no passing
# attempt and at least one other agent has one.
QUEUE_GROUP = "others_pass"
PROVIDER_OUTAGES = {
    "provider:rate_limit",
    "provider:overloaded",
    "provider:server_error",
    "provider:connection",
    "provider:stalled",
}


def environment(row):
    if row["status"] != "invalid":
        return None
    reason = data.cause_code("invalid", row.get("cause")) or ""
    if reason in PROVIDER_OUTAGES or reason in {"environment:image_pull", "environment:apt_mirror"}:
        return "EXT-SF"
    if reason.startswith("environment:"):
        return "env"
    return None


def read(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return {}


def revision_path(fa_root, job, trial):
    return fa_root / "revisions" / job / f"{trial}.json"


def apply_revision(row, revision):
    row["revision"] = revision.get("id")
    if revision:
        row["original"] = row.get("finding")
        row["finding"] = revision["finding"]


def decided_code(review, revision):
    decision = review if isinstance(review, dict) else {"code": review, "revision": None}
    return decision["code"] if decision["revision"] == revision else None


def selection(records):
    from bench.harbor.bench.profiles import item_runs

    groups = defaultdict(lambda: defaultdict(list))
    for record in records:
        harness = (record.get("harness") or {}).get("name") or "metacodes"
        if harness not in AGENTS:
            continue
        scopes = defaultdict(list)
        for item in record.get("items", []):
            if not item.get("model"):
                continue
            for suite in [item["suite"], *(item.get("shared_tasks") or {})]:
                scopes[suite, item["model"]].append(item)
        for key, items in scopes.items():
            if any(item_runs(i) for i in items):
                groups[key][harness].append({**record, "items": items})
    return groups


def projected(record, views, key, latest_results):
    latest, _ = latest_results(record, views)
    attempts = []
    for (suite, model, task), (_, name, rows) in latest.items():
        if (suite, model) != key:
            continue
        for row in rows:
            attempts.append({**row, "task": task, "job": row.get("job") or name})
    return attempts


def load_results(workbench, trials):
    index = {(row["job"], row["trial"]): row for row in trials}
    jobs = {job for job, _ in index}
    patterns = []
    for summary in workbench.fa_analyses()["analyses"]:
        job = summary.get("job")
        if job not in jobs:
            continue
        result = workbench.fa_analysis(summary["id"])
        if not result:
            continue
        for finding in result["classifications"]:
            row = index.get((job, finding.get("trial")))
            if row is not None and "finding" not in row:
                row["finding"] = finding
                row["analysis"] = summary["id"]
        for detector in result["detectors"]:
            hits = [
                hit.get("trial")
                for hit in detector.get("hits") or []
                if isinstance(hit, dict) and (job, hit.get("trial")) in index
            ]
            if hits:
                patterns.append(
                    {
                        "job": job,
                        "analysis": summary["id"],
                        "hits": hits,
                        "name": detector.get("name"),
                        "description": detector.get("description"),
                        "mechanism": detector.get("mechanism"),
                        "rating": detector.get("rating"),
                    }
                )
    return patterns


def pass_level(statuses):
    passes = statuses.count("pass")
    if passes == len(statuses):
        return "all"
    return "some" if passes else "none"


def task_priority(levels):
    if levels[BASELINE] == "all":
        return "P3"
    stable_peers = sum(levels[agent] == "all" for agent in AGENTS if agent != BASELINE)
    if stable_peers >= 2:
        return "P0"
    return "P1" if stable_peers else "P2"


def peer_status(statuses):
    """What the other agents' attempts at a task say about it: one of them passed
    (`others_pass`), they ran and none passed (`none_pass`), or none has a valid
    attempt (`no_data`). The first two are the triage groups of the same name."""
    valid = [status for status in statuses if status in data.VALID]
    if "pass" in valid:
        return "others_pass"
    return "none_pass" if valid else "no_data"


def tuning_queue(grades):
    """The tasks to tune MetaCodes on: it never passed and another agent did."""
    return [task for task, grade in grades.items() if grade["group"] == QUEUE_GROUP]


def grade_tasks(trials):
    scored = defaultdict(lambda: {agent: [] for agent in AGENTS})
    attempts = defaultdict(lambda: {agent: [] for agent in AGENTS})
    for row in trials:
        statuses = scored[row["task"]][row["agent"]]
        attempts[row["task"]][row["agent"]].append(row)
        if row["status"] in data.VALID:
            statuses.append(row["status"])
    grades, incomplete = {}, {}
    for task, by_agent in sorted(scored.items()):
        missing = [agent for agent, statuses in by_agent.items() if not statuses]
        if missing:
            incomplete[task] = missing
            continue
        levels = {agent: pass_level(statuses) for agent, statuses in by_agent.items()}
        others = [row for agent, rows in attempts[task].items() if agent != BASELINE for row in rows]
        grades[task] = {
            "priority": task_priority(levels),
            "group": triage.classify(attempts[task][BASELINE], others)["kind"],
            "peer": peer_status([row["status"] for row in others]),
            "agents": {
                agent: {"level": levels[agent], "passes": statuses.count("pass"), "scored": len(statuses)}
                for agent, statuses in by_agent.items()
            },
        }
    return grades, incomplete


def finding_code(finding, taxonomy):
    return finding.get("code") if finding.get("code") in taxonomy else "review"


def classify_row(row, taxonomy, override):
    status = row["status"]
    if status in ("pass", "running"):
        return status, "bench"
    if override in taxonomy or override in UNCODED:
        return override, "manual"
    if row["revision"]:
        return finding_code(row["finding"], taxonomy), "claude"
    rule = environment(row)
    if rule:
        return rule, "rule"
    if "finding" in row:
        return finding_code(row["finding"], taxonomy), "autofa"
    if status == "invalid" and not row.get("turns") and not row.get("tool_calls"):
        return "review", "missing"
    return "wait", "pending"


def reference_traces(trials):
    preference = {"pass": 2, "partial": 1}
    best = defaultdict(dict)
    for row in trials:
        if row["status"] not in data.VALID:
            continue
        current = best[row["task"]].get(row["agent"])
        if current is None or preference.get(row["status"], 0) > preference.get(current["status"], 0):
            best[row["task"]][row["agent"]] = {k: row[k] for k in ("agent", "job", "trial", "status")}
    return best


def engine_problem(config, harness):
    from bench.harbor.fa.runner import subscription_env

    name = HARNESSES[harness]
    try:
        check = subprocess.run(
            [sys.executable, "-m", "bench.harbor.fa.engine", str(config.parent.absolute()), harness],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            env=subscription_env(),
            timeout=ENGINE_CHECK_TIMEOUT_S,
        )
    except subprocess.TimeoutExpired:
        return f"检查 {name} 登录状态超时，请稍后重试"
    if check.returncode == 0:
        return ""
    reason = check.stdout.strip()
    if reason.endswith("not signed in"):
        return f"{name} 未登录。请在运行工作台的机器上执行 {LOGIN_COMMANDS[harness]}，或换一个分析引擎"
    return f"{name} 暂不可用：{reason or check.stderr.strip()[-300:]}"


def classified(plan, rows):
    """The rows of a batch plan to classify: the pending ones, and when the plan
    is limited to the tuning queue only those of its tasks."""
    return [r for r in rows if r["code"] == "wait" and (not plan.get("queue_only") or r.get("queue"))]


def confirmed_jobs(trials, chosen, discover, queue=()):
    if not isinstance(chosen, dict) or not all(isinstance(names, list) for names in chosen.values()):
        raise ValueError("无效的分析范围")
    analysable = {
        (row["job"], row["trial"]): row
        for row in trials
        if row["code"] == "wait" or (discover and row["scannable"])
    }
    references = reference_traces(trials)
    queue = set(queue)
    jobs = {}
    for job, names in chosen.items():
        rows = [analysable.get((job, name)) for name in names if isinstance(name, str)]
        if len(rows) != len(names) or len(set(names)) != len(names) or None in rows:
            raise ValueError("评测数据已变化，请刷新后重新确认")
        jobs[job] = []
        for row in rows:
            peers = [peer for agent, peer in references[row["task"]].items() if agent != row["agent"]]
            jobs[job].append(
                {
                    **{k: row[k] for k in ("trial", "task", "code")},
                    "queue": row["task"] in queue,
                    "peer": peer_status([peer["status"] for peer in peers]),
                    "peers": peers,
                }
            )
    return {job: rows for job, rows in jobs.items() if rows}


class Board:
    def __init__(self, workbench):
        self.wb = workbench
        self.lock = threading.Lock()
        self.session_lock = threading.Lock()
        self.process = None

    @property
    def root(self):
        dirs = self.wb._fa_dirs()
        return dirs[0] if dirs else None

    def status(self):
        if not self.root:
            return {}
        state = self.batch()
        return {**state, "results": self.results(state)}

    def results(self, state):
        found = []
        for analysis in state.get("analyses") or []:
            result = self.wb.fa_analysis(analysis)
            if result:
                job = result["analysis"]["job"]
                found.extend({"job": job, "trial": row["trial"]} for row in result["classifications"])
        return found

    def batch(self):
        state = read(self.root / "batch.json")
        if state.get("running") and not worker_lock_held(self.root, "batch"):
            if self.process is None or self.process.poll() is not None:
                return {**state, "running": False, "error": "分析已中断，可重新分析剩余记录"}
        return state

    def matrix(self, suite=None, model=None, profiles=None):
        from bench.harbor.bench.profiles import ITEM_DONE, item_runs
        from bench.harbor.bench.workbench import latest_results, load_fa_taxonomy, suite_name

        if any(v is not None and not isinstance(v, str) for v in (suite, model)):
            raise ValueError("无效的评测集或模型")
        profiles = profiles or {}
        if not isinstance(profiles, dict):
            raise ValueError("无效的 Profile")
        self.wb.library.maybe_sync()
        groups = selection(self.wb.profile_records())
        options = [
            {"suite": s, "label": suite_name(s), "model": m}
            for s, m in sorted(groups, key=lambda key: (-len(groups[key]), key[0] != "terminal-bench-4.1", key))
        ]
        if not options:
            return {"options": [], "refresh": self.status()}
        key = (suite, model) if suite or model else (options[0]["suite"], options[0]["model"])
        if key not in groups:
            raise ValueError("该评测集或模型已经不存在")
        candidates = groups[key]
        names = {
            name
            for records in candidates.values()
            for profile in records
            for item in profile["items"]
            for name in item_runs(item)
            if ingest.safe_name(name)
        }
        runs = self.wb.result_records()
        stored = self.wb.library.stored_views(sorted(names))
        hidden = self.wb.library.worker_only()
        views = {}
        for name in stored:
            run = runs.get(name) or {}
            if run.get("model") and run["model"] != key[1]:
                continue
            if run.get("result_owner"):
                snapshot = run.get("worker_summary") or {}
                if (
                    snapshot.get("store_id") != self.wb.library.store.identity()
                    or snapshot.get("source") != stored[name][0]
                ):
                    continue
            view = self.wb.job_view(name, runs=runs, stored=stored, hidden=hidden)
            if view:
                views[name] = view
        trials, sources = [], []
        for agent in AGENTS:
            choices = [(projected(record, views, key, latest_results), record) for record in candidates[agent]]
            if not choices:
                continue
            options_for_agent = [
                {"id": rec["id"], "name": rec.get("name") or rec["id"], "tasks": len({r["task"] for r in rows})}
                for rows, rec in choices
            ]
            if profiles.get(agent):
                choices = [pair for pair in choices if pair[1]["id"] == profiles[agent]]
                if not choices:
                    raise ValueError("选中的 Profile 不属于该评测组")
            attempts, record = max(
                choices,
                key=lambda pair: (
                    len({r["task"] for r in pair[0]}),
                    pair[1].get("created_at") or "",
                    pair[1]["id"],
                ),
            )
            complete = bool(attempts) and all(i.get("status") in ITEM_DONE for i in record["items"])
            for r in attempts:
                job = r["job"]
                if (
                    views[job].get("running")
                    or (runs.get(job) or {}).get("status") in ACTIVE
                    or r["status"] == "running"
                ):
                    complete = False
                trials.append({
                    "agent": agent,
                    **{k: r.get(k) for k in TRIAL_FIELDS},
                    "run_end": data.run_end(r),
                    "agent_seconds": (r.get("phases") or {}).get("agent"),
                })
            sources.append(
                {"agent": agent, "profile": record["id"], "complete": complete, "options": options_for_agent}
            )
        grades, incomplete = grade_tasks(trials)
        trials = [r for r in trials if r["task"] in grades]
        patterns = load_results(self.wb, trials)
        taxonomy = load_fa_taxonomy()
        self.label(trials, taxonomy)
        reason = ""
        if not grades:
            reason = "还没有四个 Agent 都跑出有效结果的题目"
        elif not self.wb.can_launch:
            reason = "当前工作台为只读模式"
        elif os.name == "nt":
            reason = "AutoFA 依赖 fcntl，请在 Linux 或 macOS 工作台启动分析"
        elif (
            sys.version_info < (3, 12)
            or self.root.resolve() != (self.wb.manager.config_path.parent / "fa").resolve()
        ):
            reason = "启动分析需要标准工作台目录和 Python 3.12+"
        return {
            "suite": key[0],
            "model": key[1],
            "options": options,
            "sources": sources,
            "trials": trials,
            "grades": grades,
            "queue": tuning_queue(grades),
            "incomplete": incomplete,
            "patterns": patterns,
            "taxonomy": taxonomy,
            "can_edit": self.wb.can_launch,
            "blocked": reason,
            "refresh": self.status(),
        }

    def label(self, trials, taxonomy):
        overrides = read(self.root / "reviews.json") if self.root else {}
        for r in trials:
            apply_revision(r, read(revision_path(self.root, r["job"], r["trial"])) if self.root else {})
            override = decided_code(overrides.get(r["job"], {}).get(r["trial"]), r["revision"])
            r["code"], r["source"] = classify_row(r, taxonomy, override)
            r["needs_review"] = r["source"] in AWAITING_HUMAN
            category = taxonomy.get(r["code"], {}).get("category", r["code"])
            r["scannable"] = (
                category not in ("env", "running")
                and not environment(r)
                and (r["status"] != "invalid" or bool(r["turns"] or r["tool_calls"]))
            )

    def preview(self, job, trial, critical):
        detail = self.wb.trial(job, trial)
        if not detail:
            return None
        steps = detail.get("steps") or []
        index = next((i for i, step in enumerate(steps) if str(step.get("id")) == critical), None)
        start = max(0, len(steps) - 4)
        if index is not None:
            start = min(start, max(0, index - 1))
        result = []
        for step in steps[start : start + 4]:
            parts = [step.get("message")]
            parts.extend(c.get("name") for c in step.get("tool_calls") or [])
            parts.extend(o.get("content") or o.get("text") for o in step.get("observations") or [])
            text = " · ".join(str(part) for part in parts if part)
            result.append({"id": step.get("id"), "source": step.get("source"), "text": text[:501], "step": step})
        return {"steps": result}

    def review(self, payload):
        from bench.harbor.bench.workbench import load_fa_taxonomy

        job, trial, code = (payload.get(k) for k in ("job", "trial", "code"))
        if not self.wb.can_launch or not ingest.safe_name(job) or not ingest.safe_name(trial):
            raise ValueError("无效的作业或 Trace")
        if "code" not in payload or code not in (None, *UNCODED, *load_fa_taxonomy()):
            raise ValueError("未知的 AutoFA 分类")
        detail = self.wb.trial(job, trial)
        if not detail or detail["row"]["status"] in ("pass", "running"):
            raise ValueError("只能复核已结束的失败记录")
        revision = read(revision_path(self.root, job, trial)).get("id")
        if payload.get("revision") != revision:
            raise ValueError("Claude Code 已更新这条归因，请刷新后重新复核")
        with self.lock:
            path = self.root / "reviews.json"
            reviews = read(path)
            items = reviews.setdefault(job, {})
            if code is None:
                items.pop(trial, None)
            else:
                items[trial] = {"code": code, "revision": revision}
            atomic_json(path, reviews)
        return {"ok": True}

    def translate(self, payload):
        from bench.harbor.fa.translate import translate

        return {"translation": translate(self.root / "translations", payload.get("text"),
                                         payload.get("style", "translation"))}

    def continue_in_claude(self, payload):
        board = self.matrix(payload.get("suite"), payload.get("model"), payload.get("profiles"))
        if not board["options"]:
            raise ValueError("评测数据已变化，请刷新后重试")
        if board["blocked"]:
            raise ValueError(board["blocked"])
        chosen = (payload.get("job"), payload.get("trial"))
        row = next((r for r in board["trials"] if (r["job"], r["trial"]) == chosen), None)
        if row is None or row["status"] in ("pass", "running"):
            raise ValueError("只能继续分析已结束的失败记录")
        from bench.harbor.fa.session import prepare

        references = reference_traces(board["trials"])[row["task"]]
        peers = [peer for agent, peer in references.items() if agent != row["agent"]]
        with self.session_lock:
            return {"command": prepare(self.wb.manager.config_path.absolute(), row, peers)}

    def start(self, payload):
        if not self.wb.can_launch:
            raise ValueError("当前工作台为只读模式")
        with self.lock:
            if self.batch().get("running"):
                raise ValueError("已有分析在运行")
            board = self.matrix(payload.get("suite"), payload.get("model"), payload.get("profiles"))
            if not board["options"]:
                raise ValueError("评测数据已变化，请刷新后重新确认")
            if board["blocked"]:
                raise ValueError(board["blocked"])
            discover = payload.get("discover") is True
            harness = payload.get("harness")
            if harness not in HARNESSES:
                raise ValueError("未知的分析引擎")
            queue_only = payload.get("queue_only") is True
            jobs = confirmed_jobs(board["trials"], payload.get("jobs"), discover, board["queue"])
            plan = {"jobs": jobs, "discover": discover, "harness": harness, "queue_only": queue_only}
            total = sum(len(classified(plan, rows)) for rows in jobs.values())
            if not total and not (discover and any(r["code"] != "pass" for rows in jobs.values() for r in rows)):
                raise ValueError("没有待分析的失败 Trace")
            problem = engine_problem(self.wb.manager.config_path, harness)
            if problem:
                raise ValueError(problem)
            batch = uuid.uuid4().hex
            path = self.root / "batches" / batch / "plan.json"
            atomic_json(path, plan)
            state = {
                "id": batch,
                "running": True,
                "stage": "准备分析",
                "suite": board["suite"],
                "model": board["model"],
                "harness": harness,
                "total": total,
                "queue_only": queue_only,
                "analyses": [],
            }
            atomic_json(self.root / "batch.json", state)
            with (path.parent / "worker.log").open("wb") as log:
                self.process = subprocess.Popen(
                    [
                        sys.executable,
                        "-m",
                        "bench.harbor.fa.batch",
                        str(self.wb.manager.config_path.absolute()),
                        batch,
                    ],
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                )
            return {**state, "results": []}

    def queue(self, jobs, discover, harness, suite, model, recheck=None, config=None):
        """Record a batch as the running one. The caller holds `self.lock`."""
        problem = engine_problem(config or self.wb.manager.config_path, harness)
        if problem:
            raise ValueError(problem)
        batch = uuid.uuid4().hex
        plan = {"jobs": jobs, "discover": discover, "harness": harness}
        state = {
            "id": batch,
            "running": True,
            "stage": "准备分析",
            "suite": suite,
            "model": model,
            "harness": harness,
            "total": sum(r["code"] == "wait" for rows in jobs.values() for r in rows),
            "analyses": [],
        }
        if recheck:
            plan["recheck"] = state["recheck"] = recheck
        atomic_json(self.root / "batches" / batch / "plan.json", plan)
        atomic_json(self.root / "batch.json", state)
        return state

    def spawn(self, batch):
        with (self.root / "batches" / batch / "worker.log").open("wb") as log:
            self.process = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "bench.harbor.fa.batch",
                    str(self.wb.manager.config_path.absolute()),
                    batch,
                ],
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )

    def recheck(self, rerun, baseline=None, tasks=None):
        from bench.harbor.fa import recheck

        if not self.root:
            raise ValueError("没有分析目录")
        return recheck.build(self, rerun, baseline, [t for t in (tasks or "").split(",") if t])

    def rechecks(self):
        from bench.harbor.fa import recheck

        return {"rechecks": recheck.listed(self), "refresh": self.status()}

    def recheck_start(self, payload):
        if not self.wb.can_launch:
            raise ValueError("当前工作台为只读模式")
        state = self.recheck_queue(payload)
        self.spawn(state["id"])
        return state

    def recheck_queue(self, payload, config=None):
        """Record the batch that classifies what a rerun's comparison still lacks."""
        from bench.harbor.fa import recheck

        if not self.root:
            raise ValueError("没有分析目录")
        harness = payload.get("harness")
        if harness not in HARNESSES:
            raise ValueError("未知的分析引擎")
        tasks = payload.get("tasks") or []
        if not isinstance(tasks, list):
            raise ValueError("无效的题目范围")
        with self.lock:
            if self.batch().get("running"):
                raise ValueError("已有分析在运行")
            comparison = recheck.build(self, payload.get("job"), payload.get("baseline"), tasks)
            jobs = recheck.plan_jobs(self, comparison, payload.get("fill_baseline") is True)
            if not jobs:
                raise ValueError("没有待归因的失败 Trace")
            scope = {"rerun": comparison["rerun"], "baseline": comparison["baseline"],
                     "tasks": [entry["task"] for entry in comparison["tasks"]]}
            state = self.queue(jobs, False, harness, comparison["suite"], comparison["model"], scope, config)
            recheck.save(self.root, comparison)
            return {**state, "results": []}
