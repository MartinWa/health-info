"""Injuries: each row carries the movement patterns it limits, checked against the registry."""

from ninja import Router

from records import models as M
from records import registries as R

from ..contract import invalid_field
from ..params import (
    IDEMPOTENCY_QUERY,
    LIMIT_QUERY,
    NO_VALUE,
    OFFSET_QUERY,
    IntParam,
    NoQuery,
    sort_query,
)
from ..queries import (
    apply_client_edit,
    collection,
    commit_and_audit,
    create_and_audit,
    created,
    fetch,
    remove,
    render,
)
from ..schemas import InjuryIn, InjuryItem, InjuryOut, InjuryPatch, Page

SORT_KEYS = ("area", "created_at", "id", "since", "status", "updated_at")
SORT_QUERY = sort_query(SORT_KEYS, "id")

router = Router()


@router.get("/injuries", response=Page[InjuryOut], summary="List injuries")
def list_injuries(
    request,
    sort: str | None = SORT_QUERY,
    limit: IntParam = LIMIT_QUERY,
    offset: IntParam = OFFSET_QUERY,
):
    return collection(
        request, M.Injury, InjuryOut, limit=limit, offset=offset, sort=sort, keys=SORT_KEYS
    )


@router.post("/injuries", response={200: InjuryItem, 201: InjuryItem}, summary="Create an injury")
def create_injury(
    request,
    payload: InjuryIn,
    idempotency_key: str = IDEMPOTENCY_QUERY,
    query: NoQuery = NO_VALUE,
):
    data = payload.model_dump()
    data["limits"] = _limits(payload.limits)
    _check_limits(data["limits"])
    obj = create_and_audit(
        M.Injury, request, data, verification_status="unconfirmed", key=idempotency_key
    )
    return created(request, render(InjuryOut, obj), getattr(obj, "replayed", False))


@router.get("/injuries/{id}", response=InjuryItem, summary="Injury detail")
def get_injury(request, id: int, query: NoQuery = NO_VALUE):
    return render(InjuryOut, fetch(M.Injury, request, id))


@router.patch("/injuries/{id}", response=InjuryItem, summary="Edit an injury")
def update_injury(request, id: int, payload: InjuryPatch, query: NoQuery = NO_VALUE):
    obj = fetch(M.Injury, request, id)
    data = payload.model_dump(exclude_unset=True)
    if data.get("limits") is not None:
        data["limits"] = _limits(payload.limits)
        _check_limits(data["limits"])
    changed = apply_client_edit(obj, data)
    commit_and_audit(
        request, obj, "update", "records.Injury", {"client": True} if changed else None
    )
    return render(InjuryOut, obj)


@router.delete("/injuries/{id}", response={204: None}, summary="Delete an injury")
def delete_injury(request, id: int, query: NoQuery = NO_VALUE):
    return remove(fetch(M.Injury, request, id), request, "records.Injury")


def _limits(limits):
    return [limit.model_dump(exclude_none=True) for limit in limits]


def _check_limits(limits):
    for limit in limits:
        if limit.get("pattern") not in R.MOVEMENT_PATTERNS:
            raise invalid_field("limits", "Unknown movement pattern.")
        if limit.get("kind") not in R.LIMIT_KIND:
            raise invalid_field("limits", "A limit is avoid or caution.")
