# Fictional household
From the application root with Python 3.9+ and PyYAML: `python3 preview.py config.example --start 2027-02-01 --days 59`. Output pairs contain date and stable ID. Copy this directory outside the project before customization. No delivery or database is used. Only obligations/*.yaml is read at this stage; other settings describe future behavior.

Use unique text IDs and unquoted ISO dates. Repeat: once, weekly, monthly, quarterly, semiannual or yearly. Short months clamp to the last day; month_end: true selects the last day for month-based rules. Exceptions map original dates to replacement dates, not permanent changes.
