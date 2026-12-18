import json
import os
import shutil
import sqlite3
import subprocess
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, redirect_stdout
from datetime import date, datetime
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

import yaml
import dispatch
import schedule_store
import tracker_state


PROJECT = Path(__file__).resolve().parents[1]
NOW = datetime.fromisoformat('2027-03-09T08:30:00-05:00')
SINCE = date(2027, 3, 1)
PHONE = '+12025550123'
TARGET = 'any;-;' + PHONE


class Dispatch(unittest.TestCase):
    def test_reject_duplicate_merge_keys(self):
        with self.assertRaises(ValueError):
            yaml.load('<<: {delivery: true}\n<<: {enabled: true}', Loader=dispatch._UniqueKeysLoader)

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name) / 'household'
        shutil.copytree(PROJECT / 'config.example', self.root)

    def run_window(self, send, recipients=None):
        if recipients is None:
            recipients = ['alex', 'taylor']
        return dispatch.run(self.root, NOW, SINCE, recipients, send)

    def test_rechecks_schedule_and_completions_between_members(self):
        calls = []

        def send(recipient, text):
            calls.append((recipient, text))
            if recipient == 'alex':
                tracker_state.complete(self.root, 'dues', '2027-02-28', 'alex', 'scheduled')
                schedule_store.edit(self.root, 'class', {'name': 'Renamed class'})
            return 'accepted'

        results = self.run_window(send)
        self.assertEqual([r['status'] for r in results], ['accepted', 'accepted'])
        self.assertEqual([r for r, _ in calls], ['alex', 'taylor'])
        self.assertIn('Club dues', calls[0][1])
        self.assertIn('Register for pottery', calls[0][1])
        self.assertNotIn('Club dues', calls[1][1])
        self.assertIn('Renamed class', calls[1][1])
        self.assertEqual(self.run_window(lambda *_: self.fail('duplicate')), [])

    def test_skips_empty_recheck(self):
        def send(recipient, text):
            self.assertEqual(recipient, 'alex')
            tracker_state.complete(self.root, 'dues', '2027-02-28', 'alex', 'paid')
            tracker_state.complete(self.root, 'class', '2027-03-10', 'alex', 'done')
            return 'accepted'

        self.assertEqual([r['status'] for r in self.run_window(send)], ['accepted'])

    def test_callback_exception_is_ambiguous_and_other_member_still_runs(self):
        def send(member, _):
            if member == 'alex':
                raise TimeoutError
            return 'accepted'

        self.assertEqual([r['status'] for r in self.run_window(send)], ['unknown', 'accepted'])
        self.assertEqual(self.run_window(None), [])
        self.assertEqual(self.run_window(lambda *_: self.fail('duplicate')), [])

    def test_unknown_is_suppressed_and_definite_failure_can_retry(self):
        outcomes = {'alex': 'unknown', 'taylor': 'failed'}
        self.run_window(lambda member, _: outcomes[member])
        self.assertEqual([r['recipient'] for r in self.run_window(lambda *_: 'accepted')],
                         ['taylor'])
        self.assertEqual(self.run_window(lambda *_: self.fail('duplicate')), [])
        database = self.root / 'data' / 'household.sqlite3'
        with closing(sqlite3.connect(database)) as connection:
            statuses = connection.execute('SELECT status FROM delivery_attempts ORDER BY id')
            self.assertEqual([row[0] for row in statuses], ['unknown', 'failed', 'accepted'])

    def test_interruption_leaves_durable_claim(self):
        def interrupt(*_):
            raise KeyboardInterrupt

        with self.assertRaises(KeyboardInterrupt):
            self.run_window(interrupt, ['alex'])
        self.assertEqual([r['recipient'] for r in self.run_window(lambda *_: 'accepted')],
                         ['taylor'])
        evening = NOW.replace(hour=18)
        self.assertEqual(len(dispatch.run(self.root, evening, SINCE, ['alex'],
                                          lambda *_: 'accepted')), 1)

    def test_concurrent_runs_only_send_once(self):
        sending = Event()
        release = Event()

        def send(*_):
            sending.set()
            if not release.wait(5):
                self.fail('second dispatcher could not see the claim')
            return 'accepted'

        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(self.run_window, send, ['alex'])
            try:
                self.assertTrue(sending.wait(5))
                self.assertEqual(self.run_window(lambda *_: self.fail('duplicate'), ['alex']),
                                 [])
            finally:
                release.set()
            self.assertEqual(first.result()[0]['status'], 'accepted')

    def test_invalid_inputs_are_rejected_before_sending(self):
        for now, since, members in (
            (NOW.replace(tzinfo=None), SINCE, ['alex']),
            (NOW, NOW, ['alex']),
            (NOW, date(2027, 3, 10), ['alex']),
            (NOW, SINCE, ['alex', 'someone else']),
        ):
            with self.subTest(now=now, since=since, members=members):
                with self.assertRaises(ValueError):
                    dispatch.run(self.root, now, since, members,
                                 lambda *_: self.fail('invalid call sent'))

    def test_cli_defaults_to_read_only_and_requires_explicit_start(self):
        cmd = [sys.executable, str(PROJECT / 'dispatch.py'), str(self.root),
               '--now', '2027-03-09T13:30:00+00:00']
        missing = subprocess.run(cmd, capture_output=True, text=True)
        self.assertEqual(missing.returncode, 2)
        result = subprocess.run(cmd + ['--since', str(SINCE)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([r['recipient'] for r in json.loads(result.stdout)], ['alex', 'taylor'])
        self.assertFalse((self.root / 'data').exists())

    def test_load_rejects_duplicate_nested_keys(self):
        path = self.root / 'reminders.yaml'
        path.write_text('nested:\n  key: first\n  key: second\n')
        with self.assertRaisesRegex(ValueError, 'Duplicate configuration key'):
            dispatch._load(self.root, 'reminders.yaml')

    def enable_pilot(self, phone=PHONE):
        path = self.root / 'household.yaml'
        path.write_text(path.read_text().replace('delivery: false', 'delivery: true'))
        (self.root / 'data').mkdir()
        (self.root / 'data' / 'pilot.yaml').write_text(f'enabled: true\ntarget: "{phone}"\n')

    def test_pilot_rejects_duplicate_delivery_gates(self):
        self.enable_pilot()
        for name, gate in (('household.yaml', 'delivery'), ('data/pilot.yaml', 'enabled')):
            with self.subTest(gate=gate):
                path = self.root / name
                original = path.read_text()
                path.write_text(f'{gate}: false\n' + original)
                try:
                    with self.assertRaisesRegex(ValueError, 'Duplicate configuration key'):
                        dispatch.photon_sender(
                            self.root, execute=lambda *args, **kwargs: self.fail('Hermes invoked'))
                finally:
                    path.write_text(original)

    def fake_hermes(self, *, home=PHONE, allowed=PHONE, targets=None, reply=None, code=0):
        if targets is None:
            targets = [{'id': TARGET}]
        if reply is None:
            reply = {'success': True, 'message_id': 'fictional'}
        commands = []

        def hermes(args, **kwargs):
            self.assertEqual(args[:3], ['hermes', '-p', 'default'])
            tail = args[3:]
            commands.append((tail, kwargs))
            if tail == ['config', 'get', 'PHOTON_HOME_CHANNEL', '--json', '--raw']:
                return subprocess.CompletedProcess(args, 0, json.dumps(home))
            if tail == ['config', 'get', 'PHOTON_ALLOWED_USERS', '--json', '--raw']:
                return subprocess.CompletedProcess(args, 0, json.dumps(allowed))
            if tail == ['send', '--list', 'photon', '--json']:
                return subprocess.CompletedProcess(args, 0, json.dumps(
                    {'platforms': {'photon': targets}}))
            self.assertEqual(tail, ['send', '--to', 'photon:' + TARGET, '--json', '--file', '-'])
            return subprocess.CompletedProcess(args, code, json.dumps(reply))

        return hermes, commands

    def test_live_cli_sends_only_to_technical_contact_and_pipes_text(self):
        self.enable_pilot()
        hermes, commands = self.fake_hermes()
        with patch.dict(os.environ, {'PHOTON_ALLOWED_USERS': 'inherited'}), redirect_stdout(StringIO()):
            status = dispatch.main([str(self.root), '--now', NOW.isoformat(),
                                    '--since', str(SINCE), '--live'], execute=hermes)
        self.assertEqual(status, 0)
        self.assertEqual(len(commands), 4)
        self.assertNotIn('PHOTON_ALLOWED_USERS', commands[-1][1]['env'])
        self.assertIn('Club dues', commands[-1][1]['input'])
        self.assertEqual(self.run_window(lambda member, _: 'accepted')[0]['recipient'], 'taylor')

    def test_pilot_rejects_unsafe_routing(self):
        self.enable_pilot()
        for setup in (
            {'home': TARGET}, {'home': PHONE + ' '}, {'allowed': '*'},
            {'allowed': PHONE + ',' + PHONE}, {'targets': []},
            {'targets': [{'id': TARGET}, {'id': 'any;+;group'}]},
            {'targets': [{'id': 'any;+;group', 'name': TARGET}]},
            {'targets': [{'id': TARGET, 'type': 'group'}]},
            {'targets': [{'id': TARGET, 'thread_id': 'fictional'}]},
        ):
            with self.subTest(setup=setup):
                hermes, commands = self.fake_hermes(**setup)
                with self.assertRaises(ValueError):
                    dispatch.photon_sender(self.root, execute=hermes)
                self.assertFalse(any('--to' in args for args, _ in commands))

    def test_live_requires_both_flags_and_current_technical_contact(self):
        hermes, commands = self.fake_hermes()
        with self.assertRaises(ValueError):
            dispatch.photon_sender(self.root, execute=hermes)
        self.enable_pilot()
        pilot = self.root / 'data' / 'pilot.yaml'
        pilot.write_text(pilot.read_text().replace('enabled: true', 'enabled: false'))
        with self.assertRaises(ValueError):
            dispatch.photon_sender(self.root, execute=hermes)
        self.assertEqual(commands, [])
        pilot.write_text(pilot.read_text().replace('enabled: false', 'enabled: true'))
        member, send = dispatch.photon_sender(self.root, execute=hermes)
        membership = self.root / 'members.yaml'
        membership.write_text(membership.read_text().replace('technical_contact: alex',
                                                             'technical_contact: taylor'))
        self.assertEqual(send(member, 'Plain text'), 'failed')
        self.assertFalse(any('--to' in args for args, _ in commands))

    def test_adapter_blocks_media_and_keeps_uncertain_responses_unknown(self):
        self.enable_pilot()
        hermes, commands = self.fake_hermes(reply={'error': 'timeout'}, code=1)
        member, send = dispatch.photon_sender(self.root, execute=hermes)
        for text in ('MEDIA:/some/file', '[[as_document]]', '[[audio_as_voice]]'):
            self.assertEqual(send(member, text), 'failed')
        self.assertEqual(send('taylor', 'Plain text'), 'failed')
        self.assertFalse(any('--to' in args for args, _ in commands))
        self.assertEqual(send(member, 'Plain text'), 'unknown')

    def test_adapter_requires_unambiguous_acceptance_with_message_id(self):
        self.enable_pilot()
        for reply in (
            {'success': True},
            {'success': True, 'message_id': 'fictional', 'delivery_unconfirmed': True},
            {'success': True, 'message_id': 'fictional', 'skipped': True},
            {'success': True, 'message_id': 'fictional', 'chat_id': 'any;+;group'},
        ):
            with self.subTest(reply=reply):
                hermes, _ = self.fake_hermes(reply=reply)
                member, send = dispatch.photon_sender(self.root, execute=hermes)
                self.assertEqual(send(member, 'Plain text'), 'unknown')
