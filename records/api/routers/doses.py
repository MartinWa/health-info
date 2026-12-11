"""Doses, the expected slots they answer, and the adherence those two imply."""

from django.db import transaction
from ninja import Router

from records import models as M
from records import registries as R
from records import schedule as S

from ..contract import envelope, invalid_field
from ..params import (
    END_QUERY,
    IDEMPOTENCY_QUERY,
    LIMIT_QUERY,
    NO_VALUE,
    OFFSET_QUERY,
    START_QUERY,
    IntParam,
    NoQuery,
    OptDateParam,
    OptIntParam,
    build_page,
    parse_sort,
    sort_query,
    validate_pagination,
    validate_window,
)
from ..queries import (
    collection,
    commit_and_audit,
    create_and_audit,
    created,
    fetch,
    remove,
    render,
    user_of,
)
from ..schemas import AdherenceOut, DoseIn, DoseItem, DoseOut, DosePatch, ExpectedDoseOut, Page

SORT_KEYS = ("at", "created_at", "id", "scheduled_for", "status", "updated_at")
SORT_QUERY = sort_query(SORT_KEYS, "id")
SLOT_KEYS = ("date", "medication_id", "scheduled_for")
SLOT_SORT_QUERY = sort_query(SLOT_KEYS, "scheduled_for")

router = Router()


@router.get("/doses", response=Page[DoseOut], summary="List doses")
def list_doses(
    request,
    start: OptDateParam = START_QUERY,
    end: OptDateParam = END_QUERY,
    sort: str | None = SORT_QUERY,
    limit: IntParam = LIMIT_QUERY,
    offset: IntParam = OFFSET_QUERY,
):
    return collection(
        request,
        M.Dose,
        DoseOut,
        limit=limit,
        offset=offset,
        sort=sort,
        keys=SORT_KEYS,
        start=start,
        end=end,
        date_field="at",
    )


@router.post("/doses", response={200: DoseItem, 201: DoseItem}, summary="Log a dose")
@transaction.atomic
def create_dose(
    request,
    payload: DoseIn,
    idempotency_key: str = IDEMPOTENCY_QUERY,
    query: NoQuery = NO_VALUE,
):
    data = payload.model_dump()
    medication = fetch(M.Medication, request, data.pop("medication_id"), path="medication_id")
    if medication.valid_until is not None:
        raise invalid_field("medication_id", "This course has already been corrected.")
    if medication.verification_status not in R.TAKEN_AS_TRUE:
        raise invalid_field("medication_id", "This course was refuted; it does not take doses.")
    scheduled_for = data.get("scheduled_for")
    schedule = medication.schedule or {}
    if scheduled_for is None and schedule and schedule.get("type") != "prn":
        raise invalid_field("scheduled_for", "A scheduled course requires the slot it answers.")
    if scheduled_for is not None and data.get("corrects_id") is None:
        existing = M.Dose._default_manager.filter(
            user=user_of(request),
            medication=medication,
            scheduled_for=scheduled_for,
            valid_until__isnull=True,
        ).first()
        if existing is not None:
            # A retried tap is a no-op, not a second dose.
            return render(DoseOut, existing)
    obj = create_and_audit(M.Dose, request, data, medication=medication, key=idempotency_key)
    return created(request, render(DoseOut, obj), getattr(obj, "replayed", False))


@router.get("/doses/{id}", response=DoseItem, summary="Dose detail")
def get_dose(request, id: int, query: NoQuery = NO_VALUE):
    return render(DoseOut, fetch(M.Dose, request, id))


@router.patch("/doses/{id}", response=DoseItem, summary="Edit a dose")
def update_dose(request, id: int, payload: DosePatch, query: NoQuery = NO_VALUE):
    obj = fetch(M.Dose, request, id)
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(obj, field, value)
    commit_and_audit(request, obj, "update", "records.Dose")
    return render(DoseOut, obj)


@router.delete("/doses/{id}", response={204: None}, summary="Delete a dose")
def delete_dose(request, id: int, query: NoQuery = NO_VALUE):
    return remove(fetch(M.Dose, request, id), request, "records.Dose")


@router.get("/expected-doses", response=Page[ExpectedDoseOut], summary="Expected dose slots")
def expected_doses(
    request,
    start: OptDateParam = START_QUERY,
    end: OptDateParam = END_QUERY,
    sort: str | None = SLOT_SORT_QUERY,
    limit: IntParam = LIMIT_QUERY,
    offset: IntParam = OFFSET_QUERY,
):
    validate_pagination(limit, offset)
    first, last = validate_window(start, end)
    key, descending = parse_sort(sort, SLOT_KEYS, "scheduled_for")
    slots = sorted(
        S.expected_doses_for_user(user_of(request), first, last),
        key=lambda slot: slot[key],
        reverse=descending,
    )
    items = [
        ExpectedDoseOut.model_validate(slot).model_dump() for slot in slots[offset : offset + limit]
    ]
    return {**envelope(), **build_page(request, items, len(slots), limit, offset)}


@router.get("/adherence", response=AdherenceOut, summary="Dose adherence over a window")
def adherence(
    request,
    start: OptDateParam = START_QUERY,
    end: OptDateParam = END_QUERY,
    medication_id: OptIntParam = NO_VALUE,
):
    first, last = validate_window(start, end)
    medication = None
    if medication_id is not None:
        medication = fetch(M.Medication, request, medication_id, path="medication_id")
    return {**envelope(), **S.adherence(user_of(request), first, last, medication)}
