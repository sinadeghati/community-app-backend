"""Delete a business and the media files that belong only to it."""

from django.core.files.storage import default_storage

from listings.models import Listing, ListingImage


class MediaCleanupError(Exception):
    """Storage cleanup stopped before the business record could be removed."""

    def __init__(self, deleted_files: list[str], failed_file: str, reason: str):
        self.deleted_files = deleted_files
        self.failed_file = failed_file
        self.reason = reason
        super().__init__(reason)


def partial_cleanup_message(error: MediaCleanupError) -> str:
    count = len(error.deleted_files)
    if count == 0:
        removed = "No media files were removed."
    elif count == 1:
        removed = "1 media file was removed before the error."
    else:
        removed = f"{count} media files were removed before the error."
    return f"Media cleanup failed. The business was not deleted. {removed}"


def exclusive_media_names(listing: Listing) -> list[str]:
    """Storage paths used by this business and by no other business."""
    names: list[str] = []
    seen: set[str] = set()
    for image in listing.images.all():
        name = (image.image.name or "").strip()
        if not name or name in seen:
            continue
        seen.add(name)
        names.append(name)
    if not names:
        return []
    shared = set(
        ListingImage.objects.filter(image__in=names)
        .exclude(listing_id=listing.id)
        .values_list("image", flat=True)
    )
    return [name for name in names if name not in shared]


def delete_business_and_media(listing: Listing) -> list[str]:
    """Remove exclusive media, then the business. Shared files stay on disk.

    The owner account, placeholder account, and import history are not deleted.
    A storage error leaves the business record in place.
    """
    deleted: list[str] = []
    for name in exclusive_media_names(listing):
        if ListingImage.objects.filter(image=name).exclude(listing_id=listing.id).exists():
            continue
        try:
            default_storage.delete(name)
        except Exception as exc:
            raise MediaCleanupError(deleted, name, str(exc)) from exc
        deleted.append(name)
    try:
        listing.delete()
    except Exception as exc:
        raise MediaCleanupError(
            deleted,
            "",
            "The business record could not be deleted.",
        ) from exc
    return deleted
