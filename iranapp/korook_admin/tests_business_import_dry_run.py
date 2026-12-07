import csv
from io import StringIO

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase
from unittest.mock import patch

from korook_platform.models import BusinessImportBatch
from listings.business_import import (
    ADMIN_CSV_MAX_ROWS,
    ImportFileError,
    parse_business_csv_content,
)
from listings.models import Listing
from listings.unclaimed import UNCLAIMED_LISTING_USERNAME


HEADER = "business_name,category,address,city,state,source_id,phone,latitude,longitude"


def csv_bytes(*rows: str) -> bytes:
    return (HEADER + "\n" + "\n".join(rows) + "\n").encode("utf-8")


class BusinessImportDryRunTests(TestCase):
    def setUp(self):
        self.client = Client(enforce_csrf_checks=False)
        self.staff = User.objects.create_user(
            username="import-staff",
            email="import-staff@korook.com",
            password="StaffPass!234",
            is_staff=True,
        )
        self.owner = User.objects.create_user(
            username="import-owner",
            email="import-owner@korook.com",
            password="OwnerPass!234",
        )
        self.client.post(
            "/api/admin/auth/login/",
            {"username": "import-staff", "password": "StaffPass!234"},
            content_type="application/json",
        )

    def upload(self, content: bytes, name="shops.csv"):
        return self.client.post(
            "/api/admin/business-imports/",
            {"file": SimpleUploadedFile(name, content, content_type="text/csv")},
        )

    def test_dry_run_saves_report_without_creating_listings(self):
        Listing.objects.create(
            user=self.owner,
            title="Existing Kitchen",
            business_name="Existing Kitchen",
            city="San Diego",
            state="CA",
            address="1 Main St",
            contact_info="desk@example.com",
            import_source_id="existing-1",
            phone="6195550100",
            status=Listing.Status.PUBLISHED,
        )
        before_listings = Listing.objects.count()
        before_users = User.objects.count()
        content = csv_bytes(
            "New Kitchen,Food,9 Harbor St,San Diego,CA,new-1,6195550199,32.71,-117.16",
            "Existing Kitchen,Food,1 Main St,San Diego,CA,existing-1,6195550100,,",
            "Bad Category,Not A Category,2 Side St,San Diego,CA,bad-1,,,",
            "Map Later,Food,3 Side St,San Diego,CA,map-1,,,,",
        )
        with patch("listings.business_import.apply_import_plan") as apply_plan:
            response = self.upload(content)
        apply_plan.assert_not_called()
        self.assertEqual(response.status_code, 201)
        body = response.json()
        self.assertEqual(body["mode"], "dry_run")
        self.assertEqual(body["listings_created"], 0)
        self.assertEqual(body["read_count"], 4)
        self.assertEqual(body["would_create"], 2)
        self.assertEqual(body["duplicate_count"], 1)
        self.assertEqual(body["invalid_count"], 1)
        self.assertEqual(body["skipped_count"], 2)
        self.assertEqual(body["not_map_ready_rows"], [5])
        self.assertEqual(body["invalid_rows"][0]["row_number"], 4)
        self.assertIn("category", body["invalid_rows"][0]["reason"])
        self.assertEqual(body["duplicate_rows"][0]["row_number"], 3)
        self.assertIn("import_source_id", body["duplicate_rows"][0]["reason"])
        self.assertEqual(Listing.objects.count(), before_listings)
        self.assertEqual(User.objects.count(), before_users)
        self.assertEqual(
            User.objects.filter(username=UNCLAIMED_LISTING_USERNAME).count(),
            0,
        )
        existing = Listing.objects.get(import_source_id="existing-1")
        self.assertEqual(existing.status, Listing.Status.PUBLISHED)
        self.assertEqual(existing.phone, "6195550100")

        saved = BusinessImportBatch.objects.get(pk=body["id"])
        self.assertEqual(saved.mode, BusinessImportBatch.Mode.DRY_RUN)
        detail = self.client.get(f"/api/admin/business-imports/{saved.id}/")
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.json()["duplicate_rows"][0]["row_number"], 3)
        listing = self.client.get("/api/admin/business-imports/")
        self.assertEqual(listing.status_code, 200)
        self.assertEqual(listing.json()["count"], 1)
        self.assertNotIn("invalid_rows", listing.json()["results"][0])

    def test_non_staff_and_rejected_files_do_not_save_a_batch(self):
        outsider = User.objects.create_user(
            username="import-user",
            email="import-user@korook.com",
            password="UserPass!234",
        )
        client = Client(enforce_csrf_checks=False)
        client.force_login(outsider)
        denied = client.post(
            "/api/admin/business-imports/",
            {
                "file": SimpleUploadedFile(
                    "shops.csv",
                    csv_bytes("A,Food,1 Main,San Diego,CA,a-1,,,,"),
                    content_type="text/csv",
                )
            },
        )
        self.assertEqual(denied.status_code, 403)

        rejected = self.upload(
            b"business_name,category,address,city,state,photo\nA,Food,1 Main,San Diego,CA,pic.jpg\n",
            name="photos.csv",
        )
        self.assertEqual(rejected.status_code, 400)
        self.assertIn("forbidden", rejected.json()["detail"])
        self.assertEqual(BusinessImportBatch.objects.count(), 0)
        self.assertEqual(Listing.objects.count(), 0)

        wrong_type = self.upload(b"business_name\n", name="notes.txt")
        self.assertEqual(wrong_type.status_code, 400)
        self.assertEqual(BusinessImportBatch.objects.count(), 0)

    def test_content_parser_rejects_too_many_rows(self):
        buffer = StringIO()
        writer = csv.writer(buffer)
        writer.writerow(["business_name", "category", "address", "city", "state"])
        for index in range(ADMIN_CSV_MAX_ROWS + 1):
            writer.writerow([f"Shop {index}", "Food", "1 Main", "San Diego", "CA"])
        with self.assertRaises(ImportFileError):
            parse_business_csv_content(buffer.getvalue().encode("utf-8"))
