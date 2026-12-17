"""One test, one series: the printed analyte name folds onto a code and a family."""

import importlib
import json
from datetime import datetime
from decimal import Decimal

import pytest
from django.apps import apps
from django.core.exceptions import ValidationError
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
    liver = next(group for group in groups if group["label"] == "Liver function tests")
    assert [(row["label"], row["count"]) for row in liver["rows"]] == [("ALAT", 2)]
    assert all(group["rows"] for group in groups)


def test_the_labs_page_groups_a_case_variant_with_its_family(user, logged_in):
    lab(user, "alat", "0.50", at="2026-03-12T08:47")
    lab(user, "P-ALAT", "0.45")

    groups = logged_in.get(reverse("records:labs_list")).context["groups"]

    liver = next(group for group in groups if group["label"] == "Liver function tests")
    assert [(row["label"], row["count"]) for row in liver["rows"]] == [("ALAT", 2)]
    row = liver["rows"][0]
    page = logged_in.get(row["url"])
    assert page.status_code == 200
    assert [item["value"] for item in page.context["rows"]] == [Decimal("0.45"), Decimal("0.50")]


def test_the_check_up_measurements_have_groups_of_their_own(user, logged_in):
    lab(user, "FEV1", "5.1", unit="L")
    lab(user, "PTA 3000-4000-6000 left", "31", unit="dB HL")
    lab(user, "PTA 3000-4000-6000 right", "25", unit="dB HL", at="2026-12-02T13:20:16")

    groups = logged_in.get(reverse("records:labs_list")).context["groups"]

    assert [group["label"] for group in groups] == ["Audiometry", "Spirometry"]
    assert {row["label"] for row in groups[0]["rows"]} == {
        "PTA 3000-4000-6000 left",
        "PTA 3000-4000-6000 right",
    }
    assert [row["label"] for row in groups[1]["rows"]] == ["FEV1"]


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
        ("4", ">", None, "4", True),
        ("2", "<", "2", None, True),
        ("4", "", None, "4", False),
        ("2", "", "2", None, False),
    ],
)
def test_a_censored_value_is_outside_only_when_it_crosses(
    user, value, qualifier, low, high, outside
):
    row = lab(user, "Pt-eGFR", value, qualifier=qualifier, ref_low=low, ref_high=high)

    assert V._outside_reference(row) is outside


def test_a_censored_value_prints_its_mark_beside_the_bound(user, logged_in):
    lab(user, "Pt-eGFR", "90", qualifier=">", ref_low="80", unit="mL/min/1.73m²")

    page = reverse("records:labs_analyte", args=["Pt-eGFR"])
    body = logged_in.get(page).content.decode()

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
        ("B-MCV", "Erc(B)-MCV"),
        ("B—MCV", "Erc(B)-MCV"),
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


def test_mcv_is_one_test_however_the_report_spelled_it(user, logged_in):
    lab(user, "B-MCV", "92", unit="fL")
    lab(user, "Erc(B)-MCV", "93", unit="fL", at="2026-03-12T08:47")

    groups = logged_in.get(reverse("records:labs_list")).context["groups"]
    blood = next(group for group in groups if group["label"] == "Full blood count")

    assert [row["label"] for row in blood["rows"]] == ["Erc(B)-MCV"]
    assert blood["rows"][0]["count"] == 2


def test_a_code_left_behind_by_the_table_does_not_split_the_list_or_the_page(user, logged_in):
    first = lab(user, "U-Glukos", "1.0")
    second = lab(user, "U-Glukos", "2.0", at="2026-03-12T08:47")
    M.Lab._default_manager.filter(pk=first.pk).update(analyte_code="U-Glukos")
    M.Lab._default_manager.filter(pk=second.pk).update(analyte_code="U-Glukos (remsa)")

    groups = logged_in.get(reverse("records:labs_list")).context["groups"]
    row = next(row for group in groups for row in group["rows"] if row["label"])
    page = logged_in.get(reverse("records:labs_analyte", args=["U-Glukos (remsa)"]))

    assert row["label"] == "U-Glukos (remsa)"
    assert row["count"] == len(page.context["rows"]) == 2


def test_a_mark_the_report_never_prints_is_refused(user, api, logged_in):
    for body in ({"qualifier": "Z"}, {"qualifier": ">>"}):
        response = api.post(
            "/api/v1/labs",
            data=json.dumps(
                {
                    "panel": "Metabolic",
                    "analyte": "P-ALAT",
                    "value": 0.5,
                    "collected_at": "2026-11-20T08:00:00Z",
                    **body,
                }
            ),
            content_type="application/json",
        )
        assert response.status_code == 422, response.json()
        assert response.json()["error"]["details"] == ["qualifier"]

    saved = lab(user, "P-ALAT", "0.5")
    saved.qualifier = "Z"
    with pytest.raises(ValidationError):
        saved.full_clean()


def test_the_row_form_can_enter_a_mark_the_api_accepts(user, logged_in):
    response = logged_in.post(
        reverse("records:labs_new"),
        {
            "panel": "Metabolic",
            "collected_at": "2026-11-20T08:00",
            "analyte-TOTAL_FORMS": "1",
            "analyte-INITIAL_FORMS": "0",
            "analyte-MIN_NUM_FORMS": "0",
            "analyte-MAX_NUM_FORMS": "1000",
            "analyte-0-analyte": "Pt-eGFR(Krea)relativ",
            "analyte-0-value": "90",
            "analyte-0-qualifier": ">",
            "analyte-0-unit": "mL/min/1.73m²",
            "analyte-0-ref_low": "80",
        },
    )

    assert response.status_code == 303
    row = M.Lab._default_manager.get(user=user)
    assert (row.qualifier, row.value) == (">", Decimal("90"))


def test_the_chart_repeats_the_mark_beside_its_point(user, logged_in):
    lab(user, "Pt-eGFR(Krea)relativ", "90", qualifier=">", ref_low="80", unit="mL/min/1.73m²")
    lab(
        user,
        "Pt-eGFR(Krea)relativ",
        "88",
        qualifier=">",
        ref_low="80",
        unit="mL/min/1.73m²",
        at="2026-11-12T08:47",
    )

    page = reverse("records:labs_analyte", args=["Pt-eGFR(Krea)relativ"])
    body = logged_in.get(page).content.decode()

    assert "&gt;90 mL/min/1.73m²" in body
    assert "&gt;88 mL/min/1.73m²" in body


def test_the_api_publishes_todays_fold_whatever_the_row_stored(user, api):
    row = lab(user, "U-Glukos", "1.0")
    M.Lab._default_manager.filter(pk=row.pk).update(analyte_code="U-Glukos")

    payload = api.get(f"/api/v1/labs/{row.pk}").json()

    assert payload["analyte"] == "U-Glukos"
    assert payload["analyte_code"] == "U-Glukos (remsa)"
    assert payload["analyte_family"] == "U-Glukos (remsa)"


@pytest.mark.parametrize(
    ("printed", "family"),
    [("P—ALAT", "ALAT"), ("S-Ny analys", "Ny analys"), ("U-Albumin", "U-Albumin")],
)
def test_the_api_publishes_the_family_beside_the_code(user, api, printed, family):
    row = lab(user, printed, "1.0")

    payload = api.get(f"/api/v1/labs/{row.pk}").json()

    assert payload["analyte_family"] == family
    assert payload["analyte_family"] == R.analyte_family(payload["analyte_code"])
    listed = api.get("/api/v1/labs").json()["items"][0]
    assert listed["analyte_family"] == family


def test_the_analyte_filter_answers_a_whole_family(user, api):
    alat = lab(user, "P—ALAT", "1.0")
    serum = lab(user, "S-ALAT", "1.0", at="2026-09-18T12:04")
    urine = lab(user, "U-Albumin", "1.0", at="2026-09-19T12:04")

    def ids(query):
        response = api.get("/api/v1/labs", {"analyte": query})
        assert response.status_code == 200, response.content
        return {item["id"] for item in response.json()["items"]}

    assert ids("ALAT") == {alat.pk, serum.pk}
    assert ids("P—ALAT") == {alat.pk, serum.pk}
    assert ids("alat") == {alat.pk, serum.pk}
    assert ids("p-alat") == {alat.pk, serum.pk}
    assert ids("U-Albumin") == {urine.pk}
    assert ids("u-albumin") == {urine.pk}
    assert ids("Nothing-here") == set()


def test_the_chart_caption_and_its_label_repeat_the_mark(user, logged_in):
    lab(user, "Pt-eGFR(Krea)relativ", "90", qualifier=">", ref_low="80", unit="mL/min/1.73m²")
    lab(
        user,
        "Pt-eGFR(Krea)relativ",
        "88",
        qualifier=">",
        ref_low="80",
        unit="mL/min/1.73m²",
        at="2026-11-12T08:47",
    )

    page = reverse("records:labs_analyte", args=["Pt-eGFR(Krea)relativ"])
    chart = logged_in.get(page).context["charts"][0]

    assert (chart["first"]["text"], chart["last"]["text"]) == (">90", ">88")
    assert "from >90 to >88" in chart["aria"]


def test_a_mark_without_a_number_is_refused(user, api):
    response = api.post(
        "/api/v1/labs",
        data=json.dumps(
            {
                "panel": "Urinsticka",
                "analyte": "U-Blod",
                "value_text": "neg",
                "qualifier": ">",
                "collected_at": "2026-11-20T08:00:00Z",
            }
        ),
        content_type="application/json",
    )

    assert response.status_code == 422, response.json()
    assert response.json()["error"]["details"] == ["qualifier"]

    row = lab(user, "P-ALAT", "0.5", qualifier=">")
    patch = api.patch(
        f"/api/v1/labs/{row.pk}",
        data=json.dumps({"value": None, "value_text": "neg"}),
        content_type="application/json",
    )

    assert patch.status_code == 422, patch.json()
    assert patch.json()["error"]["details"] == ["qualifier"]


def test_an_analyte_printed_as_a_bare_prefix_still_renders(user, logged_in):
    row = lab(user, "S-", "1.0")

    assert logged_in.get(reverse("records:labs_list")).status_code == 200
    assert logged_in.get(reverse("records:labs_detail", args=[row.pk])).status_code == 200
    page = logged_in.get(reverse("records:labs_analyte", args=["S-"]))
    assert page.status_code == 200
    assert [row["value"] for row in page.context["rows"]] == [Decimal("1.0")]


def test_the_family_override_table_holds_only_the_overrides():
    natural = {
        code: code.split("-", 1)[1]
        for code in R.LAB_ANALYTES.values()
        if code.startswith(("P-", "S-", "fS-")) and code.split("-", 1)[1]
    }
    redundant = {code for code, family in R.LAB_FAMILIES.items() if natural.get(code) == family}

    assert redundant == set()


def test_a_fasting_serum_name_keeps_its_own_specimen():
    assert R.canonical_analyte("fS-Triglycerider") == "fS-Triglycerider"
    assert R.canonical_analyte("fS-LDL/HDL-kvot") == "fS-LDL/HDL-kvot"
    assert R.analyte_family("fS-Triglycerider") == R.analyte_family("P-Triglycerider")


def test_one_dipstick_pad_keeps_one_name_across_the_spellings_it_was_printed_under():
    assert R.canonical_analyte("U-Bakterie, nitrit (remsa)") == "U-Nitrit (remsa)"
    assert R.canonical_analyte("U—Bakterie,nitrit(remsa)") == "U-Nitrit (remsa)"
    assert R.canonical_analyte("U-Hb (remsa)") == "U-Blod (remsa)"
    assert R.analyte_family(R.canonical_analyte("U-Hb (remsa)")) == R.analyte_family(
        R.canonical_analyte("U-Blod, remsa")
    )


def test_a_dipstick_and_the_same_test_in_a_tube_stay_two_series():
    assert R.canonical_analyte("U-Glukos (PNA)") != R.canonical_analyte("U-Glukos (remsa)")
    assert R.canonical_analyte("U-Bakterie, nitrit (PNA)") != R.canonical_analyte(
        "U-Bakterie, nitrit (remsa)"
    )


def test_every_group_member_is_a_family_the_table_still_produces():
    families = {R.analyte_family(code) for code in R.LAB_ANALYTES.values()}

    assert {member for members in R.LAB_GROUPS.values() for member in members} <= families
