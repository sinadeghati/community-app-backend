from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from geocode.location_preview import preview_address
from geocode.nominatim import GeocodeRateLimitError, GeocodeUpstreamError
from korook_admin.location_bulk import active_key, cancel_key, inflight_key
from korook_admin.tests_location_preview import house_result
from korook_platform.models import BusinessImportBatch
from listings.models import Listing


def accepted_preview(**changes):
    preview = {
        "stored_address": "100 Harbor Drive, San Diego, CA 92101, San Diego, CA",
        "matched_address": "100 Harbor Drive, San Diego, CA 92101, USA",
        "latitude": 32.72,
        "longitude": -117.17,
        "acceptable": True,
        "warning": "",
        "provider": "Nominatim",
    }
    preview.update(changes)
    return preview


@override_settings(GEOCODE_UPSTREAM_MIN_INTERVAL_SECONDS=0)
class BulkLocationTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = Client(enforce_csrf_checks=False)
        self.staff = User.objects.create_user(
            username="bulk-staff",
            email="bulk-staff@korook.com",
            password="StaffPass!234",
            is_staff=True,
        )
        self.client.post(
            "/api/admin/auth/login/",
            {"username": "bulk-staff", "password": "StaffPass!234"},
            content_type="application/json",
        )
        self.batch = self.make_batch()
        self.listing = self.make_listing("Harbor Draft", "csv-harbor")

    def make_batch(self, source_ids=("csv-harbor",), applied=True):
        return BusinessImportBatch.objects.create(
            filename="businesses.csv",
            source_csv="business_name,category,address,city,state\n",
            created_rows=[
                {
                    "row_number": index + 2,
                    "business_name": source_id,
                    "category": "Food",
                    "source_category": "Restaurant",
                    "source_id": source_id,
                }
                for index, source_id in enumerate(source_ids)
            ],
            created_count=len(source_ids),
            applied_at=timezone.now() if applied else None,
        )

    def make_listing(self, name, source_id, **changes):
        values = {
            "user": self.staff,
            "title": name,
            "business_name": name,
            "address": "100 Harbor Drive, San Diego, CA 92101",
            "city": "San Diego",
            "state": "CA",
            "contact_info": "harbor@example.com",
            "category": "Food",
            "import_source_category": "Restaurant",
            "import_source_id": source_id,
            "status": Listing.Status.DRAFT,
        }
        values.update(changes)
        return Listing.objects.create(**values)

    def preview_url(self, batch_id=None):
        return f"/api/admin/business-imports/{batch_id or self.batch.id}/location-previews/"

    def approval_url(self, batch_id=None):
        return f"/api/admin/business-imports/{batch_id or self.batch.id}/location-approvals/"

    def post_preview(self, listing_ids, operation_id="operation-1", batch_id=None):
        return self.client.post(
            self.preview_url(batch_id),
            {"listing_ids": listing_ids, "operation_id": operation_id},
            content_type="application/json",
        )

    def post_approval(self, approvals, operation_id="operation-approve", batch_id=None):
        return self.client.post(
            self.approval_url(batch_id),
            {"approvals": approvals, "operation_id": operation_id},
            content_type="application/json",
        )

    def finish(self, operation_id, batch_id=None):
        return self.client.post(
            f"{self.preview_url(batch_id)}finish/",
            {"operation_id": operation_id},
            content_type="application/json",
        )

    def approval_for(self, listing, **changes):
        payload = {
            "listing_id": listing.id,
            "latitude": 32.72,
            "longitude": -117.17,
            "stored_address": "100 Harbor Drive, San Diego, CA 92101, San Diego, CA",
            "acknowledge_unchecked_zip": False,
        }
        payload.update(changes)
        return payload

    def test_non_staff_cannot_preview_or_approve(self):
        outsider = Client(enforce_csrf_checks=False)
        User.objects.create_user(
            username="bulk-member",
            email="bulk-member@korook.com",
            password="MemberPass!234",
            is_staff=False,
        )
        outsider.post(
            "/api/admin/auth/login/",
            {"username": "bulk-member", "password": "MemberPass!234"},
            content_type="application/json",
        )
        paths = [
            f"/api/admin/business-imports/{self.batch.id}/location-candidates/",
            self.preview_url(),
            self.approval_url(),
            f"{self.preview_url()}cancel/",
            f"{self.preview_url()}finish/",
        ]
        for path in paths:
            response = outsider.post(path, {}, content_type="application/json")
            if path.endswith("location-candidates/"):
                response = outsider.get(path)
            self.assertEqual(response.status_code, 403, path)

    def test_validation_rejects_too_many_duplicates_and_foreign_listings(self):
        with patch("korook_admin.location_bulk.preview_address") as search:
            too_many = self.post_preview(list(range(1, 12)))
            self.assertEqual(too_many.status_code, 400)
            duplicate = self.post_preview([self.listing.id, self.listing.id])
            self.assertEqual(duplicate.status_code, 400)
            other = self.make_listing("Other", "csv-other")
            foreign = self.post_preview([other.id])
            self.assertEqual(foreign.status_code, 400)
            self.assertIn("belong", foreign.json()["detail"])
            dry = self.make_batch(("csv-harbor",), applied=False)
            unapplied = self.post_preview([self.listing.id], batch_id=dry.id)
            self.assertEqual(unapplied.status_code, 400)
            search.assert_not_called()

    def test_missing_address_and_existing_coordinates_do_not_call_the_provider(self):
        self.batch.created_rows = [
            {"source_id": "csv-harbor", "row_number": 2, "business_name": "Harbor"},
            {"source_id": "csv-saved", "row_number": 3, "business_name": "Saved"},
            {"source_id": "csv-blank", "row_number": 4, "business_name": "Blank"},
        ]
        self.batch.save(update_fields=["created_rows"])
        saved = self.make_listing(
            "Saved Draft",
            "csv-saved",
            latitude=32.8458418,
            longitude=-117.2743168,
        )
        blank = self.make_listing("Blank Draft", "csv-blank", address="")
        with patch("korook_admin.location_bulk.preview_address", return_value=accepted_preview()) as search:
            response = self.post_preview([saved.id, blank.id, self.listing.id])
        self.assertEqual(response.status_code, 200)
        by_id = {item["listing_id"]: item for item in response.json()["results"]}
        self.assertEqual(by_id[saved.id]["outcome"], "skipped")
        self.assertEqual(by_id[blank.id]["outcome"], "rejected")
        self.assertEqual(search.call_count, 1)
        saved.refresh_from_db()
        self.assertEqual(saved.latitude, 32.8458418)
        self.assertEqual(saved.longitude, -117.2743168)
        self.listing.refresh_from_db()
        self.assertIsNone(self.listing.latitude)

    def test_rate_limit_is_reported_once_and_not_retried(self):
        second = self.make_listing("Second Draft", "csv-second", address="200 Harbor Drive, 92101")
        self.batch.created_rows = [
            {"source_id": "csv-harbor", "row_number": 2, "business_name": "Harbor"},
            {"source_id": "csv-second", "row_number": 3, "business_name": "Second"},
        ]
        self.batch.created_count = 2
        self.batch.save(update_fields=["created_rows", "created_count"])

        def search(params, client_ip=""):
            if search.calls == 1:
                search.calls += 1
                raise GeocodeRateLimitError("Too many geocoding requests. Please try again shortly.")
            search.calls += 1
            return [house_result()]

        search.calls = 0
        with patch("geocode.nominatim.search_nominatim", side_effect=search):
            response = self.post_preview([self.listing.id, second.id])
        self.assertEqual(response.status_code, 200)
        self.assertEqual(search.calls, 2)
        outcomes = [item["outcome"] for item in response.json()["results"]]
        self.assertEqual(outcomes, ["validated", "provider_error"])
        self.assertIn("Too many", response.json()["results"][1]["detail"])
        self.listing.refresh_from_db()
        second.refresh_from_db()
        self.assertIsNone(self.listing.latitude)
        self.assertIsNone(second.latitude)
        self.assertEqual(self.listing.status, Listing.Status.DRAFT)

    def test_provider_failure_does_not_hide_an_earlier_result(self):
        second = self.make_listing("Second Draft", "csv-second")
        self.batch.created_rows = [
            *self.batch.created_rows,
            {"source_id": "csv-second", "row_number": 3, "business_name": "Second"},
        ]
        self.batch.save(update_fields=["created_rows"])

        def fake(address, city, state, client_ip=""):
            fake.calls += 1
            if fake.calls == 2:
                raise GeocodeUpstreamError("Geocoding service returned an invalid response.", status_code=502)
            return accepted_preview()

        fake.calls = 0
        with patch("korook_admin.location_bulk.preview_address", side_effect=fake):
            response = self.post_preview([self.listing.id, second.id])
        self.assertEqual(fake.calls, 2)
        outcomes = [item["outcome"] for item in response.json()["results"]]
        self.assertEqual(outcomes, ["validated", "provider_error"])

    def test_duplicate_operation_is_rejected(self):
        cache.set(active_key(self.batch.id), "operation-other", 180)
        with patch("korook_admin.location_bulk.preview_address") as search:
            response = self.post_preview([self.listing.id], operation_id="operation-1")
        self.assertEqual(response.status_code, 409)
        search.assert_not_called()
        cache.set(active_key(self.batch.id), "operation-1", 180)
        cache.set(inflight_key(self.batch.id), "operation-1", 180)
        with patch("korook_admin.location_bulk.preview_address") as search:
            response = self.post_preview([self.listing.id], operation_id="operation-1")
        self.assertEqual(response.status_code, 409)
        search.assert_not_called()

    def test_cancellation_stops_the_remaining_listings(self):
        second = self.make_listing("Second Draft", "csv-second")
        self.batch.created_rows = [
            *self.batch.created_rows,
            {"source_id": "csv-second", "row_number": 3, "business_name": "Second"},
        ]
        self.batch.save(update_fields=["created_rows"])

        def fake(address, city, state, client_ip=""):
            cache.set(cancel_key(self.batch.id), "operation-1", 180)
            return accepted_preview()

        with patch("korook_admin.location_bulk.preview_address", side_effect=fake) as search:
            response = self.post_preview([self.listing.id, second.id])
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertTrue(body["cancelled"])
        self.assertEqual(body["completed"], 1)
        self.assertEqual(body["results"][0]["outcome"], "validated")
        self.assertEqual(body["results"][1]["outcome"], "cancelled")
        self.assertEqual(search.call_count, 1)
        second.refresh_from_db()
        self.assertIsNone(second.latitude)

    def test_cancel_endpoint_requires_the_active_operation(self):
        missing = self.client.post(
            f"{self.preview_url()}cancel/",
            {"operation_id": "operation-1"},
            content_type="application/json",
        )
        self.assertEqual(missing.status_code, 409)
        cache.set(active_key(self.batch.id), "operation-1", 180)
        cancelled = self.client.post(
            f"{self.preview_url()}cancel/",
            {"operation_id": "operation-1"},
            content_type="application/json",
        )
        self.assertEqual(cancelled.status_code, 200)
        self.assertEqual(cache.get(cancel_key(self.batch.id)), "operation-1")

    def test_stale_preview_and_concurrent_edits_do_not_save(self):
        with patch("korook_admin.location_bulk.preview_address", return_value=accepted_preview()):
            stale = self.post_approval(
                [self.approval_for(self.listing, latitude=32.0, longitude=-117.0)]
            )
        self.assertEqual(stale.json()["results"][0]["outcome"], "stale")
        self.listing.refresh_from_db()
        self.assertIsNone(self.listing.latitude)
        self.assertEqual(self.listing.status, Listing.Status.DRAFT)
        self.finish("operation-approve")

        def change_address(address, city, state, client_ip=""):
            Listing.objects.filter(pk=self.listing.id).update(address="999 Other Street, 92101")
            return accepted_preview()

        with patch("korook_admin.location_bulk.preview_address", side_effect=change_address):
            changed = self.post_approval([self.approval_for(self.listing)], operation_id="operation-changed")
        self.assertEqual(changed.json()["results"][0]["outcome"], "stale")
        self.listing.refresh_from_db()
        self.assertEqual(self.listing.address, "999 Other Street, 92101")
        self.assertIsNone(self.listing.latitude)
        self.assertIsNone(self.listing.longitude)

    def test_approval_saves_coordinates_only_and_keeps_the_draft(self):
        saved = self.make_listing(
            "Saved Draft",
            "csv-saved",
            latitude=32.8458418,
            longitude=-117.2743168,
        )
        missing_zip = self.make_listing(
            "No Zip Draft",
            "csv-nozip",
            address="100 Harbor Drive",
        )
        self.batch.created_rows = [
            {"source_id": "csv-harbor", "row_number": 2, "business_name": "Harbor"},
            {"source_id": "csv-saved", "row_number": 3, "business_name": "Saved"},
            {"source_id": "csv-nozip", "row_number": 4, "business_name": "No Zip"},
        ]
        self.batch.save(update_fields=["created_rows"])
        approvals = [
            self.approval_for(self.listing),
            self.approval_for(
                saved,
                stored_address="100 Harbor Drive, San Diego, CA 92101, San Diego, CA",
            ),
            self.approval_for(
                missing_zip,
                stored_address="100 Harbor Drive, San Diego, CA",
            ),
        ]
        with patch("korook_admin.location_bulk.preview_address", return_value=accepted_preview()) as search:
            response = self.post_approval(approvals)
        self.assertEqual(response.status_code, 200)
        by_id = {item["listing_id"]: item for item in response.json()["results"]}
        self.assertEqual(by_id[self.listing.id]["outcome"], "approved")
        self.assertEqual(by_id[saved.id]["outcome"], "skipped")
        self.assertEqual(by_id[missing_zip.id]["outcome"], "acknowledgment_required")
        self.assertEqual(search.call_count, 2)
        self.finish("operation-approve")
        self.listing.refresh_from_db()
        saved.refresh_from_db()
        missing_zip.refresh_from_db()
        self.assertEqual(self.listing.latitude, 32.72)
        self.assertEqual(self.listing.longitude, -117.17)
        self.assertEqual(self.listing.status, Listing.Status.DRAFT)
        self.assertEqual(self.listing.address, "100 Harbor Drive, San Diego, CA 92101")
        self.assertEqual(self.listing.category, "Food")
        self.assertEqual(self.listing.import_source_category, "Restaurant")
        self.assertEqual(saved.latitude, 32.8458418)
        self.assertEqual(saved.longitude, -117.2743168)
        self.assertIsNone(missing_zip.latitude)

        with patch("korook_admin.location_bulk.preview_address", return_value=accepted_preview(warning="ZIP was not on the stored address, so it was not checked.")) as search:
            acknowledged = self.post_approval(
                [
                    self.approval_for(
                        missing_zip,
                        stored_address="100 Harbor Drive, San Diego, CA",
                        acknowledge_unchecked_zip=True,
                    )
                ],
                operation_id="operation-ack",
            )
        self.assertEqual(search.call_count, 1)
        self.assertEqual(acknowledged.json()["results"][0]["outcome"], "approved")
        missing_zip.refresh_from_db()
        self.assertEqual(missing_zip.latitude, 32.72)
        self.assertEqual(missing_zip.longitude, -117.17)
        self.assertEqual(missing_zip.status, Listing.Status.DRAFT)
        self.assertEqual(missing_zip.address, "100 Harbor Drive")

    def test_approval_adds_a_retrieved_zip_and_keeps_the_suite(self):
        suite = self.make_listing(
            "Suite Draft",
            "csv-suite",
            address="315 S Hwy 101 Suite 107",
            city="Solana Beach",
        )
        self.batch.created_rows = [
            {"source_id": "csv-harbor", "row_number": 2, "business_name": "Harbor"},
            {"source_id": "csv-suite", "row_number": 3, "business_name": "Suite"},
        ]
        self.batch.save(update_fields=["created_rows"])
        preview = accepted_preview(
            stored_address="315 S Hwy 101 Suite 107, Solana Beach, CA",
            matched_zip="92075",
            latitude=32.988438,
            longitude=-117.271559,
            warning="ZIP 92075 was retrieved from the verified address match.",
        )
        with patch("korook_admin.location_bulk.preview_address", return_value=preview):
            response = self.post_approval(
                [
                    self.approval_for(
                        suite,
                        latitude=32.988438,
                        longitude=-117.271559,
                        stored_address="315 S Hwy 101 Suite 107, Solana Beach, CA",
                    )
                ]
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["results"][0]["outcome"], "approved")
        suite.refresh_from_db()
        self.assertEqual(suite.address, "315 S Hwy 101 Suite 107, 92075")
        self.assertEqual(suite.status, Listing.Status.DRAFT)
        self.assertAlmostEqual(suite.latitude, 32.988438)
        self.assertAlmostEqual(suite.longitude, -117.271559)

    def test_rejected_match_is_not_saved(self):
        with patch(
            "korook_admin.location_bulk.preview_address",
            return_value=accepted_preview(acceptable=False, warning="The street does not match."),
        ):
            response = self.post_preview([self.listing.id])
        self.assertEqual(response.json()["results"][0]["outcome"], "rejected")
        self.assertIn("street", response.json()["results"][0]["detail"])
        self.listing.refresh_from_db()
        self.assertIsNone(self.listing.latitude)
        self.assertEqual(self.listing.status, Listing.Status.DRAFT)

    def test_provider_can_be_replaced_without_calling_nominatim(self):
        class ExampleProvider:
            name = "Example"

            def search(self, params, *, client_ip=""):
                ExampleProvider.params = params
                return [house_result()]

        with patch("geocode.location_preview.get_geocode_provider", return_value=ExampleProvider()):
            with patch("urllib.request.urlopen") as urlopen:
                preview = preview_address(
                    address="100 Harbor Drive, San Diego, CA 92101",
                    city="San Diego",
                    state="CA",
                )
        urlopen.assert_not_called()
        self.assertEqual(preview["provider"], "Example")
        self.assertEqual(preview["acceptable"], True)
        self.assertEqual(ExampleProvider.params["postalcode"], "92101")
        self.assertIsNone(self.listing.latitude)
