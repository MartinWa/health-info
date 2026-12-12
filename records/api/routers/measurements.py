"""Measurements: one panel per reading, its components, and the context each metric takes."""

from django.db import IntegrityError, transaction
from django.utils import timezone
from ninja import Router

from records import models as M
from records import registries as R

from ..contract import Problem, invalid_field
from ..params import (
    END_QUERY,
    IDEMPOTENCY_QUERY,
    LIMIT_QUERY,
    NO_VALUE,
    OFFSET_QUERY,
    START_QUERY,
    IntParam,
    NoQuery,
    OptDateParam,
    sort_query,
    validate_window,
)
from ..queries import (
    audit,
    beaten_or_raise,
    commit,
    commit_and_audit,
    corrects_target,
    created,
    fetch,
    filtered,
    listing,
    reject_corrected,
    remove,
    render,
    repeated,
    resolve_metric_or_422,
    user_of,
    validate_fields,
    warnings_for,
)
from ..schemas import MeasurementIn, MeasurementItem, MeasurementOut, MeasurementPatch, Page

SORT_KEYS = ("at", "created_at", "id", "metric", "value")
SORT_QUERY = sort_query(SORT_KEYS, "id")

router = Router()


@router.get("/measurements", response=Page[MeasurementOut], summary="List measurements")
def list_measurements(
    request,
    start: OptDateParam = START_QUERY,
    end: OptDateParam = END_QUERY,
    sort: str | None = SORT_QUERY,
    limit: IntParam = LIMIT_QUERY,
    offset: IntParam = OFFSET_QUERY,
):
    first, last = validate_window(start, end)
    queryset = M.current_rows(
        filtered(
            request,
            M.Measurement._default_manager.filter(user=user_of(request), parent__isnull=True),
            "at",
            first,
            last,
            "datetime",
        )
    ).prefetch_related("components")
    return listing(
        request, queryset, MeasurementOut, limit=limit, offset=offset, sort=sort, keys=SORT_KEYS
    )


@router.post(
    "/measurements",
    response={200: MeasurementItem, 201: MeasurementItem},
    summary="Log a measurement",
)
def create_measurement(
    request,
    payload: MeasurementIn,
    idempotency_key: str = IDEMPOTENCY_QUERY,
    query: NoQuery = NO_VALUE,
):
    metric = resolve_metric_or_422(payload.metric)
    at = payload.at or timezone.now()
    if metric.code == "blood_pressure":
        if payload.corrects_id is not None:
            raise invalid_field("corrects_id", "A panel is corrected as a whole in the UI.")
        return _create_blood_pressure(request, payload, at, idempotency_key)
    if payload.components is not None:
        raise invalid_field("components", "Only a blood pressure reading has components.")
    if payload.pulse is not None:
        raise invalid_field("pulse", "Pulse is logged as its own measurement.")
    if "log" not in metric.use:
        raise invalid_field("metric", "This metric cannot be measured.")
    if payload.value is None:
        raise invalid_field("value", "A measurement needs a value.")
    if payload.unit and payload.unit != metric.unit:
        raise Problem(422, "unit_mismatch", "Unit does not match the metric.", ["unit"])
    warnings = warnings_for(metric, payload.value, "value")
    context = payload.context.model_dump()
    _check_context(metric, context)
    old = corrects_target(M.Measurement, request, {"corrects_id": payload.corrects_id})
    if old is not None and (old.metric != metric.code or old.parent_id is not None):
        raise invalid_field("corrects_id", "A correction replaces a reading of the same metric.")
    obj = M.Measurement(
        user=user_of(request),
        source=M.Source.CLIENT,
        reported_by=request.auth.name,
        metric=metric.code,
        value=payload.value,
        unit=metric.unit,
        at=at,
        device=payload.device,
        note=payload.note,
        **{key: value for key, value in context.items() if value is not None},
    )
    obj = commit_and_audit(
        request, obj, "create", "records.Measurement", old=old, key=idempotency_key
    )
    return created(request, render(MeasurementOut, obj, warnings), getattr(obj, "replayed", False))


def _check_context(metric, context):
    for name in ("posture", "side", "fasted"):
        value = context.get(name)
        if value is not None and name not in metric.contexts:
            raise invalid_field(f"context.{name}", "This metric does not take that context.")


@transaction.atomic
def _create_blood_pressure(request, payload: MeasurementIn, at, key):
    key = key.strip()
    existing = repeated(M.Measurement, request, key)
    if existing is not None:
        return created(request, render(MeasurementOut, existing), replayed=True)
    if payload.value is not None:
        raise invalid_field("value", "A blood pressure reading carries components, not a value.")
    if payload.components is None:
        raise invalid_field("components", "A blood pressure reading needs systolic and diastolic.")
    context = payload.context.model_dump()
    for name, allowed in (("posture", R.POSTURE), ("side", R.SIDE)):
        value = context.get(name)
        if value is not None and value not in allowed:
            raise invalid_field(f"context.{name}", "Unknown value.", allowed=list(allowed))
    if context.get("fasted") is not None:
        raise invalid_field("context.fasted", "Blood pressure does not take the fasted context.")
    readings = {
        "systolic_bp": payload.components.systolic,
        "diastolic_bp": payload.components.diastolic,
    }
    warnings = []
    for code, value in readings.items():
        path = "components." + code.split("_")[0]
        warnings += warnings_for(R.METRICS[code], value, path)
    if payload.pulse is not None:
        warnings += warnings_for(R.METRICS["pulse"], payload.pulse, "pulse")

    user, name = user_of(request), request.auth.name
    panel = M.Measurement(
        user=user,
        source=M.Source.CLIENT,
        reported_by=name,
        idempotency_key=key,
        metric="blood_pressure",
        at=at,
        note=payload.note,
        device=payload.device,
        posture=context.get("posture") or "",
        side=context.get("side") or "",
    )
    try:
        with transaction.atomic():
            validate_fields(panel)
            panel.save()
    except (IntegrityError, Problem) as exc:
        beaten = beaten_or_raise(exc, M.Measurement, request, key)
        return created(request, render(MeasurementOut, beaten, warnings), replayed=True)
    for code, value in readings.items():
        metric = R.METRICS[code]
        M.Measurement._default_manager.create(
            user=user,
            source=M.Source.CLIENT,
            reported_by=name,
            metric=code,
            value=value,
            unit=metric.unit,
            at=at,
            parent=panel,
            posture=context.get("posture") or "",
            side=context.get("side") or "",
        )
    if payload.pulse is not None:
        M.Measurement._default_manager.create(
            user=user,
            source=M.Source.CLIENT,
            reported_by=name,
            metric="pulse",
            value=payload.pulse,
            unit=R.METRICS["pulse"].unit,
            at=at,
        )
    audit(request, "create", "records.Measurement", panel.pk)
    return created(request, render(MeasurementOut, panel, warnings))


@router.get("/measurements/{id}", response=MeasurementItem, summary="Measurement detail")
def get_measurement(request, id: int, query: NoQuery = NO_VALUE):
    obj = fetch(
        M.Measurement,
        request,
        id,
        queryset=M.Measurement._default_manager.filter(user=user_of(request), parent__isnull=True),
    )
    return render(MeasurementOut, obj)


@router.patch("/measurements/{id}", response=MeasurementItem, summary="Edit a measurement")
def update_measurement(request, id: int, payload: MeasurementPatch, query: NoQuery = NO_VALUE):
    # The row is read inside the transaction that writes it back: a full-row save of a row
    # read outside would restore the metric an edit made meanwhile had already changed, and
    # leave a panel with no numbers. IMMEDIATE mode holds the writer lock from BEGIN, so the
    # read cannot go stale between here and the save.
    with transaction.atomic():
        obj = fetch(
            M.Measurement,
            request,
            id,
            queryset=M.Measurement._default_manager.filter(
                user=user_of(request), parent__isnull=True
            ),
        )
        data = payload.model_dump(exclude_unset=True)
        warnings = ()
        if obj.metric == "blood_pressure":
            for field in data:
                if field not in ("at", "note"):
                    raise invalid_field(
                        field, "A blood pressure panel carries only its components."
                    )
            for field, value in data.items():
                setattr(obj, field, value)
            reject_corrected(obj)
            validate_fields(obj)
            obj.save()
            if "at" in data:
                obj.components.update(at=obj.at)
        else:
            metric_changed = "metric" in data
            if metric_changed:
                metric = resolve_metric_or_422(data.pop("metric"))
                if "panel" in metric.use:
                    raise invalid_field(
                        "metric", "A panel is logged as a whole, not reached by an edit."
                    )
                if "log" not in metric.use:
                    raise invalid_field("metric", "This metric cannot be measured.")
                obj.metric = metric.code
                # The unit is the metric's own: a stored one would name the metric it left.
                obj.unit = metric.unit
                # A context the new metric never declares is a shape its own create refuses.
                obj.posture = obj.posture if "posture" in metric.contexts else ""
                obj.side = obj.side if "side" in metric.contexts else ""
                obj.fasted = obj.fasted if "fasted" in metric.contexts else None
            _check_context(
                R.resolve_metric(obj.metric),
                {name: data[name] for name in ("posture", "side", "fasted") if name in data},
            )
            if "value" in data and data["value"] is None:
                # A null would slip past the range check below, and only a panel has no number.
                raise invalid_field("value", "A measurement needs a value.")
            if data.get("value") is not None or metric_changed:
                # A stored number the new metric never accepted is refused here, not stored.
                warnings = warnings_for(
                    R.resolve_metric(obj.metric), data.get("value", obj.value), "value"
                )
            for field, value in data.items():
                setattr(obj, field, value)
            commit(obj)
        # The answer is built here too: a components list read after the commit can already
        # describe a newer version of the row than the one this response reports.
        answer = render(MeasurementOut, obj, warnings)
        audit(request, "update", "records.Measurement", obj.pk)
    return answer


@router.delete("/measurements/{id}", response={204: None}, summary="Delete a measurement")
def delete_measurement(request, id: int, query: NoQuery = NO_VALUE):
    obj = fetch(M.Measurement, request, id)
    if obj.parent_id:
        raise Problem(404, "not_found", "Resource not found.", ["id"])
    return remove(obj, request, "records.Measurement")
