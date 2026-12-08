from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings

from geocode.location_match import choose_location_candidate, extract_zip
from listings.models import Listing


def house_result(**changes):
    result = {
        "display_name": "100 Harbor Drive, San Diego, CA 92101, USA",
        "lat": "32.72",
        "lon": "-117.17",
        "class": "building",
        "addresstype": "house",
        "address": {
            "house_number": "100",
            "road": "Harbor Drive",
            "city": "San Diego",
            "state": "California",
            "ISO3166-2-lvl4": "US-CA",
            "postcode": "92101",
        },
    }
    result.update(changes)
    return result


def la_jolla_result(**changes):
    result = {
        "display_name": (
            "7848 Girard Avenue, Village of La Jolla, La Jolla, San Diego, "
            "San Diego County, California, 92037, United States"
        ),
        "lat": "32.8458418",
        "lon": "-117.2743168",
        "class": "building",
        "addresstype": "house",
        "address": {
            "house_number": "7848",
            "road": "Girard Avenue",
            "neighbourhood": "Village of La Jolla",
            "suburb": "La Jolla",
            "city": "San Diego",
            "county": "San Diego County",
            "state": "California",
            "ISO3166-2-lvl4": "US-CA",
            "postcode": "92037",
            "country": "United States",
        },
    }
    result.update(changes)
    return result


@override_settings(GEOCODE_UPSTREAM_MIN_INTERVAL_SECONDS=0)
class LocationPreviewTests(TestCase):
    def setUp(self):
        self.client = Client(enforce_csrf_checks=False)
        self.staff = User.objects.create_user(
            username="location-staff",
            email="location-staff@korook.com",
            password="StaffPass!234",
            is_staff=True,
        )
        self.client.post(
            "/api/admin/auth/login/",
            {"username": "location-staff", "password": "StaffPass!234"},
            content_type="application/json",
        )
        self.listing = Listing.objects.create(
            user=self.staff,
            title="Harbor Draft",
            business_name="Harbor Draft",
            address="100 Harbor Drive, San Diego, CA 92101",
            city="San Diego",
            state="CA",
            contact_info="harbor@example.com",
            category="Food",
            import_source_category="Restaurant",
            status=Listing.Status.DRAFT,
        )

    def test_precise_match_is_preview_only_until_explicit_approval(self):
        with patch(
            "geocode.location_preview.search_nominatim",
            return_value=[house_result()],
        ) as search:
            preview = self.client.post(f"/api/admin/businesses/{self.listing.id}/location-preview/")
            self.listing.refresh_from_db()
            self.assertEqual(preview.status_code, 200)
            self.assertTrue(preview.json()["acceptable"])
            self.assertEqual(preview.json()["matched_address"], house_result()["display_name"])
            self.assertEqual(preview.json()["latitude"], 32.72)
            self.assertIsNone(self.listing.latitude)
            self.assertEqual(self.listing.address, "100 Harbor Drive, San Diego, CA 92101")
            self.assertEqual(self.listing.import_source_category, "Restaurant")
            self.assertEqual(search.call_count, 1)

            saved = self.client.post(
                f"/api/admin/businesses/{self.listing.id}/location-approval/",
                {"latitude": 32.72, "longitude": -117.17},
                content_type="application/json",
            )
        self.assertEqual(saved.status_code, 200)
        self.listing.refresh_from_db()
        self.assertAlmostEqual(self.listing.latitude, 32.72)
        self.assertAlmostEqual(self.listing.longitude, -117.17)
        self.assertEqual(self.listing.address, "100 Harbor Drive, San Diego, CA 92101")
        self.assertEqual(self.listing.category, "Food")
        self.assertEqual(self.listing.import_source_category, "Restaurant")

    def test_second_result_can_match_when_the_first_does_not(self):
        wrong = house_result(display_name="500 Other Road")
        wrong["address"] = {**wrong["address"], "house_number": "500", "road": "Other Road"}
        candidate = choose_location_candidate(
            self.listing.address,
            self.listing.city,
            self.listing.state,
            [wrong, house_result()],
        )
        self.assertTrue(candidate.acceptable)
        self.assertEqual(candidate.latitude, 32.72)

    def test_street_mismatch_is_not_accepted_or_saved(self):
        wrong = house_result()
        wrong["address"] = {**wrong["address"], "house_number": "500"}
        with patch("geocode.location_preview.search_nominatim", return_value=[wrong]):
            preview = self.client.post(f"/api/admin/businesses/{self.listing.id}/location-preview/")
            self.assertEqual(preview.status_code, 200)
            self.assertFalse(preview.json()["acceptable"])
            self.assertIn("street number", preview.json()["warning"])
            approval = self.client.post(
                f"/api/admin/businesses/{self.listing.id}/location-approval/",
                {"latitude": 32.72, "longitude": -117.17},
                content_type="application/json",
            )
        self.assertEqual(approval.status_code, 400)
        self.listing.refresh_from_db()
        self.assertIsNone(self.listing.latitude)

    def test_missing_address_does_not_geocode(self):
        self.listing.address = ""
        self.listing.save(update_fields=["address"])
        with patch("geocode.location_preview.search_nominatim") as search:
            response = self.client.post(f"/api/admin/businesses/{self.listing.id}/location-preview/")
        self.assertEqual(response.status_code, 400)
        search.assert_not_called()

    def test_san_diego_placeholder_is_rejected(self):
        placeholder = house_result(lat="32.7157", lon="-117.1611")
        candidate = choose_location_candidate(
            self.listing.address,
            self.listing.city,
            self.listing.state,
            [placeholder],
        )
        self.assertFalse(candidate.acceptable)
        self.assertIn("downtown", candidate.warning)

    def test_trailing_zip_is_checked_and_preview_does_not_save(self):
        self.assertEqual(extract_zip("10000 Main St, 92037"), "92037")
        self.assertEqual(extract_zip("92037"), "")
        listing = Listing.objects.create(
            user=self.staff,
            title="Zip Draft",
            business_name="Zip Draft",
            address="10000 Main St, 92037",
            city="La Jolla",
            state="CA",
            contact_info="zip@example.com",
            category="Retail",
            status=Listing.Status.DRAFT,
        )
        result = la_jolla_result()
        result["address"] = {**result["address"], "house_number": "10000", "postcode": "92101"}
        with patch("geocode.location_preview.search_nominatim", return_value=[result]) as search:
            preview = self.client.post(f"/api/admin/businesses/{listing.id}/location-preview/")
        listing.refresh_from_db()
        self.assertEqual(search.call_args.args[0]["postalcode"], "92037")
        self.assertEqual(search.call_args.args[0]["street"], "10000 Main St")
        self.assertFalse(preview.json()["acceptable"])
        self.assertIn("ZIP", preview.json()["warning"])
        self.assertIsNone(listing.latitude)
        self.assertEqual(listing.address, "10000 Main St, 92037")

    def test_la_jolla_suburb_matches_without_saving(self):
        listing = Listing.objects.create(
            user=self.staff,
            title="Taba Rug Gallery",
            business_name="Taba Rug Gallery",
            address="7848 Girard Ave",
            city="La Jolla",
            state="CA",
            contact_info="taba@example.com",
            category="Retail",
            status=Listing.Status.DRAFT,
        )
        with patch(
            "geocode.location_preview.search_nominatim",
            return_value=[la_jolla_result()],
        ):
            preview = self.client.post(f"/api/admin/businesses/{listing.id}/location-preview/")
        listing.refresh_from_db()
        self.assertEqual(preview.status_code, 200)
        self.assertTrue(preview.json()["acceptable"])
        self.assertIsNone(listing.latitude)
        self.assertIsNone(listing.longitude)
        self.assertEqual(listing.address, "7848 Girard Ave")
        self.assertEqual(listing.city, "La Jolla")

    def test_locality_component_must_match_exactly(self):
        result = la_jolla_result()
        accepted = choose_location_candidate("7848 Girard Ave", "San Diego", "CA", [result])
        self.assertTrue(accepted.acceptable)
        rejected = choose_location_candidate("7848 Girard Ave", "Pacific Beach", "CA", [result])
        self.assertFalse(rejected.acceptable)
        self.assertIn("city", rejected.warning)
        for stored_city in ("San Diego County", "California", "92037", "United States", "Jolla"):
            candidate = choose_location_candidate("7848 Girard Ave", stored_city, "CA", [result])
            self.assertFalse(candidate.acceptable, stored_city)
            self.assertIn("city", candidate.warning)

    def test_wrong_street_state_zip_and_zero_coordinates_are_rejected(self):
        base = "7848 Girard Ave, La Jolla, CA 92037"
        wrong_number = la_jolla_result()
        wrong_number["address"] = {**wrong_number["address"], "house_number": "7800"}
        number = choose_location_candidate(base, "La Jolla", "CA", [wrong_number])
        self.assertFalse(number.acceptable)
        self.assertIn("street number", number.warning)

        wrong_street = la_jolla_result()
        wrong_street["address"] = {**wrong_street["address"], "road": "Prospect Street"}
        street = choose_location_candidate(base, "La Jolla", "CA", [wrong_street])
        self.assertFalse(street.acceptable)
        self.assertIn("street name", street.warning)

        wrong_state = la_jolla_result()
        wrong_state["address"] = {
            **wrong_state["address"],
            "state": "Nevada",
            "ISO3166-2-lvl4": "US-NV",
        }
        state = choose_location_candidate(base, "La Jolla", "CA", [wrong_state])
        self.assertFalse(state.acceptable)
        self.assertIn("state", state.warning)

        wrong_zip = la_jolla_result()
        wrong_zip["address"] = {**wrong_zip["address"], "postcode": "92101"}
        zip_code = choose_location_candidate(base, "La Jolla", "CA", [wrong_zip])
        self.assertFalse(zip_code.acceptable)
        self.assertIn("ZIP", zip_code.warning)

        zero = la_jolla_result(lat="0", lon="0")
        origin = choose_location_candidate(base, "La Jolla", "CA", [zero])
        self.assertFalse(origin.acceptable)
        self.assertIn("0,0", origin.warning)

    def test_city_center_is_rejected(self):
        center = {
            "display_name": "San Diego, California, USA",
            "lat": "32.80",
            "lon": "-117.05",
            "class": "boundary",
            "addresstype": "city",
            "address": {"city": "San Diego", "state": "California", "ISO3166-2-lvl4": "US-CA"},
        }
        candidate = choose_location_candidate(
            self.listing.address,
            self.listing.city,
            self.listing.state,
            [center],
        )
        self.assertFalse(candidate.acceptable)
        self.assertIn("city", candidate.warning.casefold())

    def test_existing_coordinates_stay_until_replacement_is_explicit(self):
        self.listing.latitude = 32.8
        self.listing.longitude = -117.2
        self.listing.save(update_fields=["latitude", "longitude"])
        with patch("geocode.location_preview.search_nominatim", return_value=[house_result()]) as search:
            blocked = self.client.post(
                f"/api/admin/businesses/{self.listing.id}/location-approval/",
                {"latitude": 32.72, "longitude": -117.17},
                content_type="application/json",
            )
            self.assertEqual(blocked.status_code, 400)
            search.assert_not_called()
            replaced = self.client.post(
                f"/api/admin/businesses/{self.listing.id}/location-approval/",
                {"latitude": 32.72, "longitude": -117.17, "replace_existing": True},
                content_type="application/json",
            )
        self.assertEqual(replaced.status_code, 200)
        self.listing.refresh_from_db()
        self.assertAlmostEqual(self.listing.latitude, 32.72)
        self.assertAlmostEqual(self.listing.longitude, -117.17)
        self.assertEqual(self.listing.address, "100 Harbor Drive, San Diego, CA 92101")

    def test_published_businesses_are_not_previewed(self):
        self.listing.status = Listing.Status.PUBLISHED
        self.listing.save(update_fields=["status"])
        with patch("geocode.location_preview.search_nominatim") as search:
            response = self.client.post(f"/api/admin/businesses/{self.listing.id}/location-preview/")
        self.assertEqual(response.status_code, 400)
        search.assert_not_called()

    def test_non_staff_cannot_preview(self):
        outsider = Client(enforce_csrf_checks=False)
        response = outsider.post(f"/api/admin/businesses/{self.listing.id}/location-preview/")
        self.assertEqual(response.status_code, 403)


class NominatimSharedLimitTests(TestCase):
    @override_settings(
        GEOCODE_UPSTREAM_MIN_INTERVAL_SECONDS=0.01,
        NOMINATIM_BASE_URL="http://127.0.0.1:9",
    )
    @patch("geocode.nominatim.urllib.request.urlopen")
    def test_database_without_a_shared_lock_does_not_call_nominatim(self, mock_urlopen):
        from django.db import connection

        from geocode.nominatim import GeocodeUpstreamError, search_nominatim

        if connection.features.has_select_for_update:
            mock_response = mock_urlopen.return_value.__enter__.return_value
            mock_response.getcode.return_value = 200
            mock_response.read.return_value = b"[]"
            self.assertEqual(search_nominatim({"q": "100 Harbor Drive, San Diego"}), [])
            mock_urlopen.assert_called_once()
            self.assertIn("127.0.0.1", mock_urlopen.call_args.args[0].full_url)
            return

        with self.assertRaises(GeocodeUpstreamError):
            search_nominatim({"q": "100 Harbor Drive, San Diego"})
        mock_urlopen.assert_not_called()
