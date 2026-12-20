"""Save an optimized display image without discarding the original file."""

from __future__ import annotations

import os
from io import BytesIO
from uuid import uuid4

from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.utils import timezone
from PIL import Image, ImageOps, UnidentifiedImageError
from rest_framework.exceptions import ValidationError

from .image_validation import MAX_IMAGE_BYTES, validate_image_upload

MIN_EDGE = 8
MAX_EDGE = 8000
MAX_PIXELS = 40_000_000
ROLE_LIMITS = {
    "cover": (1170, 780),
    "logo": (820, 820),
    "gallery": (1600, 1600),
}


def prepare_edited_file(uploaded, role: str) -> ContentFile:
    uploaded = validate_image_upload(uploaded)
    image = _open_image(uploaded)
    _assert_dimensions(image)
    limit = ROLE_LIMITS.get(role, ROLE_LIMITS["gallery"])
    image.thumbnail(limit, Image.Resampling.LANCZOS)
    has_alpha = _has_visible_alpha(image)
    buffer = BytesIO()
    if has_alpha:
        image.convert("RGBA").save(buffer, format="PNG", optimize=True)
        extension = "png"
    else:
        image.convert("RGB").save(buffer, format="JPEG", quality=85, optimize=True)
        extension = "jpg"
    payload = buffer.getvalue()
    if len(payload) > MAX_IMAGE_BYTES:
        raise ValidationError({"image": ["Edited image must be 8 MB or smaller."]})
    return ContentFile(payload, name=f"edited-{uuid4().hex}.{extension}")


def read_original_file(uploaded) -> ContentFile:
    uploaded = validate_image_upload(uploaded)
    _assert_dimensions(_open_image(uploaded))
    uploaded.seek(0)
    filename = os.path.basename(getattr(uploaded, "name", "") or "original")
    return ContentFile(uploaded.read(), name=f"original-{uuid4().hex}-{filename}")


def save_edited_image(image_obj, edited_upload, original_upload=None):
    """Write the new display file first. The published file stays until that succeeds."""
    optimized = prepare_edited_file(edited_upload, image_obj.role)
    replacement_original = (
        read_original_file(original_upload) if original_upload is not None else None
    )
    preserved_original = None
    if replacement_original is None and not image_obj.original_image and image_obj.image:
        preserved_original = _copy_stored_file(image_obj.image, "original")

    previous_display = image_obj.image.name if image_obj.image else ""
    previous_original = image_obj.original_image.name if image_obj.original_image else ""
    image_obj.image.save(optimized.name, optimized, save=False)
    if replacement_original is not None:
        image_obj.original_image.save(replacement_original.name, replacement_original, save=False)
    elif preserved_original is not None:
        image_obj.original_image.save(preserved_original.name, preserved_original, save=False)

    image_obj.uploaded_at = timezone.now()
    try:
        image_obj.save()
        image_obj.listing.save(update_fields=["updated_at"])
    except Exception:
        _delete_name(image_obj.image.name, keep={previous_display})
        _delete_name(image_obj.original_image.name, keep={previous_original})
        raise

    keep = {image_obj.image.name, image_obj.original_image.name}
    if previous_display and previous_display not in keep:
        _delete_name(previous_display, set())
    if (
        replacement_original is not None
        and previous_original
        and previous_original not in keep
    ):
        _delete_name(previous_original, set())
    return image_obj


def replace_display_file(image_obj, uploaded):
    """Keep the raw replacement path used by older clients, without deleting first."""
    uploaded = validate_image_upload(uploaded)
    previous_display = image_obj.image.name if image_obj.image else ""
    if not image_obj.original_image and image_obj.image:
        preserved = _copy_stored_file(image_obj.image, "original")
        image_obj.original_image.save(preserved.name, preserved, save=False)
    image_obj.image = uploaded
    image_obj.uploaded_at = timezone.now()
    image_obj.save()
    image_obj.listing.save(update_fields=["updated_at"])
    original_name = image_obj.original_image.name if image_obj.original_image else ""
    if previous_display and previous_display not in {image_obj.image.name, original_name}:
        _delete_name(previous_display, set())
    return image_obj


def _open_image(uploaded) -> Image.Image:
    try:
        uploaded.seek(0)
        image = Image.open(uploaded)
        image = ImageOps.exif_transpose(image)
        image.load()
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise ValidationError({"image": ["The file is not a valid image."]}) from exc
    finally:
        try:
            uploaded.seek(0)
        except Exception:
            pass
    return image


def _assert_dimensions(image: Image.Image) -> None:
    width, height = image.size
    if width < MIN_EDGE or height < MIN_EDGE:
        raise ValidationError({"image": ["Image is too small."]})
    if width > MAX_EDGE or height > MAX_EDGE or width * height > MAX_PIXELS:
        raise ValidationError({"image": ["Image dimensions are too large."]})


def _has_visible_alpha(image: Image.Image) -> bool:
    if image.mode in ("RGBA", "LA"):
        minimum, _maximum = image.getchannel("A").getextrema()
        return minimum < 255
    return image.mode == "P" and "transparency" in image.info


def _copy_stored_file(file_field, prefix: str) -> ContentFile:
    file_field.open("rb")
    try:
        payload = file_field.read()
    finally:
        file_field.close()
    filename = os.path.basename(file_field.name or "image")
    return ContentFile(payload, name=f"{prefix}-{uuid4().hex}-{filename}")


def _delete_name(name: str, keep: set[str]) -> None:
    if not name or name in keep:
        return
    try:
        default_storage.delete(name)
    except OSError:
        # The new image is already saved. A locked previous file can be removed later.
        return
