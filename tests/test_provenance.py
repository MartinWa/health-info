"""Provenance: a client transcription lands unconfirmed, and only the owner confirms it."""

import json
from datetime import date

import pytest
from django.urls import reverse
from django.utils import timezone

from records import models as M
from records import schedule as S


def call(client, method, url, payload=None):
    if payload is None:
        return getattr(client, method)(url)
    return getattr(client, method)(url, data=json.dumps(payload), content_type="application/json")


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("/api/v1/allergies", {"substance": "Penicillin"}),
        ("/api/v1/medications", {"substance": "Testamol", "started": str(timezone.localdate())}),
        ("/api/v1/vaccinations", {"vaccine": "Influenza"}),
    ],
)
def test_a_client_transcription_lands_unconfirmed(path, body, api):
    response = call(api, "post", path, body)

    assert response.status_code == 201
    assert response.json()["verification_status"] == "unconfirmed"


@pytest.mark.parametrize("path", ["/api/v1/allergies", "/api/v1/vaccinations"])
def test_a_client_cannot_declare_its_own_row_verified(path, api):
    body = {"substance": "Penicillin"} if "allergies" in path else {"vaccine": "Influenza"}

    response = call(api, "post", path, {**body, "verification_status": "confirmed"})

    assert response.status_code == 422
    assert response.json()["error"]["details"] == ["verification_status"]


def test_the_summary_shows_an_unconfirmed_allergy_as_such(user, api):
    call(api, "post", "/api/v1/allergies", {"substance": "Penicillin"})

    block = api.get("/api/v1/summary").json()["summary"]["constraints"]["allergies"]
    assert block["state"] == "present"
    assert block["items"][0]["verification_status"] == "unconfirmed"


def test_the_owner_confirms_an_agent_row_in_the_review_page(user, api, logged_in):
    created = call(api, "post", "/api/v1/allergies", {"substance": "Penicillin"}).json()

    page = logged_in.get(reverse("records:memory_review")).content.decode()
    assert "Penicillin" in page

    response = logged_in.post(
        reverse("records:memory_review"),
        {"kind": "allergies", "id": created["id"], "action": "confirm"},
    )

    assert response.status_code == 303
    row = M.Allergy._default_manager.get(pk=created["id"])
    assert row.verification_status == "confirmed"


def test_a_corrected_course_keeps_the_unit_vocabulary_and_the_overlap_rule(user, api):
    first = call(
        api,
        "post",
        "/api/v1/medications",
        {"substance": "Testamol", "started": "2026-11-02", "unit": "mg", "strength": 20},
    )
    assert first.status_code == 201
    assert first.json()["unit"] == "mg"

    copy = call(
        api,
        "post",
        "/api/v1/medications",
        {"substance": "Testamol", "started": "2026-11-02", "unit": "mg", "strength": 20},
    )
    assert copy.status_code == 422
    assert "overlaps" in copy.json()["error"]["message"]

    corrected = call(
        api,
        "post",
        "/api/v1/medications",
        {
            "substance": "Testamol",
            "started": "2026-11-02",
            "unit": "mg",
            "strength": 40,
            "corrects_id": first.json()["id"],
        },
    )
    assert corrected.status_code == 201
    assert M.Medication._default_manager.get(pk=first.json()["id"]).valid_until is not None


def test_a_transcribed_collection_is_written_and_removed_like_any_other(user, api):
    created = call(
        api, "post", "/api/v1/vaccinations", {"vaccine": "Influenza", "lot": "A1"}
    ).json()
    edited = call(api, "patch", f"/api/v1/vaccinations/{created['id']}", {"lot": "B2"})
    assert edited.status_code == 200
    assert edited.json()["lot"] == "B2"

    assert call(api, "delete", f"/api/v1/vaccinations/{created['id']}").status_code == 204
    assert call(api, "delete", "/api/v1/labs/0").status_code == 405


def test_a_course_folds_the_printed_unit_spelling_it_was_given(user, api):
    created = api.post(
        "/api/v1/medications",
        data=json.dumps({"substance": "Levaxin", "strength": 50, "unit": "mcg"}),
        content_type="application/json",
    )

    assert created.status_code == 201, created.json()
    assert created.json()["unit"] == "ug"


def test_a_refuted_course_schedules_nothing(user, api):
    schedule = {"type": "daily", "times": ["08:00"]}
    M.Medication._default_manager.create(
        user=user,
        substance="Ramipril",
        schedule=schedule,
        started=date(2026, 11, 2),
        verification_status="refuted",
    )
    day = date(2026, 11, 2)

    assert S.planned_slots(user, day, day) == []
    assert call(api, "get", "/api/v1/summary").json()["summary"]["regimen"] == {
        "active_medications": 0,
        "indication_recorded": False,
    }


def test_a_confirmed_course_still_schedules(user):
    schedule = {"type": "daily", "times": ["08:00"]}
    M.Medication._default_manager.create(
        user=user, substance="Ramipril", schedule=schedule, started=date(2026, 11, 2)
    )
    day = date(2026, 11, 2)

    assert len(S.planned_slots(user, day, day)) == 1


def test_a_refuted_course_does_not_block_a_new_course_of_the_same_substance(
    user, logged_in, course
):
    schedule = {"type": "daily", "times": ["08:00"]}
    course(
        substance="Ibuprofen",
        schedule=schedule,
        started=date(2026, 11, 2),
        verification_status="refuted",
    ).save()

    fresh = course(substance="Ibuprofen", schedule=schedule, started=date(2026, 11, 5))
    fresh.full_clean()

    response = logged_in.post(
        reverse("records:medications_new"),
        {
            "kind": "medication",
            "substance": "Ibuprofen",
            "strength": "400",
            "unit": "mg",
            "route": "oral",
            "schedule_type": "daily",
            "times": "08:00",
            "started": "2026-11-05",
        },
    )

    assert response.status_code == 303, response.content.decode()[:400]


def test_a_refuted_course_takes_no_dose_from_a_token_or_the_quick_page(user, api, logged_in):
    schedule = {"type": "daily", "times": ["08:00"]}
    course = M.Medication._default_manager.create(
        user=user,
        substance="Ramipril",
        schedule=schedule,
        started=date(2026, 11, 2),
        verification_status="refuted",
    )

    posted = call(
        api,
        "post",
        "/api/v1/doses",
        {
            "medication_id": course.pk,
            "at": "2026-11-02T08:00:00Z",
            "scheduled_for": "2026-11-02T08:00:00Z",
        },
    )
    tapped = logged_in.post(
        reverse("records:quick_dose"), {"medication_id": course.pk, "status": "taken"}
    )

    assert posted.status_code == 422
    assert posted.json()["error"]["details"] == ["medication_id"]
    assert tapped.status_code == 404
    assert M.Dose._default_manager.filter(user=user).count() == 0
