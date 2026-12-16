"""Owner-scoped forms: labels above inputs, decimal keypads, no echoed values."""

from datetime import timedelta

from django import forms
from django.contrib.auth.forms import AuthenticationForm
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext

from records import models as M
from records import registries as R
from records.schedule import earliest_known


def _canonical_schedule(schedule):
    """An empty list and a missing key are the same schedule; either can be stored."""
    return {key: value for key, value in (schedule or {}).items() if value not in ([], None, "")}


class LocalDateTimeField(forms.DateTimeField):
    input_formats = ["%Y-%m-%dT%H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M"]


class LocalDateTimeInput(forms.DateTimeInput):
    input_type = "datetime-local"

    def __init__(self, attrs=None):
        super().__init__(attrs, format="%Y-%m-%dT%H:%M")


def _without_values(error):
    """Django's own messages that interpolate the refused value lose it, keeping their code.

    A message that names no value, e.g. "Enter a whole number.", is left exactly as it is.
    """
    if not isinstance(error, ValidationError):
        return error
    if hasattr(error, "error_dict"):
        return ValidationError(
            {
                name: [_safe_message(item) for item in errors]
                for name, errors in error.error_dict.items()
            }
        )
    return ValidationError([_safe_message(item) for item in error.error_list])


def _renderings(value):
    """The ways one param can appear once the message is formatted."""
    forms = {str(value)}
    isoformat = getattr(value, "isoformat", None)
    if isoformat is not None:
        forms.add(isoformat())
    return forms


def _safe_message(error):
    text = str(error)
    echoed = [
        form
        for value in (error.params or {}).values()
        if value not in (None, "", [], {})
        for form in _renderings(value)
        if form
    ]
    if error.code in R.SAFE_MESSAGES and any(value in text for value in echoed):
        return ValidationError(R.SAFE_MESSAGES[error.code], code=error.code)
    return error


class SafeErrors:
    """Shared by every UI form, so no answer shows a refused value back."""

    def add_error(self, field, error):
        super().add_error(field, _without_values(error))
        self._drop_repeats()
        if field:
            self._forget(field)
        # _post_clean hands the whole error dict to add_error(None, …): its keys are the fields.
        for name in getattr(error, "error_dict", ()):
            self._forget(name)

    def _drop_repeats(self):
        """One answer is said once, even when a form check and the model's refuse the same thing."""
        for items in self._errors.values():
            seen = set()
            kept = []
            for item in items.as_data():
                if str(item) not in seen:
                    seen.add(str(item))
                    kept.append(item)
            items[:] = kept

    def _forget(self, field):
        """A refused value goes too: the widget reads this copy, so it renders empty.

        A formset row posts under its own prefix, so `analyte-0-value` is blanked as well.
        """
        if not field or not self.is_bound:
            return
        if not getattr(self, "_forgotten", False):
            self.data = self.data.copy()
            self._forgotten = True
        for key in (self.add_prefix(field), field):
            if key in self.data:
                self.data[key] = ""


class OwnerForm(SafeErrors, forms.ModelForm):
    """Every form knows its owner, so related choices never cross accounts."""

    def __init__(self, *args, user, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)
        # Validation runs model clean() before save(), so the owner must already be set.
        if hasattr(self.instance, "user_id") and not self.instance.user_id:
            self.instance.user = user
        for field in self.fields.values():
            widget = field.widget
            if isinstance(field, LocalDateTimeField):
                widget = LocalDateTimeInput()
                field.widget = widget
            widget.attrs.setdefault("class", "input")
            if isinstance(field, (forms.DecimalField, forms.FloatField)):
                widget.attrs.setdefault("inputmode", "decimal")
            elif isinstance(field, forms.IntegerField):
                widget.attrs.setdefault("inputmode", "numeric")
            if isinstance(field, (forms.DateField, forms.DateTimeField)):
                widget.attrs.setdefault("autocomplete", "off")
            if isinstance(widget, forms.CheckboxInput):
                widget.attrs.setdefault("class", "checkbox")
        if "practitioner" in self.fields:
            self.fields["practitioner"].queryset = M.Practitioner.objects.filter(user=user)
        prose = {
            field.name
            for field in self.instance._meta.concrete_fields
            if field.get_internal_type() == "TextField"
        }
        for name in prose & self.fields.keys():
            self.fields[name].strip = False
        if "verification_status" in self.fields:
            self.fields["verification_status"].required = False
        if "at" in self.fields and not self.is_bound and not self.instance.pk:
            self.initial["at"] = timezone.localtime().replace(second=0, microsecond=0)
        for name in ("start", "at"):
            field = self.fields.get(name)
            if field is None or self.is_bound or self.instance.pk:
                continue
            if isinstance(field, forms.DateField) and not isinstance(field, forms.DateTimeField):
                self.initial.setdefault(name, timezone.localdate())
        if "onset_at" in self.fields and not self.is_bound and not self.instance.pk:
            self.initial["onset_at"] = timezone.localtime().replace(second=0, microsecond=0)

    def clean_verification_status(self):
        # Optional on the form, so Django skips the model's blank check; fall back to the
        # row's own value rather than storing an empty string outside the vocabulary.
        return (
            self.cleaned_data["verification_status"]
            or self.instance.verification_status
            or "confirmed"
        )

    def save(self, commit=True):
        instance = super().save(commit=False)
        instance.user = self.user
        if commit:
            instance.save()
        return instance


class PersonForm(OwnerForm):
    class Meta:
        model = M.Person
        fields = [
            "name",
            "birth_date",
            "birth_date_precision",
            "sex_at_birth",
            "gender",
            "height_cm",
            "timezone",
            "unit_system",
            "locale",
        ]
        help_texts = {"timezone": "IANA name, e.g. Europe/Stockholm."}


class EnvironmentForm(OwnerForm):
    equipment = forms.MultipleChoiceField(
        choices=R.choices(R.EQUIPMENT), widget=forms.CheckboxSelectMultiple, required=False
    )

    class Meta:
        model = M.Environment
        fields = [
            "country",
            "region",
            "urban_rural",
            "gym_access",
            "equipment",
            "work_pattern",
            "work_load",
            "cooking_facilities",
            "tobacco",
            "tobacco_amount",
            "alcohol",
            "alcohol_units",
            "notes",
        ]
        help_texts = {
            "tobacco_amount": "The amount and its period, e.g. 10 cigarettes a day.",
            "alcohol_units": "The amount and its period, e.g. 8 units a week.",
        }


class GoalForm(OwnerForm):
    metric = forms.ChoiceField(
        choices=[
            (code, metric.display) for code, metric in R.METRICS.items() if "goal" in metric.use
        ]
    )

    class Meta:
        model = M.Goal
        fields = [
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
        ]

    def clean_metric(self):
        return R.resolve_metric(self.cleaned_data["metric"]).code

    @property
    def warnings(self):
        """Conflicts warn, never block."""
        if not self.is_valid() or self.cleaned_data.get("status") != "active":
            return []
        metric = self.cleaned_data["metric"]
        direction = self.cleaned_data["direction"]
        others = M.Goal.objects.filter(
            user=self.user, metric=metric, status="active", valid_until__isnull=True
        )
        if self.instance.pk:
            others = others.exclude(pk=self.instance.pk)
        warnings = []
        for other in others:
            if other.direction != direction:
                warnings.append("Another active goal on this metric has the opposite direction.")
                break
        if R.METRICS[metric].authority.startswith("external:"):
            warnings.append(
                "This metric is recorded outside healthinfo; the goal cannot track it alone."
            )
        return warnings


class ProgramForm(OwnerForm):
    workout_types = forms.CharField(
        required=False, help_text="Comma separated, e.g. strength_training, running."
    )

    class Meta:
        model = M.Program
        fields = [
            "name",
            "phase",
            "started",
            "ended",
            "sessions_per_week",
            "deload_every_weeks",
            "progression",
            "workout_types",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            self.initial["workout_types"] = ", ".join(self.instance.workout_types)

    def clean_workout_types(self):
        value = self.cleaned_data["workout_types"]
        return [R.normalise_workout_type(part) for part in value.split(",") if part.strip()]


class PractitionerForm(OwnerForm):
    class Meta:
        model = M.Practitioner
        fields = ["name", "specialty", "organisation", "contact"]


class ConditionForm(OwnerForm):
    class Meta:
        model = M.Condition
        fields = [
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
        ]


class InjuryForm(OwnerForm):
    limits = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text="One per line: avoid|caution pattern [exercise]. Patterns are in §A.5.",
    )

    class Meta:
        model = M.Injury
        fields = [
            "area",
            "side",
            "since",
            "since_precision",
            "status",
            "verification_status",
            "mechanism",
            "rehab",
            "limits",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            self.initial["limits"] = "\n".join(
                " ".join(
                    part
                    for part in (limit.get("kind"), limit.get("pattern"), limit.get("exercise"))
                    if part
                )
                for limit in self.instance.limits
            )

    def clean_limits(self):
        limits = []
        for line in self.cleaned_data["limits"].splitlines():
            if not line.strip():
                continue
            parts = line.split(maxsplit=2)
            if len(parts) < 2:
                raise ValidationError("Each line needs a kind and a pattern.")
            kind, pattern = parts[0].lower(), parts[1].lower()
            if kind not in R.LIMIT_KIND:
                raise ValidationError("Each line starts with avoid or caution.")
            if pattern not in R.MOVEMENT_PATTERNS:
                raise ValidationError("Unknown movement pattern.")
            limit = {"pattern": pattern, "kind": kind}
            if len(parts) == 3 and parts[2].strip():
                limit["exercise"] = parts[2].strip()
            limits.append(limit)
        return limits


class AllergyForm(OwnerForm):
    class Meta:
        model = M.Allergy
        fields = [
            "substance",
            "type",
            "reaction",
            "severity",
            "criticality",
            "note",
            "verification_status",
        ]


class MedicationForm(OwnerForm):
    schedule_type = forms.ChoiceField(choices=R.choices(R.SCHEDULE_TYPE))
    times = forms.CharField(
        required=False, help_text="24-hour HH:MM, comma separated. Empty means time unknown."
    )
    every_days = forms.IntegerField(required=False, min_value=1, max_value=365)
    days_of_week = forms.CharField(required=False, help_text="ISO weekdays, e.g. 1,4")
    on_days = forms.IntegerField(required=False, min_value=1, max_value=365)
    off_days = forms.IntegerField(required=False, min_value=0, max_value=365)
    max_per_day = forms.IntegerField(required=False, min_value=1, max_value=24)
    with_food = forms.ChoiceField(
        choices=[("", "Not recorded")] + R.choices(R.WITH_FOOD), required=False
    )
    change_date = forms.DateField(
        required=False,
        help_text="Required when strength or schedule changes on an ongoing course.",
    )
    stopped = forms.DateField(required=False, help_text="Leave empty while the course is ongoing.")

    class Meta:
        model = M.Medication
        fields = [
            "kind",
            "substance",
            "strength",
            "unit",
            "route",
            "started",
            "stopped",
            "indication",
            "practitioner",
            "purpose_note",
            "verification_status",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            schedule = self.instance.schedule or {}
            self.initial.setdefault("schedule_type", schedule.get("type", "daily"))
            self.initial.setdefault("times", ", ".join(schedule.get("times", [])))
            self.initial.setdefault("every_days", schedule.get("every_days"))
            self.initial.setdefault(
                "days_of_week", ",".join(str(day) for day in schedule.get("days_of_week", []))
            )
            self.initial.setdefault("on_days", schedule.get("on_days"))
            self.initial.setdefault("off_days", schedule.get("off_days"))
            self.initial.setdefault("max_per_day", schedule.get("max_per_day"))
            self.initial.setdefault("with_food", schedule.get("with_food", ""))

    def build_schedule(self):
        data = self.cleaned_data
        schedule = {"type": data.get("schedule_type")}
        if data.get("times"):
            schedule["times"] = [part.strip() for part in data["times"].split(",") if part.strip()]
        if data["schedule_type"] == "interval":
            schedule["every_days"] = data.get("every_days")
        if data["schedule_type"] == "weekly":
            days = [
                part.strip() for part in (data.get("days_of_week") or "").split(",") if part.strip()
            ]
            schedule["days_of_week"] = [int(day) if day.isdigit() else day for day in days]
        if data["schedule_type"] == "cycle":
            schedule["on_days"] = data.get("on_days")
            schedule["off_days"] = data.get("off_days")
        if data["schedule_type"] == "prn":
            schedule["max_per_day"] = data.get("max_per_day")
        if data.get("with_food"):
            schedule["with_food"] = data["with_food"]
        return R.validate_schedule(schedule)

    def clean(self):
        cleaned = super().clean()
        if "schedule_type" not in cleaned:
            return cleaned
        if not cleaned.get("substance"):
            return cleaned
        try:
            schedule = self.build_schedule()
        except ValidationError as exc:
            # validate_schedule names the field to correct; only a structural refusal (an unknown
            # type, an unreadable shape) has no field, and it keeps the schedule type.
            code = exc.error_list[0].code if exc.error_list else ""
            self.add_error(code if code in self.fields else "schedule_type", exc.messages[0])
            return cleaned
        previous_schedule = _canonical_schedule(self.instance.schedule) if self.instance.pk else {}
        previous_strength = self.instance.strength if self.instance.pk else None
        # `schedule` is not a form field, so _post_clean leaves this value in place.
        self.instance.schedule = schedule
        started = cleaned.get("started") or (self.instance.started if self.instance.pk else None)
        stopped = cleaned.get("stopped")
        if stopped and started and stopped < started:
            self.add_error("stopped", "A course cannot stop before it starts.")
        changed = previous_strength != cleaned.get("strength") or previous_schedule != schedule
        self.split_course = False
        if self.instance.pk and self.instance.stopped is None and changed:
            change_date = cleaned.get("change_date")
            if not change_date:
                self.add_error(
                    "change_date",
                    "This ends the current course and starts a new one; enter the change date.",
                )
            elif started and change_date <= started:
                self.add_error("change_date", "The change date must be after the course start.")
            elif stopped and stopped <= change_date:
                self.add_error("stopped", "A course change must come before the stop date.")
            else:
                self.split_course = True
        if self.split_course:
            stop = stopped
            new_started = cleaned["change_date"]
            # The pre-change row keeps the start the owner posted, so the window validated
            # against the new course and the one written to the old one are the same.
            self.old_started = started
            # _post_clean validates the instance, which still carries the pre-split start.
            cleaned["started"] = new_started
        else:
            stop = stopped or self.instance.stopped
            new_started = started
        if self._overlapping(
            cleaned["substance"], new_started, stop, cleaned.get("verification_status")
        ):
            raise ValidationError(R.COURSE_OVERLAP)
        return cleaned

    def _overlapping(self, substance, started, stopped, status=None, *, lock=False):
        """The owner's other live courses of one substance that share a day with these dates.

        `status` belongs to the row the window belongs to: an edit that splits writes two rows,
        and each window is judged by its own substance and its own dismissal. A window the
        cleaned data says nothing about is judged by the row being edited.
        """
        return M.live_courses_overlapping(
            self.user,
            substance,
            started,
            stopped,
            status=self.instance.verification_status if status is None else status,
            exclude_pk=self.instance.pk,
            lock=lock,
        )

    @transaction.atomic
    def save(self, commit=True):
        status = self.cleaned_data.get("verification_status")
        if not self.instance.pk:
            new = super().save(commit=False)
            if self._overlapping(new.substance, new.started, new.stopped, status, lock=True):
                raise ValidationError(R.COURSE_OVERLAP)
            return super().save(commit=commit)
        new = super().save(commit=False)
        old = M.Medication.objects.select_for_update().get(pk=self.instance.pk)
        if old.valid_until is not None:
            raise ValidationError(
                gettext("A correction replaced this course; edit its replacement.")
            )
        if not getattr(self, "split_course", False):
            if self._overlapping(new.substance, new.started, new.stopped, status, lock=True):
                raise ValidationError(R.COURSE_OVERLAP)
            return super().save(commit=commit)
        change_date = self.cleaned_data["change_date"]
        stopped = self.cleaned_data.get("stopped")
        if self._overlapping(new.substance, change_date, stopped, status, lock=True):
            raise ValidationError(R.COURSE_OVERLAP)
        before = (old.started, old.stopped)
        old.started = getattr(self, "old_started", old.started)
        old.stopped = change_date - timedelta(days=1)
        # The row the split leaves behind may not widen into another course, but an overlap it
        # already had is not this edit's question: only the courses the new window adds count.
        widened = self._overlapping(
            old.substance, old.started, old.stopped, old.verification_status, lock=True
        )
        if set(widened) - set(self._overlapping(old.substance, *before, old.verification_status)):
            raise ValidationError(R.COURSE_OVERLAP)
        old.save()
        self.split_from = old.pk
        new.pk = None
        new._state.adding = True
        new.corrects = None
        new.source = M.Source.OWNER
        new.reported_by = ""
        new.started = change_date
        new.stopped = stopped
        new.save()
        stamp = earliest_known(old)
        type(new)._default_manager.filter(pk=new.pk).update(created_at=stamp)
        new.created_at = stamp
        return new


class DoseForm(OwnerForm):
    at = LocalDateTimeField()

    class Meta:
        model = M.Dose
        fields = ["status", "at", "dose", "reason"]


class VaccinationForm(OwnerForm):
    class Meta:
        model = M.Vaccination
        fields = [
            "vaccine",
            "status",
            "dose_number",
            "lot",
            "at",
            "site",
            "note",
            "verification_status",
        ]

    @property
    def warnings(self):
        at = self.cleaned_data.get("at") if self.is_valid() else None
        if self.cleaned_data.get("status") == "entered_in_error" and at:
            if at < timezone.localdate() - timedelta(days=30):
                return ["An entered-in-error vaccination older than 30 days; check the record."]
        return []


class AppointmentForm(OwnerForm):
    at = forms.DateTimeField(
        required=False, help_text="The day and time; leave it empty when only the day is known."
    )
    on = forms.DateField(
        required=False, help_text="The day alone, when the time is not known. Fill in one only."
    )

    class Meta:
        model = M.Appointment
        fields = [
            "at",
            "on",
            "practitioner",
            "practitioner_name",
            "specialty",
            "place",
            "reason",
            "status",
            "outcome_note",
        ]

    def clean(self):
        cleaned = super().clean()
        at, on = cleaned.get("at"), cleaned.get("on")
        if at is not None and on is not None:
            self.add_error("on", "Give a time or a day without one, not both.")
        elif at is None and on is None:
            self.add_error("at", "Give a time, or a day when the time is unknown.")
        elif at is None:
            cleaned["at"] = M.account_midnight(on)
        return cleaned

    @transaction.atomic
    def save(self, commit=True):
        if self.instance.pk:
            old = M.Appointment.objects.select_for_update().get(pk=self.instance.pk)
            if old.valid_until is not None:
                raise ValidationError(
                    gettext("A correction replaced this appointment; edit its replacement.")
                )
        return super().save(commit=commit)


class EventForm(OwnerForm):
    class Meta:
        model = M.Event
        fields = ["kind", "start", "end", "note"]


CENSOR_MARK = forms.ChoiceField(
    choices=[("", "—"), ("<", "less than"), (">", "greater than")],
    required=False,
    help_text="A printed bound, so the page can say >90 instead of 90.",
)


class LabForm(OwnerForm):
    """One analyte row, for editing a saved result."""

    qualifier = CENSOR_MARK

    class Meta:
        model = M.Lab
        fields = [
            "panel",
            "analyte",
            "value",
            "value_text",
            "qualifier",
            "unit",
            "ref_low",
            "ref_high",
            "fasting",
            "collected_at",
            "lab_name",
        ]
        # The panel is every row sharing a name and a collection time, so editing the time
        # moves this row out of its panel.
        help_texts = {"collected_at": "The panel is the rows with this name and collection time."}


class LabPanelForm(SafeErrors, forms.Form):
    """Panel-level fields of a new panel; the analyte rows come from a formset."""

    panel = forms.CharField(max_length=100)
    collected_at = LocalDateTimeField(label="Collected at")
    lab_name = forms.CharField(max_length=200, required=False, label="Lab")
    fasting = forms.NullBooleanField(required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs.setdefault("class", "input")
        if not self.is_bound:
            self.initial.setdefault(
                "collected_at", timezone.localtime().replace(second=0, microsecond=0)
            )
        self.fields["collected_at"].widget = LocalDateTimeInput(attrs={"class": "input"})


class LabAnalyteForm(SafeErrors, forms.ModelForm):
    """One analyte row; the view supplies owner, panel and collected_at."""

    qualifier = CENSOR_MARK

    class Meta:
        model = M.Lab
        fields = ["analyte", "value", "value_text", "qualifier", "unit", "ref_low", "ref_high"]
        labels = {"value_text": "Value (text)"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs.setdefault("class", "input")
            if isinstance(field, forms.DecimalField):
                field.widget.attrs.setdefault("inputmode", "decimal")
        self.fields["analyte"].widget.attrs["list"] = "known-analytes"


class LabImportForm(SafeErrors, forms.Form):
    """A pasted table of results, with the panel and lab a row may leave out."""

    rows = forms.CharField(
        widget=forms.Textarea(attrs={"rows": 14, "class": "input"}),
        label="Pasted rows",
        help_text=(
            "Comma, semicolon or tab separated, with a header line; "
            "columns this app does not store are ignored."
        ),
    )
    panel = forms.CharField(
        max_length=100,
        required=False,
        help_text="Used for rows whose table has no panel column.",
    )
    lab_name = forms.CharField(
        max_length=200,
        required=False,
        label="Lab",
        help_text="Used for rows whose table has no lab column.",
    )


# The two numbers of a panel are typed into fields named after the component's metric.
FIELD_OF = {"systolic_bp": "systolic", "diastolic_bp": "diastolic"}


class MeasurementForm(OwnerForm):
    """Every measurement in one form: one number, or a blood pressure pair as a panel.

    The metric decides which numbers apply. A paired metric stores its two numbers on
    component rows beside the panel; every other metric, pulse included, takes one value.
    """

    metric = forms.ChoiceField(
        choices=[
            (code, metric.display)
            for code, metric in R.METRICS.items()
            if not metric.paired and {"log", "panel"} & metric.use
        ]
    )
    systolic = forms.IntegerField(
        min_value=1, required=False, label="Systolic", help_text="Blood pressure only."
    )
    diastolic = forms.IntegerField(
        min_value=1, required=False, label="Diastolic", help_text="Blood pressure only."
    )
    at_default = forms.CharField(required=False, widget=forms.HiddenInput)

    class Meta:
        model = M.Measurement
        fields = ["metric", "value", "at", "posture", "side", "fasted", "device", "note"]
        labels = {"value": "Value", "side": "Arm"}

    def __init__(self, *args, user, fixed_metric=None, **kwargs):
        super().__init__(*args, user=user, **kwargs)
        self.warnings = []
        self.panel_quick = fixed_metric is not None
        # Which metrics are panels, for the script that drops the number box they cannot use.
        self.fields["metric"].widget.attrs["data-panel-metrics"] = " ".join(
            code for code, metric in R.METRICS.items() if metric.use == frozenset({"panel"})
        )
        self.fixed_metric = fixed_metric
        if self.panel_quick:
            # The quick path is blood pressure only: the metric cannot disagree with the layout,
            # and a panel has no single value, so that box is not offered at all.
            self.fields["metric"].widget = forms.HiddenInput()
            self.fields["metric"].required = False
            self.initial.setdefault("metric", fixed_metric)
            self.fixed_metric_label = R.METRICS[fixed_metric].display
            self.fields.pop("value", None)
            self.order_fields(["metric", "systolic", "diastolic"])
        # Read before binding: _post_clean overwrites instance.metric with the new choice.
        self._editing_panel = bool(self.instance.pk and self.instance.is_panel)
        if self._editing_panel and not self.is_bound:
            parts = self.instance.components_by_metric()
            for name, code in (("systolic", "systolic_bp"), ("diastolic", "diastolic_bp")):
                value = parts.get(code)
                self.initial[name] = None if value is None else int(value)
        if not self.is_bound and not self.instance.pk:
            # The hidden default carries exactly what the visible input shows, in whatever
            # format that field renders in, so a browser that submits it back untouched
            # matches it and the stale-minute check below can fire.
            self.initial["at_default"] = self.fields["at"].widget.format_value(self.initial["at"])

    def _range(self, field, metric, value):
        """A refused range is about one field, so its message and blanking land on that field."""
        try:
            return R.check_value(metric, value)
        except ValidationError as error:
            self.add_error(field, error)
            return []

    def clean_metric(self):
        if self.fixed_metric:
            # A posted metric is not honoured on the fixed path: the page is blood pressure.
            return self.fixed_metric
        return R.resolve_metric(self.cleaned_data["metric"]).code

    def clean(self):
        cleaned = super().clean()
        metric = R.METRICS.get(cleaned.get("metric"))
        if metric is None:
            return cleaned
        entered = {
            code: cleaned.get(name)
            for name, code in (
                ("systolic", "systolic_bp"),
                ("diastolic", "diastolic_bp"),
            )
            if cleaned.get(name) is not None
        }
        value = cleaned.get("value")
        # A zero is a reading, not an empty field, so it takes the range check too.
        self.warnings = self._range("value", metric, value) if value is not None else []
        self.warnings += [
            warning
            for code, number in entered.items()
            for warning in self._range(FIELD_OF[code], R.METRICS[code], number)
        ]
        if "panel" in metric.use:
            if value is not None:
                raise ValidationError("A blood pressure reading has no single value.")
            if {"systolic_bp", "diastolic_bp"} - set(entered):
                raise ValidationError("A blood pressure reading needs both numbers.")
        elif value is None:
            self.add_error("value", "This metric needs a value.")
        # A prefilled timestamp left untouched is stamped again, so a form opened hours
        # ago does not save the minute it was opened at.
        if cleaned.get("at_default") and self.data.get("at") == cleaned["at_default"]:
            cleaned["at"] = timezone.localtime().replace(second=0, microsecond=0)
        return cleaned

    @transaction.atomic
    def save(self, commit=True):
        # Two writes when a panel becomes a scalar: the row, then the components it owned.
        if "panel" in R.METRICS[self.cleaned_data["metric"]].use:
            return self._save_panel()
        instance = super().save(commit)
        if self._editing_panel:
            instance.components.all().delete()
        return instance

    @transaction.atomic
    def _save_panel(self):
        """The panel row carries the context; one component per number carries the reading."""
        panel = super().save(commit=False)
        panel.metric = "blood_pressure"
        panel.value = None
        panel.save()
        panel.components.all().delete()
        for code, name in (("systolic_bp", "systolic"), ("diastolic_bp", "diastolic")):
            metric = R.METRICS[code]
            M.Measurement.objects.create(
                user=self.user,
                # The panel keeps who reported it; its numbers must not change hands.
                source=panel.source,
                reported_by=panel.reported_by,
                metric=code,
                value=self.cleaned_data[name],
                unit=metric.unit,
                at=panel.at,
                parent=panel,
                side=panel.side,
                posture=panel.posture,
            )
        return panel


class SymptomForm(OwnerForm):
    severity = forms.TypedChoiceField(
        choices=[(value, str(value)) for value in range(R.SYMPTOM_SEVERITY_MAX + 1)],
        coerce=int,
        widget=forms.RadioSelect,
        empty_value=None,
        required=False,
    )
    onset_at = LocalDateTimeField()
    resolved_at = LocalDateTimeField(required=False)

    class Meta:
        model = M.Symptom
        fields = [
            "name",
            "severity",
            "interference",
            "onset_at",
            "resolved_at",
            "body_area",
            "side",
            "trigger",
            "note",
        ]


class CheckinForm(OwnerForm):
    at = LocalDateTimeField()

    class Meta:
        model = M.Checkin
        fields = ["at", *R.CHECKIN_FIELDS, "note"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in R.CHECKIN_FIELDS:
            low, high = R.CHECKIN_ANCHORS[name]
            self.fields[name] = forms.TypedChoiceField(
                choices=[(value, str(value)) for value in range(1, 6)],
                coerce=int,
                required=False,
                empty_value=None,
                widget=forms.RadioSelect,
                label=f"{name.replace('_', ' ').capitalize()} (1 {low}, 5 {high})",
            )


class MemoryForm(OwnerForm):
    observed_at = LocalDateTimeField()
    due_at = LocalDateTimeField(required=False)
    tags = forms.CharField(required=False, help_text="Comma separated.")

    class Meta:
        model = M.MemoryEntry
        fields = [
            "kind",
            "subject",
            "statement",
            "observed_at",
            "importance",
            "source_ref",
            "tags",
            "pinned",
            "due_at",
        ]
        help_texts = {
            "subject": "One slug, e.g. training, sleep, medication.",
            "statement": "One claim, in your own words. 280 characters.",
            "observed_at": "When this was true, not when you typed it.",
            "source_ref": "Where it came from: a conversation, a report, a device.",
            "due_at": "Required for a follow-up.",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            self.initial["tags"] = ", ".join(self.instance.tags)

    def clean_tags(self):
        return [part.strip() for part in self.cleaned_data["tags"].split(",") if part.strip()]


class MemoryEditForm(MemoryForm):
    """Typos, tags and pinning; a changed claim is a correction, not an edit."""

    # Declared on MemoryForm; an in-place edit never moves the observation time.
    observed_at = None

    class Meta(MemoryForm.Meta):
        fields = ["subject", "statement", "tags", "pinned", "due_at"]


class MemoryCorrectionForm(MemoryForm):
    """A new row that replaces the old claim; the server writes the correction chain."""

    class Meta(MemoryForm.Meta):
        fields = ["subject", "statement", "observed_at", "importance", "source_ref", "tags"]

    def save(self, commit=True):
        old = M.MemoryEntry._default_manager.get(pk=self.instance.corrects_id, user_id=self.user.pk)
        self.instance = super().save(commit=False)
        return M.apply_correction(old, self.instance)


TOKEN_NAME_TAKEN = "An active token already has this name."  # noqa: S105
TOKEN_MAX_DAYS = 3650


class TokenForm(SafeErrors, forms.Form):
    name = forms.CharField(max_length=100, help_text="Where this token is used, e.g. health-mcp.")
    expires_at = forms.DateTimeField(
        required=False,
        label="Expires at",
        widget=LocalDateTimeInput(attrs={"class": "input"}),
        help_text="Leave empty for no expiry, or pick a time up to ten years ahead.",
    )

    def __init__(self, *args, user, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)
        self.fields["name"].widget.attrs.setdefault("class", "input")

    def clean_name(self):
        name = self.cleaned_data["name"].strip()
        if M.ApiToken._default_manager.filter(
            user=self.user, name=name, revoked_at__isnull=True
        ).exists():
            raise ValidationError(TOKEN_NAME_TAKEN)
        return name

    def clean_expires_at(self):
        """A token that is already over, or outlives the app, is a typo, not a choice."""
        expires_at = self.cleaned_data["expires_at"]
        if expires_at is None:
            return None
        now = timezone.now()
        if expires_at <= now:
            raise ValidationError("Pick a time in the future, or leave it empty for no expiry.")
        if expires_at > now + timedelta(days=TOKEN_MAX_DAYS):
            raise ValidationError(f"Pick a time within {TOKEN_MAX_DAYS} days.")
        return expires_at


class NoteForm(OwnerForm):
    tags = forms.CharField(required=False, help_text="Comma separated.")

    class Meta:
        model = M.Note
        fields = ["at", "body", "tags"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            self.initial["tags"] = ", ".join(self.instance.tags)

    def clean_tags(self):
        return [part.strip() for part in self.cleaned_data["tags"].split(",") if part.strip()]


class LoginForm(AuthenticationForm):
    """A ticked box keeps the session past the browser window; unticked ends it there."""

    remember_me = forms.BooleanField(required=False, initial=True, label="Remember me")
