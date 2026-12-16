"""A pasted table is parsed once, written once, and a second paste adds nothing."""

import csv
from datetime import datetime
from decimal import Decimal
from io import StringIO
from zoneinfo import ZoneInfo

import pytest
from django.urls import reverse

from records import importing
from records import models as M

HEADER = (
    "panel",
    "analyte",
    "analyte_reported",
    "value",
    "value_text",
    "unit",
    "ref_low",
    "ref_high",
    "fasting",
    "collected_at",
    "lab_name",
    "qualifier",
    "out_of_range",
    "source_file",
)
MOMENT = "2026-09-17T12:04"


def table(*rows, header=HEADER):
    """The paste as a spreadsheet exports it: one header line, one dict per row."""
    out = StringIO()
    writer = csv.DictWriter(out, fieldnames=header, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue()


def line(**cells):
    return {name: cells.get(name, "") for name in HEADER}


ALAT = line(
    panel="1177 Journalen",
    analyte="B-ALAT",
    analyte_reported="P—ALAT",
    value="0,45",
    unit="µkat/L",
    ref_high="1,1",
    collected_at=MOMENT,
    source_file="2026-09-17 (1).pdf",
)
CENSORED = line(
    panel="1177 Journalen",
    analyte="Pt-eGFR(krea)relativ",
    analyte_reported="Pt-eGFR(Krea)relativ",
    value="90",
    unit="mL/min/1,73m²",
    ref_low="80",
    collected_at=MOMENT,
    qualifier=">",
)
DIPSTICK = line(
    panel="1177 Journalen",
    analyte="U-Blod",
    analyte_reported="Urinsticka",
    value_text="neg",
    collected_at=MOMENT,
)
PASTE = table(ALAT, CENSORED, DIPSTICK)


def post(client, text, **extra):
    body = {"rows": text, "panel": "", "lab_name": ""}
    body.update(extra)
    return client.post(reverse("records:labs_import"), body)


def write(client, text, **extra):
    """Preview, then confirm the paste the preview showed, as the page does."""
    shown = post(client, text, **extra)
    return post(client, text, confirm="1", previewed=shown.context["preview"]["digest"], **extra)


def test_a_pasted_table_lands_with_its_code_its_unit_and_its_marks_folded(user, logged_in):
    shown = post(logged_in, PASTE)

    assert shown.status_code == 200
    assert shown.context["errors"] == []
    assert shown.context["preview"]["fresh"] == 3

    written = write(logged_in, PASTE)

    assert written.status_code == 303
    assert written["Location"] == "/labs"
    rows = M.Lab._default_manager.filter(user=user)
    assert rows.count() == 3
    alat = rows.get(analyte="P—ALAT")
    assert (alat.analyte_code, alat.value, alat.unit) == ("P-ALAT", Decimal("0.4500"), "µkat/L")
    assert (alat.ref_high, alat.qualifier, alat.panel) == (Decimal("1.1000"), "", "1177 Journalen")
    censored = rows.get(analyte="Pt-eGFR(Krea)relativ")
    assert (censored.qualifier, censored.value, censored.unit) == (
        ">",
        Decimal("90"),
        "mL/min/1.73m²",
    )
    dipstick = rows.get(analyte="Urinsticka")
    assert (dipstick.value, dipstick.value_text) == (None, "neg")


def test_a_mark_printed_beside_the_number_becomes_the_qualifier(user, logged_in):
    marked = line(
        panel="Egen provtagning",
        analyte_reported="Pt-eGFR(Krea)relativ",
        value="<45",
        unit="mL/min/1,73m²",
        collected_at=MOMENT,
    )

    write(logged_in, table(marked))

    row = M.Lab._default_manager.get(user=user)
    assert (row.qualifier, row.value) == ("<", Decimal("45"))


@pytest.mark.parametrize("delimiter", [";", "\t"])
def test_a_semicolon_or_tab_separated_paste_is_read_too(user, delimiter):
    cells = [
        ("panel", "analyte_reported", "value", "unit", "collected_at"),
        ("Egen", "P-ALAT", "0,45", "µkat/L", MOMENT),
    ]

    rows, errors = importing.parse("\n".join(delimiter.join(row) for row in cells), user=user)

    assert errors == []
    assert (rows[0]["analyte"], rows[0]["value"], rows[0]["unit"]) == (
        "P-ALAT",
        Decimal("0.45"),
        "µkat/L",
    )


def test_a_pasted_table_is_written_only_as_previewed(user, logged_in):
    digest = post(logged_in, table(ALAT)).context["preview"]["digest"]

    stale = post(logged_in, table(ALAT, CENSORED), confirm="1", previewed=digest)

    assert stale.context["preview"]["fresh"] == 2
    assert "changed after the preview" in stale.context["errors"][0][1]
    assert not M.Lab._default_manager.filter(user=user).exists()

    post(
        logged_in, table(ALAT, CENSORED), confirm="1", previewed=stale.context["preview"]["digest"]
    )

    assert M.Lab._default_manager.filter(user=user).count() == 2


def test_the_same_table_pasted_again_writes_nothing(user, logged_in):
    write(logged_in, PASTE)

    again = post(logged_in, PASTE)

    assert again.context["preview"]["fresh"] == 0
    assert again.context["preview"]["held"] == 3

    confirmed = write(logged_in, PASTE)

    assert confirmed.status_code == 303
    assert M.Lab._default_manager.filter(user=user).count() == 3


def test_a_row_this_account_already_holds_without_a_key_counts_as_saved(user, logged_in):
    M.Lab._default_manager.create(
        user=user,
        panel="1177 Journalen",
        analyte="P—ALAT",
        value=Decimal("0.45"),
        unit="µkat/L",
        ref_high=Decimal("1.1"),
        collected_at=datetime.fromisoformat(MOMENT).replace(tzinfo=ZoneInfo("Europe/Stockholm")),
    )

    response = post(logged_in, table(ALAT))

    assert response.context["preview"]["held"] == 1
    assert response.context["preview"]["fresh"] == 0


def test_a_naive_time_is_read_in_the_account_zone(user, logged_in):
    M.Person._default_manager.create(user=user, timezone="Europe/Stockholm")

    write(logged_in, table(ALAT))

    row = M.Lab._default_manager.get(user=user)
    assert row.collected_at == datetime(2026, 9, 17, 12, 4, tzinfo=ZoneInfo("Europe/Stockholm"))


def test_a_row_held_under_a_unit_the_model_folds_counts_as_saved(user, logged_in):
    held = M.Lab(
        user=user,
        panel="1177 Journalen",
        analyte="Pt-eGFR(Krea)relativ",
        value=Decimal("90"),
        unit="mL/min/1,73m²",
        collected_at=datetime.fromisoformat(MOMENT).replace(tzinfo=ZoneInfo("Europe/Stockholm")),
    )
    held.full_clean()
    held.save()

    response = post(logged_in, table(CENSORED))

    assert held.unit == "mL/min/1.73m²"
    assert response.context["preview"]["held"] == 1
    assert response.context["preview"]["fresh"] == 0


def test_a_row_held_under_another_spelling_of_its_name_counts_as_saved(user, logged_in):
    write(logged_in, table(ALAT))

    response = post(logged_in, table({**ALAT, "analyte_reported": "P-ALAT"}))

    assert response.context["preview"]["held"] == 1
    assert response.context["preview"]["fresh"] == 0


def test_a_table_with_no_panel_column_needs_the_panel_field(user, logged_in):
    cells = table(
        line(analyte_reported="P-ALAT", value="0.45", collected_at=MOMENT),
        header=("analyte_reported", "value", "collected_at"),
    )

    response = post(logged_in, cells)

    assert response.context["errors"] == [(2, "no panel for this row; fill the panel field")]


def test_an_export_pasted_with_its_byte_order_mark_is_read(user, logged_in):
    header = ("analyte_reported", "value", "unit", "panel", "collected_at")
    cells = table(
        line(
            analyte_reported="P-ALAT",
            value="0.45",
            unit="µkat/L",
            panel="Egen",
            collected_at=MOMENT,
        ),
        header=header,
    )

    response = post(logged_in, "\ufeff" + cells)

    assert response.context["errors"] == []
    assert response.context["preview"]["fresh"] == 1


def test_a_panel_or_lab_typed_after_the_preview_is_refused_too(user, logged_in):
    digest = post(logged_in, table(ALAT)).context["preview"]["digest"]

    for extra in ({"panel": "Egen provtagning"}, {"lab_name": "Vårdcentralen"}):
        stale = post(logged_in, table(ALAT), confirm="1", previewed=digest, **extra)

        assert "changed after the preview" in stale.context["errors"][0][1]
        assert not M.Lab._default_manager.filter(user=user).exists()


@pytest.mark.parametrize(
    "cells, reason",
    [
        ({"value": "0.45", "unit": "µkat/L", "collected_at": MOMENT}, "no printed analyte name"),
        ({"analyte_reported": "P-ALAT", "collected_at": MOMENT}, "number or a word"),
        (
            {
                "analyte_reported": "P-ALAT",
                "value": "0.45",
                "value_text": "neg",
                "collected_at": MOMENT,
            },
            "number or a word",
        ),
        ({"analyte_reported": "P-ALAT", "value": "abc", "collected_at": MOMENT}, "is not a number"),
        ({"analyte_reported": "P-ALAT", "value": "0.45", "collected_at": "i går"}, "is not a date"),
        (
            {
                "analyte_reported": "P-ALAT",
                "value": "0.45",
                "fasting": "kanske",
                "collected_at": MOMENT,
            },
            "fasting flag",
        ),
    ],
)
def test_one_bad_line_refuses_the_whole_paste(user, logged_in, cells, reason):
    response = post(logged_in, table(line(**cells), CENSORED))

    assert response.status_code == 200
    assert any(reason in message for _, message in response.context["errors"])
    assert not M.Lab._default_manager.filter(user=user).exists()


def test_a_row_the_model_refuses_names_its_line_once_and_writes_nothing(user, logged_in):
    marked_word = line(
        panel="1177 Journalen",
        analyte_reported="Urinsticka",
        value_text="neg",
        qualifier=">",
        collected_at=MOMENT,
    )

    response = write(logged_in, table(ALAT, marked_word))

    assert response.context["errors"] == [(3, "A censor mark belongs to a number, not to text.")]
    assert not M.Lab._default_manager.filter(user=user).exists()


def test_two_identical_lines_are_refused_with_both_numbers(user, logged_in):
    response = post(logged_in, table(ALAT, ALAT))

    assert list(response.context["errors"]) == [(3, "repeats line 2 exactly")]


def test_columns_this_app_does_not_store_are_ignored(user, logged_in):
    response = post(logged_in, PASTE)

    rows = response.context["preview"]["rows"]
    assert [row["analyte"] for row in rows] == ["P—ALAT", "Pt-eGFR(Krea)relativ", "Urinsticka"]
    assert rows[0]["reference"] == {"mark": "<", "high": Decimal("1.1")}


def test_a_panel_and_a_lab_can_be_supplied_for_a_table_that_has_none(user, logged_in):
    cells = table(
        line(analyte_reported="P-ALAT", value="0.45", collected_at=MOMENT),
        header=("analyte_reported", "value", "collected_at"),
    )

    write(logged_in, cells, panel="Egen provtagning", lab_name="Vårdcentralen")

    row = M.Lab._default_manager.get(user=user)
    assert (row.panel, row.lab_name) == ("Egen provtagning", "Vårdcentralen")


def test_every_import_leaves_one_audit_row_naming_the_count(user, logged_in):
    write(logged_in, PASTE)

    entry = M.AuditEntry._default_manager.get(user=user)
    assert (entry.action, entry.object_kind, entry.detail) == (
        "create",
        "records.Lab",
        {"imported": 3},
    )


def test_a_paste_with_no_result_rows_says_so(user, logged_in):
    response = post(logged_in, table(), confirm="1")

    assert response.context["errors"] == [(1, "The paste holds no result rows.")]


def test_the_import_screen_needs_a_session(client):
    response = client.get(reverse("records:labs_import"))

    assert response.status_code == 302
    assert response["Location"].startswith("/login/")


def test_the_key_is_the_printed_reading_not_the_code(user):
    once, errors = importing.parse(table(ALAT), user=user)
    twice, _ = importing.parse(table(ALAT), user=user)
    spelled, _ = importing.parse(table({**ALAT, "analyte_reported": "P-ALAT"}), user=user)
    later, _ = importing.parse(table({**ALAT, "collected_at": "2026-09-18T12:04"}), user=user)

    assert errors == []
    assert once[0]["analyte"] == "P—ALAT"
    assert len(once[0]["idempotency_key"]) == 64
    assert once[0]["idempotency_key"] == twice[0]["idempotency_key"]
    assert spelled[0]["idempotency_key"] != once[0]["idempotency_key"]
    assert later[0]["idempotency_key"] != once[0]["idempotency_key"]
