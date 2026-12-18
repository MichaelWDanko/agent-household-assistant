"""Serve a read-only household dashboard over IPv4 loopback."""
import argparse
from contextlib import closing
from datetime import date, datetime, time, timedelta
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import sqlite3
import sys
from zoneinfo import ZoneInfo

if __name__ == '__main__':
    sys.dont_write_bytecode = True

import yaml

import preview


OVERDUE_DAYS = 90
UPCOMING_DAYS = 30
RECENT_LIMIT = 10
CONFIG_ERRORS = (OSError, ValueError, TypeError, LookupError, AttributeError,
                 OverflowError, yaml.YAMLError)
METHODS = {'paid': 'Paid', 'scheduled': 'Payment scheduled', 'done': 'Done'}

STYLE = """
:root {
    color-scheme: light;
    --ink: #1e2f29;
    --muted: #4b6158;
    --line: #dbe5df;
    --accent: #206049;
    font: 16px/1.55 system-ui, sans-serif;
    color: var(--ink);
    background: #f2f6f3;
}
* { box-sizing: border-box; }
body { margin: 0; }
main { max-width: 66rem; margin: auto; padding: clamp(1rem, 4vw, 3rem); }
header { margin-bottom: 2rem; }
.kicker, dt {
    color: var(--accent);
    font-size: .75rem;
    font-weight: 700;
    letter-spacing: .08em;
    text-transform: uppercase;
}
h1 { font-size: clamp(2rem, 7vw, 3.25rem); letter-spacing: -.05em; line-height: 1.1; }
h1, h2, p, dd { margin: 0; }
h1, h2 { margin-bottom: .45rem; }
h2 { font-size: 1.35rem; letter-spacing: -.02em; }
p { color: var(--muted); }
.kicker { margin-bottom: .65rem; }
dl, ul { margin: 0; }
.health { display: flex; flex-wrap: wrap; gap: .75rem 2rem; }
dt { margin-bottom: .25rem; }
dd, time, .item { overflow-wrap: anywhere; }
.grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 1rem; }
section {
    background: #fff;
    border: 1px solid var(--line);
    border-radius: 1rem;
    padding: clamp(1rem, 3vw, 1.5rem);
    box-shadow: 0 4px 16px #213e2f08;
}
.wide { grid-column: 1 / -1; }
ul { list-style: none; padding: 0; }
li {
    display: flex;
    justify-content: space-between;
    gap: .5rem 1rem;
    flex-wrap: wrap;
    align-items: baseline;
    border-top: 1px solid var(--line);
    padding: .65rem 0;
}
li:last-child { padding-bottom: 0; }
.item { font-weight: 650; min-width: 0; }
.cycle { display: block; font-weight: 400; }
time, .detail { color: var(--muted); font-size: .875rem; }
.overdue h2 { color: #934126; }
.range { font-size: .875rem; margin-bottom: .75rem; }
@media (max-width: 42rem) { .grid { grid-template-columns: minmax(0, 1fr); } }
"""


def load(root, name):
    return yaml.safe_load((root / (name + '.yaml')).read_text(encoding='utf-8'))


def completion_rows(root):
    """Read completions in one snapshot using the tracker's rollback-journal format."""
    db = root / 'data' / 'household.sqlite3'
    try:
        with db.open('rb') as file:
            header = file.read(20)
    except FileNotFoundError:
        return None
    # WAL readers can create shared-memory sidecars even in mode=ro.
    if header[:16] != b'SQLite format 3\0' or header[18:20] != b'\x01\x01':
        raise ValueError('Unsupported completion database')
    with closing(sqlite3.connect(db.as_uri() + '?mode=ro', uri=True, timeout=1)) as conn:
        return conn.execute("""
            SELECT item_id, cycle, method, timestamp
            FROM completion_events
            WHERE action = 'complete' AND id IN (
                SELECT MAX(id) FROM completion_events GROUP BY item_id, cycle
            )
            ORDER BY id DESC
        """).fetchall()


def date_label(day):
    return f'<time datetime="{day.isoformat()}">{day:%b} {day.day}, {day.year}</time>'


def item_list(items, empty):
    rows = ''.join(f'<li><span class="item">{name}</span>{detail}</li>'
                   for name, detail in items)
    return f'<ul>{rows}</ul>' if rows else f'<p>{escape(empty)}</p>'


def dashboard(root):
    today = None
    timezone = None
    household = 'Household settings unavailable'
    delivery = 'Delivery setting unavailable'
    try:
        settings = load(root, 'household')
        timezone = ZoneInfo(settings['timezone'])
        today = datetime.now(timezone).date()
        household = timezone.key
        enabled = settings.get('delivery')
        if enabled is False:
            delivery = 'Delivery disabled in configuration'
        elif enabled is True:
            delivery = 'Delivery enabled in configuration. Runtime unverified.'
    except CONFIG_ERRORS:
        pass

    reminders = 'Reminder settings unavailable'
    try:
        settings = load(root, 'reminders')
        morning = time.fromisoformat(settings['morning'])
        evening = time.fromisoformat(settings['evening'])
        delays = settings['advance_days']
        escalation = settings['escalation_days']
        if (isinstance(delays, list) and type(escalation) is int and escalation >= 0
                and all(type(day) is int and day >= 0 for day in delays)
                and morning.tzinfo is None and evening.tzinfo is None and morning < evening
                and type(settings['consolidate']) is bool):
            reminders = f'{settings["morning"]} and {settings["evening"]}'
    except CONFIG_ERRORS:
        pass

    names = {}
    calendar = None
    schedule = 'Schedule unavailable'
    try:
        names = {key: item['name'] for key, item in preview.definitions(root).items()}
        if today is not None:
            calendar = preview.occurrences(root, today - timedelta(days=OVERDUE_DAYS),
                                           OVERDUE_DAYS + UPCOMING_DAYS)
        schedule = 'Schedule loaded'
    except CONFIG_ERRORS:
        pass

    completed = set()
    recent = []
    history = 'Completion history unavailable'
    state_available = False
    try:
        rows = completion_rows(root)
        if rows is None:
            history = 'No completion database yet'
        else:
            zone = timezone or ZoneInfo('UTC')
            for item_id, cycle, method, timestamp in rows[:RECENT_LIMIT]:
                recorded = datetime.fromisoformat(timestamp.replace('Z', '+00:00'))
                if recorded.tzinfo is None:
                    raise ValueError('Missing completion timestamp offset')
                detail = (f'<span class="detail">{escape(METHODS[method])} · '
                          f'{date_label(recorded.astimezone(zone).date())}</span>')
                name = (escape(names.get(item_id, 'Unavailable obligation'))
                        + f'<span class="cycle detail">Cycle {date_label(date.fromisoformat(cycle))}</span>')
                recent.append((name, detail))
            completed = {(item_id, cycle) for item_id, cycle, _, _ in rows}
            history = 'Completion history loaded'
        state_available = True
    except (sqlite3.Error, *CONFIG_ERRORS):
        recent = []

    overdue = []
    upcoming = []
    if calendar is None:
        open_empty = 'Schedule dates unavailable'
    elif not state_available:
        open_empty = 'Open items unavailable until completion history can be read'
    else:
        open_empty = 'No open items in this window'
        for row in calendar:
            if (row['id'], row['cycle']) not in completed:
                due = date.fromisoformat(row['due'])
                (overdue if due < today else upcoming).append((escape(row['name']), date_label(due)))

    health = ''.join(f'<div><dt>{label}</dt><dd>{escape(value)}</dd></div>'
                     for label, value in (
                         ('Household time zone', household), ('Delivery', delivery),
                         ('Reminder windows', reminders), ('Schedule', schedule),
                         ('Completions', history),
                     ))
    as_of = f' · {date_label(today)}' if today is not None else ''
    recent_empty = 'No active completions recorded' if state_available else history
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Household Tracker</title>
<style>{STYLE}</style>
</head>
<body><main>
<header>
<p class="kicker">Local dashboard · Read only</p>
<h1>Household Tracker</h1>
<p>Schedule and completion overview{as_of}</p>
</header>
<div class="grid">
<section class="overdue" aria-labelledby="overdue">
<h2 id="overdue">Overdue</h2>
<p class="range">Previous {OVERDUE_DAYS} days</p>
{item_list(overdue, open_empty)}
</section>
<section aria-labelledby="upcoming">
<h2 id="upcoming">Upcoming</h2>
<p class="range">Today through the next {UPCOMING_DAYS - 1} days</p>
{item_list(upcoming, open_empty)}
</section>
<section class="wide" aria-labelledby="completions">
<h2 id="completions">Recent completions</h2>
<p class="range">Latest {RECENT_LIMIT} active completions · Recorded dates{' in UTC' if timezone is None else ''}</p>
{item_list(recent, recent_empty)}
</section>
<section class="wide" aria-labelledby="health">
<h2 id="health">Configuration health</h2>
<dl class="health">{health}</dl>
</section>
</div>
</main></body></html>"""


class PanelHandler(BaseHTTPRequestHandler):
    timeout = 5

    def log_message(self, format, *args):
        pass

    def respond(self, status, body, content_type='text/plain; charset=utf-8'):
        payload = body.encode('utf-8')
        self.send_response_only(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(payload)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Security-Policy',
                         "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; "
                         "form-action 'none'; frame-ancestors 'none'")
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        if status == 405:
            self.send_header('Allow', 'GET, HEAD')
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(payload)

    def send_error(self, code, message=None, explain=None):
        if code == 501:
            self.serve_page()
        else:
            self.respond(code, 'Request rejected.')

    def serve_page(self):
        port = self.server.server_port
        allowed = {f'127.0.0.1:{port}', f'localhost:{port}'}
        if port == 80:
            allowed.update({'127.0.0.1', 'localhost'})
        hosts = self.headers.get_all('Host', [])
        origins = self.headers.get_all('Origin', [])
        if (len(hosts) != 1 or hosts[0].lower() not in allowed
                or (origins and origins != [f'http://{hosts[0].lower()}'])
                or self.headers.get('Sec-Fetch-Site') in {'cross-site', 'same-site'}):
            self.respond(403, 'Request rejected.')
        # BaseHTTPRequestHandler normalizes leading slashes before assigning self.path.
        elif self.requestline.split()[1] != '/':
            self.respond(404, 'Page unavailable.')
        elif self.command not in {'GET', 'HEAD'}:
            self.respond(405, 'Method unavailable.')
        else:
            self.respond(200, dashboard(self.server.root), 'text/html; charset=utf-8')

    do_GET = do_HEAD = serve_page


def make_server(root, port):
    server = ThreadingHTTPServer(('127.0.0.1', port), PanelHandler)
    server.root = root.resolve()
    return server


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('root', type=Path, help='Household configuration directory')
    cli.add_argument('--port', type=int, default=8765, help='Loopback port (default 8765, 0 selects a free port)')
    args = cli.parse_args()
    if not 0 <= args.port <= 65535:
        cli.error('Port must be between 0 and 65535')
    if not args.root.is_dir():
        cli.error('Expected a household configuration directory')
    try:
        with make_server(args.root, args.port) as server:
            print(f'Household Tracker at http://127.0.0.1:{server.server_port}/', flush=True)
            server.serve_forever()
    except KeyboardInterrupt:
        pass
    except OSError:
        cli.error('Could not listen on the requested loopback port')


if __name__ == '__main__':
    main()
