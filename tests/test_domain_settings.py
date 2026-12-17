"""A domain switched off leaves the app and the gaps, and keeps every row it holds."""

import json

import pytest
from django.urls import reverse
from django.utils import timezone

from records import models as M
from records import registries as R


def switch(client, domain, enabled):
    return client.post(
        reverse("records:domain_setting", args=[domain]),
        {"enabled": "on" if enabled else "off"},
    )


def summary_of(api):
    return api.get("/api/v1/summary").json()["summary"]


def header_of(response):
    return response.content.decode()[: response.content.decode().find("<main")]


def test_the_settings_page_offers_one_switch_per_switchable_domain(user, logged_in):
    body = logged_in.get(reverse("records:settings")).content.decode()

    for domain in R.SWITCHABLE:
        assert reverse("records:domain_setting", args=[domain]) in body, domain
    assert reverse("records:domain_setting", args=["program"]) not in body


def test_off_leaves_the_gaps_and_the_header_and_keeps_the_rows(user, api, logged_in):
    M.Allergy._default_manager.create(user=user, substance="Pollen")

    assert switch(logged_in, "allergies", False).status_code == 303

    payload = summary_of(api)
    row = next(row for row in payload["domains"] if row["domain"] == "allergies")
    assert row["enabled"] is False
    assert row["state"] == "present"
    assert api.get("/api/v1/allergies").json()["count"] == 1

    header = header_of(logged_in.get(reverse("records:dashboard")))
    assert reverse("records:allergies_list") not in header
    assert reverse("records:conditions_list") in header


def test_a_disabled_domain_is_no_longer_a_gap_and_comes_back_when_enabled(user, api, logged_in):
    assert "allergies" in summary_of(api)["missing"]

    switch(logged_in, "allergies", False)
    assert "allergies" not in summary_of(api)["missing"]

    switch(logged_in, "allergies", True)
    assert "allergies" in summary_of(api)["missing"]
    row = next(row for row in summary_of(api)["domains"] if row["domain"] == "allergies")
    assert row["enabled"] is True


def test_every_panel_keeps_a_row_no_switch_owns(user, logged_in):
    for domain in R.SWITCHABLE:
        switch(logged_in, domain, False)

    header = header_of(logged_in.get(reverse("records:dashboard")))
    for index, (label, _) in enumerate(R.NAV_GROUPS, start=1):
        assert f'aria-controls="nav-group-{index}"' in header, label
    for name in (
        "records:quick",
        "records:timeline",
        "records:events_list",
        "records:practitioners_list",
        "records:programs_list",
        "records:search",
        "records:proposals",
        "records:audit",
    ):
        assert reverse(name) in header, name
    assert reverse("records:conditions_list") not in header


def test_the_quick_tile_and_the_dashboard_line_follow_the_switch(user, logged_in):
    quick = logged_in.get(reverse("records:quick")).content.decode()
    assert reverse("records:quick_symptom") in quick

    switch(logged_in, "symptoms", False)

    quick = logged_in.get(reverse("records:quick")).content.decode()
    assert reverse("records:quick_symptom") not in quick
    assert reverse("records:quick_event") in quick
    assert (
        reverse("records:symptoms_list")
        not in logged_in.get(reverse("records:dashboard")).content.decode()
    )


def test_deleting_all_health_data_turns_every_domain_back_on(user, logged_in):
    switch(logged_in, "allergies", False)

    logged_in.post(reverse("records:purge"), {"confirm": "purge"})

    assert not M.DomainSetting._default_manager.filter(user=user, enabled=False).exists()


def test_the_medication_card_goes_with_its_domain(user, logged_in):
    before = logged_in.get(reverse("records:dashboard")).content.decode()
    assert "Add a course in the regimen" in before

    switch(logged_in, "medications", False)

    after = logged_in.get(reverse("records:dashboard")).content.decode()
    assert "Add a course in the regimen" not in after
    assert reverse("records:regimen") not in after


def test_the_switch_is_audited_as_a_setting(user, logged_in):
    switch(logged_in, "allergies", False)

    entry = M.AuditEntry._default_manager.get(user=user, action="domain_setting")
    assert entry.object_id == "allergies"
    assert entry.detail == {"enabled": False}


@pytest.mark.parametrize("domain", ["identity", "environment", "program"])
def test_only_a_switchable_domain_has_a_switch(domain, user, logged_in):
    assert switch(logged_in, domain, False).status_code == 404
    assert not M.DomainSetting._default_manager.filter(user=user).exists()


def test_a_row_written_while_a_domain_is_off_is_kept_and_hidden(user, api, logged_in):
    switch(logged_in, "symptoms", False)

    created = api.post(
        "/api/v1/symptoms",
        data=json.dumps({"name": "Cough", "onset_at": None}),
        content_type="application/json",
    )

    assert created.status_code == 201
    assert M.Symptom._default_manager.filter(user=user, name="Cough").exists()
    assert reverse("records:symptoms_list") not in header_of(
        logged_in.get(reverse("records:dashboard"))
    )

    switch(logged_in, "symptoms", True)
    assert reverse("records:symptoms_list") in header_of(
        logged_in.get(reverse("records:dashboard"))
    )


def test_one_owners_switch_leaves_the_other_alone(user, stranger, logged_in, other_client):
    switch(logged_in, "allergies", False)

    assert M.disabled_domains(stranger) == set()
    assert M.DomainSetting._default_manager.filter(user=stranger).count() == 0
    assert reverse("records:allergies_list") in header_of(
        other_client.get(reverse("records:dashboard"))
    )


def test_the_switch_takes_a_post_and_a_value_it_knows(user, logged_in, client):
    url = reverse("records:domain_setting", args=["allergies"])

    assert logged_in.get(url).status_code == 405
    assert logged_in.post(url, {"enabled": "true"}).status_code == 400
    assert not M.DomainSetting._default_manager.filter(user=user).exists()

    anonymous = client.post(url, {"enabled": "off"})
    assert anonymous.status_code == 302
    assert reverse("login") in anonymous["Location"]


def test_the_dashboard_cards_follow_the_switch(user, logged_in):
    today = timezone.localdate()
    M.Appointment._default_manager.create(
        user=user, at=M.account_midnight(today), on=today, place="checkup"
    )
    before = logged_in.get(reverse("records:dashboard"))
    assert len(before.context["stats"]) == 4
    assert list(before.context["appointments"])
    assert "checkup" in before.content.decode()

    for domain in ("medications", "measurements", "memory", "appointments"):
        switch(logged_in, domain, False)

    after = logged_in.get(reverse("records:dashboard"))
    assert after.context["stats"] == []
    assert after.context["chart"] is None
    assert after.context["heatmap"] == {}
    assert after.context["appointments"] == []
    assert after.context["follow_ups"] == []
    assert after.context["all_taken"] is False
    assert "checkup" not in after.content.decode()


def test_the_domains_card_speaks_the_page_language(user, logged_in):
    logged_in.cookies["django_language"] = "sv"

    body = logged_in.get(reverse("records:settings")).content.decode()

    assert "Domäner" in body
    assert "Läkemedel" in body
