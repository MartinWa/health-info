"""The versioned JSON API: bearer tokens, owner-scoped rows, one envelope everywhere.

Every success carries `contract_version`, `generated_at` and `registry_version`;
collections add the page block beside `items`, singletons nest their payload under their
own key, and a write returns the resource bare. Errors never echo a value.
"""

from .contract import (
    CONTRACT_VERSION,
    DEFAULT_RANGE_DAYS,
    MAX_RANGE_DAYS,
    Problem,
    envelope,
    invalid,
    invalid_field,
)
from .core import Bearer, HealthInfoAPI, api, error_response
from .params import parse_window, window
from .queries import (
    audit,
    commit,
    created,
    fetch,
    handle_list,
    new_object,
    new_record,
    page,
    reject_nulls,
    render,
    user_of,
    validate_fields,
)
from .routers import (
    appointments,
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
    reference,
    summary,
    symptoms,
)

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
api.add_router("", summary.router, tags=["summary"])
api.add_router("", reference.router, tags=["reference"])

__all__ = [
    "CONTRACT_VERSION",
    "DEFAULT_RANGE_DAYS",
    "MAX_RANGE_DAYS",
    "Bearer",
    "HealthInfoAPI",
    "Problem",
    "api",
    "audit",
    "commit",
    "created",
    "envelope",
    "error_response",
    "fetch",
    "handle_list",
    "invalid",
    "invalid_field",
    "new_object",
    "new_record",
    "page",
    "parse_window",
    "reject_nulls",
    "render",
    "user_of",
    "validate_fields",
    "window",
]
