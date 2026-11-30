"""Check-ins: the daily self-report, one row per moment."""

from django.http import HttpResponse
from django.utils import timezone
from ninja import Router

from records import models as M

from ..queries import audit, commit, created, fetch, handle_list, new_record, render
from ..schemas import CheckinIn, CheckinItem, CheckinOut, CheckinPatch, Page

router = Router()


@router.get("/checkins", response=Page[CheckinOut])
def list_checkins(request, limit: int = 50, offset: int = 0):
    return handle_list(request, M.Checkin, CheckinOut, limit, offset, "at")


@router.post("/checkins", response={201: CheckinItem})
def create_checkin(request, payload: CheckinIn):
    data = payload.model_dump()
    data["at"] = data["at"] or timezone.now()
    obj = new_record(M.Checkin, request, data)
    audit(request, "create", "records.Checkin", obj.pk)
    return created(request, render(CheckinOut, obj))


@router.get("/checkins/{id}", response=CheckinItem)
def get_checkin(request, id: int):
    return render(CheckinOut, fetch(M.Checkin, request, id))


@router.patch("/checkins/{id}", response=CheckinItem)
def update_checkin(request, id: int, payload: CheckinPatch):
    obj = fetch(M.Checkin, request, id)
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(obj, field, value)
    commit(obj)
    audit(request, "update", "records.Checkin", obj.pk)
    return render(CheckinOut, obj)


@router.delete("/checkins/{id}", response={204: None})
def delete_checkin(request, id: int):
    fetch(M.Checkin, request, id).delete()
    audit(request, "delete", "records.Checkin", id)
    return HttpResponse(status=204)
