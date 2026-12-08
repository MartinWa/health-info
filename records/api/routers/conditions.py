"""Conditions: client rows land unconfirmed, and verification stays a UI-only act."""

from ninja import Router

from records import models as M

from ..params import LIMIT_QUERY, NO_VALUE, OFFSET_QUERY, IntParam, NoQuery, sort_query
from ..queries import (
    apply_practitioner,
    audit,
    collection,
    commit,
    created,
    fetch,
    mark_unconfirmed,
    new_record,
    practitioner_for,
    remove,
    render,
)
from ..schemas import ConditionIn, ConditionItem, ConditionOut, ConditionPatch, Page

SORT_KEYS = ("created_at", "id", "name", "severity", "since", "status", "updated_at")
SORT_QUERY = sort_query(SORT_KEYS, "id")

router = Router()


@router.get("/conditions", response=Page[ConditionOut], summary="List conditions")
def list_conditions(
    request,
    sort: str | None = SORT_QUERY,
    limit: IntParam = LIMIT_QUERY,
    offset: IntParam = OFFSET_QUERY,
):
    return collection(
        request, M.Condition, ConditionOut, limit=limit, offset=offset, sort=sort, keys=SORT_KEYS
    )


@router.post("/conditions", response={201: ConditionItem}, summary="Create a condition")
def create_condition(request, payload: ConditionIn, query: NoQuery = NO_VALUE):
    data = payload.model_dump()
    practitioner = practitioner_for(request, data.pop("practitioner_id"))
    obj = new_record(
        M.Condition,
        request,
        data,
        verification_status="unconfirmed",
        practitioner=practitioner,
    )
    audit(request, "create", "records.Condition", obj.pk)
    return created(request, render(ConditionOut, obj))


@router.get("/conditions/{id}", response=ConditionItem, summary="Condition detail")
def get_condition(request, id: int, query: NoQuery = NO_VALUE):
    return render(ConditionOut, fetch(M.Condition, request, id))


@router.patch("/conditions/{id}", response=ConditionItem, summary="Edit a condition")
def update_condition(request, id: int, payload: ConditionPatch, query: NoQuery = NO_VALUE):
    obj = fetch(M.Condition, request, id)
    data = payload.model_dump(exclude_unset=True)
    apply_practitioner(request, obj, data)
    for field, value in data.items():
        setattr(obj, field, value)
    mark_unconfirmed(obj)
    commit(obj)
    audit(request, "update", "records.Condition", obj.pk, detail={"client": True})
    return render(ConditionOut, obj)


@router.delete("/conditions/{id}", response={204: None}, summary="Delete a condition")
def delete_condition(request, id: int, query: NoQuery = NO_VALUE):
    return remove(fetch(M.Condition, request, id), request, "records.Condition")
