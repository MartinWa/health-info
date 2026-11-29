"""One sentinel per field: no writable endpoint or form ever puts a value in its answer."""

import json
import logging
import re

import pytest
from django.urls import reverse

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
        assert set(detail) == {"path", "message"}, (path, detail)
    return response


BASE = {
    "/api/v1/goals": {"metric": "body_weight", "direction": "decrease", "target": 90},
    "/api/v1/programs": {"name": "sentinel-programme"},
    "/api/v1/events": {"kind": "travel", "start": "2026-11-02"},
    "/api/v1/conditions": {"name": "sentinel-condition"},
    "/api/v1/injuries": {"area": "knee", "side": "left"},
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
    "/api/v1/doses": {"at": "2026-11-24T08:00:00Z"},
}

COLLECTIONS = sorted(path for path, operations in SCHEMA["paths"].items() if "post" in operations)


def test_every_post_route_has_a_base_body():
    assert COLLECTIONS == sorted(BASE)


@pytest.mark.parametrize("collection", COLLECTIONS)
def test_no_api_route_echoes_a_value_it_refuses(collection, api, user, course, caplog):
    capture_logs(caplog)
    base = dict(BASE[collection])
    if collection == "/api/v1/doses":
        medication = course()
        medication.save()
        base["medication_id"] = medication.pk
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
    assert "not_a_field" in [detail["path"] for detail in details(refused)]

    for field in request_fields(template, "patch"):
        refused = refuse(api, "patch", item, {field: SENTINEL, "not_a_field": "x"}, SENTINEL)
        assert SENTINEL not in refused.content.decode(), (collection, field)
        answered = call(api, "patch", item, {field: SENTINEL})
        assert answered.status_code in (200, 422), (collection, field, answered.content)
        assert SENTINEL not in header_text(answered), (collection, field)
        if answered.status_code == 422:
            assert SENTINEL not in answered.content.decode(), (collection, field)

    assert [line for line in logged_text(caplog) if SENTINEL in line] == []
    assert any(record.name == "records.request" for record in caplog.records)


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
    "program": (F.ProgramForm, {"name": "sentinel-programme"}),
    "memory": (
        F.MemoryForm,
        {
            "kind": "fact",
            "subject": "sleep",
            "statement": "sentinel-claim",
            "observed_at": at(),
        },
    ),
}

UI_FORMS = {
    **SINGLETONS,
    **{slug: (config["form"], VALID[slug]) for slug, config in V.RESOURCES.items()},
}


def ui_url(slug):
    if slug == "memory":
        return reverse("records:memory_new")
    return reverse(f"records:{slug}") if slug in SINGLETONS else reverse(f"records:{slug}_new")


@pytest.mark.parametrize("slug", sorted(UI_FORMS))
def test_no_ui_form_puts_a_value_in_a_header_or_a_log(slug, user, logged_in, caplog):
    capture_logs(caplog)
    form_class, valid = UI_FORMS[slug]
    for field in sorted(form_class(user=user).fields):
        response = logged_in.post(ui_url(slug), {**valid, field: SENTINEL})
        assert SENTINEL not in header_text(response), (slug, field)
        assert response.status_code in (200, 303), (slug, field, response.status_code)
    assert [line for line in logged_text(caplog) if SENTINEL in line] == []


@pytest.mark.parametrize("slug", sorted(UI_FORMS))
def test_a_refused_ui_value_is_not_shown_back(slug, user, logged_in):
    form_class, valid = UI_FORMS[slug]
    for field in sorted(form_class(user=user).fields):
        response = logged_in.post(ui_url(slug), {**valid, field: SENTINEL})
        assert SENTINEL not in header_text(response), (slug, field)
        if response.status_code == 200:
            assert SENTINEL not in error_text(response), (slug, field)


def field_block(body, name):
    """The rendered block of one field, so a refusal can be found where it belongs."""
    blocks = body.split('<div class="field')[1:]
    return next(
        (block for block in blocks if f'name="{name}"' in block or f'id="id_{name}"' in block),
        "",
    )


def test_a_refused_choice_names_no_value_in_its_errors_headers_or_logs(logged_in, caplog):
    """The input may show back what the user typed; the refusal beside it may not.

    A select cannot re-render an unknown option at all, so this is the one field where the
    whole body is free of the value - the claim here is the narrower one: the error block,
    the headers and the log never carry it, and the refusal stays on its field.
    """
    capture_logs(caplog)

    response = logged_in.post(
        reverse("records:vaccinations_new"),
        {**VALID["vaccinations"], "status": SENTINEL},
    )

    assert response.status_code == 200
    assert SENTINEL not in error_text(response)
    assert SENTINEL not in header_text(response)
    assert [line for line in logged_text(caplog) if SENTINEL in line] == []
    block = field_block(response.content.decode(), "status")
    assert block.startswith(" invalid"), block[:200]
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


LABS = (
    "panel",
    "collected_at",
    "lab_name",
    "fasting",
    "analyte-0-analyte",
    "analyte-0-value",
    "analyte-0-unit",
)

LAB_BODY = {
    "panel": "Lipids",
    "collected_at": at(),
    "analyte-0-analyte": "LDL",
    "analyte-0-value": "2.5",
    "analyte-TOTAL_FORMS": "1",
    "analyte-INITIAL_FORMS": "0",
    "analyte-MIN_NUM_FORMS": "0",
    "analyte-MAX_NUM_FORMS": "1000",
}


def test_no_lab_panel_field_puts_a_value_in_a_header_or_a_log(user, logged_in, caplog):
    capture_logs(caplog)
    assert logged_in.post(reverse("records:labs_new"), LAB_BODY).status_code == 303
    for field in LABS:
        response = logged_in.post(reverse("records:labs_new"), {**LAB_BODY, field: SENTINEL})
        assert SENTINEL not in header_text(response), field
        assert response.status_code in (200, 303), (field, response.status_code)
    assert [line for line in logged_text(caplog) if SENTINEL in line] == []
