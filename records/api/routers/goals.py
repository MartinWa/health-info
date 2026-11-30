"""Goals: the only collection whose warnings depend on the other rows of its metric."""

from django.http import HttpResponse
from ninja import Router

from records import models as M

from ..queries import (
    audit,
    commit,
    created,
    fetch,
    goal_warnings,
    handle_list,
    new_record,
    render,
    resolve_metric_or_422,
    user_of,
)
from ..schemas import GoalIn, GoalItem, GoalOut, GoalPatch, Page

router = Router()


@router.get("/goals", response=Page[GoalOut])
def list_goals(request, limit: int = 50, offset: int = 0):
    return handle_list(request, M.Goal, GoalOut, limit, offset)


@router.post("/goals", response={201: GoalItem})
def create_goal(request, payload: GoalIn):
    data = payload.model_dump()
    metric = resolve_metric_or_422(data.pop("metric"))
    data["metric"] = metric.code
    obj = new_record(M.Goal, request, data)
    audit(request, "create", "records.Goal", obj.pk)
    return created(
        request,
        render(
            GoalOut,
            obj,
            goal_warnings(user_of(request), obj.metric, obj.direction, obj.status, obj.pk),
        ),
    )


@router.get("/goals/{id}", response=GoalItem)
def get_goal(request, id: int):
    return render(GoalOut, fetch(M.Goal, request, id))


@router.patch("/goals/{id}", response=GoalItem)
def update_goal(request, id: int, payload: GoalPatch):
    obj = fetch(M.Goal, request, id)
    data = payload.model_dump(exclude_unset=True)
    if "metric" in data and data["metric"] is not None:
        data["metric"] = resolve_metric_or_422(data["metric"]).code
    for field, value in data.items():
        setattr(obj, field, value)
    commit(obj)
    audit(request, "update", "records.Goal", obj.pk)
    return render(
        GoalOut, obj, goal_warnings(user_of(request), obj.metric, obj.direction, obj.status, obj.pk)
    )


@router.delete("/goals/{id}", response={204: None})
def delete_goal(request, id: int):
    fetch(M.Goal, request, id).delete()
    audit(request, "delete", "records.Goal", id)
    return HttpResponse(status=204)
