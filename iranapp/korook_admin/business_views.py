from django.contrib.auth.models import User
from django.db.models import OuterRef, Q, Subquery
from django.utils import timezone
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from korook_admin.audit import log_admin_action
from listings.coordinates import PUBLISH_COORDINATES_REQUIRED, coordinates_are_valid
from listings.models import Listing, ListingImage
from listings.unclaimed import get_unclaimed_listing_user

from .business_admin import (
    apply_admin_create_defaults,
    invalid_zero_coordinates,
    resolve_coordinates_for_admin,
    validate_admin_business_required_fields,
)
from .business_deletion import MediaCleanupError, delete_business_and_media, partial_cleanup_message
from .mixins import AdminAPIMixin
from .pagination import AdminPageNumberPagination
from .serializers import (
    ListingAdminListSerializer,
    ListingAdminSerializer,
)


def _listing_image_subquery(role):
    return (
        ListingImage.objects.filter(
            listing_id=OuterRef("pk"),
            media_status=ListingImage.MediaStatus.ACTIVE,
            role=role,
        )
        .order_by("id")
        .values("image")[:1]
    )


def _business_list_queryset():
    return Listing.objects.annotate(
        thumbnail_logo=Subquery(_listing_image_subquery(ListingImage.Role.LOGO)),
        thumbnail_cover=Subquery(_listing_image_subquery(ListingImage.Role.COVER)),
    ).order_by("-created_at")


def _business_queryset():
    return Listing.objects.prefetch_related("images").order_by("-created_at")


def _filter_businesses(qs, request):
    return filter_business_queryset(qs, request.query_params)


def filter_business_queryset(qs, params):
    search = (params.get("search") or "").strip()
    if search:
        qs = qs.filter(
            Q(title__icontains=search)
            | Q(business_name__icontains=search)
            | Q(city__icontains=search)
        )
    city = (params.get("city") or "").strip()
    if city:
        qs = qs.filter(city__icontains=city)
    status_val = (params.get("status") or "").strip()
    if status_val:
        qs = qs.filter(status=status_val)
    premium_status = (params.get("premium_status") or "").strip()
    if premium_status:
        qs = qs.filter(premium_status=premium_status)
    return qs


BULK_STATUS_ACTIONS = {
    "publish": Listing.Status.PUBLISHED,
    "draft": Listing.Status.DRAFT,
    "hide": Listing.Status.HIDDEN,
}
BULK_STATUS_CHUNK = 500
MAX_EXPLICIT_BUSINESS_IDS = 500


def _parse_explicit_ids(raw):
    if not isinstance(raw, list) or not raw:
        return None, "ids must be a non-empty list."
    if len(raw) > MAX_EXPLICIT_BUSINESS_IDS:
        return None, (
            f"Select at most {MAX_EXPLICIT_BUSINESS_IDS} businesses, "
            "or apply the action to all matching filters."
        )
    parsed = []
    seen = set()
    for item in raw:
        if isinstance(item, bool):
            return None, "ids must be positive integers."
        if isinstance(item, int):
            value = item
        elif isinstance(item, str) and item.isdigit():
            value = int(item)
        else:
            return None, "ids must be positive integers."
        if value <= 0 or value in seen:
            return None, "ids must be unique positive integers."
        seen.add(value)
        parsed.append(value)
    return parsed, None


def _invalid_status_filter(params):
    status_val = (params.get("status") or "").strip()
    if status_val and status_val not in Listing.Status.values:
        return f"Unknown status filter: {status_val}."
    premium_status = (params.get("premium_status") or "").strip()
    if premium_status and premium_status not in Listing.PremiumStatus.values:
        return f"Unknown premium_status filter: {premium_status}."
    return None


def apply_bulk_status(*, queryset, target_status):
    """Update status only, in id chunks, without loading full listing rows."""
    skipped = queryset.filter(status=target_status).count()
    pending = queryset.exclude(status=target_status)
    updated = 0
    last_id = 0
    while True:
        chunk = list(
            pending.filter(pk__gt=last_id)
            .order_by("pk")
            .values_list("pk", flat=True)[:BULK_STATUS_CHUNK]
        )
        if not chunk:
            break
        updated += Listing.objects.filter(pk__in=chunk).update(
            status=target_status,
            updated_at=timezone.now(),
        )
        last_id = chunk[-1]
    return updated, skipped


class AdminBusinessListCreateView(AdminAPIMixin, APIView):
    def get(self, request):
        qs = _filter_businesses(_business_list_queryset(), request)
        paginator = AdminPageNumberPagination()
        page = paginator.paginate_queryset(qs, request)
        return paginator.get_paginated_response(
            ListingAdminListSerializer(
                page, many=True, context={"request": request}
            ).data
        )

    def post(self, request):
        data = request.data.copy() if hasattr(request.data, "copy") else dict(request.data)
        required_error = validate_admin_business_required_fields(data)
        if required_error:
            return required_error

        owner_id = data.get("owner_id") or data.get("user_id")
        owner_user = None
        if owner_id not in (None, ""):
            owner_user = User.objects.filter(pk=owner_id).first()
            if not owner_user:
                return Response({"detail": "User not found."}, status=status.HTTP_400_BAD_REQUEST)

        if "contact_info" not in data or data.get("contact_info") is None:
            data["contact_info"] = ""

        coord_error = resolve_coordinates_for_admin(data, request)
        if coord_error:
            return coord_error
        requested_status = str(data.get("status") or "").strip()
        has_coordinates = coordinates_are_valid(data.get("latitude"), data.get("longitude"))
        if requested_status == Listing.Status.PUBLISHED and not has_coordinates:
            return Response(
                {"detail": PUBLISH_COORDINATES_REQUIRED},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not requested_status and not has_coordinates:
            data["status"] = Listing.Status.DRAFT

        listing_user = owner_user or get_unclaimed_listing_user()
        serializer = ListingAdminSerializer(data=data, context={"request": request})
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        listing = serializer.save(user=listing_user, owner=owner_user)
        apply_admin_create_defaults(listing)
        log_admin_action(
            actor=request.user,
            action_type="business.create",
            object_type="listing",
            object_id=listing.id,
            summary=f"Created business {listing.title}",
        )
        return Response(
            ListingAdminSerializer(listing, context={"request": request}).data,
            status=status.HTTP_201_CREATED,
        )


class AdminBusinessDetailView(AdminAPIMixin, APIView):
    def get(self, request, business_id):
        listing = _business_queryset().filter(pk=business_id).first()
        if not listing:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        return Response(ListingAdminSerializer(listing, context={"request": request}).data)

    def patch(self, request, business_id):
        listing = Listing.objects.filter(pk=business_id).first()
        if not listing:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        before = ListingAdminSerializer(listing, context={"request": request}).data
        next_status = request.data.get("status", listing.status)
        next_latitude = request.data.get("latitude", listing.latitude)
        next_longitude = request.data.get("longitude", listing.longitude)
        if next_status == Listing.Status.PUBLISHED and not coordinates_are_valid(
            next_latitude, next_longitude
        ):
            return Response(
                {"detail": PUBLISH_COORDINATES_REQUIRED},
                status=status.HTTP_400_BAD_REQUEST,
            )
        serializer = ListingAdminSerializer(
            listing, data=request.data, partial=True, context={"request": request}
        )
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        listing = serializer.save()
        if "owner_id" in request.data:
            owner_raw = request.data.get("owner_id")
            if owner_raw in (None, ""):
                listing.owner = None
                listing.save(update_fields=["owner", "updated_at"])
            else:
                owner = User.objects.filter(pk=owner_raw).first()
                if not owner:
                    return Response(
                        {"detail": "User not found."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                listing.owner = owner
                listing.save(update_fields=["owner", "updated_at"])

        if invalid_zero_coordinates(listing.latitude, listing.longitude):
            return Response(
                {"detail": "Latitude and longitude cannot both be 0."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        log_admin_action(
            actor=request.user,
            action_type="business.update",
            object_type="listing",
            object_id=listing.id,
            summary=f"Updated business {listing.title}",
            before_state=before,
            after_state=ListingAdminSerializer(listing, context={"request": request}).data,
        )
        return Response(ListingAdminSerializer(listing, context={"request": request}).data)

    def delete(self, request, business_id):
        listing = Listing.objects.filter(pk=business_id).first()
        if not listing:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        title = listing.business_name or listing.title
        lid = listing.id
        try:
            deleted_files = delete_business_and_media(listing)
        except MediaCleanupError as exc:
            return Response(
                {
                    "detail": partial_cleanup_message(exc),
                    "deleted_files": exc.deleted_files,
                    "failed_file": exc.failed_file,
                },
                status=status.HTTP_409_CONFLICT,
            )
        file_count = len(deleted_files)
        summary = f"Deleted business {title}"
        if file_count == 1:
            summary = f"{summary} and 1 media file"
        elif file_count > 1:
            summary = f"{summary} and {file_count} media files"
        log_admin_action(
            actor=request.user,
            action_type="business.delete",
            object_type="listing",
            object_id=lid,
            summary=summary,
        )
        return Response(status=status.HTTP_204_NO_CONTENT)


class AdminBusinessActionView(AdminAPIMixin, APIView):
    def post(self, request, business_id, action):
        listing = Listing.objects.filter(pk=business_id).first()
        if not listing:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        if action == "publish":
            if not coordinates_are_valid(listing.latitude, listing.longitude):
                return Response(
                    {"detail": PUBLISH_COORDINATES_REQUIRED},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            listing.status = Listing.Status.PUBLISHED
            listing.save(update_fields=["status", "updated_at"])
        elif action == "hide":
            listing.status = Listing.Status.HIDDEN
            listing.save(update_fields=["status", "updated_at"])
        elif action == "feature":
            listing.is_featured = bool(request.data.get("is_featured", True))
            listing.save(update_fields=["is_featured", "updated_at"])
        elif action == "sponsor":
            listing.is_sponsored = bool(request.data.get("is_sponsored", True))
            listing.save(update_fields=["is_sponsored", "updated_at"])
        elif action == "verify":
            listing.verified_badge = bool(request.data.get("verified_badge", True))
            if listing.verified_badge:
                listing.verified_at = timezone.now()
            else:
                listing.verified_at = None
            listing.save(update_fields=["verified_badge", "verified_at", "updated_at"])
        elif action == "assign-owner":
            owner = User.objects.filter(pk=request.data.get("user_id")).first()
            if not owner:
                return Response({"detail": "user_id required."}, status=status.HTTP_400_BAD_REQUEST)
            listing.owner = owner
            listing.save(update_fields=["owner", "updated_at"])
        else:
            return Response({"detail": "Unknown action."}, status=status.HTTP_400_BAD_REQUEST)
        log_admin_action(
            actor=request.user,
            action_type=f"business.{action}",
            object_type="listing",
            object_id=listing.id,
            summary=f"Business action {action} on {listing.title}",
        )
        return Response(ListingAdminSerializer(listing, context={"request": request}).data)


class AdminBusinessBulkStatusView(AdminAPIMixin, APIView):
    """Change status for the current page selection or a filtered result set."""

    def post(self, request):
        action = request.data.get("action")
        target_status = BULK_STATUS_ACTIONS.get(action)
        if target_status is None:
            return Response(
                {"detail": "action must be publish, draft, or hide."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        selection = request.data.get("selection")
        failed = []
        if selection == "ids":
            parsed_ids, error = _parse_explicit_ids(request.data.get("ids"))
            if error:
                return Response({"detail": error}, status=status.HTTP_400_BAD_REQUEST)
            found_ids = set(
                Listing.objects.filter(pk__in=parsed_ids).values_list("pk", flat=True)
            )
            failed = [
                {"id": business_id, "reason": "not_found"}
                for business_id in parsed_ids
                if business_id not in found_ids
            ]
            queryset = Listing.objects.filter(pk__in=found_ids)
        elif selection == "filters":
            filters = request.data.get("filters") or {}
            if not isinstance(filters, dict):
                return Response(
                    {"detail": "filters must be an object."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            filter_error = _invalid_status_filter(filters)
            if filter_error:
                return Response(
                    {"detail": filter_error},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            queryset = filter_business_queryset(Listing.objects.all(), filters)
        else:
            return Response(
                {"detail": "selection must be ids or filters."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if target_status == Listing.Status.PUBLISHED:
            blocked_ids = [
                listing_id
                for listing_id, latitude, longitude in queryset.exclude(
                    status=Listing.Status.PUBLISHED
                ).values_list("pk", "latitude", "longitude")
                if not coordinates_are_valid(latitude, longitude)
            ]
            if blocked_ids:
                failed.extend(
                    {"id": listing_id, "reason": "coordinates_required"}
                    for listing_id in blocked_ids
                )
                queryset = queryset.exclude(pk__in=blocked_ids)

        matched = queryset.count()
        updated, skipped = apply_bulk_status(
            queryset=queryset,
            target_status=target_status,
        )
        log_admin_action(
            actor=request.user,
            action_type=f"business.bulk_{action}",
            object_type="listing",
            object_id=0,
            summary=(
                f"Bulk {action} matched {matched}, "
                f"updated {updated}, skipped {skipped}, failed {len(failed)}"
            ),
        )
        return Response(
            {
                "action": action,
                "target_status": target_status,
                "matched": matched,
                "updated": updated,
                "skipped": skipped,
                "failed": failed,
            }
        )


class AdminBusinessGeocodeView(AdminAPIMixin, APIView):
    """Reject automatic first-result geocoding. Staff select a search result instead."""

    def post(self, request):
        del request
        return Response(
            {"detail": "Select an address search result before saving coordinates."},
            status=status.HTTP_400_BAD_REQUEST,
        )


class AdminPremiumListingsView(AdminAPIMixin, APIView):
    def get(self, request):
        qs = Listing.objects.exclude(
            premium_status=Listing.PremiumStatus.NONE
        ).order_by("display_priority", "-created_at")
        premium_status = request.query_params.get("premium_status")
        if premium_status:
            qs = qs.filter(premium_status=premium_status)
        paginator = AdminPageNumberPagination()
        page = paginator.paginate_queryset(qs, request)
        return paginator.get_paginated_response(
            ListingAdminSerializer(page, many=True, context={"request": request}).data
        )
