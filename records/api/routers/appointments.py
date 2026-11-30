"""Appointments: client rows are planned, and the status is the practitioner's to set."""

from django.http import HttpResponse
from ninja import Router

from records import models as M

from ..queries import (
    apply_practitioner,
    audit,
    commit,
    created,
    fetch,
    handle_list,
    new_object,
    practitioner_for,
    render,
)
from ..schemas import AppointmentIn, AppointmentItem, AppointmentOut, AppointmentPatch, Page

router = Router()


@router.get("/appointments", response=Page[AppointmentOut])
def list_appointments(request, limit: int = 50, offset: int = 0):
    return handle_list(request, M.Appointment, AppointmentOut, limit, offset, "at")


@router.post("/appointments", response={201: AppointmentItem})
def create_appointment(request, payload: AppointmentIn):
    data = payload.model_dump()
    practitioner = practitioner_for(request, data.pop("practitioner_id"))
    obj = new_object(M.Appointment, request, data, status="planned")
    obj.practitioner = practitioner
    commit(obj)
    audit(request, "create", "records.Appointment", obj.pk)
    return created(request, render(AppointmentOut, obj))


@router.get("/appointments/{id}", response=AppointmentItem)
def get_appointment(request, id: int):
    return render(AppointmentOut, fetch(M.Appointment, request, id))


@router.patch("/appointments/{id}", response=AppointmentItem)
def update_appointment(request, id: int, payload: AppointmentPatch):
    obj = fetch(M.Appointment, request, id)
    data = payload.model_dump(exclude_unset=True)
    apply_practitioner(request, obj, data)
    for field, value in data.items():
        setattr(obj, field, value)
    commit(obj)
    audit(request, "update", "records.Appointment", obj.pk)
    return render(AppointmentOut, obj)


@router.delete("/appointments/{id}", response={204: None})
def delete_appointment(request, id: int):
    fetch(M.Appointment, request, id).delete()
    audit(request, "delete", "records.Appointment", id)
    return HttpResponse(status=204)
