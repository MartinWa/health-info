"""Reference data: practitioners are read-only, the transcribed collections are written."""

from ninja import Router

from records import models as M
from records import registries as R

from ..params import (
    END_QUERY,
    IDEMPOTENCY_QUERY,
    LIMIT_QUERY,
    NO_VALUE,
    OFFSET_QUERY,
    START_QUERY,
    FilterParam,
    IntParam,
    NoQuery,
    OptDateParam,
    StrictQuery,
    sort_query,
)
from ..queries import (
    apply_client_edit,
    apply_practitioner,
    collection,
    commit_and_audit,
    create_and_audit,
    created,
    fetch,
    practitioner_for,
    remove,
    render,
    user_of,
)
from ..schemas import (
    AllergyIn,
    AllergyItem,
    AllergyOut,
    AllergyPatch,
    LabIn,
    LabItem,
    LabOut,
    LabPatch,
    MedicationIn,
    MedicationItem,
    MedicationOut,
    MedicationPatch,
    Page,
    PractitionerItem,
    PractitionerOut,
    VaccinationIn,
    VaccinationItem,
    VaccinationOut,
    VaccinationPatch,
)

ALLERGY_KEYS = ("created_at", "id", "severity", "substance")
MEDICATION_KEYS = ("created_at", "id", "kind", "started", "stopped", "substance")
LAB_KEYS = ("analyte", "collected_at", "created_at", "id", "panel")
ANALYTE_QUERY = StrictQuery(
    None,
    description=(
        "An analyte name or code, matched without case. Its whole family answers, so `alat`, "
        "`P-ALAT`, `S-ALAT` and `P—ALAT` all return the same rows."
    ),
)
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


@router.get("/allergies/{id}", response=AllergyItem, summary="Allergy detail")
def get_allergy(request, id: int, query: NoQuery = NO_VALUE):
    return render(AllergyOut, fetch(M.Allergy, request, id))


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


@router.get("/medications/{id}", response=MedicationItem, summary="Medication detail")
def get_medication(request, id: int, query: NoQuery = NO_VALUE):
    return render(MedicationOut, fetch(M.Medication, request, id))


@router.get("/labs", response=Page[LabOut], summary="List lab results")
def list_labs(
    request,
    sort: str | None = sort_query(LAB_KEYS, "id"),
    limit: IntParam = LIMIT_QUERY,
    offset: IntParam = OFFSET_QUERY,
    analyte: FilterParam = ANALYTE_QUERY,
    start: OptDateParam = START_QUERY,
    end: OptDateParam = END_QUERY,
):
    narrow = None
    if analyte:
        stored = (
            M.Lab._default_manager.filter(user=user_of(request))
            .values_list("analyte_code", flat=True)
            .distinct()
        )
        narrow = {"analyte_code__in": R.family_codes(analyte, stored)}
    window = (
        {"start": start, "end": end, "date_field": "collected_at"}
        if start is not None or end is not None
        else {}
    )
    return collection(
        request,
        M.Lab,
        LabOut,
        limit=limit,
        offset=offset,
        sort=sort,
        keys=LAB_KEYS,
        narrow=narrow,
        **window,
    )


@router.get("/labs/{id}", response=LabItem, summary="Lab result detail")
def get_lab(request, id: int, query: NoQuery = NO_VALUE):
    return render(LabOut, fetch(M.Lab, request, id))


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


@router.get("/vaccinations/{id}", response=VaccinationItem, summary="Vaccination detail")
def get_vaccination(request, id: int, query: NoQuery = NO_VALUE):
    return render(VaccinationOut, fetch(M.Vaccination, request, id))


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


@router.get("/practitioners/{id}", response=PractitionerItem, summary="Practitioner detail")
def get_practitioner(request, id: int, query: NoQuery = NO_VALUE):
    return render(PractitionerOut, fetch(M.Practitioner, request, id))


@router.post(
    "/allergies", response={200: AllergyItem, 201: AllergyItem}, summary="Create an allergy"
)
def create_allergy(
    request,
    payload: AllergyIn,
    idempotency_key: str = IDEMPOTENCY_QUERY,
    query: NoQuery = NO_VALUE,
):
    obj = create_and_audit(
        M.Allergy,
        request,
        payload.model_dump(),
        verification_status="unconfirmed",
        key=idempotency_key,
    )
    return created(request, render(AllergyOut, obj), getattr(obj, "replayed", False))


@router.patch("/allergies/{id}", response=AllergyItem, summary="Edit an allergy")
def update_allergy(request, id: int, payload: AllergyPatch, query: NoQuery = NO_VALUE):
    obj = fetch(M.Allergy, request, id)
    changed = apply_client_edit(obj, payload.model_dump(exclude_unset=True))
    commit_and_audit(
        request, obj, "update", "records.Allergy", {"client": True} if changed else None
    )
    return render(AllergyOut, obj)


@router.delete("/allergies/{id}", response={204: None}, summary="Delete an allergy")
def delete_allergy(request, id: int, query: NoQuery = NO_VALUE):
    return remove(fetch(M.Allergy, request, id), request, "records.Allergy")


@router.post(
    "/medications", response={200: MedicationItem, 201: MedicationItem}, summary="Create a course"
)
def create_medication(
    request,
    payload: MedicationIn,
    idempotency_key: str = IDEMPOTENCY_QUERY,
    query: NoQuery = NO_VALUE,
):
    data = payload.model_dump()
    data["schedule"] = data["schedule"] or {}
    practitioner = practitioner_for(request, data.pop("practitioner_id"))
    obj = create_and_audit(
        M.Medication,
        request,
        data,
        verification_status="unconfirmed",
        practitioner=practitioner,
        key=idempotency_key,
    )
    return created(request, render(MedicationOut, obj), getattr(obj, "replayed", False))


@router.patch("/medications/{id}", response=MedicationItem, summary="Edit a course")
def update_medication(request, id: int, payload: MedicationPatch, query: NoQuery = NO_VALUE):
    obj = fetch(M.Medication, request, id)
    data = payload.model_dump(exclude_unset=True)
    if "schedule" in data:
        data["schedule"] = data["schedule"] or {}
    moved = apply_practitioner(request, obj, data)
    changed = apply_client_edit(obj, data) or moved
    commit_and_audit(
        request, obj, "update", "records.Medication", {"client": True} if changed else None
    )
    return render(MedicationOut, obj)


@router.delete("/medications/{id}", response={204: None}, summary="Delete a course")
def delete_medication(request, id: int, query: NoQuery = NO_VALUE):
    return remove(fetch(M.Medication, request, id), request, "records.Medication")


@router.post(
    "/vaccinations",
    response={200: VaccinationItem, 201: VaccinationItem},
    summary="Create a vaccination",
)
def create_vaccination(
    request,
    payload: VaccinationIn,
    idempotency_key: str = IDEMPOTENCY_QUERY,
    query: NoQuery = NO_VALUE,
):
    obj = create_and_audit(
        M.Vaccination,
        request,
        payload.model_dump(),
        verification_status="unconfirmed",
        key=idempotency_key,
    )
    return created(request, render(VaccinationOut, obj), getattr(obj, "replayed", False))


@router.patch("/vaccinations/{id}", response=VaccinationItem, summary="Edit a vaccination")
def update_vaccination(request, id: int, payload: VaccinationPatch, query: NoQuery = NO_VALUE):
    obj = fetch(M.Vaccination, request, id)
    changed = apply_client_edit(obj, payload.model_dump(exclude_unset=True))
    commit_and_audit(
        request, obj, "update", "records.Vaccination", {"client": True} if changed else None
    )
    return render(VaccinationOut, obj)


@router.delete("/vaccinations/{id}", response={204: None}, summary="Delete a vaccination")
def delete_vaccination(request, id: int, query: NoQuery = NO_VALUE):
    return remove(fetch(M.Vaccination, request, id), request, "records.Vaccination")


@router.post("/labs", response={200: LabItem, 201: LabItem}, summary="Create a lab result")
def create_lab(
    request,
    payload: LabIn,
    idempotency_key: str = IDEMPOTENCY_QUERY,
    query: NoQuery = NO_VALUE,
):
    obj = create_and_audit(M.Lab, request, payload.model_dump(), key=idempotency_key)
    return created(request, render(LabOut, obj), getattr(obj, "replayed", False))


@router.patch("/labs/{id}", response=LabItem, summary="Edit a lab result")
def update_lab(request, id: int, payload: LabPatch, query: NoQuery = NO_VALUE):
    obj = fetch(M.Lab, request, id)
    changed = apply_client_edit(obj, payload.model_dump(exclude_unset=True))
    commit_and_audit(request, obj, "update", "records.Lab", {"client": True} if changed else None)
    return render(LabOut, obj)


@router.delete("/labs/{id}", response={204: None}, summary="Delete a lab result")
def delete_lab(request, id: int, query: NoQuery = NO_VALUE):
    return remove(fetch(M.Lab, request, id), request, "records.Lab")
