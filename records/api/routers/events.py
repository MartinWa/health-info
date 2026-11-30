"""Events: a dated window in the timeline, which the start/end query filters by day."""

from django.http import HttpResponse
from ninja import Router

from records import models as M

from ..queries import audit, commit, created, fetch, handle_list, new_record, render
from ..schemas import EventIn, EventItem, EventOut, EventPatch, Page

router = Router()


@router.get("/events", response=Page[EventOut])
def list_events(request, limit: int = 50, offset: int = 0):
    return handle_list(request, M.Event, EventOut, limit, offset, "start", "date")


@router.post("/events", response={201: EventItem})
def create_event(request, payload: EventIn):
    obj = new_record(M.Event, request, payload.model_dump())
    audit(request, "create", "records.Event", obj.pk)
    return created(request, render(EventOut, obj))


@router.get("/events/{id}", response=EventItem)
def get_event(request, id: int):
    return render(EventOut, fetch(M.Event, request, id))


@router.patch("/events/{id}", response=EventItem)
def update_event(request, id: int, payload: EventPatch):
    obj = fetch(M.Event, request, id)
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(obj, field, value)
    commit(obj)
    audit(request, "update", "records.Event", obj.pk)
    return render(EventOut, obj)


@router.delete("/events/{id}", response={204: None})
def delete_event(request, id: int):
    fetch(M.Event, request, id).delete()
    audit(request, "delete", "records.Event", id)
    return HttpResponse(status=204)
