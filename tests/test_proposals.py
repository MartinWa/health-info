"""Proposed retractions: a client asks, the owner decides, and nothing else deletes."""

import json

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from records import models as M
from records.api.schemas import COLLECTION_CODES


def post(client, url, payload, key=None):
    headers = {"HTTP_IDEMPOTENCY_KEY": key} if key else {}
    return client.post(url, data=json.dumps(payload), content_type="application/json", **headers)


def patch(client, url, payload):
    return client.patch(url, data=json.dumps(payload), content_type="application/json")


def body(response):
    return response.json()


@pytest.fixture
def note(user):
    return M.Note._default_manager.create(
        user=user, body="Synthetic note to retract.", at=timezone.now()
    )


@pytest.fixture
def proposal(api, note):
    response = post(
        api,
        "/api/v1/proposals",
        {"collection": "notes", "row_id": note.pk, "reason": "logged twice"},
    )
    assert response.status_code == 201, response.content
    return M.Proposal._default_manager.get(pk=body(response)["id"])


def test_every_collection_a_proposal_names_has_a_page_to_link_to():
    for code in COLLECTION_CODES:
        assert reverse(f"records:{code}_detail", args=[1]).startswith("/")


def test_the_collections_are_the_ones_with_a_write_endpoint(api):
    schema = api.get("/api/v1/openapi.json")
    document = schema.json()
    writable = {
        path.rsplit("/", 1)[-1]
        for path, operations in document["paths"].items()
        if "post" in operations and path.startswith("/api/v1/") and path.count("/") == 3
    }
    writable.discard("proposals")

    assert writable == set(COLLECTION_CODES)
    assert set(COLLECTION_CODES) == set(M.COLLECTION_MODELS)


def test_a_client_can_ask_and_the_owner_sees_the_queue(api, logged_in, proposal, note):
    listed = api.get("/api/v1/proposals?status=pending")

    assert listed.status_code == 200
    assert [row["id"] for row in body(listed)["items"]] == [proposal.pk]
    page = logged_in.get(reverse("records:proposals"))
    assert page.status_code == 200
    assert [row["text"] for row in page.context["rows"]] == [str(note)]


def test_a_proposal_names_a_lab_row_and_the_owner_retracts_it(api, logged_in, user):
    lab_row = M.Lab._default_manager.create(
        user=user, panel="Metabolic", analyte="Glucose", value=5.2, collected_at=timezone.now()
    )

    asked = post(
        api,
        "/api/v1/proposals",
        {"collection": "labs", "row_id": lab_row.pk, "reason": "logged twice"},
    )

    assert asked.status_code == 201, asked.content
    page = logged_in.get(reverse("records:proposals"))
    assert [row["text"] for row in page.context["rows"]] == [str(lab_row)]

    applied = logged_in.post(
        reverse("records:proposals"), {"id": body(asked)["id"], "action": "apply"}
    )

    assert applied.status_code == 303
    assert not M.Lab._default_manager.filter(pk=lab_row.pk).exists()


def test_applying_deletes_the_row_and_audits_both_ids(user, logged_in, proposal, note):
    response = logged_in.post(reverse("records:proposals"), {"id": proposal.pk, "action": "apply"})

    assert response.status_code == 303
    assert not M.Note._default_manager.filter(pk=note.pk).exists()
    proposal.refresh_from_db()
    assert proposal.status == "applied"
    assert proposal.decided_at is not None
    applied = M.AuditEntry._default_manager.get(
        user=user, action="proposal_apply", object_id=str(proposal.pk)
    )
    assert applied.detail == {"collection": "notes", "row_id": note.pk}
    deleted = M.AuditEntry._default_manager.get(user=user, action="delete")
    assert deleted.detail["snapshot"]["body"] == "Synthetic note to retract."


def test_dismissing_leaves_the_row_alone(user, logged_in, proposal, note):
    logged_in.post(reverse("records:proposals"), {"id": proposal.pk, "action": "dismiss"})

    assert M.Note._default_manager.filter(pk=note.pk).exists()
    proposal.refresh_from_db()
    assert proposal.status == "dismissed"
    assert M.AuditEntry._default_manager.filter(
        user=user, action="proposal_dismiss", object_id=str(proposal.pk)
    ).exists()


def test_a_row_deleted_before_the_click_ends_dismissed(user, logged_in, proposal, note):
    note.delete()

    response = logged_in.post(reverse("records:proposals"), {"id": proposal.pk, "action": "apply"})

    assert response.status_code == 303
    proposal.refresh_from_db()
    assert proposal.status == "dismissed"


def test_the_page_offers_no_delete_for_a_row_that_is_already_gone(logged_in, proposal, note):
    note.delete()

    page = logged_in.get(reverse("records:proposals")).content.decode()

    assert "This row is gone." in page
    assert "Dismiss" in page
    assert "Delete the record" not in page


def test_a_corrected_target_refuses_and_stays_pending(user, logged_in):
    goal = M.Goal._default_manager.create(
        user=user, metric="body_weight", direction="decrease", target=90
    )
    correction = M.Goal._default_manager.create(
        user=user, metric="body_weight", direction="decrease", target=88, corrects=goal
    )
    goal.valid_until = timezone.now()
    goal.save(update_fields=["valid_until"])
    asked = M.Proposal._default_manager.create(
        user=user, collection="goals", row_id=goal.pk, reason="wrong target"
    )

    logged_in.post(reverse("records:proposals"), {"id": asked.pk, "action": "apply"})

    assert M.Goal._default_manager.filter(pk=goal.pk).exists()
    assert M.Goal._default_manager.filter(pk=correction.pk).exists()
    asked.refresh_from_db()
    assert asked.status == "pending"


def test_a_target_with_children_refuses_and_stays_pending(user, logged_in):
    course = M.Medication._default_manager.create(
        user=user,
        substance="Synthetic substance",
        schedule={"type": "daily"},
        started=timezone.localdate(),
    )
    dose = M.Dose._default_manager.create(
        user=user, medication=course, at=timezone.now(), status="taken"
    )
    asked = M.Proposal._default_manager.create(
        user=user, collection="medications", row_id=course.pk, reason="wrong substance"
    )

    logged_in.post(reverse("records:proposals"), {"id": asked.pk, "action": "apply"})

    assert M.Medication._default_manager.filter(pk=course.pk).exists()
    assert M.Dose._default_manager.filter(pk=dose.pk).exists()
    asked.refresh_from_db()
    assert asked.status == "pending"


def test_a_locked_entry_cannot_be_retracted_through_a_proposal(user, logged_in):
    entry = M.MemoryEntry._default_manager.create(
        user=user,
        kind="fact",
        subject="sleep",
        statement="Synthetic claim.",
        observed_at=timezone.now(),
        locked=True,
    )
    asked = M.Proposal._default_manager.create(
        user=user, collection="memory", row_id=entry.pk, reason="wrong claim"
    )

    logged_in.post(reverse("records:proposals"), {"id": asked.pk, "action": "apply"})

    assert M.MemoryEntry._default_manager.filter(pk=entry.pk).exists()
    asked.refresh_from_db()
    assert asked.status == "pending"


def test_a_row_that_cannot_be_retracted_says_which_kind_it_is(api, user, stranger):
    panel = M.Measurement._default_manager.create(
        user=user, metric="blood_pressure", at=timezone.now()
    )
    reading = M.Measurement._default_manager.create(
        user=user, metric="systolic_bp", value=120, unit="mm[Hg]", at=timezone.now(), parent=panel
    )
    gone = M.Goal._default_manager.create(
        user=user, metric="body_weight", direction="decrease", target=90, valid_until=timezone.now()
    )
    mine = M.Note._default_manager.create(user=user, body="Synthetic note.", at=timezone.now())
    _token, raw = M.ApiToken.issue(stranger, "bob")
    elsewhere = Client(HTTP_AUTHORIZATION=f"Bearer {raw}")

    messages = {}
    for label, client, request in (
        (
            "component",
            api,
            {"collection": "measurements", "row_id": reading.pk, "reason": "half a panel"},
        ),
        ("superseded", api, {"collection": "goals", "row_id": gone.pk, "reason": "history"}),
        ("not yours", elsewhere, {"collection": "notes", "row_id": mine.pk, "reason": "not mine"}),
    ):
        response = post(client, "/api/v1/proposals", request)
        assert response.status_code == 422, label
        assert body(response)["error"]["details"] == ["row_id"]
        messages[label] = body(response)["error"]["message"]

    assert len(set(messages.values())) == 3
    assert not M.Proposal._default_manager.exists()


def test_a_panel_snapshot_keeps_the_numbers_its_components_hold(user, logged_in):
    panel = M.Measurement._default_manager.create(
        user=user, metric="blood_pressure", at=timezone.now()
    )
    for metric, value in (("systolic_bp", 120), ("diastolic_bp", 80)):
        M.Measurement._default_manager.create(
            user=user, metric=metric, value=value, unit="mm[Hg]", at=panel.at, parent=panel
        )
    asked = M.Proposal._default_manager.create(
        user=user, collection="measurements", row_id=panel.pk, reason="logged twice"
    )

    logged_in.post(reverse("records:proposals"), {"id": asked.pk, "action": "apply"})

    assert not M.Measurement._default_manager.filter(user=user).exists()
    event = M.AuditEntry._default_manager.get(user=user, action="delete")
    assert {float(part["value"]) for part in event.detail["snapshot"]["components"]} == {120, 80}
    page = logged_in.get(reverse("records:audit")).content.decode()
    assert "snapshot:" in page
    # The nested copy stays out of the page: its own key would show if the dict were printed.
    assert "components" not in page


def test_a_deleted_memory_entry_keeps_its_wording_in_the_trail(user, logged_in):
    entry = M.MemoryEntry._default_manager.create(
        user=user,
        kind="fact",
        subject="sleep",
        statement="Synthetic claim going away.",
        observed_at=timezone.now(),
    )

    logged_in.post(reverse("records:memory_delete", args=[entry.pk]))

    event = M.AuditEntry._default_manager.get(user=user, action="delete")
    assert event.detail["snapshot"]["statement"] == "Synthetic claim going away."


def test_another_accounts_proposal_and_row_are_both_404(user, other_client, proposal, note):
    assert (
        other_client.post(
            reverse("records:proposals"), {"id": proposal.pk, "action": "apply"}
        ).status_code
        == 404
    )
    assert M.Note._default_manager.filter(pk=note.pk).exists()


def test_another_account_cannot_propose_this_accounts_row(stranger, note):
    _token, raw = M.ApiToken.issue(stranger, "bob")
    client = Client(HTTP_AUTHORIZATION=f"Bearer {raw}")

    response = post(
        client, "/api/v1/proposals", {"collection": "notes", "row_id": note.pk, "reason": "x"}
    )

    assert response.status_code == 422
    assert body(response)["error"]["details"] == ["row_id"]
    assert not M.Proposal._default_manager.filter(user=stranger).exists()


def test_an_unknown_collection_names_the_ones_it_takes(api, note):
    response = post(
        api, "/api/v1/proposals", {"collection": "nonsense", "row_id": note.pk, "reason": "x"}
    )

    assert response.status_code == 422
    assert body(response)["error"]["allowed"] == list(COLLECTION_CODES)


def test_one_idempotency_key_answers_a_replay_rather_than_two_rows(api, note):
    payload = {"collection": "notes", "row_id": note.pk, "reason": "logged twice"}
    first = post(api, "/api/v1/proposals", payload, key="proposal-1")
    second = post(api, "/api/v1/proposals", payload, key="proposal-1")

    assert first.status_code == 201
    assert second.status_code == 200
    assert body(second)["id"] == body(first)["id"]
    assert M.Proposal._default_manager.filter(row_id=note.pk).count() == 1


def test_the_location_a_write_advertises_resolves(api, note):
    written = post(
        api, "/api/v1/proposals", {"collection": "notes", "row_id": note.pk, "reason": "twice"}
    )

    detail = api.get(written["Location"])

    assert detail.status_code == 200
    assert body(detail)["id"] == body(written)["id"]


def test_a_key_re_sent_after_the_decision_answers_two_hundred(api, logged_in, note):
    payload = {"collection": "notes", "row_id": note.pk, "reason": "logged twice"}
    first = post(api, "/api/v1/proposals", payload, key="proposal-2")
    asked = M.Proposal._default_manager.get(pk=body(first)["id"])
    logged_in.post(reverse("records:proposals"), {"id": asked.pk, "action": "dismiss"})

    again = post(api, "/api/v1/proposals", payload, key="proposal-2")

    assert first.status_code == 201
    assert again.status_code == 200
    assert body(again)["id"] == asked.pk
    assert M.Proposal._default_manager.filter(row_id=note.pk).count() == 1


def test_a_row_id_wider_than_thirty_two_bits_is_asked_for_and_answered(api, user):
    far = M.Note._default_manager.create(
        user=user, pk=2**40, body="Synthetic note far out.", at=timezone.now()
    )

    response = post(
        api, "/api/v1/proposals", {"collection": "notes", "row_id": far.pk, "reason": "twice"}
    )

    assert response.status_code == 201
    assert body(response)["row_id"] == far.pk


def test_a_row_id_past_the_column_width_is_refused_as_out_of_range(api, note):
    response = post(
        api, "/api/v1/proposals", {"collection": "notes", "row_id": 2**70, "reason": "twice"}
    )

    assert response.status_code == 422
    assert body(response)["error"]["details"] == ["row_id"]
    assert body(response)["error"]["fields"] == {"row_id": "range"}


def test_a_reason_of_only_spaces_is_refused_before_the_open_ask_answers(api, note):
    blank = {"collection": "notes", "row_id": note.pk, "reason": "   "}

    alone = post(api, "/api/v1/proposals", blank)
    assert alone.status_code == 422
    assert body(alone)["error"]["details"] == ["reason"]

    first = post(api, "/api/v1/proposals", {**blank, "reason": "logged twice"})
    assert first.status_code == 201

    while_open = post(api, "/api/v1/proposals", blank)
    assert while_open.status_code == 422
    assert M.Proposal._default_manager.count() == 1


def test_a_key_re_sent_after_the_ask_was_applied_answers_two_hundred(api, logged_in, note):
    payload = {"collection": "notes", "row_id": note.pk, "reason": "logged twice"}
    first = post(api, "/api/v1/proposals", payload, key="proposal-3")
    asked = M.Proposal._default_manager.get(pk=body(first)["id"])
    logged_in.post(reverse("records:proposals"), {"id": asked.pk, "action": "apply"})

    again = post(api, "/api/v1/proposals", payload, key="proposal-3")

    assert not M.Note._default_manager.filter(pk=note.pk).exists()
    assert again.status_code == 200
    assert body(again)["id"] == asked.pk
    assert M.Proposal._default_manager.count() == 1


def test_a_key_re_sent_after_a_dismissal_on_a_superseded_row_answers_two_hundred(
    api, logged_in, user
):
    goal = M.Goal._default_manager.create(
        user=user, metric="body_weight", direction="decrease", target=90
    )
    payload = {"collection": "goals", "row_id": goal.pk, "reason": "wrong target"}
    first = post(api, "/api/v1/proposals", payload, key="proposal-4")
    asked = M.Proposal._default_manager.get(pk=body(first)["id"])
    logged_in.post(reverse("records:proposals"), {"id": asked.pk, "action": "dismiss"})
    goal.valid_until = timezone.now()
    goal.save(update_fields=["valid_until"])

    again = post(api, "/api/v1/proposals", payload, key="proposal-4")

    assert again.status_code == 200
    assert body(again)["id"] == asked.pk
    assert body(again)["status"] == "dismissed"
    assert M.Proposal._default_manager.count() == 1


def test_a_second_ask_for_the_same_row_answers_the_open_one(api, proposal, note):
    again = post(
        api, "/api/v1/proposals", {"collection": "notes", "row_id": note.pk, "reason": "again"}
    )

    assert again.status_code == 200
    assert body(again)["id"] == proposal.pk
    assert M.Proposal._default_manager.filter(row_id=note.pk).count() == 1


def test_an_open_ask_outlives_the_correction_that_dates_the_row_out(api, user):
    goal = M.Goal._default_manager.create(
        user=user, metric="body_weight", direction="decrease", target=90
    )
    payload = {"collection": "goals", "row_id": goal.pk, "reason": "wrong target"}
    first = post(api, "/api/v1/proposals", payload)
    goal.valid_until = timezone.now()
    goal.save(update_fields=["valid_until"])

    again = post(api, "/api/v1/proposals", payload)

    assert first.status_code == 201
    assert again.status_code == 200
    assert body(again)["id"] == body(first)["id"]
    assert M.Proposal._default_manager.filter(row_id=goal.pk).count() == 1


def test_a_superseded_row_with_no_open_ask_is_refused(api, user):
    goal = M.Goal._default_manager.create(
        user=user,
        metric="body_weight",
        direction="decrease",
        target=90,
        valid_until=timezone.now(),
    )

    response = post(
        api, "/api/v1/proposals", {"collection": "goals", "row_id": goal.pk, "reason": "history"}
    )

    assert response.status_code == 422
    assert body(response)["error"]["details"] == ["row_id"]
    assert body(response)["error"]["message"] == "This row is superseded."
    assert not M.Proposal._default_manager.exists()


def test_an_ask_that_slips_past_the_lookup_answers_the_open_one(api, proposal, note, monkeypatch):
    from records.api.routers import proposals as P

    calls = {"seen": 0}
    real = P.pending

    def miss_once(user, collection, row_id):
        calls["seen"] += 1
        return None if calls["seen"] == 1 else real(user, collection, row_id)

    monkeypatch.setattr(P, "pending", miss_once)

    again = post(
        api, "/api/v1/proposals", {"collection": "notes", "row_id": note.pk, "reason": "again"}
    )

    assert again.status_code == 200
    assert body(again)["id"] == proposal.pk
    assert M.Proposal._default_manager.filter(row_id=note.pk).count() == 1


def test_a_decided_proposal_leaves_room_for_the_next_ask(api, logged_in, proposal, note):
    logged_in.post(reverse("records:proposals"), {"id": proposal.pk, "action": "dismiss"})

    again = post(
        api, "/api/v1/proposals", {"collection": "notes", "row_id": note.pk, "reason": "again"}
    )

    assert again.status_code == 201
    assert M.Proposal._default_manager.filter(row_id=note.pk).count() == 2


def test_the_summary_names_every_domain_an_answer_can_settle(api, user):
    M.DomainState._default_manager.create(user=user, domain="symptoms", state="none")

    summary = body(api.get("/api/v1/summary"))["summary"]

    states = {row["domain"]: row for row in summary["domains"]}
    assert states["symptoms"]["state"] == "none"
    assert states["symptoms"]["updated_at"] is not None
    assert states["injuries"]["state"] == "unknown"
    assert "symptoms" not in summary["missing"]
