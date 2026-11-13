from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import DatabaseError
from django.test import Client, TestCase
from unittest.mock import patch

from korook_platform.models import BusinessImportBatch
from listings.models import Listing, ListingImage


HEADER = (
    "business_name,category,address,city,state,source_id,phone,website,email,"
    "instagram,description,latitude,longitude"
)


def csv_bytes(*rows: str) -> bytes:
    return (HEADER + "\n" + "\n".join(rows) + "\n").encode("utf-8")


class BusinessImportApplyTests(TestCase):
    def setUp(self):
        self.client = Client(enforce_csrf_checks=False)
        self.staff = User.objects.create_user(
            username="apply-staff",
            email="apply-staff@korook.com",
            password="StaffPass!234",
            is_staff=True,
        )
        self.owner = User.objects.create_user(
            username="apply-owner",
            email="apply-owner@korook.com",
            password="OwnerPass!234",
        )
        self.existing = Listing.objects.create(
            user=self.owner,
            title="Existing Kitchen",
            business_name="Existing Kitchen",
            city="San Diego",
            state="CA",
            address="1 Main St",
            contact_info="desk@example.com",
            phone="6195551000",
            category="Food",
            import_source_id="phase3-existing",
            status=Listing.Status.PUBLISHED,
            is_featured=True,
        )
        self.client.post(
            "/api/admin/auth/login/",
            {"username": "apply-staff", "password": "StaffPass!234"},
            content_type="application/json",
        )

    def upload(self):
        content = csv_bytes(
            "Fresh Kitchen,Food,100 Harbor Dr,San Diego,CA,phase3-new,6195551001,https://fresh.example,hello@fresh.example,@fresh,Harbor cafe,32.7150,-117.1600",
            "Existing Kitchen,Food,1 Main St,San Diego,CA,phase3-existing,6195551000,,, ,,,",
            "Bad Row,NotACategory,2 Side St,San Diego,CA,phase3-bad,,,,,,,",
            "No Coords Cafe,Food,3 Side St,San Diego,CA,phase3-nocoords,6195551002,,later@cafe.example,,,,",
        )
        response = self.client.post(
            "/api/admin/business-imports/",
            {"file": SimpleUploadedFile("phase3.csv", content, content_type="text/csv")},
        )
        self.assertEqual(response.status_code, 201, response.content)
        return response

    def test_tracking_columns_do_not_import_images(self):
        kept = ListingImage.objects.create(
            listing=self.existing,
            role=ListingImage.Role.LOGO,
            image=ContentFile(b"\x89PNG\r\n\x1a\nexisting-logo", name="existing-logo.png"),
        )
        original_name = kept.image.name
        content = (
            "business_name,category,address,city,state,source_id,Logo,Cover Image\n"
            "Tracked Kitchen,Food,8 Track St,San Diego,CA,phase3-tracked,Yes,Need\n"
            "Blank Cover,Food,9 Track St,San Diego,CA,phase3-blank,Needed,\n"
            "Existing Kitchen,Food,1 Main St,San Diego,CA,phase3-existing,Need,Needed\n"
        ).encode("utf-8")
        uploaded = self.client.post(
            "/api/admin/business-imports/",
            {"file": SimpleUploadedFile("tracked.csv", content, content_type="text/csv")},
        )
        self.assertEqual(uploaded.status_code, 201, uploaded.content)
        body = uploaded.json()
        self.assertEqual(body["listings_created"], 0)
        self.assertEqual(body["read_count"], 3)
        self.assertEqual(body["would_create"], 2)
        self.assertEqual(Listing.objects.count(), 1)
        self.assertEqual(ListingImage.objects.count(), 1)

        applied = self.client.post(
            f"/api/admin/business-imports/{body['id']}/apply/"
        )
        self.assertEqual(applied.status_code, 200, applied.content)
        self.assertEqual(applied.json()["last_created_count"], 2)
        for source_id in ("phase3-tracked", "phase3-blank"):
            created = Listing.objects.get(import_source_id=source_id)
            self.assertEqual(created.status, Listing.Status.DRAFT)
            self.assertEqual(created.logo_url, "")
            self.assertEqual(created.images.count(), 0)
        kept.refresh_from_db()
        self.assertEqual(kept.listing_id, self.existing.id)
        self.assertEqual(kept.role, ListingImage.Role.LOGO)
        self.assertEqual(kept.image.name, original_name)
        self.assertEqual(ListingImage.objects.count(), 1)
        self.existing.refresh_from_db()
        self.assertEqual(self.existing.status, Listing.Status.PUBLISHED)

    def test_google_sheet_headers_dry_run_and_apply_without_images(self):
        content = (
            "Business Name,Category,Address,City,State,Source ID,Logo,Cover Image\n"
            "Sheet Kitchen,Food,8 Sheet St,San Diego,CA,phase3-sheet,Yes,Need\n"
            "Existing Kitchen,Food,1 Main St,San Diego,CA,phase3-existing,Needed,\n"
        ).encode("utf-8")
        uploaded = self.client.post(
            "/api/admin/business-imports/",
            {"file": SimpleUploadedFile("sheet.csv", content, content_type="text/csv")},
        )
        self.assertEqual(uploaded.status_code, 201, uploaded.content)
        body = uploaded.json()
        self.assertEqual(body["listings_created"], 0)
        self.assertEqual(body["would_create"], 1)
        self.assertEqual(body["duplicate_count"], 1)
        self.assertEqual(Listing.objects.count(), 1)
        self.assertEqual(ListingImage.objects.count(), 0)

        applied = self.client.post(f"/api/admin/business-imports/{body['id']}/apply/")
        self.assertEqual(applied.status_code, 200, applied.content)
        self.assertEqual(applied.json()["last_created_count"], 1)
        created = Listing.objects.get(import_source_id="phase3-sheet")
        self.assertEqual(created.business_name, "Sheet Kitchen")
        self.assertEqual(created.status, Listing.Status.DRAFT)
        self.assertEqual(created.logo_url, "")
        self.assertEqual(created.images.count(), 0)
        self.existing.refresh_from_db()
        self.assertEqual(self.existing.status, Listing.Status.PUBLISHED)
        self.assertEqual(ListingImage.objects.count(), 0)

    def test_category_alias_apply_preserves_source_and_skips_ambiguous_rows(self):
        before_category = self.existing.category
        content = (
            "business_name,category,address,city,state,source_id\n"
            "Alias Kitchen,Restaurant,8 Alias St,San Diego,CA,phase3-alias\n"
            "Existing Kitchen,Restaurant,1 Main St,San Diego,CA,phase3-existing\n"
            "Review Spa,Medical Spa,3 Review St,San Diego,CA,phase3-spa\n"
        ).encode("utf-8")
        uploaded = self.client.post(
            "/api/admin/business-imports/",
            {"file": SimpleUploadedFile("aliases.csv", content, content_type="text/csv")},
        )
        self.assertEqual(uploaded.status_code, 201, uploaded.content)
        body = uploaded.json()
        self.assertEqual(body["would_create"], 1)
        self.assertEqual(body["duplicate_count"], 1)
        self.assertEqual(body["invalid_count"], 1)
        self.assertEqual(body["not_map_ready_count"], 1)
        self.assertEqual(Listing.objects.count(), 1)

        applied = self.client.post(f"/api/admin/business-imports/{body['id']}/apply/")
        self.assertEqual(applied.status_code, 200, applied.content)
        created_rows = applied.json()["created_rows"]
        self.assertEqual(created_rows[0]["category"], "Food")
        self.assertEqual(created_rows[0]["source_category"], "Restaurant")
        created = Listing.objects.get(import_source_id="phase3-alias")
        self.assertEqual(created.status, Listing.Status.DRAFT)
        self.assertEqual(created.category, "Food")
        self.assertEqual(created.import_source_category, "Restaurant")
        self.assertIsNone(created.latitude)
        self.assertIsNone(created.longitude)
        self.assertFalse(Listing.objects.filter(import_source_id="phase3-spa").exists())
        self.existing.refresh_from_db()
        self.assertEqual(self.existing.category, before_category)
        self.assertEqual(self.existing.import_source_category, "")
        self.assertEqual(self.existing.status, Listing.Status.PUBLISHED)

        repeated = self.client.post(f"/api/admin/business-imports/{body['id']}/apply/")
        self.assertEqual(repeated.status_code, 200, repeated.content)
        self.assertEqual(repeated.json()["last_created_count"], 0)
        created.refresh_from_db()
        self.assertEqual(created.category, "Food")
        self.assertEqual(created.import_source_category, "Restaurant")
        self.assertEqual(Listing.objects.count(), 2)

    def test_apply_creates_drafts_and_is_safe_to_repeat(self):
        before_images = ListingImage.objects.count()
        uploaded = self.upload()
        self.assertEqual(uploaded.json()["listings_created"], 0)
        self.assertTrue(uploaded.json()["can_import"])
        self.assertEqual(Listing.objects.count(), 1)

        applied = self.client.post(
            f"/api/admin/business-imports/{uploaded.json()['id']}/apply/"
        )
        self.assertEqual(applied.status_code, 200, applied.content)
        body = applied.json()
        self.assertEqual(body["last_created_count"], 2)
        self.assertEqual(body["listings_created"], 2)
        self.assertEqual(body["failed_count"], 0)
        self.assertEqual(body["invalid_count"], 1)
        self.assertGreaterEqual(body["duplicate_count"], 1)
        self.assertFalse(body["can_import"])
        self.assertEqual(
            {row["business_name"] for row in body["created_rows"]},
            {"Fresh Kitchen", "No Coords Cafe"},
        )
        self.assertIn("category", body["invalid_rows"][0]["reason"])

        created = Listing.objects.get(import_source_id="phase3-new")
        self.assertEqual(created.status, Listing.Status.DRAFT)
        self.assertIsNone(created.owner_id)
        self.assertEqual(created.category, "Food")
        self.assertEqual(created.address, "100 Harbor Dr")
        self.assertEqual(created.city, "San Diego")
        self.assertEqual(created.phone, "6195551001")
        self.assertEqual(created.website, "https://fresh.example")
        self.assertEqual(created.contact_info, "hello@fresh.example")
        self.assertEqual(created.instagram, "@fresh")
        self.assertEqual(created.description, "Harbor cafe")
        self.assertEqual(created.latitude, 32.715)
        self.assertEqual(created.longitude, -117.16)
        self.assertFalse(created.is_featured)

        missing_coords = Listing.objects.get(import_source_id="phase3-nocoords")
        self.assertEqual(missing_coords.status, Listing.Status.DRAFT)
        self.assertIsNone(missing_coords.latitude)
        self.assertEqual(missing_coords.contact_info, "later@cafe.example")
        self.assertFalse(
            Listing.objects.filter(import_source_id="phase3-bad").exists()
        )

        self.existing.refresh_from_db()
        self.assertEqual(self.existing.status, Listing.Status.PUBLISHED)
        self.assertEqual(self.existing.phone, "6195551000")
        self.assertTrue(self.existing.is_featured)
        self.assertEqual(Listing.objects.count(), 3)
        self.assertEqual(ListingImage.objects.count(), before_images)

        public_titles = {
            item["title"] for item in self.client.get("/api/listings/").json()
        }
        self.assertIn("Existing Kitchen", public_titles)
        self.assertNotIn("Fresh Kitchen", public_titles)
        self.assertNotIn("No Coords Cafe", public_titles)

        again = self.client.post(
            f"/api/admin/business-imports/{uploaded.json()['id']}/apply/"
        )
        self.assertEqual(again.status_code, 200, again.content)
        self.assertEqual(again.json()["last_created_count"], 0)
        self.assertEqual(again.json()["listings_created"], 2)
        self.assertEqual(Listing.objects.count(), 3)
        self.existing.refresh_from_db()
        self.assertEqual(self.existing.status, Listing.Status.PUBLISHED)

    def test_failed_apply_rolls_back_listings_and_the_report(self):
        uploaded = self.upload()
        batch_id = uploaded.json()["id"]
        with patch(
            "listings.business_import.Listing.objects.create",
            side_effect=DatabaseError("boom"),
        ):
            response = self.client.post(f"/api/admin/business-imports/{batch_id}/apply/")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(Listing.objects.count(), 1)
        batch = BusinessImportBatch.objects.get(pk=batch_id)
        self.assertEqual(batch.created_count, 0)
        self.assertIsNone(batch.applied_at)
        self.assertEqual(batch.valid_count, 2)

    def test_non_staff_and_missing_csv_cannot_apply(self):
        outsider = User.objects.create_user(
            username="apply-user",
            email="apply-user@korook.com",
            password="UserPass!234",
        )
        uploaded = self.upload()
        client = Client(enforce_csrf_checks=False)
        client.force_login(outsider)
        denied = client.post(
            f"/api/admin/business-imports/{uploaded.json()['id']}/apply/"
        )
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(Listing.objects.count(), 1)

        empty = BusinessImportBatch.objects.create(
            filename="legacy.csv",
            created_by=self.staff,
            valid_count=1,
            source_csv="",
        )
        rejected = self.client.post(f"/api/admin/business-imports/{empty.id}/apply/")
        self.assertEqual(rejected.status_code, 400)
        self.assertEqual(Listing.objects.count(), 1)
