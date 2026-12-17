"""Server-rendered UI: GET renders, POST validates and redirects (303)."""

import hashlib
import json
import zipfile
from datetime import date, datetime
from decimal import Decimal
from functools import partial
from io import BytesIO
from urllib.parse import urlencode

from django.apps import apps
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.core.serializers.json import DjangoJSONEncoder
from django.db import IntegrityError, transaction
from django.db.models import Count, Min, ProtectedError, Q
from django.forms import formset_factory
from django.http import (
    Http404,
    HttpResponse,
    HttpResponseBadRequest,
    HttpResponseNotAllowed,
    HttpResponsePermanentRedirect,
    HttpResponseRedirect,
    JsonResponse,
)
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils import formats, timezone
from django.utils.dateparse import parse_datetime
from django.utils.translation import gettext, gettext_lazy
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET
from django.views.generic import CreateView, DeleteView, DetailView, ListView, UpdateView

from health_info.releases import update_available
from records import forms as F
from records import importing, summary
from records import models as M
from records import registries as R
from records import schedule as S


def see_other(url):
    return HttpResponse(status=303, headers={"Location": url})


def audit(user, action, kind, object_id="", detail=None):
    M.AuditEntry._default_manager.create(
        user=user, action=action, object_kind=kind, object_id=str(object_id), detail=detail or {}
    )


def delete_row(user, obj):
    """Delete one owner row and log what it held; the refusal text when a row cannot go."""
    if getattr(obj, "locked", False):
        return gettext("This entry is locked; unlock it before deleting it.")
    pk, kind, restored = obj.pk, obj._meta.label, getattr(obj, "corrects_id", None)
    undo_conflict = False
    try:
        with transaction.atomic():
            # Read under the write lock: a component changed between the copy and the delete
            # would be missing from the one copy the audit keeps.
            snapshot = M.snapshot_of(obj)
            try:
                obj.delete()
            except IntegrityError, ValidationError:
                undo_conflict = restored is not None
                raise
            audit(user, "delete", kind, pk, detail={"snapshot": snapshot})
            if restored is not None:
                audit(user, "update", kind, restored, detail={"undone": True})
    except ProtectedError as exc:
        blocked_by_correction = any(
            type(other) is type(obj) and getattr(other, "corrects_id", None) == pk
            for other in exc.protected_objects
        )
        return (
            gettext("A correction replaces this record; delete that first.")
            if blocked_by_correction
            else gettext("This record is referenced by other rows; remove those first.")
        )
    except IntegrityError, ValidationError:
        if not undo_conflict:
            raise
        return gettext("Undoing this correction would clash with a later record.")
    return ""


def display(obj, name):
    """Human text for one field, without ever defaulting to a raw code."""
    if name == "value" and isinstance(obj, M.Measurement):
        return obj.reading
    if name == "unit" and isinstance(obj, M.Measurement):
        return obj.unit_text or "—"
    if name == "at" and isinstance(obj, M.Appointment) and obj.on is not None:
        return obj.on.isoformat()
    field = obj._meta.get_field(name)
    value = getattr(obj, name)
    if value is None or value == "":
        return "—"
    if name == "metric" and isinstance(value, str):
        try:
            return R.resolve_metric(value).display
        except ValidationError:
            return value
    if name == "unit" and value in R.UNIT_DISPLAY:
        return R.UNIT_DISPLAY[value]
    if getattr(field, "choices", None) and isinstance(value, str):
        return dict(field.choices).get(value, value)
    if isinstance(value, datetime):
        return timezone.localtime(value).strftime("%Y-%m-%d %H:%M")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return format(value.normalize(), "f")
    if isinstance(value, dict) and "type" in value:
        return S.describe_schedule(value)
    if isinstance(value, dict):
        return ", ".join(f"{key}: {val}" for key, val in value.items()) or "—"
    if isinstance(value, list) and value and isinstance(value[0], dict):
        return "; ".join(_limit_text(item) for item in value)
    if isinstance(value, list):
        return ", ".join(str(item) for item in value) or "—"
    return value


def _limit_text(limit):
    text = " ".join(part for part in (limit.get("kind"), limit.get("pattern")) if part)
    if limit.get("exercise"):
        text += f" ({limit['exercise']})"
    return text


def healthz(request):
    return JsonResponse({"status": "ok", "version": settings.APP_VERSION})


@login_required
@require_GET
@never_cache
def release_status(request):
    return JsonResponse({"update_available": update_available()})


# --- Generic owner-scoped views --------------------------------------------------------


def _sort_url(request, value):
    query = request.GET.copy()
    query.pop("page", None)
    query["sort"] = value
    return f"{request.path}?{query.urlencode()}"


def sort_rows(request, queryset, columns, default, ties=("-pk",)):
    """Order a list by the column a click names, and give each header its own link.

    A click sorts descending first, because the rows people look for are the recent ones;
    clicking the column already in order turns it around. An unknown key is the default, and
    only a displayed column is a key at all: a sort field outside them joins the GROUP BY of a
    grouped list, which splits a panel into one row per result. The tie-break names follow the
    sort field and may only be fields the list already groups by, for the same reason.
    """
    fields = {field.name for field in queryset.model._meta.concrete_fields}
    fields |= set(queryset.query.annotations)
    keys = {name for _, name in columns if name in fields}
    asked = request.GET.get("sort", "")
    descending = asked.startswith("-")
    key = asked[1:] if descending else asked
    if key not in keys:
        key, descending = default.lstrip("-"), default.startswith("-")
    order = [f"-{key}" if descending else key]
    order += [name for name in ties if name.lstrip("-") != key]
    ordered = queryset.order_by(*order)
    headers = [
        {
            "label": label,
            "url": _sort_url(request, name if name == key and descending else f"-{name}")
            if name in keys
            else "",
            "state": ("descending" if descending else "ascending") if name == key else "",
        }
        for label, name in columns
    ]
    return ordered, headers, f"-{key}" if descending else key


class OwnedMixin:
    model = None
    queryset_filter = {}

    def get_queryset(self):
        return super().get_queryset().filter(user=self.request.user, **self.queryset_filter)


class RecordList(LoginRequiredMixin, OwnedMixin, ListView):
    template_name = "records/list.html"
    paginate_by = 50
    title = ""
    columns = ()
    detail_url_name = None
    new_url_name = None
    # Related rows the columns read, so a list of panels does not query per row.
    prefetch = ()
    empty_text = gettext_lazy("Nothing recorded yet.")

    @property
    def source_filter(self):
        source = self.request.GET.get("source", "")
        return source if source in R.SOURCE else ""

    @property
    def can_be_corrected(self):
        return issubclass(self.model, M.Correctable)

    @property
    def corrected_filter(self):
        asked = self.request.GET.get("corrected") == "hide"
        return "hide" if asked and self.can_be_corrected else ""

    @property
    def default_sort(self):
        return (self.ordering or self.model._meta.ordering)[0]

    def get_queryset(self):
        queryset = super().get_queryset()
        if self.source_filter:
            queryset = queryset.filter(source=self.source_filter)
        if self.corrected_filter:
            queryset = M.current_rows(queryset)
        if self.prefetch:
            queryset = queryset.prefetch_related(*self.prefetch)
        queryset, self.headers, self.sort = sort_rows(
            self.request, queryset, self.columns, self.default_sort
        )
        return queryset

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(
            title=self.title,
            columns=self.headers,
            column_labels=[header["label"] for header in self.headers],
            sort=self.sort,
            rows=[
                {
                    "cells": [display(obj, name) for _, name in self.columns],
                    "source": obj.source,
                    "reported_by": obj.reported_by,
                    "corrected": getattr(obj, "valid_until", None) is not None,
                    "detail_url": reverse(self.detail_url_name, args=[obj.pk])
                    if self.detail_url_name
                    else None,
                }
                for obj in context["object_list"]
            ],
            new_url=reverse(self.new_url_name) if self.new_url_name else None,
            empty_text=self.empty_text,
            source_filter=self.source_filter,
            can_be_corrected=self.can_be_corrected,
            corrected_filter=self.corrected_filter,
        )
        return context


class RecordDetail(LoginRequiredMixin, OwnedMixin, DetailView):
    template_name = "records/detail.html"
    title = ""
    detail_fields = ()
    edit_url_name = None
    delete_url_name = None
    detail_actions = None
    related = None

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        rows = [
            (name.replace("_", " ").capitalize(), display(self.object, name))
            for name in self.detail_fields
        ]
        if getattr(self.object, "valid_until", None):
            rows.append((gettext_lazy("Valid until"), display(self.object, "valid_until")))
        context.update(
            title=self.title,
            rows=rows,
            edit_url=self._edit_url(),
            delete_url=reverse(self.delete_url_name, args=[self.object.pk])
            if self.delete_url_name
            else None,
            source=self.object.source,
            reported_by=self.object.reported_by,
            detail_actions=self.detail_actions(self.object) if self.detail_actions else [],
            related=self.related(self.object) if self.related else None,
        )
        return context

    def _edit_url(self):
        if not self.edit_url_name or getattr(self.object, "valid_until", None) is not None:
            return None
        return reverse(self.edit_url_name, args=[self.object.pk])


class RecordCreate(LoginRequiredMixin, CreateView):
    template_name = "records/form.html"
    title = ""
    success_url_name = ""
    cancel_url_name = "records:dashboard"

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["user"] = self.request.user
        return kwargs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(
            title=self.title, submit_label=gettext("Save"), cancel_url=reverse(self.cancel_url_name)
        )
        return context

    def get_success_url(self):
        return reverse(self.success_url_name, args=[self.object.pk])

    def post(self, request, *args, **kwargs):
        # The row and the audit rows that name it are one write: a failed audit leaves nothing.
        with transaction.atomic():
            return super().post(request, *args, **kwargs)

    def form_valid(self, form):
        try:
            self.object = form.save()
        except ValidationError as exc:
            form.add_error(None, " ".join(exc.messages))
            return self.form_invalid(form)
        audit(self.request.user, "create", self.object._meta.label, self.object.pk)
        if getattr(self.object, "verification_status", None) == "refuted":
            # A row can be created already dismissed; the queue needs the moment it was.
            audit(self.request.user, "review_dismiss", self.object._meta.label, self.object.pk)
        notify_warnings(self.request, form)
        messages.success(self.request, gettext("Saved."))
        return HttpResponseRedirect(self.get_success_url(), status=303)


class RecordUpdate(LoginRequiredMixin, OwnedMixin, UpdateView):
    template_name = "records/form.html"
    title = ""
    success_url_name = ""

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["user"] = self.request.user
        return kwargs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(
            title=self.title,
            submit_label=gettext("Save"),
            cancel_url=reverse(self.success_url_name, args=[self.object.pk]),
        )
        return context

    def get_success_url(self):
        # A split nils this row's id before it inserts the new one, so the redirect cannot
        # depend on it alone.
        return reverse(self.success_url_name, args=[self.object.pk or self.kwargs["pk"]])

    def post(self, request, *args, **kwargs):
        # The row this form read and the row it writes back share one transaction, so a
        # client writing the same record cannot land in between and be overwritten by it.
        with transaction.atomic():
            return super().post(request, *args, **kwargs)

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return self.handle_no_permission()
        self.object = self.get_object()
        if getattr(self.object, "valid_until", None) is not None:
            messages.error(
                self.request, gettext("A correction replaced this record; edit its replacement.")
            )
            return see_other(self.get_success_url())
        return super().dispatch(request, *args, **kwargs)

    def form_valid(self, form):
        # Re-checked on the row `post()` read inside its transaction: a correction can land
        # between the check in `dispatch` and this write.
        if getattr(self.object, "valid_until", None) is not None:
            messages.error(
                self.request, gettext("A correction replaced this record; edit its replacement.")
            )
            return see_other(self.get_success_url())
        try:
            self.object = form.save()
        except ValidationError as exc:
            messages.error(self.request, " ".join(exc.messages))
            return see_other(self.get_success_url())
        split_from = getattr(form, "split_from", None)
        if split_from is not None:
            audit(self.request.user, "update", self.object._meta.label, split_from)
        audit(
            self.request.user,
            "create" if split_from is not None else "update",
            self.object._meta.label,
            self.object.pk,
        )
        refuted = getattr(self.object, "verification_status", None) == "refuted"
        if refuted:
            # Recorded like the review page's own Dismiss button, so a later client edit is
            # compared against the moment the owner said no. Saving this form is that moment
            # every time: a row already dismissed and edited since is being reviewed again.
            audit(self.request.user, "review_dismiss", self.object._meta.label, self.object.pk)
        notify_warnings(self.request, form)
        messages.success(self.request, gettext("Saved."))
        return HttpResponseRedirect(self.get_success_url(), status=303)


class RecordDelete(LoginRequiredMixin, OwnedMixin, DeleteView):
    template_name = "records/delete.html"
    title = ""
    success_url_name = ""

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(title=self.title)
        return context

    def get_success_url(self):
        return reverse(self.success_url_name)

    def form_valid(self, form):
        refusal = delete_row(self.request.user, self.object)
        if refusal:
            messages.error(self.request, refusal)
            return HttpResponseRedirect(self.get_success_url())
        messages.success(self.request, gettext("Deleted."))
        return HttpResponseRedirect(self.get_success_url(), status=303)


def notify_warnings(request, form):
    for warning in getattr(form, "warnings", []) or []:
        messages.warning(request, warning)


# --- Resource table: one place ties model, form, columns and routes --------------------


def symptom_actions(symptom):
    """Promote a symptom into the clinical record, with onset and area prefilled."""
    return [
        (label, reverse("records:promote_symptom", args=[symptom.pk, target]))
        for label, target in (
            (gettext_lazy("Make an injury"), "injury"),
            (gettext_lazy("Make a condition"), "condition"),
        )
    ]


def dose_rows(course):
    """The newest doses a course logged, ten at most, a dated-out one badged."""
    columns = [gettext_lazy("When"), gettext_lazy("Status"), gettext_lazy("Amount")]
    doses = course.doses.order_by("-at")[:10]
    return {
        "title": gettext_lazy("Logged doses"),
        "columns": columns,
        "rows": [
            {
                "cells": [
                    (label, display(dose, name))
                    for label, name in zip(columns, ("at", "status", "dose"), strict=True)
                ],
                "detail_url": reverse("records:doses_detail", args=[dose.pk]),
                "source": dose.source,
                "reported_by": dose.reported_by,
                "corrected": dose.valid_until is not None,
                "edit_url": reverse("records:doses_edit", args=[dose.pk])
                if dose.valid_until is None
                else None,
                "delete_url": reverse("records:doses_delete", args=[dose.pk])
                if dose.valid_until is None
                else None,
            }
            for dose in doses
        ],
    }


RESOURCES = {
    "goals": {
        "model": M.Goal,
        "form": F.GoalForm,
        "title": gettext_lazy("Goals"),
        "columns": [
            (gettext_lazy("Metric"), "metric"),
            (gettext_lazy("Direction"), "direction"),
            (gettext_lazy("Target"), "target"),
            (gettext_lazy("Status"), "status"),
        ],
        "detail_fields": [
            "metric",
            "direction",
            "target",
            "target_high",
            "by",
            "review_at",
            "priority",
            "status",
            "baseline_value",
            "baseline_on",
            "note",
            "source",
            "reported_by",
        ],
    },
    "programs": {
        "model": M.Program,
        "form": F.ProgramForm,
        "title": gettext_lazy("Programmes"),
        "columns": [
            (gettext_lazy("Name"), "name"),
            (gettext_lazy("Phase"), "phase"),
            (gettext_lazy("Started"), "started"),
            (gettext_lazy("Sessions a week"), "sessions_per_week"),
        ],
        "detail_fields": [
            "name",
            "phase",
            "started",
            "ended",
            "sessions_per_week",
            "deload_every_weeks",
            "progression",
            "workout_types",
        ],
        "ordering": ("-created_at", "-pk"),
    },
    "conditions": {
        "model": M.Condition,
        "form": F.ConditionForm,
        "title": gettext_lazy("Conditions"),
        "columns": [
            (gettext_lazy("Name"), "name"),
            (gettext_lazy("Since"), "since"),
            (gettext_lazy("Status"), "status"),
            (gettext_lazy("Verified"), "verification_status"),
        ],
        "detail_fields": [
            "name",
            "code",
            "since",
            "since_precision",
            "status",
            "verification_status",
            "severity",
            "abatement",
            "note",
            "practitioner",
            "source",
            "reported_by",
        ],
    },
    "injuries": {
        "model": M.Injury,
        "form": F.InjuryForm,
        "title": gettext_lazy("Injuries"),
        "columns": [
            (gettext_lazy("Area"), "area"),
            (gettext_lazy("Side"), "side"),
            (gettext_lazy("Status"), "status"),
            (gettext_lazy("Verified"), "verification_status"),
        ],
        "detail_fields": [
            "area",
            "side",
            "since",
            "since_precision",
            "status",
            "verification_status",
            "mechanism",
            "rehab",
            "limits",
            "source",
            "reported_by",
        ],
    },
    "allergies": {
        "model": M.Allergy,
        "form": F.AllergyForm,
        "title": gettext_lazy("Allergies"),
        "columns": [
            (gettext_lazy("Substance"), "substance"),
            (gettext_lazy("Type"), "type"),
            (gettext_lazy("Severity"), "severity"),
            (gettext_lazy("Verified"), "verification_status"),
        ],
        "detail_fields": [
            "substance",
            "type",
            "reaction",
            "severity",
            "criticality",
            "verification_status",
            "note",
            "source",
            "reported_by",
        ],
    },
    "medications": {
        "model": M.Medication,
        "form": F.MedicationForm,
        "title": gettext_lazy("Medications"),
        "columns": [
            (gettext_lazy("Substance"), "substance"),
            (gettext_lazy("Strength"), "strength"),
            (gettext_lazy("Unit"), "unit"),
            (gettext_lazy("Route"), "route"),
            (gettext_lazy("Started"), "started"),
            (gettext_lazy("Stopped"), "stopped"),
            (gettext_lazy("Verified"), "verification_status"),
        ],
        "detail_fields": [
            "kind",
            "substance",
            "verification_status",
            "strength",
            "unit",
            "route",
            "schedule",
            "started",
            "stopped",
            "indication",
            "practitioner",
            "purpose_note",
            "source",
            "reported_by",
        ],
        "related": dose_rows,
    },
    "vaccinations": {
        "model": M.Vaccination,
        "form": F.VaccinationForm,
        "title": gettext_lazy("Vaccinations"),
        "columns": [
            (gettext_lazy("Vaccine"), "vaccine"),
            (gettext_lazy("Status"), "status"),
            (gettext_lazy("Verified"), "verification_status"),
            (gettext_lazy("At"), "at"),
        ],
        "detail_fields": [
            "vaccine",
            "status",
            "verification_status",
            "dose_number",
            "lot",
            "at",
            "site",
            "note",
            "source",
            "reported_by",
        ],
    },
    "practitioners": {
        "model": M.Practitioner,
        "form": F.PractitionerForm,
        "title": gettext_lazy("Practitioners"),
        "columns": [
            (gettext_lazy("Name"), "name"),
            (gettext_lazy("Specialty"), "specialty"),
            (gettext_lazy("Organisation"), "organisation"),
        ],
        "detail_fields": ["name", "specialty", "organisation", "contact"],
    },
    "appointments": {
        "model": M.Appointment,
        "form": F.AppointmentForm,
        "title": gettext_lazy("Appointments"),
        "columns": [
            (gettext_lazy("At"), "at"),
            (gettext_lazy("Practitioner"), "practitioner_name"),
            (gettext_lazy("Status"), "status"),
        ],
        "detail_fields": [
            "at",
            "practitioner",
            "practitioner_name",
            "specialty",
            "place",
            "reason",
            "status",
            "outcome_note",
            "source",
            "reported_by",
        ],
    },
    "events": {
        "model": M.Event,
        "form": F.EventForm,
        "title": gettext_lazy("Events"),
        "columns": [
            (gettext_lazy("Kind"), "kind"),
            (gettext_lazy("Start"), "start"),
            (gettext_lazy("End"), "end"),
        ],
        "detail_fields": ["kind", "start", "end", "note", "source", "reported_by"],
    },
    "measurements": {
        "model": M.Measurement,
        "form": F.MeasurementForm,
        "user_filter": {"parent__isnull": True},
        "prefetch": ("components",),
        "title": gettext_lazy("Measurements"),
        "columns": [
            (gettext_lazy("At"), "at"),
            (gettext_lazy("Metric"), "metric"),
            (gettext_lazy("Value"), "value"),
            (gettext_lazy("Unit"), "unit"),
        ],
        "detail_fields": [
            "metric",
            "value",
            "unit",
            "at",
            "posture",
            "side",
            "fasted",
            "device",
            "note",
        ],
    },
    "symptoms": {
        "model": M.Symptom,
        "form": F.SymptomForm,
        "title": gettext_lazy("Symptoms"),
        "columns": [
            (gettext_lazy("Name"), "name"),
            (gettext_lazy("Onset"), "onset_at"),
            (gettext_lazy("Severity"), "severity"),
            (gettext_lazy("Area"), "body_area"),
        ],
        "detail_fields": [
            "name",
            "severity",
            "interference",
            "onset_at",
            "resolved_at",
            "body_area",
            "side",
            "trigger",
            "note",
            "source",
            "reported_by",
        ],
        "detail_actions": symptom_actions,
    },
    "checkins": {
        "model": M.Checkin,
        "form": F.CheckinForm,
        "title": gettext_lazy("Check-ins"),
        "columns": [
            (gettext_lazy("At"), "at"),
            (gettext_lazy("Energy"), "energy"),
            (gettext_lazy("Mood"), "mood"),
            (gettext_lazy("Sleep"), "sleep_quality"),
        ],
        "detail_fields": ["at", *R.CHECKIN_FIELDS, "note"],
    },
    "notes": {
        "model": M.Note,
        "form": F.NoteForm,
        "title": gettext_lazy("Notes"),
        "columns": [(gettext_lazy("At"), "at"), (gettext_lazy("Note"), "body")],
        "detail_fields": ["at", "body", "tags", "source", "reported_by"],
    },
}


SINGULAR = {
    "goals": "goal",
    "programs": "programme",
    "conditions": "condition",
    "injuries": "injury",
    "allergies": "allergy",
    "medications": "medication course",
    "vaccinations": "vaccination",
    "practitioners": "practitioner",
    "appointments": "appointment",
    "events": "event",
    "measurements": "measurement",
    "symptoms": "symptom",
    "checkins": "check-in",
    "notes": "note",
}


def resource_views(slug, config):
    """Build the five owner-scoped views for one resource from its single config entry."""
    names = f"records:{slug}"
    singular = SINGULAR[slug]
    list_view = type(
        f"{slug}_list",
        (RecordList,),
        {
            "model": config["model"],
            "title": config["title"],
            "columns": config["columns"],
            "queryset_filter": config.get("user_filter", {}),
            "new_url_name": f"{names}_new",
            "detail_url_name": f"{names}_detail",
            "prefetch": config.get("prefetch", ()),
            "ordering": config.get("ordering"),
        },
    ).as_view()
    detail_view = type(
        f"{slug}_detail",
        (RecordDetail,),
        {
            "model": config["model"],
            "title": SINGULAR[slug].capitalize(),
            "detail_fields": config["detail_fields"],
            "queryset_filter": config.get("user_filter", {}),
            "edit_url_name": f"{names}_edit",
            "delete_url_name": f"{names}_delete",
            "detail_actions": staticmethod(config["detail_actions"])
            if config.get("detail_actions")
            else None,
            "related": staticmethod(config["related"]) if config.get("related") else None,
        },
    ).as_view()
    create_view = type(
        f"{slug}_new",
        (RecordCreate,),
        {
            "model": config["model"],
            "form_class": config["form"],
            "title": f"Add {singular}",
            "success_url_name": f"{names}_detail",
            "cancel_url_name": f"{names}_list",
        },
    ).as_view()
    update_view = type(
        f"{slug}_edit",
        (RecordUpdate,),
        {
            "model": config["model"],
            "form_class": config["form"],
            "title": f"Edit {singular}",
            "success_url_name": f"{names}_detail",
            "queryset_filter": config.get("user_filter", {}),
        },
    ).as_view()
    delete_view = type(
        f"{slug}_delete",
        (RecordDelete,),
        {
            "model": config["model"],
            "title": f"Delete {singular}",
            "success_url_name": f"{names}_list",
            "queryset_filter": config.get("user_filter", {}),
        },
    ).as_view()
    return {
        "list": list_view,
        "detail": detail_view,
        "new": create_view,
        "edit": update_view,
        "delete": delete_view,
    }


RESOURCE_VIEWS = {slug: resource_views(slug, config) for slug, config in RESOURCES.items()}


class MeasurementCreate(RecordCreate):
    """/measurements/new, with ?metric=blood_pressure opening the panel form."""

    model = M.Measurement
    form_class = F.MeasurementForm
    title = "Add measurement"
    success_url_name = "records:measurements_detail"
    cancel_url_name = "records:measurements_list"

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["fixed_metric"] = self._panel_quick().code if self._panel_quick() else None
        return kwargs

    def get_initial(self):
        initial = super().get_initial()
        metric = self._panel_quick()
        if metric is not None:
            initial["metric"] = metric.code
        return initial

    def _panel_quick(self):
        """The panel metric named by ?metric=, which is how the quick path opens this form."""
        metric = R.METRICS.get(self.request.GET.get("metric", ""))
        return metric if metric is not None and metric.use == frozenset({"panel"}) else None


RESOURCE_VIEWS["measurements"]["new"] = MeasurementCreate.as_view()


# --- Labs: one panel page per panel, analytes added in a single form --------------------


def _lab_group(user, row):
    """A panel is the rows sharing a name and a collection time."""
    return M.Lab._default_manager.filter(user=user, panel=row.panel, collected_at=row.collected_at)


def _reference(lab):
    """The bounds this row's own report printed, for a template to format."""
    low, high = lab.ref_low, lab.ref_high
    if low is not None and high is not None:
        return {"low": low, "high": high}
    if high is not None:
        return {"mark": "<", "high": high}
    return {"mark": ">", "low": low} if low is not None else None


def _analyte_code(lab):
    """The fold of what the row printed, which is never older than the code the row stored."""
    return R.canonical_analyte(lab.analyte)


def _family(lab):
    return R.analyte_family(_analyte_code(lab))


def _analyte_value(lab):
    """The number and its censor mark when it has one, so `>90` does not print as `90`."""
    return {"qualifier": lab.qualifier, "value": lab.value, "value_text": lab.value_text}


def _when(value):
    return timezone.localtime(value).strftime("%Y-%m-%d %H:%M") if value else "\u2014"


def _previous_lab_panel(user, panel):
    """The newest saved panel with this name, ordered by analyte."""
    if not panel:
        return []
    newest = (
        M.Lab._default_manager.filter(user=user, panel=panel)
        .order_by("-collected_at")
        .values_list("collected_at", flat=True)
        .first()
    )
    if newest is None:
        return []
    return list(
        M.Lab._default_manager.filter(user=user, panel=panel, collected_at=newest).order_by(
            "analyte"
        )
    )


@login_required
def labs_list(request):
    panels, headers, _ = sort_rows(
        request,
        M.Lab._default_manager.filter(user=request.user)
        .values("panel", "collected_at")
        .annotate(count=Count("id"), first=Min("id")),
        [
            (gettext_lazy("Panel"), "panel"),
            (gettext_lazy("Collected"), "collected_at"),
            (gettext_lazy("Results"), "count"),
        ],
        "-collected_at",
        ties=("panel", "collected_at"),
    )
    page = Paginator(list(panels), 50).get_page(request.GET.get("page"))
    return render(
        request,
        "records/labs_list.html",
        {
            "title": gettext_lazy("Labs"),
            "page_obj": page,
            "panels_open": "page" in request.GET or "sort" in request.GET,
            "panel_columns": headers,
            "panels": [
                {
                    "panel": row["panel"],
                    "collected_at": _when(row["collected_at"]),
                    "count": row["count"],
                    "url": reverse("records:labs_detail", args=[row["first"]]),
                }
                for row in page.object_list
            ],
            "groups": _analyte_groups(request.user),
        },
    )


def _analyte_groups(user):
    """One row per analyte family under its clinical group, newest value first.

    The key ignores case, so a lowercase import groups with the table's spelling; the label
    and the link keep the newest row's spelling, which the analyte page reads the same way.
    """
    counts, newest = {}, {}
    for lab in M.Lab._default_manager.filter(user=user).order_by("-collected_at", "-id"):
        key = _family(lab).casefold()
        counts[key] = counts.get(key, 0) + 1
        newest.setdefault(key, lab)
    rows = [
        {
            "label": _family(lab),
            "unit": lab.unit,
            "reference": _reference(lab),
            "collected_at": lab.collected_at,
            "count": counts[key],
            "url": reverse("records:labs_analyte", args=[_family(lab)]),
            **_analyte_value(lab),
        }
        for key, lab in newest.items()
    ]
    grouped = {family.casefold() for members in R.LAB_GROUPS.values() for family in members}
    groups = []
    for name, members in R.LAB_GROUPS.items():
        folded = {member.casefold() for member in members}
        drawn = [row for row in rows if row["label"].casefold() in folded]
        if drawn:
            groups.append({"label": name, "rows": drawn, "count": len(drawn)})
    other = sorted(
        (row for row in rows if row["label"].casefold() not in grouped), key=lambda r: r["label"]
    )
    if other:
        groups.append({"label": "", "rows": other, "count": len(other)})
    return groups


@login_required
def labs_analyte(request, code):
    """One test's whole history, whatever spelling and specimen each report printed."""
    stored = (
        M.Lab._default_manager.filter(user=request.user)
        .values_list("analyte_code", flat=True)
        .distinct()
    )
    labs = list(
        M.Lab._default_manager.filter(
            user=request.user, analyte_code__in=R.family_codes(code, stored)
        ).order_by("-collected_at", "-id")
    )
    if not labs:
        raise Http404("Unknown analyte")
    family = _family(labs[0])
    rows = [
        {
            "collected_at": lab.collected_at,
            "unit": lab.unit,
            "reference": _reference(lab),
            "outside": _outside_reference(lab),
            "edit_url": reverse("records:labs_edit", args=[lab.pk]),
            "delete_url": reverse("records:labs_delete", args=[lab.pk]),
            **_analyte_value(lab),
        }
        for lab in labs
    ]
    return render(
        request,
        "records/labs_analyte.html",
        {
            "title": family,
            "rows": rows,
            "any_outside": any(row["outside"] for row in rows),
            "reference": _reference(labs[0]),
            "units": sorted({lab.unit for lab in labs if lab.unit}),
            "charts": summary.analyte_charts(labs, family),
        },
    )


@login_required
def labs_detail(request, pk):
    row = get_object_or_404(M.Lab._default_manager.filter(user=request.user), pk=pk)
    group = list(_lab_group(request.user, row).order_by("analyte", "id"))
    return render(
        request,
        "records/labs_detail.html",
        {
            "title": row.panel,
            "lab_name": row.lab_name,
            "collected_at": _when(row.collected_at),
            "fasting": {None: "\u2014", True: "Yes", False: "No"}[row.fasting],
            "rows": [
                {
                    "analyte": lab.analyte,
                    "unit": lab.unit,
                    "reference": _reference(lab),
                    "outside": _outside_reference(lab),
                    "analyte_url": reverse("records:labs_analyte", args=[_family(lab)]),
                    "edit_url": reverse("records:labs_edit", args=[lab.pk]),
                    "delete_url": reverse("records:labs_delete", args=[lab.pk]),
                    **_analyte_value(lab),
                }
                for lab in group
            ],
            "stats": _panel_detail_stats(row, group),
        },
    )


def _outside_reference(lab):
    """True when a number sits outside its reference range; text values never do.

    A censored value is its bound, so `<2` against a low bound of 2 is below it and `>4` against
    a high bound of 4 is above it, while an uncensored value equal to a bound is inside.
    """
    if lab.value is None:
        return False
    below = lab.ref_low is not None and (
        lab.value < lab.ref_low or (lab.qualifier == "<" and lab.value == lab.ref_low)
    )
    above = lab.ref_high is not None and (
        lab.value > lab.ref_high or (lab.qualifier == ">" and lab.value == lab.ref_high)
    )
    return below or above


def _panel_detail_stats(row, group):
    outside = sum(1 for lab in group if _outside_reference(lab))
    return [
        {"label": gettext("Analytes"), "value": str(len(group)), "sub": ""},
        {
            "label": gettext("Outside reference"),
            "value": str(outside),
            "sub": gettext("flagged") if outside else gettext("all in range"),
        },
        {
            "label": gettext("Collected"),
            "value": formats.date_format(timezone.localtime(row.collected_at), "j M Y"),
            "sub": "",
        },
    ]


@login_required
def labs_import(request):
    """Paste an extracted table once, then again without writing a second copy."""
    user = request.user
    form = F.LabImportForm(request.POST or None)
    preview, errors = None, []
    if request.method == "POST" and form.is_valid():
        rows, errors = importing.parse(
            form.cleaned_data["rows"],
            user=user,
            panel=form.cleaned_data["panel"].strip(),
            lab_name=form.cleaned_data["lab_name"].strip(),
        )
        if not errors and not rows:
            errors = [(1, "The paste holds no result rows.")]
        if not errors:
            rows = importing.annotate(user, rows)
            fresh = [row for row in rows if not row["present"]]
            previewed = (
                form.cleaned_data["rows"],
                form.cleaned_data["panel"],
                form.cleaned_data["lab_name"],
            )
            digest = hashlib.sha256("\x00".join(previewed).encode()).hexdigest()
            if request.POST.get("previewed") != digest:
                if request.POST.get("confirm"):
                    errors = [(1, gettext("The paste changed after the preview; import it again."))]
            else:
                try:
                    with transaction.atomic():
                        first = importing.write(user, fresh)
                        if first is not None:
                            audit(user, "create", "records.Lab", first.pk, {"imported": len(fresh)})
                except importing.RowRefused as exc:
                    errors = [(exc.line, exc.reason)]
                else:
                    if fresh:
                        messages.success(
                            request, gettext("Imported %(count)s results.") % {"count": len(fresh)}
                        )
                    else:
                        messages.info(request, gettext("Every row was already saved."))
                    return see_other(reverse("records:labs_list"))
            preview = {
                "rows": rows,
                "fresh": len(fresh),
                "held": len(rows) - len(fresh),
                "digest": digest,
            }
    return render(
        request,
        "records/labs_import.html",
        {
            "title": gettext_lazy("Import lab results"),
            "form": form,
            "errors": errors,
            "preview": preview,
            "cancel_url": reverse("records:labs_list"),
        },
    )


LabAnalyteFormSet = formset_factory(F.LabAnalyteForm, extra=12)


@login_required
def labs_new(request):
    user = request.user
    panel_name = request.GET.get("panel", "").strip()
    if not panel_name:
        latest = M.Lab._default_manager.filter(user=user).order_by("-collected_at").first()
        panel_name = latest.panel if latest else ""
    previous = _previous_lab_panel(user, panel_name)
    initial = {"panel": panel_name}
    if previous:
        initial.update(lab_name=previous[0].lab_name, fasting=previous[0].fasting)
    panel_form = F.LabPanelForm(request.POST or None, initial=initial)
    formset = LabAnalyteFormSet(
        request.POST or None,
        prefix="analyte",
        initial=[
            {
                "analyte": lab.analyte,
                "unit": lab.unit,
                "ref_low": lab.ref_low,
                "ref_high": lab.ref_high,
            }
            for lab in previous
        ],
    )
    # A prefilled row the owner did not touch is not a row; only changed rows are validated.
    for form in formset.forms:
        form.empty_permitted = form.empty_permitted or not form.has_changed()
    error = None
    if request.method == "POST" and panel_form.is_valid() and formset.is_valid():
        rows = [form for form in formset.forms if form.has_changed()]
        if not rows:
            error = "Add at least one analyte."
        else:
            with transaction.atomic():
                first = None
                for form in rows:
                    lab = form.save(commit=False)
                    lab.user = user
                    lab.panel = panel_form.cleaned_data["panel"]
                    lab.collected_at = panel_form.cleaned_data["collected_at"]
                    lab.lab_name = panel_form.cleaned_data["lab_name"]
                    lab.fasting = panel_form.cleaned_data["fasting"]
                    lab.save()
                    first = first or lab
                audit(user, "create", "records.Lab", first.pk)
            messages.success(request, gettext("Panel saved."))
            return see_other(reverse("records:labs_detail", args=[first.pk]))
    if error:
        messages.error(request, error)
    return render(
        request,
        "records/labs_form.html",
        {
            "title": gettext_lazy("Add a lab panel"),
            "panel_form": panel_form,
            "formset": formset,
            "known_panels": M.Lab._default_manager.filter(user=user)
            .values_list("panel", flat=True)
            .distinct()
            .order_by("panel"),
            "known_analytes": sorted(R.LAB_ANALYTES),
            "cancel_url": reverse("records:labs_list"),
        },
    )


class LabUpdate(RecordUpdate):
    """Editing a result's panel metadata edits the panel, so the header cannot disagree."""

    model = M.Lab
    form_class = F.LabForm
    title = "Edit result"
    success_url_name = "records:labs_detail"

    def form_valid(self, form):
        # The row and its siblings are one write: two overlapping edits of the same panel
        # must not leave rows with different lab names.
        with transaction.atomic():
            response = super().form_valid(form)
            M.Lab._default_manager.filter(
                user=self.request.user,
                panel=self.object.panel,
                collected_at=self.object.collected_at,
            ).exclude(pk=self.object.pk).update(
                lab_name=self.object.lab_name,
                fasting=self.object.fasting,
                updated_at=timezone.now(),
            )
        return response


LabEdit = LabUpdate.as_view()

LabDelete = type(
    "labs_delete",
    (RecordDelete,),
    {
        "model": M.Lab,
        "title": gettext_lazy("Delete result"),
        "success_url_name": "records:labs_list",
    },
).as_view()


# --- Dashboard and context singletons --------------------------------------------------


@login_required
def dashboard(request):
    today = timezone.localdate()
    user = request.user
    review = [
        (obj, slug, note)
        for slug, (model, _, _) in REVIEW_KINDS.items()
        for obj, note in _needs_review(user, model)
    ]
    slots = S.planned_slots(user, today, today)
    lines = summary.domain_lines(user)
    groups = summary.dose_groups(slots)
    weight = summary.weight_chart(user)
    follow_up_query = M.MemoryEntry._default_manager.filter(
        user=user, kind="follow_up", status="active", due_at__lte=timezone.now()
    )
    follow_ups = follow_up_query.order_by("due_at")[:5]
    profile = {"identity", "environment", "conditions", "allergies", "medications"}
    off = M.disabled_domains(user)
    context = {
        "title": gettext_lazy("Today"),
        "lines": lines,
        "profile_lines": [line for line in lines if line["domain"] in profile],
        "other_lines": [line for line in lines if line["domain"] not in profile],
        "review_rows": [
            {
                "text": str(obj),
                "url": reverse(f"records:{kind}_detail", args=[obj.pk]),
                "note": note,
            }
            for obj, kind, note in review
        ],
        "appointments": []
        if "appointments" in off
        else M.upcoming_appointments(user).order_by("at")[:3],
        "slots": slots,
        "dose_groups": groups,
        "stats": [
            stat
            for stat in _dashboard_stats(
                summary.dose_progress(groups),
                weight,
                summary.next_dose(slots),
                follow_up_query.count(),
            )
            if stat["domain"] not in off
        ],
        "chart": None if "measurements" in off else weight,
        "heatmap": {} if "medications" in off else summary.adherence_weeks(user),
        "all_taken": "medications" not in off
        and bool(slots)
        and all(slot["status"] == "taken" for slot in slots),
        "recent": summary.recent_activity(user),
        "today": today,
        "greeting": _greeting(),
        "review_url": reverse("records:memory_review"),
        "follow_ups": [] if "memory" in off else follow_ups,
    }
    return render(request, "records/dashboard.html", context)


def _dashboard_stats(progress, weight, upcoming, due_follow_ups):
    """The cards above the checklist, from numbers this page already has."""
    if progress["total"]:
        doses = {
            "label": gettext("Doses today"),
            "domain": "medications",
            "value": f"{progress['taken']} / {progress['total']}",
            "sub": gettext("%(percent)s%% logged") % {"percent": progress["percent"]},
        }
    else:
        doses = {
            "label": gettext("Doses today"),
            "domain": "medications",
            "value": "—",
            "sub": gettext("Nothing scheduled"),
        }
    if weight:
        last_weight = {
            "label": gettext("Last weight"),
            "domain": "measurements",
            "value": f"{weight['last']['text']} {weight['unit']}".strip(),
            "sub": formats.date_format(timezone.localtime(weight["last"]["when"]), "j M Y"),
            "url": reverse("records:measurements_list"),
        }
    else:
        last_weight = {
            "label": gettext("Last weight"),
            "domain": "measurements",
            "value": "—",
            "sub": gettext("Not recorded"),
            "url": reverse("records:measurements_list"),
        }
    if upcoming:
        next_dose = {
            "label": gettext("Next dose"),
            "domain": "medications",
            "value": formats.date_format(timezone.localtime(upcoming["scheduled_for"]), "H:i"),
            "sub": upcoming["substance"],
        }
    else:
        next_dose = {
            "label": gettext("Next dose"),
            "domain": "medications",
            "value": gettext("None left"),
            "sub": "",
        }
    return [
        doses,
        last_weight,
        next_dose,
        {
            "label": gettext("Follow-ups due"),
            "domain": "memory",
            "value": str(due_follow_ups),
            "sub": gettext("open"),
            "url": reverse("records:memory_list"),
        },
    ]


def _greeting():
    hour = timezone.localtime().hour
    if hour < 12:
        return gettext("Good morning")
    return gettext("Good afternoon") if hour < 18 else gettext("Good evening")


def _singleton_form(request, form_class, instance, title, url_name, kind):
    form = form_class(request.POST or None, user=request.user, instance=instance)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            form.save()
            audit(request.user, "update", kind, instance.pk or "")
        messages.success(request, gettext("Saved."))
        return see_other(reverse(url_name))
    return render(
        request,
        "records/form.html",
        {
            "form": form,
            "title": title,
            "submit_label": gettext("Save"),
            "cancel_url": reverse("records:dashboard"),
        },
    )


@login_required
def person(request):
    instance = M.Person._default_manager.filter(user=request.user).first() or M.Person(
        user=request.user
    )
    return _singleton_form(
        request, F.PersonForm, instance, "Person", "records:person", "records.Person"
    )


@login_required
def environment(request):
    instance = M.Environment._default_manager.filter(user=request.user).first() or M.Environment(
        user=request.user
    )
    return _singleton_form(
        request,
        F.EnvironmentForm,
        instance,
        "Environment",
        "records:environment",
        "records.Environment",
    )


def program_page_moved(request):
    if request.method not in ("GET", "HEAD"):
        return HttpResponseNotAllowed(["GET", "HEAD"])
    program_id = request.GET.get("id", "")
    if (
        program_id.isdecimal()
        and request.user.is_authenticated
        and M.Program._default_manager.filter(user=request.user, pk=int(program_id)).exists()
    ):
        return HttpResponsePermanentRedirect(
            reverse("records:programs_detail", args=[int(program_id)])
        )
    return HttpResponsePermanentRedirect(reverse("records:programs_list"))


# --- Quick add -------------------------------------------------------------------------


def quick_form(request, form_class, title, kind):
    form = form_class(request.POST or None, user=request.user)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            form.save()
            audit(request.user, "create", kind)
        notify_warnings(request, form)
        messages.success(request, gettext("Saved."))
        return see_other(reverse("records:dashboard"))
    return render(
        request,
        "records/form.html",
        {
            "form": form,
            "title": title,
            "submit_label": gettext("Save"),
            "cancel_url": reverse("records:quick"),
            "compact": True,
        },
    )


@login_required
def quick(request):
    return render(request, "records/quick.html", {"title": gettext("Quick add")})


@login_required
def quick_symptom(request):
    return quick_form(request, F.SymptomForm, gettext("Symptom"), "records.Symptom")


@login_required
def quick_note(request):
    return quick_form(request, F.NoteForm, gettext("Note"), "records.Note")


@login_required
def quick_checkin(request):
    return quick_form(request, F.CheckinForm, gettext("Check-in"), "records.Checkin")


@login_required
def quick_event(request):
    return quick_form(request, F.EventForm, gettext("Event"), "records.Event")


@login_required
def quick_dose(request):
    if request.method == "POST":
        medication_id = request.POST.get("medication_id", "")
        if not medication_id.isdigit():
            raise Http404
        medication = get_object_or_404(
            M.Medication._default_manager.filter(
                user=request.user,
                valid_until__isnull=True,
                verification_status__in=R.TAKEN_AS_TRUE,
            ),
            pk=int(medication_id),
        )
        status = request.POST.get("status")
        if status not in R.DOSE_STATUS:
            raise Http404
        raw_slot = request.POST.get("scheduled_for") or ""
        scheduled_for = parse_datetime(raw_slot)
        if raw_slot and scheduled_for is None:
            return HttpResponse("Invalid scheduled_for.", status=400, content_type="text/plain")
        if scheduled_for and timezone.is_naive(scheduled_for):
            scheduled_for = timezone.make_aware(scheduled_for)
        with transaction.atomic():
            if scheduled_for is None:
                M.Dose._default_manager.create(
                    user=request.user, medication=medication, status=status, at=timezone.now()
                )
            else:
                M.Dose._default_manager.get_or_create(
                    user=request.user,
                    medication=medication,
                    scheduled_for=scheduled_for,
                    valid_until__isnull=True,
                    defaults={"status": status, "at": timezone.now()},
                )
            audit(request.user, "dose", "records.Dose")
        messages.success(request, gettext("Dose logged."))
        return see_other(reverse("records:dashboard"))
    today = timezone.localdate()
    return render(
        request,
        "records/quick_dose.html",
        {
            "title": gettext_lazy("Log a dose"),
            "slots": S.planned_slots(request.user, today, today),
            "today": today,
            "prn_courses": M.Medication._default_manager.filter(
                user=request.user,
                schedule__type="prn",
                stopped__isnull=True,
                valid_until__isnull=True,
                verification_status__in=R.TAKEN_AS_TRUE,
            ).order_by("substance"),
        },
    )


@login_required
def regimen(request):
    courses, headers, _ = sort_rows(
        request,
        M.Medication._default_manager.filter(
            user=request.user,
            valid_until__isnull=True,
            verification_status__in=R.TAKEN_AS_TRUE,
        ).annotate(dose_count=Count("doses", filter=Q(doses__valid_until__isnull=True))),
        [
            (gettext_lazy("Substance"), "substance"),
            (gettext_lazy("Schedule"), None),
            (gettext_lazy("Started"), "started"),
            (gettext_lazy("Stopped"), "stopped"),
            (gettext_lazy("Doses"), "dose_count"),
        ],
        "stopped",
        ties=("-started",),
    )
    rows = [
        {
            "course": course,
            "schedule": S.describe_schedule(course.schedule),
            "doses": course.dose_count,
            "detail_url": reverse("records:medications_detail", args=[course.pk]),
        }
        for course in courses
    ]
    return render(
        request,
        "records/regimen.html",
        {"title": "Regimen", "rows": rows, "columns": headers},
    )


@login_required
def doses_detail(request, pk):
    if request.method not in ("GET", "HEAD"):
        return HttpResponseNotAllowed(["GET", "HEAD"])
    row = get_object_or_404(M.Dose._default_manager.filter(user=request.user), pk=pk)
    fields = ["medication", "status", "at", "scheduled_for", "dose", "reason"]
    rows = [(name.replace("_", " ").capitalize(), display(row, name)) for name in fields]
    if row.valid_until is not None:
        rows.append((gettext_lazy("Valid until"), display(row, "valid_until")))
    return render(
        request,
        "records/detail.html",
        {
            "title": gettext_lazy("Dose"),
            "rows": rows,
            "edit_url": reverse("records:doses_edit", args=[pk])
            if row.valid_until is None
            else None,
            "delete_url": reverse("records:doses_delete", args=[pk]),
            "source": row.source,
            "reported_by": row.reported_by,
            "detail_actions": [
                (
                    gettext_lazy("Course"),
                    reverse("records:medications_detail", args=[row.medication_id]),
                )
            ],
        },
    )


class DoseUpdate(RecordUpdate):
    model = M.Dose
    form_class = F.DoseForm
    title = "Edit dose"
    success_url_name = "records:doses_detail"


DoseEdit = DoseUpdate.as_view()


class DoseDelete(RecordDelete):
    model = M.Dose
    title = "Delete dose"
    success_url_name = "records:doses_detail"

    def get_success_url(self):
        return reverse("records:medications_detail", args=[self.object.medication_id])


DoseDeleteView = DoseDelete.as_view()


@login_required
def timeline(request):
    return render(
        request,
        "records/timeline.html",
        {"title": gettext("Timeline"), "items": summary.recent_activity(request.user, limit=100)},
    )


# --- Memory, tokens, settings and audit -----------------------------------------------


def _paged(request, queryset, per_page=50, **context):
    page = Paginator(queryset, per_page).get_page(request.GET.get("page"))
    context.update(entries=page.object_list, page_obj=page)
    return context


@login_required
def memory_list(request):
    query = M.MemoryEntry._default_manager.filter(user=request.user)
    status = request.GET.get("status", "active")
    if status not in R.MEMORY_STATUS + ("all",):
        status = "active"
    if status in R.MEMORY_STATUS:
        query = query.filter(status=status)
    kind = request.GET.get("kind", "")
    if kind in R.MEMORY_KIND:
        query = query.filter(kind=kind)
    subject = R.normalise_subject(request.GET.get("subject", ""))
    if subject:
        query = query.filter(subject__iexact=subject)
    search = request.GET.get("q", "").strip()
    if search:
        query = query.filter(Q(statement__icontains=search) | Q(subject__icontains=search))
    context = _paged(
        request,
        query,
        title=gettext("Memory"),
        statuses=R.MEMORY_STATUS,
        kinds=M.MemoryEntry._meta.get_field("kind").choices,
        filters={"status": status, "kind": kind, "subject": subject, "q": search},
        subjects=M.MemoryEntry._default_manager.filter(user=request.user)
        .values_list("subject", flat=True)
        .distinct()
        .order_by("subject"),
    )
    return render(request, "records/memory_list.html", context)


def _memory_entry(request, pk):
    return get_object_or_404(M.MemoryEntry._default_manager.filter(user=request.user), pk=pk)


def _refuse_replaced(request, entry, message):
    """Re-read inside the write's transaction: a correction can land after the page's read."""
    if not M.MemoryEntry._default_manager.filter(pk=entry.pk, valid_until__isnull=False).exists():
        return None
    messages.error(request, message)
    return see_other(reverse("records:memory_detail", args=[entry.pk]))


@login_required
def memory_detail(request, pk):
    entry = _memory_entry(request, pk)
    ancestors = []
    node = entry
    while node.corrects_id:
        node = M.MemoryEntry._default_manager.get(pk=node.corrects_id, user=request.user)
        ancestors.append(node)
    return render(
        request,
        "records/memory_detail.html",
        {
            "title": gettext_lazy("Memory entry"),
            "entry": entry,
            "ancestors": ancestors,
            "corrections": entry.corrected_by.all(),
            "tags": ", ".join(entry.tags),
        },
    )


@login_required
def memory_new(request):
    form = F.MemoryForm(
        request.POST or None,
        user=request.user,
        initial={"observed_at": timezone.localtime().replace(second=0, microsecond=0)},
    )
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            entry = form.save()
            audit(request.user, "create", "records.MemoryEntry", entry.pk)
        messages.success(request, gettext("Saved."))
        return see_other(reverse("records:memory_detail", args=[entry.pk]))
    return render(
        request,
        "records/form.html",
        {
            "form": form,
            "title": gettext_lazy("Add a memory entry"),
            "submit_label": gettext("Save"),
            "cancel_url": reverse("records:memory_list"),
        },
    )


@login_required
def memory_edit(request, pk):
    entry = _memory_entry(request, pk)
    if entry.locked:
        messages.error(request, gettext("This entry is locked; unlock it before editing it."))
        return see_other(reverse("records:memory_detail", args=[entry.pk]))
    if entry.valid_until:
        messages.error(request, gettext("A correction replaced this claim; edit its replacement."))
        return see_other(reverse("records:memory_detail", args=[entry.pk]))
    form = F.MemoryEditForm(request.POST or None, user=request.user, instance=entry)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            fresh = M.MemoryEntry._default_manager.get(pk=entry.pk)
            if fresh.valid_until is not None:
                messages.error(
                    request, gettext("A correction replaced this claim; edit its replacement.")
                )
                return see_other(reverse("records:memory_detail", args=[entry.pk]))
            if fresh.locked:
                messages.error(
                    request, gettext("This entry is locked; unlock it before editing it.")
                )
                return see_other(reverse("records:memory_detail", args=[entry.pk]))
            for name in form.changed_data:
                setattr(fresh, name, getattr(form.instance, name))
            fresh.save()
            audit(request.user, "update", "records.MemoryEntry", fresh.pk)
        messages.success(request, gettext("Saved."))
        return see_other(reverse("records:memory_detail", args=[entry.pk]))
    return render(
        request,
        "records/form.html",
        {
            "form": form,
            "title": gettext_lazy("Edit wording or tags"),
            "submit_label": gettext("Save"),
            "cancel_url": reverse("records:memory_detail", args=[entry.pk]),
        },
    )


@login_required
def memory_correct(request, pk):
    old = _memory_entry(request, pk)
    if old.locked:
        messages.error(request, gettext("This entry is locked; unlock it before correcting it."))
        return see_other(reverse("records:memory_detail", args=[old.pk]))
    if old.status != "active":
        messages.error(
            request, gettext("This claim was already corrected; correct its replacement.")
        )
        latest = old.corrected_by.order_by("-observed_at").first()
        return see_other(reverse("records:memory_detail", args=[(latest or old).pk]))
    instance = M.MemoryEntry(user=request.user, corrects=old, subject=old.subject)
    form = F.MemoryCorrectionForm(request.POST or None, user=request.user, instance=instance)
    if request.method == "GET":
        form.initial.update(
            subject=old.subject,
            observed_at=timezone.localtime().replace(second=0, microsecond=0),
            importance=old.importance,
            tags=", ".join(old.tags),
        )
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                entry = form.save()
                audit(request.user, "correct", "records.MemoryEntry", entry.pk)
        except ValidationError:
            messages.error(
                request, gettext("This claim changed; open it again before correcting it.")
            )
            return see_other(reverse("records:memory_detail", args=[old.pk]))
        messages.success(request, gettext("Saved as a correction; the old claim is superseded."))
        return see_other(reverse("records:memory_detail", args=[entry.pk]))
    return render(
        request,
        "records/form.html",
        {
            "form": form,
            "title": gettext_lazy("Correct the claim"),
            "submit_label": gettext("Save correction"),
            "cancel_url": reverse("records:memory_detail", args=[old.pk]),
        },
    )


@login_required
def memory_delete(request, pk):
    entry = _memory_entry(request, pk)
    if entry.locked:
        messages.error(request, gettext("This entry is locked; unlock it before deleting it."))
        return see_other(reverse("records:memory_detail", args=[entry.pk]))
    if request.method != "POST":
        return render(request, "records/delete.html", {"title": "Forget this entry"})
    object_id = entry.pk
    restored = entry.corrects_id
    try:
        with transaction.atomic():
            snapshot = M.snapshot_of(entry)
            entry.delete()
            audit(request.user, "delete", "records.MemoryEntry", object_id, {"snapshot": snapshot})
            if restored is not None:
                audit(
                    request.user,
                    "update",
                    "records.MemoryEntry",
                    restored,
                    detail={"undone": True},
                )
    except ProtectedError:
        messages.error(request, gettext("A newer entry corrects this one; delete that first."))
        return see_other(reverse("records:memory_detail", args=[entry.pk]))
    messages.success(request, gettext("Deleted."))
    return see_other(reverse("records:memory_list"))


def _toggle(request, pk, field, label):
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    entry = _memory_entry(request, pk)
    with transaction.atomic():
        refusal = _refuse_replaced(
            request, entry, gettext("A correction replaced this claim; change its replacement.")
        )
        if refusal is not None:
            return refusal
        setattr(entry, field, not getattr(entry, field))
        entry.save(update_fields=[field, "updated_at"])
        audit(
            request.user, "update", "records.MemoryEntry", entry.pk, {field: getattr(entry, field)}
        )
    messages.success(
        request,
        gettext("%(label)s off." if not getattr(entry, field) else "%(label)s on.")
        % {"label": label},
    )
    return see_other(reverse("records:memory_detail", args=[entry.pk]))


memory_pin = login_required(partial(_toggle, field="pinned", label="Pinned"))
memory_lock = login_required(partial(_toggle, field="locked", label="Locked"))


@login_required
def memory_done(request, pk):
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    entry = _memory_entry(request, pk)
    with transaction.atomic():
        refusal = _refuse_replaced(
            request, entry, gettext("A correction replaced this claim; change its replacement.")
        )
        if refusal is not None:
            return refusal
        entry.status = "done"
        entry.save(update_fields=["status", "updated_at"])
        audit(request.user, "update", "records.MemoryEntry", entry.pk, {"status": "done"})
    messages.success(request, gettext("Follow-up closed."))
    return see_other(reverse("records:memory_detail", args=[entry.pk]))


REVIEW_KINDS = {
    "allergies": (M.Allergy, "records:allergies_detail", "records:allergies_edit"),
    "conditions": (M.Condition, "records:conditions_detail", "records:conditions_edit"),
    "injuries": (M.Injury, "records:injuries_detail", "records:injuries_edit"),
    "medications": (M.Medication, "records:medications_detail", "records:medications_edit"),
    "vaccinations": (M.Vaccination, "records:vaccinations_detail", "records:vaccinations_edit"),
}

SPOT_MODELS = (
    (M.MemoryEntry, "records:memory_detail", {}),
    (M.Note, "records:notes_detail", {}),
    (M.Measurement, "records:measurements_detail", {"parent__isnull": True}),
    (M.Symptom, "records:symptoms_detail", {}),
    (M.Checkin, "records:checkins_detail", {}),
    (M.Event, "records:events_detail", {}),
    (M.Appointment, "records:appointments_detail", {}),
)


def _newest_audit(user, model, **filters):
    """The newest audit of one kind per row, keyed by the id it names."""
    rows = M.AuditEntry._default_manager.filter(
        user=user, object_kind=model._meta.label, **filters
    ).order_by("created_at")
    return {
        object_id: created for object_id, created in rows.values_list("object_id", "created_at")
    }


def _needs_review(user, model):
    """Unconfirmed client writes, and a dismissed row a client has edited since the dismissal."""
    dismissed = _newest_audit(user, model, action="review_dismiss")
    edited = _newest_audit(user, model, action="update", detail__client=True)
    rows = model._default_manager.filter(
        user=user,
        valid_until__isnull=True,
        verification_status__in=("unconfirmed", "refuted"),
    )
    for obj in rows:
        if obj.verification_status == "unconfirmed":
            yield obj, ""
            continue
        edited_at = edited.get(str(obj.pk))
        dismissed_at = dismissed.get(str(obj.pk))
        if edited_at is not None and (dismissed_at is None or edited_at > dismissed_at):
            yield obj, gettext("Edited after you dismissed it")


@login_required
def memory_review(request):
    user = request.user
    if request.method == "POST":
        model, _, _ = REVIEW_KINDS.get(request.POST.get("kind", ""), (None, None, None))
        action = request.POST.get("action")
        if model is None or action not in ("confirm", "dismiss"):
            raise Http404
        if not request.POST.get("id", "").isdigit():
            raise Http404
        with transaction.atomic():
            obj = get_object_or_404(
                model._default_manager.filter(
                    user=user,
                    verification_status__in=("unconfirmed", "refuted"),
                    valid_until__isnull=True,
                ),
                pk=int(request.POST["id"]),
            )
            obj.verification_status = "confirmed" if action == "confirm" else "refuted"
            if action == "confirm" and isinstance(obj, M.Medication):
                # A dismissed course comes back into the schedule only if it still passes the
                # overlap rule. Nothing else about the row is re-validated: a value the registries
                # no longer know is no reason to keep a row out of the queue for good.
                try:
                    obj.check_overlap()
                except ValidationError as exc:
                    messages.error(request, " ".join(exc.messages))
                    return see_other(reverse("records:memory_review"))
            obj.save(update_fields=["verification_status", "updated_at"])
            audit(user, f"review_{action}", model._meta.label, obj.pk)
        messages.success(
            request, gettext("Confirmed.") if action == "confirm" else gettext("Dismissed.")
        )
        return see_other(reverse("records:memory_review"))
    rows = [
        {
            "text": str(obj),
            "kind": slug,
            "id": obj.pk,
            "url": reverse(url_name, args=[obj.pk]),
            "edit_url": reverse(edit_url, args=[obj.pk]),
            "reported_by": obj.reported_by or obj.source,
            "note": note,
        }
        for slug, (model, url_name, edit_url) in REVIEW_KINDS.items()
        for obj, note in _needs_review(user, model)
    ]
    spot = sorted(
        (
            (obj.created_at, str(obj), model._meta.verbose_name, url_name, obj.pk)
            for model, url_name, extra in SPOT_MODELS
            for obj in M.current_rows(
                model._default_manager.filter(user=user, source="client", **extra)
            ).order_by("-created_at")[:5]
        ),
        reverse=True,
    )[:20]
    return render(
        request,
        "records/memory_review.html",
        {
            "title": gettext_lazy("Review client writes"),
            "rows": rows,
            "spot": [
                {"text": text, "kind": kind, "url": reverse(url_name, args=[pk])}
                for _, text, kind, url_name, pk in spot
            ],
        },
    )


@login_required
def promote_symptom(request, pk, target):
    symptom = get_object_or_404(M.Symptom._default_manager.filter(user=request.user), pk=pk)
    onset = timezone.localtime(symptom.onset_at).date()
    if target == "injury":
        form_class, label, url_name = F.InjuryForm, "records.Injury", "records:injuries_detail"
        initial = {"since": onset, "area": symptom.body_area or "other", "side": symptom.side}
    elif target == "condition":
        form_class, label, url_name = (
            F.ConditionForm,
            "records.Condition",
            "records:conditions_detail",
        )
        initial = {"name": symptom.name, "since": onset, "note": symptom.note}
    else:
        raise Http404
    form = form_class(request.POST or None, user=request.user, initial=initial)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            obj = form.save()
            audit(request.user, "promote", label, obj.pk)
        messages.success(request, gettext("Created from the symptom; the symptom is unchanged."))
        return see_other(reverse(url_name, args=[obj.pk]))
    return render(
        request,
        "records/form.html",
        {
            "form": form,
            "title": f"Promote symptom to {target}",
            "submit_label": gettext("Save"),
            "cancel_url": reverse("records:symptoms_detail", args=[symptom.pk]),
        },
    )


def _decide_proposal(proposal, status):
    """This proposal has had its answer; the audit row says which one."""
    proposal.status, proposal.decided_at = status, timezone.now()
    proposal.save(update_fields=["status", "decided_at", "updated_at"])


def _apply_proposal(request, proposal):
    """Delete the row this proposal names, or say why it stays; the proposal follows."""
    model = M.COLLECTION_MODELS.get(proposal.collection)
    target = (
        model._default_manager.filter(user=request.user, pk=proposal.row_id).first()
        if model
        else None
    )
    if target is None:
        _decide_proposal(proposal, "dismissed")
        audit(request.user, "proposal_dismiss", M.Proposal._meta.label, proposal.pk)
        messages.error(request, gettext("That row no longer exists, so nothing was deleted."))
        return
    refusal = delete_row(request.user, target)
    if refusal:
        messages.error(request, refusal)
        return
    _decide_proposal(proposal, "applied")
    audit(
        request.user,
        "proposal_apply",
        M.Proposal._meta.label,
        proposal.pk,
        detail={"collection": proposal.collection, "row_id": proposal.row_id},
    )
    messages.success(request, gettext("Deleted."))


@login_required
def proposals(request):
    """The queue an agent's retraction request waits in, and the two answers it can get."""
    user = request.user
    if request.method == "POST":
        if not request.POST.get("id", "").isdigit():
            raise Http404
        action = request.POST.get("action")
        if action not in ("apply", "dismiss"):
            raise Http404
        with transaction.atomic():
            proposal = get_object_or_404(
                M.Proposal._default_manager.filter(user=user, status="pending"),
                pk=int(request.POST["id"]),
            )
            if action == "dismiss":
                _decide_proposal(proposal, "dismissed")
                audit(user, "proposal_dismiss", M.Proposal._meta.label, proposal.pk)
                messages.success(request, gettext("Dismissed."))
            else:
                _apply_proposal(request, proposal)
        return see_other(reverse("records:proposals"))
    rows = []
    for proposal in M.Proposal._default_manager.filter(user=user, status="pending"):
        model = M.COLLECTION_MODELS.get(proposal.collection)
        target = (
            model._default_manager.filter(user=user, pk=proposal.row_id).first()
            if model is not None
            else None
        )
        rows.append(
            {
                "id": proposal.pk,
                "collection": proposal.collection,
                "text": str(target) if target is not None else "",
                "url": reverse(f"records:{proposal.collection}_detail", args=[proposal.row_id])
                if target is not None
                else "",
                "reason": proposal.reason,
                "reported_by": proposal.reported_by or proposal.source,
            }
        )
    return render(
        request,
        "records/proposals.html",
        {"title": gettext_lazy("Proposed retractions"), "rows": rows},
    )


@login_required
def tokens(request):
    user = request.user
    new_token = None
    new_token_name = ""
    form = F.TokenForm(request.POST or None, user=user)
    if request.method == "POST" and form.is_valid():
        name_taken = False
        with transaction.atomic():
            try:
                with transaction.atomic():
                    token, new_token = M.ApiToken.issue(
                        user, form.cleaned_data["name"], form.cleaned_data.get("expires_at")
                    )
            except IntegrityError:
                # Two submits passed clean_name before either row existed; the constraint
                # caught the loser, so it answers like the name was taken, which it now is.
                # Only the issue is caught: the audit row is part of the same write, and an
                # audit that fails takes the token down with it rather than answering this.
                name_taken = True
            if not name_taken:
                audit(user, "token_issue", "records.ApiToken", token.pk)
        if name_taken:
            form.add_error("name", F.TOKEN_NAME_TAKEN)
        else:
            # Rendered once in this response: never a redirect, a message or the session, so
            # the secret is never stored anywhere.
            new_token_name = form.cleaned_data["name"]
            form = F.TokenForm(user=user)
            messages.success(request, gettext("Token issued. Copy it now."))
    rows, headers, _ = sort_rows(
        request,
        M.ApiToken._default_manager.filter(user=user),
        [
            (gettext_lazy("Name"), "name"),
            (gettext_lazy("Prefix"), "prefix"),
            (gettext_lazy("Issued"), "created_at"),
            (gettext_lazy("Last used"), "last_used_at"),
            (gettext_lazy("Expires"), "expires_at"),
            (gettext_lazy("State"), "state"),
        ],
        "-created_at",
    )
    return render(
        request,
        "records/tokens.html",
        {
            "title": gettext_lazy("Tokens"),
            "form": form,
            "rows": rows,
            "columns": headers,
            "new_token": new_token,
            "new_token_name": new_token_name,
            # A delete waits for the row's own confirmation link, which names it here.
            "confirm": request.GET.get("confirm", ""),
        },
    )


@login_required
def token_revoke(request, pk):
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    token = get_object_or_404(M.ApiToken._default_manager.filter(user=request.user), pk=pk)
    with transaction.atomic():
        token.revoke()
        audit(request.user, "token_revoke", "records.ApiToken", token.pk)
    messages.success(request, gettext("Token revoked."))
    return see_other(reverse("records:tokens"))


@login_required
def token_delete(request, pk):
    """A revoked or expired token is dead weight; a live one has to be revoked first."""
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    token = get_object_or_404(M.ApiToken._default_manager.filter(user=request.user), pk=pk)
    if token.is_active:
        messages.error(
            request, gettext("Revoke this token first; a working token cannot be deleted.")
        )
        return see_other(reverse("records:tokens"))
    name = token.name
    with transaction.atomic():
        token.delete()
        audit(request.user, "token_delete", "records.ApiToken", pk)
    messages.success(
        request, gettext("Deleted %(name)s. That name can be used again.") % {"name": name}
    )
    return see_other(reverse("records:tokens"))


@login_required
def settings_page(request):
    user = request.user
    person = M.Person._default_manager.filter(user=user).first()
    off = M.disabled_domains(user)
    return render(
        request,
        "records/settings.html",
        {
            "title": gettext_lazy("Settings"),
            "person": person,
            "tokens": M.ApiToken._default_manager.filter(user=user, revoked_at__isnull=True)
            .exclude(expires_at__lte=timezone.now())
            .count(),
            "version": settings.APP_VERSION,
            "domains": [
                {
                    "domain": domain,
                    "label": summary.DOMAIN_LABELS[domain],
                    "enabled": domain not in off,
                }
                for domain in R.DOMAINS
                if domain in R.SWITCHABLE
            ],
        },
    )


@login_required
def domain_setting(request, domain):
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    if domain not in R.SWITCHABLE:
        raise Http404
    value = request.POST.get("enabled")
    if value not in {"on", "off"}:
        return HttpResponseBadRequest()
    enabled = value == "on"
    with transaction.atomic():
        M.DomainSetting._default_manager.update_or_create(
            user=request.user, domain=domain, defaults={"enabled": enabled}
        )
        audit(request.user, "domain_setting", "records.DomainSetting", domain, {"enabled": enabled})
    return see_other(reverse("records:settings"))


@login_required
def audit_log(request):
    queryset, headers, _ = sort_rows(
        request,
        M.AuditEntry._default_manager.filter(user=request.user),
        [
            (gettext_lazy("When"), "created_at"),
            (gettext_lazy("Action"), "action"),
            (gettext_lazy("Record"), "object_kind"),
            (gettext_lazy("Detail"), "detail"),
        ],
        "-created_at",
    )
    context = _paged(request, queryset, per_page=100, title=gettext("Audit"), columns=headers)
    return render(request, "records/audit.html", context)


# --- Export, purge and search ---------------------------------------------------------

# Tokens hold credential material and no record of their own, so neither is exported or purged
# with the health data; the audit trail goes except the delete snapshots, which the purge clears.
SKIPPED_MODELS = (M.ApiToken, M.AuditEntry)


def data_models():
    """Every owner-scoped record model, in app order."""
    return [
        model
        for model in apps.get_app_config("records").get_models()
        if model not in SKIPPED_MODELS
    ]


@login_required
def export_data(request):
    user = request.user
    # One snapshot: a concurrent write must not leave the zip with a dose whose course is
    # missing. SQLite's IMMEDIATE transaction mode takes the writer lock for the whole read.
    with transaction.atomic():
        payload = {
            "exported_at": timezone.now().isoformat(),
            "app_version": settings.APP_VERSION,
            "registry_version": R.REGISTRY_VERSION,
            "tables": {
                model._meta.label: [
                    {
                        field.name: field.value_from_object(obj)
                        for field in model._meta.concrete_fields
                    }
                    for obj in model._default_manager.filter(user=user)
                ]
                for model in data_models()
            },
        }
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            "healthinfo-export.json",
            json.dumps(payload, cls=DjangoJSONEncoder, indent=1),
        )
    audit(user, "export", "records", detail={"tables": len(payload["tables"])})
    response = HttpResponse(buffer.getvalue(), content_type="application/zip")
    response["Content-Disposition"] = 'attachment; filename="healthinfo-export.zip"'
    response["Cache-Control"] = "no-store"
    return response


@login_required
def purge(request):
    if request.method != "POST":
        return render(request, "records/purge.html", {"title": "Delete all health data"})
    if request.POST.get("confirm") != "purge":
        messages.error(request, gettext("Type purge to confirm."))
        return see_other(reverse("records:purge"))
    user = request.user
    counts = {}
    with transaction.atomic():
        # PROTECT: dose events block their course, corrections block the row they replace.
        for model in (M.MemoryEntry, *M.Correctable.__subclasses__()):
            model._default_manager.filter(user=user).update(corrects=None)
        order = [M.MemoryEntry, M.Dose] + [
            model for model in data_models() if model not in (M.MemoryEntry, M.Dose)
        ]
        for model in order:
            deleted, _ = model._default_manager.filter(user=user).delete()
            if deleted:
                counts[model._meta.label] = deleted
        # A delete leaves the row's columns in the trail, so the purge takes those with it and
        # keeps the rest: the purge itself stays visible, without the records it removed.
        M.AuditEntry._default_manager.filter(user=user, detail__has_key="snapshot").delete()
        audit(user, "purge", "records", detail={"counts": counts})
    messages.success(request, gettext("All health records deleted."))
    return see_other(reverse("records:dashboard"))


SEARCH_LIMIT = 10

# (model, searched fields, page, how the page addresses this row): None takes the row's pk,
# "" is a page with no identity of its own.
# Free text only: no codes and no JSON fields.
SEARCH_TARGETS = (
    (M.MemoryEntry, ("statement", "subject"), "records:memory_detail", None),
    (M.Note, ("body",), "records:notes_detail", None),
    (M.Symptom, ("name", "trigger", "note"), "records:symptoms_detail", None),
    (M.Condition, ("name", "code", "note", "abatement"), "records:conditions_detail", None),
    (M.Injury, ("mechanism", "rehab"), "records:injuries_detail", None),
    (M.Allergy, ("substance", "reaction", "note"), "records:allergies_detail", None),
    (
        M.Medication,
        ("substance", "indication", "purpose_note"),
        "records:medications_detail",
        None,
    ),
    (M.Vaccination, ("vaccine", "lot", "site"), "records:vaccinations_detail", None),
    (M.Lab, ("panel", "analyte", "lab_name"), "records:labs_detail", None),
    (M.Measurement, ("note", "device"), "records:measurements_detail", None),
    (
        M.Appointment,
        ("practitioner_name", "place", "reason", "outcome_note"),
        "records:appointments_detail",
        None,
    ),
    (M.Event, ("note",), "records:events_detail", None),
    (M.Checkin, ("note",), "records:checkins_detail", None),
    (
        M.Practitioner,
        ("name", "specialty", "organisation", "contact"),
        "records:practitioners_detail",
        None,
    ),
    (M.Goal, ("note",), "records:goals_detail", None),
    (M.Program, ("name", "phase", "progression"), "records:programs_detail", None),
    (M.Environment, ("notes",), "records:environment", ""),
)


def _search_hits(user, model, fields, query, offset):
    condition = Q()
    for name in fields:
        condition |= Q(**{f"{name}__icontains": query})
    return model._default_manager.filter(user=user).filter(condition)[
        offset : offset + SEARCH_LIMIT + 1
    ]


@login_required
def search(request):
    query = request.GET.get("q", "").strip()
    kind = request.GET.get("kind", "")
    raw_offset = request.GET.get("offset", "0")
    offset = int(raw_offset) if raw_offset.isdigit() else 0
    results = []
    more = []
    search_url = reverse("records:search")
    if query:
        for model, fields, url_name, address in SEARCH_TARGETS:
            if kind and kind != url_name:
                continue
            hits = list(_search_hits(request.user, model, fields, query, offset))
            for obj in hits[:SEARCH_LIMIT]:
                results.append(
                    {
                        "text": str(obj),
                        "kind": model._meta.verbose_name,
                        "url": reverse(url_name, args=[obj.pk])
                        if address is None
                        else reverse(url_name) + address.format(pk=obj.pk),
                    }
                )
            if len(hits) > SEARCH_LIMIT:
                more.append(
                    {
                        "label": model._meta.verbose_name_plural,
                        "url": search_url
                        + "?"
                        + urlencode(
                            {"q": query, "kind": url_name, "offset": offset + SEARCH_LIMIT}
                        ),
                    }
                )
    back = (
        search_url
        + "?"
        + urlencode({"q": query, "kind": kind, "offset": max(0, offset - SEARCH_LIMIT)})
        if kind and offset
        else ""
    )
    return render(
        request,
        "records/search.html",
        {
            "title": gettext_lazy("Search"),
            "query": query,
            "results": results,
            "more": more,
            "kind": kind,
            "offset": offset,
            "back": back,
            "all_url": search_url + "?" + urlencode({"q": query}) if kind else "",
        },
    )


# --- Session auth ---------------------------------------------------------------------


class LoginView(auth_views.LoginView):
    """Sign-in itself is rate-limited by axes, which wraps the whole project."""

    template_name = "records/login.html"
    authentication_form = F.LoginForm
    # A signed-in visitor asking for the form is sent on rather than shown it again.
    redirect_authenticated_user = True

    def form_valid(self, form):
        response = super().form_valid(form)
        if not form.cleaned_data.get("remember_me"):
            # Session cookie that dies with the browser window.
            self.request.session.set_expiry(0)
        return response
