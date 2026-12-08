"""The owner's standing answer about a domain: never asked, or none."""

from django.db import transaction
from ninja import Router

from records import models as M
from records import registries as R

from ..contract import Problem, envelope
from ..params import NO_VALUE, NoQuery
from ..queries import audit, user_of
from ..schemas import StateEnvelope, StateIn

router = Router()

STATE_VALUES = ("unknown", "none")


@router.put(
    "/state/{domain}",
    response=StateEnvelope,
    summary="Record that a domain was never asked about or has none",
)
def put_state(request, domain: str, payload: StateIn, query: NoQuery = NO_VALUE):
    if domain not in R.NONE_ELIGIBLE:
        raise Problem(
            422,
            "invalid_state",
            "This domain cannot be answered with a state.",
            ["domain"],
            sorted(R.NONE_ELIGIBLE),
        )
    if payload.state not in STATE_VALUES:
        raise Problem(
            422,
            "invalid_state",
            "Unknown state.",
            ["state"],
            list(STATE_VALUES),
        )
    with transaction.atomic():
        M.DomainState._default_manager.update_or_create(
            user=user_of(request), domain=domain, defaults={"state": payload.state}
        )
        audit(request, "domain_state", "records.DomainState", domain, {"state": payload.state})
    return {
        **envelope(),
        "state": {"domain": domain, "state": M.domain_state(user_of(request), domain)},
    }
