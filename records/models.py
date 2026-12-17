"""The data model: owner-scoped records, current-state rows, no revisions or tombstones."""

import hashlib
import json
import secrets
from datetime import UTC, date, datetime
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.serializers.json import DjangoJSONEncoder
from django.core.validators import MaxLengthValidator
from django.db import models, transaction
from django.db.models import F, Q
from django.utils import timezone
from django.utils.translation import gettext_lazy

from records import registries as R


def _plain(value):
    """A Decimal as plain digits: no exponent, no trailing zeros."""
    return format(value.normalize(), "f")


class Source:
    OWNER, CLIENT, IMPORT, DEVICE = R.SOURCE


def idempotent_key_constraint():
    """One row per owner per key: a retried write cannot leave a second one behind.

    A row written without a key carries the empty string, which is not an attempt, so the
    condition leaves every ordinary write unconstrained.
    """
    return models.UniqueConstraint(
        fields=["user", "idempotency_key"],
        condition=~Q(idempotency_key=""),
        name="%(app_label)s_%(class)s_idem",
    )


class OwnedRecord(models.Model):
    """Every health or memory row: whose it is, who reported it, when it changed."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, editable=False, related_name="+"
    )
    source = models.CharField(max_length=16, choices=R.choices(R.SOURCE), default=Source.OWNER)
    reported_by = models.CharField(max_length=100, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    idempotency_key = models.CharField(max_length=64, blank=True, default="", editable=False)

    class Meta:
        abstract = True
        ordering = ["-created_at"]
        constraints = [idempotent_key_constraint()]

    @property
    def is_client_written(self):
        return self.source == Source.CLIENT


class Correctable(OwnedRecord):
    """A row a later row can replace: the pair is lineage, not a second status vocabulary."""

    corrects = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    valid_until = models.DateTimeField(null=True, blank=True)

    def delete(self, *args, **kwargs):
        """Removing a correction undoes it: the row it replaced is current again."""
        replaced = self.corrects
        with transaction.atomic():
            if replaced is not None and isinstance(self, Medication):
                Dose._default_manager.filter(medication=self).update(medication=replaced)
            deleted = super().delete(*args, **kwargs)
            restore_replaced(replaced)
        return deleted

    class Meta(OwnedRecord.Meta):
        abstract = True


class Person(models.Model):
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="person"
    )
    name = models.CharField(max_length=200, blank=True)
    birth_date = models.DateField(null=True, blank=True)
    birth_date_precision = models.CharField(
        max_length=6, choices=R.choices(R.DATE_PRECISION), default="day"
    )
    sex_at_birth = models.CharField(
        max_length=8, choices=R.choices(R.SEX_AT_BIRTH), default="unknown"
    )
    gender = models.CharField(max_length=100, blank=True)
    height_cm = models.DecimalField(max_digits=5, decimal_places=1, null=True, blank=True)
    timezone = models.CharField(max_length=64, default="Europe/Stockholm")
    unit_system = models.CharField(max_length=8, choices=R.choices(R.UNIT_SYSTEM), default="metric")
    locale = models.CharField(max_length=16, blank=True, default="en")

    class Meta:
        verbose_name_plural = "person"
        constraints = [
            models.CheckConstraint(
                condition=Q(height_cm__gt=0) | Q(height_cm__isnull=True),
                name="person_height_positive",
            )
        ]

    def __str__(self):
        return self.name or self.user.get_username()

    @property
    def age_years(self):
        if not self.birth_date:
            return None
        from datetime import date

        today = date.today()
        years = today.year - self.birth_date.year
        if (today.month, today.day) < (self.birth_date.month, self.birth_date.day):
            years -= 1
        return years


class DomainState(models.Model):
    """Explicit 'not asked yet' or 'none'; 'present' is always derived from rows."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    domain = models.CharField(max_length=16, choices=R.choices(R.DOMAINS))
    state = models.CharField(max_length=8, choices=R.choices(R.DOMAIN_STATE), default="unknown")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["domain"]
        constraints = [
            models.UniqueConstraint(fields=["user", "domain"], name="uniq_domain_state"),
            models.CheckConstraint(
                condition=Q(state__in=["unknown", "none"]), name="domain_state_explicit"
            ),
        ]

    def __str__(self):
        return f"{self.domain}: {self.state}"


class DomainSetting(models.Model):
    """Whether a domain is part of this record: off hides it, it never deletes a row."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    domain = models.CharField(max_length=16, choices=R.choices(R.DOMAINS))
    enabled = models.BooleanField(default=True)

    class Meta:
        ordering = ["domain"]
        constraints = [
            models.UniqueConstraint(fields=["user", "domain"], name="uniq_domain_setting"),
        ]

    def __str__(self):
        return f"{self.domain}: {'on' if self.enabled else 'off'}"


def disabled_domains(user):
    return set(
        DomainSetting.objects.filter(user=user, enabled=False).values_list("domain", flat=True)
    )


class ApiToken(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    name = models.CharField(max_length=100)
    prefix = models.CharField(max_length=16, unique=True)
    key_hash = models.CharField(max_length=128, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "name"],
                condition=Q(revoked_at__isnull=True),
                name="uniq_active_token_name",
            )
        ]

    def __str__(self):
        return self.name

    @classmethod
    def issue(cls, user, name, expires_at=None):
        """Return the row and the one-time secret; only the digest is stored."""
        raw = "hi_" + secrets.token_urlsafe(32)
        token = cls._default_manager.create(
            user=user,
            name=name,
            prefix=raw[:12],
            key_hash=hashlib.sha256(raw.encode()).hexdigest(),
            expires_at=expires_at,
        )
        return token, raw

    def revoke(self):
        self.revoked_at = timezone.now()
        self.save(update_fields=["revoked_at"])

    @property
    def is_active(self):
        """A client can still use it: neither revoked nor past its expiry."""
        return self.revoked_at is None and (
            self.expires_at is None or self.expires_at > timezone.now()
        )


def snapshot_of(obj):
    """The columns of a row on its way out, JSON-safe: the one copy a wrong delete leaves."""
    values = {field.name: getattr(obj, field.attname) for field in obj._meta.concrete_fields}
    if isinstance(obj, Measurement) and obj.is_panel:
        # A panel's numbers are rows of its own, and the cascade takes them with it.
        values["components"] = [snapshot_of(part) for part in obj.components.all()]
    return json.loads(json.dumps(values, cls=DjangoJSONEncoder))


class AuditEntry(models.Model):
    """Counts and file names, and for a delete the row's own columns; nothing else a value."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    action = models.CharField(max_length=64)
    object_kind = models.CharField(max_length=64, blank=True)
    object_id = models.CharField(max_length=64, blank=True)
    detail = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["user", "-created_at"])]

    def __str__(self):
        return f"{self.action} {self.object_kind}"


class Environment(models.Model):
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+"
    )
    country = models.CharField(max_length=100, blank=True)
    region = models.CharField(max_length=100, blank=True)
    urban_rural = models.CharField(
        max_length=8, choices=R.choices(R.URBAN_RURAL), default="unknown"
    )
    gym_access = models.CharField(max_length=8, choices=R.choices(R.GYM_ACCESS), blank=True)
    equipment = models.JSONField(default=list, blank=True)
    work_pattern = models.CharField(
        max_length=8, choices=R.choices(R.WORK_PATTERN), default="unknown"
    )
    work_load = models.CharField(max_length=8, choices=R.choices(R.WORK_LOAD), default="unknown")
    cooking_facilities = models.CharField(
        max_length=8, choices=R.choices(R.COOKING_FACILITIES), blank=True
    )
    tobacco = models.CharField(max_length=8, choices=R.choices(R.TOBACCO), blank=True)
    tobacco_amount = models.CharField(max_length=100, blank=True)
    alcohol = models.CharField(max_length=12, choices=R.choices(R.ALCOHOL), blank=True)
    alcohol_units = models.CharField(max_length=100, blank=True)
    notes = models.TextField(max_length=2000, blank=True)

    def __str__(self):
        return "Environment"


class Goal(Correctable):
    metric = models.CharField(max_length=32)
    direction = models.CharField(max_length=8, choices=R.choices(R.GOAL_DIRECTION))
    target = models.DecimalField(max_digits=9, decimal_places=3)
    target_high = models.DecimalField(max_digits=9, decimal_places=3, null=True, blank=True)
    by = models.DateField(null=True, blank=True)
    review_at = models.DateField(null=True, blank=True)
    priority = models.PositiveSmallIntegerField(default=1)
    status = models.CharField(max_length=10, choices=R.choices(R.GOAL_STATUS), default="active")
    baseline_value = models.DecimalField(max_digits=9, decimal_places=3, null=True, blank=True)
    baseline_on = models.DateField(null=True, blank=True)
    note = models.TextField(blank=True)

    class Meta(OwnedRecord.Meta):
        constraints = [
            idempotent_key_constraint(),
            models.CheckConstraint(condition=Q(priority__gte=1), name="goal_priority_min"),
        ]

    def clean(self):
        metric = R.resolve_metric(self.metric)
        if "goal" not in metric.use:
            raise ValidationError({"metric": "This metric cannot be a goal."})
        self.metric = metric.code

    def __str__(self):
        return f"{self.metric} {self.direction} {self.target}"


class Program(Correctable):
    name = models.CharField(max_length=200)
    phase = models.CharField(max_length=100, blank=True)
    started = models.DateField(null=True, blank=True)
    ended = models.DateField(null=True, blank=True)
    sessions_per_week = models.PositiveSmallIntegerField(null=True, blank=True)
    deload_every_weeks = models.PositiveSmallIntegerField(null=True, blank=True)
    progression = models.TextField(blank=True)
    workout_types = models.JSONField(default=list, blank=True)

    class Meta(OwnedRecord.Meta):
        constraints = [
            idempotent_key_constraint(),
            models.CheckConstraint(
                condition=Q(ended__gte=F("started"))
                | Q(ended__isnull=True)
                | Q(started__isnull=True),
                name="program_ended_after_started",
            ),
        ]

    def __str__(self):
        return self.name


class Event(OwnedRecord):
    kind = models.CharField(max_length=12, choices=R.choices(R.EVENT_KIND))
    start = models.DateField()
    end = models.DateField(null=True, blank=True)
    note = models.CharField(max_length=200, blank=True)

    class Meta(OwnedRecord.Meta):
        indexes = [models.Index(fields=["user", "start"])]
        constraints = [
            idempotent_key_constraint(),
            models.CheckConstraint(
                condition=Q(end__gte=F("start")) | Q(end__isnull=True),
                name="event_end_after_start",
            ),
        ]

    def __str__(self):
        return f"{self.kind} {self.start}"


class Practitioner(OwnedRecord):
    name = models.CharField(max_length=200)
    specialty = models.CharField(max_length=100, blank=True)
    organisation = models.CharField(max_length=200, blank=True)
    contact = models.CharField(max_length=200, blank=True)

    def __str__(self):
        return self.name


class Condition(Correctable):
    name = models.CharField(max_length=200)
    code = models.CharField(max_length=32, blank=True)
    since = models.DateField(null=True, blank=True)
    since_precision = models.CharField(
        max_length=6, choices=R.choices(R.DATE_PRECISION), default="day"
    )
    status = models.CharField(
        max_length=14, choices=R.choices(R.CONDITION_STATUS), default="active"
    )
    verification_status = models.CharField(
        max_length=12, choices=R.choices(R.VERIFICATION_STATUS), default="confirmed"
    )
    severity = models.CharField(max_length=8, choices=R.choices(R.SEVERITY), blank=True)
    abatement = models.TextField(blank=True)
    note = models.TextField(blank=True)
    practitioner = models.ForeignKey(
        Practitioner, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta(OwnedRecord.Meta):
        indexes = [models.Index(fields=["user", "status"])]

    def __str__(self):
        return self.name


class Injury(Correctable):
    area = models.CharField(max_length=16, choices=R.choices(R.BODY_AREAS))
    side = models.CharField(max_length=6, choices=R.choices(R.BODY_SIDE), default="na")
    since = models.DateField(null=True, blank=True)
    since_precision = models.CharField(
        max_length=6, choices=R.choices(R.DATE_PRECISION), default="day"
    )
    status = models.CharField(max_length=10, choices=R.choices(R.INJURY_STATUS), default="active")
    verification_status = models.CharField(
        max_length=12, choices=R.choices(R.VERIFICATION_STATUS), default="confirmed"
    )
    mechanism = models.TextField(blank=True)
    rehab = models.TextField(blank=True)
    limits = models.JSONField(default=list, blank=True)

    class Meta(OwnedRecord.Meta):
        indexes = [models.Index(fields=["user", "status"])]

    def __str__(self):
        return R.area_label(self.area, self.side)


class Allergy(Correctable):
    substance = models.CharField(max_length=200)
    type = models.CharField(max_length=12, choices=R.choices(R.ALLERGY_TYPE), default="allergy")
    reaction = models.TextField(blank=True)
    severity = models.CharField(max_length=12, choices=R.choices(R.ALLERGY_SEVERITY), blank=True)
    criticality = models.CharField(
        max_length=18, choices=R.choices(R.ALLERGY_CRITICALITY), blank=True
    )
    note = models.TextField(blank=True)
    verification_status = models.CharField(
        max_length=12, choices=R.choices(R.VERIFICATION_STATUS), default="confirmed"
    )

    def __str__(self):
        return self.substance


class Medication(Correctable):
    kind = models.CharField(
        max_length=10, choices=R.choices(R.MEDICATION_KIND), default="medication"
    )
    substance = models.CharField(max_length=200)
    strength = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    unit = models.CharField(max_length=12, choices=R.choices(R.STRENGTH_UNITS), blank=True)
    route = models.CharField(max_length=16, choices=R.choices(R.ROUTES), blank=True)
    schedule = models.JSONField(default=dict, blank=True)
    started = models.DateField(null=True, blank=True)
    stopped = models.DateField(null=True, blank=True)
    indication = models.TextField(blank=True)
    practitioner = models.ForeignKey(
        Practitioner, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    purpose_note = models.TextField(blank=True, validators=[MaxLengthValidator(2000)])
    verification_status = models.CharField(
        max_length=12, choices=R.choices(R.VERIFICATION_STATUS), default="confirmed"
    )

    class Meta(OwnedRecord.Meta):
        constraints = [
            idempotent_key_constraint(),
            models.CheckConstraint(
                condition=Q(stopped__gte=F("started"))
                | Q(stopped__isnull=True)
                | Q(started__isnull=True),
                name="medication_stopped_after_started",
            ),
        ]

    def check_overlap(self):
        """Refuse a live course that shares a day with another live course of its substance."""
        if live_courses_overlapping(
            self.user,
            self.substance,
            self.started,
            self.stopped,
            status=self.verification_status,
            exclude_pk=self.pk,
        ):
            raise ValidationError(R.COURSE_OVERLAP)

    def clean(self):
        if self.schedule:
            self.schedule = R.validate_schedule(self.schedule)
        self.substance = self.substance.strip()
        if self.unit:
            try:
                self.unit = R.canonical_unit(self.unit)
            except ValidationError as exc:
                raise ValidationError({"unit": exc.messages[0]}) from exc
        self.check_overlap()

    def __str__(self):
        return self.substance

    @property
    def is_active(self):
        return self.stopped is None


class Dose(Correctable):
    medication = models.ForeignKey(Medication, on_delete=models.PROTECT, related_name="doses")
    status = models.CharField(max_length=8, choices=R.choices(R.DOSE_STATUS), default="taken")
    at = models.DateTimeField()
    scheduled_for = models.DateTimeField(null=True, blank=True)
    dose = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    reason = models.CharField(max_length=200, blank=True)

    class Meta(OwnedRecord.Meta):
        ordering = ["-at"]
        indexes = [
            models.Index(fields=["user", "-at"]),
            models.Index(fields=["medication", "at"]),
        ]
        constraints = [
            idempotent_key_constraint(),
            models.UniqueConstraint(
                fields=["user", "medication", "scheduled_for"],
                condition=Q(scheduled_for__isnull=False, valid_until__isnull=True),
                name="uniq_dose_per_slot",
            ),
        ]

    def __str__(self):
        return f"{self.medication} {self.status}"


class Vaccination(Correctable):
    vaccine = models.CharField(max_length=200)
    status = models.CharField(
        max_length=16, choices=R.choices(R.VACCINATION_STATUS), default="completed"
    )
    dose_number = models.PositiveSmallIntegerField(null=True, blank=True)
    lot = models.CharField(max_length=100, blank=True)
    at = models.DateField(null=True, blank=True)
    site = models.CharField(max_length=100, blank=True)
    note = models.TextField(blank=True, validators=[MaxLengthValidator(2000)])
    verification_status = models.CharField(
        max_length=12, choices=R.choices(R.VERIFICATION_STATUS), default="confirmed"
    )

    def __str__(self):
        return self.vaccine


class Lab(OwnedRecord):
    """One analyte in a panel; exactly one of value and value_text."""

    panel = models.CharField(max_length=100)
    analyte = models.CharField(max_length=100)
    analyte_code = models.CharField(max_length=100, blank=True)
    qualifier = models.CharField(max_length=1, blank=True)
    value = models.DecimalField(max_digits=9, decimal_places=4, null=True, blank=True)
    value_text = models.CharField(max_length=100, null=True, blank=True)
    unit = models.CharField(max_length=32, blank=True)
    ref_low = models.DecimalField(max_digits=9, decimal_places=4, null=True, blank=True)
    ref_high = models.DecimalField(max_digits=9, decimal_places=4, null=True, blank=True)
    fasting = models.BooleanField(null=True, blank=True)
    collected_at = models.DateTimeField()
    lab_name = models.CharField(max_length=200, blank=True)

    class Meta(OwnedRecord.Meta):
        verbose_name_plural = "labs"
        ordering = ["-collected_at"]
        indexes = [
            models.Index(fields=["user", "-collected_at"]),
            models.Index(fields=["user", "analyte_code", "-collected_at"]),
        ]
        constraints = [
            idempotent_key_constraint(),
            models.CheckConstraint(
                condition=(Q(value__isnull=False) & Q(value_text__isnull=True))
                | (Q(value__isnull=True) & Q(value_text__isnull=False)),
                name="lab_value_xor_text",
            ),
        ]

    def clean(self):
        if (self.value is None) == (self.value_text is None):
            raise ValidationError("A result needs a number or a text value, not both.")
        self.unit = R.canonical_lab_unit(self.unit)
        if self.qualifier and self.qualifier not in R.LAB_QUALIFIERS:
            raise ValidationError({"qualifier": "A censor mark is <, > or nothing."})
        if self.qualifier and self.value is None:
            raise ValidationError({"qualifier": "A censor mark belongs to a number, not to text."})

    def save(self, *args, **kwargs):
        """Every write carries the folded code, so no importer can leave the analyte pages empty."""
        self.analyte_code = R.canonical_analyte(self.analyte)
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.panel} {self.analyte}"


class Measurement(Correctable):
    metric = models.CharField(max_length=32)
    value = models.DecimalField(max_digits=9, decimal_places=3, null=True, blank=True)
    unit = models.CharField(max_length=16, blank=True)
    at = models.DateTimeField()
    posture = models.CharField(max_length=8, choices=R.choices(R.POSTURE), blank=True)
    side = models.CharField(max_length=6, choices=R.choices(R.SIDE), blank=True)
    fasted = models.BooleanField(null=True, blank=True)
    device = models.CharField(max_length=100, blank=True)
    parent = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.CASCADE, related_name="components"
    )
    note = models.CharField(max_length=200, blank=True)

    class Meta(OwnedRecord.Meta):
        ordering = ["-at"]
        indexes = [
            models.Index(fields=["user", "-at"]),
            models.Index(fields=["user", "metric", "-at"]),
        ]

    def clean(self):
        metric = R.resolve_metric(self.metric)
        if not {"log", "panel"} & metric.use:
            raise ValidationError({"metric": "This metric cannot be measured."})
        self.metric = metric.code
        # Before the panel branch returns: a component's owner is validated too.
        if self.parent and self.parent.user_id != self.user_id:
            raise ValidationError({"parent": "Unknown measurement."})
        if "panel" in metric.use:
            # A panel carries no number of its own: its components hold the reading.
            if self.value is not None:
                raise ValidationError({"value": "A panel reading has no single value."})
            self.unit = ""
            return
        if self.value is not None:
            self.value = Decimal(self.value).quantize(Decimal(1).scaleb(-metric.digits))
        if self.unit and self.unit != metric.unit:
            raise ValidationError({"unit": "Unit does not match the metric."})
        self.unit = metric.unit

    @property
    def is_panel(self):
        """A reading of two numbers, stored as this row plus one component per number."""
        metric = R.METRICS.get(self.metric)
        return metric is not None and "panel" in metric.use

    def components_by_metric(self):
        return {part.metric: part.value for part in self.components.all()}

    def ordered_components(self):
        """Components in registry order, so systolic_bp leads its own panel."""
        order = {code: index for index, code in enumerate(R.METRICS)}
        parts = list(self.components.all())
        return sorted(parts, key=lambda part: order.get(part.metric, len(order)))

    @property
    def reading(self):
        """`120/80` for a panel, the plain number otherwise; `—` when nothing is recorded."""
        if self.is_panel:
            parts = self.components_by_metric()
            numbers = [parts.get("systolic_bp"), parts.get("diastolic_bp")]
        else:
            numbers = [self.value]
        if any(number is None for number in numbers):
            return "—"
        return "/".join(_plain(number) for number in numbers)

    @property
    def unit_text(self):
        """`mmHg` for a panel, whose own unit column is empty; the stored unit otherwise."""
        if self.is_panel:
            unit = R.METRICS["systolic_bp"].unit
        else:
            unit = self.unit
        return R.UNIT_DISPLAY.get(unit, unit)

    def __str__(self):
        return f"{self.metric} {self.value if self.value is not None else ''}".strip()


class Symptom(OwnedRecord):
    name = models.CharField(max_length=200)
    severity = models.PositiveSmallIntegerField(null=True, blank=True)
    interference = models.CharField(
        max_length=8, choices=R.choices(R.SYMPTOM_INTERFERENCE), blank=True
    )
    onset_at = models.DateTimeField()
    resolved_at = models.DateTimeField(null=True, blank=True)
    body_area = models.CharField(max_length=16, choices=R.choices(R.BODY_AREAS), blank=True)
    side = models.CharField(max_length=6, choices=R.choices(R.BODY_SIDE), default="na")
    trigger = models.CharField(max_length=200, blank=True)
    note = models.TextField(blank=True)

    class Meta(OwnedRecord.Meta):
        ordering = ["-onset_at"]
        indexes = [models.Index(fields=["user", "-onset_at"])]
        constraints = [
            idempotent_key_constraint(),
            models.CheckConstraint(
                condition=Q(severity__gte=0, severity__lte=R.SYMPTOM_SEVERITY_MAX)
                | Q(severity__isnull=True),
                name="symptom_severity_range",
            ),
            models.CheckConstraint(
                condition=Q(resolved_at__gte=F("onset_at")) | Q(resolved_at__isnull=True),
                name="symptom_resolved_after_onset",
            ),
        ]

    def __str__(self):
        return self.name


class Checkin(OwnedRecord):
    at = models.DateTimeField()
    energy = models.PositiveSmallIntegerField(null=True, blank=True)
    mood = models.PositiveSmallIntegerField(null=True, blank=True)
    hunger = models.PositiveSmallIntegerField(null=True, blank=True)
    soreness = models.PositiveSmallIntegerField(null=True, blank=True)
    sleep_quality = models.PositiveSmallIntegerField(null=True, blank=True)
    stress = models.PositiveSmallIntegerField(null=True, blank=True)
    note = models.TextField(blank=True)

    class Meta(OwnedRecord.Meta):
        ordering = ["-at"]
        indexes = [models.Index(fields=["user", "-at"])]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(**{f"{field}__gte": 1, f"{field}__lte": 5})
                | models.Q(**{f"{field}__isnull": True}),
                name=f"checkin_{field}_range",
            )
            for field in R.CHECKIN_FIELDS
        ] + [idempotent_key_constraint()]

    def __str__(self):
        return f"Check-in {self.at:%Y-%m-%d}"


class Note(OwnedRecord):
    at = models.DateTimeField()
    body = models.TextField(validators=[MaxLengthValidator(5000)])
    tags = models.JSONField(default=list, blank=True)

    class Meta(OwnedRecord.Meta):
        ordering = ["-at"]
        indexes = [models.Index(fields=["user", "-at"])]

    def __str__(self):
        return self.body[:60]


class MemoryEntry(OwnedRecord):
    """One claim per row, the owner's wording; a changed claim is a new correction."""

    kind = models.CharField(max_length=14, choices=R.choices(R.MEMORY_KIND))
    subject = models.CharField(max_length=64)
    statement = models.CharField(max_length=280)
    observed_at = models.DateTimeField()
    source_ref = models.CharField(max_length=200, blank=True)
    importance = models.PositiveSmallIntegerField(default=3)
    status = models.CharField(max_length=10, choices=R.choices(R.MEMORY_STATUS), default="active")
    corrects = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="corrected_by"
    )
    valid_until = models.DateTimeField(null=True, blank=True)
    pinned = models.BooleanField(default=False)
    locked = models.BooleanField(default=False)
    due_at = models.DateTimeField(null=True, blank=True)
    tags = models.JSONField(default=list, blank=True)

    class Meta(OwnedRecord.Meta):
        verbose_name_plural = "memory entries"
        ordering = ["-observed_at"]
        indexes = [
            models.Index(fields=["user", "status", "kind", "subject"]),
            models.Index(fields=["user", "pinned", "-observed_at"]),
        ]
        constraints = [
            idempotent_key_constraint(),
            models.CheckConstraint(
                condition=Q(importance__gte=1, importance__lte=5), name="memory_importance_range"
            ),
            models.CheckConstraint(
                condition=Q(due_at__isnull=False) | ~Q(kind="follow_up"),
                name="memory_follow_up_has_due_at",
            ),
            models.CheckConstraint(
                condition=Q(valid_until__gte=F("observed_at")) | Q(valid_until__isnull=True),
                name="memory_valid_until_after_observed",
            ),
        ]

    @property
    def recorded_at(self):
        """When the row was written; created_at never changes."""
        return self.created_at

    def clean(self):
        self.subject = R.normalise_subject(self.subject)
        if self.kind == "follow_up" and self.due_at is None:
            raise ValidationError({"due_at": "A follow-up needs a due date."})
        if self.kind == "correction" and not self.corrects_id:
            raise ValidationError({"kind": "A correction must correct an existing entry."})
        # These checks describe creating a correction; after it supersedes the old claim,
        # the predecessor's status is legitimately no longer active.
        if self.corrects_id and self._state.adding:
            if self.corrects.user_id != self.user_id:
                raise ValidationError("Unknown entry.")
            if self.corrects.status != "active":
                raise ValidationError("This claim is no longer active; correct its replacement.")
            # A missing or unparseable timestamp is a field error, not a crash.
            if self.observed_at and self.observed_at < self.corrects.observed_at:
                raise ValidationError(
                    {"observed_at": "A correction cannot be observed before the claim it corrects."}
                )

    def __str__(self):
        return self.statement

    def delete(self, *args, **kwargs):
        """Removing a correction restores the claim it superseded, wording and status alike."""
        replaced = self.corrects
        with transaction.atomic():
            deleted = super().delete(*args, **kwargs)
            restore_replaced(replaced)
        return deleted


class Proposal(OwnedRecord):
    """An agent's request that the owner retract one row; only the owner's click deletes."""

    collection = models.CharField(max_length=32)
    row_id = models.PositiveBigIntegerField()
    reason = models.TextField(validators=[MaxLengthValidator(2000)])
    status = models.CharField(max_length=9, choices=R.choices(R.PROPOSAL_STATUS), default="pending")
    decided_at = models.DateTimeField(null=True, blank=True)

    class Meta(OwnedRecord.Meta):
        indexes = [models.Index(fields=["user", "status", "-created_at"])]
        constraints = [
            idempotent_key_constraint(),
            models.UniqueConstraint(
                fields=["user", "collection", "row_id"],
                condition=Q(status="pending"),
                name="uniq_pending_proposal",
            ),
        ]

    def __str__(self):
        return f"{self.collection} #{self.row_id}"


def apply_correction(old, correction):
    """One transaction: the old row stops being current before the replacement is checked."""
    model = type(old)
    with transaction.atomic():
        old = (
            model._default_manager.filter(user_id=correction.user_id)
            .select_for_update()
            .get(pk=old.pk)
        )
        if old.valid_until is not None:
            raise ValidationError("This row has already been corrected.")
        if getattr(old, "verification_status", None) == "refuted":
            raise ValidationError(
                gettext_lazy("This row was dismissed; add a new one instead of correcting it.")
            )
        correction.corrects = old
        if isinstance(old, MemoryEntry):
            if old.locked:
                raise ValidationError("This entry is locked; unlock it before correcting it.")
            if old.status != "active":
                raise ValidationError("This claim is no longer active; correct its replacement.")
            old.status = "superseded"
            correction.kind = "correction"
            correction.status = "active"
            correction.save()
            old.valid_until = correction.observed_at
            old.save(update_fields=["status", "valid_until", "updated_at"])
            return correction
        if isinstance(old, Appointment):
            correction.status = old.status
        old.valid_until = timezone.now()
        old.save(update_fields=["valid_until", "updated_at"])
        correction.full_clean()
        correction.save()
        if isinstance(old, Medication):
            Dose._default_manager.filter(medication=old).update(medication=correction)
    return correction


def current_rows(queryset):
    """A dated-out row is a record's history, so no count, list or state reads it as current."""
    if any(field.name == "valid_until" for field in queryset.model._meta.fields):
        return queryset.filter(valid_until__isnull=True)
    return queryset


def live_rows(queryset):
    """What the owner still asserts: neither replaced by a correction nor refuted in review."""
    queryset = current_rows(queryset)
    if any(field.name == "verification_status" for field in queryset.model._meta.fields):
        return queryset.filter(verification_status__in=R.TAKEN_AS_TRUE)
    return queryset


def restore_replaced(replaced):
    """Deleting a correction undoes it: the row it replaced is current again."""
    if replaced is None or replaced.valid_until is None:
        return
    replaced.valid_until = None
    fields = ["valid_until", "updated_at"]
    if getattr(replaced, "status", None) == "superseded":
        replaced.status = "active"
        fields.append("status")
    replaced.full_clean()
    replaced.save(update_fields=fields)


def account_midnight(day):
    """The day's first instant in the account's own zone, which the request activates.

    A zone whose clocks jump over midnight starts that day at the moment they jump, so the
    value is normalised through UTC instead of being taken as the midnight a wall clock shows.
    """
    zone = timezone.get_current_timezone()
    start = datetime.combine(day, datetime.min.time(), tzinfo=zone)
    return start.astimezone(UTC).astimezone(zone)


class Appointment(Correctable):
    at = models.DateTimeField()
    on = models.DateField(null=True, blank=True)
    practitioner = models.ForeignKey(
        Practitioner, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    practitioner_name = models.CharField(max_length=200, blank=True)
    specialty = models.CharField(max_length=100, blank=True)
    place = models.CharField(max_length=200, blank=True)
    reason = models.CharField(max_length=200, blank=True)
    status = models.CharField(
        max_length=10, choices=R.choices(R.APPOINTMENT_STATUS), default="planned"
    )
    outcome_note = models.TextField(blank=True)

    class Meta(OwnedRecord.Meta):
        ordering = ["at"]
        indexes = [models.Index(fields=["user", "at"])]

    def clean(self):
        # A day on its own has one instant: the midnight that starts it in the account's zone.
        if self.on is not None:
            self.at = account_midnight(self.on)

    def __str__(self):
        day = self.on or timezone.localtime(self.at).date()
        return f"{self.practitioner_name or self.place or 'Appointment'} {day:%Y-%m-%d}"


def upcoming_appointments(user):
    """Planned appointments still to come: a day without a time counts for that whole day."""
    return Appointment._default_manager.filter(
        Q(on__gte=timezone.localdate()) | Q(on__isnull=True, at__gte=timezone.now()),
        user=user,
        status="planned",
        valid_until__isnull=True,
    )


def dates_overlap(first_start, first_stop, second_start, second_stop):
    """Two inclusive date ranges share at least one day; None stops mean ongoing."""
    return (first_start or date.min) <= (second_stop or date.max) and (
        second_start or date.min
    ) <= (first_stop or date.max)


def live_courses_overlapping(
    user, substance, started, stopped, *, status, exclude_pk=None, lock=False
):
    """The owner's other live courses of one substance that share a day with these dates.

    `status` is the status of the row the window belongs to, and a dismissed course schedules
    nothing, so it collides with nothing: the edit that puts it back in the queue must stay
    reachable.
    """
    if status == "refuted":
        return []
    rows = Medication.objects.filter(
        user=user,
        substance__iexact=substance,
        valid_until__isnull=True,
        verification_status__in=R.TAKEN_AS_TRUE,
    ).exclude(pk=exclude_pk)
    if lock:
        rows = rows.select_for_update()
    return [row for row in rows if dates_overlap(started, stopped, row.started, row.stopped)]


# The collections a proposal may name, keyed by the API's own path segment.
COLLECTION_MODELS = {
    "allergies": Allergy,
    "appointments": Appointment,
    "checkins": Checkin,
    "conditions": Condition,
    "doses": Dose,
    "events": Event,
    "goals": Goal,
    "injuries": Injury,
    "labs": Lab,
    "measurements": Measurement,
    "medications": Medication,
    "memory": MemoryEntry,
    "notes": Note,
    "programs": Program,
    "symptoms": Symptom,
    "vaccinations": Vaccination,
}


DOMAIN_MODELS = {
    "identity": Person,
    "environment": Environment,
    "goals": Goal,
    "program": Program,
    "conditions": Condition,
    "injuries": Injury,
    "allergies": Allergy,
    "medications": Medication,
    "measurements": Measurement,
    "symptoms": Symptom,
    "checkins": Checkin,
    "vaccinations": Vaccination,
    "appointments": Appointment,
    "notes": Note,
    "labs": Lab,
    "memory": MemoryEntry,
}


def domain_state(user, domain):
    """Rows mean present; an explicit none stands until a row recorded or changed after it."""
    model = DOMAIN_MODELS.get(domain)
    explicit = DomainState.objects.filter(user=user, domain=domain).first()
    if explicit is not None and explicit.state == "none":
        answered = (
            model is not None
            and live_rows(model._default_manager.filter(user=user))
            .filter(Q(created_at__gt=explicit.updated_at) | Q(updated_at__gt=explicit.updated_at))
            .exists()
        )
        if not answered:
            return "none"
    if model is not None and live_rows(model._default_manager.filter(user=user)).exists():
        return "present"
    return "unknown"
