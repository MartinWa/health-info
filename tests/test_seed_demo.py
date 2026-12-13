"""The synthetic seed the documentation screenshots come from."""

import re
from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client
from django.utils import timezone

from records import models as M
from records import schedule as S

pytestmark = pytest.mark.django_db


def test_seed_demo_fills_a_history_that_renders():
    call_command("seed_demo")

    user = get_user_model().objects.get(username="demo")
    today = timezone.localdate()
    assert M.Medication.objects.filter(user=user).count() == 5
    assert M.Dose.objects.filter(user=user).count() > 300

    counts = S.adherence(user, today - timedelta(days=84), today)
    assert counts["expected"] > 250
    assert counts["unlogged"] > 0
    assert 0.8 < counts["coverage"] < 1.0

    panel = M.Measurement.objects.filter(user=user, metric="blood_pressure").first()
    assert panel.components.count() == 2

    claim = M.MemoryEntry.objects.get(user=user, subject="penicillin_reaction", status="superseded")
    assert claim.valid_until is not None

    client = Client()
    client.force_login(user)
    response = client.get("/")
    assert response.status_code == 200
    body = response.content.decode()
    assert re.search(r"heat-cell level-[1-4]", body)
    assert 'class="chart-line"' in body
    assert "Metformin" in body


def test_seed_demo_refuses_a_database_it_already_filled():
    get_user_model().objects.create_user("owner", password="taken")
    with pytest.raises(CommandError, match="already holds"):
        call_command("seed_demo")
