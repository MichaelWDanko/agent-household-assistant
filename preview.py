"""Read-only household calendar. No database, network or delivery."""
import argparse
import calendar
import math
from datetime import date, timedelta
import json
from pathlib import Path
import yaml

MONTHS = {'monthly': 1, 'quarterly': 3, 'semiannual': 6, 'yearly': 12}


def matches(item, day):
    start = item['start']
    rule = item['repeat']
    if day < start:
        return False
    if rule == 'once':
        return day == start
    if rule == 'weekly':
        return day.weekday() == start.weekday()
    gap = (day.year - start.year) * 12 + day.month - start.month
    last = calendar.monthrange(day.year, day.month)[1]
    target = last if item.get('month_end') else min(last, start.day)
    return gap % MONTHS[rule] == 0 and day.day == target


def preview(root, start, days):
    return [(r['due'], r['id']) for r in occurrences(root, start, days)]


def validate_fields(item):
    required = {'id', 'name', 'start', 'type', 'repeat'}
    optional = {'until', 'amount', 'exceptions', 'month_end'}
    if not isinstance(item, dict) or not required <= item.keys() or item.keys() - required - optional:
        raise ValueError('Unknown or missing field')
    for field in ('name', 'id'):
        text = item[field]
        if not isinstance(text, str) or not text.strip() or not text.isprintable():
            raise ValueError('Invalid label')
    if item['type'] not in ('bill', 'task') or type(item.get('month_end', False)) is not bool:
        raise ValueError('Invalid type or month_end')
    amount = item.get('amount', 0)
    if type(amount) not in (int, float) or not math.isfinite(amount) or amount < 0:
        raise ValueError('Invalid amount')
    if type(item.get('until', date.max)) is not date or not isinstance(item.get('exceptions', {}), dict):
        raise ValueError('Invalid retirement or exceptions')


def definitions(root):
    folder = root / 'obligations'
    files = sorted(folder.glob('*.yaml'))
    if not files:
        raise ValueError('Expected obligations/*.yaml')
    records = {}
    for path in files:
        items = yaml.safe_load(path.read_text())['obligations']
        if not isinstance(items, list):
            raise ValueError('Expected obligations list')
        for item in items:
            validate_fields(item)
            key = item['id']
            if key in records:
                raise ValueError('Duplicate obligation ID')
            if not isinstance(key, str) or not key.strip() or type(item['start']) is not date:
                raise ValueError('Expected text ID and unquoted start date')
            if item['repeat'] not in (*MONTHS, 'weekly', 'once'):
                raise ValueError('Invalid repeat')
            moves = item.get('exceptions', {})
            for original, actual in moves.items():
                if type(original) is not date or type(actual) is not date or not matches(item, original):
                    raise ValueError('Invalid exception or original cycle')
            records[key] = item
    return records


def occurrences(root, start, days):
    if not 1 <= days <= 3660:
        raise ValueError('Expected 1 to 3660 days')
    end = start + timedelta(days=days)
    rows = []
    for key, item in definitions(root).items():
        moves = item.get('exceptions', {})
        until = item.get('until', date.max)
        originals = (start + timedelta(days=n) for n in range(days))
        cycles = [day for day in originals if day not in moves and matches(item, day)]
        for cycle in cycles + list(moves):
            due = moves.get(cycle, cycle)
            if cycle < until and start <= due < end:
                rows.append(dict(id=key, name=item['name'], cycle=cycle.isoformat(), due=due.isoformat()))
    return sorted(rows, key=lambda r: (r['due'], r['id'], r['cycle']))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('root', type=Path)
    parser.add_argument('--start', type=date.fromisoformat, required=True)
    parser.add_argument('--days', type=int, default=30)
    args = parser.parse_args()
    try:
        print(json.dumps(preview(args.root, args.start, args.days)))
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError, yaml.YAMLError):
        parser.error('Invalid schedule directory, obligation or date range')