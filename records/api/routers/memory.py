"""Memory: claims with corrections, pins, locks and the follow-ups they leave open."""

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import ProtectedError
from django.http import HttpResponse
from ninja import Router

from records import models as M

from ..contract import Problem, invalid
from ..queries import audit, commit, created, fetch, handle_list, new_record, render, user_of
from ..schemas import MemoryIn, MemoryItem, MemoryOut, MemoryPatch, Page

router = Router()


@router.get("/memory", response=Page[MemoryOut])
def list_memory(request, limit: int = 50, offset: int = 0):
    return handle_list(request, M.MemoryEntry, MemoryOut, limit, offset, "observed_at")


@router.post("/memory", response={201: MemoryItem})
def create_memory(request, payload: MemoryIn):
    data = payload.model_dump()
    corrects_id = data.pop("corrects_id")
    if corrects_id is None:
        obj = new_record(M.MemoryEntry, request, data)
    else:
        old = fetch(M.MemoryEntry, request, corrects_id, path="corrects_id")
        if old.locked:
            raise Problem(
                422,
                "locked",
                "This entry is locked.",
                [{"path": "corrects_id", "message": "Locked."}],
            )
        entry = M.MemoryEntry(
            user=user_of(request),
            source=M.Source.CLIENT,
            reported_by=request.auth.name,
            corrects=old,
            kind="correction",
        )
        for field, value in data.items():
            setattr(entry, field, value)
        try:
            entry.full_clean()
        except DjangoValidationError as exc:
            raise invalid(exc) from exc
        try:
            obj = M.supersede(old, entry)
        except DjangoValidationError as exc:
            raise invalid(exc) from exc
    audit(request, "create", "records.MemoryEntry", obj.pk)
    return created(request, render(MemoryOut, obj))


@router.get("/memory/{id}", response=MemoryItem)
def get_memory(request, id: int):
    return render(MemoryOut, fetch(M.MemoryEntry, request, id))


@router.patch("/memory/{id}", response=MemoryItem)
def update_memory(request, id: int, payload: MemoryPatch):
    obj = fetch(M.MemoryEntry, request, id)
    if obj.locked:
        raise Problem(
            422, "locked", "This entry is locked.", [{"path": "id", "message": "Locked."}]
        )
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(obj, field, value)
    commit(obj)
    audit(request, "update", "records.MemoryEntry", obj.pk)
    return render(MemoryOut, obj)


@router.delete("/memory/{id}", response={204: None})
def delete_memory(request, id: int):
    obj = fetch(M.MemoryEntry, request, id)
    if obj.locked:
        raise Problem(
            422, "locked", "This entry is locked.", [{"path": "id", "message": "Locked."}]
        )
    try:
        obj.delete()
    except ProtectedError:
        raise Problem(
            409,
            "has_corrections",
            "A newer entry corrects this one.",
            [{"path": "id", "message": "Delete the correction first."}],
        ) from None
    audit(request, "delete", "records.MemoryEntry", id)
    return HttpResponse(status=204)
