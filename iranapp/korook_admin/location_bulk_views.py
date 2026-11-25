"""Staff-only bulk location preview and approval for one import batch."""

from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from korook_platform.models import BusinessImportBatch

from .business_admin import _client_ip
from .location_bulk import (
    begin_operation,
    candidate_rows,
    end_inflight,
    finish_operation,
    load_batch_listings,
    parse_approvals,
    parse_listing_ids,
    parse_operation_id,
    request_cancel,
    run_approvals,
    run_previews,
)
from .mixins import AdminAPIMixin


def _batch_or_error(batch_id):
    batch = get_object_or_404(BusinessImportBatch, pk=batch_id)
    if batch.applied_at is None:
        return None, Response(
            {"detail": "Import drafts before previewing locations."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    return batch, None


class AdminBusinessImportLocationCandidatesView(AdminAPIMixin, APIView):
    def get(self, request, batch_id):
        batch, error = _batch_or_error(batch_id)
        if error:
            return error
        return Response({"listings": candidate_rows(batch)})


class AdminBusinessImportLocationPreviewView(AdminAPIMixin, APIView):
    """Preview at most 10 drafts. This does not save coordinates or publish."""

    def post(self, request, batch_id):
        batch, error = _batch_or_error(batch_id)
        if error:
            return error
        operation_id, error_text = parse_operation_id(request.data.get("operation_id"))
        if error_text:
            return Response({"detail": error_text}, status=status.HTTP_400_BAD_REQUEST)
        listing_ids, error_text = parse_listing_ids(request.data.get("listing_ids"))
        if error_text:
            return Response({"detail": error_text}, status=status.HTTP_400_BAD_REQUEST)
        listings, error_text = load_batch_listings(batch, listing_ids)
        if error_text:
            return Response({"detail": error_text}, status=status.HTTP_400_BAD_REQUEST)
        error_text = begin_operation(batch.id, operation_id)
        if error_text:
            return Response({"detail": error_text}, status=status.HTTP_409_CONFLICT)
        try:
            return Response(run_previews(listings, _client_ip(request), batch.id, operation_id))
        finally:
            end_inflight(batch.id, operation_id)


class AdminBusinessImportLocationApprovalView(AdminAPIMixin, APIView):
    """Approve at most 10 previews. Coordinates are saved only after a fresh check."""

    def post(self, request, batch_id):
        batch, error = _batch_or_error(batch_id)
        if error:
            return error
        operation_id, error_text = parse_operation_id(request.data.get("operation_id"))
        if error_text:
            return Response({"detail": error_text}, status=status.HTTP_400_BAD_REQUEST)
        approvals, error_text = parse_approvals(request.data.get("approvals"))
        if error_text:
            return Response({"detail": error_text}, status=status.HTTP_400_BAD_REQUEST)
        listings, error_text = load_batch_listings(
            batch, [item["listing_id"] for item in approvals]
        )
        if error_text:
            return Response({"detail": error_text}, status=status.HTTP_400_BAD_REQUEST)
        error_text = begin_operation(batch.id, operation_id)
        if error_text:
            return Response({"detail": error_text}, status=status.HTTP_409_CONFLICT)
        try:
            return Response(
                run_approvals(
                    listings,
                    approvals,
                    _client_ip(request),
                    request.user,
                    batch.id,
                    operation_id,
                )
            )
        finally:
            end_inflight(batch.id, operation_id)


class AdminBusinessImportLocationCancelView(AdminAPIMixin, APIView):
    def post(self, request, batch_id):
        batch, error = _batch_or_error(batch_id)
        if error:
            return error
        operation_id, error_text = parse_operation_id(request.data.get("operation_id"))
        if error_text:
            return Response({"detail": error_text}, status=status.HTTP_400_BAD_REQUEST)
        error_text = request_cancel(batch.id, operation_id)
        if error_text:
            return Response({"detail": error_text}, status=status.HTTP_409_CONFLICT)
        return Response({"cancelled": True})


class AdminBusinessImportLocationFinishView(AdminAPIMixin, APIView):
    def post(self, request, batch_id):
        batch, error = _batch_or_error(batch_id)
        if error:
            return error
        operation_id, error_text = parse_operation_id(request.data.get("operation_id"))
        if error_text:
            return Response({"detail": error_text}, status=status.HTTP_400_BAD_REQUEST)
        error_text = finish_operation(batch.id, operation_id)
        if error_text:
            return Response({"detail": error_text}, status=status.HTTP_409_CONFLICT)
        return Response({"finished": True})
