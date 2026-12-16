"""A validate route per writable collection: a create's own checks, and no write.

Every route here calls the collection's own create handler through `dry_run`, so the schema, the
registry, the unit and context rules, the warnings, the panel expansion, the idempotency lookup
and the audit row are the handler's, and a refusal is byte-identical to the create's because it
is the same code raising it.

`/validate` is one segment, so a collection's `/{id}` route matches it too and answers `405` for
a `POST`; this router is added to the API before the collections for that reason.
"""

from ninja import Router

from ..params import IDEMPOTENCY_QUERY, NO_VALUE, NoQuery
from ..queries import dry_run
from ..schemas import (
    AllergyIn,
    AllergyItem,
    AppointmentIn,
    AppointmentItem,
    CheckinIn,
    CheckinItem,
    ConditionIn,
    ConditionItem,
    DoseIn,
    DoseItem,
    EventIn,
    EventItem,
    GoalIn,
    GoalItem,
    InjuryIn,
    InjuryItem,
    LabIn,
    LabItem,
    MeasurementIn,
    MeasurementItem,
    MedicationIn,
    MedicationItem,
    MemoryIn,
    MemoryItem,
    NoteIn,
    NoteItem,
    ProgramIn,
    ProgramItem,
    ProposalIn,
    ProposalItem,
    SymptomIn,
    SymptomItem,
    VaccinationIn,
    VaccinationItem,
)
from .appointments import create_appointment
from .checkins import create_checkin
from .conditions import create_condition
from .doses import create_dose
from .events import create_event
from .goals import create_goal
from .injuries import create_injury
from .measurements import create_measurement
from .memory import create_memory
from .notes import create_note
from .program import create_program
from .proposals import create_proposal
from .reference import create_allergy, create_lab, create_medication, create_vaccination
from .symptoms import create_symptom

router = Router()


@router.post(
    "/allergies/validate",
    response={200: AllergyItem},
    summary="Check an allergy without writing it",
)
def validate_allergy(
    request,
    payload: AllergyIn,
    idempotency_key: str = IDEMPOTENCY_QUERY,
    query: NoQuery = NO_VALUE,
):
    return dry_run(create_allergy, request, payload, idempotency_key=idempotency_key, query=query)


@router.post(
    "/appointments/validate",
    response={200: AppointmentItem},
    summary="Check an appointment without writing it",
)
def validate_appointment(
    request,
    payload: AppointmentIn,
    idempotency_key: str = IDEMPOTENCY_QUERY,
    query: NoQuery = NO_VALUE,
):
    return dry_run(
        create_appointment, request, payload, idempotency_key=idempotency_key, query=query
    )


@router.post(
    "/checkins/validate",
    response={200: CheckinItem},
    summary="Check a check-in without writing it",
)
def validate_checkin(
    request,
    payload: CheckinIn,
    idempotency_key: str = IDEMPOTENCY_QUERY,
    query: NoQuery = NO_VALUE,
):
    return dry_run(create_checkin, request, payload, idempotency_key=idempotency_key, query=query)


@router.post(
    "/conditions/validate",
    response={200: ConditionItem},
    summary="Check a condition without writing it",
)
def validate_condition(
    request,
    payload: ConditionIn,
    idempotency_key: str = IDEMPOTENCY_QUERY,
    query: NoQuery = NO_VALUE,
):
    return dry_run(create_condition, request, payload, idempotency_key=idempotency_key, query=query)


@router.post("/doses/validate", response={200: DoseItem}, summary="Check a dose without writing it")
def validate_dose(
    request,
    payload: DoseIn,
    idempotency_key: str = IDEMPOTENCY_QUERY,
    query: NoQuery = NO_VALUE,
):
    return dry_run(create_dose, request, payload, idempotency_key=idempotency_key, query=query)


@router.post(
    "/events/validate", response={200: EventItem}, summary="Check an event without writing it"
)
def validate_event(
    request,
    payload: EventIn,
    idempotency_key: str = IDEMPOTENCY_QUERY,
    query: NoQuery = NO_VALUE,
):
    return dry_run(create_event, request, payload, idempotency_key=idempotency_key, query=query)


@router.post("/goals/validate", response={200: GoalItem}, summary="Check a goal without writing it")
def validate_goal(
    request,
    payload: GoalIn,
    idempotency_key: str = IDEMPOTENCY_QUERY,
    query: NoQuery = NO_VALUE,
):
    return dry_run(create_goal, request, payload, idempotency_key=idempotency_key, query=query)


@router.post(
    "/injuries/validate",
    response={200: InjuryItem},
    summary="Check an injury without writing it",
)
def validate_injury(
    request,
    payload: InjuryIn,
    idempotency_key: str = IDEMPOTENCY_QUERY,
    query: NoQuery = NO_VALUE,
):
    return dry_run(create_injury, request, payload, idempotency_key=idempotency_key, query=query)


@router.post(
    "/labs/validate", response={200: LabItem}, summary="Check a lab result without writing it"
)
def validate_lab(
    request,
    payload: LabIn,
    idempotency_key: str = IDEMPOTENCY_QUERY,
    query: NoQuery = NO_VALUE,
):
    return dry_run(create_lab, request, payload, idempotency_key=idempotency_key, query=query)


@router.post(
    "/measurements/validate",
    response={200: MeasurementItem},
    summary="Check a measurement without writing it",
)
def validate_measurement(
    request,
    payload: MeasurementIn,
    idempotency_key: str = IDEMPOTENCY_QUERY,
    query: NoQuery = NO_VALUE,
):
    return dry_run(
        create_measurement, request, payload, idempotency_key=idempotency_key, query=query
    )


@router.post(
    "/medications/validate",
    response={200: MedicationItem},
    summary="Check a course without writing it",
)
def validate_medication(
    request,
    payload: MedicationIn,
    idempotency_key: str = IDEMPOTENCY_QUERY,
    query: NoQuery = NO_VALUE,
):
    return dry_run(
        create_medication, request, payload, idempotency_key=idempotency_key, query=query
    )


@router.post(
    "/memory/validate",
    response={200: MemoryItem},
    summary="Check a memory entry without writing it",
)
def validate_memory(
    request,
    payload: MemoryIn,
    idempotency_key: str = IDEMPOTENCY_QUERY,
    query: NoQuery = NO_VALUE,
):
    return dry_run(create_memory, request, payload, idempotency_key=idempotency_key, query=query)


@router.post("/notes/validate", response={200: NoteItem}, summary="Check a note without writing it")
def validate_note(
    request,
    payload: NoteIn,
    idempotency_key: str = IDEMPOTENCY_QUERY,
    query: NoQuery = NO_VALUE,
):
    return dry_run(create_note, request, payload, idempotency_key=idempotency_key, query=query)


@router.post(
    "/programs/validate",
    response={200: ProgramItem},
    summary="Check a program without writing it",
)
def validate_program(
    request,
    payload: ProgramIn,
    idempotency_key: str = IDEMPOTENCY_QUERY,
    query: NoQuery = NO_VALUE,
):
    return dry_run(create_program, request, payload, idempotency_key=idempotency_key, query=query)


@router.post(
    "/proposals/validate",
    response={200: ProposalItem},
    summary="Check a proposal without writing it",
)
def validate_proposal(
    request,
    payload: ProposalIn,
    idempotency_key: str = IDEMPOTENCY_QUERY,
    query: NoQuery = NO_VALUE,
):
    return dry_run(create_proposal, request, payload, idempotency_key=idempotency_key, query=query)


@router.post(
    "/symptoms/validate",
    response={200: SymptomItem},
    summary="Check a symptom without writing it",
)
def validate_symptom(
    request,
    payload: SymptomIn,
    idempotency_key: str = IDEMPOTENCY_QUERY,
    query: NoQuery = NO_VALUE,
):
    return dry_run(create_symptom, request, payload, idempotency_key=idempotency_key, query=query)


@router.post(
    "/vaccinations/validate",
    response={200: VaccinationItem},
    summary="Check a vaccination without writing it",
)
def validate_vaccination(
    request,
    payload: VaccinationIn,
    idempotency_key: str = IDEMPOTENCY_QUERY,
    query: NoQuery = NO_VALUE,
):
    return dry_run(
        create_vaccination, request, payload, idempotency_key=idempotency_key, query=query
    )
