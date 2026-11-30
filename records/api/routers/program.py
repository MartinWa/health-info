"""Programs: one training block per row, with its workout types normalised on the way in."""

from django.http import HttpResponse
from ninja import Router

from records import models as M
from records import registries as R

from ..queries import audit, commit, created, fetch, handle_list, new_record, render
from ..schemas import Page, ProgramIn, ProgramItem, ProgramOut, ProgramPatch

router = Router()


@router.get("/programs", response=Page[ProgramOut])
def list_programs(request, limit: int = 50, offset: int = 0):
    return handle_list(request, M.Program, ProgramOut, limit, offset)


@router.post("/programs", response={201: ProgramItem})
def create_program(request, payload: ProgramIn):
    data = payload.model_dump()
    data["workout_types"] = [
        R.normalise_workout_type(item) for item in data["workout_types"] if item.strip()
    ]
    obj = new_record(M.Program, request, data)
    audit(request, "create", "records.Program", obj.pk)
    return created(request, render(ProgramOut, obj))


@router.get("/programs/{id}", response=ProgramItem)
def get_program(request, id: int):
    return render(ProgramOut, fetch(M.Program, request, id))


@router.patch("/programs/{id}", response=ProgramItem)
def update_program(request, id: int, payload: ProgramPatch):
    obj = fetch(M.Program, request, id)
    data = payload.model_dump(exclude_unset=True)
    if data.get("workout_types") is not None:
        data["workout_types"] = [
            R.normalise_workout_type(item) for item in data["workout_types"] if item.strip()
        ]
    for field, value in data.items():
        setattr(obj, field, value)
    commit(obj)
    audit(request, "update", "records.Program", obj.pk)
    return render(ProgramOut, obj)


@router.delete("/programs/{id}", response={204: None})
def delete_program(request, id: int):
    fetch(M.Program, request, id).delete()
    audit(request, "delete", "records.Program", id)
    return HttpResponse(status=204)
