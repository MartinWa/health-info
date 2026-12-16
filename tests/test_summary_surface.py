"""The summary surface: the cards and the two charts, from data the pages already load."""

from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from records import models as M
from records import schedule as S
from records import summary

pytestmark = pytest.mark.django_db


def _weigh(user, days_ago, kilos):
    return M.Measurement._default_manager.create(
        user=user,
        metric="body_weight",
        value=kilos,
        at=timezone.now() - timedelta(days=days_ago),
    )


def test_the_dashboard_cards_read_the_numbers_it_already_computes(user, logged_in):
    _weigh(user, 3, 82)
    _weigh(user, 1, 81)
    body = logged_in.get(reverse("records:dashboard")).content.decode()

    assert 'class="stat-grid"' in body
    assert "81 kg" in body
    assert "stat-value" in body


def test_the_weight_trend_is_an_svg_with_a_text_alternative(user, logged_in):
    _weigh(user, 3, 82)
    _weigh(user, 1, 81)
    body = logged_in.get(reverse("records:dashboard")).content.decode()

    assert 'class="chart"' in body
    assert 'role="img"' in body
    assert "2 readings" in body


def test_one_weight_reading_draws_no_trend(user, logged_in):
    _weigh(user, 1, 81)

    body = logged_in.get(reverse("records:dashboard")).content.decode()

    assert 'class="chart"' not in body


def test_the_adherence_heatmap_marks_every_day_of_the_window(user, logged_in, course):
    course().save()

    body = logged_in.get(reverse("records:dashboard")).content.decode()

    assert "heat-cell" in body
    assert "heatmap-grid" in body
    assert "level-" in body


def test_an_as_needed_dose_does_not_mark_its_day_complete(user, course, known_since):
    today = timezone.localdate()
    yesterday = today - timedelta(days=1)
    medication = course(started=yesterday)
    medication.save()
    known_since(medication)
    slot = S.planned_slots(user, yesterday, yesterday)[0]["scheduled_for"]
    M.Dose._default_manager.create(
        user=user, medication=medication, status="taken", at=slot, scheduled_for=slot
    )
    M.Dose._default_manager.create(
        user=user, medication=medication, status="taken", at=timezone.now()
    )
    levels = {
        cell["date"]: cell["level"]
        for column in summary.adherence_weeks(user)["weeks"]
        for cell in column["cells"]
    }

    assert levels[yesterday] == 3
    assert levels[today] == 0


def test_a_lab_value_outside_its_range_is_flagged(user, logged_in):
    M.Lab._default_manager.create(
        user=user,
        panel="Metabolic",
        analyte="LDL",
        value=5,
        unit="mmol/L",
        ref_low=1,
        ref_high=3,
        collected_at=timezone.now(),
    )
    row = M.Lab._default_manager.get(user=user, analyte="LDL")

    body = logged_in.get(reverse("records:labs_detail", args=[row.pk])).content.decode()

    assert 'class="badge badge-warning"' in body
    assert "Outside reference" in body
    assert "stat-grid" in body


def test_lab_readings_in_two_units_stay_on_separate_series(user):
    for days_ago, value, unit in (
        (4, 140, "g/L"),
        (3, 138, "g/L"),
        (2, 142, "g/L"),
        (1, 13.8, "g/dL"),
        (0, 14.2, "g/dL"),
    ):
        M.Lab._default_manager.create(
            user=user,
            panel="Hematology",
            analyte="Hemoglobin",
            value=value,
            unit=unit,
            collected_at=timezone.now() - timedelta(days=days_ago),
        )

    charts = summary.analyte_charts(M.Lab._default_manager.filter(user=user), "Hemoglobin")

    assert [chart["unit"] for chart in charts] == ["g/dL", "g/L"]
    assert [len(chart["dots"]) for chart in charts] == [2, 3]


def test_the_follow_up_card_counts_past_the_five_it_lists(user, logged_in):
    for days_ago in range(1, 8):
        M.MemoryEntry._default_manager.create(
            user=user,
            kind="follow_up",
            subject="review",
            statement=f"follow up {days_ago}",
            observed_at=timezone.now() - timedelta(days=days_ago),
            due_at=timezone.now() - timedelta(days=days_ago),
        )

    stats = logged_in.get(reverse("records:dashboard")).context["stats"]
    card = next(stat for stat in stats if stat["label"] == "Follow-ups due")

    assert card["value"] == "7"


def test_a_day_only_appointment_still_counts_on_its_own_day(user, logged_in):
    today = timezone.localdate()
    M.Appointment._default_manager.create(
        user=user,
        at=M.account_midnight(today),
        on=today,
        place="checkup",
    )

    body = logged_in.get(reverse("records:dashboard")).content.decode()

    assert "checkup" in body
    assert timezone.localdate().strftime("%d %b").lstrip("0") in body
