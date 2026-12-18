# Household Tracker Implementation Plan
Goal: rebuild schedules from portable YAML without Git or messaging. Python 3.9+, PyYAML, local SQLite later.
1. In checks/test_preview.py exercise `python3 preview.py config.example --start 2027-01-01`. Confirm missing CLI, implement read-only calendar in preview.py, rerun `python3 -m unittest discover -s checks`. Test duplicate IDs and exceptions. Never publish the legacy working tree.
2. Next: add locked schedule edits and retirement, then data/household.sqlite3 keyed by stable item and original cycle. Test racing acknowledgements and reopening with temporary data.
3. Test consolidated dry runs and independent recipient failures before implementing trusted messaging, scheduler and localhost diagnostics. No live activation by default.
