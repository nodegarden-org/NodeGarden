"""Pytest collection rules for supported non-pytest test utilities.

The Journal files remain executable standalone qualifications; its API module
also provides the dependency-free ``ASGITestClient`` used by active tests.
The Influx qualification requires a live service with preloaded time series.
"""

collect_ignore = [
    "test_influx_qualification.py",
    "test_journal_api.py",
    "test_journal_migration.py",
]
