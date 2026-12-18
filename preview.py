"""Read-only household calendar. No database, network or delivery."""
import argparse
import calendar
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
    folder = root / 'obligations'
    files = sorted(folder.glob('*.yaml'))
    if not files or not 1 <= days <= 3660:
        raise ValueError('Expected obligations/*.yaml and 1 to 3660 days')
    end = start + timedelta(days=days)
    seen = set()
    rows = []
    for path in files:
        items = yaml.safe_load(path.read_text())['obligations']
        if not isinstance(items, list):
            raise ValueError('Expected obligations list')
        for item in items:
            key = item['id']
            if key in seen:
                raise ValueError('Duplicate obligation ID')
            seen.add(key)
            if not isinstance(key, str) or not key.strip() or type(item['start']) is not date:
                raise ValueError('Expected text ID and unquoted start date')
            if item['repeat'] not in (*MONTHS, 'weekly', 'once'):
                raise ValueError('Invalid repeat')
            moves = item.get('exceptions', {})
            for original, actual in moves.items():
                if not matches(item, original):
                    raise ValueError('Exception must target an occurrence')
                if start <= actual < end:
                    rows.append((actual.isoformat(), key))
            for offset in range(days):
                day = start + timedelta(days=offset)
                if day not in moves and matches(item, day):
                    rows.append((day.isoformat(), key))
    return sorted(rows)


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
