"""Strict query parameters, one page block and one date window, shared by every router."""

import re
from datetime import date, datetime, timedelta
from typing import Annotated
from urllib.parse import urlencode

from django.utils import timezone
from ninja.params.functions import Header
from ninja.params.models import Query as QueryField
from ninja.params.models import QueryModel
from pydantic import BeforeValidator, ConfigDict

from .contract import (
    DEFAULT_LIMIT,
    DEFAULT_RANGE_DAYS,
    MAX_LIMIT,
    MAX_OFFSET,
    MAX_RANGE_DAYS,
    Problem,
    invalid_field,
)

_INT_RE = re.compile(r"[+-]?\d+", re.ASCII)
_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}", re.ASCII)
_DATE_ERROR = "must be a YYYY-MM-DD date"


def _strict_int(value):
    if isinstance(value, bool):
        raise ValueError("must be an integer")
    if isinstance(value, int):
        return value
    if isinstance(value, str) and _INT_RE.fullmatch(value):
        return int(value)
    raise ValueError("must be an integer")


def _strict_date(value):
    if isinstance(value, datetime):
        raise ValueError(_DATE_ERROR)
    if isinstance(value, date):
        return value
    if isinstance(value, str) and _DATE_RE.fullmatch(value):
        try:
            return date.fromisoformat(value)
        except ValueError:
            pass
    raise ValueError(_DATE_ERROR)


def _empty_to_none(value):
    if value == "":
        return None
    return value


IntParam = Annotated[int, BeforeValidator(_strict_int)]
OptIntParam = Annotated[int | None, BeforeValidator(_strict_int)]
FilterParam = Annotated[str | None, BeforeValidator(_empty_to_none)]
OptDateParam = Annotated[date | None, BeforeValidator(_strict_date)]


class StrictQueryModel(QueryModel):
    """A query string the route declares in full: an unknown or repeated key is a 422."""

    model_config = ConfigDict(extra="forbid")

    @classmethod
    def get_request_data(cls, request, api, path_params):
        data = super().get_request_data(request, api, path_params)
        allowed = {field.alias or name for name, field in cls.model_fields.items()}
        unknown = sorted(set(data) - allowed)
        if unknown:
            raise Problem(
                422,
                "validation_error",
                "Unknown query parameter: " + ", ".join(unknown),
                unknown,
            )
        for key in data:
            if len(request.GET.getlist(key)) > 1:
                raise Problem(
                    422,
                    "validation_error",
                    f"Repeated query parameter: {key}",
                    [key],
                )
        return data


class StrictQuery(QueryField):
    _model = StrictQueryModel

    @classmethod
    def _param_source(cls) -> str:
        return "query"


class NoQuery(StrictQueryModel):
    """For a route that takes no query parameter at all, which is also a checked promise."""


NO_VALUE = StrictQuery(None)
LIMIT_QUERY = StrictQuery(DEFAULT_LIMIT, description=f"Page size, 1 to {MAX_LIMIT}.")
OFFSET_QUERY = StrictQuery(0, description="Rows to skip; must not be negative.")
START_QUERY = StrictQuery(None, description="First day of the window (YYYY-MM-DD), inclusive.")
END_QUERY = StrictQuery(
    None, description="Last day of the window (YYYY-MM-DD), inclusive. Defaults to today."
)
IDEMPOTENCY_QUERY = Header(
    "",
    alias="Idempotency-Key",
    max_length=64,
    description=(
        "An identifier for one client attempt, never derived from the body: a repeat with a "
        "key this owner already used answers that row with `200` instead of appending another."
    ),
)


def validate_pagination(limit: int, offset: int) -> None:
    if limit < 1 or limit > MAX_LIMIT:
        raise invalid_field("limit", f"limit must be between 1 and {MAX_LIMIT}.")
    if offset < 0:
        raise invalid_field("offset", "offset must be non-negative.")
    if offset > MAX_OFFSET:
        raise invalid_field("offset", f"offset must be at most {MAX_OFFSET}.")


def validate_window(start: date | None, end: date | None) -> tuple[date, date]:
    """The default window is the last 30 days, ending today, in the account's zone."""
    end = end or timezone.localdate()
    start = start or end - timedelta(days=DEFAULT_RANGE_DAYS - 1)
    if end < start:
        raise invalid_field("end", "The end date must be on or after the start date.")
    if (end - start).days >= MAX_RANGE_DAYS:
        raise invalid_field("end", "The date range must be 1830 days or less.")
    return start, end


def sort_query(keys, default):
    allowed = ", ".join(sorted(keys))
    return StrictQuery(
        None,
        description=(
            "Sort key, optionally prefixed with '-' for descending order. "
            f"Allowed keys: {allowed}. Default: {default}. "
            "Ties are broken by id ascending."
        ),
    )


def parse_sort(value: str | None, allowed, default) -> tuple[str, bool]:
    if value is None:
        return default, default.startswith("-")
    descending = value.startswith("-")
    key = value[1:] if descending else value
    if key not in allowed:
        raise invalid_field("sort", f"Unsupported sort key: {key}.")
    return key, descending


def sorted_queryset(queryset, value: str | None, allowed, default):
    key, descending = parse_sort(value, allowed, default)
    if key == "id":
        return queryset.order_by("-id" if descending else "id")
    return queryset.order_by(f"-{key}" if descending else key, "id")


def build_page(request, items, count, limit, offset) -> dict:
    def continuation(new_offset):
        params = {key: request.GET.getlist(key) for key in request.GET}
        params.pop("offset", None)
        params.setdefault("limit", [str(limit)])
        params["offset"] = [str(new_offset)]
        return request.path + "?" + urlencode(params, doseq=True)

    has_more = offset + limit < count
    return {
        "items": items,
        "count": count,
        "next": continuation(offset + limit) if has_more else None,
        "previous": continuation(max(0, offset - limit)) if offset > 0 else None,
        "has_more": has_more,
    }
