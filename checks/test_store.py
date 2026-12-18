import multiprocessing
import unittest
from datetime import date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import yaml

import preview
from schedule_store import add, edit, move, retire


def obligation(item_id):
    return {
        'id': item_id,
        'name': 'Club dues',
        'type': 'bill',
        'start': date(2028, 1, 31),
        'repeat': 'monthly',
    }


def add_concurrently(root, barrier, worker):
    barrier.wait(timeout=15)
    for index in range(4):
        add(root, obligation(f'club-{worker}-{index}'))


class ScheduleStore(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.folder = self.root / 'obligations'
        self.items = self.folder / 'items.yaml'

    def test_add_and_defend_stable_ids_across_files(self):
        add(self.root, obligation('club'))
        other = self.folder / 'other.yaml'
        other.write_text(yaml.safe_dump({'obligations': [obligation('garden')]}))
        original = self.items.read_bytes()

        with self.assertRaises(ValueError):
            add(self.root, obligation('garden'))
        with self.assertRaises(ValueError):
            edit(self.root, 'club', {'id': 'new-club'})
        with self.assertRaises(KeyError):
            edit(self.root, 'missing', {'name': 'Missing'})

        edit(self.root, 'garden', {'name': 'Garden dues', 'amount': 27})
        self.assertEqual(self.items.read_bytes(), original)
        self.assertEqual(yaml.safe_load(other.read_text())['obligations'], [
            dict(obligation('garden'), name='Garden dues', amount=27),
        ])

    def test_move_uses_original_cycle_and_retire_is_exclusive(self):
        add(self.root, obligation('club'))
        february = date(2028, 2, 29)
        march = date(2028, 3, 31)
        move(self.root, 'club', february, date(2028, 3, 2))
        move(self.root, 'club', february, date(2028, 4, 2))
        move(self.root, 'club', march, date(2028, 3, 3))
        retire(self.root, 'club', march)
        rows = preview.occurrences(self.root, date(2028, 3, 1), 62)
        self.assertEqual([(row['id'], row['cycle'], row['due']) for row in rows], [
            ('club', '2028-02-29', '2028-04-02'),
        ])
        with self.assertRaises(ValueError):
            move(self.root, 'club', march, date(2028, 4, 3))

    def test_invalid_candidates_leave_existing_yaml_unchanged(self):
        add(self.root, obligation('club'))
        move(self.root, 'club', date(2028, 2, 29), date(2028, 3, 2))
        original = self.items.read_bytes()
        mutations = [
            (edit, ('club', {'start': date(2028, 1, 15)})),
            (edit, ('club', {'until': '2028-03-01'})),
            (move, ('club', date(2028, 3, 2), date(2028, 3, 4))),
            (move, ('club', date(2028, 2, 29), '2028-03-04')),
            (retire, ('club', datetime(2028, 3, 1))),
        ]
        for mutate, args in mutations:
            with self.subTest(mutate=mutate.__name__, args=args):
                with self.assertRaises(ValueError):
                    mutate(self.root, *args)
                self.assertEqual(self.items.read_bytes(), original)

        other = self.folder / 'other.yaml'
        other.write_text(yaml.safe_dump({'obligations': [dict(obligation('garden'), amount=-1)]}))
        with self.assertRaises(ValueError):
            edit(self.root, 'club', {'name': 'Updated dues'})
        self.assertEqual(self.items.read_bytes(), original)

    def test_replace_failure_keeps_file_and_cleans_staging(self):
        add(self.root, obligation('club'))
        original = self.items.read_bytes()
        original_paths = set(self.folder.iterdir())
        with patch('schedule_store.os.replace', side_effect=OSError('replace failed')):
            with self.assertRaisesRegex(OSError, 'replace failed'):
                edit(self.root, 'club', {'name': 'Updated dues'})
        self.assertEqual(self.items.read_bytes(), original)
        self.assertEqual(set(self.folder.iterdir()), original_paths)
        edit(self.root, 'club', {'name': 'Updated dues'})

    def test_concurrent_processes_preserve_all_additions(self):
        context = multiprocessing.get_context('spawn')
        worker_count = 4
        barrier = context.Barrier(worker_count)
        workers = []
        for index in range(worker_count):
            worker = context.Process(target=add_concurrently, args=(self.root, barrier, index))
            worker.start()
            workers.append(worker)
            self.addCleanup(self.stop_worker, worker)
        for worker in workers:
            worker.join(timeout=20)
            self.assertEqual(worker.exitcode, 0)

        rows = preview.occurrences(self.root, date(2028, 1, 31), 1)
        self.assertEqual({row['id'] for row in rows}, {
            f'club-{worker}-{index}' for worker in range(worker_count) for index in range(4)
        })

    @staticmethod
    def stop_worker(worker):
        if worker.is_alive():
            worker.terminate()
        worker.join()
        worker.close()
