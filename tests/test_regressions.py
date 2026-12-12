"""Regression tests for findings that would otherwise repeat: delete, split, silent fields."""

import importlib
from datetime import date, datetime
from decimal import Decimal
from unittest import mock
from zoneinfo import ZoneInfo

import pytest
from django import forms
from django.apps import apps
from django.contrib.auth.models import Group, Permission
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone, translation

from records import forms as F
from records import models as M
from records import registries as R
from records import schedule as S
from records import views as V


@pytest.mark.parametrize("slug", sorted(V.RESOURCES))
def test_the_owner_can_delete_their_own_row(slug, logged_in, make_row):
    obj = make_row(slug)
    response = logged_in.post(reverse(f"records:{slug}_delete", args=[obj.pk]))
    assert response.status_code == 303
    assert not V.RESOURCES[slug]["model"]._default_manager.filter(pk=obj.pk).exists()


def test_deleting_a_course_with_logged_doses_is_refused_cleanly(user, logged_in, course):
    medication = course(started=date(2026, 11, 2))
    medication.save()
    M.Dose._default_manager.create(
        user=user, medication=medication, status="taken", at="2026-11-02T08:00:00Z"
    )
    response = logged_in.post(reverse("records:medications_delete", args=[medication.pk]))
    assert response.status_code == 302
    assert M.Medication._default_manager.filter(pk=medication.pk).exists()


def medication_post(**overrides):
    data = {
        "kind": "medication",
        "substance": "Candesartan",
        "strength": "8",
        "unit": "mg",
        "route": "oral",
        "schedule_type": "daily",
        "times": "08:00",
        "started": "2026-11-01",
        "with_food": "",
    }
    data.update(overrides)
    return data


def test_an_overlap_that_predates_the_edit_does_not_block_a_split(user, logged_in, course):
    earlier = course(started="2026-11-01", stopped="2026-11-10")
    earlier.save()
    overlapping = course(started="2026-11-03")
    overlapping.save()

    response = logged_in.post(
        reverse("records:medications_edit", args=[overlapping.pk]),
        medication_post(started="2026-11-03", change_date="2026-11-20"),
    )

    assert response.status_code == 303
    assert M.Medication._default_manager.filter(user=user).count() == 3
    overlapping.refresh_from_db()
    assert overlapping.stopped == date(2026, 11, 19)


def test_an_unreadable_status_does_not_turn_a_dismissed_course_into_an_overlap(user, course):
    dismissed = course(substance="Ramipril", started="2026-11-01")
    dismissed.verification_status = "refuted"
    dismissed.save()
    course(substance="Ramipril", started="2026-11-01").save()

    form = F.MedicationForm(
        user=user,
        instance=dismissed,
        data=medication_post(substance="Ramipril", strength="", verification_status="dismissed"),
    )

    assert not form.is_valid()
    assert "verification_status" in form.errors
    assert str(R.COURSE_OVERLAP) not in str(form.errors)


def test_a_schedule_only_change_splits_the_course(user, logged_in, course, known_since):
    medication = course(started=date(2026, 11, 1))
    medication.save()
    known_since(medication)
    response = logged_in.post(
        reverse("records:medications_edit", args=[medication.pk]),
        medication_post(times="20:00", change_date="2026-11-04"),
    )
    assert response.status_code == 303
    old, new = M.Medication._default_manager.filter(user=user).order_by("started")
    assert old.stopped == date(2026, 11, 3)
    assert old.schedule["times"] == ["08:00"]
    assert new.started == date(2026, 11, 4)
    assert new.schedule["times"] == ["20:00"]
    slots = S.expected_doses_for_user(user, date(2026, 11, 1), date(2026, 11, 7))
    assert len({slot["date"] for slot in slots}) == 7


def test_a_course_can_be_stopped_from_the_form(user, logged_in, course):
    medication = course(started=date(2026, 11, 1), strength=Decimal("8"))
    medication.save()
    response = logged_in.post(
        reverse("records:medications_edit", args=[medication.pk]),
        medication_post(stopped="2026-11-20"),
    )
    assert response.status_code == 303
    assert M.Medication._default_manager.get(pk=medication.pk).stopped == date(2026, 11, 20)


def test_stopping_before_starting_is_a_field_error(user, logged_in, course):
    medication = course(started=date(2026, 11, 1), strength=Decimal("8"))
    medication.save()
    response = logged_in.post(
        reverse("records:medications_edit", args=[medication.pk]),
        medication_post(stopped="2026-10-01"),
    )
    assert response.status_code == 200
    assert M.Medication._default_manager.get(pk=medication.pk).stopped is None


def test_editing_an_earlier_stopped_course_is_allowed(user, logged_in, course):
    old = course(started=date(2026, 1, 1), stopped=date(2026, 1, 31))
    old.save()
    new = course(started=date(2026, 3, 1))
    new.save()
    response = logged_in.post(
        reverse("records:medications_edit", args=[old.pk]),
        medication_post(started="2026-01-01", stopped="2026-01-31", purpose_note="checked"),
    )
    assert response.status_code == 303
    assert M.Medication._default_manager.get(pk=old.pk).stopped == date(2026, 1, 31)


def test_a_malformed_schedule_type_is_a_field_error(user, logged_in, course):
    medication = course(started=date(2026, 11, 1), strength=Decimal("8"))
    medication.save()
    response = logged_in.post(
        reverse("records:medications_edit", args=[medication.pk]),
        medication_post(schedule_type="hourly", change_date="2026-11-04"),
    )
    assert response.status_code == 200


def test_note_tags_are_persisted(user, logged_in):
    response = logged_in.post(
        reverse("records:notes_new"),
        {"at": "2026-11-02T08:00", "body": "Felt fine", "tags": "training, sleep"},
    )
    assert response.status_code == 303
    assert M.Note._default_manager.get(user=user).tags == ["training", "sleep"]


def test_injury_limits_are_persisted(user, logged_in):
    response = logged_in.post(
        reverse("records:injuries_new"),
        {
            "area": "knee",
            "side": "left",
            "since_precision": "day",
            "status": "active",
            "verification_status": "confirmed",
            "limits": "avoid squat\ncaution overhead press",
        },
    )
    assert response.status_code == 303
    assert M.Injury._default_manager.get(user=user).limits == [
        {"pattern": "squat", "kind": "avoid"},
        {"pattern": "overhead", "kind": "caution", "exercise": "press"},
    ]


def test_program_workout_types_are_persisted(user, logged_in):
    response = logged_in.post(
        reverse("records:programs_new"),
        {"name": "Base", "workout_types": "strength_training, Running!"},
    )
    assert response.status_code == 303
    assert M.Program._default_manager.get(user=user).workout_types == [
        "strength_training",
        "running",
    ]


def test_a_non_numeric_measurement_is_a_field_error_not_a_500(user, logged_in):
    response = logged_in.post(
        reverse("records:measurements_new"),
        {"metric": "body_weight", "value": "abc", "at": "2026-11-02T08:00"},
    )
    assert response.status_code == 200
    assert not M.Measurement._default_manager.filter(user=user).exists()


def test_an_outlier_is_stored_with_a_warning(user, logged_in):
    response = logged_in.post(
        reverse("records:measurements_new"),
        {"metric": "body_weight", "value": "450", "at": "2026-11-02T08:00"},
        follow=True,
    )
    assert response.status_code == 200
    assert M.Measurement._default_manager.get(user=user).value == Decimal("450")
    assert "usual range" in response.content.decode()


def test_blood_pressure_components_are_not_listed_alone(user, logged_in):
    logged_in.post(
        reverse("records:measurements_new"),
        {
            "metric": "blood_pressure",
            "systolic": 120,
            "diastolic": 80,
            "at": "2026-11-02T08:00",
        },
    )
    panel = M.Measurement._default_manager.get(user=user, metric="blood_pressure")
    component = panel.components.first()
    listing = logged_in.get(reverse("records:measurements_list"))
    assert len(listing.context["rows"]) == 1  # the panel only; its numbers are components
    component_url = reverse("records:measurements_detail", args=[component.pk])
    assert logged_in.get(component_url).status_code == 404
    detail = logged_in.get(reverse("records:measurements_detail", args=[panel.pk]))
    assert "120" in detail.content.decode()


def test_medication_detail_shows_the_schedule_in_words(user, logged_in, course):
    medication = course(started=date(2026, 11, 2))
    medication.save()
    detail_url = reverse("records:medications_detail", args=[medication.pk])
    body = logged_in.get(detail_url).content.decode()
    assert "daily at 08:00" in body
    assert "{&#x27;type&#x27;" not in body


# --- Second review round ---------------------------------------------------------------


def test_a_new_medication_course_can_be_created_through_the_form(user, logged_in):
    response = logged_in.post(reverse("records:medications_new"), medication_post())
    assert response.status_code == 303
    course = M.Medication._default_manager.get(user=user)
    assert course.substance == "Candesartan"
    assert course.user == user


def test_checkin_renders_a_radio_group_per_rating(logged_in):
    body = logged_in.get(reverse("records:quick_checkin")).content.decode()
    for field in ("energy", "mood", "hunger", "soreness", "sleep_quality", "stress"):
        assert body.count(f'name="{field}"') == 5
    assert body.count('type="radio"') == 30


def test_a_symptom_without_severity_is_saved(logged_in, user):
    response = logged_in.post(
        reverse("records:quick_symptom"),
        {"name": "Headache", "severity": "", "side": "na", "onset_at": "2026-11-02T08:00"},
    )
    assert response.status_code == 303
    assert M.Symptom._default_manager.get(user=user).severity is None


def test_a_course_change_keeps_the_submitted_stop_date(user, logged_in, course):
    medication = course(started=date(2026, 11, 1))
    medication.save()
    response = logged_in.post(
        reverse("records:medications_edit", args=[medication.pk]),
        medication_post(change_date="2026-11-04", stopped="2026-11-10"),
    )
    assert response.status_code == 303
    old, new = M.Medication._default_manager.filter(user=user).order_by("started")
    assert old.stopped == date(2026, 11, 3)
    assert new.started == date(2026, 11, 4)
    assert new.stopped == date(2026, 11, 10)


def test_a_stop_date_before_the_change_date_is_a_field_error(user, logged_in, course):
    medication = course(started=date(2026, 11, 1))
    medication.save()
    response = logged_in.post(
        reverse("records:medications_edit", args=[medication.pk]),
        medication_post(change_date="2026-11-04", stopped="2026-11-02"),
    )
    assert response.status_code == 200
    assert M.Medication._default_manager.filter(user=user).count() == 1


def test_a_panel_edit_replaces_its_components_and_keeps_the_panel(user, logged_in):
    logged_in.post(
        reverse("records:measurements_new"),
        {
            "metric": "blood_pressure",
            "systolic": 120,
            "diastolic": 80,
            "at": "2026-11-02T08:00",
        },
    )
    panel = M.Measurement._default_manager.get(user=user, metric="blood_pressure")
    edit_url = reverse("records:measurements_edit", args=[panel.pk])
    form_page = logged_in.get(edit_url).content.decode()
    assert 'value="120"' in form_page and 'value="80"' in form_page
    response = logged_in.post(
        edit_url,
        {"metric": "blood_pressure", "systolic": 118, "diastolic": 78, "at": "2026-11-02T08:00"},
    )
    assert response.status_code == 303
    assert panel.components.get(metric="systolic_bp").value == 118
    assert panel.components.get(metric="diastolic_bp").value == 78
    assert M.Measurement._default_manager.filter(user=user).count() == 3  # panel + two numbers
    delete_url = reverse("records:measurements_delete", args=[panel.pk])
    assert logged_in.post(delete_url).status_code == 303
    assert not M.Measurement._default_manager.filter(user=user).exists()


def test_prn_courses_have_a_log_button(user, logged_in, course):
    prn = course(schedule={"type": "prn", "max_per_day": 2})
    prn.save()
    body = logged_in.get(reverse("records:quick_dose")).content.decode()
    assert "Candesartan" in body
    for _ in range(2):
        response = logged_in.post(
            reverse("records:quick_dose"), {"medication_id": prn.pk, "status": "taken"}
        )
        assert response.status_code == 303
    assert M.Dose._default_manager.filter(user=user).count() == 2


@pytest.fixture
def saved_course(user, known_since):
    def make(**overrides):
        values = {
            "user": user,
            "substance": "Candesartan",
            "schedule": {"type": "daily", "times": ["08:00"]},
            "started": date(2026, 11, 2),
        }
        values.update(overrides)
        return known_since(M.Medication._default_manager.create(**values), values["started"])

    return make


@pytest.mark.parametrize("day", [date(2026, 3, 29), date(2026, 10, 25)])
def test_a_dose_logged_at_a_dst_boundary_shows_as_logged(user, saved_course, day):
    medication = saved_course(
        schedule={"type": "daily", "times": ["02:30"]}, started=date(2026, 1, 1)
    )
    slot = S.planned_slots(user, day, day)[0]["scheduled_for"]
    M.Dose._default_manager.create(
        user=user, medication=medication, status="taken", at=slot, scheduled_for=slot
    )
    assert S.planned_slots(user, day, day)[0]["status"] == "taken"


def test_a_retired_permission_hands_its_grants_to_the_replacement(user):
    """Dropping the old permission row must not drop what was granted through it.

    An installation that ran 0006 on its own can hold add_period beside add_event, with a user
    or a group granted the retired one; deleting the row alone takes those grants with it.
    """
    migration = importlib.import_module(
        "records.migrations.0007_dose_related_name_and_retired_permissions"
    )
    content_type = ContentType.objects.get_for_model(M.Event)
    retired = Permission.objects.create(
        content_type=content_type, codename="add_period", name="Can add period"
    )
    user.user_permissions.add(retired)
    group = Group.objects.create(name="household")
    group.permissions.add(retired)

    migration.rename_permissions(apps, {"period": "event"}, "default")

    assert not Permission.objects.filter(pk=retired.pk).exists()
    assert user.user_permissions.filter(codename="add_event").exists()
    assert group.permissions.filter(codename="add_event").exists()


def test_the_ui_form_keeps_the_indentation_of_a_note_body(user):
    text = "    indented line\nsecond"
    form = F.NoteForm(data={"at": "2026-11-02T08:00", "body": text, "tags": ""}, user=user)

    assert form.is_valid(), form.errors
    assert form.save().body == text


def test_a_blank_verification_answer_keeps_the_rows_own(user, logged_in, course):
    body = medication_post(verification_status="", substance="Ibuprofen")
    response = logged_in.post(reverse("records:medications_new"), body)

    assert response.status_code == 303
    saved = M.Medication._default_manager.get(user=user)
    assert saved.verification_status in R.VERIFICATION_STATUS


def test_a_blank_verification_answer_still_meets_the_overlap_guard(user, logged_in, course):
    first = logged_in.post(
        reverse("records:medications_new"),
        medication_post(verification_status="", substance="Ibuprofen", started="2026-11-01"),
    )
    assert first.status_code == 303

    second = logged_in.post(
        reverse("records:medications_new"),
        medication_post(verification_status="", substance="Ibuprofen", started="2026-11-02"),
    )

    assert second.status_code == 200
    assert M.Medication._default_manager.filter(user=user).count() == 1


def test_the_delete_audit_names_the_row_it_removed(user, logged_in, make_row):
    row = make_row("allergies")

    logged_in.post(reverse("records:allergies_delete", args=[row.pk]))

    entry = M.AuditEntry._default_manager.get(user=user, action="delete")
    assert entry.object_id == str(row.pk)
    assert entry.object_kind == "records.Allergy"


def test_splitting_a_course_is_audited_as_the_create_it_is(user, logged_in, course):
    medication = course(started=date(2026, 11, 1))
    medication.save()

    logged_in.post(
        reverse("records:medications_edit", args=[medication.pk]),
        medication_post(times="20:00", change_date="2026-11-04"),
    )

    actions = {
        (entry.action, entry.object_id) for entry in M.AuditEntry._default_manager.filter(user=user)
    }
    split = M.Medication._default_manager.get(user=user, started=date(2026, 11, 4))
    assert ("create", str(split.pk)) in actions
    assert ("update", str(medication.pk)) in actions
    assert ("update", str(split.pk)) not in actions


def test_a_row_outside_the_vocabulary_is_repaired_by_an_ordinary_edit(user, logged_in):
    condition = M.Condition._default_manager.create(
        user=user, name="Asthma", verification_status=""
    )

    response = logged_in.post(
        reverse("records:conditions_edit", args=[condition.pk]),
        {
            "name": "Asthma",
            "since_precision": "day",
            "status": "active",
            "verification_status": "",
        },
    )

    assert response.status_code == 303
    condition.refresh_from_db()
    assert condition.verification_status == "confirmed"


def test_a_correction_landing_mid_a_course_split_is_refused(user, logged_in, course):
    medication = course(started=date(2026, 11, 1))
    medication.save()
    original = F.MedicationForm.is_valid

    def land_a_correction(form):
        allowed = original(form)
        M.Medication._default_manager.filter(pk=medication.pk).update(valid_until=timezone.now())
        return allowed

    with mock.patch.object(F.MedicationForm, "is_valid", land_a_correction):
        response = logged_in.post(
            reverse("records:medications_edit", args=[medication.pk]),
            medication_post(times="20:00", change_date="2026-11-04"),
        )

    assert response.status_code == 303
    medication.refresh_from_db()
    assert medication.stopped is None
    assert M.Medication._default_manager.filter(user=user).count() == 1


def test_a_course_that_lands_after_validation_refuses_the_split(user):
    original = M.Medication._default_manager.create(
        user=user,
        substance="Ramipril",
        schedule={"type": "daily", "times": ["08:00"]},
        started=date(2026, 11, 2),
    )
    form = F.MedicationForm(
        user=user,
        instance=original,
        data={
            "kind": "medication",
            "substance": "Ramipril",
            "strength": "16",
            "unit": "mg",
            "route": "oral",
            "schedule_type": "daily",
            "times": "08:00",
            "started": "2026-11-02",
            "change_date": "2026-11-10",
            "with_food": "",
        },
    )
    assert form.is_valid(), form.errors
    M.Medication._default_manager.create(
        user=user,
        substance="Ramipril",
        schedule={"type": "daily", "times": ["08:00"]},
        started=date(2026, 11, 20),
    )

    with pytest.raises(ValidationError):
        form.save()


def test_a_refused_split_redirects_to_the_row_it_started_from(user):
    view = V.RecordUpdate()
    view.object = M.Medication(user=user)
    view.kwargs = {"pk": 7}
    view.success_url_name = "records:medications_detail"

    assert view.get_success_url() == reverse("records:medications_detail", args=[7])


def test_an_overlapping_course_is_reported_once(user):
    M.Medication._default_manager.create(
        user=user,
        substance="Ramipril",
        schedule={"type": "daily", "times": ["08:00"]},
        started=date(2026, 11, 2),
    )
    form = F.MedicationForm(
        user=user,
        data={
            "kind": "medication",
            "substance": "Ramipril",
            "strength": "5",
            "unit": "mg",
            "route": "oral",
            "schedule_type": "daily",
            "times": "08:00",
            "started": "2026-11-02",
            "with_food": "",
        },
    )

    assert not form.is_valid()
    assert len(form.errors["__all__"]) == 1


def test_the_split_refusal_is_translated(user):
    original = M.Medication._default_manager.create(
        user=user,
        substance="Ramipril",
        schedule={"type": "daily", "times": ["08:00"]},
        started=date(2026, 11, 2),
    )
    M.Medication._default_manager.filter(pk=original.pk).update(valid_until=timezone.now())
    original.refresh_from_db()
    form = F.MedicationForm(
        user=user,
        instance=original,
        data={
            "kind": "medication",
            "substance": "Ramipril",
            "strength": "16",
            "unit": "mg",
            "route": "oral",
            "schedule_type": "daily",
            "times": "08:00",
            "started": "2026-11-02",
            "change_date": "2026-11-10",
            "with_food": "",
        },
    )
    assert form.is_valid(), form.errors

    with translation.override("sv"), pytest.raises(ValidationError) as caught:
        form.save()

    assert str(caught.value.messages[0]) == (
        "En rättelse ersatte den här kuren; redigera ersättningen i stället."
    )


def test_a_split_that_renames_the_course_checks_the_new_substance(user):
    original = M.Medication._default_manager.create(
        user=user,
        substance="Ramipril",
        schedule={"type": "daily", "times": ["08:00"]},
        started=date(2026, 11, 2),
    )
    form = F.MedicationForm(
        user=user,
        instance=original,
        data={
            "kind": "medication",
            "substance": "Amlodipine",
            "strength": "10",
            "unit": "mg",
            "route": "oral",
            "schedule_type": "daily",
            "times": "08:00",
            "started": "2026-11-02",
            "change_date": "2026-11-10",
            "with_food": "",
        },
    )
    assert form.is_valid(), form.errors
    M.Medication._default_manager.create(
        user=user,
        substance="Amlodipine",
        schedule={"type": "daily", "times": ["08:00"]},
        started=date(2026, 12, 1),
    )

    with pytest.raises(ValidationError):
        form.save()

    assert M.Medication._default_manager.filter(substance="Amlodipine").count() == 1


def test_a_course_that_lands_after_validation_refuses_the_edit(user):
    original = M.Medication._default_manager.create(
        user=user,
        substance="Metformin",
        strength=Decimal("500"),
        unit="mg",
        schedule={"type": "daily", "times": ["08:00"]},
        started=date(2026, 11, 2),
    )
    form = F.MedicationForm(
        user=user,
        instance=original,
        data=medication_post(substance="Metformin", strength="500", started="2026-11-02"),
    )
    assert form.is_valid(), form.errors
    M.Medication._default_manager.create(
        user=user,
        substance="Metformin",
        schedule={"type": "daily", "times": ["08:00"]},
        started=date(2026, 11, 2),
    )

    with pytest.raises(ValidationError):
        form.save()

    assert M.Medication._default_manager.filter(substance="Metformin").count() == 2


def test_a_split_that_renames_the_substance_is_checked_over_the_new_range(user, logged_in, course):
    ramipril = course(substance="Ramipril")
    ramipril.save()
    M.Medication._default_manager.create(
        user=user,
        substance="Amlodipine",
        schedule={"type": "daily", "times": ["08:00"]},
        started=date(2026, 11, 2),
        stopped=date(2026, 11, 5),
    )

    response = logged_in.post(
        reverse("records:medications_edit", args=[ramipril.pk]),
        medication_post(
            substance="Amlodipine",
            times="20:00",
            started="2026-11-02",
            change_date="2026-11-10",
        ),
    )

    assert response.status_code == 303
    assert M.Medication._default_manager.filter(
        user=user, substance="Amlodipine", started=date(2026, 11, 10)
    ).exists()


def test_a_dropped_repeat_keeps_its_error_code():
    class Form(F.SafeErrors, forms.Form):
        field = forms.CharField()

    form = Form({"field": ""})

    assert form.errors.as_data()["field"][0].code == "required"


def test_a_course_that_lands_after_validation_refuses_the_create(user):
    form = F.MedicationForm(
        user=user,
        data=medication_post(substance="Metformin", strength="500", started="2026-11-02"),
    )
    assert form.is_valid(), form.errors
    M.Medication._default_manager.create(
        user=user,
        substance="Metformin",
        schedule={"type": "daily", "times": ["08:00"]},
        started=date(2026, 11, 2),
    )

    with pytest.raises(ValidationError):
        form.save()

    assert M.Medication._default_manager.filter(substance="Metformin").count() == 1


def test_a_create_that_loses_the_race_answers_with_the_form(user, logged_in, monkeypatch):
    def refuse(self, commit=True):
        raise ValidationError(R.COURSE_OVERLAP)

    monkeypatch.setattr(F.MedicationForm, "save", refuse)

    response = logged_in.post(reverse("records:medications_new"), medication_post())

    assert response.status_code == 200
    assert str(R.COURSE_OVERLAP) in response.content.decode()
    assert not M.Medication._default_manager.filter(user=user).exists()


def test_a_split_that_moves_the_start_writes_the_posted_start(user, logged_in, course):
    medication = course(substance="Ramipril", started=date(2026, 11, 10))
    medication.save()

    response = logged_in.post(
        reverse("records:medications_edit", args=[medication.pk]),
        medication_post(
            substance="Ramipril", times="20:00", started="2026-11-01", change_date="2026-11-05"
        ),
    )

    assert response.status_code == 303
    medication.refresh_from_db()
    assert (medication.started, medication.stopped) == (date(2026, 11, 1), date(2026, 11, 4))
    started = M.Medication._default_manager.exclude(pk=medication.pk).get()
    assert (started.started, started.stopped) == (date(2026, 11, 5), None)


def test_a_course_the_api_stored_with_no_times_is_still_editable(user, logged_in):
    medication = M.Medication._default_manager.create(
        user=user,
        substance="Ramipril",
        schedule={"type": "daily", "times": []},
        started=date(2026, 11, 1),
    )

    response = logged_in.post(
        reverse("records:medications_edit", args=[medication.pk]),
        medication_post(substance="Ramipril", strength="", unit="", route="", times=""),
    )

    assert response.status_code == 303
    assert M.Medication._default_manager.filter(user=user).count() == 1


def test_a_delete_whose_model_refuses_is_not_reported_as_a_correction_clash(user, api, monkeypatch):
    def refuse(self, *args, **kwargs):
        raise ValidationError("refused")

    monkeypatch.setattr(M.Goal, "delete", refuse)
    target = M.Goal._default_manager.create(
        user=user, metric="weight", direction="decrease", target=80
    )

    response = api.delete(f"/api/v1/goals/{target.pk}")

    assert response.status_code == 500
    assert response.json()["error"]["code"] == "internal_error"


def test_a_ui_delete_whose_model_refuses_is_not_reported_as_a_correction_clash(
    user, logged_in, course, monkeypatch
):
    target = course()
    target.save()

    def refuse(self, *args, **kwargs):
        raise ValidationError("refused")

    monkeypatch.setattr(M.Medication, "delete", refuse)

    with pytest.raises(ValidationError):
        logged_in.post(reverse("records:medications_delete", args=[target.pk]))


def test_the_purge_audit_is_written_inside_the_erasure(user, logged_in, monkeypatch):
    M.Goal._default_manager.create(user=user, metric="weight", direction="decrease", target=80)

    def explode(*args, **kwargs):
        raise RuntimeError("audit unavailable")

    monkeypatch.setattr(V, "audit", explode)

    with pytest.raises(RuntimeError):
        logged_in.post(reverse("records:purge"), {"confirm": "purge"})

    assert M.Goal._default_manager.filter(user=user).count() == 1


def test_a_purge_takes_the_copies_a_delete_kept(user, logged_in):
    M.Goal._default_manager.create(user=user, metric="weight", direction="decrease", target=80)
    V.audit(user, "delete", "records.Goal", "1", detail={"snapshot": {"metric": "weight"}})
    V.audit(user, "create", "records.Goal", "1")

    logged_in.post(reverse("records:purge"), {"confirm": "purge"})

    assert not M.AuditEntry._default_manager.filter(detail__has_key="snapshot").exists()
    assert M.AuditEntry._default_manager.filter(action="purge").exists()
    assert M.AuditEntry._default_manager.filter(action="create").exists()


def test_a_split_that_widens_the_old_course_into_another_one_is_refused(user, logged_in, course):
    current = course(substance="Ramipril", started=date(2026, 6, 1))
    current.save()
    M.Medication._default_manager.create(
        user=user,
        substance="Ramipril",
        schedule={"type": "daily", "times": ["08:00"]},
        started=date(2026, 2, 1),
        stopped=date(2026, 5, 31),
    )

    response = logged_in.post(
        reverse("records:medications_edit", args=[current.pk]),
        medication_post(
            substance="Ramipril", times="20:00", started="2026-03-01", change_date="2026-07-01"
        ),
    )

    assert response.status_code == 303
    current.refresh_from_db()
    assert (current.started, current.stopped) == (date(2026, 6, 1), None)
    assert M.Medication._default_manager.filter(user=user).count() == 2


@pytest.mark.parametrize("earlier", ["Ramipril", "Amlodipine"])
@pytest.mark.parametrize("submitted", ["Ramipril", "Amlodipine"])
@pytest.mark.parametrize("status", ["confirmed", "refuted"])
def test_a_split_judges_the_old_window_by_its_own_row(
    earlier, submitted, status, user, logged_in, course
):
    current = course(substance="Ramipril", started="2026-06-01")
    current.save()
    M.Medication._default_manager.create(
        user=user,
        substance=earlier,
        schedule={"type": "daily", "times": ["08:00"]},
        started=date(2026, 2, 1),
        stopped=date(2026, 5, 31),
    )

    response = logged_in.post(
        reverse("records:medications_edit", args=[current.pk]),
        medication_post(
            substance=submitted,
            times="20:00",
            started="2026-03-01",
            change_date="2026-07-01",
            verification_status=status,
        ),
    )

    # The row the split leaves behind keeps its own substance and its own dismissal, so only
    # the earlier course of that substance decides whether the wider window is refused.
    refused = earlier == "Ramipril"
    current.refresh_from_db()
    assert response.status_code == 303
    assert (current.started, current.stopped) == (
        (date(2026, 6, 1), None) if refused else (date(2026, 3, 1), date(2026, 6, 30))
    )
    assert M.Medication._default_manager.filter(started=date(2026, 7, 1)).exists() is not refused


def test_a_day_without_a_time_lands_at_that_day_s_midnight(user):
    row = M.Appointment(user=user, at=timezone.now(), on=date(1999, 1, 1))

    row.full_clean()

    assert row.at == M.account_midnight(date(1999, 1, 1))


def test_a_day_whose_midnight_the_clocks_skip_starts_when_they_jump():
    cairo = ZoneInfo("Africa/Cairo")

    with timezone.override(cairo):
        at = M.account_midnight(date(2024, 4, 26))

    assert at == datetime(2024, 4, 26, 1, 0, tzinfo=cairo)
