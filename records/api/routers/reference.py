"""Reference data the UI authors and the API only reads: five GET-only collections."""

from ninja import Router

from records import models as M

from ..queries import handle_list
from ..schemas import (
    AllergyOut,
    LabOut,
    MedicationOut,
    Page,
    PractitionerOut,
    VaccinationOut,
)

router = Router()


@router.get("/allergies", response=Page[AllergyOut])
def list_allergies(request, limit: int = 50, offset: int = 0):
    return handle_list(request, M.Allergy, AllergyOut, limit, offset)


@router.get("/medications", response=Page[MedicationOut])
def list_medications(request, limit: int = 50, offset: int = 0):
    return handle_list(request, M.Medication, MedicationOut, limit, offset)


@router.get("/labs", response=Page[LabOut])
def list_labs(request, limit: int = 50, offset: int = 0):
    return handle_list(request, M.Lab, LabOut, limit, offset, "collected_at")


@router.get("/vaccinations", response=Page[VaccinationOut])
def list_vaccinations(request, limit: int = 50, offset: int = 0):
    return handle_list(request, M.Vaccination, VaccinationOut, limit, offset)


@router.get("/practitioners", response=Page[PractitionerOut])
def list_practitioners(request, limit: int = 50, offset: int = 0):
    return handle_list(request, M.Practitioner, PractitionerOut, limit, offset)
