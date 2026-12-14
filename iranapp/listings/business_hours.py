"""Validate the business-hours object the mobile app already saves."""

import re

from rest_framework import serializers

WEEKDAYS = (
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
)
TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
DAY_KEYS = {"closed", "open", "close"}


def normalize_business_hours(value):
    """Return the mobile hours shape, or None when hours are not set."""
    if value is None:
        return None
    if not isinstance(value, dict):
        raise serializers.ValidationError(
            "Business hours must be an object with all seven days."
        )

    missing = [day for day in WEEKDAYS if day not in value]
    unknown = [day for day in value if day not in WEEKDAYS]
    if missing or unknown:
        raise serializers.ValidationError(
            "Business hours must include every weekday and no other days."
        )

    cleaned = {}
    for day in WEEKDAYS:
        entry = value[day]
        if not isinstance(entry, dict) or set(entry) - DAY_KEYS:
            raise serializers.ValidationError(
                f"{day} must include only closed, open, and close."
            )
        closed = entry.get("closed")
        open_time = entry.get("open")
        close_time = entry.get("close")
        if not isinstance(closed, bool):
            raise serializers.ValidationError(f"{day}.closed must be true or false.")
        if not isinstance(open_time, str) or not TIME_RE.match(open_time):
            raise serializers.ValidationError(f"{day}.open must use 24-hour HH:MM.")
        if not isinstance(close_time, str) or not TIME_RE.match(close_time):
            raise serializers.ValidationError(f"{day}.close must use 24-hour HH:MM.")
        cleaned[day] = {
            "closed": closed,
            "open": open_time,
            "close": close_time,
        }
    return cleaned
