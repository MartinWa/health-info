"""Goals: the only collection whose warnings depend on the other rows of its metric."""

from ninja import Router

from records import models as M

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
    collection,
    commit_and_audit,
    create_and_audit,
    created,
    fetch,
    goal_warnings,
    remove,
    render,
    resolve_metric_or_422,
    user_of,
)
from ..schemas import GoalIn, GoalItem, GoalOut, GoalPatch, Page

SORT_KEYS = (
    "baseline_on",
    "by",
    "created_at",
    "direction",
    "id",
    "metric",
    "priority",
    "review_at",
    "status",
    "target",
    "updated_at",
)
SORT_QUERY = sort_query(SORT_KEYS, "id")

router = Router()


@router.get("/goals", response=Page[GoalOut], summary="List goals")
def list_goals(
    request,
    sort: str | None = SORT_QUERY,
    limit: IntParam = LIMIT_QUERY,
    offset: IntParam = OFFSET_QUERY,
):
    return collection(
        request, M.Goal, GoalOut, limit=limit, offset=offset, sort=sort, keys=SORT_KEYS
    )


@router.post("/goals", response={200: GoalItem, 201: GoalItem}, summary="Create a goal")
def create_goal(
    request,
    payload: GoalIn,
    idempotency_key: str = IDEMPOTENCY_QUERY,
    query: NoQuery = NO_VALUE,
):
    data = payload.model_dump()
    metric = resolve_metric_or_422(data.pop("metric"))
    data["metric"] = metric.code
    obj = create_and_audit(M.Goal, request, data, key=idempotency_key)
    return created(
        request,
        render(
            GoalOut,
            obj,
            goal_warnings(user_of(request), obj.metric, obj.direction, obj.status, obj.pk),
        ),
        getattr(obj, "replayed", False),
    )


@router.get("/goals/{id}", response=GoalItem, summary="Goal detail")
def get_goal(request, id: int, query: NoQuery = NO_VALUE):
    return render(GoalOut, fetch(M.Goal, request, id))


@router.patch("/goals/{id}", response=GoalItem, summary="Edit a goal")
def update_goal(request, id: int, payload: GoalPatch, query: NoQuery = NO_VALUE):
    obj = fetch(M.Goal, request, id)
    data = payload.model_dump(exclude_unset=True)
    if "metric" in data and data["metric"] is not None:
        data["metric"] = resolve_metric_or_422(data["metric"]).code
    for field, value in data.items():
        setattr(obj, field, value)
    commit_and_audit(request, obj, "update", "records.Goal")
    return render(
        GoalOut, obj, goal_warnings(user_of(request), obj.metric, obj.direction, obj.status, obj.pk)
    )


@router.delete("/goals/{id}", response={204: None}, summary="Delete a goal")
def delete_goal(request, id: int, query: NoQuery = NO_VALUE):
    return remove(fetch(M.Goal, request, id), request, "records.Goal")
