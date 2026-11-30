"""The one window an API date range may name, in the account's time zone."""

from datetime import date, timedelta

from django.utils import timezone

from .contract import DEFAULT_RANGE_DAYS, MAX_RANGE_DAYS, invalid_field


def window(start: date | None, end: date | None, today: date) -> tuple[date, date]:
    end = end or today
    start = start or end - timedelta(days=DEFAULT_RANGE_DAYS - 1)
    if end < start:
        raise invalid_field("end", "The end date must be on or after the start date.")
    if (end - start).days >= MAX_RANGE_DAYS:
        raise invalid_field("end", "The date range must be 1830 days or less.")
    return start, end


def parse_window(request):
    today = timezone.localdate()
    try:
        start = date.fromisoformat(request.GET["start"]) if request.GET.get("start") else None
        end = date.fromisoformat(request.GET["end"]) if request.GET.get("end") else None
    except ValueError:
        raise invalid_field("start", "Dates are YYYY-MM-DD.") from None
    return window(start, end, today)
