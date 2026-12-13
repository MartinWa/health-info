"""UI smoke: the survival surfaces, the segmented state control, no echoed values."""

import json
import logging
import re
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from django.contrib.messages import get_messages
from django.db import connection
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from records import models as M
from records import registries as R
from records import views as V


def at(day="2026-11-02", hour=8, minute=0):
    return f"{day}T{hour:02d}:{minute:02d}"


def capture_logs(caplog):
    caplog.set_level(logging.INFO)
    caplog.set_level(logging.INFO, logger="records.request")


def field_block(body, name):
    """The rendered block of one field, so a refusal is found where it belongs."""
    blocks = body.split('<div class="field')[1:]
    return next(
        (block for block in blocks if f'name="{name}"' in block or f'id="id_{name}"' in block), ""
    )


def blood_pressure(**overrides):
    payload = {
        "metric": "blood_pressure",
        "systolic": 120,
        "diastolic": 80,
        "at": at(),
        "note": "",
    }
    payload.update(overrides)
    return payload


def test_the_page_carries_the_name_and_the_icon(logged_in):
    body = logged_in.get(reverse("records:dashboard")).content.decode()
    assert "healthinfo" in body
    assert 'class="brand-info"' in body
    assert 'rel="icon"' in body
    assert "records/favicon.svg" in body
    assert "records/favicon.ico" in body
    assert 'content="#f5f6f8"' in body
    # The page turns #101319 in dark mode, so the status bar is given the same colour twice.
    dark_theme = '<meta name="theme-color" content="#101319" media="(prefers-color-scheme: dark)">'
    assert dark_theme in body


def test_a_static_asset_survives_the_chain_without_authentication(client):
    response = client.get("/static/records/app.css")
    assert response.status_code == 200
    assert response["Content-Type"].startswith("text/css")
    assert "no-store" not in response["Cache-Control"]


def test_favicon_ico_redirects_to_the_icon(client):
    response = client.get("/favicon.ico")
    assert response.status_code == 301
    assert response["Location"] == "/static/records/favicon.ico"
    icon = Path(__file__).resolve().parent.parent / "records/static/records/favicon.ico"
    assert icon.exists()
    # A real ICO, because the consumers of this path are the ones that cannot read an SVG.
    assert icon.read_bytes()[:4] == b"\x00\x00\x01\x00"


def test_dashboard_starts_every_domain_unknown(logged_in):
    response = logged_in.get(reverse("records:dashboard"))
    assert response.status_code == 200
    states = {line["domain"]: line["state"] for line in response.context["lines"]}
    assert states["conditions"] == "unknown"
    assert states["measurements"] == "unknown"
    assert "Not asked yet" not in "".join(states.values())


def test_blood_pressure_creates_a_panel_and_two_component_rows(user, logged_in):
    response = logged_in.post(reverse("records:measurements_new"), blood_pressure())
    assert response.status_code == 303
    panel = M.Measurement._default_manager.get(user=user, metric="blood_pressure")
    assert panel.value is None
    assert panel.components.count() == 2
    assert panel.components.filter(metric="systolic_bp", value=120).exists()
    assert M.Measurement._default_manager.filter(user=user).count() == 3


def test_second_dose_tap_is_a_no_op(user, logged_in, course):
    medication = course(started=date(2026, 11, 2))
    medication.save()
    slot = timezone.make_aware(datetime(2026, 11, 2, 8, 0)).isoformat()
    for _ in range(2):
        response = logged_in.post(
            reverse("records:quick_dose"),
            {"medication_id": medication.pk, "scheduled_for": slot, "status": "taken"},
        )
        assert response.status_code == 303
    assert M.Dose._default_manager.filter(user=user).count() == 1


def test_symptom_severity_zero_is_stored(user, logged_in):
    response = logged_in.post(
        reverse("records:quick_symptom"),
        {"name": "Headache", "severity": "0", "side": "na", "onset_at": at()},
    )
    assert response.status_code == 303
    assert M.Symptom._default_manager.get(user=user).severity == 0


def test_checkin_stores_six_ratings(user, logged_in):
    data = {
        "at": at(),
        **{
            field: "3"
            for field in ("energy", "mood", "hunger", "soreness", "sleep_quality", "stress")
        },
    }
    response = logged_in.post(reverse("records:quick_checkin"), data)
    assert response.status_code == 303
    checkin = M.Checkin._default_manager.get(user=user)
    assert [
        getattr(checkin, field)
        for field in ("energy", "mood", "hunger", "soreness", "sleep_quality", "stress")
    ] == [3] * 6


def test_domain_state_control_distinguishes_unknown_from_none(user, logged_in):
    response = logged_in.post(reverse("records:state", args=["conditions"]), {"state": "none"})
    assert response.status_code == 303
    assert M.domain_state(user, "conditions") == "none"
    M.Condition._default_manager.create(user=user, name="Asthma")
    assert M.domain_state(user, "conditions") == "present"


def test_form_errors_never_echo_the_submitted_value(user, logged_in):
    sentinel = "SENTINEL-VALUE"
    response = logged_in.post(
        reverse("records:person"),
        {
            "name": "",
            "height_cm": sentinel,
            "timezone": "Europe/Stockholm",
            "unit_system": "metric",
            "birth_date_precision": "day",
            "sex_at_birth": "unknown",
        },
    )
    assert response.status_code == 200
    error_blocks = re.findall(
        r'<div class="errors"[^>]*role="alert">(.*?)</div>', response.content.decode(), re.S
    )
    assert error_blocks
    assert sentinel not in "".join(error_blocks)


def test_person_form_saves_and_sets_the_account_timezone(user, logged_in):
    response = logged_in.post(
        reverse("records:person"),
        {
            "name": "Alice",
            "birth_date": "1985-04-02",
            "birth_date_precision": "day",
            "sex_at_birth": "female",
            "height_cm": "170.5",
            "timezone": "Europe/Stockholm",
            "unit_system": "metric",
            "locale": "en",
        },
    )
    assert response.status_code == 303
    person = M.Person._default_manager.get(user=user)
    assert person.name == "Alice"
    assert person.age_years > 30


def test_medication_course_change_splits_the_course_at_the_change_date(
    user, logged_in, course, known_since
):
    medication = course(started=date(2026, 11, 1), strength=Decimal("8"))
    medication.full_clean()
    medication.save()
    known_since(medication)
    response = logged_in.post(
        reverse("records:medications_edit", args=[medication.pk]),
        {
            "kind": "medication",
            "substance": "Candesartan",
            "strength": "16",
            "unit": "mg",
            "route": "oral",
            "schedule_type": "daily",
            "times": "08:00",
            "started": "2026-11-01",
            "change_date": "2026-11-04",
            "with_food": "",
        },
    )
    assert response.status_code == 303
    courses = M.Medication._default_manager.filter(user=user).order_by("started")
    assert [c.started for c in courses] == [date(2026, 11, 1), date(2026, 11, 4)]
    assert courses[0].stopped == date(2026, 11, 3)
    assert [c.strength for c in courses] == [8, 16]
    from records import schedule as S

    slots = S.expected_doses_for_user(user, date(2026, 11, 1), date(2026, 11, 7))
    assert len(slots) == 7
    assert len({slot["date"] for slot in slots}) == 7


def test_course_change_without_a_date_is_refused(user, logged_in, course):
    medication = course(started=date(2026, 11, 1), strength=Decimal("8"))
    medication.full_clean()
    medication.save()
    response = logged_in.post(
        reverse("records:medications_edit", args=[medication.pk]),
        {
            "kind": "medication",
            "substance": "Candesartan",
            "strength": "16",
            "unit": "mg",
            "route": "oral",
            "schedule_type": "daily",
            "times": "08:00",
            "started": "2026-11-01",
            "with_food": "",
        },
    )
    assert response.status_code == 200
    assert M.Medication._default_manager.filter(user=user).count() == 1


def test_timeline_and_regimen_render(user, logged_in, course):
    medication = course(started=date(2026, 11, 2))
    medication.save()
    assert logged_in.get(reverse("records:timeline")).status_code == 200
    response = logged_in.get(reverse("records:regimen"))
    assert response.status_code == 200
    assert "Candesartan" in response.content.decode()


def test_list_shows_a_badge_for_client_written_rows(user, logged_in):
    M.Allergy._default_manager.create(
        user=user, substance="Pollen", source="client", reported_by="health-mcp"
    )
    response = logged_in.get(reverse("records:allergies_list"))
    assert "health-mcp" in response.content.decode()


@pytest.mark.parametrize(
    "name",
    [
        "records:dashboard",
        "records:quick",
        "records:quick_dose",
        "records:measurements_new",
        "records:quick_symptom",
        "records:quick_note",
        "records:quick_checkin",
        "records:quick_event",
        "records:timeline",
        "records:regimen",
        "records:person",
        "records:environment",
        "records:programs_list",
        "records:goals_list",
        "records:quick_dose",
    ],
)
def test_screens_render(name, logged_in):
    assert logged_in.get(reverse(name)).status_code == 200


def test_the_equipment_choices_are_one_labelled_group(logged_in):
    """A multiple choice is a group, not one checkbox wearing eighteen boxes."""
    block = field_block(logged_in.get(reverse("records:environment")).content.decode(), "equipment")
    assert "check-label" not in block
    assert "<legend>Equipment</legend>" in block
    assert block.count('type="checkbox"') == len(R.EQUIPMENT)


def test_the_consumption_amounts_ask_for_a_period(logged_in):
    """A bare 8 says nothing; the hint asks for the period beside the number."""
    body = logged_in.get(reverse("records:environment")).content.decode()
    assert "8 units a week" in field_block(body, "alcohol_units")
    assert "10 cigarettes a day" in field_block(body, "tobacco_amount")


def test_a_pulse_row_without_a_value_does_not_break_the_dashboard(user, logged_in):
    M.Measurement._default_manager.create(user=user, metric="pulse", value=None, at=timezone.now())
    response = logged_in.get(reverse("records:dashboard"))
    assert response.status_code == 200
    assert "Pulse" in response.content.decode()


def test_the_measurements_list_shows_a_panel_reading_in_its_value_column(user, logged_in):
    logged_in.post(reverse("records:measurements_new"), blood_pressure())
    body = logged_in.get(reverse("records:measurements_list")).content.decode()
    assert "120/80" in body
    assert "mmHg" in body


def test_a_saved_reading_lands_on_its_own_page(user, logged_in):
    response = logged_in.post(reverse("records:measurements_new"), blood_pressure())
    panel = M.Measurement._default_manager.get(user=user, metric="blood_pressure")
    assert response["Location"] == reverse("records:measurements_detail", args=[panel.pk])


def test_a_panel_is_edited_with_its_two_numbers_and_keeps_one_reading(user, logged_in):
    logged_in.post(reverse("records:measurements_new"), blood_pressure())
    panel = M.Measurement._default_manager.get(user=user, metric="blood_pressure")
    edit = reverse("records:measurements_edit", args=[panel.pk])
    assert logged_in.get(edit).status_code == 200
    response = logged_in.post(
        edit, {"metric": "blood_pressure", "systolic": 132, "diastolic": 86, "at": at()}
    )
    assert response.status_code == 303
    assert M.Measurement._default_manager.filter(user=user, metric="blood_pressure").count() == 1
    assert panel.components.count() == 2
    assert panel.components.get(metric="systolic_bp").value == 132
    assert panel.components.get(metric="diastolic_bp").value == 86


def test_editing_a_client_written_panel_keeps_its_provenance(user, logged_in):
    panel = M.Measurement._default_manager.create(
        user=user,
        source="client",
        reported_by="health-mcp",
        metric="blood_pressure",
        at=timezone.now(),
    )
    for code, value in (("systolic_bp", 120), ("diastolic_bp", 80)):
        M.Measurement._default_manager.create(
            user=user,
            source="client",
            reported_by="health-mcp",
            metric=code,
            value=value,
            unit=R.METRICS[code].unit,
            at=panel.at,
            parent=panel,
        )
    response = logged_in.post(
        reverse("records:measurements_edit", args=[panel.pk]),
        blood_pressure(systolic=118, diastolic=78),
    )
    assert response.status_code == 303
    components = panel.components.all()
    assert set(components.values_list("source", "reported_by")) == {("client", "health-mcp")}
    assert components.get(metric="systolic_bp").value == 118


def test_a_row_turns_into_a_panel_and_back(user, logged_in):
    logged_in.post(
        reverse("records:measurements_new"),
        {"metric": "body_weight", "value": "82.4", "at": at()},
    )
    row = M.Measurement._default_manager.get(user=user, metric="body_weight")
    edit = reverse("records:measurements_edit", args=[row.pk])
    logged_in.post(edit, blood_pressure())
    row.refresh_from_db()
    assert (row.metric, row.value) == ("blood_pressure", None)
    assert row.components.count() == 2

    logged_in.post(edit, {"metric": "body_weight", "value": "81", "at": at()})
    row.refresh_from_db()
    assert (row.metric, row.value) == ("body_weight", Decimal("81"))
    assert row.components.count() == 0


def test_a_zero_value_is_rejected_instead_of_stored(user, logged_in):
    response = logged_in.post(
        reverse("records:measurements_new"), {"metric": "body_weight", "value": "0", "at": at()}
    )
    assert response.status_code == 200
    assert "Value is outside the accepted range." in response.content.decode()
    assert not M.Measurement._default_manager.filter(user=user).exists()


def test_pulse_is_a_metric_of_its_own(user, logged_in):
    response = logged_in.post(
        reverse("records:measurements_new"), {"metric": "pulse", "value": "58", "at": at()}
    )
    assert response.status_code == 303
    reading = M.Measurement._default_manager.get(user=user, metric="pulse")
    assert (reading.value, reading.unit, reading.parent) == (58, "/min", None)


def test_arm_and_posture_land_on_the_panel_and_its_components(user, logged_in):
    response = logged_in.post(
        reverse("records:measurements_new"),
        blood_pressure(side="left", posture="sitting"),
    )
    assert response.status_code == 303
    panel = M.Measurement._default_manager.get(user=user, metric="blood_pressure")
    assert (panel.side, panel.posture) == ("left", "sitting")
    assert set(panel.components.values_list("side", "posture")) == {("left", "sitting")}


def test_an_untouched_measurement_time_is_stamped_again_at_submission(user, logged_in):
    stale = "2026-11-02T08:00"
    response = logged_in.post(
        reverse("records:measurements_new"),
        blood_pressure(at=stale, at_default=stale),
    )
    assert response.status_code == 303
    panel = M.Measurement._default_manager.get(user=user, metric="blood_pressure")
    assert abs(panel.at - timezone.now()) < timedelta(minutes=2)


def test_the_hidden_time_matches_what_the_visible_field_shows(user, logged_in):
    """A browser posts the visible value back verbatim, so the two strings must be identical.

    The stale-minute check compares them as strings, so a hidden default in one format and an
    input in another makes the check silently never fire.
    """
    body = logged_in.get(reverse("records:measurements_new")).content.decode()
    shown = re.search(r'<input[^>]*name="at"[^>]*value="([^"]*)"', body).group(1)
    hidden = re.search(r'<input[^>]*name="at_default"[^>]*value="([^"]*)"', body).group(1)
    assert hidden == shown


def test_a_chosen_measurement_time_is_kept(user, logged_in):
    chosen = "2026-11-02T08:00"
    response = logged_in.post(
        reverse("records:measurements_new"),
        blood_pressure(at=chosen, at_default="2026-11-02T09:30"),
    )
    assert response.status_code == 303
    panel = M.Measurement._default_manager.get(user=user, metric="blood_pressure")
    assert timezone.localtime(panel.at).strftime("%Y-%m-%dT%H:%M") == chosen


def test_a_missing_measurement_time_is_a_field_error(user, logged_in):
    response = logged_in.post(reverse("records:measurements_new"), blood_pressure(at=""))
    assert response.status_code == 200
    assert 'class="field field-invalid"' in response.content.decode()
    assert not M.Measurement._default_manager.filter(user=user).exists()


def test_a_list_with_no_rows_offers_all_three_states(user, logged_in):
    body = logged_in.get(reverse("records:conditions_list")).content.decode()
    assert "Not asked yet" in body
    assert 'value="none"' in body
    assert "Yes…" in body
    # Yes… is the new-record form for this domain, not a fourth state to post.
    assert re.search(
        rf'<a class="tap" href="{re.escape(reverse("records:conditions_new"))}"', body
    ), body


def test_present_is_not_a_state_a_form_can_post(user, logged_in):
    response = logged_in.post(reverse("records:state", args=["conditions"]), {"state": "present"})
    assert response.status_code == 404
    assert M.domain_state(user, "conditions") == "unknown"


def test_the_quick_page_links_to_the_blood_pressure_panel(logged_in):
    body = logged_in.get(reverse("records:quick")).content.decode()
    assert re.search(
        rf'href="{re.escape(reverse("records:measurements_new"))}\?metric=blood_pressure"', body
    ), body


def test_the_metric_parameter_fixes_the_panel_without_a_select(user, logged_in):
    page = logged_in.get(reverse("records:measurements_new") + "?metric=blood_pressure")
    form = record_form(page.content.decode())

    assert re.search(r'<input type="hidden" name="metric" value="blood_pressure"', form)
    assert not re.search(r'<select[^>]*name="metric"', form)
    assert 'name="value"' not in form
    assert "Blood pressure" in page.content.decode()

    # A metric posted against the fixed path is not honoured, and neither is a single value.
    saved = logged_in.post(
        reverse("records:measurements_new") + "?metric=blood_pressure",
        {
            "metric": "body_weight",
            "value": "82.5",
            "systolic": "120",
            "diastolic": "80",
            "at": at(),
        },
    )

    assert saved.status_code == 303
    stored = M.Measurement._default_manager.filter(user=user)
    assert not stored.filter(metric="body_weight").exists()
    panel = stored.get(metric="blood_pressure")
    assert (panel.value, panel.components.count()) == (None, 2)


def test_blood_pressure_takes_two_requests_from_the_quick_page(user, logged_in):
    """Tile, two numbers, Save: three interactions and no page in between."""
    quick = logged_in.get(reverse("records:quick")).content.decode()
    href = re.search(
        rf'href="({re.escape(reverse("records:measurements_new"))}\?metric=blood_pressure)"', quick
    ).group(1)

    form = logged_in.get(href)
    assert [name for name in ("systolic", "diastolic") if f'name="{name}"' in form.content.decode()]

    saved = logged_in.post(href.split("?")[0], blood_pressure())

    assert saved.status_code == 303
    panel = M.Measurement._default_manager.get(user=user, metric="blood_pressure")
    assert panel.components.count() == 2
    assert M.Measurement._default_manager.filter(user=user).count() == 3


def test_the_panel_and_its_two_numbers_land_in_one_transaction(monkeypatch, user, logged_in):
    depth = len(connection.savepoint_ids)
    seen = []
    save = M.Measurement.save

    def watched(self, *args, **kwargs):
        seen.append(len(connection.savepoint_ids))
        return save(self, *args, **kwargs)

    monkeypatch.setattr(M.Measurement, "save", watched)
    response = logged_in.post(reverse("records:measurements_new"), blood_pressure())

    assert response.status_code == 303
    assert len(seen) == 3  # the panel and its two components
    assert len(set(seen)) == 1 and seen[0] > depth


SLICE_TWO = {
    "conditions": (
        {
            "name": "Asthma",
            "since_precision": "day",
            "status": "active",
            "verification_status": "confirmed",
        },
        "Asthma",
    ),
    "injuries": (
        {
            "area": "knee",
            "side": "left",
            "since_precision": "day",
            "status": "active",
            "verification_status": "confirmed",
        },
        "knee",
    ),
    "allergies": ({"substance": "Pollen", "type": "allergy"}, "Pollen"),
    "medications": (
        {
            "kind": "medication",
            "substance": "Candesartan",
            "schedule_type": "daily",
            "times": "08:00",
        },
        "Candesartan",
    ),
    "practitioners": ({"name": "Dr Vega"}, "Dr Vega"),
    "appointments": (
        {"at": at(), "status": "planned", "practitioner_name": "Dr Vega"},
        "Dr Vega",
    ),
    "vaccinations": (
        {"vaccine": "Influenza", "status": "completed", "at": "2026-11-02"},
        "Influenza",
    ),
}


@pytest.mark.parametrize("slug", sorted(SLICE_TWO))
def test_a_medical_context_record_lists_saves_renders_and_stays_private(
    slug, user, logged_in, other_client
):
    payload, text = SLICE_TWO[slug]

    created = logged_in.post(reverse(f"records:{slug}_new"), payload)

    assert created.status_code == 303, created.content[:500]
    row = V.RESOURCES[slug]["model"]._default_manager.get(user=user)
    listed = logged_in.get(reverse(f"records:{slug}_list")).content.decode()
    assert text.lower() in listed.lower()
    detail = logged_in.get(reverse(f"records:{slug}_detail", args=[row.pk]))
    assert detail.status_code == 200
    assert text.lower() in detail.content.decode().lower()
    assert other_client.get(reverse(f"records:{slug}_detail", args=[row.pk])).status_code == 404


def test_an_appointment_saves_a_day_without_a_time(user, logged_in):
    response = logged_in.post(
        reverse("records:appointments_new"),
        {"on": "2026-12-05", "practitioner_name": "Dr Vega", "status": "planned"},
    )

    assert response.status_code == 303, response.content[:500]
    row = M.Appointment._default_manager.get(user=user)
    local = timezone.localtime(row.at)
    assert (row.on, local.date(), local.hour) == (date(2026, 12, 5), date(2026, 12, 5), 0)
    assert V.display(row, "at") == "2026-12-05"


def test_the_appointment_form_refuses_a_time_and_a_day_together(user, logged_in):
    response = logged_in.post(reverse("records:appointments_new"), {"at": at(), "on": "2026-11-02"})

    assert response.status_code == 200
    assert "Give a time or a day without one, not both." in response.content.decode()
    assert not M.Appointment._default_manager.filter(user=user).exists()


def test_the_appointment_form_needs_one_of_the_two(user, logged_in):
    response = logged_in.post(reverse("records:appointments_new"), {"reason": "checkup"})

    assert response.status_code == 200
    assert "Give a time, or a day when the time is unknown." in response.content.decode()
    assert not M.Appointment._default_manager.filter(user=user).exists()


def test_the_medication_form_carries_the_whole_schedule_builder(user, logged_in):
    body = logged_in.get(reverse("records:medications_new")).content.decode()
    for name in (
        "schedule_type",
        "times",
        "every_days",
        "days_of_week",
        "on_days",
        "off_days",
        "max_per_day",
        "with_food",
    ):
        assert f'name="{name}"' in body, name

    response = logged_in.post(
        reverse("records:medications_new"),
        {
            "kind": "medication",
            "substance": "Candesartan",
            "schedule_type": "weekly",
            "days_of_week": "1,4",
            "times": "08:00",
        },
    )

    assert response.status_code == 303
    assert M.Medication._default_manager.get(user=user).schedule == {
        "type": "weekly",
        "days_of_week": [1, 4],
        "times": ["08:00"],
    }


def test_a_present_domain_offers_none_and_keeps_yes(user, logged_in):
    M.Allergy._default_manager.create(user=user, substance="Pollen", source="owner")

    response = logged_in.get(reverse("records:allergies_list") + "?source=client")

    body = response.content.decode()
    assert M.domain_state(user, "allergies") == "present"
    assert response.context["rows"] == []  # the filter empties the table
    assert "Not asked yet" not in body  # the rows already answer the question
    assert 'value="none"' in body
    assert re.search(
        rf'<a class="tap" href="{re.escape(reverse("records:allergies_new"))}" aria-current="true"',
        body,
    ), body


def record_form(body):
    """The record form's own markup, so the header's sign-out form is never counted."""
    start = body.index('<form method="post" class="record-form')
    return body[start : body.index("</form>", start)]


def test_the_quick_panel_puts_the_two_readings_and_save_first(logged_in):
    form = record_form(
        logged_in.get(
            reverse("records:measurements_new") + "?metric=blood_pressure"
        ).content.decode()
    )

    assert 'name="value"' not in form  # a panel has no single value to offer
    order = [
        form.index(f'name="{name}"')
        for name in ("systolic", "diastolic", "at", "posture", "side", "fasted", "device", "note")
    ]
    assert order == sorted(order), order
    assert form.count('type="submit"') == 1
    save = form.index('type="submit"')
    assert form.index('name="diastolic"') < save < form.index('name="at"')


def test_the_plain_measurement_form_keeps_its_own_order(logged_in):
    form = record_form(logged_in.get(reverse("records:measurements_new")).content.decode())

    order = [
        form.index(f'name="{name}"')
        for name in ("metric", "value", "at", "posture", "side", "fasted", "device", "note")
    ]
    assert order == sorted(order), order
    # The panel reorder belongs to the quick path alone.
    assert form.index('name="note"') < form.index('name="systolic"')
    assert form.count('type="submit"') == 1


@pytest.mark.parametrize("state", ["unknown", "none"])
def test_the_owner_answer_is_stored_even_beside_a_row_and_a_later_row_takes_it_back(
    state, user, logged_in
):
    url = reverse("records:state", args=["allergies"])
    page = logged_in.get(reverse("records:allergies_list"))
    assert "Not asked yet" in page.content.decode()  # the page said the domain was unasked
    M.Allergy._default_manager.create(user=user, substance="Pollen")

    response = logged_in.post(url, {"state": state})

    assert response.status_code == 303
    assert M.DomainState._default_manager.get(user=user, domain="allergies").state == state
    assert M.domain_state(user, "allergies") == ("none" if state == "none" else "present")
    assert M.AuditEntry._default_manager.filter(user=user, action="domain_state").exists()

    M.Allergy._default_manager.create(user=user, substance="Birch")

    assert M.domain_state(user, "allergies") == "present"


@pytest.mark.parametrize("state", ["unknown", "none"])
def test_an_unasked_domain_still_stores_the_state_it_was_given(state, user, logged_in):
    response = logged_in.post(reverse("records:state", args=["allergies"]), {"state": state})

    assert response.status_code == 303
    assert M.domain_state(user, "allergies") == state
    assert M.DomainState._default_manager.get(user=user, domain="allergies").state == state
    assert M.AuditEntry._default_manager.filter(user=user, action="domain_state").exists()


def test_the_labs_list_states_its_own_domain_and_points_at_the_new_panel(user, logged_in):
    unknown = logged_in.get(reverse("records:labs_list")).content.decode()
    assert "Not asked yet" in unknown
    assert re.search(rf'<a class="tap" href="{re.escape(reverse("records:labs_new"))}"', unknown), (
        unknown
    )

    M.Lab._default_manager.create(
        user=user, panel="Lipids", analyte="LDL", value=2.5, collected_at=timezone.now()
    )
    present = logged_in.get(reverse("records:labs_list")).content.decode()
    assert "Not asked yet" not in present
    assert re.search(rf'<a class="tap" href="{re.escape(reverse("records:labs_new"))}"', present)


def test_a_refused_time_keeps_the_weekly_schedule_and_lands_on_the_times_field(
    user, logged_in, caplog
):
    capture_logs(caplog)
    refused = "25:99"

    response = logged_in.post(
        reverse("records:medications_new"),
        {
            "kind": "medication",
            "substance": "Candesartan",
            "schedule_type": "weekly",
            "days_of_week": "1,4",
            "times": refused,
        },
    )

    assert response.status_code == 200
    body = response.content.decode()
    assert re.search(r'<option value="weekly" selected', body)
    assert re.search(r'name="days_of_week"[^>]*value="1,4"', body)
    assert not re.search(r'name="times"[^>]*value="', body)
    assert "Times are 24-hour HH:MM values." in field_block(body, "times")
    assert refused not in body
    assert refused not in " ".join(f"{name}: {value}" for name, value in response.headers.items())
    assert [
        record.getMessage() for record in caplog.records if refused in record.getMessage()
    ] == []
    assert not M.Medication._default_manager.filter(user=user).exists()


def test_the_corrected_time_saves_the_schedule_it_was_given(user, logged_in):
    response = logged_in.post(
        reverse("records:medications_new"),
        {
            "kind": "medication",
            "substance": "Candesartan",
            "schedule_type": "weekly",
            "days_of_week": "1,4",
            "times": "07:30",
        },
    )

    assert response.status_code == 303
    assert M.Medication._default_manager.get(user=user).schedule == {
        "type": "weekly",
        "days_of_week": [1, 4],
        "times": ["07:30"],
    }


SHAPES = (
    {
        "name": "interval without every_days",
        "bad": {"schedule_type": "interval", "times": "08:00"},
        "field": "every_days",
        "message": "needs every_days",
        "fixed": {"every_days": "14", "times": "08:00"},
        "schedule": {"type": "interval", "every_days": 14, "times": ["08:00"]},
    },
    {
        "name": "weekly with a bad weekday",
        "bad": {"schedule_type": "weekly", "days_of_week": "9,10", "times": "08:00"},
        "field": "days_of_week",
        "message": "ISO numbers 1 to 7",
        "refused": "9,10",
        "fixed": {"days_of_week": "1,4", "times": "08:00"},
        "schedule": {"type": "weekly", "days_of_week": [1, 4], "times": ["08:00"]},
    },
    {
        "name": "cycle without off_days",
        "bad": {"schedule_type": "cycle", "on_days": "5"},
        "field": "off_days",
        "message": "needs off_days",
        "fixed": {"on_days": "5", "off_days": "2"},
        "schedule": {"type": "cycle", "on_days": 5, "off_days": 2},
    },
    {
        "name": "cycle without on_days",
        "bad": {"schedule_type": "cycle", "off_days": "2"},
        "field": "on_days",
        "message": "needs on_days",
        "fixed": {"on_days": "5", "off_days": "2"},
        "schedule": {"type": "cycle", "on_days": 5, "off_days": 2},
    },
    {
        "name": "prn without max_per_day",
        "bad": {"schedule_type": "prn"},
        "field": "max_per_day",
        "message": "needs max_per_day",
        "fixed": {"max_per_day": "2"},
        "schedule": {"type": "prn", "max_per_day": 2},
    },
)


@pytest.mark.parametrize("case", SHAPES, ids=[case["name"] for case in SHAPES])
def test_a_schedule_shape_refusal_lands_on_its_own_field(case, user, logged_in, caplog):
    """Each shape names the field to correct, and the type the owner chose survives.

    The registry refuses these fields only when the value is absent - the form's own bounds are
    the same - so a missing value is the case, and the field it names renders blank.
    """
    capture_logs(caplog)
    refused = case.get("refused", "")
    payload = {"kind": "medication", "substance": "Candesartan", **case["bad"]}

    response = logged_in.post(reverse("records:medications_new"), payload)

    assert response.status_code == 200
    body = response.content.decode()
    block = field_block(body, case["field"])
    assert case["message"] in block, block[:300]
    assert "invalid" in block.split(">", 1)[0], block[:200]
    assert not re.search(rf'name="{case["field"]}"[^>]*value="', block)
    assert re.search(rf'<option value="{case["bad"]["schedule_type"]}" selected', body)
    if refused:
        headers = " ".join(f"{name}: {value}" for name, value in response.headers.items())
        assert refused not in body
        assert refused not in headers
        assert refused not in "".join(record.getMessage() for record in caplog.records)
    assert not M.Medication._default_manager.filter(user=user).exists()

    retry = logged_in.post(
        reverse("records:medications_new"),
        {"kind": "medication", "substance": "Candesartan", **case["bad"], **case["fixed"]},
    )

    assert retry.status_code == 303
    assert M.Medication._default_manager.get(user=user).schedule == case["schedule"]


def test_a_dose_tap_lands_on_the_current_row_after_a_correction(user, logged_in, api, course):
    medication = course(started=date(2026, 11, 2))
    medication.save()
    slot = (timezone.now() + timedelta(hours=1)).isoformat()
    body = {
        "medication_id": medication.pk,
        "at": slot,
        "scheduled_for": slot,
        "dose": 1,
        "status": "skipped",
    }
    first = api.post("/api/v1/doses", data=json.dumps(body), content_type="application/json")
    assert first.status_code == 201, first.json()
    current = api.post(
        "/api/v1/doses",
        data=json.dumps({**body, "corrects_id": first.json()["id"]}),
        content_type="application/json",
    )
    assert current.status_code == 201, current.json()

    response = logged_in.post(
        reverse("records:quick_dose"),
        {"medication_id": medication.pk, "scheduled_for": slot, "status": "taken"},
    )

    rows = M.Dose._default_manager.filter(medication=medication)
    assert response.status_code == 303
    assert rows.count() == 2
    assert rows.get(pk=current.json()["id"]).status == "skipped"
    assert rows.get(pk=first.json()["id"]).status == "skipped"


def test_the_review_queue_forgets_a_row_a_correction_replaced(user, logged_in, api):
    original = api.post(
        "/api/v1/allergies",
        data=json.dumps({"substance": "Penicillin"}),
        content_type="application/json",
    ).json()
    api.post(
        "/api/v1/allergies",
        data=json.dumps({"substance": "Penicillin", "corrects_id": original["id"]}),
        content_type="application/json",
    )

    response = logged_in.get(reverse("records:dashboard"))

    assert len(response.context["review_rows"]) == 1
    assert response.context["review_rows"][0]["text"] == "Penicillin"


def test_a_corrected_row_is_marked_in_the_list_and_dated_in_the_detail(user, logged_in, api):
    original = api.post(
        "/api/v1/allergies",
        data=json.dumps({"substance": "Penicillin"}),
        content_type="application/json",
    ).json()
    api.post(
        "/api/v1/allergies",
        data=json.dumps({"substance": "Penicillin", "corrects_id": original["id"]}),
        content_type="application/json",
    )

    listing = logged_in.get(reverse("records:allergies_list")).content.decode()
    detail = logged_in.get(
        reverse("records:allergies_detail", args=[original["id"]])
    ).content.decode()

    assert listing.count('<span class="badge">Corrected</span>') == 1
    assert "Valid until" in detail


def test_the_list_hides_a_corrected_row_only_when_asked(user, logged_in, api):
    original = api.post(
        "/api/v1/allergies",
        data=json.dumps({"substance": "Penicillin"}),
        content_type="application/json",
    ).json()
    api.post(
        "/api/v1/allergies",
        data=json.dumps({"substance": "Penicillin", "corrects_id": original["id"]}),
        content_type="application/json",
    )
    url = reverse("records:allergies_list")

    default = logged_in.get(url)
    hidden = logged_in.get(url + "?corrected=hide")
    detail = logged_in.get(reverse("records:allergies_detail", args=[original["id"]]))

    assert len(default.context["rows"]) == 2
    assert [row["corrected"] for row in default.context["rows"]] == [False, True]
    assert [row["corrected"] for row in hidden.context["rows"]] == [False]
    assert default.content.decode().count('<span class="badge">Corrected</span>') == 1
    assert hidden.content.decode().count('<span class="badge">Corrected</span>') == 0
    assert "Valid until" in detail.content.decode()


def test_a_filter_value_the_list_ignores_does_not_claim_to_have_hidden_anything(user, logged_in):
    for url in (
        reverse("records:allergies_list") + "?corrected=junk",
        reverse("records:allergies_list") + "?source=junk",
        reverse("records:notes_list") + "?corrected=hide",
    ):
        rendered = logged_in.get(url).content.decode()

        assert "No records match these filters." not in rendered
        assert "Nothing recorded yet." in rendered


def test_a_domain_answered_none_prints_the_answer_not_a_count(user, logged_in):
    M.Allergy._default_manager.create(user=user, substance="Pollen")
    M.DomainState._default_manager.create(user=user, domain="allergies", state="none")

    response = logged_in.get(reverse("records:dashboard"))

    row = next(r for r in response.context["lines"] if r["domain"] == "allergies")
    assert row["state"] == "none"
    assert row["summary"] == "None"


def test_a_domain_with_rows_does_not_offer_to_be_called_unasked(user, logged_in):
    url = reverse("records:allergies_list")
    empty = logged_in.get(url).content.decode()
    M.Allergy._default_manager.create(user=user, substance="Pollen")

    filled = logged_in.get(url).content.decode()

    assert "Not asked yet" in empty
    assert "Not asked yet" not in filled


def test_an_edit_url_asks_a_stranger_to_sign_in(user):
    M.Allergy._default_manager.create(user=user, substance="Pollen")

    response = Client().get(reverse("records:allergies_edit", args=[1]))

    assert response.status_code == 302
    assert "/login/" in response["Location"]


def test_the_programmes_list_opens_each_row_on_its_own_page(user, logged_in):
    first = M.Program._default_manager.create(user=user, name="Base block", phase="base")
    second = M.Program._default_manager.create(user=user, name="Build block", phase="build")

    listing = logged_in.get(reverse("records:programs_list"))

    assert listing.status_code == 200
    assert [row["cells"][0] for row in listing.context["rows"]] == ["Build block", "Base block"]
    assert [row["detail_url"] for row in listing.context["rows"]] == [
        reverse("records:programs_detail", args=[second.pk]),
        reverse("records:programs_detail", args=[first.pk]),
    ]
    body = listing.content.decode()
    for row, programme in zip(listing.context["rows"], (second, first), strict=True):
        detail_url = row["detail_url"]
        assert f'href="{detail_url}"' in body
        detail = logged_in.get(detail_url)
        assert detail.status_code == 200
        assert programme.name in detail.content.decode()


def test_a_programme_is_created_edited_and_deleted_from_its_pages(user, logged_in):
    created = logged_in.post(
        reverse("records:programs_new"),
        {"name": "Base block", "workout_types": "strength_training, Running!"},
    )

    assert created.status_code == 303
    programme = M.Program._default_manager.get(user=user)
    assert programme.workout_types == ["strength_training", "running"]

    edited = logged_in.post(
        reverse("records:programs_edit", args=[programme.pk]),
        {"name": "Base block, week 4", "phase": "peak", "sessions_per_week": "4"},
    )

    assert edited.status_code == 303
    programme.refresh_from_db()
    assert (programme.name, programme.phase, programme.sessions_per_week) == (
        "Base block, week 4",
        "peak",
        4,
    )

    deleted = logged_in.post(reverse("records:programs_delete", args=[programme.pk]))

    assert deleted.status_code == 303
    assert deleted["Location"] == reverse("records:programs_list")
    assert not M.Program._default_manager.filter(pk=programme.pk).exists()


def test_a_programme_a_correction_dated_out_is_badged_and_cannot_be_edited(user, logged_in):
    original = M.Program._default_manager.create(user=user, name="Base block", phase="base")
    replacement = M.Program._default_manager.create(user=user, name="Base block", phase="build")
    M.apply_correction(original, replacement)

    listing = logged_in.get(reverse("records:programs_list"))
    response = logged_in.get(reverse("records:programs_edit", args=[original.pk]))
    detail = logged_in.get(reverse("records:programs_detail", args=[original.pk]))

    assert {row["detail_url"]: row["corrected"] for row in listing.context["rows"]} == {
        reverse("records:programs_detail", args=[replacement.pk]): False,
        reverse("records:programs_detail", args=[original.pk]): True,
    }
    assert listing.content.decode().count('<span class="badge">Corrected</span>') == 1
    assert "Valid until" in detail.content.decode()
    assert response.status_code == 303
    assert response["Location"] == reverse("records:programs_detail", args=[original.pk])
    texts = [str(message) for message in get_messages(response.wsgi_request)]
    assert "A correction replaced this record; edit its replacement." in texts


def test_the_old_programme_page_redirects_a_get_and_refuses_a_post(user, logged_in):
    response = logged_in.get(reverse("records:program"))

    assert response.status_code == 301
    assert response["Location"] == reverse("records:programs_list")

    refused = logged_in.post(reverse("records:program"), {"name": "Base block"})

    assert refused.status_code == 405
    assert not M.Program._default_manager.filter(user=user).exists()


def test_the_old_programme_page_takes_a_bookmarked_id_to_that_programme(user, stranger, logged_in):
    mine = M.Program._default_manager.create(user=user, name="Base block")
    theirs = M.Program._default_manager.create(user=stranger, name="Build block")
    old = reverse("records:program")

    own = logged_in.get(f"{old}?id={mine.pk}")
    other = logged_in.get(f"{old}?id={theirs.pk}")
    missing = logged_in.get(f"{old}?id={mine.pk + theirs.pk}")
    unnumbered = logged_in.get(f"{old}?id=%C2%B2")

    assert own.status_code == 301
    assert own["Location"] == reverse("records:programs_detail", args=[mine.pk])
    assert other.status_code == 301
    assert other["Location"] == reverse("records:programs_list")
    assert missing.status_code == 301
    assert missing["Location"] == reverse("records:programs_list")
    assert unnumbered.status_code == 301
    assert unnumbered["Location"] == reverse("records:programs_list")


def test_deleting_a_programme_a_correction_replaced_is_refused(user, logged_in):
    original = M.Program._default_manager.create(user=user, name="Base block")
    replacement = M.Program._default_manager.create(user=user, name="Build block")
    M.apply_correction(original, replacement)

    response = logged_in.post(reverse("records:programs_delete", args=[original.pk]))

    texts = [str(message) for message in get_messages(response.wsgi_request)]
    assert response.status_code == 302
    assert "A correction replaces this record; delete that first." in texts
    assert M.Program._default_manager.filter(pk=original.pk).exists()


def test_programmes_with_no_start_date_come_back_newest_created_first(user, logged_in):
    first = M.Program._default_manager.create(user=user, name="First block")
    second = M.Program._default_manager.create(user=user, name="Second block")
    third = M.Program._default_manager.create(user=user, name="Third block")
    M.Program._default_manager.filter(pk__in=[first.pk, second.pk, third.pk]).update(
        created_at=timezone.now()
    )

    listing = logged_in.get(reverse("records:programs_list"))

    assert [row["cells"][0] for row in listing.context["rows"]] == [
        "Third block",
        "Second block",
        "First block",
    ]
