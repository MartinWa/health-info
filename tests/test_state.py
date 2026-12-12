"""The three-way domain state: what "none" outlives and what takes it back."""

import json
from datetime import date
from decimal import Decimal

import pytest
from django.urls import reverse
from django.utils import timezone

from records import models as M
from records import registries as R


def call(client, method, url, payload=None):
    if payload is None:
        return getattr(client, method)(url)
    return getattr(client, method)(url, data=json.dumps(payload), content_type="application/json")


def put_state(client, domain, state):
    return call(client, "put", f"/api/v1/state/{domain}", {"state": state})


@pytest.fixture
def old_injury(user):
    return M.Injury._default_manager.create(user=user, area="knee", status="resolved")


def test_an_older_record_stays_readable_but_does_not_erase_none(user, api, old_injury):
    assert put_state(api, "injuries", "none").status_code == 200

    summary = api.get("/api/v1/summary").json()["summary"]
    assert summary["constraints"]["injuries"]["state"] == "none"
    assert "injuries" not in summary["missing"]
    assert api.get("/api/v1/injuries").json()["count"] == 1


def test_a_record_written_after_the_answer_takes_the_domain_back(user, api):
    put_state(api, "injuries", "none")
    created = call(api, "post", "/api/v1/injuries", {"area": "knee", "status": "active"})
    assert created.status_code == 201

    summary = api.get("/api/v1/summary").json()["summary"]
    assert summary["constraints"]["injuries"]["state"] == "present"
    assert "injuries" not in summary["missing"]


def test_unknown_leaves_the_domain_in_missing(user, api):
    put_state(api, "conditions", "unknown")

    summary = api.get("/api/v1/summary").json()["summary"]
    assert summary["constraints"]["conditions"]["state"] == "unknown"
    assert "conditions" in summary["missing"]


def test_the_answer_is_audited_without_a_value(user, api, old_injury):
    put_state(api, "injuries", "none")

    entry = M.AuditEntry._default_manager.get(user=user, action="domain_state")
    assert entry.object_kind == "records.DomainState"
    assert entry.object_id == "injuries"
    assert entry.detail == {"state": "none"}
    assert "knee" not in json.dumps(entry.detail)


def test_one_domain_that_cannot_be_none_is_refused_with_the_ones_that_can(user, api):
    response = put_state(api, "identity", "none")

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "invalid_state"
    assert error["details"] == ["domain"]
    assert error["allowed"] == sorted(R.NONE_ELIGIBLE)
    assert not M.DomainState._default_manager.filter(user=user).exists()


def test_present_is_derived_and_cannot_be_written(user, api):
    response = put_state(api, "conditions", "present")

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["details"] == ["state"]
    assert error["allowed"] == ["unknown", "none"]
    assert not M.DomainState._default_manager.filter(user=user).exists()


def test_none_survives_a_later_delete_of_the_row_it_outlived(user, api, old_injury):
    put_state(api, "injuries", "none")
    call(api, "delete", f"/api/v1/injuries/{old_injury.pk}")

    assert M.domain_state(user, "injuries") == "none"


def test_the_programme_has_no_state_of_its_own(api):
    response = put_state(api, "program", "none")

    assert response.status_code == 422
    assert response.json()["error"]["details"] == ["domain"]
    assert "program" not in R.NONE_ELIGIBLE


def test_the_state_route_answers_with_the_state_in_force(user, api):
    call(api, "post", "/api/v1/conditions", {"name": "Asthma"})

    response = put_state(api, "conditions", "unknown")

    assert response.status_code == 200
    assert response.json()["state"]["state"] == "present"


def test_a_dated_out_row_does_not_answer_for_the_domain(user, api):
    row = call(api, "post", "/api/v1/measurements", {"metric": "waist", "value": 84}).json()
    M.Measurement._default_manager.filter(pk=row["id"]).update(valid_until=timezone.now())

    summary = api.get("/api/v1/summary").json()["summary"]

    assert summary["availability"]["measurements"]["state"] == "unknown"
    assert "measurements" in summary["missing"]


def test_deleting_a_correction_answers_for_the_domain_again(user, api):
    original = call(api, "post", "/api/v1/measurements", {"metric": "waist", "value": 84}).json()
    replacement = call(
        api,
        "post",
        "/api/v1/measurements",
        {"metric": "waist", "value": 85, "corrects_id": original["id"]},
    ).json()
    assert call(api, "delete", f"/api/v1/measurements/{replacement['id']}").status_code == 204

    summary = api.get("/api/v1/summary").json()["summary"]

    assert summary["availability"]["measurements"]["state"] == "present"
    assert summary["availability"]["measurements"]["count"] == 1
    assert "measurements" not in summary["missing"]


def test_missing_names_only_the_domains_that_accept_an_answer(api):
    missing = api.get("/api/v1/summary").json()["summary"]["missing"]

    assert set(missing) <= R.NONE_ELIGIBLE
    assert "identity" not in missing
    assert "program" not in missing


def test_the_summary_publishes_a_state_for_every_domain_an_answer_settles(user, api):
    published = api.get("/api/v1/summary").json()["summary"]["domains"]

    assert {row["domain"] for row in published} == set(R.NONE_ELIGIBLE)

    put_state(api, "injuries", "none")

    answered = {
        row["domain"]: row for row in api.get("/api/v1/summary").json()["summary"]["domains"]
    }
    assert answered["injuries"]["state"] == "none"
    assert answered["injuries"]["updated_at"] is not None
    assert answered["symptoms"]["updated_at"] is None


def test_a_domain_a_later_row_took_back_carries_no_stamp(user, api):
    put_state(api, "injuries", "none")
    call(api, "post", "/api/v1/injuries", {"area": "knee", "status": "active"})

    published = {
        row["domain"]: row for row in api.get("/api/v1/summary").json()["summary"]["domains"]
    }

    assert published["injuries"]["state"] == "present"
    assert published["injuries"]["updated_at"] is None


def test_none_outlives_a_row_of_its_own_that_was_dismissed(user, api, logged_in):
    assert put_state(api, "allergies", "none").status_code == 200
    created = call(api, "post", "/api/v1/allergies", {"substance": "Peanut"}).json()
    logged_in.post(
        reverse("records:memory_review"),
        {"kind": "allergies", "action": "dismiss", "id": created["id"]},
    )

    summary = api.get("/api/v1/summary").json()["summary"]

    assert summary["constraints"]["allergies"]["state"] == "none"
    assert "allergies" not in summary["missing"]


def split_course(logged_in, medication, change_date):
    return logged_in.post(
        reverse("records:medications_edit", args=[medication.pk]),
        {
            "kind": "medication",
            "substance": medication.substance,
            "strength": "16",
            "unit": "mg",
            "route": "oral",
            "schedule_type": "daily",
            "times": "08:00",
            "started": medication.started.isoformat(),
            "change_date": change_date,
            "with_food": "",
        },
    )


def test_a_split_answers_the_none_though_its_created_at_predates_it(
    user, api, logged_in, course, known_since
):
    first = course(started=date(2026, 11, 1), strength=Decimal("8"))
    first.full_clean()
    first.save()
    known_since(first)
    assert put_state(api, "medications", "none").status_code == 200
    assert M.domain_state(user, "medications") == "none"

    assert split_course(logged_in, first, "2026-11-04").status_code == 303

    assert M.Medication._default_manager.filter(user=user).count() == 2
    split = M.Medication._default_manager.get(user=user, started=date(2026, 11, 4))
    explicit = M.DomainState._default_manager.get(user=user, domain="medications")
    assert split.created_at < explicit.updated_at < split.updated_at
    assert M.domain_state(user, "medications") == "present"


def test_a_row_recorded_before_the_none_and_left_alone_still_answers_none(user, api, course):
    first = course(started=date(2026, 11, 1))
    first.full_clean()
    first.save()

    assert put_state(api, "medications", "none").status_code == 200

    assert M.Medication._default_manager.filter(user=user).count() == 1
    assert M.domain_state(user, "medications") == "none"
