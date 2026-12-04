"""The private-data guard: the file names and the content shapes it has to refuse."""

import pytest

from tools.check_no_private_data import is_violation, line_findings


def findings(line):
    return line_findings("compose.yaml", 1, line.encode())


def test_the_apps_own_secret_variable_is_found_unquoted():
    assert findings(f"HEALTH_INFO_SECRET_KEY={'k' * 40}")


def test_a_quoted_secret_is_found():
    assert findings(f'SECRET_KEY = "{"a" * 40}"')


def test_a_value_that_names_itself_a_placeholder_is_excused():
    assert not findings("HEALTH_INFO_SECRET_KEY=synthetic-production-key-not-for-real-0000")


def test_a_value_too_short_to_be_a_key_is_not_a_secret():
    assert not findings("HEALTH_INFO_SECRET_KEY=short")


@pytest.mark.parametrize(
    "path",
    [
        "records/export.json",
        "records/export.ndjson",
        "records/export.csv",
        "records/health.sqlite3",
        "records/health.sqlite3-wal",
        "notes.xlsx",
        ".env.local",
        "planning/notes.md",
    ],
)
def test_an_export_or_a_key_file_is_refused_by_name(path):
    assert is_violation(path)


def test_the_documented_example_is_the_one_allowed_name():
    assert not is_violation(".env.example")


def test_an_ordinary_source_file_is_allowed():
    assert not is_violation("records/api/core.py")
