"""Events: a dated window in the timeline, which the start/end query filters by day."""

from django.http import HttpResponse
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
from ..schemas import EventIn, EventItem, EventOut, EventPatch, Page

SORT_KEYS = ("created_at", "end", "id", "kind", "start", "updated_at")
SORT_QUERY = sort_query(SORT_KEYS, "id")

router = Router()


@router.get("/events", response=Page[EventOut], summary="List events")
def list_events(
    request,
    start: OptDateParam = START_QUERY,
    end: OptDateParam = END_QUERY,
    sort: str | None = SORT_QUERY,
    limit: IntParam = LIMIT_QUERY,
    offset: IntParam = OFFSET_QUERY,
):
    return collection(
        request,
        M.Event,
        EventOut,
        limit=limit,
        offset=offset,
        sort=sort,
        keys=SORT_KEYS,
        start=start,
        end=end,
        date_field="start",
        date_kind="date",
    )


@router.post("/events", response={201: EventItem}, summary="Create an event")
def create_event(request, payload: EventIn, query: NoQuery = NO_VALUE):
    obj = new_record(M.Event, request, payload.model_dump())
    audit(request, "create", "records.Event", obj.pk)
    return created(request, render(EventOut, obj))


@router.get("/events/{id}", response=EventItem, summary="Event detail")
def get_event(request, id: int, query: NoQuery = NO_VALUE):
    return render(EventOut, fetch(M.Event, request, id))


@router.patch("/events/{id}", response=EventItem, summary="Edit an event")
def update_event(request, id: int, payload: EventPatch, query: NoQuery = NO_VALUE):
    obj = fetch(M.Event, request, id)
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(obj, field, value)
    commit(obj)
    audit(request, "update", "records.Event", obj.pk)
    return render(EventOut, obj)


@router.delete("/events/{id}", response={204: None}, summary="Delete an event")
def delete_event(request, id: int, query: NoQuery = NO_VALUE):
    fetch(M.Event, request, id).delete()
    audit(request, "delete", "records.Event", id)
    return HttpResponse(status=204)
