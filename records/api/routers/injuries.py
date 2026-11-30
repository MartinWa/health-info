"""Injuries: each row carries the movement patterns it limits, checked against the registry."""

from django.http import HttpResponse
from ninja import Router

from records import models as M
from records import registries as R

from ..contract import invalid_field
from ..queries import audit, commit, created, fetch, handle_list, new_object, render
from ..schemas import InjuryIn, InjuryItem, InjuryOut, InjuryPatch, Page

router = Router()


@router.get("/injuries", response=Page[InjuryOut])
def list_injuries(request, limit: int = 50, offset: int = 0):
    return handle_list(request, M.Injury, InjuryOut, limit, offset)


@router.post("/injuries", response={201: InjuryItem})
def create_injury(request, payload: InjuryIn):
    data = payload.model_dump()
    data["limits"] = _limits(payload.limits)
    _check_limits(data["limits"])
    obj = new_object(M.Injury, request, data, verification_status="unconfirmed")
    commit(obj)
    audit(request, "create", "records.Injury", obj.pk)
    return created(request, render(InjuryOut, obj))


@router.get("/injuries/{id}", response=InjuryItem)
def get_injury(request, id: int):
    return render(InjuryOut, fetch(M.Injury, request, id))


@router.patch("/injuries/{id}", response=InjuryItem)
def update_injury(request, id: int, payload: InjuryPatch):
    obj = fetch(M.Injury, request, id)
    data = payload.model_dump(exclude_unset=True)
    if data.get("limits") is not None:
        data["limits"] = _limits(payload.limits)
        _check_limits(data["limits"])
    for field, value in data.items():
        setattr(obj, field, value)
    commit(obj)
    audit(request, "update", "records.Injury", obj.pk)
    return render(InjuryOut, obj)


@router.delete("/injuries/{id}", response={204: None})
def delete_injury(request, id: int):
    fetch(M.Injury, request, id).delete()
    audit(request, "delete", "records.Injury", id)
    return HttpResponse(status=204)


def _limits(limits):
    return [limit.model_dump(exclude_none=True) for limit in limits]


def _check_limits(limits):
    for limit in limits:
        if limit.get("pattern") not in R.MOVEMENT_PATTERNS:
            raise invalid_field("limits", "Unknown movement pattern.")
        if limit.get("kind") not in R.LIMIT_KIND:
            raise invalid_field("limits", "A limit is avoid or caution.")
