"""Local operator tool, not an authenticated agent interface."""
import argparse
from datetime import date, datetime, timedelta
import json
from pathlib import Path
import sqlite3
from zoneinfo import ZoneInfo

import yaml
import digest
import preview
import schedule_store as store
import tracker_state as state


def parser():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('root', type=Path)
    sub = cli.add_subparsers(dest='action', required=True)
    listing = sub.add_parser('list')
    listing.add_argument('start', type=date.fromisoformat)
    listing.add_argument('--days', type=int, default=30)
    dry = sub.add_parser('dry-run')
    dry.add_argument('now', type=datetime.fromisoformat)
    dry.add_argument('--since', type=date.fromisoformat, required=True,
                     help='Earliest due date to consider, including overdue items')
    sub.add_parser('history')
    for action in ('add', 'rename', 'move', 'retire', 'complete', 'reopen'):
        command = sub.add_parser(action)
        command.add_argument('item')
        if action in ('add', 'rename'):
            command.add_argument('name')
        if action == 'add':
            command.add_argument('kind', choices=['bill', 'task'])
            command.add_argument('start', type=date.fromisoformat)
            command.add_argument('repeat', choices=['once', 'weekly', *preview.MONTHS])
        if action in ('move', 'complete', 'reopen'):
            command.add_argument('cycle', type=date.fromisoformat, help='Original cycle date')
        if action in ('move', 'retire'):
            command.add_argument('effective', type=date.fromisoformat)
        if action in ('complete', 'reopen'):
            command.add_argument('actor', help='Simulated member, not proof of identity')
        if action == 'complete':
            command.add_argument('method', choices=['scheduled', 'paid', 'done'])
    return cli


def run(a):
    root = a.root.resolve(strict=True)
    def load(name):
        return yaml.safe_load((root / (name + '.yaml')).read_text())

    if a.action == 'list':
        return preview.occurrences(root, a.start, a.days)
    if root == Path(__file__).with_name('config.example').resolve():
        raise ValueError('Use a copy of the example')
    if a.action == 'history':
        return state.history(root)
    if a.action == 'add':
        store.add(root, dict(id=a.item, name=a.name, type=a.kind, start=a.start, repeat=a.repeat))
    elif a.action == 'rename':
        store.edit(root, a.item, {'name': a.name})
    elif a.action == 'retire':
        store.retire(root, a.item, a.effective)
    elif a.action == 'move':
        store.move(root, a.item, a.cycle, a.effective)
    else:
        members = load('members')['members']
        if not isinstance(members, list) or not members or not all(isinstance(m, str) and m.strip() for m in members) or len(set(members)) != len(members):
            raise ValueError('Invalid members')
        if a.action == 'dry-run':
            if a.now.tzinfo is None:
                raise ValueError('Missing UTC offset')
            now = a.now.astimezone(ZoneInfo(load('household')['timezone']))
            settings = load('reminders')
            last = now.date() + timedelta(days=max([settings['escalation_days'], *settings['advance_days']]))
            if a.since > now.date():
                raise ValueError('Invalid start')
            rows = preview.occurrences(root, a.since, (last-a.since).days+1)
            with state.database(root, read_only=True) as connection:
                completed = state.completed_cycles(connection)
            return digest.plan(rows, completed, now, members, settings, set())
        if a.actor not in members:
            raise ValueError('Unknown member')
        cycle = a.cycle.isoformat()
        if a.action == 'reopen':
            return state.reopen(root, a.item, cycle, a.actor)
        item = preview.definitions(root)[a.item]
        if not preview.matches(item, a.cycle) or a.cycle >= item.get('until', date.max):
            raise ValueError('Unknown cycle')
        if (a.method == 'done') != (item['type'] == 'task'):
            raise ValueError('Invalid method for obligation')
        return state.complete(root, a.item, cycle, a.actor, a.method)
    return {'action': a.action, 'id': a.item}


if __name__ == '__main__':
    cli = parser()
    try:
        print(json.dumps(run(cli.parse_args()), default=str))
    except (ValueError, TypeError, LookupError, AttributeError, OverflowError, OSError, sqlite3.Error, yaml.YAMLError):
        cli.error('Check the configuration, member, original cycle, dates and file access')
