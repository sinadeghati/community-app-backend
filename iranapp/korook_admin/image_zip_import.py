"""Preview and import admin-supplied business images from a ZIP archive.

Folders are matched by import_source_id. This module does not download images.
"""

from __future__ import annotations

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
from listings.business_import import (
    ImportFileError,
    image_targets_for_csv,
    normalize_match_label,
    parse_business_csv_content,
)
from listings.models import Listing, ListingImage

MAX_ZIP_BYTES = 30 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 80 * 1024 * 1024
MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_ZIP_FILES = 400
_IGNORED_NAMES = {"__macosx", ".ds_store", "thumbs.db"}
_ROLE_TOKENS = {"logo", "cover", "hero", "banner", "gallery", "image", "photo", "img"}
_DIGEST_IN_NAME = re.compile(r"([0-9a-f]{64})(?=\.[A-Za-z0-9]+$)")


class ImageArchiveError(Exception):
    """The ZIP cannot be previewed."""


@dataclass
class _Incoming:
    path: str
    source_id: str
    listing: Listing | None
    role: str
    match_method: str
    extension: str
    data: bytes
    digest: str
    review_reason: str = ""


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
    match_method: str = ""


@dataclass
class ImageZipPlan:
    files: list[dict]
    errors: list[dict]
    missing: list[dict]
    planned: list[PlannedImage] = field(default_factory=list)
    reviewable: list[PlannedImage] = field(default_factory=list)
    candidates: dict[int, Listing] = field(default_factory=dict)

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
    try:
        rows = parse_business_csv_content((csv_text or "").encode("utf-8"))
    except ImportFileError:
        return set()
    found: set[str] = set()
    for _row_number, cells in rows:
        source_id = (cells.get("source_id") or "").strip()
        if source_id:
            found.add(source_id)
    return found


def build_image_zip_plan(
    archive: bytes,
    *,
    batch_source_ids: set[str],
    replace_existing: bool,
    csv_text: str = "",
) -> ImageZipPlan:
    if not archive:
        raise ImageArchiveError("ZIP file is empty.")
    if len(archive) > MAX_ZIP_BYTES:
        raise ImageArchiveError("ZIP file exceeds 30 MB.")
    try:
        archive_file = zipfile.ZipFile(io.BytesIO(archive))
    except zipfile.BadZipFile as exc:
        raise ImageArchiveError("Upload must be a valid ZIP archive.") from exc
    try:
        targets = image_targets_for_csv(csv_text) if csv_text else None
    except ImportFileError as exc:
        raise ImageArchiveError(str(exc)) from exc
    candidates = targets.listings if targets else {}
    aliases = targets.aliases if targets else {}

    listings = {
        listing.import_source_id: listing
        for listing in Listing.objects.filter(import_source_id__in=batch_source_ids)
        if listing.import_source_id
    }
    for listing in candidates.values():
        if listing.import_source_id:
            listings.setdefault(listing.import_source_id, listing)
    known_by_listing = {
        listing.id: _existing_hashes(listing)
        for listing in {item.id: item for item in [*listings.values(), *candidates.values()]}.values()
    }
    errors: list[dict] = []
    incoming: list[_Incoming] = []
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
        extension = Path(parts[-1]).suffix.lower()
        parsed = _parse_image_path(parts)
        flat = parsed is None and len(parts) == 1 and extension in ALLOWED_IMAGE_EXTENSIONS
        if parsed is None and not flat:
            errors.append(
                {
                    "path": path,
                    "reason": "path must be source-id/logo, source-id/cover, or source-id/gallery",
                }
            )
            continue
        data = archive_file.read(info)
        if len(data) > MAX_IMAGE_BYTES:
            errors.append({"path": path, "reason": "file exceeds 8 MB"})
            continue
        content_error = _image_content_error(data, extension)
        if content_error:
            errors.append({"path": path, "reason": content_error})
            continue
        digest = hashlib.sha256(data).hexdigest()
        stored = _stored_bytes(data, extension)
        if parsed is not None:
            source_id, role = parsed
            listing, match_method, folder_error = _listing_for_folder(
                source_id, batch_source_ids, listings, candidates
            )
            if folder_error:
                errors.append({"path": path, "reason": folder_error})
                continue
            incoming.append(
                _Incoming(
                    path=path,
                    source_id=listing.import_source_id or source_id,
                    listing=listing,
                    role=role,
                    match_method=match_method,
                    extension=extension,
                    data=stored,
                    digest=digest,
                )
            )
            continue
        listing, match_method, review_reason = _match_flat_file(
            parts[-1], list(candidates.values()), aliases
        )
        incoming.append(
            _Incoming(
                path=path,
                source_id=(listing.import_source_id or "") if listing else "",
                listing=listing,
                role=_role_from_filename(parts[-1]),
                match_method=match_method,
                extension=extension,
                data=stored,
                digest=digest,
                review_reason=review_reason,
            )
        )

    files: list[dict] = []
    planned: list[PlannedImage] = []
    reviewable: list[PlannedImage] = []
    grouped: dict[int, list[_Incoming]] = {}
    for item in incoming:
        if item.listing is None or item.review_reason:
            reviewable.append(_as_planned(item, action="needs_review", reason=item.review_reason))
            files.append(
                _file_row(
                    item.path,
                    item.source_id,
                    item.listing,
                    item.role,
                    "needs_review",
                    item.review_reason,
                    item.match_method,
                )
            )
            continue
        grouped.setdefault(item.listing.id, []).append(item)

    for items in grouped.values():
        listing = items[0].listing
        source_id = items[0].source_id
        known = set(known_by_listing.get(listing.id, set()))
        files.extend(
            _plan_role_group(
                listing=listing,
                source_id=source_id,
                role=ListingImage.Role.LOGO,
                items=[item for item in items if item.role == ListingImage.Role.LOGO],
                known=known,
                replace_existing=replace_existing,
                planned=planned,
                reviewable=reviewable,
            )
        )
        files.extend(
            _plan_role_group(
                listing=listing,
                source_id=source_id,
                role=ListingImage.Role.COVER,
                items=[item for item in items if item.role == ListingImage.Role.COVER],
                known=known,
                replace_existing=replace_existing,
                planned=planned,
                reviewable=reviewable,
            )
        )
        for item in items:
            if item.role != ListingImage.Role.GALLERY:
                continue
            if item.digest in known:
                files.append(
                    _file_row(
                        item.path,
                        item.source_id,
                        listing,
                        item.role,
                        "skip_duplicate",
                        "same image is already stored",
                        item.match_method,
                    )
                )
                continue
            known.add(item.digest)
            planned.append(_as_planned(item, action="create", reason=""))
            files.append(
                _file_row(item.path, item.source_id, listing, item.role, "create", "", item.match_method)
            )

    for row in files:
        if row["action"] == "error":
            errors.append({"path": row["path"], "reason": row["reason"]})
    covered = {item.listing.id for item in incoming if item.listing is not None}
    missing = []
    for source_id, listing in listings.items():
        if listing.id in covered:
            continue
        missing.append(
            {
                "source_id": source_id,
                "listing_id": listing.id,
                "business_name": listing.business_name or listing.title,
                "reason": "no images in the archive for this source id",
            }
        )
    return ImageZipPlan(
        files=files,
        errors=errors,
        missing=missing,
        planned=planned,
        reviewable=reviewable,
        candidates=candidates,
    )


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
                    name=f"zip-{_slug(item.source_id)}-{item.role}-{item.digest}{item.extension}",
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


def apply_image_decisions(plan: ImageZipPlan, decisions, *, replace_existing: bool) -> None:
    """Approve unassigned files. Matched files are unchanged. Nothing is saved here."""
    if not decisions:
        return
    if not isinstance(decisions, list):
        raise ImageArchiveError("Image decisions must be a list.")
    review_by_path = {item.path: item for item in plan.reviewable}
    reserved = {
        (item.listing_id, item.role)
        for item in plan.planned
        if item.role in {ListingImage.Role.LOGO, ListingImage.Role.COVER}
        and item.action in {"create", "replace"}
    }
    problems: list[str] = []
    accepted: list[tuple[PlannedImage, Listing, str]] = []
    seen_paths: set[str] = set()
    for decision in decisions:
        if not isinstance(decision, dict):
            problems.append("Each image decision must include a path, listing, and role.")
            continue
        path = str(decision.get("path") or "")
        role = str(decision.get("role") or "")
        item = review_by_path.get(path)
        try:
            listing_id = int(decision.get("listing_id"))
        except (TypeError, ValueError):
            problems.append(f"{path or 'An image decision'} has no listing.")
            continue
        listing = plan.candidates.get(listing_id)
        if path in seen_paths:
            problems.append(f"{path} was approved more than once.")
            continue
        seen_paths.add(path)
        if item is None:
            problems.append(f"{path} is not an unassigned image.")
            continue
        if listing is None:
            problems.append(f"{path} does not match a business in this batch.")
            continue
        if role not in {
            ListingImage.Role.LOGO,
            ListingImage.Role.COVER,
            ListingImage.Role.GALLERY,
        }:
            problems.append(f"{path} has an invalid role.")
            continue
        if role in {ListingImage.Role.LOGO, ListingImage.Role.COVER} and (listing.id, role) in reserved:
            problems.append(f"Multiple {role} files were approved for the same business.")
            continue
        if role in {ListingImage.Role.LOGO, ListingImage.Role.COVER}:
            reserved.add((listing.id, role))
        accepted.append((item, listing, role))
    if problems:
        raise ImageArchiveError(" ".join(problems))
    for item, listing, role in accepted:
        known = _existing_hashes(listing)
        known.update(
            planned.digest
            for planned in plan.planned
            if planned.listing_id == listing.id
        )
        if item.digest in known:
            _update_file_row(
                plan,
                item.path,
                listing,
                role,
                "skip_duplicate",
                "same image is already stored",
                "manual",
            )
            continue
        has_role = role in {ListingImage.Role.LOGO, ListingImage.Role.COVER} and listing.images.filter(
            role=role,
            media_status=ListingImage.MediaStatus.ACTIVE,
        ).exists()
        if has_role and not replace_existing:
            _update_file_row(
                plan,
                item.path,
                listing,
                role,
                "skip_existing",
                f"existing {role} was preserved",
                "manual",
            )
            continue
        action = "replace" if has_role else "create"
        reason = (
            "replaces the current file; the previous image is kept as gallery"
            if action == "replace"
            else ""
        )
        plan.planned.append(
            PlannedImage(
                path=item.path,
                source_id=listing.import_source_id or item.source_id,
                listing_id=listing.id,
                business_name=listing.business_name or listing.title,
                role=role,
                action=action,
                reason=reason,
                content=item.content,
                extension=item.extension,
                digest=item.digest,
                match_method="manual",
            )
        )
        _update_file_row(plan, item.path, listing, role, action, reason, "manual")


def _plan_role_group(
    *, listing, source_id, role, items, known, replace_existing, planned, reviewable
):
    rows = []
    if len(items) > 1:
        reason = f"multiple {role} files; none were selected"
        for item in items:
            reviewable.append(_as_planned(item, action="needs_review", reason=reason))
            rows.append(
                _file_row(
                    item.path,
                    item.source_id or source_id,
                    listing,
                    item.role,
                    "needs_review",
                    reason,
                    item.match_method,
                )
            )
        return rows
    if not items:
        return rows
    item = items[0]
    has_role = listing.images.filter(
        role=role,
        media_status=ListingImage.MediaStatus.ACTIVE,
    ).exists()
    if item.digest in known:
        rows.append(
            _file_row(
                item.path,
                item.source_id or source_id,
                listing,
                role,
                "skip_duplicate",
                "same image is already stored",
                item.match_method,
            )
        )
        return rows
    if has_role and not replace_existing:
        rows.append(
            _file_row(
                item.path,
                item.source_id or source_id,
                listing,
                role,
                "skip_existing",
                f"existing {role} was preserved",
                item.match_method,
            )
        )
        return rows
    action = "replace" if has_role else "create"
    known.add(item.digest)
    planned_item = _as_planned(
        item,
        action=action,
        reason="replaces the current file; the previous image is kept as gallery" if action == "replace" else "",
    )
    planned.append(planned_item)
    rows.append(
        _file_row(
            item.path,
            item.source_id or source_id,
            listing,
            role,
            action,
            planned_item.reason,
            item.match_method,
        )
    )
    return rows


def _file_row(path, source_id, listing, role, action, reason, match_method=""):
    return {
        "path": path,
        "source_id": source_id or "",
        "listing_id": None if listing is None else listing.id,
        "business_name": "" if listing is None else (listing.business_name or listing.title),
        "role": role,
        "action": action,
        "reason": reason,
        "match_method": match_method,
    }


def _update_file_row(plan, path, listing, role, action, reason, match_method):
    for row in plan.files:
        if row["path"] != path:
            continue
        row.update(
            _file_row(
                path,
                listing.import_source_id or row.get("source_id", ""),
                listing,
                role,
                action,
                reason,
                match_method,
            )
        )
        return


def _existing_hashes(listing: Listing) -> set[str]:
    digests = set()
    for image in listing.images.all():
        if not image.image:
            continue
        name_match = _DIGEST_IN_NAME.search(image.image.name or "")
        if name_match:
            digests.add(name_match.group(1))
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


def _as_planned(item: _Incoming, *, action: str, reason: str) -> PlannedImage:
    listing = item.listing
    return PlannedImage(
        path=item.path,
        source_id=item.source_id,
        listing_id=0 if listing is None else listing.id,
        business_name="" if listing is None else (listing.business_name or listing.title),
        role=item.role,
        action=action,
        reason=reason,
        content=item.data,
        extension=item.extension,
        digest=item.digest,
        match_method=item.match_method,
    )


def _listing_for_folder(folder, batch_source_ids, by_source, candidates):
    listing = by_source.get(folder)
    if listing is not None:
        return listing, "source_id", ""
    if folder.isdigit():
        listing = candidates.get(int(folder))
        if listing is not None:
            return listing, "listing_id", ""
    if folder in batch_source_ids:
        return None, "", "no imported business has this source id"
    return None, "", "source id is not in this CSV batch"


def _match_flat_file(filename, candidates, aliases):
    source_hits = [
        listing
        for listing in candidates
        if listing.import_source_id
        and _filename_has_identifier(filename, listing.import_source_id)
    ]
    if len(source_hits) == 1:
        return source_hits[0], "source_id", ""
    if len(source_hits) > 1:
        return None, "", "more than one source id matches this file"
    id_hits = [
        listing
        for listing in candidates
        if _filename_has_identifier(filename, str(listing.id))
    ]
    if len(id_hits) == 1:
        return id_hits[0], "listing_id", ""
    if len(id_hits) > 1:
        return None, "", "more than one listing id matches this file"
    folded = normalize_match_label(_name_from_filename(filename))
    if not folded:
        return None, "", "no unique business match"
    name_hits = aliases.get(folded, [])
    if len(name_hits) == 1:
        return name_hits[0], "business_name", ""
    if len(name_hits) > 1:
        return None, "", "more than one business matches this name"
    return None, "", "no unique business match"


def _filename_tokens(filename: str) -> list[str]:
    return [
        token.casefold()
        for token in re.split(r"[^A-Za-z0-9]+", Path(filename).stem)
        if token
    ]


def _filename_has_identifier(filename: str, identifier: str) -> bool:
    ident_tokens = [
        token.casefold()
        for token in re.split(r"[^A-Za-z0-9]+", identifier)
        if token
    ]
    tokens = _filename_tokens(filename)
    if not ident_tokens or len(ident_tokens) > len(tokens):
        return False
    for start in range(len(tokens) - len(ident_tokens) + 1):
        if tokens[start : start + len(ident_tokens)] != ident_tokens:
            continue
        rest = tokens[:start] + tokens[start + len(ident_tokens) :]
        if all(token in _ROLE_TOKENS for token in rest):
            return True
    return False


def _name_from_filename(filename: str) -> str:
    return " ".join(token for token in _filename_tokens(filename) if token not in _ROLE_TOKENS)


def _role_from_filename(filename: str) -> str:
    tokens = set(_filename_tokens(filename))
    if "logo" in tokens:
        return ListingImage.Role.LOGO
    if tokens & {"cover", "hero", "banner"}:
        return ListingImage.Role.COVER
    return ListingImage.Role.GALLERY


def _stored_bytes(data: bytes, extension: str) -> bytes:
    try:
        with Image.open(io.BytesIO(data)) as image:
            if len(image.getexif()) == 0:
                return data
            clean = Image.frombytes(image.mode, image.size, image.tobytes())
    except (UnidentifiedImageError, OSError, ValueError):
        return data
    if extension in {".jpg", ".jpeg"} and clean.mode not in {"RGB", "L"}:
        clean = clean.convert("RGB")
    output = io.BytesIO()
    clean.save(output, format={".jpg": "JPEG", ".jpeg": "JPEG", ".png": "PNG", ".webp": "WEBP"}[extension])
    return output.getvalue()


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
