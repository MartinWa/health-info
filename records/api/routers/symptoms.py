"""Symptoms: one bodily complaint, dated by onset."""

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
from ..schemas import Page, SymptomIn, SymptomItem, SymptomOut, SymptomPatch

SORT_KEYS = ("created_at", "id", "name", "onset_at", "resolved_at", "severity", "updated_at")
SORT_QUERY = sort_query(SORT_KEYS, "id")

router = Router()


@router.get("/symptoms", response=Page[SymptomOut], summary="List symptoms")
def list_symptoms(
    request,
    start: OptDateParam = START_QUERY,
    end: OptDateParam = END_QUERY,
    sort: str | None = SORT_QUERY,
    limit: IntParam = LIMIT_QUERY,
    offset: IntParam = OFFSET_QUERY,
):
    return collection(
        request,
        M.Symptom,
        SymptomOut,
        limit=limit,
        offset=offset,
        sort=sort,
        keys=SORT_KEYS,
        start=start,
        end=end,
        date_field="onset_at",
    )


@router.post("/symptoms", response={201: SymptomItem}, summary="Log a symptom")
def create_symptom(request, payload: SymptomIn, query: NoQuery = NO_VALUE):
    data = payload.model_dump()
    data["onset_at"] = data["onset_at"] or timezone.now()
    obj = new_record(M.Symptom, request, data)
    audit(request, "create", "records.Symptom", obj.pk)
    return created(request, render(SymptomOut, obj))


@router.get("/symptoms/{id}", response=SymptomItem, summary="Symptom detail")
def get_symptom(request, id: int, query: NoQuery = NO_VALUE):
    return render(SymptomOut, fetch(M.Symptom, request, id))


@router.patch("/symptoms/{id}", response=SymptomItem, summary="Edit a symptom")
def update_symptom(request, id: int, payload: SymptomPatch, query: NoQuery = NO_VALUE):
    obj = fetch(M.Symptom, request, id)
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(obj, field, value)
    commit(obj)
    audit(request, "update", "records.Symptom", obj.pk)
    return render(SymptomOut, obj)


@router.delete("/symptoms/{id}", response={204: None}, summary="Delete a symptom")
def delete_symptom(request, id: int, query: NoQuery = NO_VALUE):
    fetch(M.Symptom, request, id).delete()
    audit(request, "delete", "records.Symptom", id)
    return HttpResponse(status=204)
