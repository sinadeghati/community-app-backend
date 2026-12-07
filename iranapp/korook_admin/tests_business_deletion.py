import shutil
import tempfile
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.test import Client, TestCase, override_settings

from korook_platform.models import AdminAuditLog, BusinessImageImport, BusinessImportBatch
from listings.models import Listing, ListingImage
from listings.unclaimed import UNCLAIMED_LISTING_USERNAME

MEDIA = Path(tempfile.mkdtemp(prefix="korook-business-delete-"))


@override_settings(MEDIA_ROOT=MEDIA)
class BusinessDeletionTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA, ignore_errors=True)

    def setUp(self):
        self.client = Client(enforce_csrf_checks=False)
        self.staff = User.objects.create_user(
            username="delete-staff",
            email="delete-staff@korook.com",
            password="StaffPass!234",
            is_staff=True,
        )
        self.owner = User.objects.create_user(
            username="delete-owner",
            email="delete-owner@korook.com",
            password="OwnerPass!234",
        )
        self.placeholder = User.objects.create_user(
            username=UNCLAIMED_LISTING_USERNAME,
            email="unclaimed-listings@korook.internal",
            password="PlaceholderPass!234",
        )
        self.client.post(
            "/api/admin/auth/login/",
            {"username": "delete-staff", "password": "StaffPass!234"},
            content_type="application/json",
        )
        self.listing = self._listing("Pilot Delete Kitchen", self.placeholder, self.owner)
        self.other = self._listing("Other Harbor Grill", self.owner, self.owner)
        self.batch = BusinessImportBatch.objects.create(filename="pilot.csv", created_count=1)
        self.image_import = BusinessImageImport.objects.create(
            batch=self.batch,
            filename="pilot.zip",
            archive=b"zip-bytes",
            created_image_count=1,
        )

    def _listing(self, name, user, owner):
        return Listing.objects.create(
            user=user,
            owner=owner,
            title=name,
            business_name=name,
            city="Pilot City",
            state="CA",
            contact_info="pilot@example.com",
            status=Listing.Status.DRAFT,
        )

    def _image(self, listing, name, content, role):
        stored = default_storage.save(f"listings/{name}", ContentFile(content))
        return ListingImage.objects.create(
            listing=listing,
            image=stored,
            role=role,
            media_status=ListingImage.MediaStatus.ACTIVE,
        )

    def test_delete_removes_exclusive_media_and_keeps_accounts_and_history(self):
        logo = self._image(self.listing, "logo.png", b"logo-bytes", ListingImage.Role.LOGO)
        cover = self._image(self.listing, "cover.png", b"cover-bytes", ListingImage.Role.COVER)
        gallery = self._image(self.listing, "gallery.png", b"gallery-bytes", ListingImage.Role.GALLERY)
        other_logo = self._image(self.other, "other-logo.png", b"other-bytes", ListingImage.Role.LOGO)
        paths = [logo.image.name, cover.image.name, gallery.image.name, other_logo.image.name]

        response = self.client.delete(f"/api/admin/businesses/{self.listing.id}/")

        self.assertEqual(response.status_code, 204)
        self.assertFalse(Listing.objects.filter(pk=self.listing.id).exists())
        self.assertFalse(ListingImage.objects.filter(listing_id=self.listing.id).exists())
        for path in paths[:3]:
            self.assertFalse(default_storage.exists(path))
        self.assertTrue(default_storage.exists(other_logo.image.name))
        self.assertTrue(Listing.objects.filter(pk=self.other.id).exists())
        self.assertTrue(User.objects.filter(pk=self.owner.id).exists())
        self.assertTrue(User.objects.filter(pk=self.placeholder.id).exists())
        self.assertTrue(BusinessImportBatch.objects.filter(pk=self.batch.id).exists())
        self.assertTrue(BusinessImageImport.objects.filter(pk=self.image_import.id).exists())
        audit = AdminAuditLog.objects.get(action_type="business.delete", object_id=self.listing.id)
        self.assertIn("Pilot Delete Kitchen", audit.summary)
        self.assertIn("3 media files", audit.summary)

    def test_shared_file_is_preserved_for_the_other_business(self):
        shared = default_storage.save("listings/shared.png", ContentFile(b"shared-bytes"))
        ListingImage.objects.create(
            listing=self.listing,
            image=shared,
            role=ListingImage.Role.LOGO,
        )
        kept = ListingImage.objects.create(
            listing=self.other,
            image=shared,
            role=ListingImage.Role.COVER,
        )
        exclusive = self._image(
            self.listing, "only-gallery.png", b"gallery-bytes", ListingImage.Role.GALLERY
        )

        response = self.client.delete(f"/api/admin/businesses/{self.listing.id}/")

        self.assertEqual(response.status_code, 204)
        self.assertFalse(Listing.objects.filter(pk=self.listing.id).exists())
        self.assertFalse(default_storage.exists(exclusive.image.name))
        self.assertTrue(default_storage.exists(shared))
        kept.refresh_from_db()
        self.assertEqual(kept.listing_id, self.other.id)
        self.assertEqual(kept.image.name, shared)

    def test_storage_error_reports_partial_cleanup_and_keeps_the_business(self):
        first = self._image(self.listing, "first.png", b"first-bytes", ListingImage.Role.LOGO)
        second = self._image(self.listing, "second.png", b"second-bytes", ListingImage.Role.COVER)
        real_delete = default_storage.delete

        def fail_on_second(name):
            if name == second.image.name:
                raise OSError("storage unavailable")
            return real_delete(name)

        with patch("korook_admin.business_deletion.default_storage.delete", side_effect=fail_on_second):
            response = self.client.delete(f"/api/admin/businesses/{self.listing.id}/")

        self.assertEqual(response.status_code, 409)
        body = response.json()
        self.assertIn("The business was not deleted.", body["detail"])
        self.assertIn("1 media file was removed", body["detail"])
        self.assertEqual(body["deleted_files"], [first.image.name])
        self.assertEqual(body["failed_file"], second.image.name)
        self.assertTrue(Listing.objects.filter(pk=self.listing.id).exists())
        self.assertEqual(ListingImage.objects.filter(listing=self.listing).count(), 2)
        self.assertFalse(default_storage.exists(first.image.name))
        self.assertTrue(default_storage.exists(second.image.name))
        self.assertTrue(User.objects.filter(pk=self.owner.id).exists())
        self.assertTrue(User.objects.filter(pk=self.placeholder.id).exists())
        self.assertFalse(
            AdminAuditLog.objects.filter(action_type="business.delete", object_id=self.listing.id).exists()
        )
