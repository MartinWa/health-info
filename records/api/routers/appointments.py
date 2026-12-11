"""Appointments: client rows are planned, and the status is the practitioner's to set."""

from ninja import Router

from records import models as M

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
    practitioner_for,
    remove,
    render,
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
    practitioner = practitioner_for(request, data.pop("practitioner_id"))
    obj = create_and_audit(
        M.Appointment,
        request,
        data,
        status="planned",
        practitioner=practitioner,
        key=idempotency_key,
    )
    return created(request, render(AppointmentOut, obj), getattr(obj, "replayed", False))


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
    return render(AppointmentOut, obj)


@router.delete("/appointments/{id}", response={204: None}, summary="Delete an appointment")
def delete_appointment(request, id: int, query: NoQuery = NO_VALUE):
    return remove(fetch(M.Appointment, request, id), request, "records.Appointment")
