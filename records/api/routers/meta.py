"""Liveness for a load balancer, the version and row counts for the token's account, and the
metric and enum vocabularies a client writes against."""

import logging

from django.conf import settings
from django.utils import timezone
from ninja import Router

from records import models as M
from records import registries as R

from ..contract import envelope, from_status
from ..params import NO_VALUE, NoQuery
from ..queries import user_of
from ..schemas import HealthOut, LivenessOut, MetricsOut, VocabularyOut

logger = logging.getLogger("django")

router = Router()


def _current(queryset):
    """A corrected row is history: no total counts it."""
    if "valid_until" in {field.name for field in queryset.model._meta.fields}:
        return queryset.filter(valid_until__isnull=True)
    return queryset


@router.get("/healthz", auth=None, response=LivenessOut, summary="Liveness probe")
def healthz(request, query: NoQuery = NO_VALUE):
    """Anonymous, and it reads a table: a process that cannot reach the database is not alive."""
    try:
        M.Person._default_manager.values_list("id", flat=True).first()
    except Exception:
        logger.exception("Liveness probe failed")
        raise from_status(503) from None
    return {**envelope(), "status": "ok"}


@router.get("/health", response=HealthOut, summary="Version and row counts")
def health(request, query: NoQuery = NO_VALUE):
    user = user_of(request)
    counts = {
        domain: _current(model._default_manager.filter(user=user)).count()
        for domain, model in M.DOMAIN_MODELS.items()
    }
    counts["doses"] = M.Dose._default_manager.filter(user=user, valid_until__isnull=True).count()
    return {
        **envelope(),
        "status": "ok",
        "version": settings.APP_VERSION,
        "today": timezone.localdate(),
        "counts": counts,
    }


@router.get("/metrics", response=MetricsOut, summary="Metric vocabulary")
def metrics(request, query: NoQuery = NO_VALUE):
    vocabulary = [
        {
            "code": metric.code,
            "display": metric.display,
            "unit": metric.unit,
            "digits": metric.digits,
            "plausible": metric.plausible,
            "hard": metric.hard,
            "use": sorted(metric.use),
            "contexts": list(metric.contexts),
            "paired": metric.paired,
        }
        for metric in sorted(R.METRICS.values(), key=lambda metric: metric.code)
    ]
    return {**envelope(), "count": len(vocabulary), "metrics": vocabulary}


@router.get("/vocabulary", response=VocabularyOut, summary="Enum and unit vocabulary")
def vocabulary(request, query: NoQuery = NO_VALUE):
    """Every code a write body accepts. `fasted` is a JSON boolean in a body, a string here."""
    return {
        **envelope(),
        "enums": R.published_enums(),
        "units": {"display": R.UNIT_DISPLAY, "aliases": R.UNIT_ALIASES},
        "context": {
            name: [str(value).lower() for value in values]
            for name, values in R.METRIC_CONTEXT_VALUES.items()
        },
        "anchors": {name: list(labels) for name, labels in R.CHECKIN_ANCHORS.items()},
    }
