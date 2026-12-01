"""Reference data the UI authors and the API only reads: five GET-only collections."""

from ninja import Router

from records import models as M

from ..params import LIMIT_QUERY, OFFSET_QUERY, IntParam, sort_query
from ..queries import collection
from ..schemas import (
    AllergyOut,
    LabOut,
    MedicationOut,
    Page,
    PractitionerOut,
    VaccinationOut,
)

ALLERGY_KEYS = ("created_at", "id", "severity", "substance")
MEDICATION_KEYS = ("created_at", "id", "kind", "started", "stopped", "substance")
LAB_KEYS = ("analyte", "collected_at", "created_at", "id", "panel")
VACCINATION_KEYS = ("at", "created_at", "id", "vaccine")
PRACTITIONER_KEYS = ("created_at", "id", "name")

router = Router()


@router.get("/allergies", response=Page[AllergyOut], summary="List allergies")
def list_allergies(
    request,
    sort: str | None = sort_query(ALLERGY_KEYS, "id"),
    limit: IntParam = LIMIT_QUERY,
    offset: IntParam = OFFSET_QUERY,
):
    return collection(
        request, M.Allergy, AllergyOut, limit=limit, offset=offset, sort=sort, keys=ALLERGY_KEYS
    )


@router.get("/medications", response=Page[MedicationOut], summary="List medications")
def list_medications(
    request,
    sort: str | None = sort_query(MEDICATION_KEYS, "id"),
    limit: IntParam = LIMIT_QUERY,
    offset: IntParam = OFFSET_QUERY,
):
    return collection(
        request,
        M.Medication,
        MedicationOut,
        limit=limit,
        offset=offset,
        sort=sort,
        keys=MEDICATION_KEYS,
    )


@router.get("/labs", response=Page[LabOut], summary="List lab results")
def list_labs(
    request,
    sort: str | None = sort_query(LAB_KEYS, "id"),
    limit: IntParam = LIMIT_QUERY,
    offset: IntParam = OFFSET_QUERY,
):
    return collection(request, M.Lab, LabOut, limit=limit, offset=offset, sort=sort, keys=LAB_KEYS)


@router.get("/vaccinations", response=Page[VaccinationOut], summary="List vaccinations")
def list_vaccinations(
    request,
    sort: str | None = sort_query(VACCINATION_KEYS, "id"),
    limit: IntParam = LIMIT_QUERY,
    offset: IntParam = OFFSET_QUERY,
):
    return collection(
        request,
        M.Vaccination,
        VaccinationOut,
        limit=limit,
        offset=offset,
        sort=sort,
        keys=VACCINATION_KEYS,
    )


@router.get("/practitioners", response=Page[PractitionerOut], summary="List practitioners")
def list_practitioners(
    request,
    sort: str | None = sort_query(PRACTITIONER_KEYS, "id"),
    limit: IntParam = LIMIT_QUERY,
    offset: IntParam = OFFSET_QUERY,
):
    return collection(
        request,
        M.Practitioner,
        PractitionerOut,
        limit=limit,
        offset=offset,
        sort=sort,
        keys=PRACTITIONER_KEYS,
    )
