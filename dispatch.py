"""Plan or dispatch the current household reminder window."""

import argparse
import json
import os
import re
import sqlite3
import subprocess
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

import digest
import preview
import tracker_state as state


_LEDGER = """
CREATE TABLE IF NOT EXISTS delivery_attempts (
    id INTEGER PRIMARY KEY,
    digest_key TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('started', 'accepted', 'failed', 'unknown')),
    started_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    finished_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS delivery_attempts_active
    ON delivery_attempts (digest_key) WHERE status <> 'failed';
"""
_OUTCOMES = ('accepted', 'failed', 'unknown')
_PHOTON_SETTINGS = ('PHOTON_HOME_CHANNEL', 'PHOTON_ALLOWED_USERS')
_MEDIA = re.compile(r'media\s*:|\[\[(?:audio_as_voice|as_document)\]\]', re.IGNORECASE)


class _UniqueKeysLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        if any(key.tag == 'tag:yaml.org,2002:merge' for key, _ in node.value):
            raise ValueError('Use explicit configuration keys instead of YAML merges')
        mapping = super().construct_mapping(node, deep=deep)
        if len(mapping) != len(node.value):
            raise ValueError('Duplicate configuration key')
        return mapping


def _load(root, path):
    with (root / path).open(encoding='utf-8') as stream:
        document = yaml.load(stream, Loader=_UniqueKeysLoader)
    if not isinstance(document, dict):
        raise ValueError('Expected a YAML mapping')
    return document


def _members(root):
    return _member_ids(_load(root, 'members.yaml'))


def _member_ids(document):
    members = document['members']
    if (not isinstance(members, list) or not members
            or any(not isinstance(member, str) or not member.strip() for member in members)
            or len(members) != len(set(members))):
        raise ValueError('Invalid household members')
    return members


def _plan(root, now, since, recipients, connection):
    settings = _load(root, 'reminders.yaml')
    advance = settings['advance_days']
    escalation = settings['escalation_days']
    if (not isinstance(advance, list)
            or any(type(days) is not int or days < 0 for days in [escalation, *advance])):
        raise ValueError('Invalid reminder intervals')
    morning, evening = (time.fromisoformat(settings[name]) for name in ('morning', 'evening'))
    if morning.tzinfo is not None or evening.tzinfo is not None or morning >= evening:
        raise ValueError('Invalid local reminder windows')
    last = now.date() + timedelta(days=max([escalation, *advance]))
    rows = preview.occurrences(root, since, (last - since).days + 1)
    return digest.plan(rows, state.completed_cycles(connection), now, recipients, settings, set())


def _dry_run(root, now, since, recipients):
    with state.database(root, read_only=True) as connection:
        if connection is not None:
            connection.execute('BEGIN')
        messages = _plan(root, now, since, recipients, connection)
        if connection is None or connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'delivery_attempts'"
        ).fetchone() is None:
            return messages
        return [message for message in messages if connection.execute(
            "SELECT 1 FROM delivery_attempts WHERE digest_key = ? AND status <> 'failed'",
            (message['key'],),
        ).fetchone() is None]


def _claim(connection, root, now, since, recipient):
    with connection:
        # The completion snapshot and claim share a transaction. Commit the claim
        # before invoking delivery so a killed process cannot erase it.
        connection.execute('BEGIN IMMEDIATE')
        messages = _plan(root, now, since, [recipient], connection)
        if not messages:
            return None
        message = messages[0]
        attempt = connection.execute(
            """INSERT INTO delivery_attempts (digest_key, status) VALUES (?, 'started')
               ON CONFLICT DO NOTHING""",
            (message['key'],),
        )
        if attempt.rowcount == 1:
            return attempt.lastrowid, message
        return None


def run(root, now, since, recipients, send):
    """Dispatch with send(member_id, text), or preview read-only with send=None.

    Return per-attempt key, member ID and status for dispatch, or digest plans
    for a preview. A definitive failure permits another attempt in that window.
    """
    root = Path(root)
    if not isinstance(now, datetime) or now.utcoffset() is None:
        raise ValueError('Expected an aware datetime')
    now = now.astimezone(ZoneInfo(_load(root, 'household.yaml')['timezone']))
    if type(since) is not date or since > now.date():
        raise ValueError('Expected a recovery start on or before the local date')
    members = _members(root)
    if not isinstance(recipients, list) or any(member not in members for member in recipients):
        raise ValueError('Expected a list of household member IDs')
    recipients = list(dict.fromkeys(recipients))
    if send is None:
        return _dry_run(root, now, since, recipients)
    if not callable(send):
        raise ValueError('Expected a delivery callback')

    results = []
    with state.database(root) as connection:
        connection.executescript(_LEDGER)
        for recipient in recipients:
            claim = _claim(connection, root, now, since, recipient)
            if claim is None:
                continue
            attempt_id, message = claim
            try:
                status = send(recipient, message['text'])
            except Exception:
                # The callback may have sent before raising.
                status = 'unknown'
            if not isinstance(status, str) or status not in _OUTCOMES:
                status = 'unknown'
            with connection:
                connection.execute(
                    """UPDATE delivery_attempts
                       SET status = ?, finished_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                       WHERE id = ?""",
                    (status, attempt_id),
                )
            results.append(dict(key=message['key'], recipient=recipient, status=status))
    return results


def _pilot_route(root):
    household = _load(root, 'household.yaml')
    if household.get('delivery') is not True:
        raise ValueError('Household delivery is disabled')
    pilot = _load(root, 'data/pilot.yaml')
    membership = _load(root, 'members.yaml')
    member = membership.get('technical_contact')
    phone = pilot.get('target')
    if (pilot.get('enabled') is not True or member not in _member_ids(membership)
            or not isinstance(phone, str) or not re.fullmatch(r'\+[1-9][0-9]{5,14}', phone)):
        raise ValueError('Invalid single-recipient Photon pilot')
    return member, phone


def photon_sender(root, *, execute=subprocess.run):
    """Validate Hermes's default profile and return its sole pilot member and sender."""
    root = Path(root)
    member, phone = _pilot_route(root)
    target = 'any;-;' + phone
    # Let Hermes resolve its default profile. Parent-shell overrides could hide
    # a different persisted value during config get.
    env = {key: value for key, value in os.environ.items()
           if key not in (*_PHOTON_SETTINGS, 'HERMES_HOME')}

    def command(*args, body=''):
        result = execute(['hermes', '-p', 'default', *args], input=body,
                         capture_output=True, encoding='utf-8', timeout=60, env=env)
        if result.returncode != 0:
            raise ValueError('Hermes command failed')
        return json.loads(result.stdout)

    try:
        for setting in _PHOTON_SETTINGS:
            if command('config', 'get', setting, '--json', '--raw') != phone:
                raise ValueError('Photon profile routing does not match the pilot')
        directory = command('send', '--list', 'photon', '--json')['platforms']
        entries = directory['photon']
        if (set(directory) != {'photon'} or not isinstance(entries, list) or len(entries) != 1
                or not isinstance(entries[0], dict)):
            raise ValueError('Expected one discovered Photon destination')
        entry = entries[0]
        ids = [entry[key] for key in ('id', 'chat_id') if key in entry]
        if (not ids or any(value != target for value in ids)
                or entry.get('type', 'dm') != 'dm' or entry.get('thread_id') is not None):
            raise ValueError('Listed Photon destination does not match the pilot')
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError) as exc:
        raise ValueError('Cannot verify the sole Photon pilot destination') from exc

    def send(recipient, text):
        if recipient != member or not text.strip() or _MEDIA.search(text):
            return 'failed'
        try:
            if _pilot_route(root) != (member, phone):
                return 'failed'
        except (OSError, ValueError, KeyError, TypeError, yaml.YAMLError):
            return 'failed'
        try:
            reply = command('send', '--to', 'photon:' + target, '--json', '--file', '-', body=text)
        except FileNotFoundError:
            return 'failed'
        except (OSError, subprocess.SubprocessError, ValueError):
            return 'unknown'
        if (isinstance(reply, dict) and reply.get('success') is True
                and isinstance(reply.get('message_id'), str) and reply['message_id'].strip()
                and reply.get('chat_id', target) == target
                and not any(reply.get(flag) for flag in (
                    'error', 'skipped', 'partial_success', 'ambiguous', 'delivery_unconfirmed',
                    'warnings', 'media_delivered', 'media_dropped',
                ))):
            return 'accepted'
        return 'unknown'

    return member, send


def main(argv=None, *, execute=subprocess.run):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('root', type=Path, help='Household configuration directory')
    cli.add_argument('--since', type=date.fromisoformat, required=True,
                     help='Explicit recovery start: earliest due date to include')
    cli.add_argument('--now', type=datetime.fromisoformat,
                     help='Evaluate at this offset-aware timestamp instead of the current time')
    cli.add_argument('--recipient', action='append', help='Limit the preview to a member ID')
    cli.add_argument('--live', action='store_true', help='Use the configured single-recipient pilot')
    args = cli.parse_args(argv)

    try:
        now = args.now if args.now is not None else datetime.now().astimezone()
        if args.live:
            if args.recipient is not None or args.root.resolve() == Path(__file__).with_name(
                'config.example'
            ).resolve():
                raise ValueError('Live delivery requires the private pilot route')
            member, send = photon_sender(args.root, execute=execute)
            results = run(args.root, now, args.since, [member], send)
        else:
            results = run(args.root, now, args.since, args.recipient or _members(args.root), None)
    except (OSError, ValueError, TypeError, LookupError, AttributeError, OverflowError,
            sqlite3.Error, yaml.YAMLError):
        cli.error('Check the household configuration, dates, state and Photon pilot routing')
    print(json.dumps(results))
    return int(any(result.get('status') in ('failed', 'unknown') for result in results))


if __name__ == '__main__':
    raise SystemExit(main())
