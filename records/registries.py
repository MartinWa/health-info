"""Registry constants: metrics, enums and validators shared by forms, views and importer.

Codes are append-only. A stored code that no longer resolves is a bug, and
`tests/test_registry.py` proves every value used here still resolves. Anything not listed
is free text with a length cap, never an enum.
"""

import hashlib
import json
import math
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy

COURSE_OVERLAP = gettext_lazy(
    "Another course of this substance overlaps; close the current course the day before the new "
    "one starts."
)

# Codes whose Django message interpolates the refused value; the API and the UI swap in the
# text instead, so a value never comes back in an error.
SAFE_MESSAGES = {
    "invalid_choice": "Unknown value.",
    "invalid": "Invalid value.",
    "ambiguous_timezone": "That time does not exist in the account time zone, or occurs twice.",
}


def choices(values):
    """(code, label) pairs, so one tuple feeds models, forms and templates."""
    return [(value, value.replace("_", " ").capitalize()) for value in values]


def _check_member(value, allowed, label):
    if value not in allowed:
        raise ValidationError(f"Unknown {label}.")
    return value


# --- Enums (Appendix A.9) -------------------------------------------------------------
SEX_AT_BIRTH = ("female", "male", "other", "unknown")
UNIT_SYSTEM = ("metric", "imperial")
URBAN_RURAL = ("urban", "suburban", "rural", "unknown")
GYM_ACCESS = ("none", "home", "limited", "full")
WORK_PATTERN = ("day", "shift", "remote", "mixed", "none", "unknown")
WORK_LOAD = ("light", "moderate", "heavy", "unknown")
TOBACCO = ("never", "former", "current")
ALCOHOL = ("never", "occasional", "weekly", "daily")
COOKING_FACILITIES = ("full", "basic", "none")
EVENT_KIND = ("travel", "illness", "work_crunch", "break", "other")
DATE_PRECISION = ("year", "month", "day")
GOAL_DIRECTION = ("decrease", "increase", "maintain")
GOAL_STATUS = ("active", "achieved", "abandoned", "paused")
CONDITION_STATUS = ("active", "managed", "resolved", "in_remission")
VERIFICATION_STATUS = ("unconfirmed", "suspected", "confirmed", "refuted")
TAKEN_AS_TRUE = frozenset(code for code in VERIFICATION_STATUS if code != "refuted")
SEVERITY = ("mild", "moderate", "severe")
INJURY_STATUS = ("active", "recovering", "resolved")
LIMIT_KIND = ("avoid", "caution")
ALLERGY_TYPE = ("allergy", "intolerance")
ALLERGY_SEVERITY = ("mild", "moderate", "severe", "anaphylaxis")
ALLERGY_CRITICALITY = ("low", "high", "unable_to_assess")
MEDICATION_KIND = ("medication", "supplement")
# The fields each schedule shape adds to the two keys they all carry. The API document builds
# its shapes from this table, so a tag added here is published with it, never refused as
# `union_tag_invalid`.
SCHEDULE_SHAPES = {
    "daily": (),
    "interval": ("every_days",),
    "weekly": ("days_of_week",),
    "cycle": ("on_days", "off_days"),
    "prn": ("max_per_day",),
}
SCHEDULE_TYPE = tuple(SCHEDULE_SHAPES)
# The bounds each shape accepts, shared by the enforcer below and the API's own document.
INTERVAL_DAYS = (1, 365)
WEEKDAYS = (1, 7)
CYCLE_ON_DAYS = (1, 365)
CYCLE_OFF_DAYS = (0, 365)
PRN_PER_DAY = (1, 24)
WITH_FOOD = ("no_requirement", "with", "without")
DOSE_STATUS = ("taken", "skipped")
SYMPTOM_INTERFERENCE = ("none", "mild", "moderate", "severe")
POSTURE = ("sitting", "standing", "lying")
SIDE = ("left", "right")
BODY_SIDE = ("left", "right", "both", "na")
VACCINATION_STATUS = ("completed", "declined", "entered_in_error")
APPOINTMENT_STATUS = ("planned", "attended", "missed", "cancelled")
SOURCE = ("owner", "client", "import", "device")
DOMAIN_STATE = ("unknown", "none", "present")
MEMORY_KIND = (
    "fact",
    "preference",
    "observation",
    "episode",
    "goal_progress",
    "correction",
    "follow_up",
)
MEMORY_STATUS = ("active", "superseded", "done")
PROPOSAL_STATUS = ("pending", "applied", "dismissed")

DOMAINS = (
    "identity",
    "environment",
    "goals",
    "program",
    "conditions",
    "injuries",
    "allergies",
    "medications",
    "measurements",
    "symptoms",
    "checkins",
    "labs",
    "vaccinations",
    "appointments",
    "notes",
    "memory",
)

# identity and environment are singletons the UI edits in place, and the programmes list
# carries no state control, so none of the three can be answered with "none".
NONE_ELIGIBLE = frozenset(DOMAINS) - {"identity", "environment", "program"}

SWITCHABLE = frozenset(NONE_ELIGIBLE)

NAV_GROUPS = (
    (
        "Entries",
        (
            ("Log something", "records:quick", None),
            ("Log a dose", "records:quick_dose", "medications"),
            ("Timeline", "records:timeline", None),
            ("Symptoms", "records:symptoms_list", "symptoms"),
            ("Check-ins", "records:checkins_list", "checkins"),
            ("Notes", "records:notes_list", "notes"),
            ("Events", "records:events_list", None),
            ("Measurements", "records:measurements_list", "measurements"),
            ("Labs", "records:labs_list", "labs"),
        ),
    ),
    (
        "Health",
        (
            ("Conditions", "records:conditions_list", "conditions"),
            ("Injuries", "records:injuries_list", "injuries"),
            ("Allergies", "records:allergies_list", "allergies"),
            ("Vaccinations", "records:vaccinations_list", "vaccinations"),
            ("Medication courses", "records:medications_list", "medications"),
            ("Regimen", "records:regimen", "medications"),
            ("Appointments", "records:appointments_list", "appointments"),
            ("Practitioners", "records:practitioners_list", None),
        ),
    ),
    (
        "Plans",
        (
            ("Goals", "records:goals_list", "goals"),
            ("Programmes", "records:programs_list", None),
        ),
    ),
    (
        "Manage",
        (
            ("Search", "records:search", None),
            ("Memory", "records:memory_list", "memory"),
            ("Proposals", "records:proposals", None),
            ("Audit", "records:audit", None),
        ),
    ),
)

ROUTES = (
    "oral",
    "sublingual",
    "subcutaneous",
    "intramuscular",
    "intravenous",
    "topical",
    "transdermal",
    "inhaled",
    "nasal",
    "ophthalmic",
    "rectal",
    "vaginal",
    "other",
)

# --- A.3 Equipment ---------------------------------------------------------------------
EQUIPMENT = (
    "barbell",
    "rack",
    "bench",
    "dumbbells",
    "kettlebells",
    "machines",
    "cables",
    "pullup_bar",
    "bands",
    "bodyweight",
    "cardio_machine",
    "rower",
    "cycle",
    "treadmill",
    "pool",
    "sled",
    "medicine_ball",
    "rings",
)

# --- A.4 Workout types: open list, never rejected --------------------------------------
WORKOUT_TYPES = (
    "strength_training",
    "powerlifting",
    "bodybuilding",
    "crossfit",
    "hiit",
    "running",
    "walking",
    "hiking",
    "cycling",
    "swimming",
    "rowing",
    "elliptical",
    "stair_climbing",
    "yoga",
    "pilates",
    "mobility",
    "stretching",
    "climbing",
    "skiing",
    "tennis",
    "football",
    "basketball",
    "martial_arts",
    "golf",
    "dancing",
    "other",
)

# --- A.5 Movement patterns -------------------------------------------------------------
MOVEMENT_PATTERNS = (
    "squat",
    "hinge",
    "lunge",
    "push",
    "pull",
    "overhead",
    "carry",
    "knee_flexion",
    "spinal_load",
    "grip",
    "rotation",
    "impact",
    "conditioning",
)

# --- A.6 Body areas --------------------------------------------------------------------
BODY_AREAS = (
    "head",
    "neck",
    "shoulder",
    "elbow",
    "wrist",
    "hand",
    "chest",
    "ribs",
    "mid_back",
    "low_back",
    "abdomen",
    "hip",
    "groin",
    "quad",
    "hamstring",
    "knee",
    "shin",
    "calf",
    "ankle",
    "foot",
    "skin",
    "other",
)

# --- A.7 Units -------------------------------------------------------------------------
STRENGTH_UNITS = (
    "ug",
    "mg",
    "g",
    "mL",
    "[IU]",
    "{tablet}",
    "{dose}",
    "{puff}",
    "{spray}",
    "{patch}",
)
UNIT_DISPLAY = {
    "ug": "µg",
    "mg": "mg",
    "g": "g",
    "mL": "ml",
    "mm[Hg]": "mmHg",
    "[IU]": "IU",
    "{tablet}": "tablet",
    "{dose}": "dose",
    "{puff}": "puff",
    "{spray}": "spray",
    "{patch}": "patch",
}
UNIT_ALIASES = {
    "µg": "ug",
    "mcg": "ug",
    "ug": "ug",
    "mg": "mg",
    "g": "g",
    "ml": "mL",
    "mL": "mL",
    "iu": "[IU]",
    "[iu]": "[IU]",
    "[IU]": "[IU]",
    "tablet": "{tablet}",
    "dose": "{dose}",
    "puff": "{puff}",
    "spray": "{spray}",
    "patch": "{patch}",
}

# --- A.10 Check-in anchors -------------------------------------------------------------
CHECKIN_FIELDS = ("energy", "mood", "hunger", "soreness", "sleep_quality", "stress")
CHECKIN_ANCHORS = {
    "energy": ("drained", "plenty"),
    "mood": ("low", "good"),
    "hunger": ("none", "ravenous"),
    "soreness": ("none", "severe"),
    "sleep_quality": ("bad", "good"),
    "stress": ("calm", "high"),
}
SYMPTOM_SEVERITY_MAX = 10

OPEN_LISTS = frozenset({"WORKOUT_TYPES"})


def published_enums():
    """Every module-level tuple of codes except the open ones, by name: the published policy."""
    return {
        name: list(value)
        for name, value in globals().items()
        if isinstance(value, tuple)
        and value
        and name not in OPEN_LISTS
        and all(isinstance(code, str) for code in value)
    }


def canonical_unit(value):
    """Accept the printed form and return the canonical UCUM spelling."""
    text = (value or "").strip()
    if text in UNIT_ALIASES:
        return UNIT_ALIASES[text]
    if text in UNIT_DISPLAY:
        return text
    raise ValidationError("Unknown unit.")


# A lab prints its own unit column, so a spelling is folded but an unknown one is kept.
LAB_UNIT_ALIASES = {
    "0": "",
    "10E12/L": "10^12/L",
    "10E9/L": "10^9/L",
    "mE/L": "mIU/L",
    "mL/min/1,73m²": "mL/min/1.73m²",
    "LITER": "L",
    "kvot": "ratio",
    "arb enh": "arb. units",
}


def canonical_lab_unit(value):
    """The folded spelling of a lab's unit, or the one it printed."""
    text = (value or "").strip()
    return LAB_UNIT_ALIASES.get(text, text)


LAB_ANALYTES = {
    "(B)Erc-MCH": "Erc(B)-MCH",
    "(B)Erc-MCHC": "Erc(B)-MCHC",
    "(B)Erc-MCV": "Erc(B)-MCV",
    "B-AnjGap ABL/PNA": "B-AnjGap ABL/PNA",
    "B-BE(St) ABL/PNA": "B-BE(St) ABL/PNA",
    "B-Basofila": "B-Basofila",
    "B-Bilirubin ABL/PNA": "B-Bilirubin ABL/PNA",
    "B-Ca.fri ABL/PNA": "B-Ca.fri ABL/PNA",
    "B-EVE": "B-EVF",
    "B-EVF": "B-EVF",
    "B-Eosinofila": "B-Eosinofila",
    "B-Erytrocyter": "B-Erytrocyter",
    "B-Fosinofila": "B-Eosinofila",
    "B-Frytrocyter": "B-Erytrocyter",
    "B-Glukos ABL/PNA": "B-Glukos ABL/PNA",
    "B-Hb": "B-Hemoglobin",
    "B-Hb ABL/PNA": "B-Hb ABL/PNA",
    "B-HbA1c (IFCC)": "B-HbA1c (IFCC)",
    "B-HbA1c(IFCC)": "B-HbA1c (IFCC)",
    "B-Hemoglobin": "B-Hemoglobin",
    "B-Hemoglobin (Hb)": "B-Hemoglobin",
    "B-Hemoglobin(Hb)": "B-Hemoglobin",
    "B-Kalium ABL/PNA": "B-Kalium ABL/PNA",
    "B-Laktat ABL/PNA": "B-Laktat ABL/PNA",
    "B-Leukocyter": "B-Leukocyter",
    "B-Lymfocyter": "B-Lymfocyter",
    "B-MCV": "Erc(B)-MCV",
    "B-Monocyter": "B-Monocyter",
    "B-Natrium ABL/PNA": "B-Natrium ABL/PNA",
    "B-Neutrofila": "B-Neutrofila granulocyter",
    "B-Neutrofila granulocyter": "B-Neutrofila granulocyter",
    "B-Neutrofilagranulocyter": "B-Neutrofila granulocyter",
    "B-SR": "B-SR",
    "B-SR (EDTA)": "B-SR",
    "B-St.bik ABL/PNA": "B-St.bik ABL/PNA",
    "B-Trombocyter": "B-Trombocyter",
    "B-pCO2 ABL/PNA": "B-pCO2 ABL/PNA",
    "B-pH ABL/PNA": "B-pH ABL/PNA",
    "B-pO2 ABL/PNA": "B-pO2 ABL/PNA",
    "B-sO2 ABL/PNA": "B-sO2 ABL/PNA",
    "B—EVF": "B-EVF",
    "B—Erytrocyter": "B-Erytrocyter",
    "B—HbA1c (IFCC)": "B-HbA1c (IFCC)",
    "B—HbA1c(IFCC)": "B-HbA1c (IFCC)",
    "B—Hemoglobin (Hb)": "B-Hemoglobin",
    "B—Leukocyter": "B-Leukocyter",
    "B—MCV": "Erc(B)-MCV",
    "B—Neutrofila granulocyter": "B-Neutrofila granulocyter",
    "B—SR": "B-SR",
    "B—Trombocyter": "B-Trombocyter",
    "Erc(B)-MCH": "Erc(B)-MCH",
    "Erc(B)-MCHC": "Erc(B)-MCHC",
    "Erc(B)-MCV": "Erc(B)-MCV",
    "Erc(B)MCH": "Erc(B)-MCH",
    "Erc(B)—MCH": "Erc(B)-MCH",
    "F-Hb": "F-Hb",
    "F-Hb, humanspecifikt, prov 1": "F-Hb",
    "FEV1": "FEV1",
    "FEV1/FEV6 ratio": "FEV1/FEV6 ratio",
    "FEV6": "FEV6",
    "P(fPt)-Iriglycerider": "P(fPt)-Triglycerider",
    "P(fPt)-LDL-kolesterol": "P(fPt)-LDL-kolesterol",
    "P(fPt)-Triglycerider": "P(fPt)-Triglycerider",
    "P(fPt)LDL-kolesterol": "P(fPt)-LDL-kolesterol",
    "P(fPt)—LDL-kolesterol": "P(fPt)-LDL-kolesterol",
    "P(fPt)—Triglycerider": "P(fPt)-Triglycerider",
    "P-ALAT": "P-ALAT",
    "P-ALP": "P-ALP",
    "P-ALP(Alkaliskt fosfatas)": "P-ALP",
    "P-ASAT": "P-ASAT",
    "P-CCP-ak (IgG)": "P-CCP-ak (IgG)",
    "P-CRP": "P-CRP",
    "P-Glukos": "P-Glukos",
    "P-HDL-kolesterol": "P-HDL-kolesterol",
    "P-Kalium": "P-Kalium",
    "P-Kolesterol": "P-Kolesterol",
    "P-Kreatinin": "P-Kreatinin",
    "P-Kreatinin(enz)": "P-Kreatinin",
    "P-LDL/HDL-kolesterol": "P-LDL/HDL-kolesterol",
    "P-LDL/HDL-kvot": "P-LDL/HDL-kvot",
    "P-Natrium": "P-Natrium",
    "P-Pankreasamylas": "P-Pankreasamylas",
    "P-Triglycerider": "P-Triglycerider",
    "P-Urat": "P-Urat",
    "P-non-HDL-kolesterol": "P-non-HDL-kolesterol",
    "PALAT": "P-ALAT",
    "PALP(Alkaliskt fosfatas)": "P-ALP",
    "PTA 3000-4000-6000 left": "PTA 3000-4000-6000 left",
    "PTA 3000-4000-6000 right": "PTA 3000-4000-6000 right",
    "PTA 500-1000-2000 left": "PTA 500-1000-2000 left",
    "PTA 500-1000-2000 right": "PTA 500-1000-2000 right",
    "Pt-eGFR(Krea)relativ": "Pt-eGFR(Krea)relativ",
    "Pt-eGFR(krea) relativ": "Pt-eGFR(Krea)relativ",
    "Pt-eGFR(krea)relativ": "Pt-eGFR(Krea)relativ",
    "P—ALAT": "P-ALAT",
    "P—ALP(Alkaliskt fosfatas)": "P-ALP",
    "P—ASAT": "P-ASAT",
    "P—CCP-ak (IgG)": "P-CCP-ak (IgG)",
    "P—CRP": "P-CRP",
    "P—HDL-kolesterol": "P-HDL-kolesterol",
    "P—Kalium": "P-Kalium",
    "P—Kolesterol": "P-Kolesterol",
    "P—Kreatinin (enz)": "P-Kreatinin",
    "P—Kreatinin(enz)": "P-Kreatinin",
    "P—LDL/HDL-kolesterol": "P-LDL/HDL-kolesterol",
    "P—Natrium": "P-Natrium",
    "P—Pankreasamylas": "P-Pankreasamylas",
    "P—Urat": "P-Urat",
    "P—non-HDL-kolesterol": "P-non-HDL-kolesterol",
    "S-ALAT": "S-ALAT",
    "S-ALP": "S-ALP",
    "S-ALP, Alkalisk fosfatas": "S-ALP",
    "S-Albumin": "S-Albumin",
    "S-CRP": "S-CRP",
    "S-Calcium": "S-Calcium",
    "S-Ferritin": "S-Ferritin",
    "S-HDL-kolesterol": "S-HDL-kolesterol",
    "S-ISH": "S-TSH",
    "S-Kalium": "S-Kalium",
    "S-Kolesterol": "S-Kolesterol",
    "S-Kreatinin": "S-Kreatinin",
    "S-LDL kolesterol": "S-LDL-kolesterol",
    "S-LDL-Kolesterol": "S-LDL-kolesterol",
    "S-LDL-kolesterol": "S-LDL-kolesterol",
    "S-LDL/HDL-kvot": "S-LDL/HDL-kvot",
    "S-Natrium": "S-Natrium",
    "S-PSA": "S-PSA",
    "S-PSA, totalt": "S-PSA",
    "S-TSH": "S-TSH",
    "S-TSH, tyreotropin": "S-TSH",
    "S-gamma-GT": "S-gamma-GT",
    "S-non-HDL-kolesterol": "S-non-HDL-kolesterol",
    "U-Acetoacetat (PNA)": "U-Acetoacetat (PNA)",
    "U-Acetoacetat (remsa)": "U-Acetoacetat (remsa)",
    "U-Acetoacetat(PNA)": "U-Acetoacetat (PNA)",
    "U-Acetoacetat(remsa)": "U-Acetoacetat (remsa)",
    "U-Albumin": "U-Albumin",
    "U-Albumin (PNA)": "U-Albumin (PNA)",
    "U-Albumin (remsa)": "U-Albumin (remsa)",
    "U-Albumin, remsa": "U-Albumin (remsa)",
    "U-Albumin.remsa": "U-Albumin (remsa)",
    "U-Albumin/Krea": "U-Albumin/Krea",
    "U-Bakt, nitrit (PNA)": "U-Bakterie, nitrit (PNA)",
    "U-Bakterie, nitrit (PNA)": "U-Bakterie, nitrit (PNA)",
    "U-Bakterie, nitrit (remsa)": "U-Nitrit (remsa)",
    "U-Bakterie,nitrit(remsa)": "U-Nitrit (remsa)",
    "U-Blod": "U-Blod (remsa)",
    "U-Blod (remsa)": "U-Blod (remsa)",
    "U-Blod, remsa": "U-Blod (remsa)",
    "U-Blod,remsa": "U-Blod (remsa)",
    "U-Erytrocyter (PNA)": "U-Erytrocyter (PNA)",
    "U-Glukos": "U-Glukos (remsa)",
    "U-Glukos (PNA)": "U-Glukos (PNA)",
    "U-Glukos (remsa)": "U-Glukos (remsa)",
    "U-Hb (remsa)": "U-Blod (remsa)",
    "U-Ketoner": "U-Ketoner",
    "U-Kreatinin": "U-Kreatinin",
    "U-LPK (remsa)": "U-Leukocyter (remsa)",
    "U-Leuko": "U-Leukocyter (remsa)",
    "U-Leukocyter (PNA)": "U-Leukocyter (PNA)",
    "U-Leukocyter (remsa)": "U-Leukocyter (remsa)",
    "U-Leukocyter, remsa": "U-Leukocyter (remsa)",
    "U-Leukocyter,remsa": "U-Leukocyter (remsa)",
    "U-Nitrit": "U-Nitrit (remsa)",
    "U-Nitrit (remsa)": "U-Nitrit (remsa)",
    "U-Protein": "U-Protein (remsa)",
    "U-Protein (remsa)": "U-Protein (remsa)",
    "U-pH (PNA)": "U-pH (PNA)",
    "U-pH (remsa)": "U-pH (remsa)",
    "U-ph": "U-pH (remsa)",
    "U=Albumin": "U-Albumin",
    "U—Acetoacetat (remsa)": "U-Acetoacetat (remsa)",
    "U—Albumin": "U-Albumin",
    "U—Albumin/Krea": "U-Albumin/Krea",
    "U—Bakterie,nitrit(remsa)": "U-Nitrit (remsa)",
    "U—Glukos (remsa)": "U-Glukos (remsa)",
    "U—Kreatinin": "U-Kreatinin",
    "VB-BE(St)ABL/PNA": "B-BE(St) ABL/PNA",
    "fS-LDL/HDL-kvot": "fS-LDL/HDL-kvot",
    "fS-Triglycerider": "fS-Triglycerider",
    "vB-AnjGap ABL/PNA": "B-AnjGap ABL/PNA",
    "vB-BE(st) ABL/PNA": "B-BE(St) ABL/PNA",
    "vB-Bilirubin ABL/PNA": "B-Bilirubin ABL/PNA",
    "vB-Ca,fri ABL/PNA": "B-Ca.fri ABL/PNA",
    "vB-Ca.friABL/PNA": "B-Ca.fri ABL/PNA",
    "vB-Glukos ABL/PNA": "B-Glukos ABL/PNA",
    "vB-Hb ABL/PNA": "B-Hb ABL/PNA",
    "vB-Kalium ABL/PNA": "B-Kalium ABL/PNA",
    "vB-Laktat ABL/PNA": "B-Laktat ABL/PNA",
    "vB-Natrium ABL/PNA": "B-Natrium ABL/PNA",
    "vB-St.bik ABL/PNA": "B-St.bik ABL/PNA",
    "vB-pCO2 ABL/PNA": "B-pCO2 ABL/PNA",
    "vB-pH ABL/PNA": "B-pH ABL/PNA",
    "vB-pO2 ABL/PNA": "B-pO2 ABL/PNA",
    "vB-sO2 ABL/PNA": "B-sO2 ABL/PNA",
    "yB-AnjGap_ABL/PNA": "B-AnjGap ABL/PNA",
    "yB-BilirubinABL/PNA": "B-Bilirubin ABL/PNA",
    "yB-Glukos ABL/PNA": "B-Glukos ABL/PNA",
    "yB-Hb_ABL/PNA": "B-Hb ABL/PNA",
    "yB-Kalium ABL/PNA": "B-Kalium ABL/PNA",
    "yB-Natrium ABL/PNA": "B-Natrium ABL/PNA",
    "yB-St.bik_ABL/PNA": "B-St.bik ABL/PNA",
    "yB-pCO2ABL/PNA": "B-pCO2 ABL/PNA",
    "yB-pHABL/PNA": "B-pH ABL/PNA",
    "yB-pO2 ABL/PNA": "B-pO2 ABL/PNA",
}

LAB_FAMILIES = {
    "P(fPt)-LDL-kolesterol": "LDL-kolesterol",
    "P(fPt)-Triglycerider": "Triglycerider",
    "P-LDL/HDL-kolesterol": "LDL/HDL-kvot",
}
SPECIMEN_STRIP = ["fS-", "P-", "S-"]

LAB_GROUPS = {
    "Blood gases": (
        "B-AnjGap ABL/PNA",
        "B-BE(St) ABL/PNA",
        "B-Bilirubin ABL/PNA",
        "B-Ca.fri ABL/PNA",
        "B-Glukos ABL/PNA",
        "B-Hb ABL/PNA",
        "B-Kalium ABL/PNA",
        "B-Laktat ABL/PNA",
        "B-Natrium ABL/PNA",
        "B-St.bik ABL/PNA",
        "B-pCO2 ABL/PNA",
        "B-pH ABL/PNA",
        "B-pO2 ABL/PNA",
        "B-sO2 ABL/PNA",
    ),
    "Blood sugar": ("B-HbA1c (IFCC)", "Glukos"),
    "Full blood count": (
        "B-Basofila",
        "B-EVF",
        "B-Eosinofila",
        "B-Erytrocyter",
        "B-Hemoglobin",
        "B-Leukocyter",
        "B-Lymfocyter",
        "B-Monocyter",
        "B-Neutrofila granulocyter",
        "B-Trombocyter",
        "Erc(B)-MCH",
        "Erc(B)-MCHC",
        "Erc(B)-MCV",
    ),
    "Electrolytes": ("Calcium", "Kalium", "Natrium"),
    "Audiometry": (
        "PTA 3000-4000-6000 left",
        "PTA 3000-4000-6000 right",
        "PTA 500-1000-2000 left",
        "PTA 500-1000-2000 right",
    ),
    "Inflammation": ("B-SR", "CRP"),
    "Lipids": (
        "HDL-kolesterol",
        "Kolesterol",
        "LDL-kolesterol",
        "LDL/HDL-kvot",
        "Triglycerider",
        "non-HDL-kolesterol",
    ),
    "Liver function tests": ("ALAT", "ALP", "ASAT", "Albumin", "gamma-GT"),
    "Spirometry": ("FEV1", "FEV1/FEV6 ratio", "FEV6"),
    "Kidney function tests": ("Kreatinin", "Pt-eGFR(Krea)relativ", "Urat"),
    "Proteins": ("CCP-ak (IgG)", "F-Hb", "Ferritin", "PSA", "Pankreasamylas"),
    "Thyroid function tests": ("TSH",),
    "Urinalysis": (
        "U-Acetoacetat (PNA)",
        "U-Acetoacetat (remsa)",
        "U-Albumin",
        "U-Albumin (PNA)",
        "U-Albumin (remsa)",
        "U-Albumin/Krea",
        "U-Bakterie, nitrit (PNA)",
        "U-Blod (remsa)",
        "U-Erytrocyter (PNA)",
        "U-Glukos (PNA)",
        "U-Glukos (remsa)",
        "U-Ketoner",
        "U-Kreatinin",
        "U-Leukocyter (PNA)",
        "U-Leukocyter (remsa)",
        "U-Nitrit (remsa)",
        "U-Protein (remsa)",
        "U-pH (PNA)",
        "U-pH (remsa)",
    ),
}


# The only marks a censored print carries in front of its number: `>90` is the bound 90.
LAB_QUALIFIERS = ("<", ">")


def canonical_analyte(value):
    """The folded code, or the string it printed. Never raises."""
    text = (value or "").strip()
    return LAB_ANALYTES.get(text, text)


def analyte_family(code):
    """The graph key: plasma and serum of one analyte are one series, urine is not.

    Case does not distinguish keys, so `alat`, `p-alat` and `P-ALAT` are one family; the
    returned key keeps the spelling the code carried.
    """
    folded = (code or "").casefold()
    for printed, family in LAB_FAMILIES.items():
        if printed.casefold() == folded:
            return family
    for prefix in SPECIMEN_STRIP:
        if folded.startswith(prefix.casefold()) and len(folded) > len(prefix):
            return code[len(prefix) :]
    return code


def family_codes(value, stored=()):
    """Every code this name or code covers: the table's, the rows' own, and the family itself.

    `stored` is what the account actually wrote, because a printed name the table does not know
    still folds into a family (`S-Triglycerider` is `Triglycerider`) and its rows must answer too.
    The comparison ignores case, so `alat` answers the same rows as `P-ALAT`; the codes returned
    keep their printed spelling.
    """
    family = analyte_family(canonical_analyte(value))
    known = (*LAB_ANALYTES.values(), *stored, value)
    folded = family.casefold()
    covered = {
        code for code in known if analyte_family(canonical_analyte(code)).casefold() == folded
    }
    return sorted(covered | {family})


@dataclass(frozen=True)
class Metric:
    code: str
    display: str
    unit: str
    digits: int
    plausible: tuple | None
    hard: tuple | None
    use: frozenset
    authority: str
    paired: str | None = None
    contexts: tuple = ()


def _metric(code, unit, digits, plausible, hard, use, authority, paired=None, contexts=()):
    return Metric(
        code=code,
        display=code.replace("_", " ").capitalize(),
        unit=unit,
        digits=digits,
        plausible=plausible,
        hard=hard,
        use=frozenset(use),
        authority=authority,
        paired=paired,
        contexts=tuple(contexts),
    )


METRICS = {
    metric.code: metric
    for metric in (
        _metric(
            "body_weight",
            "kg",
            1,
            (30, 400),
            (1, 500),
            ("log", "goal"),
            "external:open_wearables",
            contexts=("fasted",),
        ),
        _metric(
            "waist_cm",
            "cm",
            1,
            (40, 250),
            (10, 300),
            ("log", "goal"),
            "health-info",
            contexts=("fasted",),
        ),
        _metric(
            "blood_pressure",
            "",
            0,
            None,
            None,
            ("panel",),
            "health-info",
            contexts=("posture", "side"),
        ),
        _metric(
            "systolic_bp",
            "mm[Hg]",
            0,
            (50, 260),
            (20, 400),
            ("log",),
            "health-info",
            paired="diastolic_bp",
            contexts=("posture", "side"),
        ),
        _metric(
            "diastolic_bp",
            "mm[Hg]",
            0,
            (20, 160),
            (5, 250),
            ("log",),
            "health-info",
            paired="systolic_bp",
            contexts=("posture", "side"),
        ),
        _metric("pulse", "/min", 0, (25, 250), (10, 350), ("log",), "health-info"),
        _metric(
            "body_fat_pct", "%", 1, (2, 70), (0.5, 85), ("log", "goal"), "external:open_wearables"
        ),
        _metric(
            "workout_sessions",
            "{session}",
            0,
            None,
            (0, 10000),
            ("goal",),
            "external:open_wearables",
        ),
    )
}

METRIC_ALIASES = {
    "bodyweight": "body_weight",
    "weight": "body_weight",
    "body_weight_kg": "body_weight",
    "waist": "waist_cm",
    "waist_cm": "waist_cm",
    "bp": "blood_pressure",
    "bloodpressure": "blood_pressure",
    "blood_pressure": "blood_pressure",
    "sys": "systolic_bp",
    "systolic": "systolic_bp",
    "dia": "diastolic_bp",
    "diastolic": "diastolic_bp",
    "hr": "pulse",
    "heart_rate": "pulse",
    "pulse": "pulse",
    "body_fat": "body_fat_pct",
    "bf": "body_fat_pct",
    "workouts": "workout_sessions",
    "sessions": "workout_sessions",
    "workout": "workout_sessions",
}

METRIC_CONTEXT_VALUES = {
    "posture": POSTURE,
    "side": SIDE,
    "fasted": (True, False),
}


def published_blocks():
    """The blocks `GET /api/v1/vocabulary` answers with, read straight out of this module."""
    return {
        "enums": published_enums(),
        "units": {"display": dict(UNIT_DISPLAY), "aliases": dict(UNIT_ALIASES)},
        "context": {
            name: [str(value).lower() for value in values]
            for name, values in METRIC_CONTEXT_VALUES.items()
        },
        "anchors": {name: list(labels) for name, labels in CHECKIN_ANCHORS.items()},
    }


def _registry_digest(blocks):
    raw = json.dumps(blocks, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()[:12]


def resolve_metric(value):
    """Return the canonical Metric for an input code or alias."""
    code = METRIC_ALIASES.get((value or "").strip().lower(), (value or "").strip().lower())
    metric = METRICS.get(code)
    if metric is None:
        raise ValidationError("Unknown metric.")
    return metric


def check_value(metric, value):
    """Warnings for an implausible reading; a unit or sign error is rejected."""
    if value is None:
        return []
    try:
        number = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValidationError("Value must be a number.") from exc
    if not number.is_finite() or number != number or math.isinf(float(number)):
        raise ValidationError("Value must be a finite number.")
    if metric.hard and not metric.hard[0] <= float(number) <= metric.hard[1]:
        raise ValidationError("Value is outside the accepted range.")
    if metric.plausible and not metric.plausible[0] <= float(number) <= metric.plausible[1]:
        return [f"{metric.display} is outside the usual range; stored as entered."]
    return []


_TIME = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")


def validate_schedule(data):
    """Normalise one of the five schedule shapes; raise ValidationError when inconsistent."""
    if not isinstance(data, dict):
        raise ValidationError("Schedule must be an object.")
    kind = data.get("type")
    _check_member(kind, SCHEDULE_TYPE, "schedule type")
    schedule = {"type": kind}
    if kind == "interval":
        every = data.get("every_days")
        low, high = INTERVAL_DAYS
        if not isinstance(every, int) or isinstance(every, bool) or not low <= every <= high:
            raise ValidationError(
                f"An interval schedule needs every_days between {low} and {high}.",
                code="every_days",
            )
        schedule["every_days"] = every
    elif kind == "weekly":
        days = data.get("days_of_week")
        if not isinstance(days, list) or not days:
            raise ValidationError(
                "A weekly schedule needs at least one weekday.", code="days_of_week"
            )
        low, high = WEEKDAYS
        if any(
            not isinstance(day, int) or isinstance(day, bool) or not low <= day <= high
            for day in days
        ):
            raise ValidationError(f"Weekdays are ISO numbers {low} to {high}.", code="days_of_week")
        schedule["days_of_week"] = sorted(set(days))
    elif kind == "cycle":
        on_days = data.get("on_days")
        off_days = data.get("off_days")
        low, high = CYCLE_ON_DAYS
        if not isinstance(on_days, int) or isinstance(on_days, bool) or not low <= on_days <= high:
            raise ValidationError(
                f"A cycle schedule needs on_days between {low} and {high}.", code="on_days"
            )
        low, high = CYCLE_OFF_DAYS
        if (
            not isinstance(off_days, int)
            or isinstance(off_days, bool)
            or not low <= off_days <= high
        ):
            raise ValidationError(
                f"A cycle schedule needs off_days between {low} and {high}.", code="off_days"
            )
        schedule["on_days"] = on_days
        schedule["off_days"] = off_days
    elif kind == "prn":
        limit = data.get("max_per_day")
        low, high = PRN_PER_DAY
        if not isinstance(limit, int) or isinstance(limit, bool) or not low <= limit <= high:
            raise ValidationError(
                f"A PRN schedule needs max_per_day between {low} and {high}.", code="max_per_day"
            )
        schedule["max_per_day"] = limit
    times = data.get("times")
    if times is not None:
        if not isinstance(times, list) or any(
            not isinstance(t, str) or not _TIME.match(t) for t in times
        ):
            raise ValidationError("Times are 24-hour HH:MM values.", code="times")
        schedule["times"] = sorted(set(times))
    if "with_food" in data:
        schedule["with_food"] = _check_member(data["with_food"], WITH_FOOD, "with_food value")
    return schedule


def normalise_workout_type(value):
    """Lowercase, underscores, no punctuation; unknown values are stored as-is."""
    # shortcut: punctuation is stripped, not rejected; upgrade when a device write path
    # accepts raw type strings.
    return re.sub(r"[^a-z0-9]+", "_", (value or "").strip().lower()).strip("_")


def normalise_subject(value):
    """One lowercase slug per memory subject so filters group together."""
    return re.sub(r"[^a-z0-9]+", "_", (value or "").strip().lower()).strip("_")


def area_label(area, side):
    """Display text for an area and side pair, e.g. 'left knee'."""
    label = (area or "").replace("_", " ")
    if side in ("left", "right"):
        return f"{side} {label}"
    return label


# Last in the module on purpose: published_enums() reads globals() at call time, so the digest
# sees every list this module defines, and a list appended below this line moves it — which
# tests/test_registry.py catches by recomputing. Twelve hex digits are 48 bits, under 2**53, so
# the integer survives a JavaScript JSON.parse exactly. Derived, never hand-bumped: any change
# to a published list, unit, context or anchor changes it.
REGISTRY_VERSION = int(_registry_digest(published_blocks()), 16)
