"""Events: a dated window in the timeline, which the start/end query filters by day."""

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


@router.post("/events", response={200: EventItem, 201: EventItem}, summary="Create an event")
def create_event(
    request,
    payload: EventIn,
    idempotency_key: str = IDEMPOTENCY_QUERY,
    query: NoQuery = NO_VALUE,
):
    obj = create_and_audit(M.Event, request, payload.model_dump(), key=idempotency_key)
    return created(request, render(EventOut, obj), getattr(obj, "replayed", False))


@router.get("/events/{id}", response=EventItem, summary="Event detail")
def get_event(request, id: int, query: NoQuery = NO_VALUE):
    return render(EventOut, fetch(M.Event, request, id))


@router.patch("/events/{id}", response=EventItem, summary="Edit an event")
def update_event(request, id: int, payload: EventPatch, query: NoQuery = NO_VALUE):
    obj = fetch(M.Event, request, id)
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(obj, field, value)
    commit_and_audit(request, obj, "update", "records.Event")
    return render(EventOut, obj)


@router.delete("/events/{id}", response={204: None}, summary="Delete an event")
def delete_event(request, id: int, query: NoQuery = NO_VALUE):
    return remove(fetch(M.Event, request, id), request, "records.Event")
