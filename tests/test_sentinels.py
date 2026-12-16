"""One sentinel per field: no writable endpoint or form ever puts a value in its answer."""

import json
import logging
import re

import pytest
from django.urls import reverse
from django.utils import timezone

from records import forms as F
from records import models as M
from records import views as V
from records.api import api

SCHEMA = api.get_openapi_schema()
SENTINEL = "SENTINEL-4c1e-do-not-echo"
ERROR_BLOCK = re.compile(r'<div class="errors" role="alert">(.*?)</div>', re.S)


def at(day="2026-11-02", hour=8, minute=0):
    return f"{day}T{hour:02d}:{minute:02d}"


def call(client, method, url, payload):
    return getattr(client, method)(url, data=json.dumps(payload), content_type="application/json")


def request_fields(path, verb):
    """The field names the generated schema declares for that route's body."""
    ref = SCHEMA["paths"][path][verb]["requestBody"]["content"]["application/json"]["schema"][
        "$ref"
    ]
    name = ref.rsplit("/", 1)[-1]
    return sorted(SCHEMA["components"]["schemas"][name].get("properties", {}))


def header_text(response):
    return " ".join(f"{name}: {value}" for name, value in response.headers.items())


def error_text(response):
    return "".join(ERROR_BLOCK.findall(response.content.decode()))


def details(response):
    return response.json()["error"]["details"]


def capture_logs(caplog):
    caplog.set_level(logging.INFO)
    caplog.set_level(logging.INFO, logger="records.request")


def logged_text(caplog):
    return [record.getMessage() for record in caplog.records]


def refuse(client, method, path, payload, sentinel):
    """A refused request may name the field, never its value - anywhere."""
    response = call(client, method, path, payload)
    assert response.status_code == 422, (path, payload, response.content)
    assert sentinel not in response.content.decode(), path
    assert sentinel not in header_text(response), path
    for detail in details(response):
        assert isinstance(detail, str), (path, detail)
        assert sentinel not in detail, (path, detail)
    return response


BASE = {
    "/api/v1/goals": {"metric": "body_weight", "direction": "decrease", "target": 90},
    "/api/v1/programs": {"name": "sentinel-programme"},
    "/api/v1/events": {"kind": "travel", "start": "2026-11-02"},
    "/api/v1/conditions": {"name": "sentinel-condition"},
    "/api/v1/allergies": {"substance": "sentinel-allergy"},
    "/api/v1/medications": {"substance": "sentinel-course"},
    "/api/v1/vaccinations": {"vaccine": "sentinel-vaccine"},
    "/api/v1/injuries": {"area": "knee", "side": "left"},
    "/api/v1/labs": {
        "panel": "sentinel-panel",
        "analyte": "sentinel-analyte",
        "value": 5.2,
        "collected_at": "2026-11-24T08:00:00Z",
    },
    "/api/v1/measurements": {"metric": "pulse", "value": 60},
    "/api/v1/symptoms": {"name": "sentinel-symptom", "onset_at": "2026-11-24T09:00:00Z"},
    "/api/v1/checkins": {"at": "2026-11-24T09:00:00Z", "energy": 3},
    "/api/v1/notes": {"body": "sentinel-note"},
    "/api/v1/appointments": {"at": "2026-12-01T10:00:00Z"},
    "/api/v1/memory": {
        "kind": "fact",
        "subject": "sleep",
        "statement": "sentinel-claim",
        "observed_at": "2026-11-24T09:00:00Z",
    },
    "/api/v1/doses": {"at": "2026-11-24T08:00:00Z", "scheduled_for": "2026-11-24T08:00:00Z"},
    "/api/v1/proposals": {"collection": "notes", "row_id": 1, "reason": "sentinel-reason"},
}

COLLECTIONS = sorted(
    path
    for path, operations in SCHEMA["paths"].items()
    if "post" in operations and not path.endswith("/validate")
)
VALIDATE_PATHS = sorted(
    path for path, operations in SCHEMA["paths"].items() if path.endswith("/validate")
)


def seeded(path, user, course):
    """A base body with the ids it names made real for this account."""
    base = dict(BASE[path])
    if path == "/api/v1/doses":
        medication = course()
        medication.save()
        base["medication_id"] = medication.pk
    if path == "/api/v1/proposals":
        base["row_id"] = M.Note._default_manager.create(
            user=user, at=timezone.now(), body="sentinel-note"
        ).pk
    return base


def test_every_post_route_has_a_base_body():
    assert COLLECTIONS == sorted(BASE)
    assert VALIDATE_PATHS == sorted(f"{path}/validate" for path in BASE)


@pytest.mark.parametrize("collection", COLLECTIONS)
def test_no_api_route_echoes_a_value_it_refuses(collection, api, user, course, caplog):
    capture_logs(caplog)
    base = seeded(collection, user, course)
    created = call(api, "post", collection, base)
    assert created.status_code in (200, 201), (collection, created.content)
    item = f"{collection}/{created.json()['id']}"
    template = f"{collection}/{{id}}"

    for field in request_fields(collection, "post"):
        # An unrelated error makes every field reachable, whatever its type accepts.
        refuse(api, "post", collection, {**base, field: SENTINEL, "not_a_field": "x"}, SENTINEL)
        answered = call(api, "post", collection, {**base, field: SENTINEL})
        assert answered.status_code in (200, 201, 422), (collection, field, answered.content)
        assert SENTINEL not in header_text(answered), (collection, field)
        if answered.status_code == 422:
            assert SENTINEL not in answered.content.decode(), (collection, field)

    refused = refuse(
        api, "post", collection, {**BASE[collection], "not_a_field": SENTINEL}, SENTINEL
    )
    assert "not_a_field" in details(refused)

    patchable = SCHEMA["paths"].get(template, {})
    for field in request_fields(template, "patch") if "patch" in patchable else ():
        refused = refuse(api, "patch", item, {field: SENTINEL, "not_a_field": "x"}, SENTINEL)
        assert SENTINEL not in refused.content.decode(), (collection, field)
        answered = call(api, "patch", item, {field: SENTINEL})
        assert answered.status_code in (200, 422), (collection, field, answered.content)
        assert SENTINEL not in header_text(answered), (collection, field)
        if answered.status_code == 422:
            assert SENTINEL not in answered.content.decode(), (collection, field)

    assert [line for line in logged_text(caplog) if SENTINEL in line] == []
    assert any(record.name == "records.request" for record in caplog.records)


@pytest.mark.parametrize("path", VALIDATE_PATHS)
def test_a_validate_route_echoes_no_value_it_refuses(path, api, user, course):
    base = seeded(path.removesuffix("/validate"), user, course)

    for field in request_fields(path, "post"):
        refuse(api, "post", path, {**base, field: SENTINEL, "not_a_field": "x"}, SENTINEL)
        answered = call(api, "post", path, {**base, field: SENTINEL})
        assert answered.status_code in (200, 422), (path, field, answered.content)
        assert SENTINEL not in header_text(answered), (path, field)
        if answered.status_code == 422:
            assert SENTINEL not in answered.content.decode(), (path, field)

    refused = refuse(api, "post", path, {**base, "not_a_field": SENTINEL}, SENTINEL)
    assert "not_a_field" in details(refused)


def test_no_echo_from_the_environment_singleton(api, caplog):
    capture_logs(caplog)
    for field in request_fields("/api/v1/environment", "patch"):
        refuse(api, "patch", "/api/v1/environment", {field: SENTINEL, "not_a_field": "x"}, SENTINEL)
        answered = call(api, "patch", "/api/v1/environment", {field: SENTINEL})
        assert answered.status_code in (200, 422), (field, answered.content)
        assert SENTINEL not in header_text(answered), field
        if answered.status_code == 422:
            assert SENTINEL not in answered.content.decode(), field
    assert [line for line in logged_text(caplog) if SENTINEL in line] == []


VALID = {
    "goals": {
        "metric": "body_weight",
        "direction": "decrease",
        "target": 90,
        "priority": 1,
        "status": "active",
    },
    "programs": {"name": "sentinel-programme"},
    "conditions": {
        "name": "sentinel-condition",
        "since_precision": "day",
        "status": "active",
        "verification_status": "confirmed",
    },
    "injuries": {
        "area": "knee",
        "side": "left",
        "since_precision": "day",
        "status": "active",
        "verification_status": "confirmed",
    },
    "allergies": {"substance": "sentinel-allergy", "type": "allergy"},
    "medications": {
        "kind": "medication",
        "substance": "sentinel-medication",
        "schedule_type": "daily",
        "times": "08:00",
    },
    "vaccinations": {"vaccine": "sentinel-vaccine", "status": "completed", "at": "2026-11-02"},
    "practitioners": {"name": "sentinel-practitioner"},
    "appointments": {"at": at(), "status": "planned"},
    "events": {"kind": "travel", "start": "2026-11-02"},
    "measurements": {"metric": "body_weight", "value": "82.4", "at": at()},
    "symptoms": {"name": "sentinel-symptom", "onset_at": at(), "side": "na"},
    "checkins": {"at": at()},
    "notes": {"at": at(), "body": "sentinel-note"},
}

SINGLETONS = {
    "person": (
        F.PersonForm,
        {
            "birth_date_precision": "day",
            "sex_at_birth": "female",
            "timezone": "Europe/Stockholm",
            "unit_system": "metric",
        },
    ),
    "environment": (
        F.EnvironmentForm,
        {"urban_rural": "urban", "work_pattern": "day", "work_load": "light"},
    ),
    "memory": (
        F.MemoryForm,
        {
            "kind": "fact",
            "subject": "sleep",
            "statement": "sentinel-claim",
            "observed_at": at(),
            "importance": 3,
        },
    ),
}

UI_FORMS = {
    **SINGLETONS,
    **{slug: (config["form"], VALID[slug]) for slug, config in V.RESOURCES.items()},
}


def sentinel_for(field):
    """One value per field: long enough that a text field refuses it, named after the field."""
    return f"{SENTINEL}-{field}-" + "x" * 260


def ui_url(slug):
    if slug == "memory":
        return reverse("records:memory_new")
    return reverse(f"records:{slug}") if slug in SINGLETONS else reverse(f"records:{slug}_new")


@pytest.mark.parametrize("slug", sorted(UI_FORMS))
def test_no_ui_form_shows_a_refused_value_back(slug, user, logged_in, caplog):
    """A field the form refuses comes back empty: the answer carries its value nowhere.

    Each field gets its own sentinel, so a value the form kept (a save, or a field the user
    may retype) cannot be mistaken for the one it refused.
    """
    capture_logs(caplog)
    form_class, valid = UI_FORMS[slug]
    refused = []
    for field in sorted(form_class(user=user).fields):
        sentinel = sentinel_for(field)
        payload = {**valid, field: sentinel}
        if slug == "medications":
            # One ongoing course per field, so the overlap rule cannot refuse it for us.
            payload["substance"] = f"medication {field}"
        response = logged_in.post(ui_url(slug), payload)
        assert response.status_code in (200, 303), (slug, field, response.status_code)
        body = response.content.decode()
        assert sentinel not in header_text(response), (slug, field)
        if field_block(body, field).startswith(" field-invalid"):
            refused.append(field)
            assert sentinel not in body, (slug, field)
    assert refused, slug  # a form that refuses nothing would make this sweep a no-op
    assert [line for line in logged_text(caplog) if SENTINEL in line] == []


def field_block(body, name):
    """The rendered block of one field, so a refusal can be found where it belongs."""
    blocks = body.split('<div class="field')[1:]
    return next(
        (block for block in blocks if f'name="{name}"' in block or f'id="id_{name}"' in block),
        "",
    )


def test_a_refused_choice_is_unknown_value_and_is_not_shown_back(logged_in, caplog):
    """The refused value is gone from the page, not only from the message beside it."""
    capture_logs(caplog)

    response = logged_in.post(
        reverse("records:vaccinations_new"),
        {**VALID["vaccinations"], "status": SENTINEL},
    )

    assert response.status_code == 200
    body = response.content.decode()
    assert SENTINEL not in body
    assert SENTINEL not in header_text(response)
    assert [line for line in logged_text(caplog) if SENTINEL in line] == []
    block = field_block(body, "status")
    assert block.startswith(" field-invalid"), block[:200]
    assert "Unknown value." in block


RATINGS = ("energy", "mood", "hunger", "soreness", "sleep_quality", "stress")


def test_a_checkin_with_no_rating_saves_six_nulls(user, logged_in):
    response = logged_in.post(reverse("records:checkins_new"), {"at": at()})

    assert response.status_code == 303
    checkin = M.Checkin._default_manager.get(user=user)
    assert {name: getattr(checkin, name) for name in RATINGS} == dict.fromkeys(RATINGS)


def test_a_checkin_saves_the_one_rating_it_was_given(user, logged_in):
    response = logged_in.post(reverse("records:checkins_new"), {"at": at(), "energy": "3"})

    assert response.status_code == 303
    checkin = M.Checkin._default_manager.get(user=user)
    assert checkin.energy == 3
    assert {name: getattr(checkin, name) for name in RATINGS[1:]} == dict.fromkeys(RATINGS[1:])


LAB_FIELDS = (
    "panel",
    "collected_at",
    "lab_name",
    "fasting",
    "analyte-0-analyte",
    "analyte-0-value",
    "analyte-0-unit",
)


def lab_body(*rows):
    """A panel form with one analyte row per dict, in the formset's own prefix."""
    payload = {
        "panel": "Lipids",
        "collected_at": at(),
        "analyte-TOTAL_FORMS": str(len(rows)),
        "analyte-INITIAL_FORMS": "0",
        "analyte-MIN_NUM_FORMS": "0",
        "analyte-MAX_NUM_FORMS": "1000",
    }
    for index, row in enumerate(rows):
        payload |= {f"analyte-{index}-{name}": value for name, value in row.items()}
    return payload


def test_no_lab_panel_or_analyte_field_is_shown_back(user, logged_in, caplog):
    """A refused analyte row is blanked like every other field, prefix and all."""
    capture_logs(caplog)
    body = lab_body({"analyte": "LDL", "value": "2.5"})
    for field in LAB_FIELDS:
        sentinel = sentinel_for(field)
        response = logged_in.post(reverse("records:labs_new"), {**body, field: sentinel})
        assert response.status_code in (200, 303), (field, response.status_code)
        whole = response.content.decode()
        assert sentinel not in whole, field
        assert sentinel not in header_text(response), field
    assert [line for line in logged_text(caplog) if SENTINEL in line] == []


def test_a_refused_analyte_row_leaves_its_sibling_row_alone(user, logged_in):
    refused = "not-a-number"
    kept = f"{SENTINEL}-kept"
    payload = lab_body({"analyte": "LDL", "value": "2.5"}, {"analyte": kept, "value": refused})

    response = logged_in.post(reverse("records:labs_new"), payload)

    assert response.status_code == 200
    body = response.content.decode()
    assert re.search(rf'name="analyte-1-analyte"[^>]*value="{kept}"', body), "sibling row kept"
    assert refused not in body, "the refused row is blanked"
    assert refused not in header_text(response)
    assert "Enter a number." in body


def test_a_valid_panel_saves_every_row_it_was_given(user, logged_in):
    response = logged_in.post(
        reverse("records:labs_new"),
        lab_body({"analyte": "LDL", "value": "2.5"}, {"analyte": "HDL", "value": "1.2"}),
    )

    assert response.status_code == 303
    assert sorted(M.Lab._default_manager.filter(user=user).values_list("analyte", flat=True)) == [
        "HDL",
        "LDL",
    ]


def test_a_hard_range_refusal_blanks_the_value_and_keeps_its_siblings(logged_in, caplog):
    capture_logs(caplog)
    sentinel = "999999"

    response = logged_in.post(
        reverse("records:measurements_new"),
        {"metric": "body_weight", "value": sentinel, "at": at(), "device": "SIB-DEVICE"},
    )

    assert response.status_code == 200
    body = response.content.decode()
    assert sentinel not in body
    assert sentinel not in header_text(response)
    assert [line for line in logged_text(caplog) if sentinel in line] == []
    block = field_block(body, "value")
    assert block.startswith(" field-invalid"), block[:200]
    assert "outside the accepted range" in block
    assert 'value="SIB-DEVICE"' in body


def test_a_panel_refusal_from_the_model_blanks_the_value_and_keeps_the_readings(logged_in):
    response = logged_in.post(
        reverse("records:measurements_new"),
        {
            "metric": "blood_pressure",
            "value": "123456",
            "systolic": "120",
            "diastolic": "80",
            "at": at(),
        },
    )

    assert response.status_code == 200
    body = response.content.decode()
    assert "123456" not in body
    block = field_block(body, "value")
    assert block.startswith(" field-invalid"), block[:200]
    assert re.search(r'name="systolic"[^>]*value="120"', body)
    assert re.search(r'name="diastolic"[^>]*value="80"', body)


def test_an_ambiguous_wall_time_is_blanked_and_its_message_redacted(user, logged_in, caplog):
    M.Person._default_manager.update_or_create(user=user, defaults={"timezone": "Europe/Stockholm"})
    capture_logs(caplog)

    response = logged_in.post(
        reverse("records:measurements_new"),
        {"metric": "body_weight", "value": "82", "at": "2026-10-25T02:30"},
    )

    assert response.status_code == 200
    body = response.content.decode()
    # Neither the timestamp nor its date survives, in the page, the headers or the log.
    assert "2026-10-25" not in body
    assert "02:30" not in body
    assert "2026-10-25" not in header_text(response)
    assert [line for line in logged_text(caplog) if "02:30" in line or "2026-10-25" in line] == []
    block = field_block(body, "at")
    assert block.startswith(" field-invalid"), block[:200]
    assert "occurs twice" in block
    assert re.search(r'name="value"[^>]*value="82"', body)
