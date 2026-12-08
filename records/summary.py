"""Dashboard lines and the overview cards: today's doses, recent activity."""

from datetime import datetime, timedelta

from django.urls import reverse
from django.utils import formats, timezone
from django.utils.translation import gettext

from records import models as M
from records import registries as R
from records import schedule as S
from records.templatetags.formatting import num as number

DOMAIN_LABELS = {
    "identity": "Person",
    "environment": "Environment",
    "goals": "Goals",
    "program": "Programme",
    "conditions": "Conditions",
    "injuries": "Injuries",
    "allergies": "Allergies",
    "medications": "Medications",
    "measurements": "Measurements",
    "symptoms": "Symptoms",
    "checkins": "Check-ins",
    "labs": "Labs",
    "vaccinations": "Vaccinations",
    "appointments": "Appointments",
    "notes": "Notes",
    "memory": "Memory",
}


def _count(model, user, **filters):
    return model._default_manager.filter(user=user, **filters).count()


# --- Overview cards --------------------------------------------------------------------


def dose_groups(slots):
    """Today's slots by time of day, each with its progress, for the checklist."""
    bands = (
        (gettext("Morning"), 0, 12),
        (gettext("Afternoon"), 12, 17),
        (gettext("Evening"), 17, 22),
        (gettext("Night"), 22, 24),
    )
    groups = []
    for label, start, end in bands:
        rows = [
            slot for slot in slots if start <= timezone.localtime(slot["scheduled_for"]).hour < end
        ]
        if not rows:
            continue
        groups.append(
            {
                "label": label,
                "rows": rows,
                "taken": sum(1 for slot in rows if slot["status"] == "taken"),
                "total": len(rows),
            }
        )
    return groups


def recent_activity(user, limit=6):
    """Newest rows across the logged kinds, the same items the timeline lists.

    Each source is capped at `limit` in the database: the newest `limit` of one kind is
    the most it can contribute to the newest `limit` overall.
    """
    items = []

    def add(queryset, kind, text, url_name, when_field="at", order="-at"):
        for obj in queryset.order_by(order)[:limit]:
            items.append(
                {
                    "at": getattr(obj, when_field),
                    "kind": kind,
                    "text": text(obj),
                    "url": reverse(url_name, args=[obj.pk]) if url_name else None,
                }
            )

    add(
        M.Measurement._default_manager.filter(
            user=user, parent__isnull=True, valid_until__isnull=True
        ).prefetch_related("components"),
        "Measurement",
        _measurement_text,
        "records:measurements_detail",
    )
    add(
        M.Symptom._default_manager.filter(user=user),
        "Symptom",
        lambda obj: obj.name,
        "records:symptoms_detail",
        "onset_at",
        "-onset_at",
    )
    add(
        M.Checkin._default_manager.filter(user=user),
        "Check-in",
        lambda obj: "Check-in",
        "records:checkins_detail",
    )
    add(
        M.Note._default_manager.filter(user=user),
        "Note",
        lambda obj: obj.body[:80],
        "records:notes_detail",
    )
    add(
        M.Dose._default_manager.filter(user=user, valid_until__isnull=True).select_related(
            "medication"
        ),
        "Dose",
        lambda obj: f"{obj.medication} {obj.status}",
        None,
    )
    for event in M.Event._default_manager.filter(user=user).order_by("-start")[:limit]:
        items.append(
            {
                "at": timezone.make_aware(datetime.combine(event.start, datetime.min.time())),
                "kind": "Event",
                "text": f"{event.get_kind_display()} {event.start}",
                "url": reverse("records:events_detail", args=[event.pk]),
            }
        )
    items.sort(key=lambda item: item["at"], reverse=True)
    return items[:limit]


def _title(code):
    return code.replace("_", " ").capitalize()


def _measurement_text(obj):
    """One reading, whatever shape it is stored in: a panel reads from its components."""
    return f"{_title(obj.metric)} {obj.reading} {obj.unit_text}".strip()


def _last(value):
    return timezone.localtime(value).strftime("%Y-%m-%d") if value else "none yet"


def domain_lines(user):
    person = M.Person._default_manager.filter(user=user).first()
    environment = M.Environment._default_manager.filter(user=user).first()
    program = (
        M.Program._default_manager.filter(user=user, valid_until__isnull=True)
        .order_by("-started", "-created_at")
        .first()
    )
    goals = list(
        M.Goal._default_manager.filter(user=user, status="active", valid_until__isnull=True)
    )
    next_appointment = (
        M.Appointment._default_manager.filter(user=user, at__gte=timezone.now(), status="planned")
        .order_by("at")
        .first()
    )
    last_measurement = (
        M.Measurement._default_manager.filter(
            user=user, parent__isnull=True, valid_until__isnull=True
        )
        .order_by("-at")
        .first()
    )
    active_courses = _count(
        M.Medication,
        user,
        stopped__isnull=True,
        valid_until__isnull=True,
        verification_status__in=R.TAKEN_AS_TRUE,
    )
    last_symptom = M.Symptom._default_manager.filter(user=user).order_by("-onset_at").first()
    last_checkin = M.Checkin._default_manager.filter(user=user).order_by("-at").first()

    def summary_of_identity():
        if person is None or not (person.name or person.birth_date):
            return "Name and birth date not recorded"
        age = person.age_years if person.birth_date else "?"
        return f"{age} years · {person.get_sex_at_birth_display()}"

    lines = [
        ("identity", summary_of_identity(), "records:person", "Edit"),
        (
            "environment",
            " · ".join(
                part
                for part in (
                    environment.get_gym_access_display()
                    if environment and environment.gym_access
                    else "",
                    environment.get_work_pattern_display() if environment else "",
                )
                if part
            )
            or "Not recorded",
            "records:environment",
            "Edit",
        ),
        (
            "goals",
            f"{len(goals)} active" + (f" · {goals[0].metric}" if goals else ""),
            "records:goals_list",
            "Goals",
        ),
        (
            "program",
            f"{program.name} · {program.phase}" if program else "No programme",
            "records:program",
            "Edit",
        ),
        (
            "conditions",
            f"{_count(M.Condition, user, status='active', valid_until__isnull=True)} active",
            "records:conditions_list",
            "View",
        ),
        (
            "injuries",
            f"{_count(M.Injury, user, status='active', valid_until__isnull=True)} active",
            "records:injuries_list",
            "View",
        ),
        (
            "allergies",
            f"{_count(M.Allergy, user, valid_until__isnull=True)} recorded",
            "records:allergies_list",
            "View",
        ),
        (
            "medications",
            f"{active_courses} active course" + ("s" if active_courses != 1 else ""),
            "records:regimen",
            "Regimen",
        ),
        (
            "measurements",
            f"last {_last(last_measurement.at if last_measurement else None)}",
            "records:measurements_list",
            "View",
        ),
        (
            "symptoms",
            f"last {_last(last_symptom.onset_at if last_symptom else None)}",
            "records:symptoms_list",
            "View",
        ),
        (
            "checkins",
            f"last {_last(last_checkin.at if last_checkin else None)}",
            "records:checkins_list",
            "View",
        ),
        (
            "labs",
            f"{_count(M.Lab, user)} results",
            "records:labs_list",
            "View",
        ),
        (
            "vaccinations",
            f"{_count(M.Vaccination, user, valid_until__isnull=True)} recorded",
            "records:vaccinations_list",
            "View",
        ),
        (
            "appointments",
            f"next {timezone.localtime(next_appointment.at).strftime('%Y-%m-%d %H:%M')}"
            if next_appointment
            else "none planned",
            "records:appointments_list",
            "View",
        ),
        ("notes", f"{_count(M.Note, user)} recorded", "records:notes_list", "View"),
        (
            "memory",
            f"{_count(M.MemoryEntry, user, status='active')} active"
            f" · {_count(M.MemoryEntry, user, kind='follow_up', status='active')} follow-up"
            f"{'s' if _count(M.MemoryEntry, user, kind='follow_up', status='active') != 1 else ''}",
            "records:memory_list",
            "Open",
        ),
    ]
    rows = []
    for domain, summary, url_name, action in lines:
        state = M.domain_state(user, domain)
        rows.append(
            {
                "domain": domain,
                "label": DOMAIN_LABELS.get(domain, domain.capitalize()),
                "state": state,
                "summary": gettext("None") if state == "none" else summary,
                "url": reverse(url_name),
                "action": action,
            }
        )
    return rows


# --- Numbers as cards and charts --------------------------------------------------------
#
# The dashboard and the labs pages get their numbers from here so the markup stays a
# template concern and the arithmetic is testable.


def dose_progress(dose_groups):
    """Today's taken and expected doses, from the bands the checklist already draws."""
    taken = sum(group["taken"] for group in dose_groups)
    total = sum(group["total"] for group in dose_groups)
    return {
        "taken": taken,
        "total": total,
        "percent": round(taken * 100 / total) if total else None,
    }


def next_dose(slots):
    """The soonest slot today that is still unlogged and still ahead."""
    pending = [
        slot for slot in slots if not slot["status"] and slot["scheduled_for"] >= timezone.now()
    ]
    return min(pending, key=lambda slot: slot["scheduled_for"]) if pending else None


def latest_readings(user, metric, limit=30):
    """The newest `limit` readings of one metric, oldest first: a trend reads left to right."""
    rows = list(
        M.Measurement._default_manager.filter(
            user=user,
            metric=metric,
            value__isnull=False,
            parent__isnull=True,
            valid_until__isnull=True,
        ).order_by("-at")[:limit]
    )
    return list(reversed(rows))


def trend_chart(points, label, unit=""):
    """Inline-SVG geometry for one series: no chart library and nothing to build.

    `points` is a sequence of (when, value). The plot is a fixed viewBox with the values
    mapped into it, so the stylesheet decides the size and the numbers decide the shape.
    """
    pairs = [(when, float(value)) for when, value in points if value is not None]
    if len(pairs) < 2:
        return None
    values = [value for _, value in pairs]
    low, high = min(values), max(values)
    span = (high - low) or 1
    width, height = 620, 170
    left, right, top, bottom = 46, 12, 16, 140
    step = (width - left - right) / (len(pairs) - 1)
    dots = [
        {
            "x": round(left + index * step, 1),
            "y": round(bottom - (value - low) / span * (bottom - top), 1),
            "value": value,
            "when": when,
        }
        for index, (when, value) in enumerate(pairs)
    ]
    path = " ".join(
        f"{'M' if index == 0 else 'L'}{dot['x']} {dot['y']}" for index, dot in enumerate(dots)
    )
    first, last = pairs[0], pairs[-1]
    return {
        "label": label,
        "unit": unit,
        "dots": dots,
        "path": path,
        "first": {"when": first[0], "value": values[0], "text": number(values[0])},
        "last": {"when": last[0], "value": values[-1], "text": number(values[-1])},
        "plot": {"width": width, "height": height, "left": left, "right": right, "bottom": bottom},
        "axis": {
            "high": high,
            "low": low,
            "top": top,
            "bottom": bottom,
            "high_text": number(high),
            "low_text": number(low),
        },
        "aria": gettext("%(label)s: %(count)s readings, from %(first)s to %(last)s")
        % {
            "label": label,
            "count": len(pairs),
            "first": number(values[0]),
            "last": number(values[-1]),
        },
    }


def weight_chart(user, limit=30):
    """The weight trend the dashboard draws, or None while there is nothing to draw."""
    readings = latest_readings(user, "body_weight", limit)
    return trend_chart([(row.at, row.value) for row in readings], gettext("Weight"), unit="kg")


def latest_analytes(user, limit=4):
    """One row per analyte, its newest value across every panel."""
    seen, newest = set(), []
    for lab in M.Lab._default_manager.filter(user=user).order_by("-collected_at"):
        if lab.analyte in seen:
            continue
        seen.add(lab.analyte)
        newest.append(lab)
        if len(newest) == limit:
            break
    return newest


def analyte_chart(user, analytes):
    """The analyte of this panel with the longest numeric history, as a trend.

    One series per analyte and unit, so a unit change starts a new series instead of a
    jump in the measured value.
    """
    series = {}
    for lab in M.Lab._default_manager.filter(
        user=user, analyte__in=list(analytes), value__isnull=False
    ).order_by("collected_at"):
        series.setdefault((lab.analyte, lab.unit), []).append(lab)
    longest = max(series.values(), key=len, default=[])
    if len(longest) < 2:
        return None
    return trend_chart(
        [(lab.collected_at, lab.value) for lab in longest], longest[0].analyte, unit=longest[0].unit
    )


def heat_level(day):
    """How full a day's cell is: 3 all taken, 2 some, 1 skipped only, 0 unlogged, None none due."""
    if not day["expected"]:
        return None
    if day["taken"] >= day["expected"]:
        return 3
    if day["taken"]:
        return 2
    return 1 if day["skipped"] else 0


def adherence_weeks(user, weeks=12):
    """Monday-first columns of seven days, ending with the current week, for the heatmap."""
    today = timezone.localdate()
    first = today - timedelta(days=weeks * 7 - 1)
    first -= timedelta(days=first.weekday())
    days = S.slot_adherence_by_day(user, first, today)
    columns, column, taken, expected = [], [], 0, 0
    day = first
    while day <= today:
        entry = days[day.isoformat()]
        taken += entry["taken"]
        expected += entry["expected"]
        column.append(
            {
                "date": day,
                "level": heat_level(entry),
                "title": gettext("%(taken)s of %(expected)s doses logged")
                % {"taken": entry["taken"], "expected": entry["expected"]}
                if entry["expected"]
                else gettext("Nothing expected"),
            }
        )
        if day.weekday() == 6 or day == today:
            columns.append({"label": "", "cells": column})
            column = []
        day += timedelta(days=1)
    for index, column in enumerate(columns):
        if index % 2 == 0:
            column["label"] = formats.date_format(column["cells"][0]["date"], "j M")
    return {
        "weeks": columns,
        "taken": taken,
        "expected": expected,
        "start": first,
        "end": today,
        "aria": gettext("%(taken)s of %(expected)s expected doses logged")
        % {"taken": taken, "expected": expected}
        if expected
        else gettext("No doses were expected in this window"),
    }
