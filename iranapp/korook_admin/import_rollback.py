"""Delete only the draft listings created by one saved import batch."""

import logging
import os
from dataclasses import dataclass, field
from datetime import timedelta

from django.core.files.storage import default_storage
from django.db import transaction
from django.utils import timezone

from korook_admin.audit import log_admin_action
from korook_admin.business_deletion import exclusive_media_names
from korook_platform.models import BusinessImportBatch
from listings.models import Listing, ListingImage
from listings.unclaimed import UNCLAIMED_LISTING_USERNAME


logger = logging.getLogger(__name__)

# Listings are created during apply, and applied_at is stamped when that run
# finishes. A legacy listing must fall in the 10 minutes ending at applied_at.
# If applied_at is missing, the only timestamp is batch.created_at, and the
# window is the 10 minutes after that timestamp.
LEGACY_IMPORT_WINDOW = timedelta(minutes=10)
LEGACY_VERIFIED = "Legacy batch ownership verified."
STORED_ID_VERIFIED = "Stored listing id"
_ENABLED_VALUES = {"1", "true", "yes", "on"}


class RollbackError(Exception):
    pass


class RollbackNotAllowed(RollbackError):
    pass


class RollbackConfirmationError(RollbackError):
    pass


@dataclass
class RollbackPlan:
    eligible: list[tuple[dict, Listing, dict]] = field(default_factory=list)
    skipped: list[dict] = field(default_factory=list)

    @property
    def eligible_count(self) -> int:
        return len(self.eligible)

    @property
    def skipped_count(self) -> int:
        return len(self.skipped)


def import_rollback_enabled() -> bool:
    """Default deny. Only an explicit true flag allows rollback."""
    raw = os.environ.get("KOROOK_IMPORT_ROLLBACK_ENABLED")
    if raw is None:
        return False
    return raw.strip().casefold() in _ENABLED_VALUES


def confirmation_phrase(eligible_count: int) -> str:
    return f"DELETE {eligible_count} DRAFTS"


def _normalize_text(value) -> str:
    return " ".join(str(value or "").split()).casefold()


def _skip(row: dict, listing_id, reason: str) -> dict:
    return {
        "listing_id": listing_id,
        "source_id": str(row.get("source_id") or ""),
        "reason": reason,
    }


def _stored_listing_id(row: dict) -> int | None:
    raw = row.get("listing_id")
    if isinstance(raw, bool) or raw in (None, ""):
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def _ineligible_reason(listing: Listing) -> str | None:
    if listing.status == Listing.Status.PUBLISHED:
        return "published"
    if listing.status == Listing.Status.HIDDEN:
        return "hidden"
    if listing.status != Listing.Status.DRAFT:
        return f"status is {listing.status}"
    if listing.owner_id is not None or listing.claims.exists():
        return "claimed"
    if getattr(listing.user, "username", "") != UNCLAIMED_LISTING_USERNAME:
        return "transferred to another account"
    if listing.events.exists():
        return "has events"
    if listing.content_reports.exists():
        return "has reports"
    if listing.promotions.exists():
        return "has promotions"
    return None


def _claimed_by_other_batch(batch: BusinessImportBatch, listing: Listing, source_id: str) -> bool:
    others = BusinessImportBatch.objects.exclude(pk=batch.pk).defer("source_csv")
    for other in others:
        for row in other.created_rows or []:
            if not isinstance(row, dict):
                continue
            if source_id and str(row.get("source_id") or "") == source_id:
                return True
            other_listing_id = _stored_listing_id(row)
            if other_listing_id is not None and other_listing_id == listing.id:
                return True
    return False


def _listings_for_source_id(source_id: str) -> list[Listing]:
    return list(Listing.objects.filter(import_source_id=source_id).order_by("id")[:2])


def _import_window(batch: BusinessImportBatch):
    if batch.applied_at is not None:
        return batch.applied_at - LEGACY_IMPORT_WINDOW, batch.applied_at
    if batch.created_at is not None:
        return batch.created_at, batch.created_at + LEGACY_IMPORT_WINDOW
    return None


def _proof(batch: BusinessImportBatch, row: dict, listing: Listing, verification: str) -> dict:
    imported_at = batch.applied_at or batch.created_at
    return {
        "source_id": str(row.get("source_id") or listing.import_source_id or ""),
        "listing_id": listing.id,
        "normalized_name": _normalize_text(listing.business_name),
        "category": listing.category,
        "listing_created_at": listing.created_at.isoformat() if listing.created_at else None,
        "batch_imported_at": imported_at.isoformat() if imported_at else None,
        "verification": verification,
    }


def _extra_snapshot_reason(row: dict, listing: Listing) -> str | None:
    checks = (
        ("address", listing.address, "address does not match"),
        ("source_category", listing.import_source_category, "source category does not match"),
        ("city", listing.city, "city does not match"),
        ("state", listing.state, "state does not match"),
    )
    for key, actual, reason in checks:
        if key not in row or row.get(key) in (None, ""):
            continue
        if _normalize_text(actual) != _normalize_text(row.get(key)):
            return reason
    return None


def _resolve_stored_listing(row: dict) -> tuple[Listing | None, str | None, dict | None]:
    listing_id = _stored_listing_id(row)
    if listing_id is None:
        return None, "stored listing id is unavailable", None
    listing = Listing.objects.filter(pk=listing_id).first()
    if listing is None:
        return None, "already deleted", None
    source_id = str(row.get("source_id") or "")
    if source_id and (listing.import_source_id or "") != source_id:
        return listing, "does not match this import batch", None
    reason = _ineligible_reason(listing)
    if reason:
        return listing, reason, None
    return listing, None, None


def _resolve_legacy_listing(batch: BusinessImportBatch, row: dict) -> tuple[Listing | None, str | None, dict | None]:
    if batch.applied_at is None and batch.created_at is None:
        return None, "batch import timestamp is unavailable", None
    if batch.applied_at is None:
        return None, "batch import was not applied", None
    source_id = str(row.get("source_id") or "").strip()
    if not source_id:
        return None, "source id is missing", None
    matches = _listings_for_source_id(source_id)
    if len(matches) == 0:
        return None, "no listing has this source id", None
    if len(matches) != 1:
        return None, "source id matches more than one business", None
    listing = matches[0]
    if not str(row.get("business_name") or "").strip():
        return listing, "business name is missing from the import row", None
    if _normalize_text(listing.business_name) != _normalize_text(row.get("business_name")):
        return listing, "business name does not match", None
    if not str(row.get("category") or "").strip():
        return listing, "category is missing from the import row", None
    if listing.category.strip() != str(row.get("category") or "").strip():
        return listing, "category does not match", None
    extra = _extra_snapshot_reason(row, listing)
    if extra:
        return listing, extra, None
    window = _import_window(batch)
    if window is None or listing.created_at is None or not (window[0] <= listing.created_at <= window[1]):
        return listing, "listing was created outside the import window", None
    if batch.created_at is not None and listing.created_at < batch.created_at:
        return listing, "listing was created outside the import window", None
    reason = _ineligible_reason(listing)
    if reason:
        return listing, reason, None
    if _claimed_by_other_batch(batch, listing, source_id):
        return listing, "linked to another import batch", None
    return listing, None, _proof(batch, row, listing, LEGACY_VERIFIED)


def _resolve_listing(batch: BusinessImportBatch, row: dict) -> tuple[Listing | None, str | None, dict | None]:
    # A stored listing id, even when blank or no longer present, never falls
    # back to a source_id search.
    if "listing_id" in row:
        listing, reason, _stored = _resolve_stored_listing(row)
        if reason or listing is None:
            return listing, reason, None
        return listing, None, _proof(batch, row, listing, STORED_ID_VERIFIED)
    return _resolve_legacy_listing(batch, row)


def plan_rollback(batch: BusinessImportBatch) -> RollbackPlan:
    plan = RollbackPlan()
    seen_ids: set[int] = set()
    for row in batch.created_rows or []:
        if not isinstance(row, dict):
            continue
        listing, reason, proof = _resolve_listing(batch, row)
        listing_id = listing.id if listing is not None else row.get("listing_id")
        if reason or proof is None or listing is None:
            plan.skipped.append(_skip(row, listing_id, reason or "listing could not be verified"))
            continue
        if listing.id in seen_ids:
            plan.skipped.append(_skip(row, listing.id, "duplicate batch row"))
            continue
        seen_ids.add(listing.id)
        plan.eligible.append((row, listing, proof))
    return plan


def _delete_storage_after_commit(listing_id: int, names: list[str]) -> None:
    for name in names:
        if ListingImage.objects.filter(image=name).exists():
            logger.error(
                "Post-commit storage cleanup skipped for listing %s file %s "
                "because another listing still references it",
                listing_id,
                name,
            )
            continue
        try:
            default_storage.delete(name)
        except Exception as exc:
            logger.exception(
                "Post-commit storage cleanup failed for listing %s file %s: %s",
                listing_id,
                name,
                exc,
            )


def delete_listing_and_schedule_media(listing: Listing) -> list[str]:
    """Delete the listing inside the open transaction and remove files after commit."""
    names = exclusive_media_names(listing)
    listing_id = listing.id
    listing.delete()
    if names:
        filenames = list(names)
        transaction.on_commit(
            lambda: _delete_storage_after_commit(listing_id, filenames)
        )
    return names


def rollback_imported_drafts(*, batch: BusinessImportBatch, actor, confirmation: str) -> BusinessImportBatch:
    if not import_rollback_enabled():
        raise RollbackNotAllowed("Import rollback is disabled.")

    with transaction.atomic():
        # Do not select_related the nullable rolled_back_by user. PostgreSQL
        # rejects FOR UPDATE when that outer join is included, which made the
        # Staging rollback POST return 500 before any listing was deleted.
        locked = (
            BusinessImportBatch.objects.select_for_update()
            .filter(pk=batch.pk)
            .first()
        )
        if locked is None:
            raise RollbackError("Not found.")
        current = plan_rollback(locked)
        expected = confirmation_phrase(current.eligible_count)
        if confirmation != expected:
            raise RollbackConfirmationError(f"Type {expected} to confirm.")

        deleted_ids: list[int] = []
        verified: list[dict] = []
        skipped = list(current.skipped)
        for row, listing, _proof_row in current.eligible:
            locked_listing = Listing.objects.select_for_update().filter(pk=listing.pk).first()
            if locked_listing is None:
                skipped.append(
                    {
                        "listing_id": listing.pk,
                        "source_id": str(row.get("source_id") or ""),
                        "reason": "already deleted",
                    }
                )
                continue
            relisted, reason, proof = _resolve_listing(locked, row)
            if reason or proof is None or relisted is None or relisted.id != locked_listing.id:
                skipped.append(_skip(row, locked_listing.id, reason or "listing could not be verified"))
                continue
            verified.append(proof)
            delete_listing_and_schedule_media(locked_listing)
            deleted_ids.append(listing.pk)

        previous_ids = [
            int(item)
            for item in (locked.rollback_deleted_ids or [])
            if isinstance(item, int) or (isinstance(item, str) and str(item).isdigit())
        ]
        combined_ids = list(dict.fromkeys([*previous_ids, *deleted_ids]))
        locked.rollback_deleted_ids = combined_ids
        locked.rollback_deleted_count = len(combined_ids)
        locked.last_rollback_deleted_count = len(deleted_ids)
        if deleted_ids or locked.rolled_back_at is None:
            locked.rollback_skipped = skipped
            locked.rollback_skipped_count = len(skipped)
        if locked.rolled_back_at is None or deleted_ids:
            locked.rolled_back_at = timezone.now()
            locked.rolled_back_by = actor
        locked.save()
        log_admin_action(
            actor=actor,
            action_type="business_import.rollback_drafts",
            object_type="business_import_batch",
            object_id=locked.id,
            summary=(
                f"Rolled back {locked.filename}: deleted {len(deleted_ids)}, "
                f"skipped {len(skipped)}"
            )[:500],
            before_state={
                "created_row_count": len(locked.created_rows or []),
                "proof": verified,
            },
            after_state={
                "environment": os.environ.get("RAILWAY_ENVIRONMENT_NAME", ""),
                "rollback_enabled": os.environ.get("KOROOK_IMPORT_ROLLBACK_ENABLED", ""),
                "deleted_listing_ids": deleted_ids,
                "skipped": skipped,
                "rolled_back_at": locked.rolled_back_at.isoformat() if locked.rolled_back_at else None,
                "rolled_back_by": getattr(actor, "username", ""),
            },
        )
        return locked
