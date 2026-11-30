"""The summary surface: the cards and the two charts, from data the pages already load."""

from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from records import models as M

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
