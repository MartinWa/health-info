"""Provenance: a client transcription lands unconfirmed, and only the owner confirms it."""

import json
from datetime import date, datetime, time
from zoneinfo import ZoneInfo

import pytest
from django.conf import settings
from django.urls import reverse
from django.utils import timezone

from records import models as M
from records import schedule as S
from records import summary as SUM
from records import views as V
from records.api import schemas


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


def test_a_confirmed_course_still_schedules(user, known_since):
    schedule = {"type": "daily", "times": ["08:00"]}
    course = M.Medication._default_manager.create(
        user=user, substance="Ramipril", schedule=schedule, started=date(2026, 11, 2)
    )
    known_since(course)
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


def test_a_refuted_course_keeps_its_logged_doses_out_of_adherence(user, api, course):
    prescription = course(substance="Ramipril")
    prescription.save()
    day = prescription.started
    slot = datetime.combine(day, time(8, 0), tzinfo=ZoneInfo(settings.TIME_ZONE)).isoformat()
    logged = call(
        api,
        "post",
        "/api/v1/doses",
        {"medication_id": prescription.pk, "at": slot, "scheduled_for": slot, "dose": 1},
    )
    assert logged.status_code == 201, logged.json()

    M.Medication._default_manager.filter(pk=prescription.pk).update(verification_status="refuted")

    counts = call(api, "get", f"/api/v1/adherence?start={day}&end={day}").json()
    assert (counts["expected"], counts["taken"], counts["skipped"]) == (0, 0, 0)
    assert [(row["expected"], row["taken"]) for row in counts["days"]] == [(0, 0)]


@pytest.mark.parametrize(
    ("slug", "body"),
    [
        ("allergies", {"substance": "Penicillin"}),
        ("conditions", {"name": "Asthma"}),
        ("injuries", {"area": "knee"}),
        ("vaccinations", {"vaccine": "Influenza"}),
    ],
)
def test_a_refuted_row_leaves_its_domain_count_and_state(slug, body, user, api, logged_in):
    created = call(api, "post", f"/api/v1/{slug}", body).json()
    review = logged_in.post(
        reverse("records:memory_review"), {"kind": slug, "action": "dismiss", "id": created["id"]}
    )
    assert review.status_code == 303

    line = next(row for row in SUM.domain_lines(user) if row["domain"] == slug)
    assert line["state"] == "unknown"
    assert line["summary"].startswith("0 ")


def test_a_refuted_allergy_is_still_listed_with_its_flag(user, api, logged_in):
    created = call(api, "post", "/api/v1/allergies", {"substance": "Penicillin"}).json()
    logged_in.post(
        reverse("records:memory_review"),
        {"kind": "allergies", "action": "dismiss", "id": created["id"]},
    )

    block = api.get("/api/v1/summary").json()["summary"]["constraints"]["allergies"]

    assert block["state"] == "unknown"
    assert [item["verification_status"] for item in block["items"]] == ["refuted"]


def test_a_suspected_or_unconfirmed_course_still_schedules(user, course, known_since):
    for status in ("suspected", "unconfirmed"):
        suspected = course(substance=f"Course {status}", verification_status=status)
        suspected.save()
        known_since(suspected)
    day = date(2026, 11, 2)

    assert len(S.planned_slots(user, day, day)) == 2


def test_a_refuted_course_leaves_the_regimen_page(user, logged_in, course):
    course(substance="Candesartan", verification_status="refuted").save()

    page = logged_in.get(reverse("records:regimen")).content.decode()

    assert "Candesartan" not in page


def test_the_health_counts_read_a_dismissed_row_as_absent(user, api, logged_in):
    created = call(api, "post", "/api/v1/allergies", {"substance": "Penicillin"}).json()
    logged_in.post(
        reverse("records:memory_review"),
        {"kind": "allergies", "action": "dismiss", "id": created["id"]},
    )

    counts = api.get("/api/v1/health").json()["counts"]

    assert counts["allergies"] == 0


def test_the_health_counts_read_a_dismissed_courses_doses_as_absent(user, api, course):
    prescription = course(substance="Ramipril")
    prescription.save()
    day = prescription.started
    slot = datetime.combine(day, time(8, 0), tzinfo=ZoneInfo(settings.TIME_ZONE)).isoformat()
    call(
        api,
        "post",
        "/api/v1/doses",
        {"medication_id": prescription.pk, "at": slot, "scheduled_for": slot, "dose": 1},
    )
    M.Medication._default_manager.filter(pk=prescription.pk).update(verification_status="refuted")

    counts = api.get("/api/v1/health").json()["counts"]

    assert (counts["medications"], counts["doses"]) == (0, 0)


def test_a_dismissed_course_takes_its_dose_out_of_recent_activity(user, api, course):
    prescription = course(substance="Ramipril")
    prescription.save()
    day = prescription.started
    slot = datetime.combine(day, time(8, 0), tzinfo=ZoneInfo(settings.TIME_ZONE)).isoformat()
    call(
        api,
        "post",
        "/api/v1/doses",
        {"medication_id": prescription.pk, "at": slot, "scheduled_for": slot, "dose": 1},
    )

    M.Medication._default_manager.filter(pk=prescription.pk).update(verification_status="refuted")

    assert [item["kind"] for item in SUM.recent_activity(user)] == []


def test_a_client_edit_keeps_a_dismissed_allergy_dismissed(user, api, logged_in):
    created = call(api, "post", "/api/v1/allergies", {"substance": "Peanut"}).json()
    logged_in.post(
        reverse("records:memory_review"),
        {"kind": "allergies", "action": "dismiss", "id": created["id"]},
    )

    edited = call(api, "patch", f"/api/v1/allergies/{created['id']}", {"note": "rash"})

    assert edited.status_code == 200
    assert edited.json()["verification_status"] == "refuted"
    assert api.get("/api/v1/health").json()["counts"]["allergies"] == 0


def test_a_client_edit_keeps_a_dismissed_course_off_the_checklist(user, api, course):
    prescription = course(substance="Ramipril")
    prescription.save()
    M.Medication._default_manager.filter(pk=prescription.pk).update(verification_status="refuted")

    edited = call(api, "patch", f"/api/v1/medications/{prescription.pk}", {"indication": "BP"})

    assert edited.status_code == 200
    assert edited.json()["verification_status"] == "refuted"
    assert S.planned_slots(user, prescription.started, prescription.started) == []


@pytest.mark.parametrize("slug", sorted(V.REVIEW_KINDS))
def test_every_reviewed_collection_offers_the_verified_field(slug):
    assert "verification_status" in V.RESOURCES[slug]["form"].base_fields


def test_the_verified_field_undoes_a_dismissal(user, logged_in, course, known_since):
    prescription = course(substance="Ramipril")
    prescription.save()
    known_since(prescription)
    M.Medication._default_manager.filter(pk=prescription.pk).update(verification_status="refuted")

    response = logged_in.post(
        reverse("records:medications_edit", args=[prescription.pk]),
        {
            "kind": "medication",
            "substance": "Ramipril",
            "strength": "",
            "unit": "mg",
            "route": "oral",
            "schedule_type": "daily",
            "times": "08:00",
            "started": prescription.started.isoformat(),
            "with_food": "",
            "verification_status": "confirmed",
        },
    )

    assert response.status_code == 303, response.content.decode()[:400]
    prescription.refresh_from_db()
    assert prescription.verification_status == "confirmed"
    assert S.planned_slots(user, prescription.started, prescription.started)


DISMISSED_EDITS = [
    ("allergies", {"substance": "Peanut"}, {"note": "rash"}),
    ("conditions", {"name": "Asthma"}, {"note": "worse in winter"}),
    ("injuries", {"area": "knee"}, {"rehab": "physio"}),
    ("medications", {"substance": "Ramipril", "started": "2026-11-02"}, {"indication": "BP"}),
    ("vaccinations", {"vaccine": "Influenza"}, {"lot": "AB123"}),
]


def dismiss(client, slug, pk):
    return client.post(
        reverse("records:memory_review"), {"kind": slug, "action": "dismiss", "id": pk}
    )


def review_rows(client):
    page = client.get(reverse("records:memory_review")).content.decode()
    return [
        (chunk.split('"')[0], chunk.split('name="id" value="')[1].split('"')[0])
        for chunk in page.split('name="kind" value="')[1:]
    ]


@pytest.mark.parametrize(("slug", "body", "edit"), DISMISSED_EDITS)
def test_a_client_edit_never_undoes_a_dismissal(slug, body, edit, user, api, logged_in):
    created = call(api, "post", f"/api/v1/{slug}", body).json()
    dismiss(logged_in, slug, created["id"])

    edited = call(api, "patch", f"/api/v1/{slug}/{created['id']}", edit)

    assert edited.status_code == 200, edited.json()
    assert edited.json()["verification_status"] == "refuted"
    assert api.get("/api/v1/health").json()["counts"][slug] == 0


@pytest.mark.parametrize(("slug", "body", "edit"), DISMISSED_EDITS)
def test_an_edit_to_a_dismissed_row_comes_back_to_the_review(
    slug, body, edit, user, api, logged_in
):
    created = call(api, "post", f"/api/v1/{slug}", body).json()
    dismiss(logged_in, slug, created["id"])
    assert (slug, str(created["id"])) not in review_rows(logged_in)

    call(api, "patch", f"/api/v1/{slug}/{created['id']}", edit)

    assert (slug, str(created["id"])) in review_rows(logged_in)


def test_a_dismissed_row_a_client_edited_says_so(user, api, logged_in):
    created = call(api, "post", "/api/v1/allergies", {"substance": "Peanut"}).json()
    dismiss(logged_in, "allergies", created["id"])

    call(api, "patch", f"/api/v1/allergies/{created['id']}", {"reaction": "swelling"})

    page = logged_in.get(reverse("records:memory_review")).content.decode()
    assert "Edited after you dismissed it" in page

    dashboard = logged_in.get(reverse("records:dashboard")).content.decode()
    assert "Edited after you dismissed it" in dashboard


def test_a_dismissed_row_nobody_edited_stays_out_of_the_review(user, api, logged_in):
    created = call(api, "post", "/api/v1/allergies", {"substance": "Peanut"}).json()
    dismiss(logged_in, "allergies", created["id"])

    assert review_rows(logged_in) == []


def test_the_review_can_still_confirm_a_dismissed_row_a_client_edited(user, api, logged_in):
    created = call(api, "post", "/api/v1/allergies", {"substance": "Peanut"}).json()
    dismiss(logged_in, "allergies", created["id"])
    call(api, "patch", f"/api/v1/allergies/{created['id']}", {"reaction": "swelling"})

    confirmed = logged_in.post(
        reverse("records:memory_review"),
        {"kind": "allergies", "action": "confirm", "id": created["id"]},
    )

    assert confirmed.status_code == 303
    assert M.Allergy._default_manager.get(pk=created["id"]).verification_status == "confirmed"


def test_a_correction_of_a_dismissed_row_is_refused(user, api, logged_in):
    created = call(api, "post", "/api/v1/allergies", {"substance": "Peanut"}).json()
    dismiss(logged_in, "allergies", created["id"])

    refused = call(
        api, "post", "/api/v1/allergies", {"substance": "Shellfish", "corrects_id": created["id"]}
    )

    assert refused.status_code == 422
    assert refused.json()["error"]["code"] == "validation_error"
    row = M.Allergy._default_manager.get(pk=created["id"])
    assert (row.verification_status, row.valid_until) == ("refuted", None)


def test_the_owners_own_edit_does_not_put_a_dismissed_row_back_in_the_review(
    user, api, logged_in, course
):
    prescription = course(substance="Ramipril")
    prescription.save()
    M.Medication._default_manager.filter(pk=prescription.pk).update(
        verification_status="unconfirmed"
    )
    dismiss(logged_in, "medications", prescription.pk)
    assert review_rows(logged_in) == []

    edited = logged_in.post(
        reverse("records:medications_edit", args=[prescription.pk]),
        {
            "kind": "medication",
            "substance": "Ramipril",
            "strength": "",
            "unit": "mg",
            "route": "oral",
            "schedule_type": "daily",
            "times": "08:00",
            "started": prescription.started.isoformat(),
            "with_food": "",
            "indication": "BP",
            "verification_status": "refuted",
        },
    )

    assert edited.status_code == 303
    assert review_rows(logged_in) == []


DAILY = {"type": "daily", "times": ["08:00"]}


def test_a_split_dismissed_course_watches_for_edits_to_its_replacement(user, api, logged_in):
    first = call(
        api,
        "post",
        "/api/v1/medications",
        {"substance": "Ramipril", "started": "2026-11-01", "schedule": DAILY},
    ).json()
    dismiss(logged_in, "medications", first["id"])

    split = logged_in.post(
        reverse("records:medications_edit", args=[first["id"]]),
        {
            "kind": "medication",
            "substance": "Ramipril",
            "strength": "10",
            "unit": "mg",
            "route": "oral",
            "schedule_type": "daily",
            "times": "08:00",
            "started": "2026-11-01",
            "with_food": "",
            "change_date": "2026-11-05",
            "verification_status": "refuted",
        },
    )

    assert split.status_code == 303, split.content.decode()[:400]
    replacement = M.Medication._default_manager.exclude(pk=first["id"]).get()
    assert replacement.verification_status == "refuted"
    assert review_rows(logged_in) == []

    call(api, "patch", f"/api/v1/medications/{replacement.pk}", {"indication": "BP"})

    assert ("medications", str(replacement.pk)) in review_rows(logged_in)


DROPPED_VALUES = [
    ("conditions", {"name": "Asthma"}, "severity", "chronic"),
    ("allergies", {"substance": "Penicillin"}, "criticality", "unknown"),
    ("injuries", {"area": "knee"}, "status", "healing"),
    ("vaccinations", {"vaccine": "Influenza"}, "status", "partial"),
    ("medications", {"substance": "Ramipril", "started": "2026-11-01"}, "unit", "bogus"),
]


@pytest.mark.parametrize(("slug", "body", "field", "value"), DROPPED_VALUES)
def test_a_row_holding_a_value_the_registries_dropped_can_still_be_confirmed(
    slug, body, field, value, user, api, logged_in
):
    created = call(api, "post", f"/api/v1/{slug}", body).json()
    model = V.REVIEW_KINDS[slug][0]
    model._default_manager.filter(pk=created["id"]).update(**{field: value})

    confirmed = logged_in.post(
        reverse("records:memory_review"),
        {"kind": slug, "action": "confirm", "id": created["id"]},
    )

    assert confirmed.status_code == 303
    assert model._default_manager.get(pk=created["id"]).verification_status == "confirmed"


def test_confirming_a_dismissed_course_runs_the_overlap_rule(user, api, logged_in, known_since):
    first = call(
        api,
        "post",
        "/api/v1/medications",
        {"substance": "Ramipril", "started": "2026-11-01", "schedule": DAILY},
    ).json()
    dismiss(logged_in, "medications", first["id"])
    second = call(
        api,
        "post",
        "/api/v1/medications",
        {"substance": "Ramipril", "started": "2026-11-02", "schedule": DAILY},
    ).json()

    confirmed = logged_in.post(
        reverse("records:memory_review"),
        {"kind": "medications", "action": "confirm", "id": first["id"]},
    )

    assert confirmed.status_code == 303
    assert M.Medication._default_manager.get(pk=first["id"]).verification_status == "refuted"
    known_since(M.Medication._default_manager.get(pk=second["id"]), date(2026, 11, 2))
    assert len(S.expected_doses_for_user(user, date(2026, 11, 3), date(2026, 11, 3))) == 1


@pytest.mark.parametrize(
    "change", [{}, {"change_date": "2026-11-05", "strength": "10"}], ids=["edit", "split"]
)
def test_a_dismissed_course_still_takes_an_edit_beside_a_later_one(change, user, api, logged_in):
    first = call(
        api,
        "post",
        "/api/v1/medications",
        {"substance": "Ramipril", "started": "2026-11-01", "schedule": DAILY},
    ).json()
    dismiss(logged_in, "medications", first["id"])
    call(
        api,
        "post",
        "/api/v1/medications",
        {"substance": "Ramipril", "started": "2026-11-02", "schedule": DAILY},
    )

    edited = logged_in.post(
        reverse("records:medications_edit", args=[first["id"]]),
        {
            "kind": "medication",
            "substance": "Ramipril",
            "strength": "",
            "unit": "mg",
            "route": "oral",
            "schedule_type": "daily",
            "times": "08:00",
            "started": "2026-11-01",
            "with_food": "",
            "indication": "BP",
            "verification_status": "refuted",
            **change,
        },
    )

    assert edited.status_code == 303, edited.content.decode()[:400]
    courses = M.Medication._default_manager.filter(user=user)
    # the dismissed course, the later one, and one more when the edit split the course in two
    assert courses.count() == 2 + ("change_date" in change)
    assert courses.get(pk=first["id"]).verification_status == "refuted"


def test_a_dismissal_entered_on_the_edit_form_still_watches_for_later_edits(user, api, logged_in):
    created = call(api, "post", "/api/v1/allergies", {"substance": "Peanut"}).json()

    saved = logged_in.post(
        reverse("records:allergies_edit", args=[created["id"]]),
        {
            "substance": "Peanut",
            "type": "allergy",
            "reaction": "rash",
            "severity": "mild",
            "criticality": "low",
            "note": "",
            "verification_status": "refuted",
        },
    )

    assert saved.status_code == 303
    assert M.Allergy._default_manager.get(pk=created["id"]).verification_status == "refuted"
    assert review_rows(logged_in) == []

    call(api, "patch", f"/api/v1/allergies/{created['id']}", {"reaction": "swelling"})

    assert ("allergies", str(created["id"])) in review_rows(logged_in)


def test_a_client_patch_that_changes_nothing_does_not_reopen_a_dismissed_row(user, api, logged_in):
    created = call(api, "post", "/api/v1/allergies", {"substance": "Peanut"}).json()
    dismiss(logged_in, "allergies", created["id"])

    assert call(api, "patch", f"/api/v1/allergies/{created['id']}", {}).status_code == 200
    unchanged = call(api, "patch", f"/api/v1/allergies/{created['id']}", {"note": ""})

    assert unchanged.status_code == 200
    assert review_rows(logged_in) == []


def test_a_dismissed_course_can_be_edited_while_a_later_course_covers_the_same_days(
    user, api, logged_in
):
    first = call(
        api,
        "post",
        "/api/v1/medications",
        {"substance": "Ramipril", "started": "2026-11-01", "schedule": DAILY},
    ).json()
    dismiss(logged_in, "medications", first["id"])
    call(
        api,
        "post",
        "/api/v1/medications",
        {"substance": "Ramipril", "started": "2026-11-02", "schedule": DAILY},
    )

    edited = call(api, "patch", f"/api/v1/medications/{first['id']}", {"indication": "BP"})

    assert edited.status_code == 200, edited.json()
    assert edited.json()["verification_status"] == "refuted"


def test_a_client_patch_that_changes_nothing_leaves_a_confirmed_row_confirmed(user, api, logged_in):
    created = call(api, "post", "/api/v1/allergies", {"substance": "Peanut"}).json()
    M.Allergy._default_manager.filter(pk=created["id"]).update(verification_status="confirmed")

    unchanged = call(api, "patch", f"/api/v1/allergies/{created['id']}", {})

    assert unchanged.status_code == 200
    assert unchanged.json()["verification_status"] == "confirmed"
    assert review_rows(logged_in) == []


def test_a_client_edit_that_only_moves_the_practitioner_reopens_a_dismissed_row(
    user, api, logged_in
):
    practitioner = M.Practitioner._default_manager.create(user=user, name="Dr Who")
    created = call(api, "post", "/api/v1/conditions", {"name": "Asthma"}).json()
    dismiss(logged_in, "conditions", created["id"])
    assert review_rows(logged_in) == []

    edited = call(
        api, "patch", f"/api/v1/conditions/{created['id']}", {"practitioner_id": practitioner.pk}
    )

    assert edited.status_code == 200, edited.json()
    assert ("conditions", str(created["id"])) in review_rows(logged_in)


def test_a_row_created_already_dismissed_still_watches_for_later_edits(user, api, logged_in):
    saved = logged_in.post(
        reverse("records:allergies_new"),
        {
            "substance": "Peanut",
            "type": "allergy",
            "reaction": "rash",
            "severity": "mild",
            "criticality": "low",
            "note": "",
            "verification_status": "refuted",
        },
    )
    assert saved.status_code == 303
    created = M.Allergy._default_manager.get()
    assert created.verification_status == "refuted"

    call(api, "patch", f"/api/v1/allergies/{created.pk}", {"reaction": "swelling"})

    assert ("allergies", str(created.pk)) in review_rows(logged_in)


PATCHED_ON_A_CONFIRMED_ROW = {
    "allergies": (
        {"substance": "Penicillin"},
        {
            "substance": "Shellfish",
            "type": "intolerance",
            "reaction": "swelling",
            "severity": "severe",
            "criticality": "high",
            "note": "carries an epipen",
        },
    ),
    "conditions": (
        {"name": "Asthma"},
        {
            "name": "Eczema",
            "code": "J45",
            "since": "2025-01-01",
            "since_precision": "month",
            "status": "managed",
            "severity": "moderate",
            "abatement": "summer",
            "note": "worse in winter",
            "practitioner_id": "the practitioner",
        },
    ),
    "injuries": (
        {"area": "knee"},
        {
            "area": "shoulder",
            "side": "left",
            "since": "2025-01-01",
            "since_precision": "month",
            "status": "recovering",
            "mechanism": "fall",
            "rehab": "physio",
            "limits": [{"pattern": "squat", "kind": "avoid"}],
        },
    ),
    "medications": (
        {"substance": "Ramipril", "started": "2026-11-01", "schedule": DAILY},
        {
            "kind": "supplement",
            "substance": "Magnesium",
            "strength": "10.00",
            "unit": "g",
            "route": "oral",
            "schedule": {"type": "daily", "times": ["20:00"]},
            "started": "2026-11-02",
            "stopped": "2026-11-20",
            "indication": "BP",
            "practitioner_id": "the practitioner",
            "purpose_note": "training",
        },
    ),
    "vaccinations": (
        {"vaccine": "Influenza"},
        {
            "vaccine": "Tetanus",
            "status": "declined",
            "dose_number": 2,
            "lot": "AB123",
            "at": "2025-01-01",
            "site": "left deltoid",
            "note": "booster due 2030",
        },
    ),
}

PATCH_SCHEMAS = {
    "allergies": schemas.AllergyPatch,
    "conditions": schemas.ConditionPatch,
    "injuries": schemas.InjuryPatch,
    "medications": schemas.MedicationPatch,
    "vaccinations": schemas.VaccinationPatch,
}


def confirmed(api, slug, body):
    created = call(api, "post", f"/api/v1/{slug}", body).json()
    V.REVIEW_KINDS[slug][0]._default_manager.filter(pk=created["id"]).update(
        verification_status="confirmed", source="owner"
    )
    return created["id"]


def test_the_confirmed_row_cases_cover_every_field_a_client_can_patch():
    for slug, schema in PATCH_SCHEMAS.items():
        assert set(PATCHED_ON_A_CONFIRMED_ROW[slug][1]) == set(schema.model_fields), slug


@pytest.mark.parametrize(
    ("slug", "field"),
    [(slug, field) for slug, (_, edits) in PATCHED_ON_A_CONFIRMED_ROW.items() for field in edits],
)
def test_any_field_a_client_moves_reopens_a_confirmed_row(slug, field, user, api, logged_in):
    body, edits = PATCHED_ON_A_CONFIRMED_ROW[slug]
    pk = confirmed(api, slug, body)
    value = edits[field]
    if value == "the practitioner":
        value = M.Practitioner._default_manager.create(user=user, name="Dr Who").pk

    edited = call(api, "patch", f"/api/v1/{slug}/{pk}", {field: value})

    assert edited.status_code == 200, edited.json()
    assert edited.json()["verification_status"] == "unconfirmed", (slug, field)
    assert (slug, str(pk)) in review_rows(logged_in)


UNNORMALISED_EDITS = [
    ("allergies", {"substance": "Peanut"}, {"substance": " Peanut "}),
    ("allergies", {"substance": "Peanut"}, {"note": "   "}),
    ("conditions", {"name": "Asthma"}, {"name": "  Asthma  "}),
    ("injuries", {"area": "knee"}, {"area": " knee "}),
    (
        "medications",
        {"substance": "Ramipril", "started": "2026-11-01"},
        {"substance": " Ramipril "},
    ),
    (
        "medications",
        {"substance": "Ramipril", "started": "2026-11-01"},
        {"schedule": {"type": "daily", "times": ["08:00", "08:00"]}},
    ),
    (
        "medications",
        {"substance": "Ramipril", "started": "2026-11-01"},
        {"schedule": {"type": "daily", "times": ["08:00"], "max_per_day": 3}},
    ),
    ("vaccinations", {"vaccine": "Influenza"}, {"vaccine": " Influenza "}),
]


@pytest.mark.parametrize(("slug", "body", "edit"), UNNORMALISED_EDITS)
def test_a_write_that_only_needs_normalising_is_not_an_edit(slug, body, edit, user, api, logged_in):
    body = {**body, "schedule": DAILY} if slug == "medications" else body
    pk = confirmed(api, slug, body)

    edited = call(api, "patch", f"/api/v1/{slug}/{pk}", edit)

    assert edited.status_code == 200, edited.json()
    assert edited.json()["verification_status"] == "confirmed", edit
    assert (slug, str(pk)) not in review_rows(logged_in)


def test_an_edit_that_reviews_a_dismissed_row_clears_the_flag(user, api, logged_in):
    created = call(api, "post", "/api/v1/allergies", {"substance": "Peanut"}).json()
    dismiss(logged_in, "allergies", created["id"])
    call(api, "patch", f"/api/v1/allergies/{created['id']}", {"reaction": "swelling"})
    assert ("allergies", str(created["id"])) in review_rows(logged_in)

    saved = logged_in.post(
        reverse("records:allergies_edit", args=[created["id"]]),
        {
            "substance": "Peanut",
            "type": "allergy",
            "reaction": "swelling",
            "severity": "mild",
            "criticality": "low",
            "note": "",
            "verification_status": "refuted",
        },
    )

    assert saved.status_code == 303
    assert M.Allergy._default_manager.get(pk=created["id"]).verification_status == "refuted"
    assert review_rows(logged_in) == []


@pytest.mark.parametrize(("slug", "body", "edit"), DISMISSED_EDITS)
def test_a_row_dismissed_before_the_audit_existed_is_still_watched(
    slug, body, edit, user, api, logged_in
):
    created = call(api, "post", f"/api/v1/{slug}", body).json()
    model = V.REVIEW_KINDS[slug][0]
    model._default_manager.filter(pk=created["id"]).update(verification_status="refuted")
    assert review_rows(logged_in) == []

    call(api, "patch", f"/api/v1/{slug}/{created['id']}", edit)

    assert (slug, str(created["id"])) in review_rows(logged_in)
