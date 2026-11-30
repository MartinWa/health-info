"""Doses, the expected slots they answer, and the adherence those two imply."""

from django.http import HttpResponse
from ninja import Router

from records import models as M
from records import schedule as S

from ..contract import envelope
from ..params import parse_window
from ..queries import audit, commit, created, fetch, handle_list, new_record, render, user_of
from ..schemas import AdherenceOut, DoseIn, DoseItem, DoseOut, DosePatch, ExpectedDoseOut, Page

router = Router()


@router.get("/doses", response=Page[DoseOut])
def list_doses(request, limit: int = 50, offset: int = 0):
    return handle_list(request, M.Dose, DoseOut, limit, offset, "at")


@router.post("/doses", response={200: DoseItem, 201: DoseItem})
def create_dose(request, payload: DoseIn):
    data = payload.model_dump()
    medication = fetch(M.Medication, request, data.pop("medication_id"), path="medication_id")
    scheduled_for = data.get("scheduled_for")
    if scheduled_for is not None:
        existing = M.Dose._default_manager.filter(
            user=user_of(request), medication=medication, scheduled_for=scheduled_for
        ).first()
        if existing is not None:
            # A retried tap is a no-op, not a second dose.
            return render(DoseOut, existing)
    obj = new_record(M.Dose, request, data, medication=medication)
    audit(request, "create", "records.Dose", obj.pk)
    return created(request, render(DoseOut, obj))


@router.get("/doses/{id}", response=DoseItem)
def get_dose(request, id: int):
    return render(DoseOut, fetch(M.Dose, request, id))


@router.patch("/doses/{id}", response=DoseItem)
def update_dose(request, id: int, payload: DosePatch):
    obj = fetch(M.Dose, request, id)
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(obj, field, value)
    commit(obj)
    audit(request, "update", "records.Dose", obj.pk)
    return render(DoseOut, obj)


@router.delete("/doses/{id}", response={204: None})
def delete_dose(request, id: int):
    fetch(M.Dose, request, id).delete()
    audit(request, "delete", "records.Dose", id)
    return HttpResponse(status=204)


@router.get("/expected-doses", response=Page[ExpectedDoseOut])
def expected_doses(request, limit: int = 50, offset: int = 0):
    start, end = parse_window(request)
    slots = S.expected_doses_for_user(user_of(request), start, end)
    limit = max(1, min(limit, 1000))
    offset = max(0, offset)
    items = [
        ExpectedDoseOut.model_validate(slot).model_dump() for slot in slots[offset : offset + limit]
    ]
    return {
        **envelope(),
        "items": items,
        "count": len(slots),
        "limit": limit,
        "offset": offset,
        "has_more": offset + len(items) < len(slots),
    }


@router.get("/adherence", response=AdherenceOut)
def adherence(request, medication_id: int | None = None):
    start, end = parse_window(request)
    medication = None
    if medication_id is not None:
        medication = fetch(M.Medication, request, medication_id, path="medication_id")
    return {**envelope(), **S.adherence(user_of(request), start, end, medication)}
