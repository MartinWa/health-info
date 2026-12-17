"""The API contract: envelope, auth, paging, write rules and the errors that must not leak."""

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.http import HttpResponse, HttpResponseRedirect
from django.test import Client, RequestFactory
from django.utils import timezone

from records import api as A
from records import models as M
from records import registries as R
from records import schedule as S
from records.api import queries
from records.api.routers import measurements
from records.middleware import ApiGuardMiddleware


def call(client, method, url, payload=None):
    if payload is None:
        return getattr(client, method)(url)
    return getattr(client, method)(url, data=json.dumps(payload), content_type="application/json")


def get(client, url):
    response = client.get(url)
    return response, response.json() if response["Content-Type"].startswith(
        "application/json"
    ) else None


def post(client, url, payload):
    return call(client, "post", url, payload)


def patch(client, url, payload):
    return call(client, "patch", url, payload)


def body(response):
    return json.loads(response.content)


def test_every_endpoint_requires_a_bearer_token():
    client = Client()
    for url in ("/person", "/environment", "/goals", "/summary", "/health", "/expected-doses"):
        response = client.get(f"/api/v1{url}")
        assert response.status_code == 401, url
        assert response["WWW-Authenticate"].startswith("Bearer")
        assert body(response)["error"]["code"] == "invalid_credentials"


def test_the_token_is_never_accepted_from_a_query_string(api_token):
    _, raw = api_token
    response = Client().get(f"/api/v1/goals?token={raw}")
    assert response.status_code == 401
    assert raw not in response.content.decode()


def test_bad_expired_and_revoked_tokens_read_the_same(user):
    expired_row, expired = M.ApiToken.issue(
        user, "expired", expires_at=timezone.now() - timedelta(minutes=1)
    )
    revoked_row, revoked = M.ApiToken.issue(user, "revoked")
    revoked_row.revoke()
    bodies = []
    for token in ("not-a-token", expired, revoked):
        response = Client().get("/api/v1/goals", HTTP_AUTHORIZATION=f"Bearer {token}")
        assert response.status_code == 401
        payload = body(response)
        payload.pop("generated_at")
        bodies.append(payload)
    assert bodies[0] == bodies[1] == bodies[2]
    assert expired_row.pk and revoked_row.pk


def test_healthz_stays_anonymous(client):
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_every_success_carries_the_envelope(api):
    response, payload = get(api, "/api/v1/person")
    assert response.status_code == 200
    assert payload["contract_version"] == A.CONTRACT_VERSION
    assert payload["registry_version"] == R.REGISTRY_VERSION
    assert payload["generated_at"]
    assert "person" in payload


def test_api_responses_are_never_cached(api):
    response, _ = get(api, "/api/v1/goals")
    assert response["Cache-Control"] == "no-store"
    assert "Authorization" in response["Vary"]
    assert response.get("ETag") is None


def test_decimals_are_json_numbers(api):
    post(api, "/api/v1/goals", {"metric": "weight", "direction": "decrease", "target": 90.5})
    response, payload = get(api, "/api/v1/goals")
    assert isinstance(payload["items"][0]["target"], float)
    assert '"target": 90.5' in response.content.decode()


def test_collections_page_with_a_count_and_has_more(api):
    for index in range(3):
        post(api, "/api/v1/notes", {"body": f"note {index}"})
    response, payload = get(api, "/api/v1/notes?limit=2")
    assert payload["count"] == 3
    assert payload["has_more"] is True
    assert len(payload["items"]) == 2
    assert payload["previous"] is None
    assert payload["next"] == "/api/v1/notes?limit=2&offset=2"
    _, second = get(api, payload["next"])
    assert second["has_more"] is False
    assert len(second["items"]) == 1
    assert second["next"] is None
    assert second["previous"] == "/api/v1/notes?limit=2&offset=0"


def test_a_write_returns_the_resource_and_a_location(api):
    response = post(api, "/api/v1/notes", {"body": "a note"})
    assert response.status_code == 201
    assert response["Location"] == f"/api/v1/notes/{body(response)['id']}"
    assert body(response)["source"] == "client"
    assert body(response)["reported_by"] == "health-mcp"
    assert body(response)["body"] == "a note"


def test_patch_distinguishes_an_absent_field_from_null(api):
    created = post(
        api,
        "/api/v1/symptoms",
        {
            "name": "headache",
            "onset_at": "2026-11-20T09:00:00Z",
            "resolved_at": "2026-11-20T12:00:00Z",
        },
    ).json()
    untouched = patch(api, f"/api/v1/symptoms/{created['id']}", {}).json()
    assert untouched["resolved_at"].startswith("2026-11-20T12:00:00")
    cleared = patch(api, f"/api/v1/symptoms/{created['id']}", {"resolved_at": None}).json()
    assert cleared["resolved_at"] is None


def test_a_field_left_empty_on_create_can_be_filled_by_itself(api):
    created = post(api, "/api/v1/programs", {"name": "Base block", "phase": "base"}).json()
    assert created["started"] is None

    filled = patch(api, f"/api/v1/programs/{created['id']}", {"started": "2026-12-01"}).json()

    assert filled["started"] == "2026-12-01"
    assert filled["name"] == "Base block"
    assert filled["phase"] == "base"


def test_unknown_fields_are_422_and_the_value_is_never_echoed(api):
    sentinel = "sentinel-9f3a-do-not-echo"
    response = post(api, "/api/v1/notes", {"body": "ok", "extra_field": sentinel})
    assert response.status_code == 422
    assert sentinel not in response.content.decode()
    error = body(response)["error"]
    assert error["code"] == "validation_error"
    assert error["details"] == ["extra_field"]


def test_a_field_left_out_and_a_field_never_declared_are_told_apart(api):
    sentinel = "sentinel-9f3a-do-not-echo"
    response = post(api, "/api/v1/conditions", {"status": "active", "extra_field": sentinel})

    assert response.status_code == 422
    assert sentinel not in response.content.decode()
    error = body(response)["error"]
    assert error["message"] == "Some fields are invalid."
    assert set(error["details"]) == {"name", "extra_field"}
    assert error["required"] == ["name"]
    assert error["unknown"] == ["extra_field"]
    assert error["fields"] == {"name": "required", "extra_field": "unknown"}


def test_each_refused_field_says_which_kind_of_mistake_it_made(api):
    response = post(
        api,
        "/api/v1/events",
        {"kind": "travel", "start": "2026-11-02T10:00:00Z", "note": 5},
    )

    assert response.status_code == 422
    error = body(response)["error"]
    assert set(error["details"]) == {"start", "note"}
    assert error["fields"] == {"start": "precision", "note": "type"}


def test_an_over_long_field_is_told_apart_from_a_missing_one(api):
    response = post(
        api, "/api/v1/memory", {"kind": "fact", "subject": "sleep", "statement": "x" * 281}
    )

    assert response.status_code == 422
    assert body(response)["error"]["fields"] == {
        "statement": "too_long",
        "observed_at": "required",
    }


def test_a_missing_id_is_404_never_403(api):
    response = call(api, "get", "/api/v1/goals/999")
    assert response.status_code == 404
    assert body(response)["error"]["code"] == "not_found"


def test_an_unknown_verb_is_405_and_an_unknown_route_is_404(api):
    assert call(api, "delete", "/api/v1/person").status_code == 405
    response = call(api, "get", "/api/v1/nope")
    assert response.status_code == 404
    assert body(response)["error"]["code"] == "not_found"


def test_a_body_id_resolves_owner_scoped(api, other_api, course):
    medication = course()
    medication.save()
    response = post(
        other_api,
        "/api/v1/doses",
        {"medication_id": medication.pk, "status": "taken", "at": "2026-11-24T08:00:00Z"},
    )
    assert response.status_code == 404
    assert body(response)["error"]["details"] == ["medication_id"]


def test_a_body_limit_is_413(api):
    response = post(api, "/api/v1/notes", {"body": "x" * (64 * 1024)})
    assert response.status_code == 413
    assert body(response)["error"]["code"] == "payload_too_large"


def test_an_internal_error_hides_the_traceback():
    request = RequestFactory().get("/api/v1/goals")
    response = A.api.on_exception(request, RuntimeError("sentinel-traceback"))
    assert response.status_code == 500
    assert "sentinel-traceback" not in response.content.decode()
    assert b"Traceback" not in response.content


def test_a_retried_dose_is_a_no_op(api, course):
    medication = course()
    medication.save()
    payload = {
        "medication_id": medication.pk,
        "status": "taken",
        "at": "2026-11-24T08:30:00+01:00",
        "scheduled_for": "2026-11-24T08:00:00+01:00",
    }
    first = post(api, "/api/v1/doses", payload)
    assert first.status_code == 201
    again = post(api, "/api/v1/doses", payload)
    assert again.status_code == 200
    assert body(again)["id"] == body(first)["id"]
    assert M.Dose._default_manager.filter(medication=medication).count() == 1


def test_a_validated_dose_on_a_slot_that_is_taken_answers_that_row(api, course):
    medication = course()
    medication.save()
    payload = {
        "medication_id": medication.pk,
        "status": "taken",
        "at": "2026-11-24T08:30:00+01:00",
        "scheduled_for": "2026-11-24T08:00:00+01:00",
    }
    logged = post(api, "/api/v1/doses", payload)
    validated = post(api, "/api/v1/doses/validate", payload)

    assert validated.status_code == 200, body(validated)
    assert "Location" not in validated
    assert body(validated)["id"] == body(logged)["id"]
    assert M.Dose._default_manager.filter(medication=medication).count() == 1


def test_a_scheduled_course_refuses_a_dose_with_no_slot(api, course):
    medication = course()
    medication.save()
    response = post(
        api,
        "/api/v1/doses",
        {"medication_id": medication.pk, "status": "taken", "at": "2026-11-24T08:30:00Z"},
    )
    assert response.status_code == 422
    error = body(response)["error"]
    assert error["code"] == "validation_error"
    assert error["details"] == ["scheduled_for"]
    assert "scheduled_for" not in error["message"]
    assert M.Dose._default_manager.filter(medication=medication).count() == 0


def test_a_scheduled_course_accepts_a_dose_that_names_its_slot(api, course):
    medication = course()
    medication.save()
    response = post(
        api,
        "/api/v1/doses",
        {
            "medication_id": medication.pk,
            "status": "taken",
            "at": "2026-11-24T08:30:00+01:00",
            "scheduled_for": "2026-11-24T08:00:00+01:00",
        },
    )
    assert response.status_code == 201


def test_an_as_needed_course_still_accepts_a_dose_with_no_slot(api, course):
    medication = course(schedule={"type": "prn", "max_per_day": 2})
    medication.save()
    response = post(
        api,
        "/api/v1/doses",
        {"medication_id": medication.pk, "status": "taken", "at": "2026-11-24T08:30:00Z"},
    )
    assert response.status_code == 201


def test_an_unscheduled_course_still_accepts_a_dose_with_no_slot(api, course):
    medication = course(schedule={})
    medication.save()
    response = post(
        api,
        "/api/v1/doses",
        {"medication_id": medication.pk, "status": "taken", "at": "2026-11-24T08:30:00Z"},
    )
    assert response.status_code == 201


def test_expected_doses_carry_a_scheduled_slot(api, course, known_since):
    prescription = course()
    prescription.save()
    known_since(prescription)
    _, payload = get(api, "/api/v1/expected-doses?start=2026-11-02&end=2026-11-08")
    assert payload["count"] == 7
    slot = payload["items"][0]
    assert slot["scheduled_for"] == "2026-11-02T08:00:00+01:00"
    assert slot["date"] == "2026-11-02"


def test_adherence_counts_events_on_the_day_they_happened(api, course, known_since):
    medication = course()
    medication.save()
    known_since(medication)
    _, doses = get(api, "/api/v1/expected-doses?start=2026-11-02&end=2026-11-08")
    for index, status in ((0, "taken"), (1, "taken"), (2, "skipped")):
        slot = doses["items"][index]
        post(
            api,
            "/api/v1/doses",
            {
                "medication_id": medication.pk,
                "status": status,
                "at": slot["scheduled_for"],
                "scheduled_for": slot["scheduled_for"],
            },
        )
    _, payload = get(api, "/api/v1/adherence?start=2026-11-02&end=2026-11-08")
    assert payload["expected"] == 7
    assert (payload["taken"], payload["skipped"], payload["unlogged"]) == (2, 1, 4)
    assert payload["coverage"] == 0.43


def test_adherence_with_no_expected_doses_has_null_coverage(api):
    _, payload = get(api, "/api/v1/adherence?start=2026-11-02&end=2026-11-08")
    assert payload["expected"] == 0
    assert payload["coverage"] is None


def test_blood_pressure_is_one_panel_with_components(api, user):
    response = post(
        api,
        "/api/v1/measurements",
        {
            "metric": "bp",
            "at": "2026-11-24T08:00:00+01:00",
            "components": {"systolic": 120, "diastolic": 80},
            "pulse": 65,
        },
    )
    assert response.status_code == 201
    panel = body(response)
    assert panel["metric"] == "blood_pressure"
    assert [component["metric"] for component in panel["components"]] == [
        "systolic_bp",
        "diastolic_bp",
    ]
    assert M.Measurement._default_manager.filter(user=user).count() == 4  # panel, 2, pulse
    component_id = panel["components"][0]["id"]
    assert call(api, "get", f"/api/v1/measurements/{component_id}").status_code == 404
    _, listed = get(api, "/api/v1/measurements?start=2026-11-01&end=2026-11-30")
    assert {item["metric"] for item in listed["items"]} == {"pulse", "blood_pressure"}


def test_a_panel_lists_its_components_systolic_first_whatever_the_insert_order(api, user):
    at = datetime(2026, 11, 24, 8, 0, tzinfo=UTC)
    panel = M.Measurement._default_manager.create(user=user, metric="blood_pressure", at=at)
    for code, value in (("diastolic_bp", 80), ("systolic_bp", 120)):
        M.Measurement._default_manager.create(
            user=user, metric=code, value=value, unit="mmHg", at=at, parent=panel
        )
    assert [part.metric for part in panel.components.all()] == ["diastolic_bp", "systolic_bp"]
    assert [part.metric for part in panel.ordered_components()] == ["systolic_bp", "diastolic_bp"]
    _, payload = get(api, f"/api/v1/measurements/{panel.pk}")
    assert [part["metric"] for part in payload["components"]] == ["systolic_bp", "diastolic_bp"]
    _, listed = get(api, "/api/v1/measurements?start=2026-11-01&end=2026-11-30")
    assert [[part["metric"] for part in item["components"]] for item in listed["items"]] == [
        ["systolic_bp", "diastolic_bp"]
    ]


def test_blood_pressure_needs_both_components(api):
    response = post(
        api,
        "/api/v1/measurements",
        {"metric": "blood_pressure", "components": {"systolic": 120}},
    )
    assert response.status_code == 422


def test_a_unit_mismatch_and_an_unknown_metric_are_422(api):
    response = post(
        api, "/api/v1/measurements", {"metric": "body_weight", "value": 90, "unit": "lb"}
    )
    assert response.status_code == 422
    assert body(response)["error"]["code"] == "unit_mismatch"
    response = post(api, "/api/v1/measurements", {"metric": "sentinel-metric", "value": 1})
    assert response.status_code == 422
    assert "sentinel-metric" not in response.content.decode()


def test_an_unknown_metric_carries_the_member_tell_on_a_create(api):
    goal = {"metric": "sentinel-metric", "direction": "decrease", "target": 90}
    for url, payload in (
        ("/api/v1/measurements", {"metric": "sentinel-metric", "value": 90}),
        ("/api/v1/goals", goal),
    ):
        response = post(api, url, payload)
        assert response.status_code == 422, url
        error = body(response)["error"]
        assert error["details"] == ["metric"], url
        assert error["fields"] == {"metric": "member"}, url
        assert "sentinel-metric" not in response.content.decode(), url


def test_an_unknown_metric_on_a_patch_is_the_same_member_refusal(api):
    measurement = post(api, "/api/v1/measurements", {"metric": "body_weight", "value": 88.1}).json()
    goal = post(
        api, "/api/v1/goals", {"metric": "body_weight", "direction": "decrease", "target": 90}
    ).json()
    for url in (
        f"/api/v1/measurements/{measurement['id']}",
        f"/api/v1/goals/{goal['id']}",
    ):
        response = patch(api, url, {"metric": "sentinel-metric"})
        assert response.status_code == 422, url
        error = body(response)["error"]
        assert error["details"] == ["metric"], url
        assert error["fields"] == {"metric": "member"}, url
        assert "sentinel-metric" not in response.content.decode(), url


def test_a_goal_whose_metric_the_registry_dropped_still_reads_and_edits(api, user):
    goal = M.Goal._default_manager.create(
        user=user, metric="retired_metric", direction="decrease", target=80
    )
    response, payload = get(api, f"/api/v1/goals/{goal.pk}")
    assert response.status_code == 200
    assert payload["metric"] == "retired_metric"
    response, listing = get(api, "/api/v1/goals")
    assert response.status_code == 200
    assert [item["metric"] for item in listing["items"]] == ["retired_metric"]
    assert queries.goal_warnings(user, "retired_metric", "decrease", "active") == []
    response = patch(api, f"/api/v1/goals/{goal.pk}", {"target": 82})
    assert response.status_code == 422
    assert body(response)["error"]["details"] == ["non_field_errors"]
    response = patch(api, f"/api/v1/goals/{goal.pk}", {"metric": "weight", "target": 82})
    assert response.status_code == 200
    assert body(response)["metric"] == "body_weight"


def test_an_outlier_is_stored_with_a_warning(api):
    response = post(api, "/api/v1/measurements", {"metric": "body_weight", "value": 12})
    assert response.status_code == 201
    assert body(response)["warnings"]
    response = post(api, "/api/v1/measurements", {"metric": "body_weight", "value": 900})
    assert response.status_code == 422


def test_client_conditions_land_unconfirmed_and_verification_is_rejected(api):
    created = post(api, "/api/v1/conditions", {"name": "sentinel-condition"}).json()
    assert created["verification_status"] == "unconfirmed"
    assert created["source"] == "client"
    response = post(api, "/api/v1/conditions", {"name": "x", "verification_status": "confirmed"})
    assert response.status_code == 422


def test_an_appointment_keeps_the_status_its_body_names(api):
    created = post(api, "/api/v1/appointments", {"at": "2026-12-01T10:00:00+01:00"}).json()
    assert created["status"] == "planned"

    attended = post(
        api, "/api/v1/appointments", {"at": "2019-04-02T09:00:00+02:00", "status": "attended"}
    )
    assert attended.status_code == 201, body(attended)
    assert body(attended)["status"] == "attended"

    moved = patch(api, f"/api/v1/appointments/{created['id']}", {"status": "missed"})
    assert moved.status_code == 200, body(moved)
    assert body(moved)["status"] == "missed"

    refused = post(api, "/api/v1/appointments", {"at": "2026-12-02T10:00:00Z", "status": "nope"})
    assert refused.status_code == 422
    refusal = body(refused)["error"]
    assert refusal["details"] == ["status"]
    assert refusal["allowed"] == list(R.APPOINTMENT_STATUS)


def test_a_correcting_appointment_keeps_the_status_its_body_names(api):
    attended = post(
        api, "/api/v1/appointments", {"at": "2019-04-02T09:00:00+02:00", "status": "attended"}
    ).json()

    fixed = post(
        api,
        "/api/v1/appointments",
        {"at": "2019-04-03T09:00:00+02:00", "corrects_id": attended["id"], "status": "missed"},
    )

    assert fixed.status_code == 201, body(fixed)
    assert body(fixed)["status"] == "missed"

    inherited = post(
        api,
        "/api/v1/appointments",
        {"at": "2019-04-04T09:00:00+02:00", "corrects_id": body(fixed)["id"]},
    )

    assert inherited.status_code == 201, body(inherited)
    assert body(inherited)["status"] == "missed"


def test_an_appointment_takes_a_day_when_the_time_is_unknown(api, user):
    response = post(api, "/api/v1/appointments", {"on": "2026-12-01"})

    assert response.status_code == 201, body(response)
    created = body(response)
    assert created["on"] == "2026-12-01"
    local = datetime.fromisoformat(created["at"]).astimezone(S.account_timezone(user))
    assert (local.date(), local.hour, local.minute) == (date(2026, 12, 1), 0, 0)


def test_a_second_appointment_on_one_day_is_a_warning_not_a_refusal(api):
    first = post(api, "/api/v1/appointments", {"on": "2026-12-01"}).json()
    assert first["warnings"] == []

    second = post(api, "/api/v1/appointments", {"at": "2026-12-01T14:00:00Z"})

    assert second.status_code == 201, body(second)
    assert f"#{first['id']}" in body(second)["warnings"][0]
    assert M.Appointment._default_manager.count() == 2


def test_two_day_only_appointments_name_the_lower_id(api):
    first = post(api, "/api/v1/appointments", {"on": "2026-12-01"}).json()

    second = post(api, "/api/v1/appointments", {"on": "2026-12-01"})

    assert body(second)["warnings"] == [
        f"Another appointment is already on that day: #{first['id']}."
    ]

    third = post(api, "/api/v1/appointments", {"on": "2026-12-01"})

    assert body(third)["warnings"] == [
        f"Another appointment is already on that day: #{first['id']}."
    ]


def test_a_cancelled_appointment_is_not_an_occupant_of_its_day(api):
    first = post(api, "/api/v1/appointments", {"on": "2026-12-01"}).json()
    assert first["warnings"] == []
    M.Appointment._default_manager.filter(pk=first["id"]).update(status="cancelled")

    second = post(api, "/api/v1/appointments", {"at": "2026-12-01T14:00:00Z"})

    assert second.status_code == 201, body(second)
    assert body(second)["warnings"] == []


def test_an_edit_onto_an_occupied_day_is_warned_about_too(api):
    first = post(api, "/api/v1/appointments", {"on": "2026-12-01"}).json()
    second = post(api, "/api/v1/appointments", {"on": "2026-12-05"}).json()
    assert second["warnings"] == []

    moved = patch(api, f"/api/v1/appointments/{second['id']}", {"on": "2026-12-01"})

    assert moved.status_code == 200, body(moved)
    assert f"#{first['id']}" in body(moved)["warnings"][0]


def test_a_correcting_appointment_is_not_warned_about_the_one_it_replaces(api):
    first = post(api, "/api/v1/appointments", {"on": "2026-12-01"}).json()

    second = post(
        api, "/api/v1/appointments", {"at": "2026-12-01T14:00:00Z", "corrects_id": first["id"]}
    )

    assert second.status_code == 201, body(second)
    assert body(second)["warnings"] == []


def test_an_appointment_names_a_time_or_a_day_and_never_both(api):
    both = post(api, "/api/v1/appointments", {"at": "2026-12-01T10:00:00Z", "on": "2026-12-01"})
    assert both.status_code == 422
    assert body(both)["error"]["details"] == ["at"]

    neither = post(api, "/api/v1/appointments", {"reason": "checkup"})
    assert neither.status_code == 422
    assert body(neither)["error"]["details"] == ["at"]


def test_a_day_and_a_time_replace_each_other_on_edit(api, user):
    created = post(api, "/api/v1/appointments", {"on": "2026-12-01"}).json()

    timed = patch(api, f"/api/v1/appointments/{created['id']}", {"at": "2026-12-02T09:30:00Z"})
    assert timed.status_code == 200, body(timed)
    assert body(timed)["on"] is None
    assert body(timed)["at"].startswith("2026-12-02T09:30:00")

    daily = patch(api, f"/api/v1/appointments/{created['id']}", {"on": "2026-12-03"})
    assert daily.status_code == 200, body(daily)
    assert body(daily)["on"] == "2026-12-03"
    local = datetime.fromisoformat(body(daily)["at"]).astimezone(S.account_timezone(user))
    assert (local.date(), local.hour, local.minute) == (date(2026, 12, 3), 0, 0)


def test_a_patch_naming_a_time_and_a_day_is_refused(api):
    created = post(api, "/api/v1/appointments", {"at": "2026-12-01T10:00:00Z"}).json()

    response = patch(
        api,
        f"/api/v1/appointments/{created['id']}",
        {"at": "2026-12-02T10:00:00Z", "on": "2026-12-02"},
    )

    assert response.status_code == 422
    assert body(response)["error"]["details"] == ["at"]
    fresh = api.get(f"/api/v1/appointments/{created['id']}").json()
    assert (fresh["at"], fresh["on"]) == (created["at"], None)


def test_an_appointment_body_carries_no_flag_of_its_own(api):
    response = post(api, "/api/v1/appointments", {"on": "2026-12-01", "time_known": True})

    assert response.status_code == 422
    error = body(response)["error"]
    assert error["details"] == ["time_known"]
    assert error["unknown"] == ["time_known"]
    assert error["required"] is None


def test_a_correction_supersedes_the_claim(api):
    old = post(
        api,
        "/api/v1/memory",
        {
            "kind": "fact",
            "subject": "Sleep",
            "statement": "I need eight hours.",
            "observed_at": "2026-11-01T08:00:00Z",
        },
    ).json()
    assert old["kind"] == "fact"
    correction = post(
        api,
        "/api/v1/memory",
        {
            "kind": "correction",
            "subject": "sleep",
            "statement": "Seven hours is enough.",
            "observed_at": "2026-11-10T08:00:00Z",
            "corrects_id": old["id"],
        },
    )
    assert correction.status_code == 201
    corrected = correction.json()
    assert corrected["corrects_id"] == old["id"]
    superseded = call(api, "get", f"/api/v1/memory/{old['id']}").json()
    assert superseded["status"] == "superseded"
    assert superseded["valid_until"].startswith("2026-11-10T08:00:00")


def test_a_locked_entry_rejects_client_writes(api, user):
    locked = M.MemoryEntry._default_manager.create(
        user=user,
        kind="fact",
        subject="sleep",
        statement="Locked claim.",
        observed_at=timezone.now(),
        locked=True,
    )
    response = patch(api, f"/api/v1/memory/{locked.pk}", {"statement": "changed"})
    assert response.status_code == 422
    assert body(response)["error"]["code"] == "locked"
    assert call(api, "delete", f"/api/v1/memory/{locked.pk}").status_code == 422


def test_deleting_a_corrected_claim_is_409(api):
    old = post(
        api,
        "/api/v1/memory",
        {"kind": "fact", "subject": "a", "statement": "one", "observed_at": "2026-11-01T08:00:00Z"},
    ).json()
    post(
        api,
        "/api/v1/memory",
        {
            "kind": "correction",
            "subject": "a",
            "statement": "two",
            "observed_at": "2026-11-02T08:00:00Z",
            "corrects_id": old["id"],
        },
    )
    response = call(api, "delete", f"/api/v1/memory/{old['id']}")
    assert response.status_code == 409
    assert body(response)["error"]["code"] == "has_corrections"


def test_memory_patch_only_touches_the_five_allowed_fields(api):
    created = post(
        api,
        "/api/v1/memory",
        {
            "kind": "fact",
            "subject": "a",
            "statement": "one",
            "observed_at": "2026-11-01T08:00:00Z",
        },
    ).json()
    response = patch(api, f"/api/v1/memory/{created['id']}", {"kind": "preference"})
    assert response.status_code == 422


def test_a_follow_up_needs_a_due_date(api):
    response = post(
        api,
        "/api/v1/memory",
        {
            "kind": "follow_up",
            "subject": "a",
            "statement": "ask again",
            "observed_at": "2026-11-01T08:00:00Z",
        },
    )
    assert response.status_code == 422
    assert body(response)["error"]["details"] == ["due_at"]


def test_summary_excludes_the_name_and_birth_date(api, user):
    M.Person._default_manager.create(
        user=user, name="sentinel-name", birth_date=date(1985, 4, 3), sex_at_birth="male"
    )
    _, payload = get(api, "/api/v1/summary")
    text = json.dumps(payload)
    assert "sentinel-name" not in text
    assert "1985-04-03" not in text
    assert payload["summary"]["person"]["sex_at_birth"] == "male"
    assert payload["summary"]["person"]["age_years"] is not None
    assert set(payload["summary"]["constraints"]) == {"allergies", "injuries", "conditions"}
    assert payload["summary"]["constraints"]["allergies"]["state"] == "unknown"
    assert "allergies" in payload["summary"]["missing"]


def test_summary_counts_client_rows_without_verification(api):
    post(api, "/api/v1/injuries", {"area": "knee", "side": "left"})
    _, payload = get(api, "/api/v1/summary")
    block = payload["summary"]["constraints"]["injuries"]
    assert block["state"] == "present"
    assert block["items"][0]["verification_status"] == "unconfirmed"
    assert "injuries" not in payload["summary"]["missing"]


def test_health_reports_versions_and_counts(api):
    _, payload = get(api, "/api/v1/health")
    assert payload["status"] == "ok"
    assert payload["version"]
    assert payload["contract_version"] == A.CONTRACT_VERSION
    assert payload["registry_version"] == R.REGISTRY_VERSION
    assert payload["today"] == timezone.localdate().isoformat()
    assert payload["counts"]["measurements"] == 0


def test_health_counts_doses_under_the_new_name(api, course):
    medication = course()
    medication.save()
    post(
        api,
        "/api/v1/doses",
        {
            "medication_id": medication.pk,
            "status": "taken",
            "at": "2026-11-24T08:00:00Z",
            "scheduled_for": "2026-11-24T08:00:00Z",
        },
    )
    _, payload = get(api, "/api/v1/health")
    assert payload["counts"]["doses"] == 1
    assert "dose_events" not in payload["counts"]


def test_the_environment_singleton_carries_its_state(api):
    _, payload = get(api, "/api/v1/environment")
    assert payload["environment"]["state"] == "unknown"
    updated = patch(api, "/api/v1/environment", {"gym_access": "full", "equipment": ["barbell"]})
    assert updated.status_code == 200
    assert updated.json()["environment"]["gym_access"] == "full"
    assert updated.json()["environment"]["state"] == "present"
    response = patch(api, "/api/v1/environment", {"equipment": ["sentinel-gear"]})
    assert response.status_code == 422


def test_the_docs_and_the_spec_are_public():
    anonymous = Client()
    spec = anonymous.get("/api/v1/openapi.json")
    assert spec.status_code == 200
    assert spec.json()["openapi"].startswith("3.")
    docs = anonymous.get("/api/v1/docs")
    assert docs.status_code == 200
    assert "swagger" in docs.content.decode().lower()


def test_the_public_documents_are_cacheable_and_everything_else_is_not():
    anonymous = Client()
    for url in ("/api/v1/docs", "/api/v1/openapi.json"):
        response = anonymous.get(url)
        assert response.status_code == 200, url
        assert response["Cache-Control"] == "public, max-age=300", url
        # The session cookie decides what a session-aware response says, so a shared cache
        # has to key on it as well as on the token.
        assert response["Vary"] == "Cookie, Authorization", url
    private = anonymous.get("/api/v1/goals")
    assert private.status_code == 401
    assert private["Cache-Control"] == "no-store"


def test_a_public_document_that_sets_a_cookie_is_never_shared():
    """A cached Set-Cookie would clear another visitor's session when it was replayed."""

    def respond(request):
        response = HttpResponse("{}", content_type="application/json")
        response.set_cookie("sessionid", "", max_age=0)
        return response

    request = RequestFactory().get("/api/v1/openapi.json")
    response = ApiGuardMiddleware(respond)(request)
    assert response["Cache-Control"] == "no-store"
    assert response["Vary"] == "Cookie, Authorization"


def test_the_removed_routes_answer_404():
    anonymous = Client()
    for url in ("/api/v1/periods", "/api/v1/dose-events"):
        response = anonymous.get(url)
        assert response.status_code == 404, url
        assert body(response)["error"]["code"] == "not_found", url
        assert body(response)["contract_version"] == A.CONTRACT_VERSION, url


def test_api_has_no_bare_default_manager_calls():
    """Every API module goes through `_default_manager`, so a swapped manager cannot slip by."""
    modules = sorted(Path(A.__file__).parent.rglob("*.py"))
    assert len(modules) > 10
    offenders = [
        module.name for module in modules if ".objects." in module.read_text(encoding="utf-8")
    ]
    assert offenders == []


def test_the_registry_version_is_the_envelope_value(api):
    _, payload = get(api, "/api/v1/goals")
    assert payload["registry_version"] == R.REGISTRY_VERSION
    assert isinstance(payload["registry_version"], int)


def test_a_measurement_at_defaults_to_now(api):
    response = post(api, "/api/v1/measurements", {"metric": "pulse", "value": 60})
    assert response.status_code == 201
    created_at = datetime.fromisoformat(response.json()["at"].replace("Z", "+00:00"))
    assert abs((timezone.now() - created_at).total_seconds()) < 60


CREATES = {
    "/api/v1/goals": {"metric": "body_weight", "direction": "decrease", "target": 90},
    "/api/v1/programs": {"name": "sentinel-programme"},
    "/api/v1/events": {"kind": "travel", "start": "2026-11-02"},
    "/api/v1/conditions": {"name": "sentinel-condition"},
    "/api/v1/injuries": {"area": "knee", "side": "left"},
    "/api/v1/doses": {"at": "2026-11-24T08:00:00Z"},
    "/api/v1/measurements": {"metric": "pulse", "value": 60},
    "/api/v1/symptoms": {"name": "sentinel-symptom", "onset_at": "2026-11-24T09:00:00Z"},
    "/api/v1/checkins": {"at": "2026-11-24T09:00:00Z", "energy": 3},
    "/api/v1/notes": {"body": "sentinel-note"},
    "/api/v1/appointments": {"at": "2026-12-01T10:00:00Z"},
    "/api/v1/memory": {
        "kind": "fact",
        "subject": "sentinel",
        "statement": "sentinel-claim",
        "observed_at": "2026-11-24T09:00:00Z",
    },
}


@pytest.mark.parametrize("collection", sorted(CREATES))
def test_each_write_route_round_trips(collection, api, user):
    payload = dict(CREATES[collection])
    if collection == "/api/v1/doses":
        payload["medication_id"] = M.Medication._default_manager.create(
            user=user,
            substance="sentinel-medication",
            schedule={"type": "daily"},
            started=date(2026, 11, 2),
        ).pk
        payload["scheduled_for"] = payload["at"]
    created = post(api, collection, payload)
    assert created.status_code == 201, created.content
    pk = created.json()["id"]
    assert api.get(f"{collection}/{pk}").status_code == 200
    assert patch(api, f"{collection}/{pk}", {}).status_code == 200
    assert api.delete(f"{collection}/{pk}").status_code == 204


def test_valid_decimals_survive_input(api, course):
    goal = post(
        api, "/api/v1/goals", {"metric": "body_weight", "direction": "decrease", "target": 88.1}
    )
    assert goal.status_code == 201, goal.content
    assert goal.json()["target"] == 88.1
    medication = course()
    medication.save()
    dose = post(
        api,
        "/api/v1/doses",
        {
            "medication_id": medication.pk,
            "at": "2026-11-24T08:00:00Z",
            "scheduled_for": "2026-11-24T08:00:00Z",
            "dose": 0.1,
        },
    )
    assert dose.status_code == 201, dose.content
    assert dose.json()["dose"] == 0.1
    measurement = post(api, "/api/v1/measurements", {"metric": "body_weight", "value": 88.1})
    assert measurement.status_code == 201, measurement.content
    patched = patch(api, f"/api/v1/goals/{goal.json()['id']}", {"target": 88.2})
    assert patched.status_code == 200, patched.content
    assert patched.json()["target"] == 88.2


def test_a_disabled_account_loses_api_access(api, user):
    user.is_active = False
    user.save(update_fields=["is_active"])
    response = api.get("/api/v1/notes")
    assert response.status_code == 401
    assert body(response)["error"]["code"] == "invalid_credentials"


def test_a_choice_error_never_echoes_the_value(api):
    sentinel = "sentinel-choice-value"
    response = post(api, "/api/v1/conditions", {"name": "x", "status": sentinel})
    assert response.status_code == 422
    assert sentinel not in response.content.decode()
    error = body(response)["error"]
    assert error["details"] == ["status"]
    assert error["message"] == "Unknown value."


def test_item_reads_and_writes_carry_the_envelope(api):
    created = post(api, "/api/v1/notes", {"body": "enveloped"})
    for payload in (created.json(),):
        assert payload["contract_version"] == A.CONTRACT_VERSION
        assert payload["registry_version"] == R.REGISTRY_VERSION
        assert payload["generated_at"]
    note_id = created.json()["id"]
    _, fetched = get(api, f"/api/v1/notes/{note_id}")
    assert (fetched["contract_version"], fetched["registry_version"]) == (
        A.CONTRACT_VERSION,
        R.REGISTRY_VERSION,
    )
    patched = patch(api, f"/api/v1/notes/{note_id}", {"body": "still enveloped"}).json()
    assert patched["contract_version"] == A.CONTRACT_VERSION
    _, health = get(api, "/api/v1/health")
    assert health["generated_at"]
    _, listed = get(api, "/api/v1/notes")
    assert "contract_version" not in listed["items"][0]


def test_a_blood_pressure_panel_can_be_annotated(api):
    panel = post(
        api,
        "/api/v1/measurements",
        {
            "metric": "blood_pressure",
            "at": "2026-11-24T08:00:00+01:00",
            "components": {"systolic": 120, "diastolic": 80},
            "context": {"posture": "sitting", "side": "left"},
        },
    ).json()
    assert panel["posture"] == "sitting"
    assert panel["components"][0]["posture"] == "sitting"
    assert panel["components"][0]["side"] == "left"
    updated = patch(api, f"/api/v1/measurements/{panel['id']}", {"note": "retaken"})
    assert updated.status_code == 200, updated.content
    assert updated.json()["note"] == "retaken"
    assert patch(api, f"/api/v1/measurements/{panel['id']}", {"value": 120}).status_code == 422
    # The panel bypasses clean(), so the allowed fields are validated explicitly.
    url = f"/api/v1/measurements/{panel['id']}"
    assert patch(api, url, {"at": None}).status_code == 422
    assert patch(api, url, {"note": None}).status_code == 422
    too_long = patch(api, url, {"note": "x" * 201})
    assert too_long.status_code == 422
    assert body(too_long)["error"]["details"] == ["note"]
    assert patch(api, url, {"note": "x" * 200}).status_code == 200


def test_a_correction_can_be_pinned(api):
    old = post(
        api,
        "/api/v1/memory",
        {"kind": "fact", "subject": "a", "statement": "one", "observed_at": "2026-11-01T08:00:00Z"},
    ).json()
    correction = post(
        api,
        "/api/v1/memory",
        {
            "kind": "correction",
            "subject": "a",
            "statement": "two",
            "observed_at": "2026-11-02T08:00:00Z",
            "corrects_id": old["id"],
        },
    ).json()
    response = patch(api, f"/api/v1/memory/{correction['id']}", {"pinned": True})
    assert response.status_code == 200, response.content
    assert response.json()["pinned"] is True


def test_dates_follow_the_account_timezone(api, user, monkeypatch):
    M.Person._default_manager.update_or_create(
        user=user, defaults={"timezone": "Pacific/Kiritimati"}
    )
    instant = datetime(2026, 11, 24, 12, 30, tzinfo=UTC)
    monkeypatch.setattr(timezone, "now", lambda: instant)
    _, payload = get(api, "/api/v1/health")
    # 12:30 UTC is already the next day in UTC+14 and still the same day in Stockholm.
    assert payload["today"] == "2026-11-25"


def test_an_explicit_null_for_a_non_nullable_field_is_422(api):
    note = post(api, "/api/v1/notes", {"body": "x", "tags": ["a"]}).json()
    response = patch(api, f"/api/v1/notes/{note['id']}", {"tags": None})
    assert response.status_code == 422
    assert body(response)["error"]["details"] == ["tags"]
    response = patch(api, f"/api/v1/notes/{note['id']}", {"at": None})
    assert response.status_code == 422


def test_a_patch_builds_its_answer_before_it_releases_the_row(api, user, patch_render):
    """A components list read after the commit can describe a newer version of the row.

    The write is protected by the transaction, so the payload has to be built in there too -
    otherwise a conversion landing in the gap returns a panel that owns no numbers.
    """
    created_panel = body(
        post(
            api,
            "/api/v1/measurements",
            {"metric": "blood_pressure", "components": {"systolic": 128, "diastolic": 82}},
        )
    )
    # A test already runs inside a transaction, so the view's own block shows up as one more
    # savepoint rather than as in_atomic_block turning true.
    depth = len(connection.savepoint_ids)
    seen = []
    render = A.render

    def watched(schema, obj, warnings=(), with_envelope=True):
        seen.append(len(connection.savepoint_ids))
        return render(schema, obj, warnings, with_envelope)

    patch_render(watched)
    response = patch(api, f"/api/v1/measurements/{created_panel['id']}", {"note": "from a client"})
    assert response.status_code == 200
    assert seen == [depth + 1]


def test_a_1830_day_span_is_the_most_one_request_may_ask_for(api):
    start = date(2022, 1, 1)
    accepted = api.get(f"/api/v1/measurements?start={start}&end={start + timedelta(days=1829)}")
    assert accepted.status_code == 200
    assert accepted.json()["count"] == 0

    refused = api.get(f"/api/v1/measurements?start={start}&end={start + timedelta(days=1830)}")
    assert refused.status_code == 422
    error = body(refused)["error"]
    assert error["details"] == ["end"]
    assert "1830 days" in error["message"]


def test_every_422_detail_is_a_parameter_name_and_nothing_else(api):
    cases = [
        ("/api/v1/notes", {"body": "ok", "extra_field": "sentinel-extra"}),
        ("/api/v1/notes", {}),
        ("/api/v1/measurements", {"metric": "body_weight", "value": "sentinel-number"}),
        ("/api/v1/measurements", {"metric": "sentinel-metric", "value": 90}),
        ("/api/v1/conditions", {"name": "x", "status": "sentinel-status"}),
        ("/api/v1/goals", {"metric": "body_weight", "direction": "sentinel-direction"}),
        ("/api/v1/events", {"kind": "travel", "start": "sentinel-date"}),
        ("/api/v1/memory", {"kind": "fact", "subject": "a", "statement": "b"}),
        ("/api/v1/doses", {"at": "sentinel-date"}),
        ("/api/v1/programs", {}),
    ]
    for url, payload in cases:
        response = post(api, url, payload)
        assert response.status_code == 422, (url, response.content)
        details = body(response)["error"]["details"]
        assert details, url
        for detail in details:
            assert isinstance(detail, str), (url, detail)


def test_a_forced_error_inside_a_route_leaks_no_traceback(api, patch_render):
    post(api, "/api/v1/goals", {"metric": "body_weight", "direction": "decrease", "target": 90})

    def explode(schema, obj, warnings=(), with_envelope=True):
        raise RuntimeError("sentinel-traceback")

    patch_render(explode)
    response = api.get("/api/v1/goals")

    assert response.status_code == 500
    assert body(response)["error"]["code"] == "internal_error"
    assert b"Traceback" not in response.content
    assert "sentinel-traceback" not in response.content.decode()
    assert response["Content-Type"].startswith("application/json")


def test_a_blood_pressure_panel_is_validated_before_it_is_stored(api):
    response = post(
        api,
        "/api/v1/measurements",
        {
            "metric": "blood_pressure",
            "components": {"systolic": 120, "diastolic": 80},
            "note": "x" * 201,
        },
    )

    assert response.status_code == 422
    assert body(response)["error"]["details"] == ["note"]
    assert not M.Measurement._default_manager.filter(metric="blood_pressure").exists()


def test_a_write_without_a_timezone_is_refused(api):
    response = post(
        api,
        "/api/v1/measurements",
        {"metric": "body_weight", "value": 80, "at": "2026-11-24T08:00:00"},
    )

    assert response.status_code == 422
    assert body(response)["error"]["details"] == ["at"]


def test_a_context_the_metric_does_not_take_is_refused_on_edit_too(api):
    created = post(api, "/api/v1/measurements", {"metric": "pulse", "value": 60}).json()
    response = patch(api, f"/api/v1/measurements/{created['id']}", {"posture": "sitting"})

    assert response.status_code == 422
    assert body(response)["error"]["details"] == ["context.posture"]


def test_a_typo_in_the_metric_is_correctable_by_an_edit(api):
    created = post(api, "/api/v1/measurements", {"metric": "body_weight", "value": 88.1}).json()
    response = patch(api, f"/api/v1/measurements/{created['id']}", {"metric": "waist_cm"})

    assert response.status_code == 200, response.content
    # An alias stores the canonical code, and the unit follows the metric it now names.
    assert response.json()["metric"] == "waist_cm"
    assert response.json()["unit"] == "cm"
    row = M.Measurement._default_manager.get(pk=created["id"])
    assert (row.metric, row.unit) == ("waist_cm", "cm")


def test_an_edit_cannot_turn_a_reading_into_a_panel_or_a_goal(api):
    created = post(api, "/api/v1/measurements", {"metric": "body_weight", "value": 88.1}).json()
    panel = patch(api, f"/api/v1/measurements/{created['id']}", {"metric": "blood_pressure"})
    goal = patch(api, f"/api/v1/measurements/{created['id']}", {"metric": "workout_sessions"})

    assert panel.status_code == 422
    assert body(panel)["error"]["details"] == ["metric"]
    assert goal.status_code == 422
    assert body(goal)["error"]["details"] == ["metric"]
    assert M.Measurement._default_manager.get(pk=created["id"]).metric == "body_weight"


def test_a_new_metric_cannot_keep_a_value_it_would_refuse(api):
    created = post(api, "/api/v1/measurements", {"metric": "body_weight", "value": 200}).json()

    response = patch(api, f"/api/v1/measurements/{created['id']}", {"metric": "body_fat_pct"})

    assert response.status_code == 422
    assert body(response)["error"]["details"] == ["value"]
    assert M.Measurement._default_manager.get(pk=created["id"]).metric == "body_weight"


def test_a_null_value_does_not_slip_past_the_range_check(api):
    created = post(api, "/api/v1/measurements", {"metric": "body_weight", "value": 200}).json()

    cleared = patch(api, f"/api/v1/measurements/{created['id']}", {"value": None})
    relabelled = patch(
        api, f"/api/v1/measurements/{created['id']}", {"metric": "body_fat_pct", "value": None}
    )

    assert cleared.status_code == 422
    assert body(cleared)["error"]["details"] == ["value"]
    assert relabelled.status_code == 422
    assert body(relabelled)["error"]["details"] == ["value"]
    row = M.Measurement._default_manager.get(pk=created["id"])
    assert (row.metric, row.value) == ("body_weight", 200)


def test_a_new_metric_does_not_keep_a_context_it_never_takes(api):
    created = post(
        api,
        "/api/v1/measurements",
        {"metric": "body_weight", "value": 88, "context": {"fasted": True}},
    ).json()
    assert created["fasted"] is True

    response = patch(api, f"/api/v1/measurements/{created['id']}", {"metric": "pulse"})

    assert response.status_code == 200, response.content
    assert response.json()["fasted"] is None
    assert M.Measurement._default_manager.get(pk=created["id"]).fasted is None


def test_a_new_metric_does_not_keep_a_posture_or_a_side_either(api):
    created = post(
        api,
        "/api/v1/measurements",
        {
            "metric": "systolic_bp",
            "value": 120,
            "context": {"posture": "sitting", "side": "left"},
        },
    ).json()
    assert (created["posture"], created["side"]) == ("sitting", "left")

    response = patch(api, f"/api/v1/measurements/{created['id']}", {"metric": "pulse"})

    assert response.status_code == 200, response.content
    assert (response.json()["posture"], response.json()["side"]) == ("", "")


def test_a_context_sent_with_a_new_metric_is_still_refused(api):
    created = post(
        api,
        "/api/v1/measurements",
        {"metric": "body_weight", "value": 88, "context": {"fasted": True}},
    ).json()

    response = patch(
        api, f"/api/v1/measurements/{created['id']}", {"metric": "pulse", "fasted": True}
    )

    assert response.status_code == 422
    assert body(response)["error"]["details"] == ["context.fasted"]
    assert M.Measurement._default_manager.get(pk=created["id"]).metric == "body_weight"


def test_a_posture_the_panel_does_not_take_names_the_ones_it_does(api):
    response = post(
        api,
        "/api/v1/measurements",
        {
            "metric": "blood_pressure",
            "components": {"systolic": 120, "diastolic": 80},
            "context": {"posture": "reclining"},
        },
    )

    assert response.status_code == 422
    assert "reclining" not in response.content.decode()
    error = body(response)["error"]
    assert error["message"] == "Unknown value."
    assert error["details"] == ["context.posture"]
    assert error["allowed"] == list(R.POSTURE)


def test_a_method_the_route_does_not_declare_answers_405_with_allow(api):
    response = api.delete("/api/v1/goals")

    assert response.status_code == 405
    assert body(response)["error"]["code"] == "method_not_allowed"
    assert {"GET", "POST"} <= {part.strip() for part in response["Allow"].split(",")}


def test_a_redirect_inside_the_api_is_answered_in_the_envelope():
    def respond(request):
        return HttpResponseRedirect("/api/v1/goals")

    request = RequestFactory().get("/api/v1/goals")
    response = ApiGuardMiddleware(respond)(request)

    assert response.status_code == 404
    assert json.loads(response.content)["error"]["code"] == "not_found"


def test_a_long_text_field_keeps_the_whitespace_it_was_sent_with(user, api):
    text = "    indented line\nsecond"
    response = post(api, "/api/v1/notes", {"body": text})

    assert response.status_code == 201
    assert body(response)["body"] == text


def test_a_unit_that_is_not_a_string_answers_422_not_500(user, api):
    created = post(api, "/api/v1/medications", {"substance": "Ramipril", "unit": "mg"})
    assert created.status_code == 201, body(created)
    for unit in (5, ["mg"], {"a": 1}, True):
        response = post(api, "/api/v1/medications", {"substance": "Ramipril", "unit": unit})
        assert response.status_code == 422, (unit, response.status_code)
        assert body(response)["error"]["details"] == ["unit"], unit
        patched = patch(api, f"/api/v1/medications/{body(created)['id']}", {"unit": unit})
        assert patched.status_code == 422, (unit, patched.status_code)
        assert body(patched)["error"]["details"] == ["unit"], unit


def test_a_correction_is_normalised_like_a_create(user, api):
    original = post(api, "/api/v1/allergies", {"substance": "Pollen"})
    assert original.status_code == 201, body(original)

    response = post(
        api, "/api/v1/allergies", {"substance": "   ", "corrects_id": body(original)["id"]}
    )

    assert response.status_code == 422
    assert body(response)["error"]["details"] == ["substance"]
    assert M.Allergy._default_manager.get(pk=body(original)["id"]).valid_until is None


def test_a_memory_correction_is_normalised_like_a_create(user, api):
    original = post(
        api,
        "/api/v1/memory",
        {
            "kind": "fact",
            "subject": "diet",
            "statement": "No nuts",
            "observed_at": "2026-11-02T08:00:00Z",
        },
    )
    assert original.status_code == 201, body(original)

    response = post(
        api,
        "/api/v1/memory",
        {
            "kind": "fact",
            "subject": "diet",
            "statement": "   ",
            "observed_at": "2026-11-03T08:00:00Z",
            "corrects_id": body(original)["id"],
        },
    )

    assert response.status_code == 422
    assert body(response)["error"]["details"] == ["statement"]


def test_a_memory_correction_carries_no_due_date_of_its_own(user, api):
    original = post(
        api,
        "/api/v1/memory",
        {
            "kind": "fact",
            "subject": "diet",
            "statement": "No nuts",
            "observed_at": "2026-11-02T08:00:00Z",
        },
    )
    assert original.status_code == 201, body(original)

    dated = post(
        api,
        "/api/v1/memory",
        {
            "kind": "follow_up",
            "subject": "diet",
            "statement": "No nuts at all",
            "observed_at": "2026-11-03T08:00:00Z",
            "due_at": "2026-12-01T09:00:00Z",
            "corrects_id": body(original)["id"],
        },
    )
    assert dated.status_code == 422
    assert body(dated)["error"]["details"] == ["due_at"]

    plain = post(
        api,
        "/api/v1/memory",
        {
            "kind": "follow_up",
            "subject": "diet",
            "statement": "No nuts at all",
            "observed_at": "2026-11-03T08:00:00Z",
            "corrects_id": body(original)["id"],
        },
    )
    assert plain.status_code == 201, body(plain)
    row = M.MemoryEntry._default_manager.get(pk=body(plain)["id"])
    assert (row.kind, row.due_at) == ("correction", None)


SAVED_SCHEDULES = [
    {"type": "daily"},
    {"type": "daily", "times": ["20:00", "08:00"]},
    {"type": "interval", "every_days": 14, "with_food": "with"},
    {"type": "weekly", "days_of_week": [1, 4], "times": ["08:00"]},
    {"type": "cycle", "on_days": 5, "off_days": 2},
    {"type": "prn", "max_per_day": 2},
]


@pytest.mark.parametrize("schedule", SAVED_SCHEDULES)
def test_a_schedule_is_stored_as_the_registry_stores_it(schedule, api):
    response = post(api, "/api/v1/medications", {"substance": "Ramipril", "schedule": schedule})

    assert response.status_code == 201, body(response)
    assert body(response)["schedule"] == R.validate_schedule(schedule)


def test_a_weekly_schedule_is_normalised_through_the_api(api):
    response = post(
        api,
        "/api/v1/medications",
        {
            "substance": "Ramipril",
            "schedule": {"type": "weekly", "days_of_week": [3, 1, 3], "times": ["20:00", "08:00"]},
        },
    )

    assert body(response)["schedule"] == {
        "type": "weekly",
        "days_of_week": [1, 3],
        "times": ["08:00", "20:00"],
    }


def test_a_course_without_a_schedule_still_writes(api):
    created = post(api, "/api/v1/medications", {"substance": "Ramipril", "schedule": {}})
    assert created.status_code == 201
    assert body(created)["schedule"] == {}

    cleared = patch(api, f"/api/v1/medications/{body(created)['id']}", {"schedule": {}})
    assert cleared.status_code == 200
    assert body(cleared)["schedule"] == {}


REFUSED_SCHEDULES = [
    {"type": "hourly"},
    {"type": "interval"},
    {"type": "weekly", "days_of_week": []},
    {"type": "weekly", "days_of_week": [8]},
    {"type": "cycle", "on_days": 5},
    {"type": "prn"},
    {"type": "daily", "times": ["25:00"]},
    {"type": "daily", "with_food": "sometimes"},
    {"type": "interval", "every_days": 400},
    {"type": "daily", "times": ["08:00"], "max_per_day": 3},
    {"type": "interval", "every_days": True},
    {"type": "interval", "every_days": "14"},
    {"type": "interval", "every_days": 14.0},
    {"type": "weekly", "days_of_week": [True]},
    {"type": "cycle", "on_days": True, "off_days": 2},
    {"type": "cycle", "on_days": 5, "off_days": 2.0},
    {"type": "prn", "max_per_day": False},
]


@pytest.mark.parametrize("schedule", REFUSED_SCHEDULES)
def test_a_refused_schedule_is_attributed_to_the_schedule_field(schedule, api):
    response = post(api, "/api/v1/medications", {"substance": "Ramipril", "schedule": schedule})

    assert response.status_code == 422, body(response)
    error = body(response)["error"]
    assert error["details"], body(response)
    assert all(name.startswith("schedule") for name in error["details"])
    assert set(error["fields"]) == set(error["details"])


@pytest.mark.parametrize(
    "schedule, fields",
    [
        ({"type": "daily", "every_days": 3}, {"schedule.every_days": "unknown"}),
        ({"type": "interval", "every_days": True}, {"schedule.every_days": "type"}),
        ({"type": "weekly", "days_of_week": [True]}, {"schedule.days_of_week.0": "type"}),
        ({"type": "prn", "max_per_day": "2"}, {"schedule.max_per_day": "type"}),
        (
            {"type": "daily", "times": ["08:00"], "max_per_day": 3},
            {"schedule.max_per_day": "unknown"},
        ),
    ],
)
def test_a_schedule_key_is_refused_for_its_own_reason(schedule, fields, api):
    response = post(api, "/api/v1/medications", {"substance": "Ramipril", "schedule": schedule})

    assert response.status_code == 422, body(response)
    error = body(response)["error"]
    assert error["fields"] == fields, body(response)


def test_a_schedule_key_is_refused_on_edit_too(api):
    created = post(
        api,
        "/api/v1/medications",
        {"substance": "Ramipril", "schedule": {"type": "daily", "times": ["08:00"]}},
    )
    assert created.status_code == 201, body(created)

    response = patch(
        api,
        f"/api/v1/medications/{body(created)['id']}",
        {"schedule": {"type": "daily", "every_days": 3}},
    )

    assert response.status_code == 422, body(response)
    error = body(response)["error"]
    assert error["details"] == ["schedule.every_days"]
    assert error["fields"] == {"schedule.every_days": "unknown"}


@pytest.mark.parametrize("schedule", [[], 0, False, "", "daily"])
def test_a_schedule_that_is_not_an_object_is_not_a_missing_schedule(schedule, api):
    response = post(api, "/api/v1/medications", {"substance": "Ramipril", "schedule": schedule})

    assert response.status_code == 422, body(response)
    assert body(response)["error"]["details"] == ["schedule"]


def test_a_registry_refusal_the_schema_does_not_know_is_still_a_422(api, monkeypatch):
    def refuse(data):
        raise ValidationError("The registry refused this schedule.")

    monkeypatch.setattr(R, "validate_schedule", refuse)

    response = post(
        api, "/api/v1/medications", {"substance": "Ramipril", "schedule": {"type": "daily"}}
    )

    assert response.status_code == 422, body(response)
    error = body(response)["error"]
    assert error["details"] == ["schedule"]
    assert error["fields"] == {"schedule": "invalid"}


def test_a_vaccination_keeps_the_owners_free_text(api):
    note = "all doses taken, refill 2028"
    response = post(api, "/api/v1/vaccinations", {"vaccine": "TBE", "note": note})

    assert response.status_code == 201
    assert body(response)["note"] == note


def test_a_vaccination_takes_an_instant_and_keeps_the_accounts_day(api):
    response = post(api, "/api/v1/vaccinations", {"vaccine": "TBE", "at": "2026-06-30T23:30:00Z"})

    assert response.status_code == 201, body(response)
    assert body(response)["at"] == "2026-07-01"


def test_a_vaccination_refuses_a_number_as_its_day(api):
    response = post(api, "/api/v1/vaccinations", {"vaccine": "TBE", "at": 5})

    assert response.status_code == 422, body(response)
    error = body(response)["error"]
    assert error["details"] == ["at"]
    assert error["fields"] == {"at": "type"}


def test_a_vaccination_refuses_an_instant_without_a_zone(api):
    response = post(api, "/api/v1/vaccinations", {"vaccine": "TBE", "at": "2026-11-20T09:00:00"})

    assert response.status_code == 422, body(response)
    error = body(response)["error"]
    assert error["details"] == ["at"]
    assert error["fields"] == {"at": "timezone"}


def lab_payload(**overrides):
    payload = {
        "panel": "Metabolic",
        "analyte": "Glucose",
        "value": 5.2,
        "unit": "mmol/L",
        "ref_low": 4.0,
        "ref_high": 6.0,
        "collected_at": "2026-11-20T08:00:00Z",
        "lab_name": "Example lab",
    }
    payload.update(overrides)
    return payload


def test_a_lab_row_is_written_edited_and_removed_like_any_other(api, user):
    created = post(api, "/api/v1/labs", lab_payload())

    assert created.status_code == 201, body(created)
    row = body(created)
    assert (row["panel"], row["analyte"]) == ("Metabolic", "Glucose")
    assert (row["lab_name"], row["value"]) == ("Example lab", 5.2)
    assert (row["ref_low"], row["ref_high"]) == (4.0, 6.0)

    edited = patch(api, f"/api/v1/labs/{row['id']}", {"ref_high": 6.5})

    assert edited.status_code == 200, body(edited)
    assert (body(edited)["ref_high"], body(edited)["value"]) == (6.5, 5.2)
    assert body(edited)["collected_at"] == row["collected_at"]

    assert call(api, "delete", f"/api/v1/labs/{row['id']}").status_code == 204
    assert not M.Lab._default_manager.filter(user=user).exists()


def test_a_lab_row_takes_a_word_instead_of_a_number(api):
    created = post(api, "/api/v1/labs", lab_payload(value=None, value_text="negative", unit=""))

    assert created.status_code == 201, body(created)
    assert (body(created)["value"], body(created)["value_text"]) == (None, "negative")


@pytest.mark.parametrize(
    "fields", [{"value_text": "negative"}, {"value": None, "value_text": None}]
)
def test_a_lab_row_needs_exactly_one_of_a_number_and_a_word(fields, api):
    response = post(api, "/api/v1/labs", lab_payload(**fields))

    assert response.status_code == 422, body(response)
    assert body(response)["error"]["details"] == ["non_field_errors"]
    assert not M.Lab._default_manager.exists()


def test_a_lab_unit_is_folded_to_one_spelling_and_an_unknown_one_is_kept(api, user):
    folded = post(api, "/api/v1/labs", lab_payload(unit="10E12/L", analyte="Erythrocytes"))

    assert folded.status_code == 201, body(folded)
    assert body(folded)["unit"] == "10^12/L"

    kept = post(api, "/api/v1/labs", lab_payload(unit="dB HL", analyte="PTA"))

    assert kept.status_code == 201, body(kept)
    assert body(kept)["unit"] == "dB HL"
    assert M.Lab._default_manager.get(pk=body(folded)["id"]).unit == "10^12/L"


def test_a_lab_row_refuses_an_instant_without_a_zone(api):
    response = post(api, "/api/v1/labs", lab_payload(collected_at="2026-11-20T08:00:00"))

    assert response.status_code == 422, body(response)
    assert body(response)["error"]["fields"] == {"collected_at": "timezone"}


def test_a_repeated_labs_key_answers_the_row_the_first_attempt_wrote(api):
    first = keyed(api, "/api/v1/labs", lab_payload(), "attempt-1")
    second = keyed(api, "/api/v1/labs", lab_payload(), "attempt-1")

    assert (first.status_code, second.status_code) == (201, 200)
    assert body(second)["id"] == body(first)["id"]
    assert M.Lab._default_manager.count() == 1


def test_another_accounts_lab_row_is_404(api, other_api, user):
    row = M.Lab._default_manager.create(
        user=user,
        panel="Metabolic",
        analyte="Glucose",
        value=5,
        collected_at=timezone.now(),
    )

    assert call(other_api, "patch", f"/api/v1/labs/{row.pk}", {"ref_high": 6.5}).status_code == 404
    assert call(other_api, "delete", f"/api/v1/labs/{row.pk}").status_code == 404
    row.refresh_from_db()
    assert row.ref_high is None


def test_every_labs_write_leaves_an_audit_row(api, user):
    row = body(post(api, "/api/v1/labs", lab_payload()))["id"]
    patch(api, f"/api/v1/labs/{row}", {"ref_high": 6.5})
    call(api, "delete", f"/api/v1/labs/{row}")

    entries = M.AuditEntry._default_manager.filter(user=user, object_kind="records.Lab")
    assert [(entry.action, entry.object_id) for entry in entries.order_by("id")] == [
        ("create", str(row)),
        ("update", str(row)),
        ("delete", str(row)),
    ]
    assert entries.filter(action="delete").first().detail["snapshot"]["analyte"] == "Glucose"


def test_a_metric_alias_is_still_a_code_a_goal_accepts(api):
    accepted = post(
        api, "/api/v1/goals", {"metric": "weight", "direction": "decrease", "target": 90}
    )
    assert accepted.status_code == 201
    assert body(accepted)["metric"] == "body_weight"

    refused = post(
        api, "/api/v1/goals", {"metric": "resting_hr", "direction": "decrease", "target": 60}
    )
    assert refused.status_code == 422
    assert body(refused)["error"]["details"] == ["metric"]


def keyed(client, url, payload, key):
    return client.post(
        url,
        data=json.dumps(payload),
        content_type="application/json",
        headers={"idempotency-key": key},
    )


def test_a_repeated_key_answers_the_row_the_first_attempt_wrote(api):
    first = keyed(api, "/api/v1/notes", {"body": "a note"}, "attempt-1")
    second = keyed(api, "/api/v1/notes", {"body": "a note"}, "attempt-1")

    assert (first.status_code, second.status_code) == (201, 200)
    assert body(first)["id"] == body(second)["id"]
    assert second["Location"] == first["Location"]
    assert body(api.get("/api/v1/notes"))["count"] == 1


def test_a_second_attempt_is_a_second_row_whatever_the_body_says(api):
    keyed(api, "/api/v1/notes", {"body": "a note"}, "attempt-1")
    keyed(api, "/api/v1/notes", {"body": "a note"}, "attempt-2")

    assert body(api.get("/api/v1/notes"))["count"] == 2


def test_a_key_is_the_owner_s_own(api, other_api):
    mine = keyed(api, "/api/v1/notes", {"body": "mine"}, "attempt-1")
    theirs = keyed(other_api, "/api/v1/notes", {"body": "theirs"}, "attempt-1")

    assert (mine.status_code, theirs.status_code) == (201, 201)
    assert body(mine)["id"] != body(theirs)["id"]
    assert body(other_api.get("/api/v1/notes"))["count"] == 1


def test_a_blood_pressure_panel_answers_a_repeat(api):
    payload = {"metric": "blood_pressure", "components": {"systolic": 120, "diastolic": 80}}
    first = keyed(api, "/api/v1/measurements", payload, "attempt-1")
    second = keyed(api, "/api/v1/measurements", payload, "attempt-1")

    assert (first.status_code, second.status_code) == (201, 200)
    assert body(second)["id"] == body(first)["id"]
    assert body(api.get("/api/v1/measurements"))["count"] == 1


def test_a_blood_pressure_panel_that_loses_the_race_answers_the_panel_that_won(api, monkeypatch):
    payload = {"metric": "blood_pressure", "components": {"systolic": 120, "diastolic": 80}}
    first = keyed(api, "/api/v1/measurements", payload, "attempt-1")
    monkeypatch.setattr(measurements, "repeated", lambda *args, **kwargs: None)

    second = keyed(api, "/api/v1/measurements", payload, "attempt-1")

    assert second.status_code == 200, body(second)
    assert body(second)["id"] == body(first)["id"]
    assert [[part["metric"], part["value"]] for part in body(second)["components"]] == [
        ["systolic_bp", 120.0],
        ["diastolic_bp", 80.0],
    ]
    assert body(api.get("/api/v1/measurements"))["count"] == 1


def test_a_panel_that_loses_the_race_still_refuses_an_impossible_reading(api, monkeypatch):
    payload = {"metric": "blood_pressure", "components": {"systolic": 120, "diastolic": 80}}
    first = keyed(api, "/api/v1/measurements", payload, "attempt-1")
    assert first.status_code == 201, body(first)
    monkeypatch.setattr(measurements, "repeated", lambda *args, **kwargs: None)

    refused = keyed(
        api,
        "/api/v1/measurements",
        {"metric": "blood_pressure", "components": {"systolic": 500, "diastolic": 80}},
        "attempt-1",
    )

    assert refused.status_code == 422, body(refused)
    assert body(refused)["error"]["details"] == ["components.systolic"]
    assert body(api.get("/api/v1/measurements"))["count"] == 1


def test_a_logged_dose_answers_a_repeat(api, course, known_since):
    medication = course()
    medication.save()
    known_since(medication)
    slot = body(api.get("/api/v1/expected-doses?start=2026-11-02&end=2026-11-02"))["items"][0]
    payload = {
        "medication_id": medication.pk,
        "status": "taken",
        "at": slot["scheduled_for"],
        "scheduled_for": slot["scheduled_for"],
    }
    first = keyed(api, "/api/v1/doses", payload, "attempt-1")
    second = keyed(api, "/api/v1/doses", payload, "attempt-1")

    assert (first.status_code, second.status_code) == (201, 200)
    assert body(second)["id"] == body(first)["id"]
    assert M.Dose._default_manager.filter(user=medication.user).count() == 1


def test_a_correction_is_a_new_attempt_and_is_never_swallowed(api):
    first = keyed(
        api, "/api/v1/goals", {"metric": "weight", "direction": "decrease", "target": 90}, "create"
    )
    corrected = keyed(
        api,
        "/api/v1/goals",
        {
            "metric": "weight",
            "direction": "decrease",
            "target": 85,
            "corrects_id": body(first)["id"],
        },
        "correct",
    )

    assert corrected.status_code == 201, body(corrected)
    assert body(corrected)["corrects_id"] == body(first)["id"]


def test_a_timestamp_without_a_zone_says_timezone(api):
    naive = post(api, "/api/v1/notes", {"body": "a note", "at": "2026-11-02T08:00:00"})

    assert naive.status_code == 422
    assert body(naive)["error"]["fields"] == {"at": "timezone"}


def test_a_day_where_a_day_is_not_what_the_field_takes_says_precision(api):
    stamped = post(api, "/api/v1/events", {"kind": "travel", "start": "2026-11-02T08:00:00Z"})

    assert stamped.status_code == 422
    assert body(stamped)["error"]["fields"] == {"start": "precision"}


def test_a_repeated_measurement_answers_the_row_it_logged(api):
    payload = {"metric": "body_weight", "value": 90}
    first = keyed(api, "/api/v1/measurements", payload, "attempt-1")
    second = keyed(api, "/api/v1/measurements", payload, "attempt-1")

    assert (first.status_code, second.status_code) == (201, 200), body(second)
    assert body(second)["id"] == body(first)["id"]
    assert body(api.get("/api/v1/measurements"))["count"] == 1


def test_a_repeated_correction_answers_the_row_it_wrote(api):
    original = body(
        keyed(api, "/api/v1/measurements", {"metric": "body_weight", "value": 90}, "first")
    )
    payload = {"metric": "body_weight", "value": 89, "corrects_id": original["id"]}

    first = keyed(api, "/api/v1/measurements", payload, "attempt-1")
    second = keyed(api, "/api/v1/measurements", payload, "attempt-1")

    assert (first.status_code, second.status_code) == (201, 200), body(second)
    assert body(second)["id"] == body(first)["id"]
    assert body(second)["corrects_id"] == original["id"]
    assert body(api.get("/api/v1/measurements"))["count"] == 1


def test_a_repeat_answers_the_row_that_stands_after_a_correction(api):
    original = body(
        keyed(
            api,
            "/api/v1/goals",
            {"metric": "weight", "direction": "decrease", "target": 90},
            "attempt-1",
        )
    )
    replacement = body(
        keyed(
            api,
            "/api/v1/goals",
            {
                "metric": "weight",
                "direction": "decrease",
                "target": 85,
                "corrects_id": original["id"],
            },
            "attempt-2",
        )
    )

    repeat = keyed(
        api,
        "/api/v1/goals",
        {"metric": "weight", "direction": "decrease", "target": 90},
        "attempt-1",
    )

    assert repeat.status_code == 200, body(repeat)
    assert body(repeat)["id"] == replacement["id"]
    assert body(repeat)["target"] == 85
    assert body(repeat)["valid_until"] is None
    assert body(api.get("/api/v1/goals"))["count"] == 1


def test_a_key_over_the_published_cap_is_refused_by_that_name(api):
    response = keyed(api, "/api/v1/notes", {"body": "a note"}, "k" * 65)

    assert response.status_code == 422, body(response)
    error = body(response)["error"]
    assert error["details"] == ["Idempotency-Key"]
    assert error["fields"] == {"Idempotency-Key": "too_long"}
    assert body(api.get("/api/v1/notes"))["count"] == 0


def test_a_write_that_loses_the_race_answers_the_row_that_won(api, monkeypatch):
    first = keyed(api, "/api/v1/notes", {"body": "a note"}, "attempt-1")
    monkeypatch.setattr(queries, "repeated", lambda *args, **kwargs: None)

    second = keyed(api, "/api/v1/notes", {"body": "a second note"}, "attempt-1")

    assert second.status_code == 200, body(second)
    assert body(second)["id"] == body(first)["id"]
    assert body(second)["body"] == "a note"
    assert body(api.get("/api/v1/notes"))["count"] == 1


def test_a_correction_the_lookup_missed_is_not_refused_as_already_corrected(api, monkeypatch):
    original = body(
        keyed(
            api,
            "/api/v1/goals",
            {"metric": "weight", "direction": "decrease", "target": 90},
            "attempt-1",
        )
    )
    payload = {
        "metric": "weight",
        "direction": "decrease",
        "target": 85,
        "corrects_id": original["id"],
    }
    replacement = body(keyed(api, "/api/v1/goals", payload, "attempt-2"))
    monkeypatch.setattr(queries, "repeated", lambda *args, **kwargs: None)

    repeat = keyed(api, "/api/v1/goals", payload, "attempt-2")

    assert repeat.status_code == 200, body(repeat)
    assert body(repeat)["id"] == replacement["id"]
    assert body(api.get("/api/v1/goals"))["count"] == 1


def test_a_key_the_body_left_out_never_names_a_schedule_type(api):
    response = post(
        api, "/api/v1/medications", {"substance": "Ramipril", "schedule": {"every_days": 5}}
    )

    assert response.status_code == 422
    error = body(response)["error"]
    assert error["details"] == ["schedule"]
    assert error["fields"] == {"schedule": "required"}
    assert error["required"] == ["schedule"]


def test_the_key_is_unique_per_owner_in_the_database_itself(user, stranger):
    def note(owner, body, key=""):
        return M.Note._default_manager.create(
            user=owner, body=body, at=timezone.now(), idempotency_key=key
        )

    note(user, "a", "attempt-1")

    with pytest.raises(IntegrityError), transaction.atomic():
        note(user, "b", "attempt-1")

    note(stranger, "c", "attempt-1")
    note(user, "d")
    note(user, "e")
    assert M.Note._default_manager.filter(user=user).count() == 3


def test_a_validate_answers_the_row_a_create_would_and_writes_nothing(api, user):
    payload = {"body": "a note", "at": "2026-11-24T09:00:00Z"}
    validated = call(api, "post", "/api/v1/notes/validate", payload)

    assert validated.status_code == 200
    assert "Location" not in validated
    assert M.Note._default_manager.filter(user=user).count() == 0
    assert M.AuditEntry._default_manager.count() == 0

    created = post(api, "/api/v1/notes", payload)
    assert created.status_code == 201
    steady = set(body(created)) - {"id", "created_at", "updated_at", "generated_at"}
    assert {key: body(validated)[key] for key in steady} == {
        key: body(created)[key] for key in steady
    }


def test_a_panel_validates_and_writes_neither_the_panel_nor_its_components(api, user):
    response = call(
        api,
        "post",
        "/api/v1/measurements/validate",
        {
            "metric": "bp",
            "at": "2026-11-24T08:00:00+01:00",
            "components": {"systolic": 120, "diastolic": 80},
            "pulse": 65,
        },
    )

    assert response.status_code == 200, body(response)
    assert [part["metric"] for part in body(response)["components"]] == [
        "systolic_bp",
        "diastolic_bp",
    ]
    assert M.Measurement._default_manager.filter(user=user).count() == 0
    assert M.AuditEntry._default_manager.count() == 0


@pytest.mark.parametrize(
    ("path", "payload", "status", "fields"),
    [
        ("/api/v1/notes", {}, 422, {"body": "required"}),
        (
            "/api/v1/measurements",
            {"metric": "sentinel-metric", "value": 1},
            422,
            {"metric": "member"},
        ),
        ("/api/v1/doses", {"medication_id": 999, "at": "2026-11-24T08:00:00Z"}, 404, None),
    ],
)
def test_a_refused_validate_is_the_refusal_the_create_gives(api, path, payload, status, fields):
    created = call(api, "post", path, payload)
    validated = call(api, "post", f"{path}/validate", payload)

    assert (created.status_code, validated.status_code) == (status, status), body(validated)
    assert body(validated)["error"] == body(created)["error"]
    if fields is not None:
        assert body(validated)["error"]["fields"] == fields


def test_a_locked_row_refuses_a_validate_exactly_as_it_refuses_the_create(api, user):
    entry = M.MemoryEntry._default_manager.create(
        user=user,
        kind="fact",
        subject="sleep",
        statement="sentinel-claim",
        observed_at=timezone.now(),
        locked=True,
    )
    payload = {
        "kind": "correction",
        "subject": "sleep",
        "statement": "sentinel-replacement",
        "observed_at": "2026-11-24T08:00:00Z",
        "corrects_id": entry.pk,
    }
    created = call(api, "post", "/api/v1/memory", payload)
    validated = call(api, "post", "/api/v1/memory/validate", payload)

    assert (created.status_code, validated.status_code) == (422, 422), body(validated)
    assert body(validated)["error"] == body(created)["error"]
    assert body(validated)["error"]["code"] == "locked"
    entry.refresh_from_db()
    assert entry.valid_until is None
    assert M.MemoryEntry._default_manager.filter(user=user).count() == 1


def test_a_validate_consumes_no_idempotency_key(api):
    payload = {"body": "a note"}
    keyed(api, "/api/v1/notes/validate", payload, "attempt-1")

    created = keyed(api, "/api/v1/notes", payload, "attempt-1")

    assert created.status_code == 201, body(created)
    assert body(api.get("/api/v1/notes"))["count"] == 1


def test_validating_twice_with_one_key_runs_the_create_twice(api):
    payload = {"body": "a note", "at": "2026-11-24T09:00:00Z"}
    first = keyed(api, "/api/v1/notes/validate", payload, "attempt-1")
    second = keyed(api, "/api/v1/notes/validate", payload, "attempt-1")

    assert (first.status_code, second.status_code) == (200, 200), body(second)
    steady = set(body(first)) - {"id", "created_at", "updated_at", "generated_at"}
    assert {key: body(second)[key] for key in steady} == {key: body(first)[key] for key in steady}
    assert body(second)["created_at"] != body(first)["created_at"]
    assert body(api.get("/api/v1/notes"))["count"] == 0


def test_every_writable_collection_answers_a_validate(api, user, course):
    medication = course()
    medication.save()
    note = M.Note._default_manager.create(user=user, at=timezone.now(), body="a note")
    bodies = {
        "allergies": {"substance": "pollen"},
        "appointments": {"at": "2026-12-01T10:00:00Z"},
        "checkins": {"energy": 3},
        "conditions": {"name": "asthma"},
        "doses": {
            "medication_id": medication.pk,
            "at": "2026-11-02T08:00:00+01:00",
            "scheduled_for": "2026-11-02T08:00:00+01:00",
        },
        "events": {"kind": "travel", "start": "2026-11-02"},
        "goals": {"metric": "body_weight", "direction": "decrease", "target": 90},
        "injuries": {"area": "knee", "side": "left"},
        "labs": {
            "panel": "Metabolic",
            "analyte": "Glucose",
            "value": 5.2,
            "unit": "mmol/L",
            "collected_at": "2026-11-24T08:00:00Z",
        },
        "measurements": {"metric": "body_weight", "value": 90, "at": "2026-11-24T08:00:00Z"},
        "medications": {"substance": "Ramipril", "schedule": {"type": "daily"}},
        "memory": {
            "kind": "fact",
            "subject": "sleep",
            "statement": "sentinel-claim",
            "observed_at": "2026-11-24T08:00:00Z",
        },
        "notes": {"body": "a second note"},
        "programs": {"name": "block", "workout_types": ["Sparring Practice"]},
        "proposals": {"collection": "notes", "row_id": note.pk, "reason": "logged twice"},
        "symptoms": {"name": "headache"},
        "vaccinations": {"vaccine": "flu"},
    }
    assert set(bodies) == set(M.COLLECTION_MODELS) | {"proposals"}
    for slug, payload in bodies.items():
        response = call(api, "post", f"/api/v1/{slug}/validate", payload)
        assert response.status_code == 200, (slug, body(response))
        assert "Location" not in response
    assert M.Note._default_manager.filter(user=user).count() == 1
    assert M.Dose._default_manager.count() == 0
    assert M.Proposal._default_manager.count() == 0
    assert M.AuditEntry._default_manager.count() == 0
