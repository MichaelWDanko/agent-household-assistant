import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class Pilot(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / 'pilot'
        shutil.copytree('config.example', self.root)

    def call(self, *args, reject=False):
        result = subprocess.run([sys.executable, 'tracker.py', self.root, *args],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 2 if reject else 0, result.stderr)
        if not reject:
            return json.loads(result.stdout)

    def test_dry_run_does_not_create_state(self):
        reminders = self.call('dry-run', '2027-03-02T13:30:00+00:00', '--since', '2027-03-01')
        self.assertEqual(len(reminders), 2)
        self.assertFalse((self.root / 'data').exists())

    def test_pilot(self):
        def reminders():
            return self.call('dry-run', '2027-03-02T13:30:00+00:00', '--since', '2027-03-01')
        self.assertEqual(len(reminders()), 2)
        self.call('complete', 'dues', '2027-03-02', 'alex', 'paid', reject=True)
        self.call('complete', 'dues', '2027-02-28', 'unknown', 'paid', reject=True)
        self.call('complete', 'dues', '2027-02-28', 'alex', 'scheduled')
        self.assertEqual(reminders(), [])
        self.call('complete', 'dues', '2027-02-28', 'taylor', 'paid')
        self.assertEqual(len(self.call('history')), 1)
        self.call('reopen', 'dues', '2027-02-28', 'taylor')
        self.assertEqual(len(reminders()), 2)

    def test_manage(self):
        self.call('add','sample','Sample','task','2027-05-01','monthly')
        self.call('rename','sample','New')
        self.call('move','sample','2027-05-01','2027-05-03')
        self.call('retire','sample','2027-06-01')
        rows = self.call('list','2027-05-01','--days','65')
        self.assertEqual([r['due'] for r in rows if r['name']=='New'], ['2027-05-03'])
    def test_two_bills_in_one_window(self):
        self.call('add','library','Library fee','bill','2027-03-02','once')
        def messages():
            return self.call('dry-run','2027-03-02T08:30:00-05:00','--since','2027-03-01')
        before = messages()
        self.assertEqual(len(before),2)
        for msg in before:
            self.assertIn('Library fee',msg['text'])
            self.assertIn('Club dues',msg['text'])
        self.call('complete','library','2027-03-02','alex','paid')
        after = messages()
        self.assertEqual(len(after),2)
        for msg in after:
            self.assertNotIn('Library fee',msg['text'])
            self.assertIn('Club dues',msg['text'])
