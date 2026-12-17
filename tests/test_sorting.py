"""Column sorting: a list opens newest first, and a header link reorders it."""

from datetime import datetime, timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from records import models as M


def notes(user, *bodies):
    for body in bodies:
        M.Note._default_manager.create(user=user, body=body, at=timezone.now())


def shown(response):
    return [row["cells"][1] for row in response.context["rows"]]


def test_a_list_opens_with_the_newest_row_first(user, logged_in):
    notes(user, "first", "second", "third")

    response = logged_in.get(reverse("records:notes_list"))

    assert shown(response) == ["third", "second", "first"]


def test_appointments_open_with_the_latest_one_first(user, logged_in, make_row):
    early = make_row("appointments", at=timezone.now() - timedelta(days=10))
    late = make_row("appointments", at=timezone.now() + timedelta(days=10))

    response = logged_in.get(reverse("records:appointments_list"))

    assert [row["detail_url"] for row in response.context["rows"]] == [
        reverse("records:appointments_detail", args=[late.pk]),
        reverse("records:appointments_detail", args=[early.pk]),
    ]


def test_a_clicked_column_orders_the_rows_both_ways(user, logged_in):
    notes(user, "charlie", "alpha", "bravo")

    ascending = logged_in.get(reverse("records:notes_list"), {"sort": "body"})
    descending = logged_in.get(reverse("records:notes_list"), {"sort": "-body"})

    assert shown(ascending) == ["alpha", "bravo", "charlie"]
    assert shown(descending) == ["charlie", "bravo", "alpha"]


def test_the_sorted_header_names_the_order_and_links_to_the_reverse(user, logged_in):
    notes(user, "alpha")

    response = logged_in.get(reverse("records:notes_list"), {"sort": "-body"})
    at, note = response.context["columns"]

    assert note["state"] == "descending"
    assert note["url"].endswith("sort=body")
    assert at["state"] == ""
    assert at["url"].endswith("sort=-at")
    assert 'aria-sort="descending"' in response.content.decode()


def test_the_clicked_order_survives_the_filter(user, logged_in):
    notes(user, "alpha")

    response = logged_in.get(reverse("records:notes_list"), {"sort": "body"})

    assert 'name="sort" value="body"' in response.content.decode()


def test_a_sort_key_the_list_does_not_hold_is_ignored(user, logged_in):
    notes(user, "alpha", "bravo")

    response = logged_in.get(reverse("records:notes_list"), {"sort": "-password"})

    assert response.status_code == 200
    assert shown(response) == ["bravo", "alpha"]


def test_the_panel_table_sorts_by_its_own_columns(user, logged_in):
    for panel in ("Hormones", "Metabolic"):
        M.Lab._default_manager.create(
            user=user,
            panel=panel,
            analyte="Glucose",
            value="5.2",
            unit="mmol/L",
            collected_at=timezone.make_aware(datetime(2026, 11, 20, 8, 0)),
        )

    response = logged_in.get(reverse("records:labs_list"), {"sort": "panel"})

    assert [row["panel"] for row in response.context["panels"]] == ["Hormones", "Metabolic"]


@pytest.mark.parametrize(
    ("url_name", "sort"),
    [("records:audit", "-action"), ("records:tokens", "-name")],
)
def test_the_audit_and_token_tables_take_a_click(url_name, sort, user, logged_in, api_token):
    M.AuditEntry._default_manager.create(user=user, action="create", object_kind="records.Note")

    response = logged_in.get(reverse(url_name), {"sort": sort})

    assert response.status_code == 200
    assert 'aria-sort="descending"' in response.content.decode()


def test_the_regimen_table_sorts_by_the_course_it_names(user, logged_in, course):
    for substance in ("Ramipril", "Amlodipine"):
        course(substance=substance).save()

    response = logged_in.get(reverse("records:regimen"), {"sort": "-substance"})

    assert [row["course"].substance for row in response.context["rows"]] == [
        "Ramipril",
        "Amlodipine",
    ]


def test_the_regimen_keeps_its_newest_course_on_top_of_one_substance(user, logged_in, course):
    for started in ("2026-11-02", "2026-10-01"):
        course(substance="Candesartan", started=started).save()

    response = logged_in.get(reverse("records:regimen"))

    assert [str(row["course"].started) for row in response.context["rows"]] == [
        "2026-11-02",
        "2026-10-01",
    ]


def test_a_column_that_is_not_a_field_offers_no_link(user, logged_in, course):
    course().save()

    response = logged_in.get(reverse("records:regimen"))

    schedule = response.context["columns"][1]
    assert schedule["url"] == ""
    assert schedule["state"] == ""


def test_the_token_list_opens_with_the_newest_token_first(user, logged_in, api_token):
    M.ApiToken.issue(user, "younger")

    response = logged_in.get(reverse("records:tokens"))

    assert [token.name for token in response.context["rows"]] == ["younger", "health-mcp"]


def test_a_sort_key_outside_the_panel_columns_does_not_split_a_panel(user, logged_in):
    collected = timezone.make_aware(datetime(2026, 11, 20, 8, 0))
    for analyte in ("Glucose", "Sodium"):
        M.Lab._default_manager.create(
            user=user,
            panel="Metabolic",
            analyte=analyte,
            value="5.2",
            unit="mmol/L",
            collected_at=collected,
        )

    response = logged_in.get(reverse("records:labs_list"), {"sort": "analyte"})

    panels = response.context["panels"]
    assert [row["panel"] for row in panels] == ["Metabolic"]
    assert panels[0]["count"] == 2


def test_the_panel_table_stays_open_when_a_click_reorders_it(user, logged_in):
    response = logged_in.get(reverse("records:labs_list"), {"sort": "panel"})

    assert response.context["panels_open"] is True
