"""Rerun with a change: the same tasks of a baseline job on another metacodes
build or other features, and the per-task comparison with the baseline.

The pure parts (target list, task selection, build names, comparison) are
tested directly; queueing goes through the real HTTP -> ProfileManager ->
worker -> fake Harbor path of test_bench_profiles. No provider or Docker calls.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from bench.harbor import cli
from bench.harbor.bench import builds, data, rerun
from bench.harbor.bench.runner import RunManager, atomic_json
from bench.harbor.bench.workbench import Workbench
from bench.harbor.viewer import server
from bench.tests.test_bench_workbench import POSIX, fixture, offline_hugging_face, stop_profiles_and_workers

REPO = 'https://example.com/fork.git'


def summary(passed, valid, invalid=0, running=0):
    return {'trials': valid + invalid + running, 'valid': valid,
            'counts': {'pass': passed, 'fail': valid - passed, 'invalid': invalid, 'running': running}}


def run_record(name, digest, features, tasks, **extra):
    return {'name': name, 'status': 'finished', 'suite': 'terminal-bench-4.1', 'model': 'metask/m',
            'executor': 'node', 'attempts': 2, 'tasks': tasks, 'features': features,
            'metacodes': {'label': 'dev ' + digest, 'commit': digest, 'digest': digest, 'executable': 'metacodes-runner'},
            **extra}


class TargetListTest(unittest.TestCase):
    def test_a_pr_target_block_names_tasks_per_suite(self):
        text = ('targets:\n'
                '  - terminal-bench-4.1: distributed-dedup, heat-pump-warranty\n'
                '  # a comment\n'
                '  swe-bench-pro: a-task b-task   # trailing\n'
                '\n'
                'terminal-bench-4.1: heat-pump-warranty ks-solver-cpp\n')
        self.assertEqual(rerun.parse_targets(text), {
            'terminal-bench-4.1': ['distributed-dedup', 'heat-pump-warranty', 'ks-solver-cpp'],
            'swe-bench-pro': ['a-task', 'b-task']})
        self.assertEqual(rerun.target_tasks(text, 'swe-bench-pro'), ['a-task', 'b-task'])
        self.assertEqual(rerun.target_tasks('targets: terminal-bench-4.1: distributed-dedup', 'terminal-bench-4.1'),
                         ['distributed-dedup'])

    def test_the_bench_targets_section_of_a_pr_can_be_given_as_it_is(self):
        body = ('## Evidence\n\n- `zig build`: ok\n\n## Bench targets\n\n'
                '<!-- 可选: 只有由评测失败引出的改动才填 -->\n\n'
                '- targets: `terminal-bench-4.1`: `distributed-dedup`, `heat-pump-warranty`\n'
                '- targets: `swe-bench-pro`: `a-task`\n'
                '- failure: `premature_stop` — 没验证就交付\n'
                '- baseline: job `bench-20261221-175944-eed9f5`; analysis `none`\n'
                '- switch: `--preview=task_evidence`\n'
                '- rerun: `not yet rerun`\n')
        self.assertEqual(rerun.parse_targets(body), {
            'terminal-bench-4.1': ['distributed-dedup', 'heat-pump-warranty'], 'swe-bench-pro': ['a-task']})
        self.assertEqual(rerun.target_tasks(body, 'terminal-bench-4.1'), ['distributed-dedup', 'heat-pump-warranty'])
        # The unfilled template names no task.
        with self.assertRaisesRegex(ValueError, '题目名无效'):
            rerun.parse_targets('- targets: `<suite>`: `<task>`, `<task>`\n- failure: `unknown`\n')

    def test_bare_lines_name_tasks_of_the_suite_the_list_is_used_for(self):
        self.assertEqual(rerun.target_tasks('distributed-dedup\nheat-pump-warranty, cad-model\n', 'terminal-bench-4.1'),
                         ['distributed-dedup', 'heat-pump-warranty', 'cad-model'])

    def test_a_list_without_the_suite_or_with_a_bad_name_is_refused(self):
        with self.assertRaisesRegex(ValueError, '没有评测集 terminal-bench-4.1 的题.*swe-bench-pro'):
            rerun.target_tasks('swe-bench-pro: a-task', 'terminal-bench-4.1')
        for text, message in (('', '没有题目'), ('# only a comment', '没有题目'), ('suite:', '没有题目名'),
                              (': task', '缺少评测集'), ('suite: ../etc', '题目名无效'), (None, '必须是文本')):
            with self.assertRaisesRegex(ValueError, message):
                rerun.parse_targets(text)


class SelectionTest(unittest.TestCase):
    def test_counts_are_read_from_rows_or_from_worker_summaries(self):
        rows = [{'task': 'a', 'status': 'pass'}, {'task': 'a', 'status': 'fail'}, {'task': 'a', 'status': 'invalid'},
                {'task': 'b', 'status': 'running'}, {'task': 'b', 'status': 'timeout'}]
        self.assertEqual(rerun.task_counts({'rows': rows}), {
            'a': {'trials': 3, 'valid': 2, 'passed': 1, 'invalid': 1, 'running': 0},
            'b': {'trials': 2, 'valid': 1, 'passed': 0, 'invalid': 0, 'running': 1}})
        self.assertEqual(rerun.task_counts({'task_summaries': {'a': summary(1, 2, invalid=1)}}),
                         {'a': {'trials': 3, 'valid': 2, 'passed': 1, 'invalid': 1, 'running': 0}})
        self.assertEqual(rerun.task_counts(None), {})

    def test_default_selection_takes_tasks_with_a_valid_attempt_that_did_not_pass(self):
        counts = rerun.task_counts({'task_summaries': {
            'all-pass': summary(2, 2), 'flaky': summary(1, 2), 'unsolved': summary(0, 2),
            'only-invalid': summary(0, 0, invalid=2)}})
        tasks = ['all-pass', 'flaky', 'unsolved', 'only-invalid', 'never-ran']
        self.assertEqual(rerun.select_tasks(tasks, counts), ['flaky', 'unsolved'])
        self.assertEqual(rerun.select_tasks(tasks, counts, 'unsolved'), ['unsolved'])
        self.assertEqual(rerun.select_tasks(tasks, counts, 'all'), tasks)
        with self.assertRaisesRegex(ValueError, 'select 只能是'):
            rerun.select_tasks(tasks, counts, 'improved')


class BuildNameTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def unit(self, commit, built_at):
        unit = builds.unit_path(self.root, commit)
        (unit / 'bin').mkdir(parents=True)
        (unit / 'bin' / 'metacodes-runner').write_bytes(b'fake')
        atomic_json(unit / 'manifest.json', {'target': {'os': 'linux'}, 'source': {'commit': commit}})
        atomic_json(unit.parent / (unit.name + '.json'),
                    {'ref': 'main', 'commit': commit, 'version': '0.0.0-dev', 'built_at': built_at,
                     'committed_at': '2026-12-01T00:00:00Z', 'source_id': builds.source_id(REPO),
                     'trust_policy': builds.TRUST_POLICY})
        return {'id': unit.name, 'path': str(unit), 'commit': commit, 'downloaded': True, 'kind': 'build',
                'executable': 'metacodes-runner', 'label': 'git ' + commit[:8]}

    def test_a_build_is_named_by_id_by_commit_prefix_or_as_the_newest(self):
        old, new = self.unit('a' * 40, '2026-12-20T00:00:00Z'), self.unit('ab' + 'c' * 38, '2026-12-23T00:00:00Z')
        dev = {'id': 'bundle', 'path': str(self.root / 'bundle'), 'commit': '80ca520bf720', 'downloaded': True,
               'kind': 'build', 'label': 'dev 80ca520bf720'}
        release = {'id': 'metacodes-9.9.9', 'path': str(self.root / 'none'), 'commit': None, 'downloaded': False,
                   'kind': 'release', 'label': '9.9.9'}
        choices = [dev, release, old, new]
        with patch.object(builds, 'check_bundle', return_value={}), \
                patch.object(builds, 'resolve_executable', side_effect=lambda value=None: value or 'metacodes-runner'):
            self.assertIs(rerun.pick_build(choices, rerun.NEWEST), new)
        self.assertIs(rerun.pick_build(choices, old['id']), old)
        self.assertIs(rerun.pick_build(choices, 'metacodes-9.9.9'), release)
        self.assertIs(rerun.pick_build(choices, 'abccccc'), new)
        self.assertIs(rerun.pick_build(choices, 'AAAAAAAA'), old)
        # The configured dev bundle stores a 12-digit commit; a full one still finds it.
        self.assertIs(rerun.pick_build(choices, '80ca520bf720' + '0' * 28), dev)
        with self.assertRaisesRegex(ValueError, 'bench build --ref 89b90e0cab36'):
            rerun.pick_build(choices, '89b90e0cab36')
        with self.assertRaisesRegex(ValueError, '还没有用 bench build'):
            rerun.pick_build([dev, release], rerun.NEWEST)
        with self.assertRaisesRegex(ValueError, '没有 metacodes 版本 main'):
            rerun.pick_build(choices, 'main')
        ambiguous = [old, dict(old, id='other')]
        with self.assertRaisesRegex(ValueError, '对应多个'):
            rerun.pick_build(ambiguous, 'aaaaaaa')
        with self.assertRaisesRegex(ValueError, 'build 必须是'):
            rerun.pick_build(choices, 7)


class ComparisonTest(unittest.TestCase):
    def test_a_rerun_on_the_baseline_bundle_and_features_is_named_as_measuring_nothing(self):
        # The shape of the run that motivated this: the "rerun" was queued
        # from the baseline's own profile item, so it ran the same frozen bundle.
        features = ['verification_final_gate', 'stall_gate']
        before = run_record('bench-base', '8443347e67e70408', features, ['a', 'b', 'c'], status='cancelled', attempts=4)
        after = run_record('bench-again', '8443347e67e70408', features, ['a', 'b'])
        self.assertIn('测不出任何改动', rerun.identical_problem(
            rerun.build_side(before), '8443347e67e70408', 'metacodes-runner', list(reversed(features)), 'dev 80ca'))
        self.assertIsNone(rerun.identical_problem(rerun.build_side(before), '89b90e0cab36aaaa', 'metacodes-runner', features))
        self.assertIsNone(rerun.identical_problem(rerun.build_side(before), '8443347e67e70408', 'metacodes-runner',
                                                  features + ['execute_code']))
        value = rerun.comparison(before, {'task_summaries': {'a': summary(0, 2), 'b': summary(1, 2), 'c': summary(2, 2)}},
                                 after, {'task_summaries': {'a': summary(1, 2), 'b': summary(1, 1, invalid=1)}}, linked=False)
        self.assertEqual((value['same_build'], value['same_features'], value['linked']), (True, True, False))
        self.assertIn('测不出任何改动', value['notes'][0])
        self.assertEqual(value['baseline_job'], 'bench-base')
        self.assertEqual(value['baseline']['metacodes']['commit'], '8443347e67e70408')

    def test_tasks_are_compared_by_counts_without_rates_or_verdicts(self):
        before = run_record('bench-base', 'old', ['stall_gate'], ['a', 'b', 'c'], attempts=4)
        after = run_record('bench-new', 'new', ['stall_gate', 'execute_code'], ['a', 'b', 'x'], baseline_job='bench-base')
        value = rerun.comparison(
            before, {'task_summaries': {'a': summary(1, 2), 'b': summary(0, 2), 'c': summary(2, 2)}},
            after, {'rows': [{'task': 'a', 'status': 'pass'}] * 3 + [{'task': 'a', 'status': 'fail'},
                                                                     {'task': 'b', 'status': 'invalid'},
                                                                     {'task': 'x', 'status': 'pass'}]}, linked=True)
        self.assertEqual((value['same_build'], value['same_features']), (False, False))
        self.assertEqual((value['features_added'], value['features_removed']), (['execute_code'], []))
        by_task = {entry['task']: entry for entry in value['tasks']}
        self.assertEqual(list(by_task), ['a', 'b', 'x'])
        self.assertEqual((by_task['a']['baseline']['passed'], by_task['a']['baseline']['valid']), (1, 2))
        self.assertEqual((by_task['a']['rerun']['passed'], by_task['a']['rerun']['valid']), (3, 4))
        self.assertEqual(by_task['b']['rerun'], {'trials': 1, 'valid': 0, 'passed': 0, 'invalid': 1, 'running': 0})
        self.assertIsNone(by_task['x']['baseline'])
        self.assertEqual((value['totals']['tasks'], value['totals']['tasks_compared']), (3, 2))
        self.assertEqual((value['totals']['baseline']['passed'], value['totals']['baseline']['valid']), (1, 4))
        self.assertEqual((value['totals']['rerun']['passed'], value['totals']['rerun']['valid']), (3, 4))
        text = json.dumps(value, ensure_ascii=False)
        for word in ('rate', 'improved', 'regressed', '提升', '退步', '%'):
            self.assertNotIn(word, text)
        self.assertTrue(any('1 道题在基线作业里没有结果' in note for note in value['notes']))
        self.assertTrue(any('不能据此下结论' in note for note in value['notes']))

    def test_a_record_without_a_digest_cannot_confirm_the_builds_differ(self):
        before = run_record('bench-base', 'old', [], ['a'])
        before['metacodes'].pop('digest')
        after = run_record('bench-new', 'new', [], ['a'], model='metask/other')
        value = rerun.comparison(before, None, after, None, linked=False)
        self.assertIsNone(value['same_build'])
        self.assertIsNone(rerun.identical_problem(rerun.build_side(before), 'new', 'metacodes-runner', []))
        self.assertTrue(any('无法确认' in note for note in value['notes']))
        self.assertTrue(any('模型不同' in note for note in value['notes']))


@unittest.skipUnless(POSIX, 'fake executable and worker signal test are POSIX')
class ChangeRerunTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.config, binary_dir = fixture(self.root)
        offline_hugging_face(self)
        self.env = patch.dict(os.environ, {'PATH': str(binary_dir) + os.pathsep + os.environ.get('PATH', ''),
                                          'TOKENJOY_API_KEY': 'private-test-value'})
        self.env.start()
        self.addCleanup(self.env.stop)
        atomic_json(self.config, {**json.loads(self.config.read_text()), 'source_repo': REPO})
        self.manager = RunManager(self.root / 'jobs', self.config)
        self.workbench = Workbench(data.Library([self.manager.jobs_dir]), self.manager)
        self.http = server.make_server(self.workbench, '127.0.0.1', 0)
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.addCleanup(self.http.server_close)
        self.addCleanup(self.http.shutdown)
        self.addCleanup(stop_profiles_and_workers, self.manager)
        self.url = f'http://127.0.0.1:{self.http.server_address[1]}/'
        self.client = cli.Client(self.url)

    def wait_profile(self, profile, timeout=30):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.manager.profiles.advance()
            record = self.manager.profiles.get(profile)
            if record['status'] in ('finished', 'cancelled'):
                return record
            time.sleep(.1)
        raise AssertionError('profile did not finish: ' + json.dumps(record))

    def git_unit(self, commit):
        unit = builds.unit_path(self.root, commit)
        shutil.copytree(self.root / 'bundle', unit)
        atomic_json(unit / 'manifest.json', {'target': {'os': 'linux'}, 'source': {'commit': commit, 'dirty': False}})
        atomic_json(unit.parent / (unit.name + '.json'),
                    {'ref': 'main', 'commit': commit, 'version': '0.0.0-dev', 'built_at': '2026-12-23T00:00:00Z',
                     'source_id': builds.source_id(REPO), 'trust_policy': builds.TRUST_POLICY})
        return unit.name

    def baseline(self, features=()):
        created = self.client.request('api/profiles/run', {
            'model': 'tokenjoy/test-model', 'attempts': 1, 'features': list(features),
            'items': [{'suite': 'terminal-bench-2.1', 'tasks': ['fix-git']}]})
        record = self.wait_profile(created['id'])
        self.assertEqual(record['items'][0]['status'], 'finished', record)
        return record, record['items'][0]['run']

    def run_of(self, name):
        return next(r for r in self.manager.runs() if r['name'] == name)

    def test_a_change_rerun_runs_the_baseline_tasks_on_another_build_and_is_compared(self):
        record, base = self.baseline(['verification_final_gate'])
        # The fake Harbor passes every task, so nothing is selected by default...
        with self.assertRaisesRegex(ValueError, '没有符合条件的题'):
            self.client.request('api/job/rerun-change', {'baseline': base})
        # ...and without another build or other features nothing would be measured.
        for request in ({'select': 'all'}, {'tasks': ['fix-git'], 'build': 'bundle'},
                        {'targets': 'terminal-bench-2.1: fix-git', 'features': ['verification_final_gate']}):
            with self.assertRaisesRegex(ValueError, '完全相同.*测不出任何改动'):
                self.client.request('api/job/rerun-change', {'baseline': base, **request})
        self.assertEqual(len(self.manager.profiles.get(record['id'])['items']), 1)
        self.assertEqual(len(self.manager.profiles.records()), 1)

        unit = self.git_unit('c' * 40)
        queued = self.client.request('api/job/rerun-change', {
            'baseline': base, 'build': 'ccccccc', 'targets': 'targets:\n  terminal-bench-2.1: fix-git\n  other-suite: x\n'})
        self.assertNotEqual(queued['profile'], record['id'])
        self.assertEqual((queued['baseline_job'], queued['tasks'], queued['attempts'], queued['not_in_baseline']),
                         (base, ['fix-git'], 1, []))
        self.assertEqual(queued['rerun']['features'], ['verification_final_gate'])
        self.assertEqual(queued['rerun']['metacodes']['commit'], 'c' * 40)
        self.assertNotEqual(queued['rerun']['metacodes']['digest'], queued['baseline']['metacodes']['digest'])
        self.assertEqual(queued['warnings'], [])
        final = self.wait_profile(queued['profile'])
        item = final['items'][0]
        self.assertEqual((item['status'], item['baseline_job'], item['index']), ('finished', base, queued['item_index']))
        self.assertTrue(final['metacodes']['source_bundle'].endswith(unit))
        run = self.run_of(item['run'])
        self.assertEqual((run['baseline_job'], run['profile'], run['features']),
                         (base, queued['profile'], ['verification_final_gate']))
        self.assertNotIn('baseline_job', self.run_of(base))
        spec = json.loads((self.manager.records / (run['name'] + '.spec')).read_text())
        self.assertEqual((spec['bundle'], spec['baseline_job']), (final['metacodes']['bundle'], base))

        # The job view names the baseline; the baseline lists its change reruns.
        view = self.client.request('api/job?name=' + run['name'])
        self.assertEqual((view['baseline_job'], view.get('change_reruns'), view['features']),
                         (base, None, ['verification_final_gate']))
        self.assertEqual(self.client.request('api/job?name=' + base)['change_reruns'], [run['name']])
        self.assertNotIn('baseline_job', self.client.request('api/job?name=' + base))
        self.assertEqual(self.client.request('api/profile?id=' + queued['profile'])['items'][0]['baseline_job'], base)

        compared = self.client.request('api/job/compare?name=' + run['name'])
        self.assertEqual((compared['job'], compared['baseline_job'], compared['linked']), (run['name'], base, True))
        self.assertEqual((compared['same_build'], compared['same_features']), (False, True))
        self.assertEqual(compared['baseline']['metacodes']['digest'], record['metacodes']['digest'])
        self.assertEqual(compared['rerun']['metacodes']['digest'], final['metacodes']['digest'])
        passed = {'trials': 1, 'valid': 1, 'passed': 1, 'invalid': 0, 'running': 0}
        self.assertEqual(compared['tasks'], [{'task': 'fix-git', 'baseline': passed, 'rerun': passed}])
        self.assertEqual(compared['totals'], {'tasks': 1, 'tasks_compared': 1, 'baseline': passed, 'rerun': passed})
        with self.assertRaisesRegex(ValueError, '没有记录基线作业'):
            self.client.request('api/job/compare?name=' + base)
        with self.assertRaisesRegex(ValueError, 'no such job'):
            self.client.request('api/job/compare?name=bench-none')
        with self.assertRaisesRegex(ValueError, '不能和自己对比'):
            self.client.request(f'api/job/compare?name={base}&baseline={base}')

        # A plain rerun of the change item stays a change rerun of the same baseline;
        # a plain rerun of the baseline item is still an ordinary job on its own bundle.
        self.client.request('api/profile/item', {'id': queued['profile'], 'index': item['index'], 'action': 'run'})
        again = self.wait_profile(queued['profile'])['items'][0]
        self.assertNotEqual(again['run'], item['run'])
        self.assertEqual(self.run_of(again['run'])['baseline_job'], base)
        self.client.request('api/profile/item', {'id': record['id'], 'index': 0, 'action': 'run'})
        plain = self.run_of(self.wait_profile(record['id'])['items'][0]['run'])
        self.assertNotIn('baseline_job', plain)
        self.assertEqual(plain['metacodes']['digest'], record['metacodes']['digest'])
        self.assertEqual(self.client.request('api/job?name=' + base)['change_reruns'], sorted([run['name'], again['run']]))
        # Two jobs of one bundle can still be put side by side, and are named as such.
        same = self.client.request(f"api/job/compare?name={plain['name']}&baseline={base}")
        self.assertEqual((same['same_build'], same['same_features'], same['linked']), (True, True, False))
        self.assertIn('测不出任何改动', same['notes'][0])

    def test_the_same_build_with_other_features_is_a_change_and_failed_tasks_are_the_default(self):
        record, base = self.baseline()
        trial = self.manager.jobs_dir / base / 'fix-git__fake' / 'result.json'
        result = json.loads(trial.read_text())
        result['verifier_result']['rewards'] = {'reward': 0.0}
        trial.write_text(json.dumps(result), encoding='utf-8')
        self.workbench.library.sync(verify=True)
        queued = self.client.request('api/job/rerun-change', {'baseline': base, 'add_features': ['execute_code'],
                                                              'attempts': 2})
        self.assertEqual((queued['tasks'], queued['attempts']), (['fix-git'], 2))
        self.assertEqual(queued['rerun']['features'], ['execute_code'])
        self.assertEqual(queued['rerun']['metacodes']['digest'], record['metacodes']['digest'])
        self.assertNotEqual(queued['profile'], record['id'])
        final = self.wait_profile(queued['profile'])
        compared = self.client.request('api/job/compare?name=' + final['items'][0]['run'])
        self.assertEqual((compared['same_build'], compared['same_features'], compared['features_added']),
                         (True, False, ['execute_code']))
        task = compared['tasks'][0]
        self.assertEqual((task['baseline']['passed'], task['baseline']['valid']), (0, 1))
        self.assertEqual(task['rerun']['passed'], task['rerun']['valid'])
        self.assertNotIn('测不出任何改动', ''.join(compared['notes']))

    def test_requests_that_cannot_be_a_change_rerun_are_refused(self):
        _, base = self.baseline()
        for request, message in (
                ({}, 'baseline（必填）'),
                ({'baseline': base, 'bundle': 'bundle'}, '只接受'),
                ({'baseline': base, 'tasks': ['fix-git'], 'select': 'all'}, '只能给一个'),
                ({'baseline': 'bench-none', 'tasks': ['fix-git']}, '不存在'),
                ({'baseline': '../x', 'tasks': ['fix-git']}, '基线作业名无效'),
                ({'baseline': base, 'tasks': []}, '非空列表'),
                ({'baseline': base, 'select': 'improved'}, 'select 只能是'),
                ({'baseline': base, 'tasks': ['fix-git'], 'build': '89b90e0cab36'}, 'bench build --ref 89b90e0cab36'),
                ({'baseline': base, 'tasks': ['fix-git'], 'build': 'newest'}, '还没有用 bench build'),
                ({'baseline': base, 'tasks': ['fix-git'], 'features': ['no_such_feature']}, '未知的高级功能'),
                ({'baseline': base, 'tasks': ['no-such-task'], 'add_features': ['execute_code']}, 'terminal-bench|Terminal-Bench'),
                ({'baseline': base, 'targets': 'other-suite: x', 'add_features': ['execute_code']}, '没有评测集 terminal-bench-2.1 的题'),
        ):
            with self.assertRaisesRegex(ValueError, message, msg=str(request)):
                self.client.request('api/job/rerun-change', request)
        self.assertEqual(len(self.manager.profiles.records()), 1)

    def test_the_cli_queues_a_change_rerun_and_prints_the_comparison(self):
        _, base = self.baseline()
        self.git_unit('d' * 40)
        targets = self.root / 'targets.txt'
        targets.write_text('terminal-bench-2.1: fix-git\n', encoding='utf-8')
        state = self.root / 'cli-state'
        common = ['--state-dir', str(state), '--url', self.url]
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(['rerun', *common, '--job', base, '--task', 'fix-git'])
        self.assertEqual(code, 1)
        self.assertIn('测不出任何改动', err.getvalue())
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cli.main(['rerun', *common, '--job', base, '--build', 'newest', '--targets', str(targets), '--json'])
        self.assertEqual(code, 0)
        queued = json.loads(out.getvalue())
        self.assertEqual((queued['baseline_job'], queued['tasks']), (base, ['fix-git']))
        final = self.wait_profile(queued['profile'])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cli.main(['compare', *common, '--job', final['items'][0]['run']])
        self.assertEqual(code, 0)
        shown = out.getvalue()
        self.assertIn('基线 ' + base, shown)
        self.assertIn('commit dddddddddddd', shown)
        self.assertRegex(shown, r'fix-git\s+1/1\s+→\s+1/1')
        self.assertIn('不能据此下结论', shown)
        self.assertNotIn('%', shown)


if __name__ == '__main__':
    unittest.main()
