"""Staff-only location preview and explicit coordinate approval."""

from django.db import transaction
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from geocode.location_match import address_with_retrieved_zip
from geocode.location_preview import preview_address
from geocode.nominatim import GeocodeRateLimitError, GeocodeUpstreamError
from listings.models import Listing

from .audit import log_admin_action
from .business_admin import _client_ip
from .mixins import AdminAPIMixin

COORDINATE_TOLERANCE = 0.00001


def _draft_listing(business_id):
    listing = Listing.objects.filter(pk=business_id).first()
    if listing is None:
        return None, Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
    if listing.status != Listing.Status.DRAFT:
        return None, Response(
            {"detail": "Location preview is available for drafts only."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    if not (listing.address or "").strip() or not (listing.city or "").strip() or not (listing.state or "").strip():
        return None, Response(
            {"detail": "A street address, city, and state are required."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    return listing, None


def _preview_or_error(listing, request):
    try:
        return preview_address(
            address=listing.address,
            city=listing.city,
            state=listing.state,
            client_ip=_client_ip(request),
        ), None
    except GeocodeRateLimitError as exc:
        return None, Response({"detail": str(exc)}, status=status.HTTP_429_TOO_MANY_REQUESTS)
    except GeocodeUpstreamError as exc:
        code = status.HTTP_429_TOO_MANY_REQUESTS if exc.status_code == 429 else status.HTTP_502_BAD_GATEWAY
        return None, Response({"detail": str(exc)}, status=code)


def _same_coordinate(left, right) -> bool:
    try:
        return abs(float(left) - float(right)) <= COORDINATE_TOLERANCE
    except (TypeError, ValueError):
        return False


class AdminBusinessLocationPreviewView(AdminAPIMixin, APIView):
    def post(self, request, business_id):
        listing, error = _draft_listing(business_id)
        if error:
            return error
        before = (listing.address, listing.city, listing.state, listing.latitude, listing.longitude, listing.import_source_category)
        preview, error = _preview_or_error(listing, request)
        if error:
            return error
        listing.refresh_from_db()
        if before != (listing.address, listing.city, listing.state, listing.latitude, listing.longitude, listing.import_source_category):
            return Response(
                {"detail": "Location preview could not be completed."},
                status=status.HTTP_409_CONFLICT,
            )
        preview["has_existing_coordinates"] = listing.latitude is not None and listing.longitude is not None
        return Response(preview)


class AdminBusinessLocationApprovalView(AdminAPIMixin, APIView):
    def post(self, request, business_id):
        listing, error = _draft_listing(business_id)
        if error:
            return error
        has_coordinates = listing.latitude is not None and listing.longitude is not None
        if has_coordinates and not request.data.get("replace_existing"):
            return Response(
                {
                    "detail": (
                        "This draft already has coordinates. "
                        "Approve a replacement explicitly to change them."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        preview, error = _preview_or_error(listing, request)
        if error:
            return error
        if not preview["acceptable"]:
            return Response(
                {"detail": preview["warning"] or "This location is not an acceptable match."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not _same_coordinate(request.data.get("latitude"), preview["latitude"]) or not _same_coordinate(
            request.data.get("longitude"), preview["longitude"]
        ):
            return Response(
                {"detail": "The proposed location changed. Preview the location again before approving."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        address = listing.address
        city = listing.city
        state = listing.state
        source_category = listing.import_source_category
        category = listing.category
        status_before = listing.status
        updated_address = address_with_retrieved_zip(address, preview.get("matched_zip") or "")
        with transaction.atomic():
            listing.latitude = preview["latitude"]
            listing.longitude = preview["longitude"]
            update_fields = ["latitude", "longitude", "updated_at"]
            if updated_address != listing.address:
                listing.address = updated_address
                update_fields.append("address")
            listing.save(update_fields=update_fields)
        listing.refresh_from_db()
        if (
            listing.address != updated_address
            or listing.city != city
            or listing.state != state
            or listing.status != status_before
            or listing.import_source_category != source_category
            or listing.category != category
        ):
            return Response(
                {"detail": "Location approval changed more than coordinates."},
                status=status.HTTP_409_CONFLICT,
            )
        log_admin_action(
            actor=request.user,
            action_type="business.location_approve",
            object_type="listing",
            object_id=listing.id,
            summary=f"Approved coordinates for {listing.business_name or listing.title}",
        )
        return Response(
            {
                "latitude": listing.latitude,
                "longitude": listing.longitude,
                "address": listing.address,
                "import_source_category": listing.import_source_category,
            }
        )
