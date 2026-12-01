"""Check-ins: the daily self-report, one row per moment."""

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
from ..schemas import CheckinIn, CheckinItem, CheckinOut, CheckinPatch, Page

SORT_KEYS = ("at", "created_at", "id")
SORT_QUERY = sort_query(SORT_KEYS, "id")

router = Router()


@router.get("/checkins", response=Page[CheckinOut], summary="List check-ins")
def list_checkins(
    request,
    start: OptDateParam = START_QUERY,
    end: OptDateParam = END_QUERY,
    sort: str | None = SORT_QUERY,
    limit: IntParam = LIMIT_QUERY,
    offset: IntParam = OFFSET_QUERY,
):
    return collection(
        request,
        M.Checkin,
        CheckinOut,
        limit=limit,
        offset=offset,
        sort=sort,
        keys=SORT_KEYS,
        start=start,
        end=end,
        date_field="at",
    )


@router.post("/checkins", response={201: CheckinItem}, summary="Create a check-in")
def create_checkin(request, payload: CheckinIn, query: NoQuery = NO_VALUE):
    data = payload.model_dump()
    data["at"] = data["at"] or timezone.now()
    obj = new_record(M.Checkin, request, data)
    audit(request, "create", "records.Checkin", obj.pk)
    return created(request, render(CheckinOut, obj))


@router.get("/checkins/{id}", response=CheckinItem, summary="Check-in detail")
def get_checkin(request, id: int, query: NoQuery = NO_VALUE):
    return render(CheckinOut, fetch(M.Checkin, request, id))


@router.patch("/checkins/{id}", response=CheckinItem, summary="Edit a check-in")
def update_checkin(request, id: int, payload: CheckinPatch, query: NoQuery = NO_VALUE):
    obj = fetch(M.Checkin, request, id)
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(obj, field, value)
    commit(obj)
    audit(request, "update", "records.Checkin", obj.pk)
    return render(CheckinOut, obj)


@router.delete("/checkins/{id}", response={204: None}, summary="Delete a check-in")
def delete_checkin(request, id: int, query: NoQuery = NO_VALUE):
    fetch(M.Checkin, request, id).delete()
    audit(request, "delete", "records.Checkin", id)
    return HttpResponse(status=204)
