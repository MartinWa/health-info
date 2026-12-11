"""Dose pages: the course lists what it logged, and one dose opens its own page."""

from datetime import date, datetime
from decimal import Decimal

import pytest
from django.contrib.messages import get_messages
from django.urls import reverse
from django.utils import timezone

from records import models as M
from records import summary

PAGES = ["records:doses_detail", "records:doses_edit", "records:doses_delete"]


def when(day=2, hour=8):
    return timezone.make_aware(datetime(2026, 11, day, hour, 0))


def post_at(day=4, hour=9):
    return f"2026-11-{day:02d}T{hour:02d}:00"


def link(url):
    return f'href="{url}"'


def texts(response):
    return [str(message) for message in get_messages(response.wsgi_request)]


@pytest.fixture
def prescription(user, course):
    medication = course(started=date(2026, 11, 2))
    medication.save()
    return medication


def logged_dose(user, prescription, at=None, **overrides):
    values = {
        "user": user,
        "medication": prescription,
        "status": "taken",
        "at": at or when(),
    }
    values.update(overrides)
    return M.Dose._default_manager.create(**values)


def course_body(client, prescription):
    return client.get(reverse("records:medications_detail", args=[prescription.pk])).content


def test_the_course_page_lists_the_doses_it_logged(user, logged_in, prescription):
    older = logged_dose(user, prescription, when(day=2))
    newer = logged_dose(user, prescription, when(day=3), status="skipped", dose=Decimal("2.5"))

    body = course_body(logged_in, prescription).decode()

    older_url = link(reverse("records:doses_detail", args=[older.pk]))
    newer_url = link(reverse("records:doses_detail", args=[newer.pk]))
    assert older_url in body
    assert body.index(newer_url) < body.index(older_url)


def test_a_dose_page_shows_its_status_when_and_amount_with_edit_and_delete(
    user, logged_in, prescription
):
    dose = logged_dose(user, prescription, when(day=3), status="skipped", dose=Decimal("2.5"))

    response = logged_in.get(reverse("records:doses_detail", args=[dose.pk]))

    page = response.content.decode()
    assert response.status_code == 200
    assert "Skipped" in page
    assert "2026-11-03 08:00" in page
    assert "2.5" in page
    assert link(reverse("records:doses_edit", args=[dose.pk])) in page
    assert link(reverse("records:doses_delete", args=[dose.pk])) in page


def test_the_course_page_lists_ten_doses_at_most(user, logged_in, prescription):
    doses = [logged_dose(user, prescription, when(day=day)) for day in range(1, 13)]

    body = course_body(logged_in, prescription).decode()

    shown = {
        dose.pk for dose in doses if link(reverse("records:doses_detail", args=[dose.pk])) in body
    }
    assert shown == {dose.pk for dose in doses[2:]}


def test_the_owner_edits_a_dose_and_lands_on_its_page(user, logged_in, prescription):
    dose = logged_dose(user, prescription, when(day=2))

    response = logged_in.post(
        reverse("records:doses_edit", args=[dose.pk]),
        {"status": "skipped", "at": post_at(), "dose": "2.5", "reason": "Taken twice"},
    )

    dose.refresh_from_db()
    assert response.status_code == 303
    assert response["Location"] == reverse("records:doses_detail", args=[dose.pk])
    assert dose.status == "skipped"
    assert dose.dose == Decimal("2.50")
    assert dose.reason == "Taken twice"
    assert timezone.localtime(dose.at).strftime("%Y-%m-%dT%H:%M") == post_at()
    assert texts(response) == ["Saved."]


def test_deleting_a_dose_lands_on_the_course_page(user, logged_in, prescription):
    dose = logged_dose(user, prescription, when(day=2))
    dose_url = link(reverse("records:doses_detail", args=[dose.pk]))
    assert dose_url in logged_in.get(reverse("records:timeline")).content.decode()

    response = logged_in.post(reverse("records:doses_delete", args=[dose.pk]))

    assert response.status_code == 303
    assert response["Location"] == reverse("records:medications_detail", args=[prescription.pk])
    assert not M.Dose._default_manager.filter(pk=dose.pk).exists()
    assert dose_url not in logged_in.get(reverse("records:timeline")).content.decode()


def test_a_dated_out_dose_is_badged_and_not_offered_for_edit_or_delete(
    user, logged_in, prescription
):
    original = logged_dose(user, prescription, when(day=2))
    replacement = M.Dose(
        user=user,
        medication=prescription,
        status="skipped",
        at=when(day=3),
        corrects=original,
    )
    M.apply_correction(original, replacement)

    body = course_body(logged_in, prescription).decode()
    assert link(reverse("records:doses_detail", args=[original.pk])) in body
    assert "Corrected" in body
    assert link(reverse("records:doses_edit", args=[original.pk])) not in body
    assert link(reverse("records:doses_delete", args=[original.pk])) not in body
    assert link(reverse("records:doses_edit", args=[replacement.pk])) in body

    edit = logged_in.get(reverse("records:doses_edit", args=[original.pk]))
    assert edit.status_code == 303
    assert texts(edit) == ["A correction replaced this record; edit its replacement."]

    delete = logged_in.post(reverse("records:doses_delete", args=[original.pk]))
    assert delete.status_code == 302
    assert "A correction replaces this record; delete that first." in texts(delete)
    assert M.Dose._default_manager.filter(pk=original.pk).exists()


@pytest.mark.parametrize("name", PAGES)
def test_another_accounts_dose_is_not_found(name, user, other_client, prescription):
    dose = logged_dose(user, prescription, when(day=2))

    assert other_client.get(reverse(name, args=[dose.pk])).status_code == 404
    if name != "records:doses_detail":
        assert other_client.post(reverse(name, args=[dose.pk])).status_code == 404


@pytest.mark.parametrize("name", PAGES)
def test_a_dose_page_asks_an_anonymous_visitor_to_sign_in(name, client, user, prescription):
    dose = logged_dose(user, prescription, when(day=2))

    response = client.get(reverse(name, args=[dose.pk]))
    posted = client.post(reverse(name, args=[dose.pk]))

    assert response.status_code == 302
    assert response["Location"].startswith(reverse("login"))
    assert posted.status_code == 302
    assert posted["Location"].startswith(reverse("login"))


def test_a_course_with_no_logged_dose_has_no_doses_section(user, logged_in, prescription):
    body = course_body(logged_in, prescription).decode()

    assert "Logged doses" not in body


def test_a_client_written_dose_is_badged_beside_the_owners_own(user, logged_in, prescription):
    logged_dose(user, prescription, when(day=2))
    logged_dose(user, prescription, when(day=3), source="client", reported_by="health-mcp")

    body = course_body(logged_in, prescription).decode()

    assert "health-mcp" in body


def test_a_refused_dose_edit_keeps_the_row_as_it_was(user, logged_in, prescription):
    dose = logged_dose(user, prescription, when(day=2))

    response = logged_in.post(
        reverse("records:doses_edit", args=[dose.pk]),
        {"status": "SENTINEL-4c1e-do-not-echo", "at": post_at()},
    )

    dose.refresh_from_db()
    assert response.status_code == 200
    assert dose.status == "taken"
    assert timezone.localtime(dose.at) == when(day=2)


def test_a_corrected_dose_page_shows_when_it_was_dated_out(user, logged_in, prescription):
    original = logged_dose(user, prescription, when(day=2))
    replacement = M.Dose(
        user=user,
        medication=prescription,
        status="skipped",
        at=when(day=3),
        corrects=original,
    )
    M.apply_correction(original, replacement)

    page = logged_in.get(reverse("records:doses_detail", args=[original.pk]))

    body = page.content.decode()
    assert page.status_code == 200
    assert "Valid until" in body
    assert link(reverse("records:doses_edit", args=[original.pk])) not in body


def test_deleting_a_correction_puts_the_dose_it_replaced_back(user, logged_in, prescription):
    original = logged_dose(user, prescription, when(day=2))
    replacement = M.Dose(
        user=user,
        medication=prescription,
        status="skipped",
        at=when(day=3),
        corrects=original,
    )
    M.apply_correction(original, replacement)

    response = logged_in.post(reverse("records:doses_delete", args=[replacement.pk]))

    original.refresh_from_db()
    assert response.status_code == 303
    assert original.valid_until is None
    assert M.AuditEntry._default_manager.filter(
        user=user, action="update", object_id=str(original.pk), detail__undone=True
    ).exists()
    assert (
        link(reverse("records:doses_edit", args=[original.pk]))
        in course_body(logged_in, prescription).decode()
    )


def test_a_dose_page_answers_a_post_with_405(user, logged_in, prescription):
    dose = logged_dose(user, prescription, when(day=2))

    response = logged_in.post(reverse("records:doses_detail", args=[dose.pk]))

    assert response.status_code == 405
    assert response["Allow"] == "GET, HEAD"


def test_a_dose_on_the_timeline_opens_its_page(user, logged_in, prescription):
    dose = logged_dose(user, prescription, when(day=2))

    item = next(item for item in summary.recent_activity(user, limit=100) if item["kind"] == "Dose")

    assert item["url"] == reverse("records:doses_detail", args=[dose.pk])
    assert logged_in.get(item["url"]).status_code == 200
