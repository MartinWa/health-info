"""Symptoms: one bodily complaint, dated by onset."""

from django.http import HttpResponse
from django.utils import timezone
from ninja import Router

from records import models as M

from ..queries import audit, commit, created, fetch, handle_list, new_record, render
from ..schemas import Page, SymptomIn, SymptomItem, SymptomOut, SymptomPatch

router = Router()


@router.get("/symptoms", response=Page[SymptomOut])
def list_symptoms(request, limit: int = 50, offset: int = 0):
    return handle_list(request, M.Symptom, SymptomOut, limit, offset, "onset_at")


@router.post("/symptoms", response={201: SymptomItem})
def create_symptom(request, payload: SymptomIn):
    data = payload.model_dump()
    data["onset_at"] = data["onset_at"] or timezone.now()
    obj = new_record(M.Symptom, request, data)
    audit(request, "create", "records.Symptom", obj.pk)
    return created(request, render(SymptomOut, obj))


@router.get("/symptoms/{id}", response=SymptomItem)
def get_symptom(request, id: int):
    return render(SymptomOut, fetch(M.Symptom, request, id))


@router.patch("/symptoms/{id}", response=SymptomItem)
def update_symptom(request, id: int, payload: SymptomPatch):
    obj = fetch(M.Symptom, request, id)
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(obj, field, value)
    commit(obj)
    audit(request, "update", "records.Symptom", obj.pk)
    return render(SymptomOut, obj)


@router.delete("/symptoms/{id}", response={204: None})
def delete_symptom(request, id: int):
    fetch(M.Symptom, request, id).delete()
    audit(request, "delete", "records.Symptom", id)
    return HttpResponse(status=204)
