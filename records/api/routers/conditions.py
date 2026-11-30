"""Conditions: client rows land unconfirmed, and verification stays a UI-only act."""

from django.http import HttpResponse
from ninja import Router

from records import models as M

from ..queries import (
    apply_practitioner,
    audit,
    commit,
    created,
    fetch,
    handle_list,
    new_object,
    practitioner_for,
    render,
)
from ..schemas import ConditionIn, ConditionItem, ConditionOut, ConditionPatch, Page

router = Router()


@router.get("/conditions", response=Page[ConditionOut])
def list_conditions(request, limit: int = 50, offset: int = 0):
    return handle_list(request, M.Condition, ConditionOut, limit, offset)


@router.post("/conditions", response={201: ConditionItem})
def create_condition(request, payload: ConditionIn):
    data = payload.model_dump()
    practitioner = practitioner_for(request, data.pop("practitioner_id"))
    obj = new_object(M.Condition, request, data, verification_status="unconfirmed")
    obj.practitioner = practitioner
    commit(obj)
    audit(request, "create", "records.Condition", obj.pk)
    return created(request, render(ConditionOut, obj))


@router.get("/conditions/{id}", response=ConditionItem)
def get_condition(request, id: int):
    return render(ConditionOut, fetch(M.Condition, request, id))


@router.patch("/conditions/{id}", response=ConditionItem)
def update_condition(request, id: int, payload: ConditionPatch):
    obj = fetch(M.Condition, request, id)
    data = payload.model_dump(exclude_unset=True)
    apply_practitioner(request, obj, data)
    for field, value in data.items():
        setattr(obj, field, value)
    commit(obj)
    audit(request, "update", "records.Condition", obj.pk)
    return render(ConditionOut, obj)


@router.delete("/conditions/{id}", response={204: None})
def delete_condition(request, id: int):
    fetch(M.Condition, request, id).delete()
    audit(request, "delete", "records.Condition", id)
    return HttpResponse(status=204)
