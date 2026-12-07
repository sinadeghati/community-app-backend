"""Staff CSV dry-run and explicit draft import."""

from pathlib import Path

from django.db import transaction
from django.db.models.functions import Length
from django.utils import timezone
from rest_framework import serializers, status
from rest_framework.response import Response
from rest_framework.views import APIView

from korook_admin.audit import log_admin_action
from korook_admin.mixins import AdminAPIMixin
from korook_admin.pagination import AdminPageNumberPagination
from korook_platform.models import BusinessImportBatch
from listings.business_import import (
    ADMIN_CSV_MAX_BYTES,
    ImportAbort,
    ImportFileError,
    apply_import_plan,
    build_import_plan,
    parse_business_csv_content,
    stored_source_id,
)


def _issue_rows(issues) -> list[dict[str, object]]:
    return [
        {"row_number": issue.row_number, "reason": issue.reason}
        for issue in issues
    ]


def _safe_filename(name: str) -> str:
    base = Path(name or "").name.strip()
    if not base.lower().endswith(".csv"):
        return ""
    return base[-255:]


def _store_plan(batch: BusinessImportBatch, plan) -> None:
    batch.read_count = plan.read_count
    batch.valid_count = plan.valid_count
    batch.duplicate_count = plan.duplicate_count
    batch.invalid_count = plan.invalid_count
    batch.skipped_count = plan.skipped_count
    batch.not_map_ready_count = plan.not_map_ready_count
    batch.not_map_ready_rows = list(plan.not_map_ready_rows)
    batch.invalid_rows = _issue_rows(plan.invalid_rows)
    batch.duplicate_rows = _issue_rows(plan.duplicate_rows)


class BusinessImportBatchSerializer(serializers.ModelSerializer):
    created_by_username = serializers.SerializerMethodField()
    would_create = serializers.IntegerField(source="valid_count", read_only=True)
    listings_created = serializers.IntegerField(source="created_count", read_only=True)
    can_import = serializers.SerializerMethodField()

    class Meta:
        model = BusinessImportBatch
        fields = (
            "id",
            "filename",
            "mode",
            "created_at",
            "applied_at",
            "created_by_username",
            "read_count",
            "valid_count",
            "would_create",
            "duplicate_count",
            "invalid_count",
            "skipped_count",
            "not_map_ready_count",
            "listings_created",
            "created_count",
            "last_created_count",
            "failed_count",
            "can_import",
            "not_map_ready_rows",
            "invalid_rows",
            "duplicate_rows",
            "failed_rows",
            "created_rows",
        )

    def get_created_by_username(self, obj):
        if obj.created_by_id is None:
            return ""
        return obj.created_by.username

    def get_can_import(self, obj):
        length = getattr(obj, "source_length", None)
        if length is None:
            length = len(obj.source_csv or "")
        return length > 0 and obj.valid_count > 0


class BusinessImportBatchSummarySerializer(BusinessImportBatchSerializer):
    class Meta(BusinessImportBatchSerializer.Meta):
        fields = (
            "id",
            "filename",
            "mode",
            "created_at",
            "created_by_username",
            "read_count",
            "would_create",
            "duplicate_count",
            "invalid_count",
            "skipped_count",
            "not_map_ready_count",
            "listings_created",
            "last_created_count",
            "failed_count",
            "can_import",
        )


class AdminBusinessImportListCreateView(AdminAPIMixin, APIView):
    def get(self, request):
        queryset = (
            BusinessImportBatch.objects.select_related("created_by")
            .defer("source_csv")
            .annotate(source_length=Length("source_csv"))
        )
        paginator = AdminPageNumberPagination()
        page = paginator.paginate_queryset(queryset, request)
        return paginator.get_paginated_response(
            BusinessImportBatchSummarySerializer(page, many=True).data
        )

    def post(self, request):
        upload = request.FILES.get("file")
        if upload is None:
            return Response(
                {"detail": "A CSV file is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        filename = _safe_filename(getattr(upload, "name", ""))
        if not filename:
            return Response(
                {"detail": "Upload a .csv file."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        size = getattr(upload, "size", None)
        if size is not None and size > ADMIN_CSV_MAX_BYTES:
            return Response(
                {"detail": "Input file exceeds 2 MB."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        content = upload.read()
        if len(content) > ADMIN_CSV_MAX_BYTES:
            return Response(
                {"detail": "Input file exceeds 2 MB."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            text = content.decode("utf-8-sig")
            plan = build_import_plan(parse_business_csv_content(content))
        except UnicodeDecodeError:
            return Response(
                {"detail": "Input file must be UTF-8."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        except ImportFileError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        batch = BusinessImportBatch(
            created_by=request.user if request.user.is_authenticated else None,
            filename=filename,
            mode=BusinessImportBatch.Mode.DRY_RUN,
            source_csv=text,
        )
        _store_plan(batch, plan)
        batch.save()
        log_admin_action(
            actor=request.user,
            action_type="business_import.dry_run",
            object_type="business_import_batch",
            object_id=batch.id,
            summary=(
                f"Dry-run {filename}: read {plan.read_count}, "
                f"would create {plan.valid_count}, "
                f"duplicate {plan.duplicate_count}, invalid {plan.invalid_count}"
            ),
        )
        return Response(
            BusinessImportBatchSerializer(batch).data,
            status=status.HTTP_201_CREATED,
        )


class AdminBusinessImportDetailView(AdminAPIMixin, APIView):
    def get(self, request, batch_id):
        batch = (
            BusinessImportBatch.objects.select_related("created_by")
            .filter(pk=batch_id)
            .first()
        )
        if batch is None:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        return Response(BusinessImportBatchSerializer(batch).data)


class AdminBusinessImportApplyView(AdminAPIMixin, APIView):
    """Create draft listings from a saved CSV after checking the rows again."""

    def post(self, request, batch_id):
        try:
            with transaction.atomic():
                batch = (
                    BusinessImportBatch.objects.select_for_update()
                    .filter(pk=batch_id)
                    .first()
                )
                if batch is None:
                    return Response(
                        {"detail": "Not found."},
                        status=status.HTTP_404_NOT_FOUND,
                    )
                if not batch.source_csv:
                    return Response(
                        {
                            "detail": (
                                "This report has no saved CSV. "
                                "Run the dry-run again before importing."
                            )
                        },
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                content = batch.source_csv.encode("utf-8")
                try:
                    rows = parse_business_csv_content(content)
                    plan = build_import_plan(rows)
                except ImportFileError as exc:
                    return Response(
                        {"detail": str(exc)},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                created = apply_import_plan(plan)
                if created != len(plan.valid):
                    raise ImportAbort(
                        "Import did not create every valid row. No drafts were saved."
                    )
                _store_plan(batch, plan)
                batch.valid_count = 0
                batch.created_rows = [
                    {
                        "row_number": record.row_number,
                        "business_name": record.business_name,
                        "category": record.category,
                        "source_category": record.source_category,
                        "source_id": stored_source_id(record),
                    }
                    for record in plan.valid
                ]
                batch.created_count += created
                batch.last_created_count = created
                batch.failed_count = 0
                batch.failed_rows = []
                batch.applied_at = timezone.now()
                batch.save()
        except ImportAbort as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        log_admin_action(
            actor=request.user,
            action_type="business_import.apply_draft",
            object_type="business_import_batch",
            object_id=batch.id,
            summary=(
                f"Imported drafts from {batch.filename}: "
                f"created {created}, duplicate {batch.duplicate_count}, "
                f"invalid {batch.invalid_count}, failed 0"
            ),
        )
        return Response(BusinessImportBatchSerializer(batch).data)
