"""Shared SQLite storage and completion state keyed by item ID and original cycle date.

Callers validate household membership and cycle identity before writing.
"""

import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path


_METHODS = ('paid', 'scheduled', 'done')

_SCHEMA = """
CREATE TABLE IF NOT EXISTS completion_events (
    id INTEGER PRIMARY KEY,
    item_id TEXT NOT NULL,
    cycle TEXT NOT NULL,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    method TEXT,
    timestamp TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX IF NOT EXISTS completion_events_cycle
    ON completion_events (item_id, cycle, id);
"""


@contextmanager
def database(root, *, read_only=False):
    """Open the shared state database, or yield None for a missing read-only database."""
    path = Path(root) / 'data' / 'household.sqlite3'
    if read_only:
        if not path.exists():
            yield None
            return
        connection = sqlite3.connect(path.absolute().as_uri() + '?mode=ro', uri=True)
    else:
        path.parent.mkdir(exist_ok=True)
        connection = sqlite3.connect(path)
    with closing(connection):
        connection.row_factory = sqlite3.Row
        if not read_only:
            connection.executescript(_SCHEMA)
        with connection:
            yield connection


def _latest(connection, item_id, cycle):
    return connection.execute(
        """SELECT * FROM completion_events
           WHERE item_id = ? AND cycle = ? ORDER BY id DESC LIMIT 1""",
        (item_id, cycle),
    ).fetchone()


def _append(connection, item_id, cycle, actor, action, method=None):
    cursor = connection.execute(
        """INSERT INTO completion_events (item_id, cycle, actor, action, method)
           VALUES (?, ?, ?, ?, ?)""",
        (item_id, cycle, actor, action, method),
    )
    row = connection.execute(
        'SELECT * FROM completion_events WHERE id = ?', (cursor.lastrowid,),
    ).fetchone()
    return dict(row)


def complete(root, item_id, cycle, actor, method):
    """Return the new completion or the existing winner in ``status`` and ``event``."""
    if method not in _METHODS:
        raise ValueError('method must be paid, scheduled, or done')
    with database(root) as connection:
        # Serialize the latest-event check with the append across connections.
        connection.execute('BEGIN IMMEDIATE')
        latest = _latest(connection, item_id, cycle)
        if latest is not None and latest['action'] == 'complete':
            return {'status': 'already_completed', 'event': dict(latest)}
        event = _append(connection, item_id, cycle, actor, 'complete', method)
        return {'status': 'completed', 'event': event}


def reopen(root, item_id, cycle, actor):
    """Reopen an active completion and return its audit event, if any."""
    with database(root) as connection:
        connection.execute('BEGIN IMMEDIATE')
        latest = _latest(connection, item_id, cycle)
        if latest is None or latest['action'] != 'complete':
            return {'status': 'not_completed', 'event': None}
        event = _append(connection, item_id, cycle, actor, 'reopen')
        return {'status': 'reopened', 'event': event}


def history(root):
    """Return successful completion and reopen events in transaction order."""
    with database(root) as connection:
        return [dict(row) for row in connection.execute('SELECT * FROM completion_events ORDER BY id')]


def completed(root):
    """Return the (item_id, cycle) pairs whose latest event is a completion."""
    with database(root) as connection:
        return completed_cycles(connection)


def completed_cycles(connection):
    """Read completion state through the caller's connection and transaction."""
    if connection is None:
        return set()
    rows = connection.execute(
        """SELECT item_id, cycle FROM completion_events
           WHERE action = 'complete' AND id IN (
               SELECT MAX(id) FROM completion_events GROUP BY item_id, cycle
           )""",
    )
    return {(row['item_id'], row['cycle']) for row in rows}
