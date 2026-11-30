"""Notes: free text and tags, dated when they were written."""

from django.http import HttpResponse
from django.utils import timezone
from ninja import Router

from records import models as M

from ..queries import audit, commit, created, fetch, handle_list, new_record, render
from ..schemas import NoteIn, NoteItem, NoteOut, NotePatch, Page

router = Router()


@router.get("/notes", response=Page[NoteOut])
def list_notes(request, limit: int = 50, offset: int = 0):
    return handle_list(request, M.Note, NoteOut, limit, offset, "at")


@router.post("/notes", response={201: NoteItem})
def create_note(request, payload: NoteIn):
    data = payload.model_dump()
    data["at"] = data["at"] or timezone.now()
    obj = new_record(M.Note, request, data)
    audit(request, "create", "records.Note", obj.pk)
    return created(request, render(NoteOut, obj))


@router.get("/notes/{id}", response=NoteItem)
def get_note(request, id: int):
    return render(NoteOut, fetch(M.Note, request, id))


@router.patch("/notes/{id}", response=NoteItem)
def update_note(request, id: int, payload: NotePatch):
    obj = fetch(M.Note, request, id)
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(obj, field, value)
    commit(obj)
    audit(request, "update", "records.Note", obj.pk)
    return render(NoteOut, obj)


@router.delete("/notes/{id}", response={204: None})
def delete_note(request, id: int):
    fetch(M.Note, request, id).delete()
    audit(request, "delete", "records.Note", id)
    return HttpResponse(status=204)
