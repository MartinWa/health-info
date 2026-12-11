"""Notes: free text and tags, dated when they were written."""

from django.utils import timezone
from ninja import Router

from records import models as M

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
    sort_query,
)
from ..queries import (
    collection,
    commit_and_audit,
    create_and_audit,
    created,
    fetch,
    remove,
    render,
)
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


@router.post("/notes", response={200: NoteItem, 201: NoteItem}, summary="Create a note")
def create_note(
    request,
    payload: NoteIn,
    idempotency_key: str = IDEMPOTENCY_QUERY,
    query: NoQuery = NO_VALUE,
):
    data = payload.model_dump()
    data["at"] = data["at"] or timezone.now()
    obj = create_and_audit(M.Note, request, data, key=idempotency_key)
    return created(request, render(NoteOut, obj), getattr(obj, "replayed", False))


@router.get("/notes/{id}", response=NoteItem, summary="Note detail")
def get_note(request, id: int, query: NoQuery = NO_VALUE):
    return render(NoteOut, fetch(M.Note, request, id))


@router.patch("/notes/{id}", response=NoteItem, summary="Edit a note")
def update_note(request, id: int, payload: NotePatch, query: NoQuery = NO_VALUE):
    obj = fetch(M.Note, request, id)
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(obj, field, value)
    commit_and_audit(request, obj, "update", "records.Note")
    return render(NoteOut, obj)


@router.delete("/notes/{id}", response={204: None}, summary="Delete a note")
def delete_note(request, id: int, query: NoQuery = NO_VALUE):
    return remove(fetch(M.Note, request, id), request, "records.Note")
