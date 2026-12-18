"""Plan consolidated household reminders from occurrence and delivery snapshots."""

import json
from datetime import date, time


def plan(rows, completed, now, recipients, settings, sent):
    """Return one digest per unsent recipient for the latest elapsed local window.

    Advance reminders use the morning window. Both windows apply from the
    escalation threshold through every overdue day until completion.
    """
    clock = now.time()
    if clock >= time.fromisoformat(settings['evening']):
        window = 'evening'
    elif clock >= time.fromisoformat(settings['morning']):
        window = 'morning'
    else:
        return []

    today = now.date()
    lines = []
    for row in rows:
        if (row['id'], row['cycle']) in completed:
            continue
        days_until_due = (date.fromisoformat(row['due']) - today).days
        if days_until_due <= settings['escalation_days'] or (
            window == 'morning' and days_until_due in settings['advance_days']
        ):
            lines.append(f"- {row['name']} (due {row['due']})")
    if not lines:
        return []

    message = 'Household reminders\n' + '\n'.join(lines)
    messages = []
    for recipient in dict.fromkeys(recipients):
        key = json.dumps([today.isoformat(), window, recipient])
        if key not in sent:
            messages.append(dict(key=key, recipient=recipient, text=message))
    return messages
