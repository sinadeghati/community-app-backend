import os
from unittest.mock import patch

from django.contrib.auth.models import User
from django.db.models.query import QuerySet
from django.db.utils import NotSupportedError
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase
from django.utils import timezone

from datetime import timedelta

from korook_admin.import_rollback import LEGACY_VERIFIED
from korook_platform.models import AdminAuditLog, BusinessImportBatch, Event
from listings.models import Listing, ListingImage


HEADER = (
    "business_name,category,address,city,state,source_id,phone,website,email,"
    "instagram,description,latitude,longitude"
)


def csv_bytes(*rows: str) -> bytes:
    return (HEADER + "\n" + "\n".join(rows) + "\n").encode("utf-8")


def business_row(name: str, source_id: str) -> str:
    return f"{name},Food,10 First St,San Diego,CA,{source_id},,,,,,,"


class BusinessImportRollbackTests(TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {"KOROOK_IMPORT_ROLLBACK_ENABLED": "true"})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.client = Client(enforce_csrf_checks=False)
        self.staff = User.objects.create_user(
            username="rollback-staff",
            email="rollback-staff@korook.com",
            password="StaffPass!234",
            is_staff=True,
        )
        self.owner = User.objects.create_user(
            username="rollback-owner",
            email="rollback-owner@korook.com",
            password="OwnerPass!234",
        )
        self.member = User.objects.create_user(
            username="rollback-member",
            email="rollback-member@korook.com",
            password="MemberPass!234",
            is_staff=False,
        )
        self.existing = Listing.objects.create(
            user=self.owner,
            owner=self.owner,
            title="Existing Kitchen",
            business_name="Existing Kitchen",
            city="San Diego",
            state="CA",
            address="1 Main St",
            contact_info="desk@example.com",
            category="Food",
            import_source_id="rollback-existing",
            status=Listing.Status.PUBLISHED,
        )
        self.existing_image = ListingImage.objects.create(
            listing=self.existing,
            role=ListingImage.Role.LOGO,
            image=ContentFile(b"\x89PNG\r\n\x1a\nexisting-logo", name="existing-logo.png"),
        )
        self.client.post(
            "/api/admin/auth/login/",
            {"username": "rollback-staff", "password": "StaffPass!234"},
            content_type="application/json",
        )

    def import_rows(self, filename: str, *rows: str) -> dict:
        uploaded = self.client.post(
            "/api/admin/business-imports/",
            {"file": SimpleUploadedFile(filename, csv_bytes(*rows), content_type="text/csv")},
        )
        self.assertEqual(uploaded.status_code, 201, uploaded.content)
        applied = self.client.post(f"/api/admin/business-imports/{uploaded.json()['id']}/apply/")
        self.assertEqual(applied.status_code, 200, applied.content)
        return applied.json()

    def rollback(self, batch_id: int, eligible: int):
        return self.client.post(
            f"/api/admin/business-imports/{batch_id}/rollback/",
            {"confirmation": f"DELETE {eligible} DRAFTS"},
            content_type="application/json",
        )

    def test_rollback_deletes_only_eligible_drafts_from_the_selected_batch(self):
        first = self.import_rows(
            "first.csv",
            business_row("Alpha Cafe", "rollback-alpha"),
            business_row("Published Cafe", "rollback-published"),
            business_row("Claimed Cafe", "rollback-claimed"),
            business_row("Transferred Cafe", "rollback-transferred"),
            business_row("Event Cafe", "rollback-event"),
        )
        second = self.import_rows("second.csv", business_row("Other Batch Cafe", "rollback-other"))
        self.assertTrue(all(row.get("listing_id") for row in first["created_rows"]))

        alpha = Listing.objects.get(import_source_id="rollback-alpha")
        published = Listing.objects.get(import_source_id="rollback-published")
        claimed = Listing.objects.get(import_source_id="rollback-claimed")
        transferred = Listing.objects.get(import_source_id="rollback-transferred")
        event_listing = Listing.objects.get(import_source_id="rollback-event")
        other = Listing.objects.get(import_source_id="rollback-other")
        draft_image = ListingImage.objects.create(
            listing=alpha,
            role=ListingImage.Role.LOGO,
            image=ContentFile(b"\x89PNG\r\n\x1a\nrollback-logo", name="rollback-logo.png"),
        )
        draft_image_name = draft_image.image.name
        existing_image_name = self.existing_image.image.name

        alpha.latitude = 32.8458418
        alpha.longitude = -117.2743168
        alpha.save(update_fields=["latitude", "longitude"])
        published.status = Listing.Status.PUBLISHED
        published.save(update_fields=["status"])
        claimed.owner = self.owner
        claimed.save(update_fields=["owner"])
        transferred.user = self.owner
        transferred.save(update_fields=["user"])
        Event.objects.create(
            title="Cafe night",
            starts_at=timezone.now(),
            owner=self.owner,
            listing=event_listing,
        )

        denied = self.client.post(
            f"/api/admin/business-imports/{first['id']}/rollback/",
            {"confirmation": "DELETE 99 DRAFTS"},
            content_type="application/json",
        )
        self.assertEqual(denied.status_code, 400, denied.content)
        self.assertTrue(Listing.objects.filter(pk=alpha.id).exists())

        with self.captureOnCommitCallbacks(execute=True):
            response = self.rollback(first["id"], 1)
        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()
        self.assertEqual(body["filename"], "first.csv")
        self.assertEqual(len(body["created_rows"]), 5)
        self.assertEqual(body["rollback_deleted_count"], 1)
        self.assertEqual(body["last_rollback_deleted_count"], 1)
        self.assertEqual(body["rollback"]["last_deleted_count"], 1)
        self.assertEqual(body["rollback"]["rolled_back_by_username"], "rollback-staff")
        self.assertIsNotNone(body["rolled_back_at"])
        self.assertEqual(
            {row["reason"] for row in body["rollback"]["skipped"]},
            {"published", "claimed", "transferred to another account", "has events"},
        )
        self.assertFalse(Listing.objects.filter(pk=alpha.id).exists())
        self.assertFalse(ListingImage.objects.filter(pk=draft_image.id).exists())
        self.assertFalse(default_storage.exists(draft_image_name))
        for kept in (published, claimed, transferred, event_listing, other, self.existing):
            self.assertTrue(Listing.objects.filter(pk=kept.id).exists())
        self.existing_image.refresh_from_db()
        self.assertEqual(self.existing_image.image.name, existing_image_name)
        self.assertTrue(default_storage.exists(existing_image_name))
        self.assertTrue(Event.objects.filter(listing=event_listing).exists())

        audit = AdminAuditLog.objects.get(
            action_type="business_import.rollback_drafts",
            object_id=first["id"],
        )
        self.assertEqual(audit.actor_id, self.staff.id)
        self.assertEqual(audit.after_state["rollback_enabled"], "true")
        self.assertEqual(audit.before_state["proof"][0]["listing_id"], alpha.id)
        self.assertEqual(audit.before_state["proof"][0]["verification"], "Stored listing id")
        self.assertEqual(audit.after_state["deleted_listing_ids"], [alpha.id])
        self.assertEqual(audit.after_state["rolled_back_by"], "rollback-staff")
        self.assertIn("published", {item["reason"] for item in audit.after_state["skipped"]})

        again = self.rollback(first["id"], 0)
        self.assertEqual(again.status_code, 200, again.content)
        again_body = again.json()
        self.assertEqual(again_body["last_rollback_deleted_count"], 0)
        self.assertEqual(again_body["rollback_deleted_count"], 1)
        self.assertEqual(
            {row["reason"] for row in again_body["rollback"]["skipped"]},
            {"published", "claimed", "transferred to another account", "has events"},
        )
        self.assertEqual(Listing.objects.filter(import_source_id="rollback-other").count(), 1)
        self.assertEqual(Listing.objects.filter(import_source_id="rollback-existing").count(), 1)
        self.assertNotEqual(again_body["id"], second["id"])

    def test_legacy_source_id_requires_complete_evidence(self):
        created = self.import_rows("legacy.csv", business_row("Legacy Cafe", "rollback-legacy"))
        legacy = Listing.objects.get(import_source_id="rollback-legacy")
        legacy.latitude = 32.8458418
        legacy.longitude = -117.2743168
        legacy.save(update_fields=["latitude", "longitude"])
        batch = BusinessImportBatch.objects.get(pk=created["id"])
        batch.created_rows = [
            {
                "row_number": 2,
                "business_name": self.existing.business_name,
                "category": self.existing.category,
                "source_id": "rollback-existing",
            },
            {
                "row_number": 3,
                "business_name": legacy.business_name,
                "category": legacy.category,
                "source_category": legacy.import_source_category,
                "source_id": legacy.import_source_id,
            },
        ]
        batch.save(update_fields=["created_rows"])
        self.assertNotIn("listing_id", batch.created_rows[1])
        self.assertNotIn("address", batch.created_rows[1])

        preview = self.client.get(f"/api/admin/business-imports/{batch.id}/")
        self.assertEqual(preview.status_code, 200, preview.content)
        preview_body = preview.json()["rollback"]
        self.assertEqual(preview_body["eligible_count"], 1)
        self.assertEqual(preview_body["confirmation_phrase"], "DELETE 1 DRAFTS")
        self.assertEqual(preview_body["eligible"][0]["verification"], LEGACY_VERIFIED)
        self.assertEqual(preview_body["eligible"][0]["listing_id"], legacy.id)

        with self.captureOnCommitCallbacks(execute=True):
            response = self.rollback(batch.id, 1)
        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()
        self.assertFalse(Listing.objects.filter(pk=legacy.id).exists())
        proof = AdminAuditLog.objects.get(
            action_type="business_import.rollback_drafts",
            object_id=batch.id,
        ).before_state["proof"][0]
        self.assertEqual(proof["verification"], LEGACY_VERIFIED)
        self.assertEqual(proof["source_id"], "rollback-legacy")
        self.assertEqual(proof["listing_id"], legacy.id)
        self.assertEqual(proof["normalized_name"], "legacy cafe")
        self.assertEqual(proof["category"], "Food")
        self.assertTrue(proof["listing_created_at"])
        self.assertTrue(proof["batch_imported_at"])
        self.existing.refresh_from_db()
        self.assertEqual(self.existing.import_source_id, "rollback-existing")
        self.assertEqual(self.existing.latitude, None)
        self.assertEqual(
            {row["reason"] for row in body["rollback"]["skipped"]},
            {"listing was created outside the import window"},
        )

    def test_newer_listing_reusing_deleted_source_id_is_not_deleted(self):
        created = self.import_rows("reuse.csv", business_row("Reuse Cafe", "rollback-reuse"))
        original = Listing.objects.get(import_source_id="rollback-reuse")
        saved = {
            "user": original.user,
            "title": original.title,
            "business_name": original.business_name,
            "category": original.category,
            "address": original.address,
            "city": original.city,
            "state": original.state,
        }
        batch = BusinessImportBatch.objects.get(pk=created["id"])
        batch.created_rows = [
            {
                "row_number": 2,
                "business_name": original.business_name,
                "category": original.category,
                "address": original.address,
                "source_id": original.import_source_id,
            }
        ]
        batch.save(update_fields=["created_rows"])
        original.delete()
        replacement = Listing.objects.create(
            owner=None,
            import_source_id="rollback-reuse",
            status=Listing.Status.DRAFT,
            latitude=32.8458418,
            longitude=-117.2743168,
            **saved,
        )

        response = self.rollback(batch.id, 0)
        self.assertEqual(response.status_code, 200, response.content)
        replacement.refresh_from_db()
        self.assertEqual(replacement.latitude, 32.8458418)
        self.assertEqual(replacement.longitude, -117.2743168)
        self.assertEqual(
            response.json()["rollback"]["skipped"][0]["reason"],
            "listing was created outside the import window",
        )

    def _legacy_batch(self, filename: str, name: str, source_id: str):
        created = self.import_rows(filename, business_row(name, source_id))
        listing = Listing.objects.get(import_source_id=source_id)
        batch = BusinessImportBatch.objects.get(pk=created["id"])
        batch.created_rows = [
            {
                "row_number": 2,
                "business_name": listing.business_name,
                "category": listing.category,
                "source_id": listing.import_source_id,
            }
        ]
        batch.save(update_fields=["created_rows"])
        return batch, listing

    def test_legacy_timestamp_outside_window_is_skipped(self):
        batch, listing = self._legacy_batch("window.csv", "Window Cafe", "rollback-window")
        Listing.objects.filter(pk=listing.id).update(
            created_at=batch.applied_at + timedelta(minutes=11)
        )
        response = self.rollback(batch.id, 0)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(Listing.objects.filter(pk=listing.id).exists())
        self.assertEqual(
            response.json()["rollback"]["skipped"][0]["reason"],
            "listing was created outside the import window",
        )

    def test_legacy_name_mismatch_is_skipped(self):
        batch, listing = self._legacy_batch("name.csv", "Name Cafe", "rollback-name")
        batch.created_rows[0]["business_name"] = "Different Cafe"
        batch.save(update_fields=["created_rows"])
        response = self.rollback(batch.id, 0)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(Listing.objects.filter(pk=listing.id).exists())
        self.assertEqual(
            response.json()["rollback"]["skipped"][0]["reason"],
            "business name does not match",
        )

    def test_legacy_category_mismatch_is_skipped(self):
        batch, listing = self._legacy_batch("category.csv", "Category Cafe", "rollback-category")
        batch.created_rows[0]["category"] = "Retail"
        batch.save(update_fields=["created_rows"])
        response = self.rollback(batch.id, 0)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(Listing.objects.filter(pk=listing.id).exists())
        self.assertEqual(
            response.json()["rollback"]["skipped"][0]["reason"],
            "category does not match",
        )

    def test_legacy_duplicate_source_id_matches_are_skipped(self):
        batch, listing = self._legacy_batch("duplicate.csv", "Duplicate Cafe", "rollback-duplicate")
        other = Listing.objects.create(
            user=listing.user,
            owner=None,
            title="Other Cafe",
            business_name="Other Cafe",
            city=listing.city,
            state=listing.state,
            address=listing.address,
            category=listing.category,
            import_source_id="rollback-duplicate-other",
            status=Listing.Status.DRAFT,
        )
        with patch(
            "korook_admin.import_rollback._listings_for_source_id",
            return_value=[listing, other],
        ):
            response = self.rollback(batch.id, 0)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(Listing.objects.filter(pk=listing.id).exists())
        self.assertTrue(Listing.objects.filter(pk=other.id).exists())
        self.assertEqual(
            response.json()["rollback"]["skipped"][0]["reason"],
            "source id matches more than one business",
        )

    def test_blank_stored_listing_id_does_not_use_source_id(self):
        batch, listing = self._legacy_batch("blank-id.csv", "Blank Id Cafe", "rollback-blank-id")
        batch.created_rows[0]["listing_id"] = None
        batch.save(update_fields=["created_rows"])
        response = self.rollback(batch.id, 0)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(Listing.objects.filter(pk=listing.id).exists())
        self.assertEqual(
            response.json()["rollback"]["skipped"][0]["reason"],
            "stored listing id is unavailable",
        )

    def test_stored_listing_id_does_not_fall_back_to_reused_source_id(self):
        created = self.import_rows("stored.csv", business_row("Stored Cafe", "rollback-stored"))
        original = Listing.objects.get(import_source_id="rollback-stored")
        saved = {
            "user": original.user,
            "title": original.title,
            "business_name": original.business_name,
            "category": original.category,
            "address": original.address,
            "city": original.city,
            "state": original.state,
        }
        original_id = original.id
        original.delete()
        replacement = Listing.objects.create(
            owner=None,
            import_source_id="rollback-stored",
            status=Listing.Status.DRAFT,
            latitude=32.8458418,
            longitude=-117.2743168,
            **saved,
        )
        self.assertEqual(created["created_rows"][0]["listing_id"], original_id)

        response = self.rollback(created["id"], 0)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(Listing.objects.filter(pk=replacement.id).exists())
        self.assertEqual(
            response.json()["rollback"]["skipped"][0]["reason"],
            "already deleted",
        )

    def test_database_rollback_does_not_remove_media_files(self):
        created = self.import_rows("media.csv", business_row("Media Cafe", "rollback-media"))
        listing = Listing.objects.get(import_source_id="rollback-media")
        image = ListingImage.objects.create(
            listing=listing,
            role=ListingImage.Role.LOGO,
            image=ContentFile(b"\x89PNG\r\n\x1a\nrollback-media", name="rollback-media.png"),
        )
        media_name = image.image.name
        kept_name = self.existing_image.image.name
        with self.captureOnCommitCallbacks(execute=True) as callbacks:
            with patch(
                "korook_admin.import_rollback.log_admin_action",
                side_effect=RuntimeError("audit failed"),
            ):
                with self.assertRaises(RuntimeError):
                    self.rollback(created["id"], 1)
        self.assertEqual(callbacks, [])
        listing.refresh_from_db()
        self.assertEqual(listing.import_source_id, "rollback-media")
        self.assertTrue(ListingImage.objects.filter(pk=image.id).exists())
        self.assertTrue(default_storage.exists(media_name))
        self.assertTrue(default_storage.exists(kept_name))

    def test_post_commit_storage_failure_is_logged_without_touching_other_files(self):
        created = self.import_rows("cleanup.csv", business_row("Cleanup Cafe", "rollback-cleanup"))
        listing = Listing.objects.get(import_source_id="rollback-cleanup")
        image = ListingImage.objects.create(
            listing=listing,
            role=ListingImage.Role.LOGO,
            image=ContentFile(b"\x89PNG\r\n\x1a\ncleanup-logo", name="cleanup-logo.png"),
        )
        media_name = image.image.name
        kept_name = self.existing_image.image.name
        with self.assertLogs("korook_admin.import_rollback", level="ERROR") as logged:
            with patch(
                "korook_admin.import_rollback.default_storage.delete",
                side_effect=OSError("disk full"),
            ):
                with self.captureOnCommitCallbacks(execute=True):
                    response = self.rollback(created["id"], 1)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertFalse(Listing.objects.filter(pk=listing.id).exists())
        self.assertFalse(ListingImage.objects.filter(pk=image.id).exists())
        self.assertTrue(default_storage.exists(media_name))
        self.assertTrue(default_storage.exists(kept_name))
        self.existing.refresh_from_db()
        self.assertTrue(any("disk full" in message for message in logged.output))
        self.assertTrue(any(media_name in message for message in logged.output))

    def test_listing_id_mismatch_is_not_deleted(self):
        created = self.import_rows("mismatch.csv", business_row("Mismatch Cafe", "rollback-mismatch"))
        mismatch = Listing.objects.get(import_source_id="rollback-mismatch")
        batch = BusinessImportBatch.objects.get(pk=created["id"])
        batch.created_rows = [
            {
                "row_number": 2,
                "business_name": "Mismatch Cafe",
                "source_id": "rollback-mismatch",
                "listing_id": self.existing.id,
            }
        ]
        batch.save(update_fields=["created_rows"])

        response = self.rollback(batch.id, 0)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(Listing.objects.filter(pk=mismatch.id).exists())
        self.assertTrue(Listing.objects.filter(pk=self.existing.id).exists())
        self.assertEqual(
            response.json()["rollback"]["skipped"][0]["reason"],
            "does not match this import batch",
        )

    def test_non_staff_receives_403(self):
        created = self.import_rows("staff.csv", business_row("Staff Cafe", "rollback-staff-row"))
        listing = Listing.objects.get(import_source_id="rollback-staff-row")
        member_client = Client(enforce_csrf_checks=False)
        member_client.post(
            "/api/admin/auth/login/",
            {"username": "rollback-member", "password": "MemberPass!234"},
            content_type="application/json",
        )
        response = member_client.post(
            f"/api/admin/business-imports/{created['id']}/rollback/",
            {"confirmation": "DELETE 1 DRAFTS"},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 403, response.content)
        self.assertTrue(Listing.objects.filter(pk=listing.id).exists())

    def test_rollback_flag_blocks_missing_disabled_and_invalid_values(self):
        created = self.import_rows("env.csv", business_row("Env Cafe", "rollback-env"))
        listing = Listing.objects.get(import_source_id="rollback-env")
        blocked = (None, "false", "0", "no", "", "staging", "maybe")
        for value in blocked:
            with patch.dict(os.environ, {}, clear=False):
                if value is None:
                    os.environ.pop("KOROOK_IMPORT_ROLLBACK_ENABLED", None)
                else:
                    os.environ["KOROOK_IMPORT_ROLLBACK_ENABLED"] = value
                response = self.rollback(created["id"], 1)
            self.assertEqual(response.status_code, 403, response.content)
            self.assertTrue(Listing.objects.filter(pk=listing.id).exists())
            self.assertFalse(
                AdminAuditLog.objects.filter(
                    action_type="business_import.rollback_drafts",
                    object_id=created["id"],
                ).exists()
            )

    def test_rollback_flag_allows_explicit_enabled_values(self):
        for value in ("true", "1", "yes", "on"):
            source_id = f"rollback-enabled-{value}"
            created = self.import_rows(f"{value}.csv", business_row(f"Enabled {value}", source_id))
            with patch.dict(os.environ, {"KOROOK_IMPORT_ROLLBACK_ENABLED": value}):
                with self.captureOnCommitCallbacks(execute=True):
                    response = self.rollback(created["id"], 1)
            self.assertEqual(response.status_code, 200, response.content)
            self.assertFalse(Listing.objects.filter(import_source_id=source_id).exists())

    def test_rollback_does_not_lock_the_nullable_actor_join(self):
        created = self.import_rows("lock.csv", business_row("Lock Cafe", "rollback-lock"))
        real_select_related = QuerySet.select_related
        real_select_for_update = QuerySet.select_for_update

        def select_related(qs, *args, **kwargs):
            if qs.query.select_for_update and (args or kwargs):
                raise NotSupportedError(
                    "FOR UPDATE cannot be applied to the nullable side of an outer join"
                )
            return real_select_related(qs, *args, **kwargs)

        def select_for_update(qs, *args, **kwargs):
            if qs.query.select_related:
                raise NotSupportedError(
                    "FOR UPDATE cannot be applied to the nullable side of an outer join"
                )
            return real_select_for_update(qs, *args, **kwargs)

        with patch.object(QuerySet, "select_related", select_related), patch.object(
            QuerySet, "select_for_update", select_for_update
        ):
            with self.captureOnCommitCallbacks(execute=True):
                response = self.rollback(created["id"], 1)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertFalse(Listing.objects.filter(import_source_id="rollback-lock").exists())

    def test_get_is_not_destructive(self):
        created = self.import_rows("get.csv", business_row("Get Cafe", "rollback-get"))
        response = self.client.get(f"/api/admin/business-imports/{created['id']}/rollback/")
        self.assertEqual(response.status_code, 405)
        self.assertTrue(Listing.objects.filter(import_source_id="rollback-get").exists())
