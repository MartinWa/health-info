"""Every row access the routers share: owner scope, one payload shape, one page block."""

from datetime import datetime, time, timedelta

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from django.db.models import ProtectedError
from django.http import HttpRequest, HttpResponse

from records import models as M
from records import registries as R
from records import schedule as S

from .contract import DELETE_CONFLICTS, Problem, envelope, from_status, invalid, invalid_field
from .core import api
from .params import build_page, sorted_queryset, validate_pagination, validate_window


def user_of(request: HttpRequest):
    return request.auth.user


def fetch(model, request, pk, *, queryset=None, path="id"):
    rows = (
        queryset if queryset is not None else model._default_manager.filter(user=user_of(request))
    )
    obj = rows.filter(pk=pk).first()
    if obj is None:
        raise from_status(404, [path])
    return obj


def reject_nulls(obj):
    for field in obj._meta.concrete_fields:
        if field.null or field.primary_key or not field.editable:
            continue
        if getattr(obj, field.attname) is None:
            raise invalid_field(field.name, "This field cannot be null.")


def validate_fields(obj):
    """Field-level checks only: a panel has no scalar metric for `clean()` to accept."""
    prepare(obj)
    try:
        obj.clean_fields()
    except DjangoValidationError as exc:
        raise invalid(exc, instance=obj) from exc


def reloaded(obj, name):
    """One column as the database holds it now, onto the copy this request read.

    A row another writer dated out or locked since the read is not this write's to undo, and
    the copy in memory would put it back the way it was.
    """
    if obj._state.adding or not hasattr(obj, name):
        return None
    fresh = type(obj)._default_manager.filter(pk=obj.pk).values_list(name, flat=True).first()
    setattr(obj, name, fresh)
    return fresh


def reject_corrected(obj):
    """A dated-out row is history: an edit of it would rewrite what the correction replaced."""
    if reloaded(obj, "valid_until") is not None:
        raise Problem(
            422, "validation_error", "This row has already been corrected.", ["non_field_errors"]
        )


def reject_locked(obj, path="id"):
    """A locked entry is read-only until the owner unlocks it, however late the lock lands."""
    if reloaded(obj, "locked"):
        raise Problem(422, "locked", "This entry is locked.", [path])


def mark_unconfirmed(obj):
    """A client edit re-opens the row for review, unless the owner already dismissed it."""
    if getattr(obj, "verification_status", None) != "refuted":
        obj.verification_status = "unconfirmed"


def stored(field, value):
    """The value a write leaves on the row, not the one the client sent.

    A padded name loses its padding and a schedule is normalised, exactly as `prepare()` and the
    model's own `clean()` do it. A value the model will refuse is compared as it came, so the
    write still fails.
    """
    if isinstance(value, str):
        if field.get_internal_type() == "CharField" or not value.strip():
            return value.strip()
        return value
    if field.name == "schedule":
        try:
            return R.validate_schedule(value)
        except DjangoValidationError:
            return value
    return value


def apply_client_edit(obj, data):
    """Set the fields a client sent; True only when one of them differs from the row.

    A write that changes nothing is not an edit: it neither re-opens a confirmed row nor
    re-lists a dismissed one. The comparison runs on the value the write would store, which
    is what `prepare()` and the model's own `clean()` leave.
    """
    fields = {field: obj._meta.get_field(field) for field in data}
    changed = any(
        getattr(obj, field) != stored(fields[field], value) for field, value in data.items()
    )
    for field, value in data.items():
        setattr(obj, field, value)
    if changed:
        mark_unconfirmed(obj)
    return changed


def strip_text(obj):
    """A name loses its padding and a field of only spaces becomes empty.

    A long text field keeps the whitespace it was sent with: indentation is content there.
    """
    for field in obj._meta.concrete_fields:
        if field.get_internal_type() not in ("CharField", "TextField"):
            continue
        setattr(obj, field.attname, stored(field, getattr(obj, field.attname)))


def prepare(obj):
    """The cleanups every write body passes, correction or not."""
    reject_nulls(obj)
    strip_text(obj)


def commit(obj):
    try:
        with transaction.atomic():
            reject_corrected(obj)
            reject_locked(obj)
            prepare(obj)
            obj.full_clean()
            obj.save()
    except DjangoValidationError as exc:
        raise invalid(exc, instance=obj) from exc
    return obj


def audit(request, action, kind, object_id="", detail=None):
    M.AuditEntry._default_manager.create(
        user=user_of(request),
        action=action,
        object_kind=kind,
        object_id=str(object_id),
        detail=detail or {},
    )


def _standing(model, request, key):
    """The row this key wrote that still stands, which is its last correction if it was replaced.

    A retry answers what the caller would see today, so a key that wrote a row a correction has
    since replaced answers the replacement rather than a row no list shows. The walk stops at a
    chain long enough to be a cycle rather than a lineage.
    """
    if not key:
        return None
    row = model._default_manager.filter(user=user_of(request), idempotency_key=key).first()
    if row is None or not any(field.name == "corrects" for field in model._meta.fields):
        return row
    for _hop in range(S.CHAIN_LIMIT):
        successor = model._default_manager.filter(user=user_of(request), corrects_id=row.pk).first()
        if successor is None:
            break
        row = successor
    return row


def repeated(model, request, key):
    """The row this owner already wrote under the key, or the row now standing in its place."""
    row = _standing(model, request, key)
    if row is not None:
        row.replayed = True
    return row


def beaten_or_raise(exc, model, request, key):
    """The row that won the race for this key, or the refusal the write really earned."""
    beaten = _standing(model, request, key)
    if beaten is None:
        raise exc
    beaten.replayed = True
    return beaten


def commit_and_audit(request, obj, action, kind, detail=None, old=None, key=""):
    """The row and the audit row that names it land together, or neither does.

    A key the client has already used answers the row that attempt wrote, or the row now standing
    in its place, and writes nothing: the lookup is the shortcut. The promise is the unique
    constraint on owner and key, which refuses the second row whether the model checks it or the
    database does, so a lookup that missed still answers the row that won rather than failing the
    write.
    """
    key = key.strip() if action == "create" else ""
    with transaction.atomic():
        if action == "create":
            existing = repeated(type(obj), request, key)
            if existing is not None:
                return existing
            obj.idempotency_key = key
        try:
            with transaction.atomic():
                save_record(obj, old)
        except (IntegrityError, Problem) as exc:
            return beaten_or_raise(exc, type(obj), request, key)
        audit(request, action, kind, obj.pk, detail)
    return obj


def create_and_audit(model, request, data, *, key="", **forced):
    """A client row and the audit row that names it land together, or neither does."""
    old = corrects_target(model, request, data)
    return commit_and_audit(
        request,
        new_object(model, request, data, **forced),
        "create",
        model._meta.label,
        old=old,
        key=key,
    )


def remove(obj, request, kind, path="id"):
    """Delete one owner row; a row that another names answers 409 rather than a 500."""
    pk = obj.pk
    restored = getattr(obj, "corrects_id", None)
    undo_conflict = False
    try:
        with transaction.atomic():
            reject_locked(obj)
            # Read after the refusal and under the write lock: a locked row has no components to
            # copy, and one changed before the delete would be missing from the copy kept.
            snapshot = M.snapshot_of(obj)
            try:
                obj.delete()
            except IntegrityError, DjangoValidationError:
                undo_conflict = restored is not None
                raise
            audit(request, "delete", kind, pk, detail={"snapshot": snapshot})
            if restored is not None:
                audit(request, "update", kind, restored, detail={"undone": True})
    except ProtectedError as exc:
        corrected = any(
            type(other) is type(obj) and other.corrects_id == pk for other in exc.protected_objects
        )
        code = "has_corrections" if corrected else "in_use"
        raise Problem(409, code, DELETE_CONFLICTS[code], [path]) from None
    except IntegrityError, DjangoValidationError:
        if not undo_conflict:
            raise
        raise Problem(409, "undo_conflict", DELETE_CONFLICTS["undo_conflict"], [path]) from None
    return HttpResponse(status=204)


def created(request, payload, replayed=False):
    """A write answer: `201` for a new row, `200` for the one this key already wrote."""
    response = api.create_response(request, payload, status=200 if replayed else 201)
    response["Location"] = f"{request.path.rstrip('/')}/{payload['id']}"
    return response


def dry_run(handler, request, *args, **kwargs):
    """A create handler's own answer, with the transaction that produced it undone.

    The handler runs exactly as it does behind its own route - the schema, the registry, the
    unit and context rules, the warnings, the panel expansion, the idempotency lookup and the
    audit row - and the rollback takes all of it back, so no row and no key are left behind.
    A create's answer is a `201` that names the row in `Location`; a row that does not exist has
    no location, and the answer is a `200`.
    """
    with transaction.atomic():
        answer = handler(request, *args, **kwargs)
        transaction.set_rollback(True)
    if isinstance(answer, HttpResponse):
        answer.status_code = 200
        answer.headers.pop("Location", None)
    return answer


def render(schema, obj, warnings=(), with_envelope=True):
    data = schema.model_validate(obj).model_dump()
    data["warnings"] = list(warnings)
    if with_envelope:
        data.update(envelope())
    return data


def listing(request, queryset, schema, *, limit, offset, sort=None, keys=(), default="id"):
    """One page of a collection: checked bounds, the ordered rows, and the continuation paths."""
    validate_pagination(limit, offset)
    if keys:
        queryset = sorted_queryset(queryset, sort, keys, default)
    total = queryset.count()
    rows = list(queryset[offset : offset + limit])
    items = [render(schema, row, with_envelope=False) for row in rows]
    return {**envelope(), **build_page(request, items, total, limit, offset)}


def collection(
    request,
    model,
    schema,
    *,
    limit,
    offset,
    sort=None,
    keys=(),
    default="id",
    start=None,
    end=None,
    date_field=None,
    date_kind="datetime",
    narrow=None,
):
    """The owner's current rows, narrowed to the days the request asks for when it names a field.

    A corrected row leaves the collection: it is history, and `GET /{id}` still answers for it.
    """
    queryset = M.current_rows(model._default_manager.filter(user=user_of(request)))
    if narrow is not None:
        queryset = queryset.filter(**narrow)
    if date_field is not None:
        first, last = validate_window(start, end)
        queryset = filtered(request, queryset, date_field, first, last, date_kind)
    return listing(
        request, queryset, schema, limit=limit, offset=offset, sort=sort, keys=keys, default=default
    )


def filtered(request, queryset, field, start, end, kind):
    zone = S.account_timezone(user_of(request))
    if kind == "date":
        return queryset.filter(**{f"{field}__gte": start, f"{field}__lte": end})
    first = datetime.combine(start, time(0, 0), tzinfo=zone)
    after = datetime.combine(end + timedelta(days=1), time(0, 0), tzinfo=zone)
    return queryset.filter(**{f"{field}__gte": first, f"{field}__lt": after})


def new_object(model, request, data, **forced):
    obj = model(
        user=user_of(request),
        source=M.Source.CLIENT,
        reported_by=request.auth.name,
        **forced,
    )
    for field, value in data.items():
        setattr(obj, field, value)
    return obj


def corrects_target(model, request, data):
    """The row a create body names as replaced, or None; the id leaves the body."""
    corrects_id = data.pop("corrects_id", None)
    if corrects_id is None:
        return None
    return fetch(model, request, corrects_id, path="corrects_id")


def save_record(obj, old=None):
    """One save either way: a fresh row, or a correction that dates the old row out."""
    if old is None:
        return commit(obj)
    prepare(obj)
    try:
        return M.apply_correction(old, obj)
    except DjangoValidationError as exc:
        raise invalid(exc, instance=obj) from exc


def resolve_metric_or_422(code: str) -> R.Metric:
    try:
        return R.resolve_metric(code)
    except DjangoValidationError:
        raise invalid_field("metric", "Unknown metric.") from None


def warnings_for(metric, value, path):
    try:
        return R.check_value(metric, value)
    except DjangoValidationError:
        raise invalid_field(path, "Value is outside the accepted range.") from None


def goal_warnings(user, metric, direction, status, pk=None):
    warnings = []
    known = R.METRICS.get(metric)
    if known is not None and known.authority.startswith("external:"):
        warnings.append("This metric is recorded outside healthinfo; the goal cannot track it.")
    if status == "active":
        others = M.Goal._default_manager.filter(
            user=user, metric=metric, status="active", valid_until__isnull=True
        ).exclude(pk=pk)
        if any(other.direction != direction for other in others):
            warnings.append("Another active goal on this metric has the opposite direction.")
    return warnings


def practitioner_for(request, practitioner_id):
    if practitioner_id is None:
        return None
    return fetch(M.Practitioner, request, practitioner_id, path="practitioner_id")


def appointment_start(data):
    """Fill in the instant an appointment starts from the one of `at` and `on` a body names.

    A day without a time is kept as that day's midnight in the account's own zone, with `on`
    left in place so a reader knows the time was never given.
    """
    at, on = data.get("at"), data.get("on")
    if at is not None and on is not None:
        raise invalid_field("at", "Give a time or a day without one, not both.")
    if at is None and on is None:
        raise invalid_field("at", "Give a time, or a day when the time is unknown.")
    data["at"] = at or M.account_midnight(on)
    data["on"] = on


def apply_practitioner(request, obj, data):
    """Set the named practitioner; True when it differs from the one the row holds."""
    if "practitioner_id" not in data:
        return False
    practitioner = practitioner_for(request, data.pop("practitioner_id"))
    changed = obj.practitioner_id != getattr(practitioner, "pk", None)
    obj.practitioner = practitioner
    if changed:
        mark_unconfirmed(obj)
    return changed
