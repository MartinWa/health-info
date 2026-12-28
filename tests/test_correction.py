"""Correction as a create: a row that names the row it replaces."""

import json
import sys
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from django.conf import settings
from django.contrib.messages import get_messages
from django.db import IntegrityError
from django.urls import reverse
from django.utils import timezone

from records import models as M
from records import registries as R
from records import schedule as S
from records import views as V
from records.api import queries as Q


def call(client, method, url, payload=None):
    if payload is None:
        return getattr(client, method)(url)
    return getattr(client, method)(url, data=json.dumps(payload), content_type="application/json")


def goal(client, **overrides):
    body = {"metric": "weight", "direction": "decrease", "target": 80}
    body.update(overrides)
    return call(client, "post", "/api/v1/goals", body)


# A None is a value the delete test fills at runtime; every other value is sent as written.
BODIES = {
    "goals": ({"metric": "weight", "direction": "decrease", "target": 80}, "metric"),
    "programs": ({"name": "Block one"}, "name"),
    "conditions": ({"name": "Asthma"}, "name"),
    "injuries": ({"area": "knee"}, "area"),
    "allergies": ({"substance": "Penicillin"}, "substance"),
    "medications": ({"substance": "Ramipril"}, "substance"),
    "doses": ({"medication_id": None, "at": None, "scheduled_for": None}, None),
    "vaccinations": ({"vaccine": "Influenza"}, "vaccine"),
    "measurements": ({"metric": "waist_cm", "value": 84}, "metric"),
    "appointments": ({"at": None}, None),
}


def test_a_corrected_row_leaves_the_collection_and_stays_readable_by_id(user, api):
    original = goal(api, target=80).json()
    corrected = goal(api, target=75, corrects_id=original["id"])
    assert corrected.status_code == 201

    rows = call(api, "get", "/api/v1/goals").json()["items"]
    assert [row["id"] for row in rows] == [corrected.json()["id"]]

    old = call(api, "get", f"/api/v1/goals/{original['id']}").json()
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


CORRECTABLE = {
    slug for slug, model in M.COLLECTION_MODELS.items() if issubclass(model, M.Correctable)
}


def test_the_body_table_covers_every_correctable_collection():
    assert set(BODIES) == CORRECTABLE


@pytest.mark.parametrize("name", BODIES)
def test_deleting_a_corrected_row_is_refused_on_every_collection(name, user, api, course):
    body = dict(BODIES[name][0])
    if "at" in body:
        body["at"] = (timezone.now() + timedelta(hours=1)).isoformat()
    if "scheduled_for" in body:
        body["scheduled_for"] = body["at"]
    if "medication_id" in body:
        prescription = course()
        prescription.save()
        body["medication_id"] = prescription.pk

    original = call(api, "post", f"/api/v1/{name}", body)
    assert original.status_code == 201, original.json()
    correction = call(
        api, "post", f"/api/v1/{name}", {**body, "corrects_id": original.json()["id"]}
    )
    assert correction.status_code == 201, correction.json()

    response = call(api, "delete", f"/api/v1/{name}/{original.json()['id']}")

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


def test_adherence_counts_a_corrected_slot_once(user, api, course):
    prescription = course()
    prescription.save()
    today = timezone.localdate()
    slot = datetime.combine(today, time(8, 0), tzinfo=ZoneInfo(settings.TIME_ZONE)).isoformat()
    first = call(
        api,
        "post",
        "/api/v1/doses",
        {"medication_id": prescription.pk, "at": slot, "scheduled_for": slot, "dose": 1},
    )
    assert first.status_code == 201
    call(
        api,
        "post",
        "/api/v1/doses",
        {
            "medication_id": prescription.pk,
            "at": slot,
            "scheduled_for": slot,
            "dose": 2,
            "corrects_id": first.json()["id"],
        },
    )

    adherence = api.get(
        f"/api/v1/adherence?start={today}&end={today}&medication_id={prescription.pk}"
    ).json()

    assert adherence["taken"] == adherence["expected"] == 1


def test_a_retried_tap_answers_with_the_current_dose_not_the_corrected_away_one(user, api, course):
    prescription = course()
    prescription.save()
    slot = (timezone.now() + timedelta(hours=2)).isoformat()
    body = {"medication_id": prescription.pk, "at": slot, "scheduled_for": slot, "dose": 1}
    first = call(api, "post", "/api/v1/doses", body).json()
    call(api, "post", "/api/v1/doses", {**body, "dose": 7, "corrects_id": first["id"]})

    retried = call(api, "post", "/api/v1/doses", body)

    assert retried.status_code == 200
    assert retried.json()["dose"] == 7.0
    assert retried.json()["valid_until"] is None


def test_a_measurement_correction_must_name_the_same_metric(user, api):
    waist = call(api, "post", "/api/v1/measurements", {"metric": "waist", "value": 84}).json()

    response = call(
        api,
        "post",
        "/api/v1/measurements",
        {"metric": "body_weight", "value": 80, "corrects_id": waist["id"]},
    )

    assert response.status_code == 422
    assert response.json()["error"]["details"] == ["corrects_id"]
    assert M.Measurement._default_manager.get(pk=waist["id"]).valid_until is None


def test_a_correction_of_another_collection_is_not_found(user, api):
    injury = call(api, "post", "/api/v1/injuries", {"area": "knee"}).json()

    response = goal(api, target=80, corrects_id=injury["id"])

    assert response.status_code == 404
    assert response.json()["error"]["details"] == ["corrects_id"]


def test_the_owner_can_still_edit_a_course_a_correction_replaced(user, api, logged_in, course):
    original = course()
    original.save()
    corrected = call(
        api,
        "post",
        "/api/v1/medications",
        {
            "substance": original.substance,
            "started": "2026-11-02",
            "strength": 40,
            "unit": "mg",
            "corrects_id": original.pk,
        },
    )
    assert corrected.status_code == 201, corrected.json()
    current = M.Medication._default_manager.get(
        user=user, substance=original.substance, valid_until__isnull=True
    )

    response = logged_in.post(
        reverse("records:medications_edit", args=[current.pk]),
        {
            "kind": current.kind,
            "substance": current.substance,
            "strength": "50",
            "unit": "mg",
            "route": "",
            "schedule_type": "daily",
            "times": "08:00",
            "started": "2026-11-02",
            "change_date": str(timezone.localdate()),
            "indication": "blood pressure",
            "practitioner": "",
            "purpose_note": "",
        },
    )

    assert response.status_code == 303, response.content.decode()[:400]


def test_a_corrected_allergy_is_counted_once_on_the_dashboard(user, api):
    from records import summary

    original = call(api, "post", "/api/v1/allergies", {"substance": "Penicillin"}).json()
    call(
        api, "post", "/api/v1/allergies", {"substance": "Penicillin", "corrects_id": original["id"]}
    )

    line = next(row for row in summary.domain_lines(user) if row["domain"] == "allergies")

    assert line["summary"] == "1 recorded"


def test_health_counts_a_corrected_row_once_where_the_collection_corrects(user, api):
    original = call(api, "post", "/api/v1/allergies", {"substance": "Penicillin"}).json()
    call(
        api, "post", "/api/v1/allergies", {"substance": "Penicillin", "corrects_id": original["id"]}
    )
    call(api, "post", "/api/v1/notes", {"body": "note"})

    counts = api.get("/api/v1/health").json()["counts"]

    assert counts["allergies"] == 1
    assert counts["notes"] == 1


def test_the_current_programme_is_the_one_a_correction_created(user, api):
    from records import summary

    original = call(api, "post", "/api/v1/programs", {"name": "Old", "phase": "base"}).json()
    call(
        api,
        "post",
        "/api/v1/programs",
        {"name": "New", "phase": "build", "corrects_id": original["id"]},
    )

    line = next(row for row in summary.domain_lines(user) if row["domain"] == "program")
    api_line = api.get("/api/v1/summary").json()["summary"]["program"]

    assert line["summary"].startswith("New")
    assert api_line["name"] == "New"


def test_the_checklist_counts_only_current_doses_of_a_corrected_course(user, api, course):
    from records import summary

    prescription = course()
    prescription.save()
    slot = (timezone.now() + timedelta(hours=1)).isoformat()
    body = {"medication_id": prescription.pk, "at": slot, "scheduled_for": slot, "dose": 1}
    first = call(api, "post", "/api/v1/doses", body).json()
    call(api, "post", "/api/v1/doses", {**body, "dose": 2, "corrects_id": first["id"]})

    today = timezone.localdate()
    groups = summary.dose_groups(S.planned_slots(user, today, today))

    assert sum(group["total"] for group in groups) == 1


def test_correcting_a_course_moves_its_logged_doses(user, api, course):
    prescription = course()
    prescription.save()
    today = timezone.localdate()
    slot = datetime.combine(today, time(8, 0), tzinfo=ZoneInfo(settings.TIME_ZONE)).isoformat()
    call(
        api,
        "post",
        "/api/v1/doses",
        {"medication_id": prescription.pk, "at": slot, "scheduled_for": slot, "dose": 1},
    )

    corrected = call(
        api,
        "post",
        "/api/v1/medications",
        {
            "substance": prescription.substance,
            "strength": 10,
            "unit": "mg",
            "schedule": {"type": "daily", "times": ["08:00"]},
            "started": str(today),
            "corrects_id": prescription.pk,
        },
    )
    assert corrected.status_code == 201, corrected.json()
    replacement = corrected.json()["id"]

    assert M.Dose._default_manager.get(user=user).medication_id == replacement

    adherence = api.get(f"/api/v1/adherence?start={today}&end={today}").json()

    assert adherence["expected"] == 1
    assert adherence["taken"] == 1


def test_editing_a_row_a_correction_replaced_is_refused(user, api):
    original = call(api, "post", "/api/v1/allergies", {"substance": "Penicillin"}).json()
    call(
        api, "post", "/api/v1/allergies", {"substance": "Penicillin", "corrects_id": original["id"]}
    )

    response = call(api, "patch", f"/api/v1/allergies/{original['id']}", {"note": "Zombie"})

    assert response.status_code == 422
    assert M.Allergy._default_manager.get(pk=original["id"]).note == ""


def test_a_token_edit_leaves_the_row_unconfirmed_and_back_in_review(user, api, logged_in):
    allergy = call(api, "post", "/api/v1/allergies", {"substance": "Peanut"}).json()
    M.Allergy._default_manager.filter(pk=allergy["id"]).update(
        verification_status="confirmed", source="owner"
    )

    response = call(api, "patch", f"/api/v1/allergies/{allergy['id']}", {"substance": "Shellfish"})

    assert response.status_code == 200
    assert response.json()["verification_status"] == "unconfirmed"
    page = logged_in.get(reverse("records:memory_review"))
    assert "Shellfish" in page.content.decode()


def test_erasure_clears_every_correction_not_only_memory(user, api, logged_in):
    original = goal(api, target=80).json()
    goal(api, target=75, corrects_id=original["id"])

    response = logged_in.post(reverse("records:purge"), {"confirm": "purge"})

    assert response.status_code == 303
    assert M.Goal._default_manager.filter(user=user).count() == 0


def test_a_corrected_measurement_leaves_the_list_and_stays_readable_by_id(user, api):
    original = call(api, "post", "/api/v1/measurements", {"metric": "waist_cm", "value": 84}).json()
    corrected = call(
        api,
        "post",
        "/api/v1/measurements",
        {"metric": "waist_cm", "value": 82, "corrects_id": original["id"]},
    )
    assert corrected.status_code == 201, corrected.json()

    rows = call(api, "get", "/api/v1/measurements").json()["items"]
    assert [row["id"] for row in rows] == [corrected.json()["id"]]

    old = call(api, "get", f"/api/v1/measurements/{original['id']}").json()
    assert old["valid_until"] is not None
    assert old["value"] == 84.0


def test_a_panel_a_correction_replaced_is_not_edited_through_the_measurement_route(user, api):
    panel = call(
        api,
        "post",
        "/api/v1/measurements",
        {"metric": "blood_pressure", "components": {"systolic": 120, "diastolic": 80}},
    ).json()
    M.Measurement._default_manager.filter(pk=panel["id"]).update(valid_until=timezone.now())

    response = call(api, "patch", f"/api/v1/measurements/{panel['id']}", {"note": "Zombie"})

    assert response.status_code == 422
    assert M.Measurement._default_manager.get(pk=panel["id"]).note == ""


def test_deleting_a_course_a_logged_dose_names_answers_in_use_not_has_corrections(
    user, api, course
):
    prescription = course()
    prescription.save()
    today = timezone.localdate()
    slot = datetime.combine(today, time(8, 0), tzinfo=ZoneInfo(settings.TIME_ZONE)).isoformat()
    call(
        api,
        "post",
        "/api/v1/doses",
        {"medication_id": prescription.pk, "at": slot, "scheduled_for": slot, "dose": 1},
    )

    response = call(api, "delete", f"/api/v1/medications/{prescription.pk}")

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "in_use"


@pytest.mark.parametrize("name", [name for name, (_, field) in BODIES.items() if field])
def test_a_whitespace_only_required_text_is_refused_where_a_collection_has_one(user, api, name):
    body, field = BODIES[name]

    response = call(api, "post", f"/api/v1/{name}", {**body, field: "   "})

    assert response.status_code == 422
    assert response.json()["error"]["details"] == [field]
    assert call(api, "get", f"/api/v1/{name}").json()["items"] == []


def test_a_constraint_violation_does_not_name_the_constraint(user, api):
    response = call(
        api,
        "post",
        "/api/v1/medications",
        {"substance": "Ramipril", "started": "2026-02-01", "stopped": "2026-01-01"},
    )

    assert response.status_code == 422
    assert response.json()["error"] == {
        "code": "validation_error",
        "message": R.SAFE_MESSAGES["invalid"],
        "details": ["non_field_errors"],
        "allowed": None,
        "required": None,
        "unknown": None,
        "fields": None,
    }


def test_the_regimen_page_lists_a_corrected_course_once(user, logged_in):
    old = M.Medication._default_manager.create(
        user=user,
        substance="Ramipril",
        strength=5,
        started=timezone.localdate(),
        valid_until=timezone.now(),
    )
    correction = M.Medication._default_manager.create(
        user=user,
        substance="Ramipril",
        strength=10,
        started=timezone.localdate(),
        corrects=old,
    )

    response = logged_in.get(reverse("records:regimen"))

    assert [row["course"].pk for row in response.context["rows"]] == [correction.pk]


def test_deleting_a_correction_restores_the_row_it_replaced(user, api):
    original = call(api, "post", "/api/v1/measurements", {"metric": "waist_cm", "value": 84}).json()
    corrected = call(
        api,
        "post",
        "/api/v1/measurements",
        {"metric": "waist_cm", "value": 82, "corrects_id": original["id"]},
    ).json()

    assert call(api, "delete", f"/api/v1/measurements/{corrected['id']}").status_code == 204

    rows = call(api, "get", "/api/v1/measurements").json()["items"]
    assert [row["id"] for row in rows] == [original["id"]]
    assert rows[0]["valid_until"] is None


def test_the_page_of_a_dated_out_row_offers_no_edit(user, api, logged_in):
    original = call(api, "post", "/api/v1/allergies", {"substance": "Penicillin"}).json()
    call(
        api,
        "post",
        "/api/v1/allergies",
        {"substance": "Penicillin", "corrects_id": original["id"]},
    )

    page = logged_in.get(reverse("records:allergies_detail", args=[original["id"]]))

    assert page.context["edit_url"] is None
    assert reverse("records:allergies_edit", args=[original["id"]]) not in page.content.decode()


def test_the_edit_form_of_a_dated_out_row_writes_nothing(user, api, logged_in):
    original = goal(api, target=80).json()
    goal(api, target=75, corrects_id=original["id"])

    response = logged_in.post(
        reverse("records:goals_edit", args=[original["id"]]),
        {
            "metric": "body_weight",
            "direction": "decrease",
            "target": 60,
            "priority": 3,
            "status": "active",
        },
    )

    assert response.status_code == 303
    assert M.Goal._default_manager.get(pk=original["id"]).target == 80

    page = logged_in.get(reverse("records:goals_edit", args=[original["id"]]))

    assert page.status_code == 303


def test_deleting_a_correction_moves_the_doses_back_with_it(user, api, course):
    prescription = course()
    prescription.save()
    today = timezone.localdate()
    slot = datetime.combine(today, time(8, 0), tzinfo=ZoneInfo(settings.TIME_ZONE)).isoformat()
    call(
        api,
        "post",
        "/api/v1/doses",
        {"medication_id": prescription.pk, "at": slot, "scheduled_for": slot, "dose": 1},
    )
    corrected = call(
        api,
        "post",
        "/api/v1/medications",
        {"substance": prescription.substance, "strength": 10, "corrects_id": prescription.pk},
    ).json()

    response = call(api, "delete", f"/api/v1/medications/{corrected['id']}")

    assert response.status_code == 204
    assert M.Dose._default_manager.get(user=user).medication_id == prescription.pk
    adherence = api.get(f"/api/v1/adherence?start={today}&end={today}").json()
    assert adherence["expected"] == 1
    assert adherence["taken"] == 1


def test_deleting_a_memory_correction_restores_the_claim_it_superseded(user, api):
    original = call(
        api,
        "post",
        "/api/v1/memory",
        {
            "kind": "fact",
            "subject": "sleep",
            "statement": "Six hours",
            "observed_at": "2026-11-01T08:00:00Z",
        },
    ).json()
    corrected = call(
        api,
        "post",
        "/api/v1/memory",
        {
            "kind": "correction",
            "subject": "sleep",
            "statement": "Seven hours",
            "observed_at": "2026-11-02T08:00:00Z",
            "corrects_id": original["id"],
        },
    ).json()

    assert call(api, "delete", f"/api/v1/memory/{corrected['id']}").status_code == 204

    restored = M.MemoryEntry._default_manager.get(pk=original["id"])
    assert restored.valid_until is None
    assert restored.status == "active"
    listed = call(api, "get", "/api/v1/memory?start=2026-11-01&end=2026-11-30").json()["items"]
    assert [row["id"] for row in listed] == [original["id"]]


def test_a_course_a_correction_dated_out_keeps_the_doses_it_was_logged(
    user, api, course, known_since
):
    prescription = course()
    prescription.save()
    known_since(prescription)
    day = prescription.started
    slot = datetime.combine(day, time(8, 0), tzinfo=ZoneInfo(settings.TIME_ZONE)).isoformat()
    logged = call(
        api,
        "post",
        "/api/v1/doses",
        {"medication_id": prescription.pk, "at": slot, "scheduled_for": slot, "dose": 1},
    )
    assert logged.status_code == 201, logged.json()

    corrected = call(
        api,
        "post",
        "/api/v1/medications",
        {
            "substance": prescription.substance,
            "strength": 10,
            "unit": "mg",
            "schedule": {"type": "daily", "times": ["08:00"]},
            "started": str(day),
            "corrects_id": prescription.pk,
        },
    )
    assert corrected.status_code == 201, corrected.json()

    def counts(course_id):
        return call(
            api, "get", f"/api/v1/adherence?start={day}&end={day}&medication_id={course_id}"
        ).json()

    dated_out = counts(prescription.pk)
    replacement = counts(corrected.json()["id"])

    assert (dated_out["expected"], dated_out["taken"]) == (1, 0)
    assert (replacement["expected"], replacement["taken"]) == (1, 1)


def test_a_dose_cannot_name_a_course_a_correction_dated_out(user, api, course):
    prescription = course()
    prescription.save()
    day = prescription.started
    corrected = call(
        api,
        "post",
        "/api/v1/medications",
        {
            "substance": prescription.substance,
            "strength": 10,
            "unit": "mg",
            "schedule": {"type": "daily", "times": ["08:00"]},
            "started": str(day),
            "corrects_id": prescription.pk,
        },
    )
    assert corrected.status_code == 201, corrected.json()
    slot = datetime.combine(day, time(8, 0), tzinfo=ZoneInfo(settings.TIME_ZONE)).isoformat()

    response = call(
        api,
        "post",
        "/api/v1/doses",
        {"medication_id": prescription.pk, "at": slot, "scheduled_for": slot, "dose": 1},
    )

    assert response.status_code == 422
    assert response.json()["error"]["details"] == ["medication_id"]
    assert M.Dose._default_manager.filter(user=user).count() == 0


def test_the_ui_names_a_correction_when_one_blocks_a_delete(user, logged_in):
    original = M.Goal._default_manager.create(
        user=user, metric="weight", direction="decrease", target=80
    )
    replacement = M.Goal._default_manager.create(
        user=user, metric="weight", direction="decrease", target=75
    )
    M.apply_correction(original, replacement)

    response = logged_in.post(reverse("records:goals_delete", args=[original.pk]))

    texts = [str(message) for message in get_messages(response.wsgi_request)]
    assert "A correction replaces this record; delete that first." in texts
    assert M.Goal._default_manager.filter(pk=original.pk).exists()


def test_deleting_a_dose_correction_whose_slot_was_logged_again_answers_409(user, api, course):
    prescription = course()
    prescription.save()
    day = prescription.started
    first_slot = datetime.combine(day, time(8, 0), tzinfo=ZoneInfo(settings.TIME_ZONE)).isoformat()
    second_slot = datetime.combine(
        day, time(12, 0), tzinfo=ZoneInfo(settings.TIME_ZONE)
    ).isoformat()
    original = call(
        api,
        "post",
        "/api/v1/doses",
        {
            "medication_id": prescription.pk,
            "at": first_slot,
            "scheduled_for": first_slot,
            "dose": 1,
        },
    ).json()
    correction = call(
        api,
        "post",
        "/api/v1/doses",
        {
            "medication_id": prescription.pk,
            "at": second_slot,
            "scheduled_for": second_slot,
            "dose": 2,
            "corrects_id": original["id"],
        },
    ).json()
    call(
        api,
        "post",
        "/api/v1/doses",
        {
            "medication_id": prescription.pk,
            "at": first_slot,
            "scheduled_for": first_slot,
            "dose": 1,
        },
    )

    response = call(api, "delete", f"/api/v1/doses/{correction['id']}")

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "undo_conflict"
    assert M.Dose._default_manager.get(pk=original["id"]).valid_until is not None
    assert M.Dose._default_manager.filter(pk=correction["id"]).exists()


def test_deleting_a_course_correction_that_would_overlap_answers_409(user, api):
    original = call(
        api,
        "post",
        "/api/v1/medications",
        {
            "substance": "Ramipril",
            "unit": "mg",
            "schedule": {"type": "daily", "times": ["08:00"]},
            "started": "2026-11-02",
        },
    ).json()
    correction = call(
        api,
        "post",
        "/api/v1/medications",
        {
            "substance": "Ramipril",
            "strength": 10,
            "unit": "mg",
            "schedule": {"type": "daily", "times": ["08:00"]},
            "started": "2026-11-02",
            "stopped": "2026-11-30",
            "corrects_id": original["id"],
        },
    ).json()
    later = call(
        api,
        "post",
        "/api/v1/medications",
        {
            "substance": "Ramipril",
            "unit": "mg",
            "schedule": {"type": "daily", "times": ["08:00"]},
            "started": "2026-12-01",
        },
    )
    assert later.status_code == 201, later.json()

    response = call(api, "delete", f"/api/v1/medications/{correction['id']}")

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "undo_conflict"
    assert M.Medication._default_manager.get(pk=original["id"]).valid_until is not None


def test_the_ui_refuses_an_undo_that_would_clash(user, logged_in):
    schedule = {"type": "daily", "times": ["08:00"]}
    original = M.Medication._default_manager.create(
        user=user, substance="Ramipril", schedule=schedule, started=date(2026, 11, 2)
    )
    correction = M.Medication._default_manager.create(
        user=user,
        substance="Ramipril",
        schedule=schedule,
        started=date(2026, 11, 2),
        stopped=date(2026, 11, 30),
    )
    M.apply_correction(original, correction)
    M.Medication._default_manager.create(
        user=user, substance="Ramipril", schedule=schedule, started=date(2026, 12, 1)
    )

    response = logged_in.post(reverse("records:medications_delete", args=[correction.pk]))

    texts = [str(message) for message in get_messages(response.wsgi_request)]
    assert "Undoing this correction would clash with a later record." in texts
    assert M.Medication._default_manager.filter(pk=correction.pk).exists()
    assert M.Medication._default_manager.get(pk=original.pk).valid_until is not None


def test_the_ui_never_logs_a_dose_against_a_dated_out_course(user, api, logged_in, course):
    prescription = course()
    prescription.save()
    day = prescription.started
    slot = datetime.combine(day, time(8, 0), tzinfo=ZoneInfo(settings.TIME_ZONE)).isoformat()
    corrected = call(
        api,
        "post",
        "/api/v1/medications",
        {
            "substance": prescription.substance,
            "strength": 10,
            "unit": "mg",
            "schedule": {"type": "daily", "times": ["08:00"]},
            "started": str(day),
            "corrects_id": prescription.pk,
        },
    )
    assert corrected.status_code == 201, corrected.json()

    response = logged_in.post(
        reverse("records:quick_dose"),
        {"medication_id": prescription.pk, "status": "taken", "scheduled_for": slot},
    )

    assert response.status_code == 404
    assert M.Dose._default_manager.filter(user=user).count() == 0


def test_a_programme_a_correction_dated_out_cannot_be_rewritten(user, logged_in):
    original = M.Program._default_manager.create(user=user, name="Base", phase="base")
    correction = M.Program._default_manager.create(user=user, name="Build", phase="build")
    M.apply_correction(original, correction)

    response = logged_in.post(
        reverse("records:programs_edit", args=[original.pk]), {"name": "REWRITTEN", "phase": "peak"}
    )

    assert response.status_code == 303
    assert M.Program._default_manager.get(pk=original.pk).name == "Base"


def test_memory_actions_refuse_a_dated_out_entry(user, api, logged_in):
    original = call(
        api,
        "post",
        "/api/v1/memory",
        {
            "kind": "fact",
            "subject": "diet",
            "statement": "No nuts",
            "observed_at": "2026-11-02T08:00:00Z",
        },
    ).json()
    replacement = call(
        api,
        "post",
        "/api/v1/memory",
        {
            "kind": "fact",
            "subject": "diet",
            "statement": "No nuts at all",
            "observed_at": "2026-11-03T08:00:00Z",
            "corrects_id": original["id"],
        },
    )
    assert replacement.status_code == 201, replacement.json()

    for name in ("memory_pin", "memory_lock", "memory_done"):
        response = logged_in.post(reverse(f"records:{name}", args=[original["id"]]))
        assert response.status_code == 303, name

    row = M.MemoryEntry._default_manager.get(pk=original["id"])
    assert (row.pinned, row.locked, row.status) == (False, False, "superseded")


def test_the_review_queue_ignores_a_dated_out_row(user, api, logged_in):
    original = call(
        api,
        "post",
        "/api/v1/allergies",
        {"substance": "Peanut", "severity": "severe"},
    ).json()
    replacement = call(
        api,
        "post",
        "/api/v1/allergies",
        {"substance": "Peanut", "severity": "mild", "corrects_id": original["id"]},
    )
    assert replacement.status_code == 201, replacement.json()

    response = logged_in.post(
        reverse("records:memory_review"),
        {"kind": "allergies", "action": "confirm", "id": original["id"]},
    )

    assert response.status_code == 404


def test_a_dated_out_memory_entry_offers_no_change_actions(user, api, logged_in):
    original = call(
        api,
        "post",
        "/api/v1/memory",
        {
            "kind": "fact",
            "subject": "diet",
            "statement": "No nuts",
            "observed_at": "2026-11-02T08:00:00Z",
        },
    ).json()
    call(
        api,
        "post",
        "/api/v1/memory",
        {
            "kind": "fact",
            "subject": "diet",
            "statement": "No nuts at all",
            "observed_at": "2026-11-03T08:00:00Z",
            "corrects_id": original["id"],
        },
    )

    page = logged_in.get(reverse("records:memory_detail", args=[original["id"]])).content.decode()

    assert "Correct the claim" not in page
    assert reverse("records:memory_pin", args=[original["id"]]) not in page
    assert reverse("records:memory_lock", args=[original["id"]]) not in page


def test_the_ui_delete_does_not_call_a_logged_dose_a_correction(user, logged_in):
    medication = M.Medication._default_manager.create(
        user=user,
        substance="Ramipril",
        schedule={"type": "daily", "times": ["08:00"]},
        started=date(2026, 11, 2),
    )
    slot = datetime(2026, 11, 2, 8, 0, tzinfo=UTC)
    dose = M.Dose._default_manager.create(
        user=user, medication=medication, at=slot, scheduled_for=slot
    )
    M.Dose._default_manager.filter(pk=dose.pk).update(corrects_id=medication.pk)

    response = logged_in.post(reverse("records:medications_delete", args=[medication.pk]))

    texts = [str(message) for message in get_messages(response.wsgi_request)]
    assert texts == ["This record is referenced by other rows; remove those first."]
    assert M.Medication._default_manager.filter(pk=medication.pk).exists()


def test_splitting_a_corrected_course_starts_an_owner_course_with_no_lineage(
    user, logged_in, course, api
):
    original = course(substance="Ramipril", started=date(2026, 11, 2))
    original.save()
    corrected = call(
        api,
        "post",
        "/api/v1/medications",
        {
            "substance": "Ramipril",
            "strength": 10,
            "unit": "mg",
            "schedule": {"type": "daily", "times": ["08:00"]},
            "started": "2026-11-02",
            "corrects_id": original.pk,
        },
    )
    assert corrected.status_code == 201, corrected.json()
    current = M.Medication._default_manager.get(user=user, valid_until__isnull=True)
    assert current.corrects_id == original.pk

    response = logged_in.post(
        reverse("records:medications_edit", args=[current.pk]),
        {
            "kind": current.kind,
            "substance": current.substance,
            "strength": "20",
            "unit": "mg",
            "route": "",
            "schedule_type": "daily",
            "times": "08:00",
            "started": "2026-11-02",
            "change_date": str(timezone.localdate()),
            "indication": "",
            "practitioner": "",
            "purpose_note": "",
        },
    )
    assert response.status_code == 303, response.content.decode()[:400]

    split = M.Medication._default_manager.get(
        user=user, valid_until__isnull=True, stopped__isnull=True
    )
    assert split.corrects_id is None
    assert split.source == M.Source.OWNER
    assert split.reported_by == ""
    assert M.Medication._default_manager.filter(corrects=original).count() == 1


def test_a_refuted_prn_course_is_not_offered_on_the_quick_dose_page(user, logged_in, course):
    course(substance="Ibuprofen", schedule={"type": "prn"}, verification_status="refuted").save()
    course(
        substance="Paracetamol", schedule={"type": "prn"}, verification_status="suspected"
    ).save()

    page = logged_in.get(reverse("records:quick_dose")).content.decode()

    assert "Ibuprofen" not in page
    assert "Paracetamol" in page


def test_the_ui_delete_messages_are_translated(user, logged_in):
    original = M.Goal._default_manager.create(
        user=user, metric="weight", direction="decrease", target=80
    )
    replacement = M.Goal._default_manager.create(
        user=user, metric="weight", direction="decrease", target=75
    )
    M.apply_correction(original, replacement)

    logged_in.cookies["django_language"] = "sv"

    response = logged_in.post(reverse("records:goals_delete", args=[original.pk]))

    texts = [str(message) for message in get_messages(response.wsgi_request)]
    assert texts == ["En rättelse ersätter posten; ta bort den först."]


def test_the_ui_in_use_delete_message_is_translated(user, logged_in):
    medication = M.Medication._default_manager.create(
        user=user,
        substance="Ramipril",
        schedule={"type": "daily", "times": ["08:00"]},
        started=date(2026, 11, 2),
    )
    slot = datetime(2026, 11, 2, 8, 0, tzinfo=UTC)
    M.Dose._default_manager.create(user=user, medication=medication, at=slot, scheduled_for=slot)
    logged_in.cookies["django_language"] = "sv"

    response = logged_in.post(reverse("records:medications_delete", args=[medication.pk]))

    texts = [str(message) for message in get_messages(response.wsgi_request)]
    assert texts == ["Posten refereras av andra rader; ta bort dem först."]


def test_a_memory_correction_needs_no_kind_of_its_own(user, api):
    original = call(
        api,
        "post",
        "/api/v1/memory",
        {
            "kind": "fact",
            "subject": "training",
            "statement": "Trains four mornings a week.",
            "observed_at": "2026-11-20T09:00:00Z",
        },
    ).json()

    corrected = call(
        api,
        "post",
        "/api/v1/memory",
        {
            "subject": "training",
            "statement": "Trains three mornings a week.",
            "observed_at": "2026-11-21T09:00:00Z",
            "corrects_id": original["id"],
        },
    )

    assert corrected.status_code == 201, corrected.json()
    assert corrected.json()["kind"] == "correction"


def test_deleting_a_course_blocked_by_a_dose_names_the_dose_not_a_correction(user, api, course):
    prescription = course()
    prescription.save()
    day = prescription.started
    slot = datetime.combine(day, time(8, 0), tzinfo=ZoneInfo(settings.TIME_ZONE)).isoformat()
    call(
        api,
        "post",
        "/api/v1/doses",
        {"medication_id": prescription.pk, "at": slot, "scheduled_for": slot, "dose": 1},
    )

    response = call(api, "delete", f"/api/v1/medications/{prescription.pk}")

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "in_use"


def test_deleting_a_row_a_correction_names_is_a_has_corrections(user, api):
    original = call(api, "post", "/api/v1/allergies", {"substance": "Penicillin"}).json()
    call(
        api,
        "post",
        "/api/v1/allergies",
        {"substance": "Penicillin", "corrects_id": original["id"]},
    )

    response = call(api, "delete", f"/api/v1/allergies/{original['id']}")

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "has_corrections"


def test_undoing_a_correction_audits_the_row_it_restored(user, api):
    original = goal(api, target=80).json()
    replacement = goal(api, target=82, corrects_id=original["id"]).json()

    assert call(api, "delete", f"/api/v1/goals/{replacement['id']}").status_code == 204

    assert M.AuditEntry._default_manager.filter(
        user=user, action="update", object_id=str(original["id"]), detail__undone=True
    ).exists()


def test_the_ui_undo_audits_the_row_it_restored(user, logged_in, course):
    original = course(substance="Ramipril")
    original.save()
    correction = M.Medication._default_manager.create(
        user=user,
        substance="Ramipril 10",
        schedule={"type": "daily", "times": ["08:00"]},
        started=date(2026, 11, 2),
        corrects=original,
    )
    original.valid_until = timezone.now()
    original.save(update_fields=["valid_until"])

    deleted = logged_in.post(reverse("records:medications_delete", args=[correction.pk]))

    assert deleted.status_code == 303
    assert M.AuditEntry._default_manager.filter(
        user=user, action="update", object_id=str(original.pk), detail__undone=True
    ).exists()


def test_a_delete_rolls_back_when_its_audit_cannot_be_written(user, api, monkeypatch):
    original = goal(api, target=80).json()
    replacement = goal(api, target=82, corrects_id=original["id"]).json()
    write = Q.audit

    def explode(request, action, kind, object_id="", detail=None):
        if action == "update":
            raise RuntimeError("audit unavailable")
        return write(request, action, kind, object_id, detail)

    unplug_audit(monkeypatch)

    response = call(api, "delete", f"/api/v1/goals/{replacement['id']}")

    assert response.status_code == 500

    assert M.Goal._default_manager.filter(pk=replacement["id"]).exists()
    assert M.Goal._default_manager.get(pk=original["id"]).valid_until is not None


def test_a_ui_delete_rolls_back_when_its_audit_cannot_be_written(
    user, logged_in, course, monkeypatch
):
    original = course(substance="Ramipril")
    original.save()
    correction = M.Medication._default_manager.create(
        user=user,
        substance="Ramipril 10",
        schedule={"type": "daily", "times": ["08:00"]},
        started=date(2026, 11, 2),
        corrects=original,
    )
    original.valid_until = timezone.now()
    original.save(update_fields=["valid_until"])

    def explode(*args, **kwargs):
        raise RuntimeError("audit unavailable")

    monkeypatch.setattr(V, "audit", explode)

    with pytest.raises(RuntimeError):
        logged_in.post(reverse("records:medications_delete", args=[correction.pk]))

    assert M.Medication._default_manager.filter(pk=correction.pk).exists()


def test_a_failed_audit_on_a_plain_delete_is_not_a_correction_clash(user, api, monkeypatch):
    target = goal(api, target=80).json()

    def explode(*args, **kwargs):
        raise IntegrityError("audit unavailable")

    unplug_audit(monkeypatch)

    response = call(api, "delete", f"/api/v1/goals/{target['id']}")

    assert response.status_code == 500
    assert response.json()["error"]["code"] == "internal_error"
    assert M.Goal._default_manager.filter(pk=target["id"]).exists()


def test_a_failed_audit_on_a_plain_ui_delete_is_not_a_correction_clash(
    user, logged_in, course, monkeypatch
):
    target = course(substance="Ramipril")
    target.save()

    def explode(*args, **kwargs):
        raise IntegrityError("audit unavailable")

    monkeypatch.setattr(V, "audit", explode)

    with pytest.raises(IntegrityError):
        logged_in.post(reverse("records:medications_delete", args=[target.pk]))

    assert M.Medication._default_manager.filter(pk=target.pk).exists()


def test_a_failed_audit_on_an_undo_is_not_reported_as_a_clash(user, api, monkeypatch):
    original = goal(api, target=80).json()
    replacement = goal(api, target=82, corrects_id=original["id"]).json()
    write = Q.audit

    def explode(request, action, kind, object_id="", detail=None):
        if action == "update":
            raise IntegrityError("audit unavailable")
        return write(request, action, kind, object_id, detail)

    unplug_audit(monkeypatch)

    response = call(api, "delete", f"/api/v1/goals/{replacement['id']}")

    assert response.status_code == 500
    assert response.json()["error"]["code"] == "internal_error"
    assert M.Goal._default_manager.filter(pk=replacement["id"]).exists()
    assert M.Goal._default_manager.get(pk=original["id"]).valid_until is not None


def test_a_failed_audit_on_a_ui_undo_is_not_reported_as_a_clash(
    user, logged_in, course, monkeypatch
):
    original = course(substance="Ramipril")
    original.save()
    correction = M.Medication._default_manager.create(
        user=user,
        substance="Ramipril 10",
        schedule={"type": "daily", "times": ["08:00"]},
        started=date(2026, 11, 2),
        corrects=original,
    )
    original.valid_until = timezone.now()
    original.save(update_fields=["valid_until"])
    write = V.audit

    def explode(user_, action, kind, object_id="", detail=None):
        if action == "update":
            raise IntegrityError("audit unavailable")
        return write(user_, action, kind, object_id, detail)

    monkeypatch.setattr(V, "audit", explode)

    with pytest.raises(IntegrityError):
        logged_in.post(reverse("records:medications_delete", args=[correction.pk]))

    assert M.Medication._default_manager.filter(pk=correction.pk).exists()
    assert M.Medication._default_manager.get(pk=original.pk).valid_until is not None


def explode(*args, **kwargs):
    raise IntegrityError("audit unavailable")


def unplug_audit(monkeypatch):
    monkeypatch.setattr(Q, "audit", explode)
    for name, module in list(sys.modules.items()):
        if name.startswith("records.api") and hasattr(module, "audit"):
            monkeypatch.setattr(module, "audit", explode, raising=False)


def snapshot(model, user):
    """Every row of one model, as it stands, so a write that lands is visible."""
    return [
        (obj.pk, {field.name: getattr(obj, field.attname) for field in obj._meta.concrete_fields})
        for obj in model._default_manager.filter(user=user)
    ]


def course_id(user):
    return {"medication_id": M.Medication._default_manager.create(user=user).pk}


API_WRITES = {
    "allergies": {
        "model": M.Allergy,
        "create": ("/api/v1/allergies", {"substance": "Peanut"}),
        "edit": ("/api/v1/allergies/{id}", {"note": "rash"}),
    },
    "appointments": {
        "model": M.Appointment,
        "create": ("/api/v1/appointments", {"at": "2026-11-20T08:00:00Z"}),
        "edit": ("/api/v1/appointments/{id}", {"outcome_note": "fine"}),
    },
    "checkins": {
        "model": M.Checkin,
        "create": ("/api/v1/checkins", {"energy": 3}),
        "edit": ("/api/v1/checkins/{id}", {"mood": 4}),
    },
    "conditions": {
        "model": M.Condition,
        "create": ("/api/v1/conditions", {"name": "Asthma"}),
        "edit": ("/api/v1/conditions/{id}", {"note": "worse in winter"}),
    },
    "doses": {
        "model": M.Dose,
        "make": course_id,
        "create": ("/api/v1/doses", {"at": "2026-11-20T08:00:00Z", "status": "taken"}),
        "edit": ("/api/v1/doses/{id}", {"reason": "with breakfast"}),
    },
    "events": {
        "model": M.Event,
        "create": ("/api/v1/events", {"kind": "travel", "start": "2026-11-02"}),
        "edit": ("/api/v1/events/{id}", {"note": "late"}),
    },
    "goals": {
        "model": M.Goal,
        "create": (
            "/api/v1/goals",
            {"metric": "body_weight", "direction": "decrease", "target": 90},
        ),
        "edit": ("/api/v1/goals/{id}", {"target": 89.5}),
    },
    "injuries": {
        "model": M.Injury,
        "create": ("/api/v1/injuries", {"area": "knee"}),
        "edit": ("/api/v1/injuries/{id}", {"rehab": "physio"}),
    },
    "measurements": {
        "model": M.Measurement,
        "create": ("/api/v1/measurements", {"metric": "body_weight", "value": 90}),
        "edit": ("/api/v1/measurements/{id}", {"note": "retaken"}),
    },
    "medications": {
        "model": M.Medication,
        "create": ("/api/v1/medications", {"substance": "Ramipril", "started": "2026-11-01"}),
        "edit": ("/api/v1/medications/{id}", {"indication": "BP"}),
    },
    "memory": {
        "model": M.MemoryEntry,
        "create": (
            "/api/v1/memory",
            {
                "kind": "fact",
                "subject": "training",
                "statement": "Mornings.",
                "observed_at": "2026-11-20T08:00:00Z",
            },
        ),
        "edit": ("/api/v1/memory/{id}", {"statement": "Mornings only."}),
    },
    "notes": {
        "model": M.Note,
        "create": ("/api/v1/notes", {"body": "sentinel"}),
        "edit": ("/api/v1/notes/{id}", {"body": "changed"}),
    },
    "programs": {
        "model": M.Program,
        "create": ("/api/v1/programs", {"name": "Base block"}),
        "edit": ("/api/v1/programs/{id}", {"phase": "peak"}),
    },
    "symptoms": {
        "model": M.Symptom,
        "create": ("/api/v1/symptoms", {"name": "Headache"}),
        "edit": ("/api/v1/symptoms/{id}", {"severity": 4}),
    },
    "vaccinations": {
        "model": M.Vaccination,
        "create": ("/api/v1/vaccinations", {"vaccine": "Influenza"}),
        "edit": ("/api/v1/vaccinations/{id}", {"lot": "AB123"}),
    },
    "environment": {
        "model": M.Environment,
        "edit": ("/api/v1/environment", {"gym_access": "full"}),
    },
    "state": {
        "model": M.DomainState,
        "edit": ("/api/v1/state/goals", {"state": "none"}),
        "verb": "put",
    },
}


@pytest.mark.parametrize("name", list(API_WRITES), ids=list(API_WRITES))
def test_an_api_create_rolls_back_when_its_audit_cannot_be_written(name, user, api, monkeypatch):
    row = API_WRITES[name]
    if "create" not in row:
        pytest.skip("this collection has no create door")
    body = {**row.get("make", lambda user: {})(user), **row["create"][1]}
    before = snapshot(row["model"], user)

    unplug_audit(monkeypatch)

    response = call(api, "post", row["create"][0], body)

    assert response.status_code == 500
    assert snapshot(row["model"], user) == before


@pytest.mark.parametrize("name", list(API_WRITES), ids=list(API_WRITES))
def test_an_api_edit_rolls_back_when_its_audit_cannot_be_written(name, user, api, monkeypatch):
    row = API_WRITES[name]
    made = row.get("make", lambda user: {})(user)
    if "create" in row:
        created = call(api, "post", row["create"][0], {**made, **row["create"][1]})
        assert created.status_code == 201, created.json()
        url = row["edit"][0].format(id=created.json()["id"])
    else:
        url = row["edit"][0]
    before = snapshot(row["model"], user)

    unplug_audit(monkeypatch)

    response = call(api, row.get("verb", "patch"), url, row["edit"][1])

    assert response.status_code == 500
    assert snapshot(row["model"], user) == before


UI_CREATES = [
    (
        "records:allergies_new",
        M.Allergy,
        {},
        {
            "substance": "Peanut",
            "type": "allergy",
            "reaction": "rash",
            "severity": "mild",
            "criticality": "low",
            "note": "",
            "verification_status": "confirmed",
        },
    ),
    (
        "records:labs_new",
        M.Lab,
        {},
        {
            "panel": "Metabolic",
            "collected_at": "2026-11-20T08:00",
            "lab_name": "Example lab",
            "fasting": "true",
            "analyte-TOTAL_FORMS": "2",
            "analyte-INITIAL_FORMS": "0",
            "analyte-MIN_NUM_FORMS": "0",
            "analyte-MAX_NUM_FORMS": "1000",
            "analyte-0-analyte": "Glucose",
            "analyte-0-value": "5.2",
            "analyte-0-unit": "mmol/L",
            "analyte-1-analyte": "HbA1c",
            "analyte-1-value": "38",
            "analyte-1-unit": "mmol/mol",
        },
    ),
    (
        "records:memory_new",
        M.MemoryEntry,
        {},
        {
            "kind": "fact",
            "subject": "training",
            "statement": "Mornings.",
            "observed_at": "2026-11-20T08:00",
            "importance": "3",
        },
    ),
    ("records:programs_new", M.Program, {}, {"name": "Base block"}),
    (
        "records:quick_symptom",
        M.Symptom,
        {},
        {
            "name": "Headache",
            "severity": "3",
            "side": "na",
            "onset_at": "2026-11-20T08:00",
        },
    ),
    (
        "records:promote_symptom",
        M.Condition,
        {"symptom": {"name": "Migraine", "onset_at": timezone.now()}, "target": "condition"},
        {
            "name": "Migraine",
            "since": "2026-11-20",
            "since_precision": "day",
            "status": "active",
            "verification_status": "confirmed",
        },
    ),
]


def _dose_form(user, logged_in):
    course = M.Medication._default_manager.create(user=user)
    return (
        reverse("records:quick_dose"),
        {"medication_id": course.pk, "status": "taken"},
        M.Dose,
    )


def _correction_form(user, logged_in):
    # Both timestamps follow the clock: a correction may not be observed before the claim
    # it corrects, so a fixed date here stops being a valid correction once it passes.
    observed = timezone.localtime().replace(second=0, microsecond=0)
    entry = M.MemoryEntry._default_manager.create(
        user=user,
        kind="fact",
        subject="training",
        statement="Mornings.",
        observed_at=observed - timedelta(days=1),
    )
    return (
        reverse("records:memory_correct", args=[entry.pk]),
        {
            "subject": "training",
            "statement": "Trains three mornings a week.",
            "observed_at": observed.strftime("%Y-%m-%dT%H:%M"),
            "importance": "3",
            "source_ref": "",
            "tags": "",
        },
        M.MemoryEntry,
    )


def _revoke_form(user, logged_in):
    token, _ = M.ApiToken.issue(user, "health-mcp")
    return reverse("records:token_revoke", args=[token.pk]), {}, M.ApiToken


def _delete_token_form(user, logged_in):
    token, _ = M.ApiToken.issue(user, "health-mcp")
    token.revoke()
    return reverse("records:token_delete", args=[token.pk]), {}, M.ApiToken


def _domain_setting_form(user, logged_in):
    return (
        reverse("records:domain_setting", args=["goals"]),
        {"enabled": "off"},
        M.DomainSetting,
    )


UI_WRITES = {
    "dose": _dose_form,
    "domain setting": _domain_setting_form,
    "correction": _correction_form,
    "token revoke": _revoke_form,
    "token delete": _delete_token_form,
}


@pytest.mark.parametrize("name", list(UI_WRITES), ids=list(UI_WRITES))
def test_a_ui_write_rolls_back_when_its_audit_cannot_be_written(name, user, logged_in, monkeypatch):
    url, body, model = UI_WRITES[name](user, logged_in)
    before = snapshot(model, user)

    monkeypatch.setattr(V, "audit", explode)

    with pytest.raises(IntegrityError):
        logged_in.post(url, body)

    assert snapshot(model, user) == before


@pytest.mark.parametrize(("url_name", "model", "made", "body"), UI_CREATES)
def test_a_ui_create_rolls_back_when_its_audit_cannot_be_written(
    url_name, model, made, body, user, logged_in, monkeypatch
):
    args = []
    if made:
        args = [M.Symptom._default_manager.create(user=user, **made["symptom"]).pk, made["target"]]

    def explode(*args, **kwargs):
        raise IntegrityError("audit unavailable")

    monkeypatch.setattr(V, "audit", explode)

    with pytest.raises(IntegrityError):
        logged_in.post(reverse(url_name, args=args), body)

    assert not model._default_manager.exists()


# Measurements are left out: its edit door reads inside its own transaction, so the refusal
# rolls that read back as well and nothing of the simulated race survives to assert on.
CORRECTABLE_EDITS = (
    "allergies",
    "conditions",
    "doses",
    "goals",
    "injuries",
    "medications",
    "programs",
    "vaccinations",
)


def land_after_the_read(monkeypatch, model, **column):
    """A second writer sets one column on the row a door just read, before that door writes."""
    landed = []

    def wrap(module):
        read = module.fetch

        def fetch(*args, **kwargs):
            obj = read(*args, **kwargs)
            if not landed and isinstance(obj, model):
                model._default_manager.filter(pk=obj.pk).update(**column)
                landed.append(obj.pk)
            return obj

        monkeypatch.setattr(module, "fetch", fetch)

    for name, module in list(sys.modules.items()):
        if name.startswith("records.api.routers") and hasattr(module, "fetch"):
            wrap(module)


@pytest.mark.parametrize("name", CORRECTABLE_EDITS)
def test_a_correction_that_lands_after_the_read_refuses_the_edit(name, user, api, monkeypatch):
    row = API_WRITES[name]
    made = row.get("make", lambda user: {})(user)
    created = call(api, "post", row["create"][0], {**made, **row["create"][1]})
    assert created.status_code == 201, created.json()
    model, pk = row["model"], created.json()["id"]
    url = row["edit"][0].format(id=pk)

    land_after_the_read(monkeypatch, model, valid_until=timezone.now())

    response = call(api, "patch", url, row["edit"][1])

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"
    fresh = model._default_manager.get(pk=pk)
    assert fresh.valid_until is not None
    field, value = next(iter(row["edit"][1].items()))
    assert getattr(fresh, field) != value


@pytest.mark.parametrize("verb", ["patch", "delete"])
def test_a_lock_that_lands_after_the_read_refuses_the_memory_write(verb, user, api, monkeypatch):
    created = call(
        api,
        "post",
        "/api/v1/memory",
        {
            "kind": "fact",
            "subject": "training",
            "statement": "Mornings.",
            "observed_at": "2026-11-20T08:00:00Z",
        },
    ).json()

    land_after_the_read(monkeypatch, M.MemoryEntry, locked=True)

    body = {"statement": "Mornings only."} if verb == "patch" else None
    response = call(api, verb, f"/api/v1/memory/{created['id']}", body)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "locked"
    fresh = M.MemoryEntry._default_manager.get(pk=created["id"])
    assert (fresh.statement, fresh.locked) == ("Mornings.", True)


def test_a_lock_that_lands_after_the_read_refuses_a_correction(user, api, monkeypatch):
    created = call(
        api,
        "post",
        "/api/v1/memory",
        {
            "kind": "fact",
            "subject": "training",
            "statement": "Mornings.",
            "observed_at": "2026-11-20T08:00:00Z",
        },
    ).json()

    land_after_the_read(monkeypatch, M.MemoryEntry, locked=True)

    response = call(
        api,
        "post",
        "/api/v1/memory",
        {
            "kind": "correction",
            "subject": "training",
            "statement": "Mornings only.",
            "observed_at": "2026-11-21T08:00:00Z",
            "corrects_id": created["id"],
        },
    )

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "locked"
    assert error["details"] == ["corrects_id"]
    assert not M.MemoryEntry._default_manager.filter(corrects_id=created["id"]).exists()


def appointment(client, **body):
    return call(client, "post", "/api/v1/appointments", body)


def test_an_appointment_is_corrected_by_a_row_that_names_it(user, api):
    first = appointment(api, at="2026-12-15T10:00:00Z").json()
    M.Appointment._default_manager.filter(pk=first["id"]).update(status="attended")

    second = appointment(api, at="2026-12-15T14:00:00Z", corrects_id=first["id"])

    assert second.status_code == 201, second.json()
    corrected = second.json()
    assert corrected["corrects_id"] == first["id"]
    assert corrected["status"] == "attended"
    listed = call(api, "get", "/api/v1/appointments?start=2026-12-01&end=2026-12-31").json()
    assert [item["id"] for item in listed["items"]] == [corrected["id"]]
    superseded = call(api, "get", f"/api/v1/appointments/{first['id']}").json()
    assert superseded["valid_until"] is not None


def test_a_superseded_appointment_refuses_an_edit_and_leaves_the_dashboard(user, api):
    first_at = timezone.now() + timedelta(days=1)
    second_at = first_at + timedelta(hours=4)
    first = appointment(api, at=first_at.isoformat()).json()
    second = appointment(api, at=second_at.isoformat(), corrects_id=first["id"]).json()

    refused = call(api, "patch", f"/api/v1/appointments/{first['id']}", {"reason": "checkup"})
    assert refused.status_code == 422
    assert refused.json()["error"]["message"] == "This row has already been corrected."
    assert [row.pk for row in M.upcoming_appointments(user)] == [second["id"]]


def test_the_owner_cannot_edit_a_superseded_appointment(user, api, logged_in):
    first = appointment(api, at="2026-12-15T10:00:00Z").json()
    appointment(api, at="2026-12-15T14:00:00Z", corrects_id=first["id"])

    response = logged_in.post(
        reverse("records:appointments_edit", args=[first["id"]]), {"reason": "checkup"}
    )

    assert response.status_code == 303
    assert response.headers["Location"].endswith(f"/appointments/{first['id']}")
    assert M.Appointment._default_manager.get(pk=first["id"]).reason == ""


def test_a_correction_of_an_appointment_carries_its_day_or_its_time(user, api):
    first = appointment(api, on="2026-12-15").json()

    second = appointment(api, at="2026-12-16T09:00:00Z", corrects_id=first["id"])

    assert second.status_code == 201, second.json()
    assert (second.json()["on"], second.json()["at"].startswith("2026-12-16T09:00:00")) == (
        None,
        True,
    )
