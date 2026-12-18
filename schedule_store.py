"""Serialized edits to the household's YAML schedule."""

import fcntl
import os
import shutil
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from stat import S_IMODE
from tempfile import TemporaryDirectory

import yaml

import preview


def add(root, item):
    """Append an obligation with a new ID to obligations/items.yaml."""
    with _stage(root, create=True) as (staged, folder):
        path = staged / 'obligations' / 'items.yaml'
        document = _load(path) if path.exists() else {'obligations': []}
        document['obligations'].append(item)
        _replace(staged, folder, path, document)


def edit(root, item_id, changes):
    """Update fields on the obligation while preserving its ID."""
    if 'id' in changes:
        raise ValueError('The obligation ID cannot be edited')
    _edit(root, item_id, lambda item: {**item, **changes})


def retire(root, item_id, effective):
    """Exclude cycles starting on or after the effective date."""
    if type(effective) is not date:
        raise ValueError('Expected a retirement date')
    edit(root, item_id, {'until': effective})


def move(root, item_id, cycle, due):
    """Set a due date exception keyed by the original cycle date."""
    if type(cycle) is not date or type(due) is not date:
        raise ValueError('Expected cycle and due dates')

    def change(item):
        if 'until' in item and cycle >= item['until']:
            raise ValueError('Cannot move a retired cycle')
        exceptions = {**item.get('exceptions', {}), cycle: due}
        return dict(item, exceptions=exceptions)

    _edit(root, item_id, change)


def _edit(root, item_id, change):
    with _stage(root) as (staged, folder):
        for path in sorted((staged / 'obligations').glob('*.yaml')):
            document = _load(path)
            for index, item in enumerate(document['obligations']):
                if item['id'] == item_id:
                    document['obligations'][index] = change(item)
                    _replace(staged, folder, path, document)
                    return
        raise KeyError(item_id)


@contextmanager
def _stage(root, *, create=False):
    folder = root / 'obligations'
    if create:
        folder.mkdir(exist_ok=True)

    # Keep the lock file in place so all writers lock the same inode across replacements.
    with (folder / '.schedule.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        with TemporaryDirectory(prefix='.schedule-', dir=folder) as directory:
            staged = Path(directory)
            (staged / 'obligations').mkdir()
            for path in folder.glob('*.yaml'):
                shutil.copyfile(path, staged / 'obligations' / path.name)
            yield staged, folder


def _load(path):
    document = yaml.safe_load(path.read_text(encoding='utf-8'))
    if not isinstance(document, dict) or not isinstance(document.get('obligations'), list):
        raise ValueError('Expected obligations list')
    return document


def _replace(staged, folder, path, document):
    with path.open('w', encoding='utf-8') as stream:
        yaml.safe_dump(document, stream, sort_keys=False, allow_unicode=True)
        stream.flush()
        os.fsync(stream.fileno())

    # Preview validates every item and exception regardless of the calendar window.
    preview.occurrences(staged, date.min, 1)
    destination = folder / path.name
    mode = S_IMODE(destination.stat().st_mode) if destination.exists() else 0o600
    path.chmod(mode)
    os.replace(path, destination)
