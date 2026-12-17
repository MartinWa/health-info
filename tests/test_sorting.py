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
