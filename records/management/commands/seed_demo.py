"""Fill a fresh development database with a synthetic history for the screenshots.

Every value is invented by a seeded generator, so a rerun produces the same history and
nothing here can be mistaken for a real record; only the token secrets differ, because they
are minted at random. The history is dated relative to today, so the dashboard, the adherence
heatmap and the trend charts stay populated however long after the screenshots were taken the
command is run.

The command refuses any database that already holds an account: point `HEALTH_INFO_DATA_DIR`
at an empty directory, migrate, and seed that.
"""

import random
from datetime import datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from records import models as M
from records import schedule as S

DEMO_USERNAME = "demo"
DEMO_PASSWORD = "demo"  # noqa: S105
ZONE = ZoneInfo("Europe/Stockholm")
SEED = 20261201
HISTORY_DAYS = 120


def local(day, hour=9, minute=0):
    return datetime.combine(day, time(hour, minute), tzinfo=ZONE)


def one_place(value):
    return Decimal(f"{value:.1f}")


class Command(BaseCommand):
    help = "Seed a synthetic history for the documentation screenshots into an empty database."

    def handle(self, *args, **options):
        user_model = get_user_model()
        if user_model.objects.exists():
            raise CommandError(
                "This database already holds an account. Point HEALTH_INFO_DATA_DIR at an empty "
                "directory, then migrate and seed again."
            )
        self.rng = random.Random(SEED)  # noqa: S311
        self.written = 0
        self.today = datetime.now(ZONE).date()
        self.first = self.today - timedelta(days=HISTORY_DAYS)
        self.away = (self.today - timedelta(days=21), self.today - timedelta(days=14))
        with transaction.atomic():
            self.user = user_model.objects.create_user(DEMO_USERNAME, password=DEMO_PASSWORD)
            self.person()
            self.environment()
            practitioner = self.practitioners()
            self.conditions(practitioner)
            self.injuries_and_allergies()
            self.courses()
            self.measurements()
            self.labs()
            self.memory()
            self.goals_and_program()
            self.events_and_appointments(practitioner)
            self.symptoms_checkins_and_notes()
            self.tokens()
        self.stdout.write(
            f"Seeded {self.written} rows for {DEMO_USERNAME} / {DEMO_PASSWORD} "
            f"over {HISTORY_DAYS} days to {self.today}."
        )

    def record(self, model, **fields):
        row = model(user=self.user, **fields)
        row.full_clean()
        row.save()
        self.written += 1
        return row

    def person(self):
        self.record(
            M.Person,
            name="Demo",
            birth_date=self.today - timedelta(days=41 * 365 + 10),
            birth_date_precision="day",
            sex_at_birth="female",
            height_cm=Decimal("168.0"),
            timezone=str(ZONE),
            unit_system="metric",
            locale="en",
        )

    def environment(self):
        self.record(
            M.Environment,
            country="Sweden",
            region="Stockholm",
            urban_rural="urban",
            gym_access="full",
            equipment=["barbell", "rack", "bench", "dumbbells", "cables", "pullup_bar"],
            work_pattern="remote",
            work_load="light",
            cooking_facilities="full",
            tobacco="never",
            alcohol="occasional",
            alcohol_units="2 units a week",
            notes="Synthetic demo context. Every value on this account is invented.",
        )

    def practitioners(self):
        return self.record(
            M.Practitioner,
            name="Demo GP",
            specialty="General practice",
            organisation="Demo Health Centre",
            contact="",
        )

    def conditions(self, practitioner):
        self.record(
            M.Condition,
            name="Hypothyroidism",
            code="E03.9",
            since=self.today - timedelta(days=1400),
            status="managed",
            severity="mild",
            practitioner=practitioner,
            note="Treated and stable.",
        )
        self.record(
            M.Condition,
            name="Type 2 diabetes",
            code="E11",
            since=self.today - timedelta(days=430),
            status="managed",
            note="Managed with medication and walking.",
        )

    def injuries_and_allergies(self):
        self.record(
            M.Injury,
            area="low_back",
            side="na",
            since=self.today - timedelta(days=20),
            status="recovering",
            mechanism="Deadlift with a rounded back.",
            rehab="Daily walking and an easy hinge progression.",
        )
        self.record(
            M.Allergy,
            substance="Penicillin",
            type="allergy",
            reaction="Hives and facial swelling.",
            severity="moderate",
            criticality="high",
        )

    def courses(self):
        self.doses_for(
            self.course(
                substance="Levothyroxine",
                strength="50",
                unit="ug",
                schedule={"type": "daily", "times": ["07:00"]},
                started=420,
            ),
            dose="50",
            adherence=0.95,
        )
        self.doses_for(
            self.course(
                substance="Metformin",
                strength="500",
                unit="mg",
                schedule={"type": "daily", "times": ["08:00", "20:00"]},
                started=130,
            ),
            dose="500",
            adherence=0.88,
        )
        self.doses_for(
            self.course(
                substance="Atorvastatin",
                strength="20",
                unit="mg",
                schedule={"type": "daily", "times": ["21:00"]},
                started=200,
            ),
            dose="20",
            adherence=0.9,
        )
        self.doses_for(
            self.course(
                substance="Colecalciferol",
                strength="20",
                unit="ug",
                kind="supplement",
                schedule={"type": "weekly", "days_of_week": [1], "times": ["09:00"]},
                started=180,
            ),
            dose="20",
            adherence=0.85,
        )
        as_needed = self.course(
            substance="Ibuprofen",
            strength="400",
            unit="mg",
            schedule={"type": "prn", "max_per_day": 3},
            started=90,
        )
        for offset in sorted(self.rng.sample(range(90), 12)):
            day = self.first + timedelta(days=offset)
            self.record(
                M.Dose,
                medication=as_needed,
                status="taken",
                at=local(day, self.rng.choice([13, 15, 18]), self.rng.randint(0, 59)),
                dose=Decimal("400"),
                reason="Low back pain.",
            )

    def course(self, substance, strength, unit, schedule, started, kind="medication"):
        start = self.today - timedelta(days=started)
        course = self.record(
            M.Medication,
            kind=kind,
            substance=substance,
            strength=Decimal(strength),
            unit=unit,
            route="oral",
            schedule=schedule,
            started=start,
            indication="Synthetic demo course.",
        )
        M.Medication.objects.filter(pk=course.pk).update(created_at=local(start, 7, 0))
        course.created_at = local(start, 7, 0)
        return course

    def doses_for(self, course, dose, adherence):
        start = max(self.first, course.started)
        now = datetime.now(ZONE)
        for day in S.due_dates(course.schedule, course.started, start, self.today):
            if self.away[0] <= day <= self.away[1]:
                continue
            for slot in S.slot_times(day, course.schedule, ZONE):
                if slot > now:
                    continue
                roll = self.rng.random()
                if roll > adherence + 0.05:
                    continue
                status = "taken" if roll <= adherence else "skipped"
                self.record(
                    M.Dose,
                    medication=course,
                    status=status,
                    at=slot + timedelta(minutes=self.rng.randint(1, 35)),
                    scheduled_for=slot,
                    dose=Decimal(dose),
                    reason="" if status == "taken" else "Forgot the evening dose.",
                )

    def measurements(self):
        for offset in range(0, HISTORY_DAYS + 1, 2):
            day = self.first + timedelta(days=offset)
            weight = 84.6 - 0.05 * offset + self.rng.uniform(-0.6, 0.6)
            self.record(
                M.Measurement,
                metric="body_weight",
                value=one_place(weight),
                at=local(day, 7, self.rng.randint(0, 40)),
                fasted=True,
                posture="standing",
                device="Demo scale",
            )
        for offset in range(0, HISTORY_DAYS + 1, 4):
            day = self.first + timedelta(days=offset)
            at = local(day, 8, self.rng.randint(0, 50))
            panel = self.record(
                M.Measurement,
                metric="blood_pressure",
                value=None,
                at=at,
                posture="sitting",
                side="left",
                device="Demo monitor",
            )
            for code, drift in (("systolic_bp", 138), ("diastolic_bp", 86)):
                self.record(
                    M.Measurement,
                    metric=code,
                    value=Decimal(drift + self.rng.randint(-9, 9)),
                    at=at,
                    parent=panel,
                    posture="sitting",
                    side="left",
                )
            self.record(
                M.Measurement,
                metric="pulse",
                value=Decimal(self.rng.randint(58, 78)),
                at=at,
                posture="sitting",
            )
        for offset in (75, 45, 15):
            day = self.first + timedelta(days=offset)
            self.record(
                M.Measurement,
                metric="waist_cm",
                value=one_place(96.5 - 0.04 * offset + self.rng.uniform(-0.4, 0.4)),
                at=local(day, 7, 20),
                fasted=True,
            )

    def labs(self):
        panels = (
            (
                40,
                "Lipids",
                (
                    ("P-Kolesterol", "4.8", "mmol/L", "3.0", "5.0"),
                    ("S-LDL-kolesterol", "3.1", "mmol/L", "0.0", "3.0"),
                    ("P-HDL-kolesterol", "1.3", "mmol/L", "1.0", "2.7"),
                    ("P-Triglycerider", "1.4", "mmol/L", "0.4", "1.7"),
                ),
            ),
            (
                5,
                "Lipids",
                (
                    ("P-Kolesterol", "4.5", "mmol/L", "3.0", "5.0"),
                    ("S-LDL-kolesterol", "2.8", "mmol/L", "0.0", "3.0"),
                    ("P-HDL-kolesterol", "1.4", "mmol/L", "1.0", "2.7"),
                    ("P-Triglycerider", "1.2", "mmol/L", "0.4", "1.7"),
                ),
            ),
            (
                30,
                "Liver",
                (
                    ("P-ALAT", "0.45", "µkat/L", "0.15", "1.1"),
                    ("P-ALP", "1.0", "µkat/L", "0.7", "1.9"),
                ),
            ),
            (30, "Thyroid", (("S-TSH", "2.4", "mIU/L", "0.4", "4.0"),)),
            (60, "HbA1c", (("B-HbA1c (IFCC)", "44", "mmol/mol", "27", "42"),)),
        )
        for days_ago, name, analytes in panels:
            day = self.today - timedelta(days=days_ago)
            collected = local(day, 8, 0)
            for analyte, value, unit, low, high in analytes:
                self.record(
                    M.Lab,
                    panel=name,
                    analyte=analyte,
                    value=Decimal(value),
                    unit=unit,
                    ref_low=Decimal(low),
                    ref_high=Decimal(high),
                    fasting=True,
                    collected_at=collected,
                    lab_name="Demo Laboratory",
                )

    def memory(self):
        now = local(self.today - timedelta(days=90), 10, 0)
        for kind, subject, statement, observed in (
            (
                "fact",
                "family_history",
                "Father had a myocardial infarction at 58.",
                self.today - timedelta(days=300),
            ),
            (
                "preference",
                "appointment_time",
                "Afternoon appointments fit the work day better.",
                self.today - timedelta(days=120),
            ),
            (
                "observation",
                "morning_blood_pressure",
                "Readings taken before breakfast run about ten points higher.",
                self.today - timedelta(days=60),
            ),
            (
                "follow_up",
                "iron_studies",
                "Repeat the iron panel after the next blood draw.",
                self.today - timedelta(days=10),
            ),
        ):
            fields = {
                "kind": kind,
                "subject": subject,
                "statement": statement,
                "observed_at": local(observed, 11, 0),
                "importance": 3,
            }
            if kind == "fact":
                fields["pinned"] = True
                fields["importance"] = 4
            if kind == "follow_up":
                fields["due_at"] = local(self.today + timedelta(days=10), 9, 0)
            self.record(M.MemoryEntry, **fields)
        claim = self.record(
            M.MemoryEntry,
            kind="fact",
            subject="penicillin_reaction",
            statement="Penicillin causes a rash.",
            observed_at=now,
            importance=5,
            tags=["allergy"],
        )
        correction = M.MemoryEntry(
            user=self.user,
            kind="correction",
            subject="penicillin_reaction",
            statement="Penicillin causes hives and facial swelling, not a plain rash.",
            observed_at=local(self.today - timedelta(days=30), 10, 0),
            importance=5,
            tags=["allergy"],
        )
        M.apply_correction(claim, correction)
        self.written += 2

    def goals_and_program(self):
        self.record(
            M.Goal,
            metric="body_weight",
            direction="decrease",
            target=Decimal("78.000"),
            by=self.today + timedelta(days=120),
            baseline_value=Decimal("84.600"),
            baseline_on=self.first,
            priority=1,
            note="Half a kilo a week, no crash diet.",
        )
        self.record(
            M.Goal,
            metric="workout_sessions",
            direction="increase",
            target=Decimal("3.000"),
            by=self.today + timedelta(days=90),
            priority=2,
        )
        self.record(
            M.Program,
            name="Base strength block",
            phase="Accumulation",
            started=self.first,
            sessions_per_week=3,
            deload_every_weeks=4,
            progression="Add 2.5 kg a week while every set moves well.",
            workout_types=["strength_training", "conditioning"],
        )

    def events_and_appointments(self, practitioner):
        self.record(
            M.Event,
            kind="travel",
            start=self.today - timedelta(days=21),
            end=self.today - timedelta(days=14),
            note="Family visit; training on hold.",
        )
        self.record(
            M.Appointment,
            at=local(self.today - timedelta(days=18), 10, 30),
            practitioner=practitioner,
            practitioner_name="Demo GP",
            specialty="General practice",
            place="Demo Health Centre",
            reason="Diabetes review",
            status="attended",
            outcome_note="HbA1c coming down; keep the current dose.",
        )
        self.record(
            M.Appointment,
            at=local(self.today + timedelta(days=6), 9, 0),
            specialty="Endocrinology",
            place="Demo Clinic",
            reason="Thyroid follow-up",
            status="planned",
        )
        self.record(
            M.Appointment,
            at=local(self.today + timedelta(days=27), 14, 15),
            practitioner_name="Demo GP",
            place="Demo Health Centre",
            reason="Blood pressure check",
            status="planned",
        )

    def symptoms_checkins_and_notes(self):
        self.record(
            M.Symptom,
            name="Headache",
            severity=4,
            interference="mild",
            onset_at=local(self.today - timedelta(days=12), 15, 0),
            resolved_at=local(self.today - timedelta(days=12), 19, 30),
            body_area="head",
            note="Faded after a walk and water.",
        )
        self.record(
            M.Symptom,
            name="Low back ache",
            severity=3,
            interference="moderate",
            onset_at=local(self.today - timedelta(days=20), 18, 0),
            body_area="low_back",
            trigger="Deadlift",
        )
        for offset in range(2, 15, 2):
            day = self.today - timedelta(days=offset)
            self.record(
                M.Checkin,
                at=local(day, 21, 30),
                energy=3,
                mood=4 if offset % 4 else 3,
                hunger=3,
                soreness=2 if offset % 3 else 3,
                sleep_quality=4,
                stress=2,
            )
        self.record(
            M.Note,
            at=local(self.today - timedelta(days=9), 20, 0),
            body="Back is easier after three days of walking and no pulling.",
            tags=["back", "rehab"],
        )
        self.record(
            M.Note,
            at=local(self.today - timedelta(days=4), 7, 30),
            body="Slept through the night for the first time in a week.",
            tags=["sleep"],
        )

    def tokens(self):
        for name in ("laptop", "phone", "home-assistant"):
            M.ApiToken.issue(self.user, name)
            self.written += 1
