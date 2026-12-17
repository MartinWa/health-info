"""The published contract: the documented error shape, strict queries, bounds and paging."""

import json
import re
from datetime import date, timedelta

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.validators import MaxLengthValidator
from django.db import OperationalError
from django.http import HttpResponse
from django.test import Client, RequestFactory
from pydantic import TypeAdapter

from records import api as A
from records import models as M
from records import registries as R
from records.api import schemas as S
from records.api.contract import invalid
from records.api.schemas import ScheduleIn
from records.middleware import ApiGuardMiddleware

SCHEMA = A.api.get_openapi_schema()
CLOCK_TIME = r"^(?:[01]\d|2[0-3]):[0-5]\d$"
ERROR_REF = "#/components/schemas/ErrorOut"
ERROR_STATUSES = (400, 403, 404, 405, 409, 413, 415, 422, 500, 503)
OPERATIONS = [
    (path, verb, operation)
    for path, methods in SCHEMA["paths"].items()
    for verb, operation in methods.items()
]
SORTED = [
    (path, op)
    for path, _, op in OPERATIONS
    if any(parameter.get("name") == "sort" for parameter in op.get("parameters", []))
]


def body(response):
    return json.loads(response.content)


def error_of(response):
    return body(response)["error"]


def test_the_error_shape_is_a_published_component():
    schemas = SCHEMA["components"]["schemas"]
    assert "ErrorOut" in schemas
    error_out = schemas["ErrorOut"]
    assert set(error_out["properties"]) == {
        "contract_version",
        "generated_at",
        "registry_version",
        "error",
    }
    error_body = schemas["ErrorBody"]
    assert set(error_body["properties"]) == {
        "code",
        "message",
        "details",
        "allowed",
        "required",
        "unknown",
        "fields",
    }
    details = error_body["properties"]["details"]
    assert {option.get("type") for option in details["anyOf"]} == {"array", "null"}


def test_the_members_come_from_the_field_that_named_one():
    problem = invalid(
        ValidationError(
            {
                "name": ValidationError("Too long.", code="max_length"),
                "status": ValidationError("chronic", code="invalid_choice"),
            }
        ),
        instance=M.Condition(),
    )

    assert problem.details == ["name", "status"]
    assert problem.allowed == list(R.CONDITION_STATUS)


def test_two_fields_that_both_named_a_member_list_neither():
    problem = invalid(
        ValidationError(
            {
                "status": ValidationError("chronic", code="invalid_choice"),
                "severity": ValidationError("awful", code="invalid_choice"),
            }
        ),
        instance=M.Condition(),
    )

    assert problem.details == ["status", "severity"]
    assert problem.allowed is None


def test_a_member_no_row_can_resolve_lists_nothing():
    problem = invalid(
        ValidationError({"status": ValidationError("chronic", code="invalid_choice")})
    )

    assert problem.details == ["status"]
    assert problem.allowed is None


@pytest.mark.parametrize(("path", "verb", "operation"), OPERATIONS)
def test_every_operation_documents_the_error_ref(path, verb, operation):
    responses = operation["responses"]
    for status in ERROR_STATUSES:
        documented = responses.get(status)
        assert documented is not None, (path, verb, status)
        assert documented["content"]["application/json"]["schema"]["$ref"] == ERROR_REF


@pytest.mark.parametrize(("path", "verb", "operation"), OPERATIONS)
def test_only_a_route_that_takes_a_token_documents_a_401(path, verb, operation):
    documented = 401 in operation["responses"]
    assert documented is ("security" in operation), (path, verb)


def test_the_anonymous_liveness_route_asks_for_no_token(db):
    operation = SCHEMA["paths"]["/api/v1/healthz"]["get"]
    assert "security" not in operation
    assert 401 not in operation["responses"]
    assert Client().get("/api/v1/healthz").status_code == 200


@pytest.mark.parametrize(("path", "verb", "operation"), OPERATIONS)
def test_every_operation_carries_a_summary(path, verb, operation):
    assert operation.get("summary"), (path, verb)


def test_every_sorted_collection_describes_its_keys():
    assert len(SORTED) > 10
    for path, operation in SORTED:
        parameter = next(p for p in operation["parameters"] if p["name"] == "sort")
        description = parameter["description"]
        assert "Allowed keys:" in description, path
        assert "'-' for descending" in description, path
        assert "Ties are broken by id ascending." in description, path


def test_the_status_table_is_the_one_place_a_code_comes_from():
    assert A.STATUS_CODES[401][0] == "invalid_credentials"
    assert A.STATUS_CODES[422][0] == "validation_error"
    assert A.STATUS_CODES[500][0] == "internal_error"
    assert error_of(Client().get("/api/v1/goals"))["code"] == A.STATUS_CODES[401][0]


def test_an_unknown_query_parameter_is_422_and_names_the_key(api):
    response = api.get("/api/v1/notes?body=sentinel")
    assert response.status_code == 422
    error = error_of(response)
    assert error["code"] == "validation_error"
    assert error["details"] == ["body"]
    assert error["message"] == "Unknown query parameter: body"


def test_a_misspelled_filter_is_not_silently_ignored(api):
    response = api.get("/api/v1/goals?statuses=active")
    assert response.status_code == 422
    assert error_of(response)["details"] == ["statuses"]


@pytest.mark.parametrize(
    "url",
    [
        "/api/v1/person",
        "/api/v1/summary",
        "/api/v1/health",
        "/api/v1/metrics",
        "/api/v1/vocabulary",
        "/api/v1/goals/1",
    ],
)
def test_a_route_that_takes_no_parameters_refuses_the_query_string(api, url):
    response = api.get(f"{url}?limit=5")
    assert response.status_code == 422, url
    assert error_of(response)["details"] == ["limit"], url


def test_a_repeated_query_parameter_is_422(api):
    response = api.get("/api/v1/notes?limit=1&limit=2")
    assert response.status_code == 422
    assert error_of(response)["details"] == ["limit"]


@pytest.mark.parametrize(
    ("query", "named"),
    [("limit=0", "limit"), ("limit=1001", "limit"), ("offset=-1", "offset")],
)
def test_the_page_bounds_are_enforced(api, query, named):
    response = api.get(f"/api/v1/notes?{query}")
    assert response.status_code == 422, query
    assert error_of(response)["details"] == [named]


def test_the_largest_page_is_accepted(api):
    response = api.get(f"/api/v1/notes?limit={A.MAX_LIMIT}")
    assert response.status_code == 200
    assert body(response)["count"] == 0


def test_a_continuation_path_keeps_every_filter(api):
    for index in range(3):
        api.post(
            "/api/v1/notes",
            data=json.dumps({"body": f"note {index}", "at": "2026-11-24T09:00:00Z"}),
            content_type="application/json",
        )
    response = api.get("/api/v1/notes?start=2026-11-01&end=2026-11-30&limit=2")
    page = body(response)
    assert page["count"] == 3
    assert page["has_more"] is True
    assert page["previous"] is None
    assert page["next"].startswith("/api/v1/notes?")
    assert "start=2026-11-01" in page["next"]
    assert "end=2026-11-30" in page["next"]
    assert "limit=2" in page["next"]
    assert page["next"].endswith("offset=2")
    following = api.get(page["next"])
    assert following.status_code == 200
    assert body(following)["next"] is None


def test_sort_orders_the_rows_and_breaks_ties_by_id(api):
    goal = {"metric": "body_weight", "direction": "decrease", "target": 90}
    for priority in (2, 1, 1):
        api.post(
            "/api/v1/goals",
            data=json.dumps({**goal, "priority": priority}),
            content_type="application/json",
        )
    ascending = body(api.get("/api/v1/goals?sort=priority"))["items"]
    assert [goal["priority"] for goal in ascending] == [1, 1, 2]
    assert [goal["id"] for goal in ascending[:2]] == sorted(goal["id"] for goal in ascending[:2])
    descending = body(api.get("/api/v1/goals?sort=-id"))["items"]
    ids = [goal["id"] for goal in descending]
    assert ids == sorted(ids, reverse=True)


def test_an_unsupported_sort_key_is_422(api):
    response = api.get("/api/v1/goals?sort=-password")
    assert response.status_code == 422
    error = error_of(response)
    assert error["details"] == ["sort"]
    assert "Unsupported sort key: password." in error["message"]


def test_a_non_json_write_body_is_415(api):
    response = api.post("/api/v1/notes", data="body=a note", content_type="text/plain")
    assert response.status_code == 415
    assert error_of(response)["code"] == "unsupported_media_type"
    assert response["Content-Type"].startswith("application/json")


def test_a_permission_denied_never_renders_html(api):
    request = RequestFactory().get("/api/v1/goals")
    response = A.api.on_exception(request, PermissionDenied("sentinel"))
    assert response.status_code == 403
    assert "sentinel" not in response.content.decode()
    assert error_of(response)["code"] == "permission_denied"


@pytest.mark.parametrize("status", [400, 403, 404, 405, 500])
def test_a_django_page_under_the_prefix_becomes_json(status):
    def page(request):
        return HttpResponse("<html>sentinel</html>", status=status, content_type="text/html")

    request = RequestFactory().get("/api/v1/goals")
    response = ApiGuardMiddleware(page)(request)
    assert response.status_code == status
    assert response["Content-Type"].startswith("application/json")
    assert b"sentinel" not in response.content
    assert error_of(response)["code"] == A.STATUS_CODES[status][0]


def test_a_html_404_keeps_its_allow_header():
    def page(request):
        response = HttpResponse("<html>no</html>", status=405, content_type="text/html")
        response["Allow"] = "GET, HEAD"
        return response

    response = ApiGuardMiddleware(page)(RequestFactory().get("/api/v1/goals"))
    assert response["Allow"] == "GET, HEAD"


def test_a_transient_database_error_is_503_and_anything_else_is_500():
    request = RequestFactory().get("/api/v1/goals")
    transient = A.api.on_exception(request, OperationalError("database is locked"))
    assert transient.status_code == 503
    assert error_of(transient)["code"] == "service_unavailable"
    broken = A.api.on_exception(request, OperationalError("no such table: records_goal"))
    assert broken.status_code == 500
    assert error_of(broken)["code"] == "internal_error"


def test_the_liveness_probe_is_503_when_the_database_cannot_answer(db, monkeypatch):
    def explode(*args, **kwargs):
        raise OperationalError("database is locked")

    monkeypatch.setattr(M.Person._default_manager, "values_list", explode)
    response = Client().get("/api/v1/healthz")
    assert response.status_code == 503
    assert error_of(response)["code"] == "service_unavailable"


def test_the_liveness_probe_is_anonymous_and_uncached(db):
    response = Client().get("/api/v1/healthz")
    assert response.status_code == 200
    payload = body(response)
    assert payload["status"] == "ok"
    assert payload["contract_version"] == A.CONTRACT_VERSION
    assert response["Cache-Control"] == "no-store"


def test_the_metric_vocabulary_is_published_in_code_order(api):
    payload = body(api.get("/api/v1/metrics"))
    codes = [metric["code"] for metric in payload["metrics"]]
    assert codes == sorted(R.METRICS)
    assert payload["count"] == len(codes) == 8
    assert payload["registry_version"] == R.REGISTRY_VERSION
    vocabulary = {metric["code"]: metric for metric in payload["metrics"]}
    assert vocabulary["blood_pressure"]["use"] == ["panel"]
    assert vocabulary["blood_pressure"]["unit"] == ""
    assert vocabulary["blood_pressure"]["contexts"] == ["posture", "side"]
    assert vocabulary["body_weight"]["use"] == ["goal", "log"]
    assert vocabulary["body_weight"]["contexts"] == ["fasted"]
    assert vocabulary["body_fat_pct"]["hard"] == [0.5, 85]
    assert vocabulary["systolic_bp"]["display"] == "Systolic bp"
    assert vocabulary["systolic_bp"]["digits"] == 0
    assert vocabulary["systolic_bp"]["plausible"] == [50, 260]
    assert vocabulary["systolic_bp"]["paired"] == "diastolic_bp"


def test_the_vocabulary_needs_a_token_and_carries_the_envelope(api):
    assert Client().get("/api/v1/vocabulary").status_code == 401
    response = api.get("/api/v1/vocabulary")
    assert response.status_code == 200
    payload = body(response)
    assert set(payload) == {
        "enums",
        "units",
        "context",
        "anchors",
        "write_fields",
        "contract_version",
        "generated_at",
        "registry_version",
    }
    assert payload["registry_version"] == R.REGISTRY_VERSION
    assert "sentinel" not in response.content.decode()


def test_the_vocabulary_binds_each_write_field_to_its_published_list(api):
    payload = body(api.get("/api/v1/vocabulary"))
    write_fields = payload["write_fields"]
    assert write_fields["appointments.status"] == "APPOINTMENT_STATUS"
    assert write_fields["conditions.status"] == "CONDITION_STATUS"
    assert write_fields["measurements.side"] == "SIDE"
    assert write_fields["measurements.context.side"] == "SIDE"
    assert write_fields["measurements.context.posture"] == "POSTURE"
    assert write_fields["injuries.side"] == "BODY_SIDE"
    assert write_fields["medications.route"] == "ROUTES"
    assert write_fields["medications.schedule.type"] == "SCHEDULE_TYPE"
    assert write_fields["medications.schedule.with_food"] == "WITH_FOOD"
    assert write_fields["injuries.limits[].kind"] == "LIMIT_KIND"
    assert write_fields["injuries.limits[].pattern"] == "MOVEMENT_PATTERNS"
    assert write_fields["doses.status"] == "DOSE_STATUS"
    assert write_fields["environment.tobacco"] == "TOBACCO"
    assert all(name in payload["enums"] for name in write_fields.values())
    assert not any(key.endswith(".source") for key in write_fields)
    assert not any("verification_status" in key for key in write_fields)


def test_every_write_route_resolves_its_schema_classes():
    """write_fields names schemas by convention; a misnamed future schema fails here loudly."""
    overrides = {"memory": ("MemoryIn", "MemoryPatch")}
    for route, model in M.COLLECTION_MODELS.items():
        for name in overrides.get(route, (f"{model.__name__}In", f"{model.__name__}Patch")):
            schema = getattr(S, name, None)
            assert isinstance(schema, type) and issubclass(schema, S.Strict), (route, name)
    assert issubclass(S.EnvironmentPatch, S.Strict)


def test_every_collection_list_operation_carries_x_collection_and_nothing_else_does():
    marked = {}
    for path, item in SCHEMA["paths"].items():
        operation = item.get("get")
        if operation is not None:
            mark = operation.get("x-collection")
            if mark is not None:
                marked[path] = mark
    assert marked["/api/v1/labs"] == {"name": "labs", "writable": True}
    assert marked["/api/v1/proposals"] == {"name": "proposals", "writable": True}
    assert marked["/api/v1/practitioners"] == {"name": "practitioners", "writable": False}
    assert marked["/api/v1/expected-doses"] == {"name": "expected-doses", "writable": False}
    assert {path.rsplit("/", 1)[-1] for path in marked} == {
        mark["name"] for mark in marked.values()
    }
    unmarked = (
        "/api/v1/labs/{id}",
        "/api/v1/doses/validate",
        "/api/v1/health",
        "/api/v1/vocabulary",
    )
    for path in unmarked:
        assert "x-collection" not in SCHEMA["paths"][path].get("get", {}), path
    assert {mark["name"] for mark in marked.values()} == (
        set(M.COLLECTION_MODELS) | {"practitioners", "expected-doses", "proposals"}
    )


def test_the_vocabulary_publishes_every_closed_list_and_no_open_one(api):
    payload = body(api.get("/api/v1/vocabulary"))
    assert payload["enums"]["CONDITION_STATUS"] == list(R.CONDITION_STATUS)
    assert payload["enums"]["ROUTES"] == list(R.ROUTES)
    assert payload["enums"]["STRENGTH_UNITS"] == list(R.STRENGTH_UNITS)
    assert payload["units"] == {"display": R.UNIT_DISPLAY, "aliases": R.UNIT_ALIASES}
    assert payload["anchors"] == {name: list(labels) for name, labels in R.CHECKIN_ANCHORS.items()}
    assert "WORKOUT_TYPES" not in payload["enums"]


def test_the_metric_context_names_are_strings_not_booleans(api):
    payload = body(api.get("/api/v1/vocabulary"))
    assert payload["context"]["fasted"] == ["true", "false"]
    assert payload["context"]["posture"] == list(R.POSTURE)
    assert payload["context"]["side"] == list(R.SIDE)


def test_a_workout_type_is_free_text_and_is_not_published(api):
    response = api.post(
        "/api/v1/programs",
        data=json.dumps({"name": "block", "workout_types": ["Sparring Practice"]}),
        content_type="application/json",
    )
    assert response.status_code == 201
    assert body(response)["workout_types"] == ["sparring_practice"]


def test_a_published_code_is_accepted_and_an_unpublished_one_is_not(api):
    accepted = api.post(
        "/api/v1/conditions",
        data=json.dumps({"name": "asthma", "status": R.CONDITION_STATUS[0]}),
        content_type="application/json",
    )
    assert accepted.status_code == 201
    refused = api.post(
        "/api/v1/conditions",
        data=json.dumps({"name": "asthma", "status": "chronic"}),
        content_type="application/json",
    )
    assert refused.status_code == 422
    error = error_of(refused)
    assert error["message"] == R.SAFE_MESSAGES["invalid_choice"]
    assert error["details"] == ["status"]
    assert error["allowed"] == list(R.CONDITION_STATUS)
    assert "chronic" not in refused.content.decode()


def test_generated_at_is_one_utc_format_everywhere(api, db):
    stamp = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ")
    for url in ("/api/v1/notes", "/api/v1/person", "/api/v1/health"):
        payload = body(api.get(url))
        assert stamp.fullmatch(payload["generated_at"]), (url, payload["generated_at"])
    assert stamp.fullmatch(body(Client().get("/api/v1/healthz"))["generated_at"])
    assert stamp.fullmatch(body(Client().get("/api/v1/goals"))["generated_at"])


def test_a_collection_carries_the_whole_page_block(api):
    payload = body(api.get("/api/v1/notes"))
    assert set(payload) == {
        "items",
        "count",
        "next",
        "previous",
        "has_more",
        "contract_version",
        "generated_at",
        "registry_version",
    }


def test_a_derived_collection_pages_the_same_way(api, course, known_since):
    prescription = course()
    prescription.save()
    known_since(prescription)
    payload = body(api.get("/api/v1/expected-doses?start=2026-11-02&end=2026-11-08&limit=2"))
    assert payload["count"] == 7
    assert payload["has_more"] is True
    assert payload["next"].endswith("offset=2")
    assert [slot["date"] for slot in payload["items"]] == ["2026-11-02", "2026-11-03"]


def test_an_out_of_range_date_is_422_and_names_the_parameter(api):
    response = api.get("/api/v1/notes?start=not-a-date")
    assert response.status_code == 422
    assert error_of(response)["details"] == ["start"]


def test_a_window_is_still_bounded_to_1830_days(api):
    start = date(2022, 1, 1)
    refused = api.get(f"/api/v1/notes?start={start}&end={start + timedelta(days=1830)}")
    assert refused.status_code == 422
    error = error_of(refused)
    assert error["details"] == ["end"]
    assert "1830 days" in error["message"]


def test_a_sort_key_that_is_not_a_column_is_refused(api):
    assert api.get("/api/v1/memory?sort=recorded_at").status_code == 422
    assert api.get("/api/v1/memory?sort=created_at").status_code == 200


def test_adherence_answers_a_day_series_beside_the_window_totals(api, course, known_since):
    medication = course()
    medication.save()
    known_since(medication)
    logged = api.post(
        "/api/v1/doses",
        data=json.dumps(
            {
                "medication_id": medication.pk,
                "status": "taken",
                "at": "2026-11-02T08:00:00+01:00",
                "scheduled_for": "2026-11-02T08:00:00+01:00",
            }
        ),
        content_type="application/json",
    )
    assert logged.status_code == 201
    payload = body(api.get("/api/v1/adherence?start=2026-11-02&end=2026-11-03"))
    assert [day["date"] for day in payload["days"]] == ["2026-11-02", "2026-11-03"]
    assert payload["days"][0] == {
        "date": "2026-11-02",
        "expected": 1,
        "taken": 1,
        "skipped": 0,
        "unlogged": 0,
    }
    assert payload["expected"] == sum(day["expected"] for day in payload["days"]) == 2
    assert payload["taken"] == sum(day["taken"] for day in payload["days"]) == 1
    assert payload["unlogged"] == sum(day["unlogged"] for day in payload["days"]) == 1


REFERENCE_ROWS = {
    "/api/v1/practitioners": lambda user: M.Practitioner._default_manager.create(
        user=user, name="dr-a"
    ),
}


@pytest.mark.parametrize("collection", sorted(REFERENCE_ROWS))
def test_a_read_only_collection_answers_one_item(collection, api, user):
    row = REFERENCE_ROWS[collection](user)
    listed = body(api.get(collection))["items"][0]
    response = api.get(f"{collection}/{row.pk}")
    assert response.status_code == 200
    item = body(response)
    assert set(item) == set(listed) | {
        "contract_version",
        "generated_at",
        "registry_version",
        "warnings",
    }
    assert item["id"] == row.pk


@pytest.mark.parametrize("collection", sorted(REFERENCE_ROWS))
def test_an_unknown_id_in_a_read_only_collection_is_404(collection, api):
    response = api.get(f"{collection}/999999")
    assert response.status_code == 404
    assert error_of(response)["details"] == ["id"]


@pytest.mark.parametrize("collection", sorted(REFERENCE_ROWS))
def test_a_read_only_collection_refuses_a_delete(collection, api):
    response = api.delete(f"{collection}/999999")

    assert response.status_code == 405
    assert error_of(response)["code"] == "method_not_allowed"


def test_a_lab_row_publishes_the_family_a_client_groups_on():
    """A client buckets one test's rows by this key, so it stays on the wire."""
    published = SCHEMA["components"]["schemas"]["LabOut"]["properties"]["analyte_family"]

    assert published["type"] == "string"
    assert published["readOnly"] is True
    assert "default" not in published


WRITE_BODIES = {
    "GoalIn": M.Goal,
    "GoalPatch": M.Goal,
    "ProgramIn": M.Program,
    "ProgramPatch": M.Program,
    "EventIn": M.Event,
    "EventPatch": M.Event,
    "ConditionIn": M.Condition,
    "ConditionPatch": M.Condition,
    "InjuryIn": M.Injury,
    "InjuryPatch": M.Injury,
    "DoseIn": M.Dose,
    "DosePatch": M.Dose,
    "MeasurementIn": M.Measurement,
    "MeasurementPatch": M.Measurement,
    "SymptomIn": M.Symptom,
    "SymptomPatch": M.Symptom,
    "CheckinIn": M.Checkin,
    "CheckinPatch": M.Checkin,
    "NoteIn": M.Note,
    "NotePatch": M.Note,
    "AppointmentIn": M.Appointment,
    "AppointmentPatch": M.Appointment,
    "MemoryIn": M.MemoryEntry,
    "MemoryPatch": M.MemoryEntry,
    "AllergyIn": M.Allergy,
    "AllergyPatch": M.Allergy,
    "MedicationIn": M.Medication,
    "MedicationPatch": M.Medication,
    "VaccinationIn": M.Vaccination,
    "VaccinationPatch": M.Vaccination,
    "LabIn": M.Lab,
    "LabPatch": M.Lab,
    "EnvironmentPatch": M.Environment,
    "ProposalIn": M.Proposal,
}


def model_caps(model):
    """Every cap the model enforces, from the column and from a length validator.

    A closed vocabulary is published at `/vocabulary` and answers with the router's own
    message, so its length is never the client's question.
    """
    caps = {}
    for field in model._meta.fields:
        if field.choices:
            continue
        limit = field.max_length
        for validator in field.validators:
            if isinstance(validator, MaxLengthValidator) and (
                limit is None or validator.limit_value < limit
            ):
                limit = validator.limit_value
        if limit:
            caps[field.name] = limit
    return caps


def declared_cap(property_schema):
    """The document puts a cap on the string itself, or on the string half of a nullable."""
    if "maxLength" in property_schema:
        return property_schema["maxLength"]
    for option in property_schema.get("anyOf", ()):
        if "maxLength" in option:
            return option["maxLength"]
    return None


NOT_WRITABLE = (
    {(name, "reported_by") for name, model in WRITE_BODIES.items() if hasattr(model, "reported_by")}
    | {
        (name, "idempotency_key")
        for name, model in WRITE_BODIES.items()
        if hasattr(model, "idempotency_key")
    }
    | {
        ("MeasurementPatch", "unit"),
        ("MemoryPatch", "source_ref"),
        ("LabIn", "analyte_code"),
        ("LabPatch", "analyte_code"),
    }
)


def test_every_write_body_publishes_the_cap_its_model_enforces():
    """A client must be able to reject an over-long field from the generated document.

    Every capped column is the client's question, so this walks the model and demands the
    cap in the body; a field no body accepts is named here instead of being skipped.
    """
    components = SCHEMA["components"]["schemas"]
    missing = []
    absent = set()
    for name, model in WRITE_BODIES.items():
        properties = components[name]["properties"]
        for field, cap in model_caps(model).items():
            if field not in properties:
                absent.add((name, field))
            elif declared_cap(properties[field]) != cap:
                missing.append(f"{name}.{field} (model cap {cap})")
    assert missing == []
    assert absent == NOT_WRITABLE


def test_the_statement_cap_is_the_one_the_document_publishes(api):
    response = api.post(
        "/api/v1/memory",
        data=json.dumps(
            {
                "kind": "fact",
                "subject": "sleep",
                "statement": "x" * 281,
                "observed_at": "2026-11-02T08:00:00Z",
            }
        ),
        content_type="application/json",
    )

    assert response.status_code == 422
    assert response.json()["error"]["details"] == ["statement"]
    assert (
        SCHEMA["components"]["schemas"]["MemoryIn"]["properties"]["statement"]["maxLength"] == 280
    )


def test_a_delete_documents_every_conflict_code_it_can_answer():
    description = SCHEMA["paths"]["/api/v1/goals/{id}"]["delete"]["responses"][409]["description"]

    assert set(A.DELETE_CONFLICTS) == {"has_corrections", "in_use", "undo_conflict"}
    for code in A.DELETE_CONFLICTS:
        assert code in description, code


def test_an_operation_that_is_not_a_delete_documents_no_delete_code():
    description = SCHEMA["paths"]["/api/v1/goals/{id}"]["get"]["responses"][409]["description"]

    assert description == A.STATUS_CODES[409][1]


def test_a_memory_create_says_kind_is_needed_only_without_a_correction():
    kind = SCHEMA["components"]["schemas"]["MemoryIn"]["properties"]["kind"]

    assert "corrects_id" in kind["description"]


def test_the_write_body_publishes_every_schedule_shape():
    document = SCHEMA["components"]["schemas"]
    schedule = document["MedicationIn"]["properties"]["schedule"]
    union = next(option for option in schedule["anyOf"] if "discriminator" in option)

    assert set(union["discriminator"]["mapping"]) == set(R.SCHEDULE_TYPE)
    assert {option.get("type") for option in schedule["anyOf"]} == {None, "null"}


SCHEDULE_SAMPLES = {
    "daily": {},
    "interval": {"every_days": 14},
    "weekly": {"days_of_week": [4, 1]},
    "cycle": {"on_days": 5, "off_days": 2},
    "prn": {"max_per_day": 2},
}
SCHEDULE_UNION = TypeAdapter(ScheduleIn)


def test_every_shape_the_registry_publishes_round_trips_through_the_union():
    schedule = SCHEMA["components"]["schemas"]["MedicationIn"]["properties"]["schedule"]
    union = next(option for option in schedule["anyOf"] if "discriminator" in option)

    assert set(union["discriminator"]["mapping"]) == set(R.SCHEDULE_TYPE)
    assert set(SCHEDULE_SAMPLES) == set(R.SCHEDULE_TYPE), "a new tag needs a sample shape"
    for tag in R.SCHEDULE_TYPE:
        accepted = R.validate_schedule({"type": tag, **SCHEDULE_SAMPLES[tag]})
        shape = SCHEDULE_UNION.validate_python(accepted)
        assert shape.type == tag
        assert R.validate_schedule(shape.model_dump()) == accepted


def test_the_published_bounds_are_the_ones_the_registry_enforces():
    document = SCHEMA["components"]["schemas"]
    interval = document["ScheduleInterval"]["properties"]["every_days"]
    assert (interval["minimum"], interval["maximum"]) == R.INTERVAL_DAYS
    weekly = document["ScheduleWeekly"]["properties"]["days_of_week"]
    assert weekly["minItems"] == 1
    assert (weekly["items"]["minimum"], weekly["items"]["maximum"]) == R.WEEKDAYS
    cycle = document["ScheduleCycle"]["properties"]
    assert (cycle["on_days"]["minimum"], cycle["on_days"]["maximum"]) == R.CYCLE_ON_DAYS
    assert (cycle["off_days"]["minimum"], cycle["off_days"]["maximum"]) == R.CYCLE_OFF_DAYS
    prn = document["SchedulePrn"]["properties"]["max_per_day"]
    assert (prn["minimum"], prn["maximum"]) == R.PRN_PER_DAY
    times = document["ScheduleDaily"]["properties"]["times"]["anyOf"][0]["items"]
    assert times["pattern"] == CLOCK_TIME


def test_every_write_body_that_names_a_metric_publishes_the_registry_codes():
    document = SCHEMA["components"]["schemas"]
    published = set(R.METRICS) | set(R.METRIC_ALIASES)
    for name in ("MeasurementIn", "MeasurementPatch", "GoalIn", "GoalPatch"):
        metric = document[name]["properties"]["metric"]
        codes = metric.get("enum") or metric["anyOf"][0]["enum"]
        assert codes[: len(R.METRICS)] == list(R.METRICS), name
        assert set(codes) == published, name


def test_the_vaccination_note_is_capped_where_the_model_caps_it():
    document = SCHEMA["components"]["schemas"]
    note = document["VaccinationIn"]["properties"]["note"]
    assert note["maxLength"] == model_caps(M.Vaccination)["note"]


def test_every_write_takes_the_idempotency_key():
    posts = [(path, operation) for path, verb, operation in OPERATIONS if verb == "post"]

    assert len(posts) >= 15
    for path, operation in posts:
        headers = [p for p in operation["parameters"] if p["in"] == "header"]
        assert [p["name"] for p in headers] == ["Idempotency-Key"], path
        assert 200 in operation["responses"], path


def test_every_write_that_can_append_a_row_documents_201():
    creates = [
        path
        for path, verb, _operation in OPERATIONS
        if verb == "post" and not path.endswith("/validate")
    ]

    assert len(creates) >= 15
    for path in creates:
        assert 201 in SCHEMA["paths"][path]["post"]["responses"], path


def test_every_writable_collection_publishes_a_validate_route():
    published = {
        path: operations["post"]
        for path, operations in SCHEMA["paths"].items()
        if path.endswith("/validate")
    }
    creates = {
        path: operations["post"]
        for path, operations in SCHEMA["paths"].items()
        if "post" in operations and path.startswith("/api/v1/") and not path.endswith("/validate")
    }

    assert set(published) == {f"{path}/validate" for path in creates}
    assert len(published) == len(M.COLLECTION_MODELS) + 1
    for path, operation in published.items():
        create = creates[path.removesuffix("/validate")]
        assert operation["requestBody"] == create["requestBody"], path
        assert operation["parameters"] == create["parameters"], path
        assert 200 in operation["responses"] and 201 not in operation["responses"], path
        assert operation["summary"].endswith(" without writing it"), path
        assert set(ERROR_STATUSES) <= set(operation["responses"]), path
