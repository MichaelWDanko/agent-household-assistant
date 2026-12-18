import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier

import tracker_state


class TrackerStateTests(unittest.TestCase):
    item = 'club-dues'
    cycle = '2028-02-29'

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def test_empty_state(self):
        self.assertEqual(tracker_state.completed(self.root), set())
        self.assertEqual(tracker_state.history(self.root), [])
        result = tracker_state.reopen(self.root, self.item, self.cycle, 'member-a')
        self.assertEqual(result, {'status': 'not_completed', 'event': None})
        self.assertEqual(tracker_state.history(self.root), [])

    def test_first_completion_wins_and_cycles_are_independent(self):
        first = tracker_state.complete(self.root, self.item, self.cycle, 'member-a', 'scheduled')
        duplicate = tracker_state.complete(self.root, self.item, self.cycle, 'member-b', 'paid')
        march = tracker_state.complete(self.root, self.item, '2028-03-31', 'member-b', 'paid')
        task = tracker_state.complete(self.root, 'class', self.cycle, 'member-b', 'done')

        self.assertEqual(first['status'], 'completed')
        self.assertEqual(duplicate, {'status': 'already_completed', 'event': first['event']})
        self.assertEqual(first['event']['actor'], 'member-a')
        self.assertEqual(first['event']['method'], 'scheduled')
        self.assertEqual(tracker_state.completed(self.root), {
            (self.item, self.cycle), (self.item, '2028-03-31'), ('class', self.cycle),
        })
        history = tracker_state.history(self.root)
        self.assertEqual(history, [first['event'], march['event'], task['event']])
        self.assertEqual(json.loads(json.dumps([history, duplicate])), [history, duplicate])
        self.assertTrue((self.root / 'data' / 'household.sqlite3').is_file())

    def test_reopen_preserves_audit_and_accepts_a_new_completion(self):
        first = tracker_state.complete(self.root, self.item, self.cycle, 'member-a', 'scheduled')
        later = tracker_state.complete(self.root, self.item, '2028-03-31', 'member-a', 'paid')
        reopened = tracker_state.reopen(self.root, self.item, self.cycle, 'member-b')
        self.assertEqual(reopened['status'], 'reopened')
        self.assertEqual(reopened['event']['actor'], 'member-b')
        self.assertIsNone(reopened['event']['method'])
        self.assertEqual(tracker_state.completed(self.root), {(self.item, '2028-03-31')})
        duplicate = tracker_state.reopen(self.root, self.item, self.cycle, 'member-a')
        self.assertEqual(duplicate, {'status': 'not_completed', 'event': None})
        final = tracker_state.complete(self.root, self.item, self.cycle, 'member-b', 'paid')
        self.assertEqual(final['status'], 'completed')
        self.assertEqual(tracker_state.completed(self.root), {(self.item, self.cycle), (self.item, '2028-03-31')})

        events = tracker_state.history(self.root)
        self.assertEqual(events, [first['event'], later['event'], reopened['event'], final['event']])
        self.assertEqual([event['action'] for event in events], ['complete', 'complete', 'reopen', 'complete'])
        self.assertTrue(all(event['timestamp'].endswith('Z') for event in events))

    def test_promise_cannot_complete_a_cycle(self):
        with self.assertRaises(ValueError):
            tracker_state.complete(self.root, self.item, self.cycle, 'member-a', 'promised')
        self.assertEqual(tracker_state.completed(self.root), set())
        self.assertEqual(tracker_state.history(self.root), [])

    def race(self, operation):
        contenders = 8
        barrier = Barrier(contenders, timeout=5)

        def attempt(index):
            barrier.wait()
            return operation(f'member-{index}')

        with ThreadPoolExecutor(max_workers=contenders) as executor:
            return list(executor.map(attempt, range(contenders)))

    def test_concurrent_completions_choose_one_winner(self):
        results = self.race(lambda actor: tracker_state.complete(self.root, self.item, self.cycle, actor, 'done'))
        statuses = [result['status'] for result in results]
        self.assertCountEqual(statuses, ['completed'] + ['already_completed'] * 7)
        winner = results[statuses.index('completed')]['event']
        self.assertTrue(all(result['event'] == winner for result in results))
        self.assertEqual(tracker_state.history(self.root), [winner])
        self.assertEqual(tracker_state.completed(self.root), {(self.item, self.cycle)})

    def test_concurrent_reopens_record_one_transition(self):
        first = tracker_state.complete(self.root, self.item, self.cycle, 'member-a', 'paid')
        results = self.race(lambda actor: tracker_state.reopen(self.root, self.item, self.cycle, actor))
        statuses = [result['status'] for result in results]
        self.assertCountEqual(statuses, ['reopened'] + ['not_completed'] * 7)
        reopened = results[statuses.index('reopened')]['event']
        self.assertEqual(tracker_state.history(self.root), [first['event'], reopened])
        self.assertEqual(tracker_state.completed(self.root), set())
