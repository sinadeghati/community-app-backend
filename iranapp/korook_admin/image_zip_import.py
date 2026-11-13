"""Preview and import admin-supplied business images from a ZIP archive.

Folders are matched by import_source_id. This module does not download images.
"""

from __future__ import annotations

import csv
import hashlib
import io
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.db import transaction
from PIL import Image, UnidentifiedImageError

from korook_admin.gallery_order import read_gallery_order, write_gallery_order
from korook_admin.image_validation import ALLOWED_IMAGE_EXTENSIONS
from listings.models import Listing, ListingImage

MAX_ZIP_BYTES = 30 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 80 * 1024 * 1024
MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_ZIP_FILES = 400
_IGNORED_NAMES = {"__macosx", ".ds_store", "thumbs.db"}


class ImageArchiveError(Exception):
    """The ZIP cannot be previewed."""


@dataclass
class PlannedImage:
    path: str
    source_id: str
    listing_id: int
    business_name: str
    role: str
    action: str
    reason: str
    content: bytes
    extension: str
    digest: str


@dataclass
class ImageZipPlan:
    files: list[dict]
    errors: list[dict]
    missing: list[dict]
    planned: list[PlannedImage] = field(default_factory=list)

    @property
    def create_count(self) -> int:
        return sum(1 for item in self.planned if item.action == "create")

    @property
    def replace_count(self) -> int:
        return sum(1 for item in self.planned if item.action == "replace")

    @property
    def duplicate_count(self) -> int:
        return sum(1 for item in self.files if item["action"] == "skip_duplicate")

    @property
    def preserved_count(self) -> int:
        return sum(1 for item in self.files if item["action"] == "skip_existing")


def source_ids_in_batch_csv(csv_text: str) -> set[str]:
    reader = csv.DictReader(io.StringIO(csv_text or ""))
    found: set[str] = set()
    for row in reader:
        source_id = (row.get("source_id") or "").strip()
        if source_id:
            found.add(source_id)
    return found


def build_image_zip_plan(
    archive: bytes,
    *,
    batch_source_ids: set[str],
    replace_existing: bool,
) -> ImageZipPlan:
    if not archive:
        raise ImageArchiveError("ZIP file is empty.")
    if len(archive) > MAX_ZIP_BYTES:
        raise ImageArchiveError("ZIP file exceeds 30 MB.")
    try:
        archive_file = zipfile.ZipFile(io.BytesIO(archive))
    except zipfile.BadZipFile as exc:
        raise ImageArchiveError("Upload must be a valid ZIP archive.") from exc

    listings = {
        listing.import_source_id: listing
        for listing in Listing.objects.filter(import_source_id__in=batch_source_ids)
        if listing.import_source_id
    }
    existing_hashes = {
        listing.id: _existing_hashes(listing) for listing in listings.values()
    }
    errors: list[dict] = []
    grouped: dict[str, list[tuple[str, str, str, bytes, str]]] = {}
    seen_paths: set[str] = set()
    uncompressed = 0
    file_count = 0

    for info in archive_file.infolist():
        if info.is_dir():
            continue
        path = info.filename.replace("\\", "/").strip("/")
        parts = _safe_parts(path)
        if parts is None:
            errors.append({"path": path or info.filename, "reason": "unsafe ZIP path"})
            continue
        if any(part.casefold() in _IGNORED_NAMES or part.startswith(".") for part in parts):
            continue
        if info.flag_bits & 0x1:
            errors.append({"path": path, "reason": "encrypted ZIP entries are not supported"})
            continue
        file_count += 1
        if file_count > MAX_ZIP_FILES:
            raise ImageArchiveError("ZIP contains more than 400 files.")
        if info.file_size > MAX_IMAGE_BYTES:
            errors.append({"path": path, "reason": "file exceeds 8 MB"})
            continue
        uncompressed += info.file_size
        if uncompressed > MAX_UNCOMPRESSED_BYTES:
            raise ImageArchiveError("ZIP expands beyond 80 MB.")
        if path.casefold() in seen_paths:
            errors.append({"path": path, "reason": "duplicate path in the archive"})
            continue
        seen_paths.add(path.casefold())
        parsed = _parse_image_path(parts)
        if parsed is None:
            errors.append(
                {
                    "path": path,
                    "reason": "path must be source-id/logo, source-id/cover, or source-id/gallery",
                }
            )
            continue
        source_id, role = parsed
        if source_id not in batch_source_ids:
            errors.append({"path": path, "reason": "source id is not in this CSV batch"})
            continue
        listing = listings.get(source_id)
        if listing is None:
            errors.append(
                {
                    "path": path,
                    "reason": "no imported business has this source id",
                }
            )
            continue
        data = archive_file.read(info)
        if len(data) > MAX_IMAGE_BYTES:
            errors.append({"path": path, "reason": "file exceeds 8 MB"})
            continue
        extension = Path(parts[-1]).suffix.lower()
        content_error = _image_content_error(data, extension)
        if content_error:
            errors.append({"path": path, "reason": content_error})
            continue
        grouped.setdefault(source_id, []).append(
            (path, role, extension, data, hashlib.sha256(data).hexdigest())
        )

    files: list[dict] = []
    planned: list[PlannedImage] = []
    folders_with_files: set[str] = set()
    for source_id, items in grouped.items():
        listing = listings[source_id]
        folders_with_files.add(source_id)
        known = set(existing_hashes.get(listing.id, set()))
        files.extend(
            _plan_role_group(
                listing=listing,
                source_id=source_id,
                role=ListingImage.Role.LOGO,
                items=[item for item in items if item[1] == ListingImage.Role.LOGO],
                known=known,
                replace_existing=replace_existing,
                planned=planned,
            )
        )
        files.extend(
            _plan_role_group(
                listing=listing,
                source_id=source_id,
                role=ListingImage.Role.COVER,
                items=[item for item in items if item[1] == ListingImage.Role.COVER],
                known=known,
                replace_existing=replace_existing,
                planned=planned,
            )
        )
        for item in items:
            if item[1] != ListingImage.Role.GALLERY:
                continue
            path, role, extension, data, digest = item
            if digest in known:
                files.append(_file_row(path, source_id, listing, role, "skip_duplicate", "same image is already stored"))
                continue
            known.add(digest)
            planned_item = PlannedImage(
                path=path,
                source_id=source_id,
                listing_id=listing.id,
                business_name=listing.business_name or listing.title,
                role=role,
                action="create",
                reason="",
                content=data,
                extension=extension,
                digest=digest,
            )
            planned.append(planned_item)
            files.append(_file_row(path, source_id, listing, role, "create", ""))

    for row in files:
        if row["action"] == "error":
            errors.append({"path": row["path"], "reason": row["reason"]})
    missing = []
    for source_id, listing in listings.items():
        if source_id in folders_with_files:
            continue
        missing.append(
            {
                "source_id": source_id,
                "listing_id": listing.id,
                "business_name": listing.business_name or listing.title,
                "reason": "no images in the archive for this source id",
            }
        )
    return ImageZipPlan(files=files, errors=errors, missing=missing, planned=planned)


def apply_image_zip_plan(plan: ImageZipPlan, *, uploaded_by) -> int:
    created = 0
    with transaction.atomic():
        gallery_additions: dict[int, list[int]] = {}
        for item in plan.planned:
            if item.action not in {"create", "replace"}:
                continue
            listing = Listing.objects.select_for_update().get(pk=item.listing_id)
            image = ListingImage.objects.create(
                listing=listing,
                image=ContentFile(
                    item.content,
                    name=f"zip-{_slug(item.source_id)}-{item.role}-{item.digest[:10]}{item.extension}",
                ),
                role=item.role,
                uploaded_by=uploaded_by,
                media_status=ListingImage.MediaStatus.ACTIVE,
            )
            if item.action == "replace":
                _demote_other_role(listing, item.role, keep_id=image.id)
            if item.role == ListingImage.Role.GALLERY or item.action == "replace":
                gallery_additions.setdefault(listing.id, [])
            if item.role == ListingImage.Role.GALLERY:
                gallery_additions.setdefault(listing.id, []).append(image.id)
            created += 1
        for listing_id, image_ids in gallery_additions.items():
            if not image_ids:
                continue
            listing = Listing.objects.get(pk=listing_id)
            order = read_gallery_order(listing)
            for image_id in image_ids:
                if image_id not in order:
                    order.append(image_id)
            write_gallery_order(listing, order)
    return created


def _plan_role_group(*, listing, source_id, role, items, known, replace_existing, planned):
    rows = []
    if len(items) > 1:
        for path, item_role, _extension, _data, _digest in items:
            rows.append(
                _file_row(
                    path,
                    source_id,
                    listing,
                    item_role,
                    "error",
                    f"multiple {role} files; none were selected",
                )
            )
        return rows
    if not items:
        return rows
    path, item_role, extension, data, digest = items[0]
    has_role = listing.images.filter(
        role=role,
        media_status=ListingImage.MediaStatus.ACTIVE,
    ).exists()
    if digest in known:
        rows.append(_file_row(path, source_id, listing, role, "skip_duplicate", "same image is already stored"))
        return rows
    if has_role and not replace_existing:
        rows.append(
            _file_row(
                path,
                source_id,
                listing,
                role,
                "skip_existing",
                f"existing {role} was preserved",
            )
        )
        return rows
    action = "replace" if has_role else "create"
    known.add(digest)
    planned.append(
        PlannedImage(
            path=path,
            source_id=source_id,
            listing_id=listing.id,
            business_name=listing.business_name or listing.title,
            role=role,
            action=action,
            reason="replaces the current file; the previous image is kept as gallery" if action == "replace" else "",
            content=data,
            extension=extension,
            digest=digest,
        )
    )
    rows.append(_file_row(path, source_id, listing, role, action, planned[-1].reason))
    return rows


def _file_row(path, source_id, listing, role, action, reason):
    return {
        "path": path,
        "source_id": source_id,
        "listing_id": listing.id,
        "business_name": listing.business_name or listing.title,
        "role": role,
        "action": action,
        "reason": reason,
    }


def _existing_hashes(listing: Listing) -> set[str]:
    digests = set()
    for image in listing.images.all():
        if not image.image:
            continue
        try:
            with default_storage.open(image.image.name, "rb") as handle:
                digests.add(hashlib.sha256(handle.read()).hexdigest())
        except (FileNotFoundError, OSError):
            continue
    return digests


def _demote_other_role(listing, role, *, keep_id: int) -> None:
    ListingImage.objects.filter(listing=listing, role=role).exclude(pk=keep_id).update(
        role=ListingImage.Role.GALLERY
    )


def _safe_parts(path: str) -> list[str] | None:
    if not path or path.startswith("/") or re.match(r"^[A-Za-z]:", path):
        return None
    parts = []
    for part in path.split("/"):
        if part in ("", "."):
            continue
        if part == ".." or "/" in part or "\\" in part:
            return None
        parts.append(part)
    if not parts:
        return None
    return parts


def _parse_image_path(parts: list[str]) -> tuple[str, str] | None:
    gallery_folder = False
    if len(parts) == 2:
        source_id, filename = parts
    elif len(parts) == 3 and parts[1].casefold() == "gallery":
        source_id, filename = parts[0], parts[2]
        gallery_folder = True
    else:
        return None
    extension = Path(filename).suffix.lower()
    if extension not in ALLOWED_IMAGE_EXTENSIONS:
        return None
    stem = Path(filename).stem.casefold()
    if gallery_folder or stem == "gallery" or stem.startswith("gallery-") or stem.startswith("gallery_"):
        return source_id, ListingImage.Role.GALLERY
    if stem in {ListingImage.Role.LOGO, ListingImage.Role.COVER}:
        return source_id, stem
    return None


def _image_content_error(data: bytes, extension: str) -> str | None:
    if extension not in ALLOWED_IMAGE_EXTENSIONS:
        return "unsupported image type"
    if not data:
        return "file is empty"
    try:
        with Image.open(io.BytesIO(data)) as image:
            image.verify()
        with Image.open(io.BytesIO(data)) as image:
            image.load()
            width, height = image.size
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError):
        return "file is not a valid PNG, JPEG, or WEBP image"
    if width < 1 or height < 1:
        return "image has no pixels"
    return None


def _slug(source_id: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "-", source_id).strip("-")
    return (cleaned or "business")[:40]
