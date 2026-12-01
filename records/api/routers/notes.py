"""Notes: free text and tags, dated when they were written."""

from django.http import HttpResponse
from django.utils import timezone
from ninja import Router

from records import models as M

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
from ..queries import audit, collection, commit, created, fetch, new_record, render
from ..schemas import NoteIn, NoteItem, NoteOut, NotePatch, Page

SORT_KEYS = ("at", "created_at", "id")
SORT_QUERY = sort_query(SORT_KEYS, "id")

router = Router()


@router.get("/notes", response=Page[NoteOut], summary="List notes")
def list_notes(
    request,
    start: OptDateParam = START_QUERY,
    end: OptDateParam = END_QUERY,
    sort: str | None = SORT_QUERY,
    limit: IntParam = LIMIT_QUERY,
    offset: IntParam = OFFSET_QUERY,
):
    return collection(
        request,
        M.Note,
        NoteOut,
        limit=limit,
        offset=offset,
        sort=sort,
        keys=SORT_KEYS,
        start=start,
        end=end,
        date_field="at",
    )


@router.post("/notes", response={201: NoteItem}, summary="Create a note")
def create_note(request, payload: NoteIn, query: NoQuery = NO_VALUE):
    data = payload.model_dump()
    data["at"] = data["at"] or timezone.now()
    obj = new_record(M.Note, request, data)
    audit(request, "create", "records.Note", obj.pk)
    return created(request, render(NoteOut, obj))


@router.get("/notes/{id}", response=NoteItem, summary="Note detail")
def get_note(request, id: int, query: NoQuery = NO_VALUE):
    return render(NoteOut, fetch(M.Note, request, id))


@router.patch("/notes/{id}", response=NoteItem, summary="Edit a note")
def update_note(request, id: int, payload: NotePatch, query: NoQuery = NO_VALUE):
    obj = fetch(M.Note, request, id)
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(obj, field, value)
    commit(obj)
    audit(request, "update", "records.Note", obj.pk)
    return render(NoteOut, obj)


@router.delete("/notes/{id}", response={204: None}, summary="Delete a note")
def delete_note(request, id: int, query: NoQuery = NO_VALUE):
    fetch(M.Note, request, id).delete()
    audit(request, "delete", "records.Note", id)
    return HttpResponse(status=204)
