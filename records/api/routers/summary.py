"""The dashboard composite: one account's context, constraints and coverage in one read."""

from django.conf import settings
from django.utils import timezone
from ninja import Router

from records import models as M
from records import registries as R
from records import schedule as S

from ..contract import envelope
from ..params import NO_VALUE, NoQuery
from ..queries import user_of
from ..schemas import (
    SummaryAllergy,
    SummaryCondition,
    SummaryEnvelope,
    SummaryGoal,
    SummaryInjury,
    SummaryProgram,
)

router = Router()


@router.get("/summary", response=SummaryEnvelope, summary="The dashboard composite")
def summary(request, query: NoQuery = NO_VALUE):
    return {**envelope(), "summary": build_summary(request)}


def build_summary(request):
    user = user_of(request)
    states = {}

    def state_of(domain):
        if domain not in states:
            states[domain] = M.domain_state(user, domain)
        return states[domain]

    person = M.Person._default_manager.filter(user=user).first()
    environment = M.Environment._default_manager.filter(user=user).first()
    program = (
        M.Program._default_manager.filter(user=user, valid_until__isnull=True)
        .order_by("-started", "-created_at")
        .first()
    )
    goals = M.Goal._default_manager.filter(
        user=user, status="active", valid_until__isnull=True
    ).order_by("priority", "by")
    active_courses = list(
        M.Medication._default_manager.filter(
            user=user,
            stopped__isnull=True,
            valid_until__isnull=True,
            verification_status__in=R.TAKEN_AS_TRUE,
        )
    )
    last_measurement = (
        M.Measurement._default_manager.filter(
            user=user, parent__isnull=True, valid_until__isnull=True
        )
        .order_by("-at")
        .first()
    )
    last_lab = M.Lab._default_manager.filter(user=user).order_by("-collected_at").first()
    zone = S.account_timezone(user)
    answered = {row.domain: row for row in M.DomainState._default_manager.filter(user=user)}
    disabled = M.disabled_domains(user)

    def answered_at(domain):
        """When the answer that set this state landed; a row that took it back leaves none."""
        answer = answered.get(domain)
        return answer.updated_at if answer and answer.state == state_of(domain) else None

    def local_date(value):
        return timezone.localtime(value, zone).date() if value else None

    def block(domain, model, items, schema):
        return {
            "state": state_of(domain),
            "items": [schema.model_validate(item).model_dump() for item in items],
        }

    return {
        "person": {
            "age_years": person.age_years if person else None,
            "sex_at_birth": person.sex_at_birth if person else "unknown",
            "height_cm": person.height_cm if person else None,
            "timezone": person.timezone if person else settings.TIME_ZONE,
        },
        "goals": [SummaryGoal.model_validate(goal).model_dump() for goal in goals],
        "program": SummaryProgram.model_validate(program).model_dump() if program else None,
        "environment": {
            "gym_access": environment.gym_access if environment else "",
            "work_pattern": environment.work_pattern if environment else "unknown",
        },
        "constraints": {
            "allergies": block(
                "allergies",
                M.Allergy,
                M.Allergy._default_manager.filter(user=user, valid_until__isnull=True),
                SummaryAllergy,
            ),
            "injuries": block(
                "injuries",
                M.Injury,
                M.Injury._default_manager.filter(user=user, valid_until__isnull=True),
                SummaryInjury,
            ),
            "conditions": block(
                "conditions",
                M.Condition,
                M.Condition._default_manager.filter(user=user, valid_until__isnull=True),
                SummaryCondition,
            ),
        },
        "regimen": {
            "active_medications": len(active_courses),
            "indication_recorded": bool(active_courses)
            and all(course.indication.strip() for course in active_courses),
        },
        "availability": {
            "labs": {
                "state": state_of("labs"),
                "count": M.Lab._default_manager.filter(user=user).count(),
                "last_at": local_date(last_lab.collected_at) if last_lab else None,
            },
            "measurements": {
                "state": state_of("measurements"),
                "count": M.Measurement._default_manager.filter(
                    user=user, parent__isnull=True, valid_until__isnull=True
                ).count(),
                "last_at": local_date(last_measurement.at) if last_measurement else None,
            },
        },
        # A state that writes no row leaves nothing to read, so every domain an answer can
        # settle is named here: "asked and none" cannot be told from "never asked" otherwise.
        "domains": [
            {
                "domain": domain,
                "state": state_of(domain),
                "enabled": domain not in disabled,
                "updated_at": answered_at(domain),
            }
            for domain in R.DOMAINS
            if domain in R.NONE_ELIGIBLE
        ],
        "missing": [
            domain
            for domain in R.DOMAINS
            if domain in R.NONE_ELIGIBLE
            and domain not in disabled
            and state_of(domain) == "unknown"
        ],
        "memory": {
            "pinned": M.MemoryEntry._default_manager.filter(
                user=user, pinned=True, valid_until__isnull=True
            ).count(),
            "open_follow_ups": M.MemoryEntry._default_manager.filter(
                user=user, kind="follow_up", status="active", valid_until__isnull=True
            ).count(),
        },
    }
