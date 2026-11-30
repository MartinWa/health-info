"""Memory: claims with corrections, pins, locks and the follow-ups they leave open."""

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import ProtectedError
from django.http import HttpResponse
from ninja import Router

from records import models as M

from ..contract import Problem, invalid
from ..params import (
    END_QUERY,
    LIMIT_QUERY,
    NO_VALUE,
    OFFSET_QUERY,
    START_QUERY,
    IntParam,
    NoQuery,
    OptDateParam,
    sort_query,
)
from ..queries import audit, collection, commit, created, fetch, new_record, render, user_of
from ..schemas import MemoryIn, MemoryItem, MemoryOut, MemoryPatch, Page

SORT_KEYS = (
    "created_at",
    "due_at",
    "id",
    "importance",
    "kind",
    "observed_at",
    "recorded_at",
    "status",
)
SORT_QUERY = sort_query(SORT_KEYS, "id")

router = Router()


@router.get("/memory", response=Page[MemoryOut], summary="List memory entries")
def list_memory(
    request,
    start: OptDateParam = START_QUERY,
    end: OptDateParam = END_QUERY,
    sort: str | None = SORT_QUERY,
    limit: IntParam = LIMIT_QUERY,
    offset: IntParam = OFFSET_QUERY,
):
    return collection(
        request,
        M.MemoryEntry,
        MemoryOut,
        limit=limit,
        offset=offset,
        sort=sort,
        keys=SORT_KEYS,
        start=start,
        end=end,
        date_field="observed_at",
    )


@router.post("/memory", response={201: MemoryItem}, summary="Record a claim or a correction")
def create_memory(request, payload: MemoryIn, query: NoQuery = NO_VALUE):
    data = payload.model_dump()
    corrects_id = data.pop("corrects_id")
    if corrects_id is None:
        obj = new_record(M.MemoryEntry, request, data)
    else:
        old = fetch(M.MemoryEntry, request, corrects_id, path="corrects_id")
        if old.locked:
            raise Problem(422, "locked", "This entry is locked.", ["corrects_id"])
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


@router.get("/memory/{id}", response=MemoryItem, summary="Memory entry detail")
def get_memory(request, id: int, query: NoQuery = NO_VALUE):
    return render(MemoryOut, fetch(M.MemoryEntry, request, id))


@router.patch("/memory/{id}", response=MemoryItem, summary="Edit a memory entry")
def update_memory(request, id: int, payload: MemoryPatch, query: NoQuery = NO_VALUE):
    obj = fetch(M.MemoryEntry, request, id)
    if obj.locked:
        raise Problem(422, "locked", "This entry is locked.", ["id"])
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(obj, field, value)
    commit(obj)
    audit(request, "update", "records.MemoryEntry", obj.pk)
    return render(MemoryOut, obj)


@router.delete("/memory/{id}", response={204: None}, summary="Delete a memory entry")
def delete_memory(request, id: int, query: NoQuery = NO_VALUE):
    obj = fetch(M.MemoryEntry, request, id)
    if obj.locked:
        raise Problem(422, "locked", "This entry is locked.", ["id"])
    try:
        obj.delete()
    except ProtectedError:
        raise Problem(409, "has_corrections", "A newer entry corrects this one.", ["id"]) from None
    audit(request, "delete", "records.MemoryEntry", id)
    return HttpResponse(status=204)
