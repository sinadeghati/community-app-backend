import hashlib
import io
import zipfile
from pathlib import Path

from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from PIL import Image

from korook_platform.models import BusinessImageImport, BusinessImportBatch
from listings.models import Listing, ListingImage


def _png(color: str) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (12, 10), color).save(buffer, format="PNG")
    return buffer.getvalue()


def _zip(entries: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, payload in entries.items():
            archive.writestr(name, payload)
    return buffer.getvalue()


MEDIA = Path(__file__).resolve().parent / "_test_image_zip_media"


@override_settings(MEDIA_ROOT=MEDIA)
class BusinessImageZipTests(TestCase):
    def setUp(self):
        self.client = Client(enforce_csrf_checks=False)
        self.staff = User.objects.create_user(
            username="zip-staff",
            email="zip-staff@korook.com",
            password="StaffPass!234",
            is_staff=True,
        )
        self.owner = User.objects.create_user(
            username="zip-owner",
            email="zip-owner@korook.com",
            password="OwnerPass!234",
        )
        self.listing = Listing.objects.create(
            user=self.owner,
            title="Fresh Kitchen",
            business_name="Fresh Kitchen",
            city="San Diego",
            state="CA",
            address="100 Harbor Dr",
            contact_info="hello@fresh.example",
            import_source_id="phase4-new",
            status=Listing.Status.DRAFT,
            phone="6195551001",
        )
        self.other = Listing.objects.create(
            user=self.owner,
            title="phase4-new",
            business_name="phase4-new",
            city="San Diego",
            state="CA",
            address="9 Other St",
            contact_info="other@example.com",
            import_source_id="phase4-other",
            status=Listing.Status.PUBLISHED,
            is_featured=True,
        )
        self.batch = BusinessImportBatch.objects.create(
            created_by=self.staff,
            filename="phase4.csv",
            source_csv=(
                "business_name,category,address,city,state,source_id\n"
                "Fresh Kitchen,Food,100 Harbor Dr,San Diego,CA,phase4-new\n"
                "Other Place,Food,9 Other St,San Diego,CA,phase4-other\n"
                "Not Imported,Food,4 Side St,San Diego,CA,phase4-unimported\n"
            ),
            valid_count=2,
        )
        self.client.post(
            "/api/admin/auth/login/",
            {"username": "zip-staff", "password": "StaffPass!234"},
            content_type="application/json",
        )
        self.red = _png("red")
        self.blue = _png("blue")
        self.green = _png("green")

    def tearDown(self):
        for image in ListingImage.objects.all():
            if image.image:
                image.image.close()
                image.image.delete(save=False)

    def _upload(self, entries, *, replace=False, name="images.zip"):
        return self.client.post(
            f"/api/admin/business-imports/{self.batch.id}/images/",
            {
                "file": SimpleUploadedFile(name, _zip(entries), content_type="application/zip"),
                "replace_existing": "true" if replace else "false",
            },
        )

    def test_preview_and_apply_match_source_id_and_skip_duplicates(self):
        preview = self._upload(
            {
                "phase4-new/logo.png": self.red,
                "phase4-new/cover.png": self.blue,
                "phase4-new/gallery/one.png": self.green,
                "phase4-new/gallery-2.png": self.red,
                "Fresh Kitchen/logo.png": self.blue,
                "phase4-unimported/logo.png": self.green,
                "phase4-new/logo.txt": b"not-an-image",
                "../phase4-new/logo.png": self.red,
            }
        )
        self.assertEqual(preview.status_code, 201, preview.content)
        body = preview.json()
        self.assertEqual(body["create_count"], 3)
        self.assertEqual(body["duplicate_count"], 1)
        self.assertGreaterEqual(body["error_count"], 3)
        self.assertEqual(ListingImage.objects.count(), 0)
        self.assertEqual(body["missing_count"], 1)
        self.assertEqual(body["missing"][0]["source_id"], "phase4-other")
        reasons = " ".join(item["reason"] for item in body["errors"])
        self.assertIn("not in this CSV batch", reasons)
        self.assertIn("no imported business", reasons)
        self.assertIn("unsafe ZIP path", reasons)

        applied = self.client.post(
            f"/api/admin/business-imports/{self.batch.id}/images/{body['id']}/apply/"
        )
        self.assertEqual(applied.status_code, 200, applied.content)
        self.assertEqual(applied.json()["created_image_count"], 3)
        self.assertEqual(ListingImage.objects.filter(listing=self.listing).count(), 3)
        self.assertEqual(
            set(ListingImage.objects.filter(listing=self.listing).values_list("role", flat=True)),
            {"logo", "cover", "gallery"},
        )
        self.listing.refresh_from_db()
        self.other.refresh_from_db()
        self.assertEqual(self.listing.status, Listing.Status.DRAFT)
        self.assertEqual(self.listing.phone, "6195551001")
        self.assertEqual(self.other.status, Listing.Status.PUBLISHED)
        self.assertTrue(self.other.is_featured)
        self.assertEqual(ListingImage.objects.filter(listing=self.other).count(), 0)

        again = self.client.post(
            f"/api/admin/business-imports/{self.batch.id}/images/{body['id']}/apply/"
        )
        self.assertEqual(again.status_code, 200)
        self.assertEqual(ListingImage.objects.count(), 3)

    def test_existing_logo_is_preserved_unless_replacement_is_approved(self):
        ListingImage.objects.create(
            listing=self.listing,
            image=ContentFile(self.red, name="existing-logo.png"),
            role=ListingImage.Role.LOGO,
            media_status=ListingImage.MediaStatus.ACTIVE,
        )
        original = hashlib.sha256(self.red).hexdigest()
        preview = self._upload({"phase4-new/logo.png": self.blue, "phase4-new/cover.png": self.green})
        self.assertEqual(preview.status_code, 201, preview.content)
        self.assertEqual(preview.json()["preserved_count"], 1)
        self.assertEqual(preview.json()["create_count"], 1)
        applied = self.client.post(
            f"/api/admin/business-imports/{self.batch.id}/images/{preview.json()['id']}/apply/"
        )
        self.assertEqual(applied.json()["created_image_count"], 1)
        logo = ListingImage.objects.get(listing=self.listing, role=ListingImage.Role.LOGO)
        with logo.image.open("rb") as handle:
            self.assertEqual(hashlib.sha256(handle.read()).hexdigest(), original)
        logo.image.close()

        replacement = self._upload(
            {"phase4-new/logo.png": self.blue},
            replace=True,
        )
        self.assertEqual(replacement.json()["replace_count"], 1)
        self.client.post(
            f"/api/admin/business-imports/{self.batch.id}/images/{replacement.json()['id']}/apply/"
        )
        logos = list(ListingImage.objects.filter(listing=self.listing, role=ListingImage.Role.LOGO))
        self.assertEqual(len(logos), 1)
        with logos[0].image.open("rb") as handle:
            self.assertEqual(hashlib.sha256(handle.read()).hexdigest(), hashlib.sha256(self.blue).hexdigest())
        logos[0].image.close()
        self.assertEqual(
            ListingImage.objects.filter(listing=self.listing, role=ListingImage.Role.GALLERY).count(),
            1,
        )

    def test_invalid_image_bytes_and_non_staff_are_rejected(self):
        bad = self._upload({"phase4-new/logo.png": b"this is not a png"})
        self.assertEqual(bad.status_code, 201, bad.content)
        self.assertEqual(bad.json()["create_count"], 0)
        self.assertIn("not a valid", bad.json()["errors"][0]["reason"])
        self.assertEqual(ListingImage.objects.count(), 0)

        outsider = User.objects.create_user(
            username="zip-user",
            email="zip-user@korook.com",
            password="UserPass!234",
        )
        client = Client(enforce_csrf_checks=False)
        client.force_login(outsider)
        denied = client.post(
            f"/api/admin/business-imports/{self.batch.id}/images/",
            {
                "file": SimpleUploadedFile(
                    "images.zip",
                    _zip({"phase4-new/logo.png": self.red}),
                    content_type="application/zip",
                )
            },
        )
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(BusinessImageImport.objects.count(), 1)

    def test_flat_zip_matches_unique_names_and_leaves_ambiguous_files_unassigned(self):
        cafe_a = Listing.objects.create(
            user=self.owner,
            title="Ambiguous Cafe",
            business_name="Ambiguous Cafe",
            city="San Diego",
            state="CA",
            address="1 A St",
            contact_info="a@example.com",
            import_source_id="cafe-a",
            status=Listing.Status.DRAFT,
        )
        cafe_b = Listing.objects.create(
            user=self.owner,
            title="Ambiguous Cafe",
            business_name="Ambiguous Cafe",
            city="La Jolla",
            state="CA",
            address="2 B St",
            contact_info="b@example.com",
            import_source_id="cafe-b",
            status=Listing.Status.DRAFT,
        )
        published = Listing.objects.create(
            user=self.owner,
            title="Harbor Grill",
            business_name="Harbor Grill",
            city="San Diego",
            state="CA",
            address="50 Harbor Dr",
            contact_info="harbor@example.com",
            phone="6195552222",
            import_source_id="harbor-existing",
            status=Listing.Status.PUBLISHED,
            is_featured=True,
        )
        outside = Listing.objects.create(
            user=self.owner,
            title="Outside Kitchen",
            business_name="Outside Kitchen",
            city="San Diego",
            state="CA",
            address="9 Outside St",
            contact_info="outside@example.com",
            import_source_id="outside-kitchen",
            status=Listing.Status.PUBLISHED,
        )
        self.batch.source_csv = (
            "business_name,category,address,city,state,source_id,phone\n"
            "Fresh Kitchen,Food,100 Harbor Dr,San Diego,CA,phase4-new,6195551001\n"
            "Ambiguous Cafe,Food,1 A St,San Diego,CA,cafe-a,\n"
            "Ambiguous Cafe,Food,2 B St,La Jolla,CA,cafe-b,\n"
            "Published Duplicate,Food,77 Other St,San Diego,CA,,6195552222\n"
            "Review Spa,Medical Spa,3 Review St,San Diego,CA,spa-invalid,\n"
        )
        self.batch.save(update_fields=["source_csv"])
        preview = self._upload(
            {
                "Fresh Kitchen logo.png": self.red,
                "Ambiguous Cafe.jpg": self.blue,
                "Published Duplicate cover.jpg": self.green,
                "Review Spa.jpg": self.red,
                f"{self.listing.id} gallery.png": self.blue,
            }
        )
        self.assertEqual(preview.status_code, 201, preview.content)
        body = preview.json()
        self.assertEqual(ListingImage.objects.count(), 0)
        files = {row["path"]: row for row in body["files"]}
        self.assertEqual(files["Fresh Kitchen logo.png"]["action"], "create")
        self.assertEqual(files["Fresh Kitchen logo.png"]["role"], "logo")
        self.assertEqual(files["Fresh Kitchen logo.png"]["match_method"], "business_name")
        self.assertEqual(files["Fresh Kitchen logo.png"]["business_name"], "Fresh Kitchen")
        self.assertEqual(files["Ambiguous Cafe.jpg"]["action"], "needs_review")
        self.assertEqual(files["Ambiguous Cafe.jpg"]["listing_id"], None)
        self.assertIn("more than one business", files["Ambiguous Cafe.jpg"]["reason"])
        self.assertEqual(files["Published Duplicate cover.jpg"]["action"], "create")
        self.assertEqual(files["Published Duplicate cover.jpg"]["role"], "cover")
        self.assertEqual(files["Published Duplicate cover.jpg"]["listing_id"], published.id)
        self.assertEqual(files["Published Duplicate cover.jpg"]["match_method"], "business_name")
        self.assertEqual(files["Review Spa.jpg"]["action"], "needs_review")
        self.assertEqual(files[f"{self.listing.id} gallery.png"]["match_method"], "listing_id")
        self.assertEqual(files[f"{self.listing.id} gallery.png"]["role"], "gallery")
        outside_names = {row["business_name"] for row in body["files"]}
        self.assertNotIn("Outside Kitchen", outside_names)

        applied = self.client.post(
            f"/api/admin/business-imports/{self.batch.id}/images/{body['id']}/apply/",
            data="{}",
            content_type="application/json",
        )
        self.assertEqual(applied.status_code, 200, applied.content)
        self.assertEqual(ListingImage.objects.filter(listing=self.listing).count(), 2)
        self.assertEqual(
            ListingImage.objects.get(listing=self.listing, role=ListingImage.Role.LOGO).image.name[-4:],
            ".png",
        )
        self.assertEqual(ListingImage.objects.filter(listing=published).count(), 1)
        self.assertEqual(ListingImage.objects.filter(listing=cafe_a).count(), 0)
        self.assertEqual(ListingImage.objects.filter(listing=cafe_b).count(), 0)
        self.assertEqual(ListingImage.objects.filter(listing=outside).count(), 0)
        published.refresh_from_db()
        self.assertEqual(published.business_name, "Harbor Grill")
        self.assertEqual(published.status, Listing.Status.PUBLISHED)
        self.assertTrue(published.is_featured)
        self.assertEqual(self.listing.status, Listing.Status.DRAFT)
        repeated_upload = self._upload(
            {
                "Fresh Kitchen logo.png": self.red,
                "Published Duplicate cover.jpg": self.green,
            }
        )
        self.assertEqual(repeated_upload.status_code, 201, repeated_upload.content)
        self.assertEqual(repeated_upload.json()["create_count"], 0)
        self.assertGreaterEqual(repeated_upload.json()["duplicate_count"], 2)

        decided = self.client.post(
            f"/api/admin/business-imports/{self.batch.id}/images/",
            {
                "file": SimpleUploadedFile(
                    "review.zip",
                    _zip({"Ambiguous Cafe.jpg": self.blue, "Review Spa.jpg": self.green}),
                    content_type="application/zip",
                )
            },
        )
        self.assertEqual(decided.status_code, 201, decided.content)
        rejected = self.client.post(
            f"/api/admin/business-imports/{self.batch.id}/images/{decided.json()['id']}/apply/",
            data={"decisions": [{"path": "Review Spa.jpg", "listing_id": outside.id, "role": "gallery"}]},
            content_type="application/json",
        )
        self.assertEqual(rejected.status_code, 400, rejected.content)
        self.assertEqual(ListingImage.objects.filter(listing=outside).count(), 0)
        approved = self.client.post(
            f"/api/admin/business-imports/{self.batch.id}/images/{decided.json()['id']}/apply/",
            data={"decisions": [{"path": "Ambiguous Cafe.jpg", "listing_id": cafe_a.id, "role": "gallery"}]},
            content_type="application/json",
        )
        self.assertEqual(approved.status_code, 200, approved.content)
        self.assertEqual(ListingImage.objects.filter(listing=cafe_a).count(), 1)
        self.assertEqual(ListingImage.objects.filter(listing=cafe_b).count(), 0)
        self.assertFalse(Listing.objects.filter(import_source_id="spa-invalid").exists())

        again = self.client.post(
            f"/api/admin/business-imports/{self.batch.id}/images/{body['id']}/apply/",
            data="{}",
            content_type="application/json",
        )
        self.assertEqual(again.status_code, 200, again.content)
        self.assertEqual(ListingImage.objects.filter(listing=self.listing).count(), 2)
        self.assertEqual(ListingImage.objects.filter(listing=published).count(), 1)

    def test_flat_logo_preserves_existing_logo_until_replacement_is_approved(self):
        ListingImage.objects.create(
            listing=self.listing,
            image=ContentFile(self.red, name="existing-logo.png"),
            role=ListingImage.Role.LOGO,
            media_status=ListingImage.MediaStatus.ACTIVE,
        )
        original = hashlib.sha256(self.red).hexdigest()
        preview = self._upload({"Fresh Kitchen logo.png": self.blue})
        self.assertEqual(preview.status_code, 201, preview.content)
        self.assertEqual(preview.json()["preserved_count"], 1)
        self.assertEqual(preview.json()["create_count"], 0)
        self.assertEqual(ListingImage.objects.count(), 1)
        applied = self.client.post(
            f"/api/admin/business-imports/{self.batch.id}/images/{preview.json()['id']}/apply/"
        )
        self.assertEqual(applied.json()["created_image_count"], 0)
        logo = ListingImage.objects.get(listing=self.listing, role=ListingImage.Role.LOGO)
        with logo.image.open("rb") as handle:
            self.assertEqual(hashlib.sha256(handle.read()).hexdigest(), original)
        logo.image.close()
        self.listing.refresh_from_db()
        self.assertEqual(self.listing.phone, "6195551001")

    def test_flat_jpeg_drops_embedded_metadata(self):
        image = Image.new("RGB", (8, 8), "blue")
        exif = Image.Exif()
        exif[0x010E] = "secret-gps-note"
        buffer = io.BytesIO()
        image.save(buffer, format="JPEG", exif=exif)
        payload = buffer.getvalue()
        self.assertIn(b"secret-gps-note", payload)
        preview = self._upload({"Fresh Kitchen.jpg": payload})
        self.assertEqual(preview.status_code, 201, preview.content)
        self.assertEqual(preview.json()["files"][0]["role"], "gallery")
        self.assertEqual(preview.json()["files"][0]["match_method"], "business_name")
        applied = self.client.post(
            f"/api/admin/business-imports/{self.batch.id}/images/{preview.json()['id']}/apply/"
        )
        self.assertEqual(applied.status_code, 200, applied.content)
        saved = ListingImage.objects.get(listing=self.listing)
        with saved.image.open("rb") as handle:
            stored = handle.read()
        saved.image.close()
        self.assertNotIn(b"secret-gps-note", stored)
        self.listing.refresh_from_db()
        self.assertEqual(self.listing.business_name, "Fresh Kitchen")
