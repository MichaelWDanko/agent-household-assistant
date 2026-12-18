import json
import unittest
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

from digest import plan
from preview import occurrences


EXAMPLE = Path(__file__).resolve().parents[1] / 'config.example'
LOCAL = ZoneInfo('America/New_York')


def local(moment):
    return datetime.fromisoformat(moment).replace(tzinfo=LOCAL)


class Digest(unittest.TestCase):
    def setUp(self):
        self.settings = yaml.safe_load((EXAMPLE / 'reminders.yaml').read_text())
        self.rows = occurrences(EXAMPLE, date(2027, 2, 1), 59)

    def test_month_simulation(self):
        sent = set()
        completed = set()
        counts = []
        for day in range(1, 32):
            daily_counts = []
            for clock in ('08:29', '08:30', '17:59', '18:00', '23:59'):
                if day == 10 and clock == '18:00':
                    completed.add(('class', '2027-03-10'))
                now = local(f'2027-03-{day:02d}T{clock}')
                messages = plan(self.rows, completed, now, ['alex'], self.settings, sent)
                for message in messages:
                    self.assertEqual(set(message), {'key', 'recipient', 'text'})
                    self.assertEqual(message['recipient'], 'alex')
                    self.assertIn('Club dues', message['text'])
                    self.assertIn('2027-03-02', message['text'])
                    self.assertEqual('Register for pottery' in message['text'],
                                     (day in (3, 7) and clock == '08:30')
                                     or 8 <= day <= 9 or (day == 10 and clock == '08:30'))
                    self.assertEqual('2027-03-30' in message['text'],
                                     (day in (23, 27) and clock == '08:30') or day >= 28)
                    self.assertNotIn(message['key'], sent)
                    sent.add(message['key'])
                daily_counts.append(len(messages))
            counts.append(daily_counts)
        self.assertEqual(counts, [[0, 1, 0, 1, 0]] * 31)

    def test_suppression_is_independent_and_uses_latest_window(self):
        recipients = ['alex', 'sam']
        morning = local('2027-03-09T12:00')
        evening = local('2027-03-09T22:00')
        first, second = plan(self.rows, set(), morning, recipients, self.settings, set())
        self.assertEqual([first['recipient'], second['recipient']], recipients)
        self.assertEqual(first['text'], second['text'])
        sent = {first['key']}
        self.assertEqual(plan(self.rows, set(), morning, recipients, self.settings, sent),
                         [second])

        completed = {('dues', '2027-02-28')}
        messages = plan(self.rows, completed, evening, recipients, self.settings, sent)
        self.assertEqual([message['recipient'] for message in messages], recipients)
        self.assertEqual(json.loads(json.dumps(messages)), messages)
        for message in messages:
            self.assertNotIn('Club dues', message['text'])
            self.assertIn('Register for pottery', message['text'])
        self.assertNotIn(second['key'], {message['key'] for message in messages})
        evening_keys = {message['key'] for message in messages}
        self.assertEqual(plan(self.rows, completed, evening, recipients,
                              self.settings, evening_keys), [])
        self.assertEqual(plan(self.rows, completed, local('2027-03-10T08:29'),
                              recipients, self.settings, set()), [])
        self.assertEqual(sent, {first['key']})

    def test_advance_days_and_configured_window_times(self):
        rows = [row for row in self.rows if row['id'] == 'class']
        settings = dict(self.settings, advance_days=[5], escalation_days=1,
                        morning='09:45', evening='19:15')
        for moment, count in (
            ('2027-03-03T10:00', 0), ('2027-03-05T09:44', 0),
            ('2027-03-05T09:45', 1), ('2027-03-05T19:15', 0),
            ('2027-03-08T20:00', 0), ('2027-03-09T20:00', 1),
            ('2027-03-11T20:00', 1),
        ):
            with self.subTest(moment=moment):
                messages = plan(rows, set(), local(moment), ['alex'], settings, set())
                self.assertEqual(len(messages), count)
