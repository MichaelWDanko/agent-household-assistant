# Household Tracker

Preview recurring bills and one-time tasks from a local directory. The operator CLI edits YAML schedules, records local completions and previews reminders. The separate dispatcher supports a single verified Photon contact. No recurring job is installed by default.

## Try the fictional household

From this repository with Python 3.9+ and PyYAML installed (install `PyYAML` in a virtual environment if needed):

```sh
python3 preview.py config.example --start 2027-02-01 --days 59
python3 -m unittest discover -s checks
```

Expected calendar:

```json
[["2027-03-02", "dues"], ["2027-03-10", "class"], ["2027-03-30", "dues"]]
```

The February dues move to March 2 without replacing the March 30 occurrence. Each pair is a due date and stable obligation ID. The window starts on the supplied date and defaults to 30 days.

## Use your own schedules

Copy [config.example](config.example/README.md) outside this repository. Pass that directory instead of `config.example`. The calendar reads `obligations/*.yaml`. The reminder simulation also reads member, timezone and reminder settings. Use unique IDs across files. Keep personal data out of this repository, including issue reports and test cases. Git is optional for configuration.

## Local pilot (macOS, fictional members only)

```sh
pilot=$(mktemp -d)
cp -R config.example/. "$pilot/"
python3 tracker.py "$pilot" list 2027-03-01 --days 10
python3 tracker.py "$pilot" dry-run 2027-03-02T08:30:00-05:00 --since 2027-03-01
python3 tracker.py "$pilot" complete dues 2027-02-28 alex scheduled
python3 tracker.py "$pilot" complete dues 2027-02-28 taylor paid
python3 tracker.py "$pilot" dry-run 2027-03-02T18:00:00-05:00 --since 2027-03-01
python3 tracker.py "$pilot" history
```

Use the original `cycle`, not the moved `due` date. Expect two morning previews, one recorded event, an already-completed response and no evening reminders. `--since` limits overdue lookback. Repeating a dry run does not record delivery. Member IDs simulate actors; do not expose this CLI to unattended agents. SQLite history lives under `data/` and is not restored from YAML. `list` shows the calendar including completed items.

`python3 tracker.py --help` lists other commands, including add, rename, move, retire and reopen. Retirement excludes original cycles from its effective date onward. Rewriting YAML can remove comments. Keep local `.schedule.lock` and `.schedule-*/` staging files out of source control.

## Reminder dispatch

Preview without sending: `python3 dispatch.py config.example --since 2027-03-01 --now 2027-03-09T08:30:00-05:00`. `--since` is the earliest due date to include. Omit `--now` to evaluate the current local window. The preview reads existing attempts but creates no database.

`--live` is for a separately verified private installation only. It requires `delivery: true` in household.yaml, `enabled: true` and an exact `target` in private data/pilot.yaml, and a matching sole default-profile Photon direct contact. Only the technical contact is targeted. No scheduler is installed by the command. Accepted, uncertain and interrupted attempts block retries for that recipient and window; inspect uncertain outcomes manually. Only definite failures are retried on subsequent runs.

## Local browser panel

Run `python3 panel.py config.example` and open `http://127.0.0.1:8765/`. Stop with Ctrl-C. Use `--port 0` for an available port. Replace `config.example` with a trusted configuration directory. The panel is read-only but other programs on the same Mac can access it.

The view covers the previous 90 days and 30 days starting today, plus the last 10 active completions. Unreadable or WAL-mode history prevents open-item reporting. Configuration health is not a live scheduler or delivery check.

## Development

See [maintenance rules](AGENTS.md) and [implementation plan](docs/plans/foundation.md). For conversational access follow the [Hermes plugin guide](household_plugin/README.md). The current pilot binds one direct conversation. It is not a two-person rollout. Do not route the operator CLI through chat or grant blanket shell approvals.

## Scheduling model

One dispatcher invocation evaluates the latest elapsed window today. Advance reminders run in the morning; escalation runs morning and evening until completion. The delivery ledger suppresses duplicate attempts per recipient and window, not across different installations. A message already in flight cannot be recalled.

Proposed macOS setup: a per-user LaunchAgent invokes the dispatcher at login and every five minutes with absolute paths, a fixed recovery date and explicit interpreter and Hermes PATH. It exits after each check. Login, power, connectivity and host availability matter. Missed windows are not replayed in bulk. Disable the old host before migration. Verify startup, wake, failure reporting and a live receipt before depending on it. No Git, AI inference or open dashboard is needed for each check.
