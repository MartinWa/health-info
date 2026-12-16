"""A pasted table of results, parsed into rows a second paste cannot duplicate."""

import csv
import hashlib
from datetime import datetime
from decimal import Decimal, InvalidOperation
from io import StringIO

from django.core.exceptions import ValidationError as DjangoValidationError
from django.utils import timezone

from records import models as M
from records import registries as R
from records import schedule as S

FIELDS = (
    "analyte",
    "value",
    "value_text",
    "unit",
    "ref_low",
    "ref_high",
    "qualifier",
    "fasting",
    "collected_at",
    "panel",
    "lab_name",
)
TRUE = {"1", "true", "yes", "ja", "j", "fastande"}
FALSE = {"0", "false", "no", "nej", "n"}


def _cell(row, *names):
    for name in names:
        text = (row.get(name) or "").strip()
        if text:
            return text
    return ""


def _number(text):
    """(number, censor mark) from a printed cell, comma or dot; ``(None, "")`` when empty."""
    text = text.strip().replace(" ", "").replace(",", ".")
    mark = ""
    if text[:1] in ("<", ">"):
        mark, text = text[0], text[1:]
    if not text:
        return None, mark
    try:
        return Decimal(text), mark
    except InvalidOperation as exc:
        raise ValueError(f"{text!r} is not a number") from exc


def _moment(text, zone):
    try:
        value = datetime.fromisoformat(text.strip())
    except ValueError as exc:
        raise ValueError(f"{text!r} is not a date and time") from exc
    return value if value.tzinfo else timezone.make_aware(value, zone)


def _flag(text):
    text = text.strip().lower()
    if not text:
        return None
    if text in TRUE:
        return True
    if text in FALSE:
        return False
    raise ValueError(f"{text!r} is not a fasting flag")


def _reference(row):
    """The parsed bounds, in the shape the template include already reads."""
    low, high = row["ref_low"], row["ref_high"]
    if low is not None and high is not None:
        return {"low": low, "high": high}
    if high is not None:
        return {"mark": "<", "high": high}
    return {"mark": ">", "low": low} if low is not None else None


def _fingerprint(row):
    """One digest per result: the printed name, the number or the word, the unit, the time."""
    number = "" if row["value"] is None else format(row["value"].normalize(), "f")
    when = row["collected_at"].isoformat()
    parts = [row["analyte"], number, row["value_text"] or "", row["unit"], when]
    return hashlib.sha256("|".join(parts).encode()).hexdigest()


def _row(row, line, zone, panel, lab_name):
    analyte = _cell(row, "analyte_reported", "analyte")
    if not analyte:
        raise ValueError("no printed analyte name")
    collected = _moment(_cell(row, "collected_at", "taken_at"), zone)
    number, mark = _number(_cell(row, "value"))
    word = _cell(row, "value_text")
    if (number is None) == (word == ""):
        raise ValueError("a result needs a number or a word, not both")
    row_low, _ = _number(_cell(row, "ref_low", "low"))
    row_high, _ = _number(_cell(row, "ref_high", "high"))
    parsed = {
        "line": line,
        "analyte": analyte,
        "value": number,
        "value_text": word or None,
        "unit": _cell(row, "unit", "enhet"),
        "ref_low": row_low,
        "ref_high": row_high,
        "qualifier": _cell(row, "qualifier") or mark,
        "fasting": _flag(_cell(row, "fasting", "fastande")),
        "collected_at": collected,
        "panel": _cell(row, "panel") or panel,
        "lab_name": _cell(row, "lab_name", "lab") or lab_name,
    }
    if not parsed["panel"]:
        raise ValueError("no panel for this row; fill the panel field")
    parsed["idempotency_key"] = _fingerprint(parsed)
    parsed["reference"] = _reference(parsed)
    return parsed


def _reader(text):
    """A spreadsheet paste arrives with tabs, a Swedish export with semicolons."""
    try:
        dialect = csv.Sniffer().sniff(text[:2048], delimiters=",;\t")
    except csv.Error:
        dialect = "excel"
    return csv.DictReader(StringIO(text), dialect=dialect)


def parse(text, *, user, panel="", lab_name=""):
    """(rows, [(line, reason)]): every column this app does not store is ignored."""
    reader = _reader(text.lstrip("\ufeff"))
    if not reader.fieldnames:
        return [], [(1, "Paste a table with a header line.")]
    zone = S.account_timezone(user)
    rows, errors = [], []
    for line, raw in enumerate(reader, start=2):
        cells = {(key or "").strip().lower(): value for key, value in raw.items()}
        try:
            rows.append(_row(cells, line, zone, panel, lab_name))
        except ValueError as exc:
            errors.append((line, str(exc)))
    seen = {}
    for row in rows:
        first = seen.setdefault(row["idempotency_key"], row["line"])
        if first != row["line"]:
            errors.append((row["line"], f"repeats line {first} exactly"))
    return rows, errors


def _holds(user, row):
    """A row written before keys existed still counts as held when every folded field matches."""
    return M.Lab._default_manager.filter(
        user=user,
        analyte_code=R.canonical_analyte(row["analyte"]),
        value=row["value"],
        value_text=row["value_text"],
        unit=R.canonical_lab_unit(row["unit"]),
        collected_at=row["collected_at"],
    ).exists()


def annotate(user, rows):
    """Mark each row ``present`` when this account already holds it, keyed or not."""
    keys = {row["idempotency_key"] for row in rows}
    stored = set(
        M.Lab._default_manager.filter(user=user, idempotency_key__in=keys).values_list(
            "idempotency_key", flat=True
        )
    )
    for row in rows:
        row["present"] = row["idempotency_key"] in stored or _holds(user, row)
    return rows


class RowRefused(ValueError):
    """A row the model refuses, with the line of the paste it came from."""

    def __init__(self, line, reason):
        super().__init__(reason)
        self.line = line
        self.reason = reason


def write(user, rows):
    """Save these rows in the caller's transaction; returns the first one written, or None."""
    first = None
    for row in rows:
        lab = M.Lab(
            user=user,
            idempotency_key=row["idempotency_key"],
            **{field: row[field] for field in FIELDS},
        )
        try:
            lab.full_clean()
        except DjangoValidationError as exc:
            raise RowRefused(row["line"], exc.messages[0]) from exc
        lab.save()
        first = first or lab
    return first
