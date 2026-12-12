"""Proposed retractions: a client asks, and only the owner's click deletes.

There is no retract verb. A client that needs a row gone names it here, and the owner decides
on the page this queue feeds.
"""

from django.db import IntegrityError
from ninja import Router

from records import models as M
from records import registries as R

from ..contract import Problem, invalid_field
from ..params import (
    IDEMPOTENCY_QUERY,
    LIMIT_QUERY,
    NO_VALUE,
    OFFSET_QUERY,
    IntParam,
    NoQuery,
    StrictQuery,
    sort_query,
)
from ..queries import create_and_audit, created, fetch, listing, render, repeated, user_of
from ..schemas import COLLECTION_CODES, Page, ProposalIn, ProposalItem, ProposalOut

SORT_KEYS = ("created_at", "id", "status")
SORT_QUERY = sort_query(SORT_KEYS, "id")
STATUS_QUERY = StrictQuery(None, description="Only proposals in this state.")

router = Router()


def pending(user, collection, row_id):
    """The open proposal for one row, if this account already has one."""
    return M.Proposal._default_manager.filter(
        user=user, collection=collection, row_id=row_id, status="pending"
    ).first()


@router.get("/proposals/{id}", response=ProposalItem, summary="Proposal detail")
def get_proposal(request, id: int, query: NoQuery = NO_VALUE):
    return render(ProposalOut, fetch(M.Proposal, request, id))


@router.get("/proposals", response=Page[ProposalOut], summary="List proposals")
def list_proposals(
    request,
    status: str | None = STATUS_QUERY,
    sort: str | None = SORT_QUERY,
    limit: IntParam = LIMIT_QUERY,
    offset: IntParam = OFFSET_QUERY,
):
    queryset = M.Proposal._default_manager.filter(user=user_of(request))
    if status is not None:
        if status not in R.PROPOSAL_STATUS:
            raise invalid_field("status", "Unknown status.", allowed=list(R.PROPOSAL_STATUS))
        queryset = queryset.filter(status=status)
    return listing(
        request,
        queryset,
        ProposalOut,
        limit=limit,
        offset=offset,
        sort=sort,
        keys=SORT_KEYS,
        default="id",
    )


@router.post(
    "/proposals",
    response={200: ProposalItem, 201: ProposalItem},
    summary="Propose a retraction",
)
def create_proposal(
    request,
    payload: ProposalIn,
    idempotency_key: str = IDEMPOTENCY_QUERY,
    query: NoQuery = NO_VALUE,
):
    user = user_of(request)
    key = idempotency_key.strip()
    # A key this owner already used answers what it wrote before any lookup runs: an applied
    # ask has deleted the row it named, and a dismissed one may name a row a correction has
    # dated out since, so the lookup order would refuse a retry that the contract replays.
    existing = repeated(M.Proposal, request, key)
    if existing is not None:
        return created(request, render(ProposalOut, existing), True)
    model = M.COLLECTION_MODELS.get(payload.collection)
    if model is None:
        raise invalid_field("collection", "Unknown collection.", allowed=list(COLLECTION_CODES))
    rows = model._default_manager.filter(user=user, pk=payload.row_id)
    row = rows.first()
    if row is None:
        raise invalid_field("row_id", "This account has no such row.")
    if getattr(row, "parent_id", None):
        # A panel's numbers are rows of their own, and its components have no delete of their own.
        raise invalid_field(
            "row_id", "A panel's component has no delete of its own; propose the panel."
        )
    if not payload.reason.strip():
        # Before the open ask answers: a reason of nothing but spaces is not the same ask, and
        # the answer to a second ask includes whatever reason the first one carried.
        raise invalid_field("reason", "This field cannot be blank.")
    # An open ask is the answer even once a correction dates the row out, so the retry the queue
    # advises after `unanswered` reads back its own ask rather than the row's history.
    repeat = pending(user, payload.collection, payload.row_id)
    if repeat is not None:
        return created(request, render(ProposalOut, repeat), True)
    if not M.current_rows(rows).exists():
        raise invalid_field("row_id", "This row is superseded.")
    try:
        obj = create_and_audit(M.Proposal, request, payload.model_dump(), key=idempotency_key)
    except IntegrityError, Problem:
        repeat = pending(user, payload.collection, payload.row_id)
        if repeat is None:
            raise
        return created(request, render(ProposalOut, repeat), True)
    return created(request, render(ProposalOut, obj), getattr(obj, "replayed", False))
