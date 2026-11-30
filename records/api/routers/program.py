"""Programs: one training block per row, with its workout types normalised on the way in."""

from django.http import HttpResponse
from ninja import Router

from records import models as M
from records import registries as R

from ..params import LIMIT_QUERY, NO_VALUE, OFFSET_QUERY, IntParam, NoQuery, sort_query
from ..queries import audit, collection, commit, created, fetch, new_record, render
from ..schemas import Page, ProgramIn, ProgramItem, ProgramOut, ProgramPatch

SORT_KEYS = ("created_at", "ended", "id", "name", "phase", "started", "updated_at")
SORT_QUERY = sort_query(SORT_KEYS, "id")

router = Router()


@router.get("/programs", response=Page[ProgramOut], summary="List programs")
def list_programs(
    request,
    sort: str | None = SORT_QUERY,
    limit: IntParam = LIMIT_QUERY,
    offset: IntParam = OFFSET_QUERY,
):
    return collection(
        request, M.Program, ProgramOut, limit=limit, offset=offset, sort=sort, keys=SORT_KEYS
    )


@router.post("/programs", response={201: ProgramItem}, summary="Create a program")
def create_program(request, payload: ProgramIn, query: NoQuery = NO_VALUE):
    data = payload.model_dump()
    data["workout_types"] = [
        R.normalise_workout_type(item) for item in data["workout_types"] if item.strip()
    ]
    obj = new_record(M.Program, request, data)
    audit(request, "create", "records.Program", obj.pk)
    return created(request, render(ProgramOut, obj))


@router.get("/programs/{id}", response=ProgramItem, summary="Program detail")
def get_program(request, id: int, query: NoQuery = NO_VALUE):
    return render(ProgramOut, fetch(M.Program, request, id))


@router.patch("/programs/{id}", response=ProgramItem, summary="Edit a program")
def update_program(request, id: int, payload: ProgramPatch, query: NoQuery = NO_VALUE):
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


@router.delete("/programs/{id}", response={204: None}, summary="Delete a program")
def delete_program(request, id: int, query: NoQuery = NO_VALUE):
    fetch(M.Program, request, id).delete()
    audit(request, "delete", "records.Program", id)
    return HttpResponse(status=204)
