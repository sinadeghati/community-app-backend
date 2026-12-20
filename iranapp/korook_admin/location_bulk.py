"""Staff-paced location checks for one imported batch.

Each request accepts at most 10 listings and checks them one at a time through
the existing preview. Nothing here publishes a business, replaces saved
coordinates, or retries a provider failure.
"""

import logging
import re

from django.core.cache import cache
from django.db import connection, transaction

from geocode.location_match import address_with_retrieved_zip, extract_zip
from geocode.location_preview import preview_address
from geocode.nominatim import GeocodeRateLimitError, GeocodeUpstreamError
from geocode.providers import get_geocode_provider
from listings.models import Listing

from .audit import log_admin_action
from .location_views import _same_coordinate

logger = logging.getLogger(__name__)

MAX_BULK_LOCATIONS = 10
OPERATION_TIMEOUT_SECONDS = 180
OPERATION_ID = re.compile(r"[A-Za-z0-9_-]{8,64}")


def active_key(batch_id: int) -> str:
    return f"geocode-bulk-active:{batch_id}"


def inflight_key(batch_id: int) -> str:
    return f"geocode-bulk-inflight:{batch_id}"


def cancel_key(batch_id: int) -> str:
    return f"geocode-bulk-cancel:{batch_id}"


def parse_operation_id(value):
    if not isinstance(value, str) or OPERATION_ID.fullmatch(value) is None:
        return None, "A location check id is required."
    return value, None


def parse_listing_ids(value):
    if not isinstance(value, list) or not value:
        return None, "Select at least one listing."
    if len(value) > MAX_BULK_LOCATIONS:
        return None, "Select at most 10 listings."
    ids = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, int):
            return None, "Listing ids must be integers."
        ids.append(item)
    if len(set(ids)) != len(ids):
        return None, "Each listing can be checked once per request."
    return ids, None


def parse_approvals(value):
    if not isinstance(value, list) or not value:
        return None, "Select at least one location."
    if len(value) > MAX_BULK_LOCATIONS:
        return None, "Approve at most 10 locations at a time."
    ids = []
    for item in value:
        if not isinstance(item, dict):
            return None, "Each approval must include a listing."
        listing_id = item.get("listing_id")
        if isinstance(listing_id, bool) or not isinstance(listing_id, int):
            return None, "Listing ids must be integers."
        ids.append(listing_id)
    if len(set(ids)) != len(ids):
        return None, "Each listing can be approved once per request."
    return value, None


def begin_operation(batch_id: int, operation_id: str):
    current = cache.get(active_key(batch_id))
    if current not in (None, operation_id):
        return "Another location check is already running for this import."
    if not cache.add(inflight_key(batch_id), operation_id, OPERATION_TIMEOUT_SECONDS):
        return "A location check is already running for this import."
    cache.set(active_key(batch_id), operation_id, OPERATION_TIMEOUT_SECONDS)
    cache.delete(cancel_key(batch_id))
    return None


def end_inflight(batch_id: int, operation_id: str):
    if cache.get(inflight_key(batch_id)) == operation_id:
        cache.delete(inflight_key(batch_id))


def finish_operation(batch_id: int, operation_id: str):
    current = cache.get(active_key(batch_id))
    if current is None:
        return None
    if current != operation_id:
        return "Another location check is already running for this import."
    cache.delete(active_key(batch_id))
    if cache.get(cancel_key(batch_id)) == operation_id:
        cache.delete(cancel_key(batch_id))
    return None


def request_cancel(batch_id: int, operation_id: str):
    if cache.get(active_key(batch_id)) != operation_id:
        return "There is no location check to cancel."
    cache.set(cancel_key(batch_id), operation_id, OPERATION_TIMEOUT_SECONDS)
    return None


def operation_cancelled(batch_id: int, operation_id: str) -> bool:
    return cache.get(cancel_key(batch_id)) == operation_id


def batch_source_ids(batch) -> set[str]:
    return {
        str(row.get("source_id"))
        for row in (batch.created_rows or [])
        if isinstance(row, dict) and row.get("source_id")
    }


def load_batch_listings(batch, ids: list[int]):
    source_ids = batch_source_ids(batch)
    found = {listing.id: listing for listing in Listing.objects.filter(pk__in=ids)}
    ordered = []
    for listing_id in ids:
        listing = found.get(listing_id)
        if listing is None or listing.import_source_id not in source_ids:
            return None, "Every listing must belong to this import."
        ordered.append(listing)
    return ordered, None


def has_coordinates(listing) -> bool:
    return listing.latitude is not None or listing.longitude is not None


def stored_address(listing) -> str:
    return ", ".join(
        part.strip()
        for part in (listing.address, listing.city, listing.state)
        if part and str(part).strip()
    )


def zip_status(listing) -> tuple[bool, str]:
    checked = bool(extract_zip(listing.address or ""))
    if checked:
        return True, "ZIP checked"
    return False, "ZIP was not on the stored address, so it was not checked."


def result_item(listing, **overrides) -> dict:
    checked, status_text = zip_status(listing)
    item = {
        "listing_id": listing.id,
        "business_name": listing.business_name or listing.title,
        "outcome": "",
        "stored_address": stored_address(listing),
        "matched_address": "",
        "latitude": None,
        "longitude": None,
        "warning": "",
        "detail": "",
        "zip_checked": checked,
        "zip_status": status_text,
        "provider": "",
    }
    item.update(overrides)
    return item


def candidate_rows(batch) -> list[dict]:
    listings = Listing.objects.filter(import_source_id__in=batch_source_ids(batch)).order_by("id")
    rows = []
    for listing in listings:
        checked, status_text = zip_status(listing)
        eligible = (
            listing.status == Listing.Status.DRAFT
            and not has_coordinates(listing)
            and bool((listing.address or "").strip())
            and bool((listing.city or "").strip())
            and bool((listing.state or "").strip())
        )
        rows.append(
            {
                "id": listing.id,
                "business_name": listing.business_name or listing.title,
                "address": listing.address,
                "city": listing.city,
                "state": listing.state,
                "status": listing.status,
                "has_coordinates": has_coordinates(listing),
                "zip_checked": checked,
                "zip_status": status_text,
                "eligible": eligible,
            }
        )
    return rows


def _provider_error(listing, detail: str) -> dict:
    return result_item(
        listing,
        outcome="provider_error",
        detail=detail[:300],
        provider=get_geocode_provider().name,
    )


def preview_one(listing, client_ip: str) -> dict:
    if listing.status != Listing.Status.DRAFT:
        return result_item(
            listing,
            outcome="rejected",
            detail="Location preview is available for drafts only.",
        )
    if has_coordinates(listing):
        return result_item(
            listing,
            outcome="skipped",
            detail="This draft already has coordinates.",
        )
    if not (listing.address or "").strip() or not (listing.city or "").strip() or not (listing.state or "").strip():
        return result_item(
            listing,
            outcome="rejected",
            detail="A street address, city, and state are required.",
        )
    try:
        preview = preview_address(
            address=listing.address,
            city=listing.city,
            state=listing.state,
            client_ip=client_ip,
        )
    except GeocodeRateLimitError as exc:
        return _provider_error(listing, str(exc))
    except GeocodeUpstreamError as exc:
        return _provider_error(listing, str(exc))
    except Exception:
        logger.exception("Location preview failed for listing %s", listing.id)
        return _provider_error(listing, "The location provider could not be reached.")
    checked, status_text = zip_status(listing)
    matched_zip = preview.get("matched_zip") or ""
    if not preview["acceptable"]:
        outcome = "rejected"
        detail = preview["warning"] or "This location is not an acceptable match."
    elif not checked and matched_zip:
        outcome = "validated"
        detail = ""
        checked = True
        status_text = f"ZIP {matched_zip} retrieved from the verified match"
    elif not checked:
        outcome = "missing_zip"
        detail = ""
    else:
        outcome = "validated"
        detail = ""
    return result_item(
        listing,
        outcome=outcome,
        matched_address=preview["matched_address"] or "",
        latitude=preview["latitude"],
        longitude=preview["longitude"],
        warning=preview["warning"] or "",
        detail=detail,
        zip_checked=checked,
        zip_status=status_text,
        provider=preview.get("provider") or "",
    )


def _cancelled_items(listings) -> list[dict]:
    return [
        result_item(
            listing,
            outcome="cancelled",
            detail="Cancelled before this address was checked.",
        )
        for listing in listings
    ]


def run_previews(listings, client_ip: str, batch_id: int, operation_id: str) -> dict:
    results = []
    cancelled = False
    for index, listing in enumerate(listings):
        if operation_cancelled(batch_id, operation_id):
            cancelled = True
            results.extend(_cancelled_items(listings[index:]))
            break
        listing.refresh_from_db()
        results.append(preview_one(listing, client_ip))
    completed = sum(1 for item in results if item["outcome"] != "cancelled")
    return {
        "completed": completed,
        "total": len(listings),
        "cancelled": cancelled,
        "results": results,
    }


def _listing_snapshot(listing):
    return (
        listing.address,
        listing.city,
        listing.state,
        listing.status,
        listing.latitude,
        listing.longitude,
        listing.category,
        listing.import_source_category,
    )


def _lock_listing(listing_id: int):
    queryset = Listing.objects.filter(pk=listing_id)
    if connection.features.has_select_for_update:
        queryset = queryset.select_for_update()
    return queryset.get()


def approve_one(listing, payload, client_ip: str, actor) -> dict:
    if listing.status != Listing.Status.DRAFT:
        return result_item(
            listing,
            outcome="rejected",
            detail="Only drafts can be approved.",
        )
    if has_coordinates(listing):
        return result_item(
            listing,
            outcome="skipped",
            detail="This draft already has coordinates.",
        )
    if not (listing.address or "").strip() or not (listing.city or "").strip() or not (listing.state or "").strip():
        return result_item(
            listing,
            outcome="rejected",
            detail="A street address, city, and state are required.",
        )
    if payload.get("stored_address") != stored_address(listing):
        return result_item(
            listing,
            outcome="stale",
            detail="The address changed. Preview the location again before approving.",
        )
    before = _listing_snapshot(listing)
    try:
        preview = preview_address(
            address=listing.address,
            city=listing.city,
            state=listing.state,
            client_ip=client_ip,
        )
    except GeocodeRateLimitError as exc:
        return _provider_error(listing, str(exc))
    except GeocodeUpstreamError as exc:
        return _provider_error(listing, str(exc))
    except Exception:
        logger.exception("Location approval preview failed for listing %s", listing.id)
        return _provider_error(listing, "The location provider could not be reached.")
    checked, status_text = zip_status(listing)
    matched_zip = preview.get("matched_zip") or ""
    if not preview["acceptable"]:
        return result_item(
            listing,
            outcome="rejected",
            detail=preview["warning"] or "This location is not an acceptable match.",
            matched_address=preview["matched_address"] or "",
            latitude=preview["latitude"],
            longitude=preview["longitude"],
            warning=preview["warning"] or "",
            provider=preview.get("provider") or "",
        )
    if not checked and not matched_zip and payload.get("acknowledge_unchecked_zip") is not True:
        return result_item(
            listing,
            outcome="acknowledgment_required",
            detail="Confirm that the ZIP code was not checked before approving this location.",
            matched_address=preview["matched_address"] or "",
            latitude=preview["latitude"],
            longitude=preview["longitude"],
            warning=preview["warning"] or "",
            zip_checked=False,
            zip_status=status_text,
            provider=preview.get("provider") or "",
        )
    if not _same_coordinate(payload.get("latitude"), preview["latitude"]) or not _same_coordinate(
        payload.get("longitude"), preview["longitude"]
    ):
        return result_item(
            listing,
            outcome="stale",
            detail="The proposed location changed. Preview the location again before approving.",
            matched_address=preview["matched_address"] or "",
            latitude=preview["latitude"],
            longitude=preview["longitude"],
            warning=preview["warning"] or "",
            provider=preview.get("provider") or "",
        )
    with transaction.atomic():
        locked = _lock_listing(listing.id)
        if has_coordinates(locked):
            return result_item(
                locked,
                outcome="skipped",
                detail="This draft already has coordinates.",
            )
        if _listing_snapshot(locked) != before:
            return result_item(
                locked,
                outcome="stale",
                detail="The listing changed. Preview the location again before approving.",
            )
        updated_address = address_with_retrieved_zip(locked.address, matched_zip if not checked else "")
        locked.latitude = preview["latitude"]
        locked.longitude = preview["longitude"]
        update_fields = ["latitude", "longitude", "updated_at"]
        if updated_address != locked.address:
            locked.address = updated_address
            update_fields.append("address")
        locked.save(update_fields=update_fields)
        locked.refresh_from_db()
        if (
            locked.address != updated_address
            or locked.city != before[1]
            or locked.state != before[2]
            or locked.status != before[3]
            or locked.category != before[6]
            or locked.import_source_category != before[7]
        ):
            locked.address = before[0]
            locked.latitude = before[4]
            locked.longitude = before[5]
            locked.save(update_fields=["address", "latitude", "longitude", "updated_at"])
            return result_item(
                locked,
                outcome="rejected",
                detail="Location approval changed more than coordinates.",
            )
    log_admin_action(
        actor=actor,
        action_type="business.location_bulk_approve",
        object_type="listing",
        object_id=locked.id,
        summary=f"Approved coordinates for {locked.business_name or locked.title}",
    )
    return result_item(
        locked,
        outcome="approved",
        matched_address=preview["matched_address"] or "",
        latitude=locked.latitude,
        longitude=locked.longitude,
        warning=preview["warning"] or "",
        provider=preview.get("provider") or "",
    )


def run_approvals(listings, payloads, client_ip: str, actor, batch_id: int, operation_id: str) -> dict:
    by_id = {item["listing_id"]: item for item in payloads}
    results = []
    cancelled = False
    for index, listing in enumerate(listings):
        if operation_cancelled(batch_id, operation_id):
            cancelled = True
            results.extend(_cancelled_items(listings[index:]))
            break
        listing.refresh_from_db()
        results.append(approve_one(listing, by_id[listing.id], client_ip, actor))
    completed = sum(1 for item in results if item["outcome"] != "cancelled")
    return {
        "completed": completed,
        "total": len(listings),
        "cancelled": cancelled,
        "results": results,
    }
