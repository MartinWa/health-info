"""Appointments: a client row is planned unless its body names a status."""

from django.utils import timezone
from ninja import Router

from records import models as M
from records import schedule as S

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
)
from ..queries import (
    apply_practitioner,
    appointment_start,
    collection,
    commit_and_audit,
    create_and_audit,
    created,
    fetch,
    filtered,
    practitioner_for,
    remove,
    render,
    user_of,
)
from ..schemas import AppointmentIn, AppointmentItem, AppointmentOut, AppointmentPatch, Page

SORT_KEYS = ("at", "created_at", "id", "status")
SORT_QUERY = sort_query(SORT_KEYS, "id")

router = Router()


@router.get("/appointments", response=Page[AppointmentOut], summary="List appointments")
def list_appointments(
    request,
    start: OptDateParam = START_QUERY,
    end: OptDateParam = END_QUERY,
    sort: str | None = SORT_QUERY,
    limit: IntParam = LIMIT_QUERY,
    offset: IntParam = OFFSET_QUERY,
):
    return collection(
        request,
        M.Appointment,
        AppointmentOut,
        limit=limit,
        offset=offset,
        sort=sort,
        keys=SORT_KEYS,
        start=start,
        end=end,
        date_field="at",
    )


def same_day(request, obj):
    """The owner's other live appointments on the day this one lands, this row aside.

    An appointment a correction replaces is dated out, and a cancelled one is not on the day at
    all, so neither is warned about: the second row naming the first is the point of a correction.
    """
    user = user_of(request)
    zone = S.account_timezone(user)
    day = obj.on or timezone.localtime(obj.at, zone).date()
    rows = (
        M.Appointment._default_manager.filter(user=user, valid_until__isnull=True)
        .exclude(pk=obj.pk)
        .exclude(status="cancelled")
    )
    return filtered(request, rows, "at", day, day, "datetime")


def day_warning(request, obj):
    """Two on one day are plausible, so the second carries a warning and is never refused."""
    # Two rows on the same day alone share midnight, so the id settles which one is named.
    other = same_day(request, obj).order_by("at", "id").values_list("id", flat=True).first()
    return [f"Another appointment is already on that day: #{other}."] if other else []


@router.post(
    "/appointments",
    response={200: AppointmentItem, 201: AppointmentItem},
    summary="Create an appointment",
)
def create_appointment(
    request,
    payload: AppointmentIn,
    idempotency_key: str = IDEMPOTENCY_QUERY,
    query: NoQuery = NO_VALUE,
):
    data = payload.model_dump()
    appointment_start(data)
    if data["status"] is None:
        data["status"] = (
            "planned"
            if data["corrects_id"] is None
            else fetch(M.Appointment, request, data["corrects_id"], path="corrects_id").status
        )
    practitioner = practitioner_for(request, data.pop("practitioner_id"))
    obj = create_and_audit(
        M.Appointment,
        request,
        data,
        practitioner=practitioner,
        key=idempotency_key,
    )
    warnings = day_warning(request, obj)
    return created(request, render(AppointmentOut, obj, warnings), getattr(obj, "replayed", False))


@router.get("/appointments/{id}", response=AppointmentItem, summary="Appointment detail")
def get_appointment(request, id: int, query: NoQuery = NO_VALUE):
    return render(AppointmentOut, fetch(M.Appointment, request, id))


@router.patch("/appointments/{id}", response=AppointmentItem, summary="Edit an appointment")
def update_appointment(request, id: int, payload: AppointmentPatch, query: NoQuery = NO_VALUE):
    obj = fetch(M.Appointment, request, id)
    data = payload.model_dump(exclude_unset=True)
    if "at" in data or "on" in data:
        appointment_start(data)
    apply_practitioner(request, obj, data)
    for field, value in data.items():
        setattr(obj, field, value)
    commit_and_audit(request, obj, "update", "records.Appointment")
    return render(AppointmentOut, obj, day_warning(request, obj))


@router.delete("/appointments/{id}", response={204: None}, summary="Delete an appointment")
def delete_appointment(request, id: int, query: NoQuery = NO_VALUE):
    return remove(fetch(M.Appointment, request, id), request, "records.Appointment")
