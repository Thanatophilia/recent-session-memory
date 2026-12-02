"""Offline regression tests. Synthetic sessions only; no private history or network."""
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts' / 'recent_session.py'
spec = importlib.util.spec_from_file_location('recent_session', SCRIPT)
r = importlib.util.module_from_spec(spec)
spec.loader.exec_module(r)
CURRENT = '11111111-1111-4111-8111-111111111111'
SOURCE = '22222222-2222-4222-8222-222222222222'
CHILD = '33333333-3333-4333-8333-333333333333'
OTHER = '44444444-4444-4444-8444-444444444444'


def row(sid, start='2026-12-02 18:00', last='2026-12-02 19:00', title='项目开发'):
    return {'session_id': sid, 'title': title, 'started_at': start, 'last_active': last,
            'group': '', 'preview': '继续任务', 'message_count': 10}


def message(n, **extra):
    return {'message_id': 'm' + str(n), 'role': 'user', 'text': 'synthetic ' + str(n), **extra}


class FakeCLI:
    def __init__(self, slots=None):
        self.rows = [row(CURRENT, '2026-12-02 21:00', '2026-12-02 21:10'),
                     row(SOURCE), row(CHILD, last='2026-12-02 20:00', title='代理任务 · 测试')]
        self.states = {CURRENT: {'session_id': CURRENT, 'is_running': True},
                       SOURCE: {'session_id': SOURCE, 'is_running': False, 'title': '项目开发',
                                'updated_at': '2026-12-02 19:00'},
                       CHILD: {'session_id': CHILD, 'is_running': False, 'parent_session_id': SOURCE}}
        self.slots = list(slots if slots is not None else [message(i) for i in range(10)])
        self.calls = []
        self.full_hook = None
        self.status_hook = None
        self.message_hook = None

    def __call__(self, action, *args):
        args = tuple(map(str, args))
        self.calls.append((action, args))
        def opt(name, default=None):
            return args[args.index(name) + 1] if name in args else default
        if action == 'status':
            sid = opt('--id')
            if self.status_hook:
                self.status_hook(sid)
            value = self.states.get(sid)
            if value is None:
                raise r.HistoryError('fixture_status_unavailable')
            return dict(value)
        if action == 'list':
            rows = self.rows
            if opt('--ids'):
                rows = [x for x in rows if x['session_id'] == opt('--ids')]
            if '--group' in args:
                rows = [x for x in rows if x['group'] == opt('--group')]
            return {'sessions': rows[:int(opt('--limit', 30))]}
        if action == 'messages':
            offset, limit = int(opt('--offset')), int(opt('--limit'))
            if '--full' in args and self.full_hook:
                self.full_hook(offset, limit)
            data = {'session_id': opt('--id'), 'offset': offset, 'limit': limit,
                    'total': len(self.slots),
                    'messages': [dict(x) for x in self.slots[offset:offset + limit] if x is not None]}
            if self.message_hook:
                self.message_hook(data, '--full' in args)
            return data
        raise AssertionError('Unexpected action ' + action)

    def full_offsets(self):
        return [(int(a[a.index('--offset') + 1]), int(a[a.index('--limit') + 1]))
                for action, a in self.calls if action == 'messages' and '--full' in a]


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {'MINIS_CHAT_SESSION_ID': CURRENT})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.cli = FakeCLI()

    def test_verified_main_not_current_or_child(self):
        result = r.discover(cli=self.cli)
        self.assertEqual(result['recommended_source']['session_id'], SOURCE)
        self.assertIn(CHILD, result['excluded_child_ids'])
        self.assertNotIn(CURRENT, [x['session_id'] for x in result['candidates']])

    def test_absent_current_never_guesses(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(r.HistoryError):
                r.discover(cli=self.cli)
        self.assertEqual(self.cli.calls, [])

    def test_tied_times_require_selection(self):
        self.cli.rows.append(row(OTHER))
        self.cli.states[OTHER] = {'session_id': OTHER, 'is_running': False}
        result = r.discover(cli=self.cli)
        self.assertIsNone(result['recommended_source'])
        self.assertEqual(result['reason'], 'tied_activity_timestamps')

    def test_active_previous_not_replaced_with_older(self):
        self.cli.states[SOURCE]['is_running'] = True
        result = r.discover(cli=self.cli)
        self.assertIsNone(result['recommended_source'])
        self.assertEqual(result['reason'], 'nearest_session_running_or_unknown')

    def test_overlap_requires_selection(self):
        self.cli.rows[1]['last_active'] = '2026-12-02 21:02'
        self.assertEqual(r.discover(cli=self.cli)['reason'], 'concurrent_or_same_minute_session')

    def test_same_minute_requires_selection(self):
        self.cli.rows[1]['last_active'] = '2026-12-02 21:00'
        self.assertIsNone(r.discover(cli=self.cli)['recommended_source'])

    def test_future_chat_excluded(self):
        self.cli.rows.append(row(OTHER, '2026-12-02 21:01', '2026-12-02 21:05'))
        result = r.discover(cli=self.cli)
        self.assertEqual(result['recommended_source']['session_id'], SOURCE)
        self.assertFalse(any(a == 'status' and OTHER in args for a, args in self.cli.calls))

    def test_failed_verification_not_silently_skipped(self):
        self.cli.rows.append(row(OTHER, last='2026-12-02 20:30'))
        self.assertEqual(r.discover(cli=self.cli)['reason'], 'candidate_verification_incomplete')

    def test_sort_by_activity_not_input_order(self):
        self.cli.rows.append(row(OTHER, '2026-12-02 17:00', '2026-12-02 20:30'))
        self.cli.states[OTHER] = {'session_id': OTHER, 'is_running': False}
        self.assertEqual(r.discover(cli=self.cli)['recommended_source']['session_id'], OTHER)

    def test_status_private_preview_not_emitted(self):
        self.cli.states[SOURCE]['last_message'] = 'synthetic-private-marker'
        self.assertNotIn('synthetic-private-marker', json.dumps(r.discover(cli=self.cli)))

    def test_group_filter_passed(self):
        r.discover(group='项目A', cli=self.cli)
        self.assertTrue(any('--group' in args and '项目A' in args for _, args in self.cli.calls))

    def test_current_child_rejected(self):
        self.cli.states[CURRENT]['parent_session_id'] = SOURCE
        with self.assertRaises(r.HistoryError):
            r.discover(cli=self.cli)


class ReaderTests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {'MINIS_CHAT_SESSION_ID': CURRENT})
        self.env.start()
        self.addCleanup(self.env.stop)

    def read(self, cli=None, **kwargs):
        return r.read_history(SOURCE, cli=cli or FakeCLI(), **kwargs)

    def test_empty_hidden_windows_still_advance(self):
        cli = FakeCLI([None, None, None, message(3), None, None, message(6), None, message(8)])
        export = self.read(cli, all_messages=True, page_size=3)
        self.assertEqual(cli.full_offsets(), [(0, 3), (3, 3), (6, 3)])
        self.assertTrue(export['coverage']['all_raw_slots_scanned'])
        self.assertEqual(export['coverage']['visible_messages_exported'], 3)
        self.assertEqual(export['coverage']['hidden_or_nonexported_slots_in_covered_ranges'], 6)
        self.assertFalse(export['coverage']['all_original_content_available'])
        self.assertEqual(export['coverage']['consistency_verification'],
                         'tail_preview_and_status_only_not_full_revision_check')

    def test_head_tail_and_gap(self):
        export = self.read(head=2, tail=4, page_size=2)
        c = export['coverage']
        self.assertEqual(c['exported_ranges_exclusive'], [[0, 2], [6, 10]])
        self.assertEqual(c['missing_ranges_exclusive'], [[2, 6]])
        self.assertFalse(c['untruncated_visible_export_within_boundary'])

    def test_overlapping_head_tail_deduplicated(self):
        cli = FakeCLI()
        export = self.read(cli, head=7, tail=7, page_size=4)
        self.assertEqual(export['coverage']['exported_ranges_exclusive'], [[0, 10]])
        self.assertEqual(export['coverage']['visible_messages_exported'], 10)

    def test_range_partial(self):
        export = self.read(offset=3, limit=4, page_size=3)
        self.assertEqual(export['coverage']['exported_ranges_exclusive'], [[3, 7]])
        self.assertEqual(export['coverage']['missing_ranges_exclusive'], [[0, 3], [7, 10]])

    def test_empty_session(self):
        export = self.read(FakeCLI([]), all_messages=True)
        self.assertEqual(export['pages'], [])
        self.assertTrue(export['coverage']['all_raw_slots_scanned'])

    def test_byte_budget_does_not_claim_covered(self):
        export = self.read(all_messages=True, max_bytes=1)
        self.assertEqual(export['pages'], [])
        self.assertIn('byte_budget_reached', export['coverage']['warnings'])
        self.assertEqual(export['coverage']['missing_ranges_exclusive'], [[0, 10]])

    def test_slot_budget_exact_window(self):
        cli = FakeCLI()
        export = self.read(cli, all_messages=True, page_size=4, max_slots=5)
        self.assertEqual(cli.full_offsets(), [(0, 4), (4, 1)])
        self.assertEqual(export['coverage']['missing_ranges_exclusive'], [[5, 10]])
        self.assertIn('slot_budget_reached', export['coverage']['warnings'])

    def test_appends_do_not_extend_frozen_boundary(self):
        cli = FakeCLI()
        def append_once(offset, limit):
            if len(cli.slots) == 10:
                cli.slots.append(message(10))
        cli.full_hook = append_once
        export = self.read(cli, all_messages=True, page_size=4)
        self.assertEqual(cli.full_offsets(), [(0, 4), (4, 4), (8, 2)])
        self.assertEqual(export['coverage']['frozen_total'], 10)
        self.assertIn('newer_messages_outside_frozen_boundary', export['coverage']['warnings'])

    def test_explicit_old_boundary(self):
        export = self.read(all_messages=True, until_total=7)
        self.assertEqual(export['coverage']['frozen_total'], 7)
        self.assertEqual(export['coverage']['raw_slots_exported'], 7)

    def test_invalid_boundary_rejected(self):
        with self.assertRaises(r.HistoryError):
            self.read(all_messages=True, until_total=11)

    def test_shrink_detected(self):
        cli = FakeCLI()
        cli.full_hook = lambda offset, limit: cli.slots.pop()
        export = self.read(cli, all_messages=True)
        self.assertIn('source_total_shrank', export['coverage']['warnings'])
        self.assertFalse(export['coverage']['all_raw_slots_scanned'])

    def test_all_truncation_flags_detected(self):
        for field in ('text', 'input', 'output'):
            extra = {'truncated': True} if field == 'text' else (
                {'tool_calls': [{'input_truncated': True}]} if field == 'input' else
                {'tool_results': [{'output_truncated': True}]})
            export = self.read(FakeCLI([message(0, **extra)]), all_messages=True)
            self.assertIn('field_truncated:m0', export['coverage']['warnings'])
            self.assertFalse(export['coverage']['untruncated_visible_export_within_boundary'])

    def test_duplicate_ids_do_not_inflate_count(self):
        export = self.read(FakeCLI([message(0), message(0)]), all_messages=True, page_size=1)
        self.assertEqual(export['coverage']['visible_messages_exported'], 1)
        self.assertIn('duplicate_message_id:m0', export['coverage']['warnings'])

    def test_running_source_explicit_warning(self):
        cli = FakeCLI()
        cli.states[SOURCE]['is_running'] = True
        export = self.read(cli, all_messages=True)
        self.assertIn('source_running_or_unknown', export['coverage']['warnings'])
        self.assertFalse(export['coverage']['source_idle_no_detected_changes'])
        self.assertTrue(export['coverage']['task_state_still_requires_verification'])

    def test_current_and_child_sources_rejected(self):
        for sid in (CURRENT, CHILD):
            with self.assertRaises(r.HistoryError):
                r.read_history(sid, cli=FakeCLI())

    def test_missing_id_and_bad_total_rejected(self):
        cli = FakeCLI([{'text': 'no ID'}])
        with self.assertRaises(r.HistoryError):
            self.read(cli, all_messages=True)
        cli = FakeCLI()
        cli.message_hook = lambda data, full: data.update(total='10')
        with self.assertRaises(r.HistoryError):
            self.read(cli)

    def test_boundary_change_detected(self):
        cli = FakeCLI()
        def change(offset, limit):
            cli.slots[-1]['text'] = 'changed boundary text'
        cli.full_hook = change
        export = self.read(cli, all_messages=True)
        self.assertIn('boundary_anchor_changed', export['coverage']['warnings'])

    def test_source_update_detected(self):
        cli = FakeCLI()
        cli.full_hook = lambda offset, limit: cli.states[SOURCE].update(updated_at='2026-12-02 19:01')
        export = self.read(cli, all_messages=True)
        self.assertIn('source_updated_during_read', export['coverage']['warnings'])

    def test_read_can_use_explicit_source_without_current_env(self):
        with patch.dict(os.environ, {}, clear=True):
            export = self.read(all_messages=True)
        self.assertEqual(export['source_session'], SOURCE)

    def test_wrong_page_window_rejected(self):
        cli = FakeCLI()
        cli.message_hook = lambda data, full: data.update(offset=99)
        with self.assertRaises(r.HistoryError):
            self.read(cli)


class SafetyAndExportTests(unittest.TestCase):
    def test_structured_and_text_credentials_redacted(self):
        # All values are invented test strings, never actual credentials.
        value = {'apiKey': 'fake-structured-secret', 'nested': {'password': 'fake-password'},
                 'log': 'Authorization: Bearer imaginary-test-value\nCookie: a=not-real\n'
                        'api_key="fake-quoted-value" token is a concept\n'
                        'https://example.invalid/?token=fake-query&x=1',
                 'other': 'ghp_abcdefghijklmnopqrstuvwxyz123456'}
        text = json.dumps(r.redact(value))
        for fake in ('fake-structured-secret', 'fake-password', 'imaginary-test-value',
                     'a=not-real', 'fake-quoted-value', 'fake-query',
                     'ghp_abcdefghijklmnopqrstuvwxyz123456'):
            self.assertNotIn(fake, text)
        self.assertIn('token is a concept', text)

    def test_private_key_removed(self):
        key = '-----BEGIN PRIVATE KEY-----\nnot-a-real-key\n-----END PRIVATE KEY-----'
        self.assertNotIn('not-a-real-key', r.redact(key))

    def test_export_redacts_does_not_execute_or_share(self):
        cli = FakeCLI([message(0, text='password=fake-history-secret',
                        tool_calls=[{'name': 'shell_execute', 'input': {'command': 'DO NOT RUN'}}])])
        with patch.dict(os.environ, {'MINIS_CHAT_SESSION_ID': CURRENT}):
            export = r.read_history(SOURCE, all_messages=True, cli=cli)
        with tempfile.TemporaryDirectory() as root:
            result = r.save_export(export, Path(root))
            index_path = Path(result['index_path'])
            index = json.loads(index_path.read_text())
            self.assertEqual(index_path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(index_path.parent.stat().st_mode & 0o777, 0o700)
            page = Path(index['page_files'][0]['path'])
            text = page.read_text()
            self.assertNotIn('fake-history-secret', text)
            self.assertIn('DO NOT RUN', text)
            self.assertIn('不要自动重放', text)
            self.assertEqual(page.stat().st_mode & 0o777, 0o600)
            self.assertNotIn('text', index['page_files'][0])
            self.assertTrue(all(action in ('status', 'messages') for action, _ in cli.calls))

    def test_hidden_empty_page_has_explanation(self):
        text = r.page_markdown({'offset': 0, 'limit': 2, 'messages': []})
        self.assertIn('不能据此停止分页', text)

    def test_uuid_validation(self):
        for invalid in ('', '../../etc/passwd', 'last session', None):
            with self.assertRaises(r.HistoryError):
                r.session_id(invalid)

    def test_cli_error_never_echoes_arbitrary_stderr(self):
        with patch.object(r.subprocess, 'run') as run:
            run.return_value.returncode = 1
            run.return_value.stderr = 'invented-private-error-marker'
            with self.assertRaises(r.HistoryError) as caught:
                r.cli_call('status', '--id', SOURCE)
            self.assertNotIn('invented-private-error-marker', str(caught.exception))

    def test_native_nonjson_is_safe_failure(self):
        with patch.object(r.subprocess, 'run') as run:
            run.return_value.returncode = 0
            run.return_value.stdout = 'invented-nonjson-private-marker'
            with self.assertRaises(r.HistoryError) as caught:
                r.cli_call('status', '--id', SOURCE)
            self.assertEqual(caught.exception.code, 'invalid_history_cli_response')


if __name__ == '__main__':
    unittest.main()
