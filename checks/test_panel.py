import http.client
import shutil
import sqlite3
import unittest
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from zoneinfo import ZoneInfo

import panel
import tracker_state


EXAMPLE = Path(__file__).resolve().parents[1] / 'config.example'


class PanelTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / 'fictional household #1'
        shutil.copytree(EXAMPLE, self.root)
        self.today = datetime.now(ZoneInfo('America/New_York')).date()
        self.yesterday = self.today - timedelta(days=1)
        self.tomorrow = self.today + timedelta(days=1)
        (self.root / 'obligations' / 'items.yaml').write_text(f"""obligations:
  - {{id: moved, name: "Moved <dues> & fees", type: bill, start: {self.today}, repeat: once,
      exceptions: {{{self.today}: {self.yesterday}}}}}
  - {{id: class, name: Pottery class, type: task, start: {self.tomorrow}, repeat: once}}
  - {{id: today, name: Pick up books, type: task, start: {self.today}, repeat: once}}
""")
        server = panel.make_server(self.root, 0)
        self.addCleanup(server.server_close)
        self.host, self.port = server.server_address
        thread = Thread(target=server.serve_forever, kwargs={'poll_interval': 0.01})
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)

    def request(self, method='GET', path='/', headers=()):
        with closing(http.client.HTTPConnection('127.0.0.1', self.port, timeout=3)) as conn:
            conn.putrequest(method, path, skip_host=True)
            for key, value in headers:
                conn.putheader(key, value)
            conn.endheaders()
            response = conn.getresponse()
            return response.status, dict(response.getheaders()), response.read().decode()

    def page(self):
        status, _, body = self.request(headers=[('Host', f'{self.host}:{self.port}')])
        self.assertEqual(status, 200)
        return body

    def snapshot(self):
        return {p.relative_to(self.root): (p.read_bytes(), p.stat().st_mtime_ns)
                if p.is_file() else None for p in self.root.rglob('*')}

    def test_new_household_and_escaping(self):
        before = self.snapshot()
        body = self.page()
        self.assertEqual(self.host, '127.0.0.1')
        self.assertIn('Moved &lt;dues&gt; &amp; fees', body)
        self.assertNotIn('Moved <dues>', body)
        self.assertIn(self.yesterday.isoformat(), body)
        self.assertIn(self.tomorrow.isoformat(), body)
        self.assertIn('Pottery class', body)
        self.assertIn('Pick up books', body)
        self.assertIn('Delivery disabled in configuration', body)
        self.assertIn('No completion database yet', body)
        self.assertEqual(before, self.snapshot())
        self.assertFalse((self.root / 'data').exists())

    def test_completions_use_original_cycle_and_respect_reopen(self):
        tracker_state.complete(self.root, 'moved', str(self.today), 'private-actor', 'scheduled')
        tracker_state.complete(self.root, 'class', str(self.tomorrow), 'alex', 'done')
        tracker_state.reopen(self.root, 'class', str(self.tomorrow), 'taylor')
        before = self.snapshot()
        body = self.page()
        schedule, recent = body.split('id="completions"')
        self.assertNotIn('Moved &lt;dues&gt;', schedule)
        self.assertIn('Moved &lt;dues&gt;', recent)
        self.assertIn('Payment scheduled', recent)
        self.assertIn('Pottery class', schedule)
        self.assertNotIn('Pottery class', recent)
        self.assertNotIn('private-actor', body)
        self.assertEqual(before, self.snapshot())

    def test_invalid_state_does_not_present_unconfirmed_open_items(self):
        path = self.root / 'data' / 'household.sqlite3'
        path.parent.mkdir()
        path.write_text('not a database')
        before = self.snapshot()
        body = self.page()
        self.assertIn('Completion history unavailable', body)
        self.assertNotIn('Pottery class', body)
        self.assertEqual(before, self.snapshot())

    def test_wal_is_reported_unavailable_without_sidecar_creation(self):
        tracker_state.complete(self.root, 'moved', str(self.today), 'alex', 'paid')
        path = self.root / 'data' / 'household.sqlite3'
        with closing(sqlite3.connect(path)) as connection:
            self.assertEqual(connection.execute('PRAGMA journal_mode=WAL').fetchone(), ('wal',))
        before = self.snapshot()
        self.assertIn('Completion history unavailable', self.page())
        self.assertEqual(before, self.snapshot())

    def test_invalid_config_does_not_claim_delivery_disabled_or_guess_timezone(self):
        (self.root / 'household.yaml').write_text('timezone: Invalid/Zone\ndelivery: "false"\n')
        body = self.page()
        self.assertIn('Household settings unavailable', body)
        self.assertNotIn('Delivery disabled in configuration', body)
        self.assertNotIn('Pottery class', body)

    def test_enabled_delivery_is_only_a_configuration_value(self):
        (self.root / 'household.yaml').write_text('timezone: America/New_York\ndelivery: true\n')
        before = self.snapshot()
        self.assertIn('Delivery enabled in configuration. Runtime unverified.', self.page())
        self.assertEqual(before, self.snapshot())

    def test_request_boundaries(self):
        host = ('Host', f'localhost:{self.port}')
        before = self.snapshot()
        for headers in ([], [('Host', f'example.test:{self.port}')],
                        [('Host', 'localhost')], [host, host],
                        [host, ('Origin', 'https://example.test')],
                        [host, ('Sec-Fetch-Site', 'cross-site')]):
            with self.subTest(headers=headers):
                self.assertEqual(self.request(headers=headers)[0], 403)
        for target in ('/members.yaml', '/data/household.sqlite3', '/?private=1',
                       '//localhost/', f'http://localhost:{self.port}/'):
            with self.subTest(target=target):
                self.assertEqual(self.request(path=target, headers=[host])[0], 404)
        for method in ('POST', 'PUT', 'DELETE', 'OPTIONS'):
            with self.subTest(method=method):
                self.assertEqual(self.request(method=method, headers=[host])[0], 405)
        status, headers, body = self.request(headers=[host])
        self.assertEqual(status, 200)
        self.assertEqual(headers['Cache-Control'], 'no-store')
        self.assertIn("default-src 'none'", headers['Content-Security-Policy'])
        self.assertFalse(any(k.lower().startswith('access-control-') for k in headers))
        self.assertTrue(body.startswith('<!doctype html>'))
        status, _, body = self.request(method='HEAD', headers=[host])
        self.assertEqual((status, body), (200, ''))
        self.assertEqual(before, self.snapshot())
