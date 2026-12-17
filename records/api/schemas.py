"""Every request and response shape the API declares, one class per resource."""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal, Union, get_args

from django.core.exceptions import FieldDoesNotExist
from django.core.exceptions import ValidationError as DjangoValidationError
from django.utils import timezone
from ninja import Schema
from pydantic import (
    AfterValidator,
    AwareDatetime,
    BeforeValidator,
    ConfigDict,
    Field,
    PlainSerializer,
    StrictInt,
    TypeAdapter,
    computed_field,
    create_model,
    field_validator,
    model_serializer,
    model_validator,
)
from pydantic_core import PydanticCustomError

from records import models as M
from records import registries as R

# A schema field named `date` would shadow the type inside the class body.
Date = date

# Pydantic v2 writes a Decimal as a JSON string; the contract says numbers, so responses
# use `Number`. Input schemas use plain `Decimal`: dumping a request through the float
# serialiser corrupts values like 88.1 before Django checks the scale.
Number = Annotated[Decimal, PlainSerializer(lambda value: float(value), return_type=float)]


def fold_unit(value):
    """The spelling a client types folds onto the canonical code; the model refuses the rest."""
    if not value:
        return value
    try:
        return R.canonical_unit(value)
    except DjangoValidationError:
        return value


Unit = Annotated[str, AfterValidator(fold_unit)]

# The second closed set a write has to satisfy. The codes are the registry's, and the aliases
# are listed beside them because the write endpoints fold one onto the other.
METRIC_CODES = [
    *R.METRICS,
    *(alias for alias in sorted(R.METRIC_ALIASES) if alias not in R.METRICS),
]


# The collections a proposal may name: the ones with a write endpoint, so a row it names is a
# row a client can also reach. The map is the model's, so the two cannot disagree.
COLLECTION_CODES = tuple(M.COLLECTION_MODELS)


def canonical_metric(value):
    """The code the registry stores for a code or alias; one it does not know is refused here.

    A write body names a metric, so the closed set is checked before the router runs; a stored
    row may hold a code retired after it was written, and no read shape uses this.
    """
    try:
        return R.resolve_metric(value).code
    except DjangoValidationError:
        raise PydanticCustomError("enum", "Unknown metric.") from None


MetricCode = Annotated[
    str,
    Field(
        max_length=32,
        json_schema_extra={"enum": METRIC_CODES},
        description=(
            "A code `GET /api/v1/metrics` publishes, or one of the registry's short aliases, "
            "stored under the canonical code. `blood_pressure` is a panel and takes "
            "`components` rather than a value; `systolic_bp`, `diastolic_bp` and `pulse` are "
            "codes of their own, and `workout_sessions` carries goals only."
        ),
    ),
    AfterValidator(canonical_metric),
]


class Envelope(Schema):
    contract_version: str
    generated_at: str
    registry_version: int


class ErrorBody(Schema):
    code: str
    message: str
    details: list[str] | None = None
    allowed: list[str] | None = None
    required: list[str] | None = None
    unknown: list[str] | None = None
    fields: dict[str, str] | None = None


class ErrorOut(Envelope):
    error: ErrorBody


class LivenessOut(Envelope):
    status: str


class RecordOut(Schema):
    id: int
    source: str
    reported_by: str
    created_at: datetime
    updated_at: datetime
    warnings: list[str] = Field(default_factory=list)


class Page[T](Schema):
    items: list[T]
    count: int
    next: str | None
    previous: str | None
    has_more: bool
    contract_version: str
    generated_at: str
    registry_version: int


class LimitOut(Schema):
    pattern: str
    kind: str
    exercise: str | None = None
    note: str | None = None


class GoalOut(RecordOut):
    corrects_id: int | None = None
    valid_until: datetime | None = None
    metric: str
    direction: str
    target: Number
    target_high: Number | None = None
    by: date | None = None
    review_at: date | None = None
    priority: int
    status: str
    baseline_value: Number | None = None
    baseline_on: date | None = None
    note: str


class ProgramOut(RecordOut):
    corrects_id: int | None = None
    valid_until: datetime | None = None
    name: str
    phase: str
    started: date | None = None
    ended: date | None = None
    sessions_per_week: int | None = None
    deload_every_weeks: int | None = None
    progression: str
    workout_types: list[str]


class EventOut(RecordOut):
    kind: str
    start: date
    end: date | None = None
    note: str


class ConditionOut(RecordOut):
    corrects_id: int | None = None
    valid_until: datetime | None = None
    name: str
    code: str
    since: date | None = None
    since_precision: str
    status: str
    verification_status: str
    severity: str
    abatement: str
    note: str
    practitioner_id: int | None = None


class InjuryOut(RecordOut):
    corrects_id: int | None = None
    valid_until: datetime | None = None
    area: str
    side: str
    since: date | None = None
    since_precision: str
    status: str
    verification_status: str
    mechanism: str
    rehab: str
    limits: list[LimitOut]


class AllergyOut(RecordOut):
    corrects_id: int | None = None
    valid_until: datetime | None = None
    substance: str
    type: str
    reaction: str
    severity: str
    criticality: str
    note: str
    verification_status: str


class MedicationOut(RecordOut):
    corrects_id: int | None = None
    valid_until: datetime | None = None
    kind: str
    substance: str
    strength: Number | None = None
    unit: str
    route: str
    schedule: dict[str, Any]
    started: date | None = None
    stopped: date | None = None
    indication: str
    practitioner_id: int | None = None
    purpose_note: str
    verification_status: str


class DoseOut(RecordOut):
    corrects_id: int | None = None
    valid_until: datetime | None = None
    medication_id: int
    status: str
    at: datetime
    scheduled_for: datetime | None = None
    dose: Number | None = None
    reason: str


class VaccinationOut(RecordOut):
    corrects_id: int | None = None
    valid_until: datetime | None = None
    vaccine: str
    status: str
    dose_number: int | None = None
    lot: str
    at: date | None = None
    site: str
    note: str
    verification_status: str


class LabOut(RecordOut):
    panel: str
    analyte: str
    analyte_code: str
    qualifier: str
    value: Number | None = None
    value_text: str | None = None
    unit: str
    ref_low: Number | None = None
    ref_high: Number | None = None
    fasting: bool | None = None
    collected_at: datetime
    lab_name: str

    @model_validator(mode="after")
    def code_is_todays_fold(self):
        """Whatever the row stored, the published code is the one the table reads today."""
        self.analyte_code = R.canonical_analyte(self.analyte)
        return self

    @computed_field
    @property
    def analyte_family(self) -> str:
        """The graph key the lab pages group on, read off the published code so the two agree."""
        return R.analyte_family(self.analyte_code)


class ComponentOut(Schema):
    id: int
    metric: str
    value: Number | None = None
    unit: str
    posture: str
    side: str
    fasted: bool | None = None


COMPONENT_ORDER = {code: index for index, code in enumerate(R.METRICS)}


def component_rank(part) -> int:
    """Registry position of a component, whether it arrives as a row or as a dumped dict."""
    metric = part.get("metric") if isinstance(part, dict) else part.metric
    return COMPONENT_ORDER.get(metric, len(COMPONENT_ORDER))


class MeasurementOut(RecordOut):
    corrects_id: int | None = None
    valid_until: datetime | None = None
    metric: str
    value: Number | None = None
    unit: str
    at: datetime
    posture: str
    side: str
    fasted: bool | None = None
    device: str
    note: str
    components: list[ComponentOut] = Field(default_factory=list)

    @field_validator("components", mode="before")
    @classmethod
    def _components_in_registry_order(cls, components):
        """Every component shares the panel's `at`, so the database order is arbitrary."""
        return sorted(components or (), key=component_rank)


class SymptomOut(RecordOut):
    name: str
    severity: int | None = None
    interference: str
    onset_at: datetime
    resolved_at: datetime | None = None
    body_area: str
    side: str
    trigger: str
    note: str


class CheckinOut(RecordOut):
    at: datetime
    energy: int | None = None
    mood: int | None = None
    hunger: int | None = None
    soreness: int | None = None
    sleep_quality: int | None = None
    stress: int | None = None
    note: str


class NoteOut(RecordOut):
    at: datetime
    body: str
    tags: list[str]


class AppointmentOut(RecordOut):
    corrects_id: int | None = None
    valid_until: datetime | None = None
    at: datetime
    on: date | None = None
    practitioner_id: int | None = None
    practitioner_name: str
    specialty: str
    place: str
    reason: str
    status: str
    outcome_note: str


class MemoryOut(RecordOut):
    kind: str
    subject: str
    statement: str
    observed_at: datetime
    recorded_at: datetime
    source_ref: str
    importance: int
    status: str
    corrects_id: int | None = None
    valid_until: datetime | None = None
    pinned: bool
    locked: bool
    due_at: datetime | None = None
    tags: list[str]


class ProposalOut(RecordOut):
    collection: str
    row_id: int
    reason: str
    status: str
    decided_at: datetime | None = None


class PractitionerOut(RecordOut):
    name: str
    specialty: str
    organisation: str
    contact: str


class PersonOut(Schema):
    name: str
    birth_date: date | None = None
    birth_date_precision: str
    sex_at_birth: str
    gender: str
    height_cm: Number | None = None
    timezone: str
    unit_system: str
    locale: str
    age_years: int | None = None


class PersonEnvelope(Schema):
    contract_version: str
    generated_at: str
    registry_version: int
    person: PersonOut


class EnvironmentOut(Schema):
    country: str
    region: str
    urban_rural: str
    gym_access: str
    equipment: list[str]
    work_pattern: str
    work_load: str
    cooking_facilities: str
    tobacco: str
    tobacco_amount: str
    alcohol: str
    alcohol_units: str
    notes: str
    state: str = "unknown"


class EnvironmentEnvelope(Schema):
    contract_version: str
    generated_at: str
    registry_version: int
    environment: EnvironmentOut


class StateOut(Schema):
    domain: str
    state: str


class StateEnvelope(Schema):
    contract_version: str
    generated_at: str
    registry_version: int
    state: StateOut


class ExpectedDoseOut(Schema):
    medication_id: int
    substance: str
    strength: Number | None = None
    unit: str
    date: Date
    scheduled_for: datetime


class DayAdherence(Schema):
    date: Date
    expected: int
    taken: int
    skipped: int
    unlogged: int


class AdherenceOut(Schema):
    expected: int
    taken: int
    skipped: int
    unlogged: int
    coverage: float | None = None
    days: list[DayAdherence]
    contract_version: str
    generated_at: str
    registry_version: int


class SummaryAllergy(Schema):
    substance: str
    type: str
    severity: str
    criticality: str
    verification_status: str


class SummaryLimit(Schema):
    pattern: str
    kind: str


class SummaryInjury(Schema):
    area: str
    side: str
    status: str
    verification_status: str
    limits: list[SummaryLimit]


class SummaryCondition(Schema):
    name: str
    status: str
    verification_status: str


class AllergyBlock(Schema):
    state: str
    items: list[SummaryAllergy]


class InjuryBlock(Schema):
    state: str
    items: list[SummaryInjury]


class ConditionBlock(Schema):
    state: str
    items: list[SummaryCondition]


class ConstraintsOut(Schema):
    allergies: AllergyBlock
    injuries: InjuryBlock
    conditions: ConditionBlock


class SummaryGoal(Schema):
    metric: str
    direction: str
    target: Number
    by: date | None = None
    priority: int


class SummaryProgram(Schema):
    name: str
    phase: str
    sessions_per_week: int | None = None


class SummaryPerson(Schema):
    age_years: int | None = None
    sex_at_birth: str
    height_cm: Number | None = None
    timezone: str


class SummaryEnvironment(Schema):
    gym_access: str
    work_pattern: str


class RegimenOut(Schema):
    active_medications: int
    indication_recorded: bool


class Availability(Schema):
    state: str
    count: int
    last_at: date | None = None


class AvailabilityOut(Schema):
    labs: Availability
    measurements: Availability


class SummaryMemory(Schema):
    pinned: int
    open_follow_ups: int


class SummaryDomain(Schema):
    domain: str
    state: str
    enabled: bool
    updated_at: datetime | None = None


class SummaryOut(Schema):
    person: SummaryPerson
    goals: list[SummaryGoal]
    program: SummaryProgram | None = None
    environment: SummaryEnvironment
    constraints: ConstraintsOut
    regimen: RegimenOut
    availability: AvailabilityOut
    domains: list[SummaryDomain]
    missing: list[str]
    memory: SummaryMemory


class SummaryEnvelope(Schema):
    contract_version: str
    generated_at: str
    registry_version: int
    summary: SummaryOut


class HealthOut(Schema):
    status: str
    version: str
    contract_version: str
    generated_at: str
    registry_version: int
    today: date
    counts: dict[str, int]


class MetricOut(Schema):
    code: str
    display: str
    unit: str
    digits: int
    plausible: tuple[int | float, int | float] | None = None
    hard: tuple[int | float, int | float] | None = None
    use: list[str]
    contexts: list[str]
    paired: str | None = None


class MetricsOut(Schema):
    contract_version: str
    generated_at: str
    registry_version: int
    count: int
    metrics: list[MetricOut]


class VocabularyOut(Schema):
    contract_version: str
    generated_at: str
    registry_version: int
    enums: dict[str, list[str]]
    units: dict[str, dict[str, str]]
    context: dict[str, list[str]]
    anchors: dict[str, list[str]]
    write_fields: dict[str, str]


# Closed write fields no model `choices` can express: a schema Literal or a router check
# enforces them, so the derivation below never sees them. A `[]` marks a list item, as the
# error paths do.
_CODE_ENFORCED_FIELDS = {
    "medications.schedule.type": "SCHEDULE_TYPE",
    "medications.schedule.with_food": "WITH_FOOD",
    "injuries.limits[].kind": "LIMIT_KIND",
    "injuries.limits[].pattern": "MOVEMENT_PATTERNS",
}


def _nested_schema(annotation):
    """The write schema a field nests, through an `Optional` wrapper, or None."""
    for candidate in (annotation, *get_args(annotation)):
        if isinstance(candidate, type) and issubclass(candidate, Strict):
            return candidate
    return None


def _bind_schema(fields, names, model, route, schema, prefix=""):
    for name, field in schema.model_fields.items():
        nested = _nested_schema(field.annotation)
        if nested is not None:
            _bind_schema(fields, names, model, route, nested, f"{prefix}{name}.")
            continue
        try:
            column = model._meta.get_field(name)
        except FieldDoesNotExist:
            continue
        if not column.choices:
            continue
        list_name = names.get(tuple(code for code, _label in column.choices))
        if list_name is not None:
            fields[f"{route}.{prefix}{name}"] = list_name


def write_fields():
    """`<route>.<field>` → the published list a write body checks that field against.

    Derived from the model fields' own `choices` — the check `full_clean` runs — matched back
    to the list name each one came from, and walked through the write schemas for that route,
    so response-only lists (`SOURCE`, `VERIFICATION_STATUS`) stay out, a nested field is
    published at the path the body carries it (`measurements.context.side`), and a field
    re-pointed at another list is published with the list it now takes. Where the create
    nests a field the patch carries flat, both paths appear. The fields a schema Literal or a
    router check enforces, which no `choices` can express, are listed beside the derivation.
    """
    names = {tuple(values): name for name, values in R.published_enums().items()}
    schema_names = {"memory": ("MemoryIn", "MemoryPatch")}
    routes = [*M.COLLECTION_MODELS.items(), ("environment", M.Environment)]
    fields = {}
    for route, model in routes:
        for name in schema_names.get(route, (f"{model.__name__}In", f"{model.__name__}Patch")):
            schema = globals().get(name)
            if schema is not None:
                _bind_schema(fields, names, model, route, schema)
    fields.update(_CODE_ENFORCED_FIELDS)
    return dict(sorted(fields.items()))


def enveloped(schema):
    """An item or write response: the resource fields plus the envelope keys."""
    return create_model(f"{schema.__name__}Item", __base__=(schema, Envelope))


GoalItem = enveloped(GoalOut)
ProgramItem = enveloped(ProgramOut)
EventItem = enveloped(EventOut)
ConditionItem = enveloped(ConditionOut)
InjuryItem = enveloped(InjuryOut)
DoseItem = enveloped(DoseOut)
MeasurementItem = enveloped(MeasurementOut)
SymptomItem = enveloped(SymptomOut)
CheckinItem = enveloped(CheckinOut)
NoteItem = enveloped(NoteOut)
AppointmentItem = enveloped(AppointmentOut)
MemoryItem = enveloped(MemoryOut)
AllergyItem = enveloped(AllergyOut)
MedicationItem = enveloped(MedicationOut)
LabItem = enveloped(LabOut)
VaccinationItem = enveloped(VaccinationOut)
PractitionerItem = enveloped(PractitionerOut)
ProposalItem = enveloped(ProposalOut)


class Strict(Schema):
    model_config = ConfigDict(extra="forbid")


ClockTime = Annotated[str, Field(pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")]
Weekday = Annotated[int, Field(ge=R.WEEKDAYS[0], le=R.WEEKDAYS[1], strict=True)]
WithFood = Literal[*R.WITH_FOOD]

# One annotation per field a schedule shape can add, keyed by the registry's own field name: a
# shape the registry declares with a field missing here is a KeyError at import, not a runtime
# `union_tag_invalid`.
_SHAPE_FIELDS = {
    "every_days": Annotated[StrictInt, Field(ge=R.INTERVAL_DAYS[0], le=R.INTERVAL_DAYS[1])],
    "days_of_week": Annotated[
        list[Weekday],
        Field(min_length=1, description="ISO weekdays: Monday is 1 and Sunday is 7."),
    ],
    "on_days": Annotated[StrictInt, Field(ge=R.CYCLE_ON_DAYS[0], le=R.CYCLE_ON_DAYS[1])],
    "off_days": Annotated[StrictInt, Field(ge=R.CYCLE_OFF_DAYS[0], le=R.CYCLE_OFF_DAYS[1])],
    "max_per_day": Annotated[StrictInt, Field(ge=R.PRN_PER_DAY[0], le=R.PRN_PER_DAY[1])],
}


class ScheduleShape(Strict):
    """The keys every schedule shape shares; a shape adds its own."""

    times: list[ClockTime] | None = Field(
        default=None, description="24-hour HH:MM, deduplicated and sorted on the way in."
    )
    with_food: WithFood | None = None

    @model_serializer(mode="wrap")
    def _stored(self, handler):
        """Only the keys the body named, because the column holds the body's own dict."""
        return {key: value for key, value in handler(self).items() if value is not None}


_SCHEDULE_SHAPES = {
    tag: create_model(
        f"Schedule{tag.title()}",
        __base__=ScheduleShape,
        type=(Literal[tag], ...),
        **{name: _SHAPE_FIELDS[name] for name in fields},
    )
    for tag, fields in R.SCHEDULE_SHAPES.items()
}

Schedule = Annotated[Union[*_SCHEDULE_SHAPES.values()], Field(discriminator="type")]
ScheduleIn = Annotated[
    Schedule | None,
    BeforeValidator(lambda value: None if value is None or value == {} else value),
    Field(
        description=(
            "One of five shapes, chosen by `type`: `daily`, `interval` (every_days 1-365), "
            "`weekly` (ISO weekdays 1-7, Monday first), `cycle` (on_days 1-365, off_days "
            "0-365) or `prn` (max_per_day 1-24). `times` and `with_food` apply to every shape, "
            "and an interval is counted from `started`. An empty object, or no field at all, "
            "means the course carries no schedule."
        )
    ),
]

_SCHEDULE = TypeAdapter(Schedule)


def canonical_schedule(value):
    """The dict the column stores: the registry's own normalisation of a shape already accepted."""
    if value is None:
        return None
    try:
        return _SCHEDULE.validate_python(R.validate_schedule(value.model_dump()))
    except DjangoValidationError as exc:
        raise PydanticCustomError("value_error", exc.messages[0]) from None


def local_day(value):
    """A stored day is the account's own day, so an instant is read in the active zone.

    One field, one name: a day stands as it is, an instant carrying its zone becomes the day it
    fell on there, an instant without one is a `timezone` refusal, and anything that is neither
    is a `type` refusal, each naming the field alone.
    """
    if isinstance(value, datetime):
        return _instant_day(value)
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        if len(value) > 10 and value[10] in "T ":
            try:
                moment = datetime.fromisoformat(value)
            except ValueError:
                raise PydanticCustomError("datetime_parsing", "Not a day or an instant.") from None
            return _instant_day(moment)
        return value
    raise PydanticCustomError("date_type", "Input should be a day or an instant")


def _instant_day(moment):
    if moment.utcoffset() is None:
        raise PydanticCustomError(
            "timezone_aware", "The instant needs a time zone; without one it names two."
        )
    return timezone.localtime(moment).date()


LocalDate = Annotated[date, BeforeValidator(local_day, json_schema_input_type=date | AwareDatetime)]


class StateIn(Strict):
    state: str


class GoalIn(Strict):
    corrects_id: int | None = None
    metric: MetricCode
    direction: str
    target: Decimal
    target_high: Decimal | None = None
    by: date | None = None
    review_at: date | None = None
    priority: int = 1
    status: str = "active"
    baseline_value: Decimal | None = None
    baseline_on: date | None = None
    note: str = ""


class GoalPatch(Strict):
    metric: MetricCode | None = None
    direction: str | None = None
    target: Decimal | None = None
    target_high: Decimal | None = None
    by: date | None = None
    review_at: date | None = None
    priority: int | None = None
    status: str | None = None
    baseline_value: Decimal | None = None
    baseline_on: date | None = None
    note: str | None = None


class ProgramIn(Strict):
    corrects_id: int | None = None
    name: str = Field(max_length=200)
    phase: str = Field(default="", max_length=100)
    started: date | None = None
    ended: date | None = None
    sessions_per_week: int | None = None
    deload_every_weeks: int | None = None
    progression: str = ""
    workout_types: list[str] = Field(default_factory=list)


class ProgramPatch(Strict):
    name: str | None = Field(default=None, max_length=200)
    phase: str | None = Field(default=None, max_length=100)
    started: date | None = None
    ended: date | None = None
    sessions_per_week: int | None = None
    deload_every_weeks: int | None = None
    progression: str | None = None
    workout_types: list[str] | None = None


class EventIn(Strict):
    kind: str
    start: date
    end: date | None = None
    note: str = Field(default="", max_length=200)


class EventPatch(Strict):
    kind: str | None = None
    start: date | None = None
    end: date | None = None
    note: str | None = Field(default=None, max_length=200)


class ConditionIn(Strict):
    corrects_id: int | None = None
    name: str = Field(max_length=200)
    code: str = Field(default="", max_length=32)
    since: date | None = None
    since_precision: str = "day"
    status: str = "active"
    severity: str = ""
    abatement: str = ""
    note: str = ""
    practitioner_id: int | None = None


class ConditionPatch(Strict):
    name: str | None = Field(default=None, max_length=200)
    code: str | None = Field(default=None, max_length=32)
    since: date | None = None
    since_precision: str | None = None
    status: str | None = None
    severity: str | None = None
    abatement: str | None = None
    note: str | None = None
    practitioner_id: int | None = None


class InjuryIn(Strict):
    corrects_id: int | None = None
    area: str
    side: str = "na"
    since: date | None = None
    since_precision: str = "day"
    status: str = "active"
    mechanism: str = ""
    rehab: str = ""
    limits: list[LimitOut] = Field(default_factory=list)


class InjuryPatch(Strict):
    area: str | None = None
    side: str | None = None
    since: date | None = None
    since_precision: str | None = None
    status: str | None = None
    mechanism: str | None = None
    rehab: str | None = None
    limits: list[LimitOut] | None = None


class DoseIn(Strict):
    corrects_id: int | None = None
    medication_id: int
    status: str = "taken"
    at: AwareDatetime
    scheduled_for: AwareDatetime | None = None
    dose: Decimal | None = None
    reason: str = Field(default="", max_length=200)


class DosePatch(Strict):
    status: str | None = None
    at: AwareDatetime | None = None
    dose: Decimal | None = None
    reason: str | None = Field(default=None, max_length=200)


class ContextIn(Strict):
    posture: str | None = None
    side: str | None = None
    fasted: bool | None = None


class ComponentsIn(Strict):
    systolic: int
    diastolic: int


class MeasurementIn(Strict):
    corrects_id: int | None = None
    metric: MetricCode
    value: Decimal | None = None
    unit: str | None = Field(default=None, max_length=16)
    at: AwareDatetime | None = None
    context: ContextIn = Field(default_factory=ContextIn)
    device: str = Field(default="", max_length=100)
    note: str = Field(default="", max_length=200)
    components: ComponentsIn | None = None
    pulse: int | None = None


class MeasurementPatch(Strict):
    metric: MetricCode | None = None
    value: Decimal | None = None
    at: AwareDatetime | None = None
    posture: str | None = None
    side: str | None = None
    fasted: bool | None = None
    device: str | None = Field(default=None, max_length=100)
    note: str | None = Field(default=None, max_length=200)


class SymptomIn(Strict):
    name: str = Field(max_length=200)
    severity: int | None = None
    interference: str = ""
    onset_at: AwareDatetime | None = None
    resolved_at: AwareDatetime | None = None
    body_area: str = ""
    side: str = "na"
    trigger: str = Field(default="", max_length=200)
    note: str = ""


class SymptomPatch(Strict):
    name: str | None = Field(default=None, max_length=200)
    severity: int | None = None
    interference: str | None = None
    onset_at: AwareDatetime | None = None
    resolved_at: AwareDatetime | None = None
    body_area: str | None = None
    side: str | None = None
    trigger: str | None = Field(default=None, max_length=200)
    note: str | None = None


class CheckinIn(Strict):
    at: AwareDatetime | None = None
    energy: int | None = None
    mood: int | None = None
    hunger: int | None = None
    soreness: int | None = None
    sleep_quality: int | None = None
    stress: int | None = None
    note: str = ""


class CheckinPatch(Strict):
    at: AwareDatetime | None = None
    energy: int | None = None
    mood: int | None = None
    hunger: int | None = None
    soreness: int | None = None
    sleep_quality: int | None = None
    stress: int | None = None
    note: str | None = None


class NoteIn(Strict):
    at: AwareDatetime | None = None
    body: str = Field(max_length=5000)
    tags: list[str] = Field(default_factory=list)


class NotePatch(Strict):
    at: AwareDatetime | None = None
    body: str | None = Field(default=None, max_length=5000)
    tags: list[str] | None = None


class AppointmentIn(Strict):
    corrects_id: int | None = None
    at: AwareDatetime | None = None
    on: date | None = None
    practitioner_id: int | None = None
    practitioner_name: str = Field(default="", max_length=200)
    specialty: str = Field(default="", max_length=100)
    place: str = Field(default="", max_length=200)
    reason: str = Field(default="", max_length=200)
    status: str | None = None
    outcome_note: str = ""


class AppointmentPatch(Strict):
    at: AwareDatetime | None = None
    on: date | None = None
    practitioner_id: int | None = None
    practitioner_name: str | None = Field(default=None, max_length=200)
    specialty: str | None = Field(default=None, max_length=100)
    place: str | None = Field(default=None, max_length=200)
    reason: str | None = Field(default=None, max_length=200)
    status: str | None = None
    outcome_note: str | None = None


class MemoryIn(Strict):
    kind: str = Field(
        default="",
        description=(
            "Required unless corrects_id is set: a correction is always kind correction, and a "
            "create that omits this is a 422 naming it."
        ),
    )
    subject: str = Field(max_length=64)
    statement: str = Field(max_length=280)
    observed_at: AwareDatetime
    importance: int = 3
    source_ref: str = Field(default="", max_length=200)
    tags: list[str] = Field(default_factory=list)
    pinned: bool = False
    due_at: AwareDatetime | None = None
    corrects_id: int | None = None


class MemoryPatch(Strict):
    statement: str | None = Field(default=None, max_length=280)
    subject: str | None = Field(default=None, max_length=64)
    tags: list[str] | None = None
    pinned: bool | None = None
    due_at: AwareDatetime | None = None


class AllergyIn(Strict):
    corrects_id: int | None = None
    substance: str = Field(max_length=200)
    type: str = "allergy"
    reaction: str = ""
    severity: str = ""
    criticality: str = ""
    note: str = ""


class AllergyPatch(Strict):
    substance: str | None = Field(default=None, max_length=200)
    type: str | None = None
    reaction: str | None = None
    severity: str | None = None
    criticality: str | None = None
    note: str | None = None


class MedicationIn(Strict):
    corrects_id: int | None = None
    kind: str = "medication"
    substance: str = Field(max_length=200)
    strength: Decimal | None = None
    unit: Unit = ""
    route: str = ""
    schedule: ScheduleIn = None
    started: date | None = None
    stopped: date | None = None
    indication: str = ""
    practitioner_id: int | None = None
    purpose_note: str = Field(default="", max_length=2000)

    @field_validator("schedule")
    @classmethod
    def _canonical_schedule(cls, value):
        """The registry stays the one enforcer, and returns the dict the column stores."""
        return canonical_schedule(value)


class MedicationPatch(Strict):
    kind: str | None = None
    substance: str | None = Field(default=None, max_length=200)
    strength: Decimal | None = None
    unit: Unit | None = None
    route: str | None = None
    schedule: ScheduleIn = None
    started: date | None = None
    stopped: date | None = None
    indication: str | None = None
    practitioner_id: int | None = None
    purpose_note: str | None = Field(default=None, max_length=2000)

    @field_validator("schedule")
    @classmethod
    def _canonical_schedule(cls, value):
        return canonical_schedule(value)


class VaccinationIn(Strict):
    corrects_id: int | None = None
    vaccine: str = Field(max_length=200)
    status: str = "completed"
    dose_number: int | None = None
    lot: str = Field(default="", max_length=100)
    at: LocalDate | None = None
    site: str = Field(default="", max_length=100)
    note: str = Field(default="", max_length=2000)


class VaccinationPatch(Strict):
    vaccine: str | None = Field(default=None, max_length=200)
    status: str | None = None
    dose_number: int | None = None
    lot: str | None = Field(default=None, max_length=100)
    at: LocalDate | None = None
    site: str | None = Field(default=None, max_length=100)
    note: str | None = Field(default=None, max_length=2000)


class LabIn(Strict):
    panel: str = Field(max_length=100)
    analyte: str = Field(max_length=100)
    qualifier: str = Field(default="", max_length=1, pattern="^[<>]?$")
    value: Decimal | None = None
    value_text: str | None = Field(default=None, max_length=100)
    unit: str = Field(default="", max_length=32)
    ref_low: Decimal | None = None
    ref_high: Decimal | None = None
    fasting: bool | None = None
    collected_at: AwareDatetime
    lab_name: str = Field(default="", max_length=200)


class LabPatch(Strict):
    panel: str | None = Field(default=None, max_length=100)
    analyte: str | None = Field(default=None, max_length=100)
    qualifier: str | None = Field(default=None, max_length=1, pattern="^[<>]?$")
    value: Decimal | None = None
    value_text: str | None = Field(default=None, max_length=100)
    unit: str | None = Field(default=None, max_length=32)
    ref_low: Decimal | None = None
    ref_high: Decimal | None = None
    fasting: bool | None = None
    collected_at: AwareDatetime | None = None
    lab_name: str | None = Field(default=None, max_length=200)


class EnvironmentPatch(Strict):
    country: str | None = Field(default=None, max_length=100)
    region: str | None = Field(default=None, max_length=100)
    urban_rural: str | None = None
    gym_access: str | None = None
    equipment: list[str] | None = None
    work_pattern: str | None = None
    work_load: str | None = None
    cooking_facilities: str | None = None
    tobacco: str | None = None
    tobacco_amount: str | None = Field(default=None, max_length=100)
    alcohol: str | None = None
    alcohol_units: str | None = Field(default=None, max_length=100)
    notes: str | None = Field(default=None, max_length=2000)


class ProposalIn(Strict):
    collection: str = Field(
        max_length=32,
        json_schema_extra={"enum": list(COLLECTION_CODES)},
        description=(
            "The collection the row is in. A proposal asks the owner to retract one row in his "
            "own session, instead of deleting it through the collection's DELETE."
        ),
    )
    row_id: int = Field(
        ge=1,
        le=2**63 - 1,
        description="The row's id in that collection, in this account.",
    )
    reason: str = Field(max_length=2000, description="Why the row should go, in the agent's words.")
