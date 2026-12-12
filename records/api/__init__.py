"""The versioned JSON API: bearer tokens, owner-scoped rows, one envelope everywhere.

Every success carries `contract_version`, `generated_at` and `registry_version`;
collections add the page block beside `items`, singletons nest their payload under their
own key, and a write returns the resource bare. Errors never echo a value.
"""

from .contract import (
    CONTRACT_VERSION,
    DEFAULT_LIMIT,
    DEFAULT_RANGE_DAYS,
    DELETE_CONFLICTS,
    MAX_LIMIT,
    MAX_RANGE_DAYS,
    STATUS_CODES,
    Problem,
    envelope,
    error_response,
    from_status,
    utc_now_iso,
)
from .core import Bearer, HealthInfoAPI, api
from .params import build_page, validate_pagination, validate_window
from .queries import (
    audit,
    collection,
    commit,
    created,
    fetch,
    listing,
    new_object,
    reject_nulls,
    render,
    user_of,
    validate_fields,
)
from .routers import (
    appointments,
    check,
    checkins,
    conditions,
    context,
    doses,
    events,
    goals,
    injuries,
    measurements,
    memory,
    meta,
    notes,
    program,
    proposals,
    reference,
    state,
    summary,
    symptoms,
)

api.add_router("", check.router, tags=["validate"])
api.add_router("", meta.router, tags=["health"])
api.add_router("", context.router, tags=["context"])
api.add_router("", goals.router, tags=["goals"])
api.add_router("", program.router, tags=["program"])
api.add_router("", events.router, tags=["events"])
api.add_router("", conditions.router, tags=["conditions"])
api.add_router("", injuries.router, tags=["injuries"])
api.add_router("", doses.router, tags=["doses"])
api.add_router("", measurements.router, tags=["measurements"])
api.add_router("", symptoms.router, tags=["symptoms"])
api.add_router("", checkins.router, tags=["checkins"])
api.add_router("", notes.router, tags=["notes"])
api.add_router("", appointments.router, tags=["appointments"])
api.add_router("", memory.router, tags=["memory"])
api.add_router("", proposals.router, tags=["proposals"])
api.add_router("", state.router, tags=["context"])
api.add_router("", summary.router, tags=["summary"])
api.add_router("", reference.router, tags=["reference"])

__all__ = [
    "DELETE_CONFLICTS",
    "CONTRACT_VERSION",
    "DEFAULT_LIMIT",
    "DEFAULT_RANGE_DAYS",
    "MAX_LIMIT",
    "MAX_RANGE_DAYS",
    "Bearer",
    "HealthInfoAPI",
    "Problem",
    "STATUS_CODES",
    "api",
    "audit",
    "build_page",
    "collection",
    "commit",
    "created",
    "envelope",
    "error_response",
    "fetch",
    "from_status",
    "listing",
    "new_object",
    "reject_nulls",
    "render",
    "user_of",
    "utc_now_iso",
    "validate_fields",
    "validate_pagination",
    "validate_window",
]
