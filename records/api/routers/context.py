"""Person and environment: the two singletons the API both reads and edits."""

from ninja import Router

from records import models as M
from records import registries as R

from ..contract import envelope, invalid_field
from ..params import NO_VALUE, NoQuery
from ..queries import audit, commit, user_of
from ..schemas import (
    EnvironmentEnvelope,
    EnvironmentOut,
    EnvironmentPatch,
    PersonEnvelope,
    PersonOut,
)

router = Router()


@router.get("/person", response=PersonEnvelope, summary="The person this account describes")
def get_person(request, query: NoQuery = NO_VALUE):
    person = M.Person._default_manager.filter(user=user_of(request)).first() or M.Person()
    payload = PersonOut.model_validate(person).model_dump()
    return {**envelope(), "person": payload}


@router.get("/environment", response=EnvironmentEnvelope, summary="Living and training context")
def get_environment(request, query: NoQuery = NO_VALUE):
    return _environment(request)


@router.patch("/environment", response=EnvironmentEnvelope, summary="Edit the environment")
def patch_environment(request, payload: EnvironmentPatch, query: NoQuery = NO_VALUE):
    data = payload.model_dump(exclude_unset=True)
    if data.get("equipment") is not None:
        for item in data["equipment"]:
            if item not in R.EQUIPMENT:
                raise invalid_field("equipment", "Unknown equipment.")
    environment = M.Environment._default_manager.filter(user=user_of(request)).first()
    if environment is None:
        environment = M.Environment(user=user_of(request))
    for field, value in data.items():
        setattr(environment, field, value)
    if environment.equipment is None:
        environment.equipment = []
    commit(environment)
    audit(request, "update", "records.Environment", environment.pk)
    return _environment(request)


def _environment(request):
    environment = M.Environment._default_manager.filter(user=user_of(request)).first() or (
        M.Environment(user=user_of(request))
    )
    payload = EnvironmentOut.model_validate(environment).model_dump()
    payload["equipment"] = list(environment.equipment or [])
    payload["state"] = M.domain_state(user_of(request), "environment")
    return {**envelope(), "environment": payload}
