"""Validate the offering, announcement, and business-email shapes the app already edits."""

from datetime import datetime

from rest_framework import serializers

MAX_ITEMS = 50
MAX_ID = 80
MAX_TITLE = 200
MAX_TEXT = 2000
MAX_PRICE = 40
MAX_URL = 500
OFFERING_CATEGORIES = {"service", "product"}
AVAILABILITY = {"available", "sold_out", "appointment_only"}
UPDATE_TYPES = {"special", "offer", "event", "announcement"}


def _text(value, limit, label):
    if value is None:
        return ""
    if not isinstance(value, str):
        raise serializers.ValidationError(f"{label} must be text.")
    cleaned = value.strip()
    if len(cleaned) > limit:
        raise serializers.ValidationError(f"{label} is too long.")
    return cleaned


def _image_url(value, label):
    cleaned = _text(value, MAX_URL, label)
    if not cleaned:
        return ""
    if not cleaned.startswith("http://") and not cleaned.startswith("https://"):
        raise serializers.ValidationError(f"{label} must be an uploaded image URL.")
    return cleaned


def _iso_timestamp(value, label):
    cleaned = _text(value, 40, label)
    if not cleaned:
        return ""
    try:
        datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
    except ValueError as exc:
        raise serializers.ValidationError(f"{label} must be an ISO date.") from exc
    return cleaned


def normalize_offerings(value):
    if value is None:
        return []
    if not isinstance(value, list):
        raise serializers.ValidationError("Business offerings must be a list.")
    if len(value) > MAX_ITEMS:
        raise serializers.ValidationError("Too many business offerings.")

    cleaned = []
    for index, entry in enumerate(value, start=1):
        if not isinstance(entry, dict):
            raise serializers.ValidationError(f"Offering {index} must be an object.")
        title = _text(entry.get("title") or entry.get("name"), MAX_TITLE, "title")
        if not title:
            raise serializers.ValidationError(f"Offering {index} needs a title.")
        category = str(
            entry.get("category") or entry.get("offering_category") or "service"
        ).strip().lower()
        if category not in OFFERING_CATEGORIES:
            raise serializers.ValidationError(f"Offering {index} has an invalid category.")
        availability = str(
            entry.get("availability") or entry.get("availability_status") or "available"
        ).strip().lower().replace(" ", "_")
        if availability not in AVAILABILITY:
            raise serializers.ValidationError(
                f"Offering {index} has an invalid availability."
            )
        discount = entry.get(
            "discountPercent",
            entry.get("discount_percent", entry.get("discount")),
        )
        if discount in (None, ""):
            discount_value = None
        else:
            try:
                discount_value = int(discount)
            except (TypeError, ValueError) as exc:
                raise serializers.ValidationError(
                    f"Offering {index} has an invalid discount."
                ) from exc
            if discount_value <= 0 or discount_value > 100:
                raise serializers.ValidationError(
                    f"Offering {index} discount must be from 1 to 100."
                )
        item_id = _text(entry.get("id"), MAX_ID, "id") or f"offering-{index}"
        cleaned.append(
            {
                "id": item_id,
                "title": title,
                "description": _text(entry.get("description"), MAX_TEXT, "description"),
                "price": _text(entry.get("price"), MAX_PRICE, "price"),
                "image": _image_url(entry.get("image") or entry.get("image_url"), "image"),
                "category": category,
                "featured": bool(entry.get("featured") is True or entry.get("is_featured") is True),
                "discountPercent": discount_value,
                "availability": availability,
            }
        )
    return cleaned


def normalize_updates(value):
    if value is None:
        return []
    if not isinstance(value, list):
        raise serializers.ValidationError("Business announcements must be a list.")
    if len(value) > MAX_ITEMS:
        raise serializers.ValidationError("Too many business announcements.")

    cleaned = []
    for index, entry in enumerate(value, start=1):
        if not isinstance(entry, dict):
            raise serializers.ValidationError(f"Announcement {index} must be an object.")
        title = _text(entry.get("title"), MAX_TITLE, "title")
        if not title:
            raise serializers.ValidationError(f"Announcement {index} needs a title.")
        update_type = str(entry.get("type") or "announcement").strip().lower()
        if update_type not in UPDATE_TYPES:
            raise serializers.ValidationError(f"Announcement {index} has an invalid type.")
        item_id = _text(entry.get("id"), MAX_ID, "id") or f"update-{index}"
        cleaned.append(
            {
                "id": item_id,
                "type": update_type,
                "title": title,
                "description": _text(entry.get("description"), MAX_TEXT, "description"),
                "image": _image_url(entry.get("image") or entry.get("image_url"), "image"),
                "expiresAt": _iso_timestamp(
                    entry.get("expiresAt") or entry.get("expires_at"),
                    "expiresAt",
                ),
                "createdAt": _iso_timestamp(
                    entry.get("createdAt") or entry.get("created_at"),
                    "createdAt",
                ),
            }
        )
    return cleaned
