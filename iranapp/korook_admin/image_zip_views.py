"""Staff ZIP image preview and explicit import for one CSV batch."""

from pathlib import Path

from django.db import transaction
from django.utils import timezone
from rest_framework import serializers, status
from rest_framework.response import Response
from rest_framework.views import APIView

from korook_admin.audit import log_admin_action
from korook_admin.image_zip_import import (
    ImageArchiveError,
    apply_image_decisions,
    apply_image_zip_plan,
    build_image_zip_plan,
    source_ids_in_batch_csv,
)
from listings.business_import import ImportFileError, image_targets_for_csv
from korook_admin.mixins import AdminAPIMixin
from korook_platform.models import BusinessImageImport, BusinessImportBatch


def _safe_zip_name(name: str) -> str:
    base = Path(name or "").name.strip()
    if not base.lower().endswith(".zip"):
        return ""
    return base[-255:]


def _store_plan(record: BusinessImageImport, plan) -> None:
    record.create_count = plan.create_count
    record.replace_count = plan.replace_count
    record.duplicate_count = plan.duplicate_count
    record.preserved_count = plan.preserved_count
    record.error_count = len(plan.errors)
    record.missing_count = len(plan.missing)
    record.files = plan.files
    record.errors = plan.errors
    record.missing = plan.missing


class BusinessImageImportSerializer(serializers.ModelSerializer):
    can_import = serializers.SerializerMethodField()
    candidates = serializers.SerializerMethodField()

    class Meta:
        model = BusinessImageImport
        fields = (
            "id",
            "batch_id",
            "filename",
            "replace_existing",
            "create_count",
            "replace_count",
            "duplicate_count",
            "preserved_count",
            "error_count",
            "missing_count",
            "created_image_count",
            "can_import",
            "candidates",
            "files",
            "errors",
            "missing",
            "applied_at",
            "created_at",
        )

    def get_can_import(self, obj):
        return (obj.create_count + obj.replace_count) > 0 and obj.applied_at is None

    def get_candidates(self, obj):
        try:
            targets = image_targets_for_csv(obj.batch.source_csv or "")
        except ImportFileError:
            return []
        return [
            {
                "listing_id": listing.id,
                "business_name": listing.business_name or listing.title,
                "city": listing.city,
            }
            for listing in targets.listings.values()
        ]


class AdminBusinessImageZipView(AdminAPIMixin, APIView):
    def post(self, request, batch_id):
        batch = BusinessImportBatch.objects.filter(pk=batch_id).first()
        if batch is None:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        if not batch.source_csv:
            return Response(
                {"detail": "This batch has no saved CSV."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        upload = request.FILES.get("file")
        filename = _safe_zip_name(getattr(upload, "name", "") if upload else "")
        if upload is None or not filename:
            return Response(
                {"detail": "Upload a .zip file."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        archive = upload.read()
        replace_existing = str(request.data.get("replace_existing", "")).lower() in {
            "1",
            "true",
            "yes",
            "on",
        }
        try:
            plan = build_image_zip_plan(
                archive,
                batch_source_ids=source_ids_in_batch_csv(batch.source_csv),
                replace_existing=replace_existing,
                csv_text=batch.source_csv,
            )
        except ImageArchiveError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        record = BusinessImageImport(
            batch=batch,
            created_by=request.user if request.user.is_authenticated else None,
            filename=filename,
            replace_existing=replace_existing,
            archive=archive,
        )
        _store_plan(record, plan)
        record.save()
        log_admin_action(
            actor=request.user,
            action_type="business_import.image_dry_run",
            object_type="business_image_import",
            object_id=record.id,
            summary=(
                f"Image preview {filename}: create {record.create_count}, "
                f"replace {record.replace_count}, duplicate {record.duplicate_count}, "
                f"preserved {record.preserved_count}, errors {record.error_count}"
            ),
        )
        return Response(
            BusinessImageImportSerializer(record).data,
            status=status.HTTP_201_CREATED,
        )


class AdminBusinessImageZipApplyView(AdminAPIMixin, APIView):
    def post(self, request, batch_id, image_import_id):
        try:
            with transaction.atomic():
                record = (
                    BusinessImageImport.objects.select_for_update()
                    .select_related("batch")
                    .filter(pk=image_import_id, batch_id=batch_id)
                    .first()
                )
                if record is None:
                    return Response(
                        {"detail": "Not found."},
                        status=status.HTTP_404_NOT_FOUND,
                    )
                if record.applied_at is not None:
                    return Response(BusinessImageImportSerializer(record).data)
                archive = bytes(record.archive)
                source_ids = source_ids_in_batch_csv(record.batch.source_csv)
                decisions = request.data.get("decisions") or []
                plan = build_image_zip_plan(
                    archive,
                    batch_source_ids=source_ids,
                    replace_existing=record.replace_existing,
                    csv_text=record.batch.source_csv,
                )
                apply_image_decisions(
                    plan,
                    decisions,
                    replace_existing=record.replace_existing,
                )
                created = apply_image_zip_plan(plan, uploaded_by=request.user)
                fresh = build_image_zip_plan(
                    archive,
                    batch_source_ids=source_ids,
                    replace_existing=record.replace_existing,
                    csv_text=record.batch.source_csv,
                )
                apply_image_decisions(
                    fresh,
                    decisions,
                    replace_existing=record.replace_existing,
                )
                _store_plan(record, fresh)
                record.created_image_count = created
                record.applied_at = timezone.now()
                record.save()
        except ImageArchiveError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        log_admin_action(
            actor=request.user,
            action_type="business_import.image_apply",
            object_type="business_image_import",
            object_id=record.id,
            summary=(
                f"Imported {created} images from {record.filename}; "
                f"duplicates {record.duplicate_count}, preserved {record.preserved_count}"
            ),
        )
        return Response(BusinessImageImportSerializer(record).data)
