from django.contrib.auth.models import User
from django.db import connection
from django.test import Client, TestCase
from django.test.utils import CaptureQueriesContext
from unittest.mock import patch

from listings.models import Listing


class BusinessBulkStatusTests(TestCase):
    def setUp(self):
        self.client = Client(enforce_csrf_checks=False)
        self.staff = User.objects.create_user(
            username="bulk-staff",
            email="bulk-staff@korook.com",
            password="StaffPass!234",
            is_staff=True,
        )
        self.owner = User.objects.create_user(
            username="bulk-owner",
            email="bulk-owner@korook.com",
            password="OwnerPass!234",
        )
        self.client.post(
            "/api/admin/auth/login/",
            {"username": "bulk-staff", "password": "StaffPass!234"},
            content_type="application/json",
        )

    def _listing(self, title, **kwargs):
        defaults = {
            "user": self.owner,
            "title": title,
            "business_name": f"{title} Name",
            "city": "San Diego",
            "state": "CA",
            "address": "1 Main St",
            "contact_info": "desk@example.com",
            "phone": "619-555-0100",
            "description": "Keep this description",
            "latitude": 32.714093,
            "longitude": -117.1609763,
            "status": Listing.Status.DRAFT,
            "is_featured": True,
            "admin_note": "Keep this note",
        }
        defaults.update(kwargs)
        return Listing.objects.create(**defaults)

    def _unchanged_fields(self, listing):
        listing.refresh_from_db()
        self.assertEqual(listing.business_name, f"{listing.title} Name")
        self.assertEqual(listing.phone, "619-555-0100")
        self.assertEqual(listing.description, "Keep this description")
        self.assertEqual(listing.latitude, 32.714093)
        self.assertEqual(listing.longitude, -117.1609763)
        self.assertTrue(listing.is_featured)
        self.assertEqual(listing.admin_note, "Keep this note")

    def test_non_staff_cannot_bulk_update(self):
        outsider = User.objects.create_user(
            username="bulk-user",
            email="bulk-user@korook.com",
            password="UserPass!234",
        )
        listing = self._listing("Closed Kitchen")
        client = Client(enforce_csrf_checks=False)
        client.force_login(outsider)
        response = client.post(
            "/api/admin/businesses/bulk-status/",
            {"action": "publish", "selection": "ids", "ids": [listing.id]},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 403)
        listing.refresh_from_db()
        self.assertEqual(listing.status, Listing.Status.DRAFT)

    def test_publish_selected_ids_skips_and_reports_missing(self):
        draft = self._listing("Draft Kitchen")
        published = self._listing("Already Open", status=Listing.Status.PUBLISHED)
        untouched = self._listing("Leave Me", phone="619-555-0199", description="Other")
        response = self.client.post(
            "/api/admin/businesses/bulk-status/",
            {
                "action": "publish",
                "selection": "ids",
                "ids": [draft.id, published.id, 999999],
            },
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["target_status"], "published")
        self.assertEqual(body["matched"], 2)
        self.assertEqual(body["updated"], 1)
        self.assertEqual(body["skipped"], 1)
        self.assertEqual(body["failed"], [{"id": 999999, "reason": "not_found"}])
        draft.refresh_from_db()
        published.refresh_from_db()
        untouched.refresh_from_db()
        self.assertEqual(draft.status, Listing.Status.PUBLISHED)
        self.assertEqual(published.status, Listing.Status.PUBLISHED)
        self.assertEqual(untouched.status, Listing.Status.DRAFT)
        self.assertEqual(untouched.phone, "619-555-0199")
        self._unchanged_fields(draft)

    def test_filter_selection_updates_only_matching_rows_in_chunks(self):
        matching = [
            self._listing(f"Match {index}", city="Irvine")
            for index in range(5)
        ]
        other_city = self._listing("Other City", city="Los Angeles")
        already_hidden = self._listing(
            "Already Hidden",
            city="Irvine",
            status=Listing.Status.HIDDEN,
        )
        with (
            patch("korook_admin.business_views.BULK_STATUS_CHUNK", 2),
            CaptureQueriesContext(connection) as queries,
        ):
            response = self.client.post(
                "/api/admin/businesses/bulk-status/",
                {
                    "action": "hide",
                    "selection": "filters",
                    "filters": {"city": "Irvine", "search": "Match", "status": "draft"},
                },
                content_type="application/json",
            )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["updated"], 5)
        self.assertEqual(body["skipped"], 0)
        self.assertEqual(body["failed"], [])
        status_updates = [
            query
            for query in queries.captured_queries
            if query["sql"].lstrip().upper().startswith("UPDATE")
        ]
        self.assertGreaterEqual(len(status_updates), 3)
        for listing in matching:
            listing.refresh_from_db()
            self.assertEqual(listing.status, Listing.Status.HIDDEN)
            self._unchanged_fields(listing)
        other_city.refresh_from_db()
        already_hidden.refresh_from_db()
        self.assertEqual(other_city.status, Listing.Status.DRAFT)
        self.assertEqual(already_hidden.status, Listing.Status.HIDDEN)

    def test_draft_action_and_invalid_input(self):
        listing = self._listing("Move Back", status=Listing.Status.PUBLISHED)
        response = self.client.post(
            "/api/admin/businesses/bulk-status/",
            {"action": "draft", "selection": "ids", "ids": [listing.id]},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        listing.refresh_from_db()
        self.assertEqual(listing.status, Listing.Status.DRAFT)

        rejected = self.client.post(
            "/api/admin/businesses/bulk-status/",
            {"action": "delete", "selection": "ids", "ids": [listing.id]},
            content_type="application/json",
        )
        self.assertEqual(rejected.status_code, 400)
        listing.refresh_from_db()
        self.assertEqual(listing.status, Listing.Status.DRAFT)

        bad_filter = self.client.post(
            "/api/admin/businesses/bulk-status/",
            {
                "action": "hide",
                "selection": "filters",
                "filters": {"status": "archived"},
            },
            content_type="application/json",
        )
        self.assertEqual(bad_filter.status_code, 400)

    def test_public_discovery_hides_draft_and_hidden(self):
        published = self._listing("Visible Cafe", status=Listing.Status.PUBLISHED)
        draft = self._listing("Draft Cafe", status=Listing.Status.DRAFT)
        hidden = self._listing("Hidden Cafe", status=Listing.Status.HIDDEN)
        listing_ids = {
            item["id"]
            for item in self.client.get("/api/listings/").json()
        }
        self.assertIn(published.id, listing_ids)
        self.assertNotIn(draft.id, listing_ids)
        self.assertNotIn(hidden.id, listing_ids)
        self.assertEqual(self.client.get(f"/api/listings/{draft.id}/").status_code, 404)
        self.assertEqual(self.client.get(f"/api/listings/{hidden.id}/").status_code, 404)
        self.assertEqual(
            self.client.get(f"/api/listings/{published.id}/").status_code,
            200,
        )

    def test_publish_without_coordinates_stays_draft(self):
        blocked = self._listing("No Map", latitude=None, longitude=None)
        ready = self._listing("Mapped")
        response = self.client.post(
            "/api/admin/businesses/bulk-status/",
            {
                "action": "publish",
                "selection": "ids",
                "ids": [blocked.id, ready.id],
            },
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["updated"], 1)
        self.assertEqual(body["failed"], [{"id": blocked.id, "reason": "coordinates_required"}])
        blocked.refresh_from_db()
        ready.refresh_from_db()
        self.assertEqual(blocked.status, Listing.Status.DRAFT)
        self.assertEqual(ready.status, Listing.Status.PUBLISHED)
