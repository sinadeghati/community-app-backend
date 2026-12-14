import base64

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from rest_framework import status
from rest_framework.test import APIClient

from accounts.models import get_or_create_email_profile
from .models import Listing, ListingImage


PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


def sample_hours(*, sunday_closed=True):
    hours = {}
    for day in (
        "monday",
        "tuesday",
        "wednesday",
        "thursday",
        "friday",
        "saturday",
        "sunday",
    ):
        hours[day] = {
            "closed": day == "sunday" and sunday_closed,
            "open": "09:00",
            "close": "17:00",
        }
    return hours


class BusinessProfileSyncTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(
            username="profile_owner",
            email="profile-owner@example.com",
            password="SecurePass123!",
        )
        self.other = User.objects.create_user(
            username="profile_other",
            email="profile-other@example.com",
            password="SecurePass123!",
        )
        get_or_create_email_profile(self.owner).mark_verified()
        get_or_create_email_profile(self.other).mark_verified()
        self.owner_client = APIClient()
        self.other_client = APIClient()
        self.visitor = APIClient()
        self._login(self.owner_client, "profile_owner")
        self._login(self.other_client, "profile_other")

    def _login(self, client, username):
        response = client.post(
            "/api/accounts/login/",
            {"username": username, "password": "SecurePass123!"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {response.data['access']}")

    def _profile_payload(self, **overrides):
        payload = {
            "title": "Korook Sync Test 2026",
            "business_name": "Korook Sync Test 2026",
            "city": "San Diego",
            "state": "CA",
            "address": "1350 Market Street, San Diego, CA 92101",
            "street_address": "1350 Market Street",
            "postal_code": "92101",
            "description": "Lunch counter",
            "about": "Lunch counter",
            "contact_info": "5550100199",
            "phone": "5550100199",
            "website": "example.com",
            "instagram": "@korook",
            "category": "Home Catering",
            "latitude": 32.75,
            "longitude": -117.16,
            "business_hours": sample_hours(),
            "hours_configured": True,
        }
        payload.update(overrides)
        return payload

    def _image(self, name):
        return SimpleUploadedFile(name, PNG_BYTES, content_type="image/png")

    def test_owner_update_is_visible_to_a_public_visitor_and_another_device(self):
        created = self.owner_client.post(
            "/api/listings/",
            self._profile_payload(title="Test 1", business_name="Test 1"),
            format="json",
        )
        self.assertEqual(created.status_code, status.HTTP_201_CREATED)
        listing_id = created.data["id"]
        self.assertEqual(created.data["business_name"], "Test 1")
        self.assertEqual(created.data["status"], "published")

        updated = self.owner_client.patch(
            f"/api/my-listing/{listing_id}/",
            self._profile_payload(),
            format="json",
        )
        self.assertEqual(updated.status_code, status.HTTP_200_OK)
        self.assertEqual(updated.data["title"], "Korook Sync Test 2026")
        self.assertEqual(updated.data["business_name"], "Korook Sync Test 2026")
        self.assertEqual(updated.data["address"], "1350 Market Street, San Diego, CA 92101")
        self.assertEqual(updated.data["street_address"], "1350 Market Street")
        self.assertEqual(updated.data["postal_code"], "92101")
        self.assertEqual(updated.data["website"], "https://example.com")
        self.assertEqual(updated.data["instagram"], "@korook")
        self.assertEqual(updated.data["phone"], "5550100199")
        self.assertEqual(updated.data["contact_info"], "5550100199")
        self.assertTrue(updated.data["hours_configured"])
        self.assertEqual(updated.data["business_hours"]["monday"]["open"], "09:00")
        self.assertTrue(updated.data["business_hours"]["sunday"]["closed"])

        public = self.visitor.get(f"/api/listings/{listing_id}/")
        owner_again = self.owner_client.get(f"/api/my-listing/{listing_id}/")
        self.assertEqual(public.status_code, status.HTTP_200_OK)
        self.assertEqual(owner_again.status_code, status.HTTP_200_OK)
        for payload in (public.data, owner_again.data):
            self.assertEqual(payload["business_name"], "Korook Sync Test 2026")
            self.assertEqual(payload["address"], "1350 Market Street, San Diego, CA 92101")
            self.assertEqual(payload["website"], "https://example.com")
            self.assertEqual(payload["instagram"], "@korook")
            self.assertEqual(payload["phone"], "5550100199")
            self.assertEqual(payload["business_hours"], sample_hours())

    def test_other_user_cannot_update_or_upload(self):
        created = self.owner_client.post(
            "/api/listings/",
            self._profile_payload(),
            format="json",
        )
        listing_id = created.data["id"]

        denied = self.other_client.patch(
            f"/api/my-listing/{listing_id}/",
            {"title": "Hijacked", "business_name": "Hijacked"},
            format="json",
        )
        self.assertEqual(denied.status_code, status.HTTP_404_NOT_FOUND)

        denied_public = self.other_client.patch(
            f"/api/listings/{listing_id}/",
            {"instagram": "@stolen"},
            format="json",
        )
        self.assertEqual(denied_public.status_code, status.HTTP_404_NOT_FOUND)

        upload = self.other_client.post(
            f"/api/listings/{listing_id}/images/",
            {"image": self._image("stolen.png"), "role": "cover"},
            format="multipart",
        )
        self.assertEqual(upload.status_code, status.HTTP_404_NOT_FOUND)

        listing = Listing.objects.get(pk=listing_id)
        self.assertEqual(listing.business_name, "Korook Sync Test 2026")
        self.assertEqual(listing.instagram, "@korook")
        self.assertEqual(listing.images.count(), 0)

    def test_public_visitor_cannot_read_a_draft(self):
        created = self.owner_client.post(
            "/api/listings/",
            self._profile_payload(latitude=None, longitude=None),
            format="json",
        )
        self.assertEqual(created.status_code, status.HTTP_201_CREATED)
        self.assertEqual(created.data["status"], "draft")
        listing_id = created.data["id"]

        public = self.visitor.get(f"/api/listings/{listing_id}/")
        self.assertEqual(public.status_code, status.HTTP_404_NOT_FOUND)

        owner = self.owner_client.get(f"/api/my-listing/{listing_id}/")
        self.assertEqual(owner.status_code, status.HTTP_200_OK)
        self.assertEqual(owner.data["business_hours"]["friday"]["close"], "17:00")

        listed = self.visitor.get("/api/listings/")
        self.assertNotIn(listing_id, [item["id"] for item in listed.data])

    def test_existing_divergent_name_is_preserved_until_explicitly_edited(self):
        listing = Listing.objects.create(
            user=self.owner,
            title="Legal Name",
            city="San Diego",
            state="CA",
            contact_info="5550100199",
            latitude=32.75,
            longitude=-117.16,
        )
        Listing.objects.filter(pk=listing.pk).update(
            title="Legal Name",
            business_name="Storefront Name",
        )

        untouched = self.visitor.get(f"/api/listings/{listing.id}/")
        self.assertEqual(untouched.data["title"], "Legal Name")
        self.assertEqual(untouched.data["business_name"], "Storefront Name")

        city_only = self.owner_client.patch(
            f"/api/my-listing/{listing.id}/",
            {"city": "La Jolla"},
            format="json",
        )
        self.assertEqual(city_only.status_code, status.HTTP_200_OK)
        listing.refresh_from_db()
        self.assertEqual(listing.city, "La Jolla")
        self.assertEqual(listing.title, "Legal Name")
        self.assertEqual(listing.business_name, "Storefront Name")

        renamed_title = self.owner_client.patch(
            f"/api/my-listing/{listing.id}/",
            {"title": "New Legal Name"},
            format="json",
        )
        self.assertEqual(renamed_title.status_code, status.HTTP_200_OK)
        listing.refresh_from_db()
        self.assertEqual(listing.title, "New Legal Name")
        self.assertEqual(listing.business_name, "Storefront Name")

        explicit = self.owner_client.patch(
            f"/api/my-listing/{listing.id}/",
            {"title": "Korook Sync Test 2026", "business_name": "Korook Sync Test 2026"},
            format="json",
        )
        self.assertEqual(explicit.status_code, status.HTTP_200_OK)
        listing.refresh_from_db()
        self.assertEqual(listing.title, "Korook Sync Test 2026")
        self.assertEqual(listing.business_name, "Korook Sync Test 2026")

    def test_title_change_updates_business_name_when_they_already_match(self):
        listing = Listing.objects.create(
            user=self.owner,
            title="Test 1",
            business_name="Test 1",
            city="San Diego",
            state="CA",
            contact_info="5550100199",
            latitude=32.75,
            longitude=-117.16,
        )
        response = self.owner_client.patch(
            f"/api/my-listing/{listing.id}/",
            {"title": "Korook Sync Test 2026"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        listing.refresh_from_db()
        self.assertEqual(listing.title, "Korook Sync Test 2026")
        self.assertEqual(listing.business_name, "Korook Sync Test 2026")

    def test_invalid_hours_are_rejected_and_existing_hours_stay(self):
        created = self.owner_client.post(
            "/api/listings/",
            self._profile_payload(),
            format="json",
        )
        listing_id = created.data["id"]
        invalid = self.owner_client.patch(
            f"/api/my-listing/{listing_id}/",
            {"business_hours": {"monday": {"closed": False, "open": "9am", "close": "17:00"}}},
            format="json",
        )
        self.assertEqual(invalid.status_code, status.HTTP_400_BAD_REQUEST)
        listing = Listing.objects.get(pk=listing_id)
        self.assertEqual(listing.business_hours["monday"]["open"], "09:00")

        disabled = self.owner_client.patch(
            f"/api/my-listing/{listing_id}/",
            {"hours_configured": False, "business_hours": None},
            format="json",
        )
        self.assertEqual(disabled.status_code, status.HTTP_200_OK)
        listing.refresh_from_db()
        self.assertFalse(listing.hours_configured)
        self.assertIsNone(listing.business_hours)

    def test_cover_and_logo_roles_do_not_replace_gallery_images(self):
        created = self.owner_client.post(
            "/api/listings/",
            self._profile_payload(),
            format="json",
        )
        listing_id = created.data["id"]

        gallery = self.owner_client.post(
            f"/api/listings/{listing_id}/images/",
            {"image": self._image("gallery.png")},
            format="multipart",
        )
        self.assertEqual(gallery.status_code, status.HTTP_201_CREATED)
        self.assertEqual(gallery.data["role"], "gallery")

        first_cover = self.owner_client.post(
            f"/api/listings/{listing_id}/images/",
            {"image": self._image("cover-old.png"), "role": "cover"},
            format="multipart",
        )
        self.assertEqual(first_cover.status_code, status.HTTP_201_CREATED)
        logo = self.owner_client.post(
            f"/api/listings/{listing_id}/images/",
            {"image": self._image("logo.png"), "role": "logo"},
            format="multipart",
        )
        self.assertEqual(logo.status_code, status.HTTP_201_CREATED)
        latest_cover = self.owner_client.post(
            f"/api/listings/{listing_id}/images/",
            {"image": self._image("cover-new.png"), "role": "cover"},
            format="multipart",
        )
        self.assertEqual(latest_cover.status_code, status.HTTP_201_CREATED)

        listing = Listing.objects.get(pk=listing_id)
        self.assertEqual(
            list(listing.images.order_by("id").values_list("role", flat=True)),
            ["gallery", "cover", "logo", "cover"],
        )
        self.assertEqual(listing.images.count(), 4)

        public = self.visitor.get(f"/api/listings/{listing_id}/")
        self.assertIn("cover-new", public.data["cover_image"])
        self.assertIn("logo", public.data["logo"])
        roles = [image["role"] for image in public.data["images"]]
        self.assertEqual(roles.count("gallery"), 1)
        self.assertEqual(roles.count("logo"), 1)
        self.assertEqual(roles.count("cover"), 2)

        owner_view = self.owner_client.get(f"/api/my-listing/{listing_id}/")
        self.assertEqual(owner_view.data["cover_image"], public.data["cover_image"])
        self.assertEqual(owner_view.data["logo"], public.data["logo"])

    def _content_payload(self):
        return {
            "email": "shop@example.com",
            "business_offerings": [
                {
                    "id": "offering-1",
                    "title": "Lunch tray",
                    "description": "Daily tray",
                    "price": "$12",
                    "image": "https://cdn.example/lunch.jpg",
                    "category": "product",
                    "featured": True,
                    "discountPercent": 10,
                    "availability": "available",
                }
            ],
            "business_updates": [
                {
                    "id": "update-1",
                    "type": "announcement",
                    "title": "Now open",
                    "description": "Weekday lunch",
                    "image": "",
                    "expiresAt": "2026-12-31T23:59:00+00:00",
                    "createdAt": "2026-12-13T18:00:00+00:00",
                }
            ],
        }

    def test_owner_content_is_visible_to_another_device_without_the_account_email(self):
        created = self.owner_client.post(
            "/api/listings/",
            self._profile_payload(),
            format="json",
        )
        self.assertEqual(created.status_code, status.HTTP_201_CREATED)
        listing_id = created.data["id"]
        self.assertEqual(created.data["email"], "")
        self.assertEqual(created.data["business_offerings"], [])
        self.assertEqual(created.data["business_updates"], [])
        self.assertNotIn(self.owner.email, str(created.data))

        updated = self.owner_client.patch(
            f"/api/my-listing/{listing_id}/",
            self._content_payload(),
            format="json",
        )
        self.assertEqual(updated.status_code, status.HTTP_200_OK)
        self.assertEqual(updated.data["email"], "shop@example.com")
        self.assertEqual(updated.data["business_offerings"][0]["title"], "Lunch tray")
        self.assertEqual(updated.data["business_updates"][0]["title"], "Now open")
        self.assertNotIn(self.owner.email, str(updated.data))

        public = self.visitor.get(f"/api/listings/{listing_id}/")
        owner_again = self.owner_client.get(f"/api/my-listing/{listing_id}/")
        self.assertEqual(public.status_code, status.HTTP_200_OK)
        for payload in (public.data, owner_again.data):
            self.assertEqual(payload["email"], "shop@example.com")
            self.assertEqual(payload["business_offerings"], updated.data["business_offerings"])
            self.assertEqual(payload["business_updates"], updated.data["business_updates"])
            self.assertNotIn(self.owner.email, str(payload))

        denied = self.other_client.patch(
            f"/api/my-listing/{listing_id}/",
            {"email": "stolen@example.com", "business_offerings": []},
            format="json",
        )
        self.assertEqual(denied.status_code, status.HTTP_404_NOT_FOUND)
        listing = Listing.objects.get(pk=listing_id)
        self.assertEqual(listing.business_email, "shop@example.com")
        self.assertEqual(listing.business_offerings[0]["title"], "Lunch tray")

    def test_invalid_content_does_not_replace_saved_content(self):
        created = self.owner_client.post(
            "/api/listings/",
            self._profile_payload(),
            format="json",
        )
        listing_id = created.data["id"]
        saved = self.owner_client.patch(
            f"/api/my-listing/{listing_id}/",
            self._content_payload(),
            format="json",
        )
        self.assertEqual(saved.status_code, status.HTTP_200_OK)

        invalid = self.owner_client.patch(
            f"/api/my-listing/{listing_id}/",
            {
                "email": "not-an-email",
                "business_offerings": [
                    {"title": "Bad", "image": "file:///local-offering.jpg"}
                ],
                "business_updates": [{"title": "Bad", "type": "secret"}],
            },
            format="json",
        )
        self.assertEqual(invalid.status_code, status.HTTP_400_BAD_REQUEST)
        listing = Listing.objects.get(pk=listing_id)
        self.assertEqual(listing.business_email, "shop@example.com")
        self.assertEqual(listing.business_offerings[0]["title"], "Lunch tray")
        self.assertEqual(listing.business_updates[0]["title"], "Now open")

    def test_offering_image_role_does_not_change_gallery_media(self):
        created = self.owner_client.post(
            "/api/listings/",
            self._profile_payload(),
            format="json",
        )
        listing_id = created.data["id"]
        gallery = self.owner_client.post(
            f"/api/listings/{listing_id}/images/",
            {"image": self._image("gallery.png"), "role": "gallery"},
            format="multipart",
        )
        offering = self.owner_client.post(
            f"/api/listings/{listing_id}/images/",
            {"image": self._image("offering.png"), "role": "offering"},
            format="multipart",
        )
        announcement = self.owner_client.post(
            f"/api/listings/{listing_id}/images/",
            {"image": self._image("announcement.png"), "role": "announcement"},
            format="multipart",
        )
        self.assertEqual(gallery.status_code, status.HTTP_201_CREATED)
        self.assertEqual(offering.status_code, status.HTTP_201_CREATED)
        self.assertEqual(announcement.status_code, status.HTTP_201_CREATED)
        self.assertEqual(gallery.data["role"], "gallery")
        self.assertEqual(offering.data["role"], "offering")
        self.assertEqual(announcement.data["role"], "announcement")

        listing = Listing.objects.get(pk=listing_id)
        self.assertEqual(
            list(listing.images.order_by("id").values_list("role", flat=True)),
            ["gallery", "offering", "announcement"],
        )
        public = self.visitor.get(f"/api/listings/{listing_id}/")
        self.assertIsNone(public.data["cover_image"])
        self.assertIsNone(public.data["logo"])

    def test_draft_content_stays_hidden_and_existing_rows_start_empty(self):
        created = self.owner_client.post(
            "/api/listings/",
            self._profile_payload(
                latitude=None,
                longitude=None,
                **self._content_payload(),
            ),
            format="json",
        )
        self.assertEqual(created.status_code, status.HTTP_201_CREATED)
        self.assertEqual(created.data["status"], "draft")
        public = self.visitor.get(f"/api/listings/{created.data['id']}/")
        self.assertEqual(public.status_code, status.HTTP_404_NOT_FOUND)
        owner = self.owner_client.get(f"/api/my-listing/{created.data['id']}/")
        self.assertEqual(owner.data["business_offerings"][0]["title"], "Lunch tray")

        untouched = Listing.objects.create(
            user=self.owner,
            title="Existing Record",
            business_name="Existing Record",
            city="San Diego",
            state="CA",
            contact_info="5550100100",
            latitude=32.75,
            longitude=-117.16,
        )
        listed = self.visitor.get(f"/api/listings/{untouched.id}/")
        self.assertEqual(listed.data["email"], "")
        self.assertEqual(listed.data["business_offerings"], [])
        self.assertEqual(listed.data["business_updates"], [])
        self.assertEqual(untouched.images.count(), 0)
