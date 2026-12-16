"""One test, one series: the printed analyte name folds onto a code and a family."""

import importlib
from datetime import datetime
from decimal import Decimal

import pytest
from django.apps import apps
from django.urls import reverse
from django.utils import timezone

from records import models as M
from records import registries as R
from records import views as V

SPELLINGS = (
    "B-Hemoglobin",
    "B-Hb",
    "B-Hemoglobin (Hb)",
    "B—Hemoglobin (Hb)",
    "B-Hemoglobin(Hb)",
)


def lab(user, analyte, value="1.0", unit="mmol/L", at="2026-09-17T12:04", **overrides):
    values = {
        "user": user,
        "panel": "Metabolic",
        "analyte": analyte,
        "value": None if value is None else Decimal(value),
        "unit": unit,
        "collected_at": timezone.make_aware(datetime.fromisoformat(at)),
    }
    values.update(overrides)
    for field in ("ref_low", "ref_high"):
        if values.get(field) is not None:
            values[field] = Decimal(values[field])
    return M.Lab._default_manager.create(**values)


def backfill():
    module = importlib.import_module("records.migrations.0019_lab_analyte_identity")
    module.backfill(apps, None)


def refold():
    module = importlib.import_module("records.migrations.0020_refold_analyte_code")
    module.refold(apps, None)


def test_the_five_hemoglobin_spellings_fold_to_one_code_and_one_family():
    codes = {R.canonical_analyte(name) for name in SPELLINGS}

    assert codes == {"B-Hemoglobin"}
    assert {R.analyte_family(code) for code in codes} == {"B-Hemoglobin"}


def test_every_canonical_code_is_a_key_of_its_own_table():
    for code in set(R.LAB_ANALYTES.values()):
        assert R.canonical_analyte(code) == code, f"{code} is not a key of itself"


def test_an_unknown_analyte_folds_to_itself_and_never_raises():
    assert R.canonical_analyte("Fritt hemoglobin") == "Fritt hemoglobin"
    assert R.analyte_family("Fritt hemoglobin") == "Fritt hemoglobin"


def test_plasma_and_serum_of_one_test_are_one_family_and_urine_is_not():
    assert R.analyte_family("S-ALAT") == R.analyte_family("P-ALAT")
    assert R.analyte_family("U-Albumin") != R.analyte_family("S-Albumin")
    assert R.analyte_family("B-Kalium ABL/PNA") != R.analyte_family("S-Kalium")


def test_a_saved_row_carries_the_folded_code_and_keeps_the_printed_name(user):
    row = lab(user, "P—ALAT", "0.45")

    row.refresh_from_db()
    assert (row.analyte, row.analyte_code) == ("P—ALAT", "P-ALAT")


def test_the_analyte_page_shows_one_family_however_it_was_spelled(user, logged_in):
    lab(user, "P—ALAT", "0.50", at="2026-03-12T08:47")
    lab(user, "S-ALAT", "0.45", at="2026-09-17T12:04")
    lab(user, "P-Kreatinin", "72", unit="µmol/L")

    response = logged_in.get(reverse("records:labs_analyte", args=["P-ALAT"]))

    assert response.status_code == 200
    assert [row["value"] for row in response.context["rows"]] == [Decimal("0.45"), Decimal("0.50")]
    assert [len(chart["dots"]) for chart in response.context["charts"]] == [2]


def test_a_hand_typed_spelling_reaches_the_same_page(user, logged_in):
    lab(user, "P-ALAT", "0.45")

    response = logged_in.get(reverse("records:labs_analyte", args=["P—ALAT"]))

    assert response.status_code == 200
    assert [row["value"] for row in response.context["rows"]] == [Decimal("0.45")]


def test_another_accounts_analyte_page_is_empty(user, other_client):
    lab(user, "P-ALAT", "0.45")

    assert other_client.get(reverse("records:labs_analyte", args=["ALAT"])).status_code == 404


def test_the_chart_is_on_the_analyte_page_and_gone_from_the_panel_page(user, logged_in):
    row = lab(user, "P-ALAT", "0.50")
    lab(user, "P-ALAT", "0.45", at="2026-11-17T08:00")

    panel = logged_in.get(reverse("records:labs_detail", args=[row.pk]))
    analyte = logged_in.get(reverse("records:labs_analyte", args=["ALAT"]))

    assert "charts" not in panel.context
    assert 'class="chart"' not in panel.content.decode()
    assert 'class="chart"' in analyte.content.decode()


def test_the_labs_page_groups_one_family_from_two_panels_and_drops_empty_groups(user, logged_in):
    lab(user, "P-ALAT", "0.45")
    lab(user, "S-ALAT", "0.50", at="2026-03-12T08:47")

    response = logged_in.get(reverse("records:labs_list"))

    groups = response.context["groups"]
    liver = next(group for group in groups if group["label"] == "Leverstatus")
    assert [(row["label"], row["count"]) for row in liver["rows"]] == [("ALAT", 2)]
    assert all(group["rows"] for group in groups)


def test_an_unlisted_printed_name_keeps_a_page_of_its_own(user, logged_in):
    lab(user, "Fritt hemoglobin", "0.2")

    response = logged_in.get(reverse("records:labs_analyte", args=["Fritt hemoglobin"]))

    assert response.status_code == 200
    assert [row["value"] for row in response.context["rows"]] == [Decimal("0.2")]
    groups = logged_in.get(reverse("records:labs_list")).context["groups"]
    assert [(group["label"], group["count"]) for group in groups] == [("", 1)]


@pytest.mark.parametrize(
    "value, low, high, outside",
    [
        ("5", "1", "3", True),
        ("2", "1", "3", False),
        ("1", "1", "3", False),
        ("3", "1", "3", False),
        ("90", "80", None, False),
    ],
)
def test_the_outside_rule_is_the_one_the_portal_marker_agrees_with(user, value, low, high, outside):
    row = lab(user, "P-ALAT", value, ref_low=low, ref_high=high)

    assert V._outside_reference(row) is outside


@pytest.mark.parametrize(
    "value, qualifier, low, high, outside",
    [
        ("5", ">", None, "4", True),
        ("1", "<", "2", None, True),
        ("5", "<", None, "5", False),
        ("90", ">", "80", None, False),
    ],
)
def test_a_censored_value_is_outside_only_when_it_crosses(
    user, value, qualifier, low, high, outside
):
    row = lab(user, "Pt-eGFR", value, qualifier=qualifier, ref_low=low, ref_high=high)

    assert V._outside_reference(row) is outside


def test_a_censored_value_prints_its_mark_beside_the_bound(user, logged_in):
    lab(user, "Pt-eGFR", "90", qualifier=">", ref_low="80", unit="mL/min/1.73m²")

    body = logged_in.get(reverse("records:labs_analyte", args=["Pt-eGFR"])).content.decode()

    assert "&gt;90" in body
    assert "&gt;80" in body


def test_the_analyte_page_prints_decimals_the_way_the_language_does(user, logged_in):
    lab(user, "P-ALAT", "0.45", ref_high="1.1")
    url = reverse("records:labs_analyte", args=["ALAT"])

    logged_in.cookies["django_language"] = "sv"
    swedish = logged_in.get(url).content.decode()
    logged_in.cookies["django_language"] = "en"
    english = logged_in.get(url).content.decode()

    assert "0,45" in swedish
    assert "&lt;1,1" in swedish
    assert "0.45" not in swedish
    assert "0.45" in english
    assert "&lt;1.1" in english


def test_the_backfill_codes_a_row_written_before_the_column(user):
    row = lab(user, "B—EVF", "0.42", unit="")
    M.Lab._default_manager.filter(pk=row.pk).update(analyte_code="")

    backfill()

    row.refresh_from_db()
    assert row.analyte_code == "B-EVF"


def test_the_backfill_leaves_a_known_row_meaning_unchanged(user):
    row = lab(user, "P-Kreatinin", "72", unit="µmol/L", ref_high="90")
    before = (row.analyte, row.value, row.unit, row.ref_high)
    M.Lab._default_manager.filter(pk=row.pk).update(analyte_code="")

    backfill()

    row.refresh_from_db()
    assert row.analyte_code == "P-Kreatinin"
    assert (row.analyte, row.value, row.unit, row.ref_high) == before


def test_the_api_narrows_labs_to_one_family_and_one_window(user, api):
    lab(user, "P-ALAT", "0.50", at="2026-03-12T08:47")
    lab(user, "S-ALAT", "0.45", at="2026-09-17T12:04")
    lab(user, "P-Kreatinin", "72", unit="µmol/L", at="2026-09-17T12:04")

    family = api.get("/api/v1/labs", {"analyte": "P—ALAT"})
    window = api.get("/api/v1/labs", {"start": "2026-09-01", "end": "2026-09-30"})

    assert family.status_code == 200, family.json()
    assert {row["analyte"] for row in family.json()["items"]} == {"P-ALAT", "S-ALAT"}
    assert window.status_code == 200, window.json()
    assert {row["analyte"] for row in window.json()["items"]} == {"S-ALAT", "P-Kreatinin"}


def test_a_spelling_the_table_does_not_know_still_answers_its_family(user, logged_in, api):
    lab(user, "S-Triglycerider", "1.2")
    lab(user, "P-Triglycerider", "1.4", at="2026-03-12T08:47")

    page = logged_in.get(reverse("records:labs_analyte", args=["Triglycerider"]))
    filtered = api.get("/api/v1/labs", {"analyte": "S-Triglycerider"})

    assert [row["value"] for row in page.context["rows"]] == [Decimal("1.2"), Decimal("1.4")]
    assert filtered.status_code == 200, filtered.json()
    assert {row["analyte"] for row in filtered.json()["items"]} == {
        "S-Triglycerider",
        "P-Triglycerider",
    }


def test_each_unit_draws_its_own_series_and_the_note_counts_them(user, logged_in):
    lab(user, "P-Hemoglobin", "140", unit="g/L", at="2026-03-12T08:47")
    lab(user, "P-Hemoglobin", "142", unit="g/L", at="2026-06-12T08:47")
    lab(user, "P-Hemoglobin", "14.1", unit="g/dL", at="2026-09-12T08:47")
    lab(user, "P-Hemoglobin", "13.9", unit="g/dL", at="2026-11-12T08:47")

    response = logged_in.get(reverse("records:labs_analyte", args=["Hemoglobin"]))

    charts = response.context["charts"]
    assert [chart["unit"] for chart in charts] == ["g/dL", "g/L"]
    assert [len(chart["dots"]) for chart in charts] == [2, 2]
    assert "each unit is drawn as its own series" in response.content.decode()


def test_a_group_count_and_its_history_page_agree(user, logged_in):
    lab(user, "B-Hb", "140", unit="g/L")
    lab(user, "B—Hemoglobin (Hb)", "138", unit="g/L", at="2026-03-12T08:47")

    groups = logged_in.get(reverse("records:labs_list")).context["groups"]
    row = next(row for group in groups for row in group["rows"] if row["label"] == "B-Hemoglobin")
    page = logged_in.get(reverse("records:labs_analyte", args=["B-Hemoglobin"]))

    assert row["count"] == len(page.context["rows"]) == 2


@pytest.mark.parametrize(
    "printed, code",
    [
        ("(B)Erc-MCV", "Erc(B)-MCV"),
        ("U-Blod", "U-Blod (remsa)"),
        ("U-Glukos", "U-Glukos (remsa)"),
        ("U-Nitrit", "U-Nitrit (remsa)"),
    ],
)
def test_a_bare_or_bracket_swapped_spelling_folds_onto_its_sibling(printed, code):
    assert R.canonical_analyte(printed) == code


def test_the_refold_migration_moves_a_code_the_table_has_learned_since(user):
    row = lab(user, "U-Glukos", value=None, unit="", value_text="neg")
    M.Lab._default_manager.filter(pk=row.pk).update(analyte_code="U-Glukos")

    refold()

    row.refresh_from_db()
    assert row.analyte_code == "U-Glukos (remsa)"
