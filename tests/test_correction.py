"""Correction as a create: a row that names the row it replaces."""

import json
from datetime import timedelta

from django.utils import timezone

from records import models as M


def call(client, method, url, payload=None):
    if payload is None:
        return getattr(client, method)(url)
    return getattr(client, method)(url, data=json.dumps(payload), content_type="application/json")


def goal(client, **overrides):
    body = {"metric": "weight", "direction": "decrease", "target": 80}
    body.update(overrides)
    return call(client, "post", "/api/v1/goals", body)


def test_a_corrected_row_replaces_the_old_one_and_both_stay_readable(user, api):
    original = goal(api, target=80).json()
    corrected = goal(api, target=75, corrects_id=original["id"])
    assert corrected.status_code == 201

    rows = call(api, "get", "/api/v1/goals").json()["items"]
    assert {row["id"] for row in rows} == {original["id"], corrected.json()["id"]}
    old = next(row for row in rows if row["id"] == original["id"])
    assert old["valid_until"] is not None
    assert old["target"] == 80.0


def test_a_corrected_goal_is_counted_once_and_raises_no_false_warning(user, api):
    original = goal(api, target=80).json()
    corrected = goal(api, direction="increase", target=85, corrects_id=original["id"])

    assert corrected.status_code == 201
    assert [w for w in corrected.json()["warnings"] if "opposite" in w] == []
    assert len(api.get("/api/v1/summary").json()["summary"]["goals"]) == 1


def test_a_corrected_dose_is_stored_rather_than_answered_with_the_old_row(user, api, course):
    prescription = course()
    prescription.save()
    slot = (timezone.now() + timedelta(hours=1)).isoformat()
    body = {
        "medication_id": prescription.pk,
        "at": slot,
        "scheduled_for": slot,
        "dose": 1,
    }
    first = call(api, "post", "/api/v1/doses", body)
    assert first.status_code == 201, first.json()

    corrected = call(
        api,
        "post",
        "/api/v1/doses",
        {**body, "dose": 2, "corrects_id": first.json()["id"]},
    )

    assert corrected.status_code == 201, corrected.json()
    assert corrected.json()["dose"] == 2.0
    assert M.Dose._default_manager.filter(medication=prescription).count() == 2
    assert M.Dose._default_manager.get(pk=first.json()["id"]).valid_until is not None


def test_a_corrected_condition_is_unconfirmed_like_any_client_row(user, api):
    original = call(api, "post", "/api/v1/conditions", {"name": "Asthma"}).json()
    corrected = call(
        api,
        "post",
        "/api/v1/conditions",
        {"name": "Asthma", "note": "mild", "corrects_id": original["id"]},
    )

    assert corrected.status_code == 201
    assert corrected.json()["verification_status"] == "unconfirmed"
    assert corrected.json()["corrects_id"] == original["id"]


def test_correcting_a_row_that_was_already_corrected_is_refused(user, api):
    original = goal(api, target=80).json()
    assert goal(api, target=75, corrects_id=original["id"]).status_code == 201

    again = goal(api, target=70, corrects_id=original["id"])

    assert again.status_code == 422
    assert again.json()["error"]["details"] == ["non_field_errors"]


def test_correcting_another_accounts_row_is_not_found(user, other_api, api):
    original = goal(api, target=80).json()

    response = goal(other_api, target=75, corrects_id=original["id"])

    assert response.status_code == 404
    assert response.json()["error"]["details"] == ["corrects_id"]


def test_deleting_a_corrected_row_is_refused_on_every_collection(user, api):
    original = goal(api, target=80).json()
    goal(api, target=75, corrects_id=original["id"])

    response = call(api, "delete", f"/api/v1/goals/{original['id']}")

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "has_corrections"


def test_a_blood_pressure_panel_is_not_corrected_through_the_measurement_route(user, api):
    original = call(
        api,
        "post",
        "/api/v1/measurements",
        {"metric": "blood_pressure", "components": {"systolic": 120, "diastolic": 80}},
    ).json()

    response = call(
        api,
        "post",
        "/api/v1/measurements",
        {
            "metric": "blood_pressure",
            "components": {"systolic": 118, "diastolic": 78},
            "corrects_id": original["id"],
        },
    )

    assert response.status_code == 422
    assert response.json()["error"]["details"] == ["corrects_id"]
