from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from datetime import timedelta

from django.utils import timezone

from geocode.models import GeocodeResultCache
from geocode.nominatim import GeocodeRateLimitError, GeocodeUpstreamError


SAMPLE_RESULT = [
    {
        "place_id": 123456,
        "display_name": "4440 Twain Avenue, San Diego, CA 92115, USA",
        "lat": "32.7691",
        "lon": "-117.0734",
        "class": "building",
        "addresstype": "house",
        "address": {
            "house_number": "4440",
            "road": "Twain Avenue",
            "city": "San Diego",
            "state": "California",
            "postcode": "92115",
            "ISO3166-2-lvl4": "US-CA",
        },
    }
]


@override_settings(
    GEOCODE_RATE_LIMIT_PER_MINUTE=100,
    GEOCODE_UPSTREAM_MIN_INTERVAL_SECONDS=0,
)
class GeocodeSuggestViewTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        cache.clear()

    def test_missing_query_returns_400(self):
        response = self.client.get("/api/geocode/suggest/")
        self.assertEqual(response.status_code, 400)

    def test_short_query_returns_empty_list(self):
        response = self.client.get("/api/geocode/suggest/", {"q": "a"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), [])

    @patch("geocode.views.search_nominatim", return_value=SAMPLE_RESULT)
    def test_suggest_returns_upstream_results(self, mock_search):
        response = self.client.get(
            "/api/geocode/suggest/",
            {
                "q": "4440 Twain Ave, San Diego, CA",
                "format": "json",
                "addressdetails": "1",
                "limit": "1",
                "countrycodes": "us",
            },
        )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(len(body), 1)
        self.assertEqual(body[0]["address"]["house_number"], "4440")
        mock_search.assert_called_once()

    @patch("geocode.views.search_nominatim", return_value=SAMPLE_RESULT)
    def test_autocomplete_does_not_call_nominatim(self, mock_search):
        keyed = self.client.get(
            "/api/geocode/suggest/",
            {
                "q": "4440 Tw",
                "limit": "12",
                "viewbox": "-117.3,32.9,-117.0,32.6",
                "bounded": "1",
            },
        )
        places = self.client.get(
            "/api/geocode/suggest/",
            {"q": "La Jolla", "limit": "8"},
        )
        self.assertEqual(keyed.status_code, 200)
        self.assertEqual(keyed.json(), [])
        self.assertEqual(places.status_code, 200)
        self.assertEqual(places.json(), [])
        mock_search.assert_not_called()

    @patch("geocode.views.search_nominatim", return_value=SAMPLE_RESULT)
    def test_mobile_full_address_search(self, mock_search):
        response = self.client.get(
            "/api/geocode/suggest/",
            {
                "q": "4440 Twain Ave, San Diego, CA",
                "format": "json",
                "addressdetails": "1",
                "limit": "5",
                "countrycodes": "us",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()[0]["place_id"], 123456)
        mock_search.assert_called_once()
        forwarded = mock_search.call_args.args[0]
        self.assertEqual(forwarded["limit"], "5")
        self.assertNotIn("viewbox", forwarded)
        self.assertNotIn("bounded", forwarded)

    @patch("geocode.views.search_nominatim", return_value=SAMPLE_RESULT)
    def test_mobile_city_state_search(self, mock_search):
        response = self.client.get(
            "/api/geocode/suggest/",
            {
                "city": "San Diego",
                "state": "CA",
                "format": "json",
                "addressdetails": "1",
                "limit": "1",
                "countrycodes": "us",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json()), 1)
        mock_search.assert_called_once()
        forwarded = mock_search.call_args.args[0]
        self.assertEqual(forwarded["city"], "San Diego")
        self.assertEqual(forwarded["state"], "CA")
        self.assertEqual(forwarded["limit"], "1")
        self.assertNotIn("q", forwarded)
        self.assertNotIn("viewbox", forwarded)

    @patch("geocode.views.search_nominatim", return_value=SAMPLE_RESULT)
    def test_mobile_neighborhood_search(self, mock_search):
        response = self.client.get(
            "/api/geocode/suggest/",
            {
                "city": "La Jolla",
                "state": "CA",
                "format": "json",
                "addressdetails": "1",
                "limit": "1",
                "countrycodes": "us",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json()), 1)
        mock_search.assert_called_once()
        forwarded = mock_search.call_args.args[0]
        self.assertEqual(forwarded["city"], "La Jolla")
        self.assertEqual(forwarded["state"], "CA")
        self.assertEqual(forwarded["limit"], "1")

    @patch("geocode.views.search_nominatim", return_value=SAMPLE_RESULT)
    def test_place_autocomplete_and_biased_city_do_not_call_nominatim(self, mock_search):
        biased = self.client.get(
            "/api/geocode/suggest/",
            {
                "city": "San Diego",
                "state": "CA",
                "limit": "1",
                "viewbox": "-117.3,32.9,-117.0,32.6",
                "bounded": "1",
            },
        )
        many = self.client.get(
            "/api/geocode/suggest/",
            {"city": "San Diego", "state": "CA", "limit": "8"},
        )
        city_only = self.client.get(
            "/api/geocode/suggest/",
            {"city": "La Jolla", "limit": "1"},
        )
        self.assertEqual(biased.status_code, 200)
        self.assertEqual(biased.json(), [])
        self.assertEqual(many.status_code, 200)
        self.assertEqual(many.json(), [])
        self.assertEqual(city_only.status_code, 400)
        mock_search.assert_not_called()

    @patch("geocode.views.search_nominatim", return_value=SAMPLE_RESULT)
    def test_structured_street_query_supported(self, mock_search):
        response = self.client.get(
            "/api/geocode/suggest/",
            {
                "street": "4440 Twain Ave",
                "city": "San Diego",
                "state": "CA",
                "countrycodes": "us",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json()), 1)
        mock_search.assert_called_once()

    @patch(
        "geocode.views.search_nominatim",
        side_effect=GeocodeRateLimitError(
            "Too many geocoding requests. Please try again shortly."
        ),
    )
    def test_rate_limit_returns_429(self, _mock_search):
        response = self.client.get(
            "/api/geocode/suggest/",
            {"q": "4440 Twain Ave", "limit": "1"},
        )
        self.assertEqual(response.status_code, 429)

    @patch(
        "geocode.views.search_nominatim",
        side_effect=GeocodeUpstreamError(
            "Geocoding service is temporarily busy. Please try again shortly.",
            status_code=429,
        ),
    )
    def test_upstream_429_returns_429(self, _mock_search):
        response = self.client.get(
            "/api/geocode/suggest/",
            {"q": "4440 Twain Ave", "limit": "1"},
        )
        self.assertEqual(response.status_code, 429)

    @patch(
        "geocode.views.search_nominatim",
        side_effect=GeocodeUpstreamError(
            "Geocoding service is temporarily unavailable.",
            status_code=502,
        ),
    )
    def test_upstream_error_returns_502(self, _mock_search):
        response = self.client.get(
            "/api/geocode/suggest/",
            {"q": "4440 Twain Ave", "limit": "1"},
        )
        self.assertEqual(response.status_code, 502)


class NominatimClientTests(TestCase):
    def setUp(self):
        cache.clear()

    @override_settings(GEOCODE_UPSTREAM_MIN_INTERVAL_SECONDS=0)
    @patch("geocode.nominatim.urllib.request.urlopen")
    def test_search_uses_cache_for_duplicate_queries(self, mock_urlopen):
        from geocode.nominatim import search_nominatim

        mock_response = mock_urlopen.return_value.__enter__.return_value
        mock_response.getcode.return_value = 200
        mock_response.read.return_value = b'[{"place_id": 1}]'

        first = search_nominatim({"q": "4440 Twain Ave"})
        second = search_nominatim({"q": "4440 Twain Ave"})

        self.assertEqual(first, [{"place_id": 1}])
        self.assertEqual(second, [{"place_id": 1}])
        self.assertEqual(mock_urlopen.call_count, 1)

    @override_settings(
        GEOCODE_UPSTREAM_MIN_INTERVAL_SECONDS=0.01,
        NOMINATIM_BASE_URL="http://127.0.0.1:9",
    )
    @patch("geocode.nominatim.urllib.request.urlopen")
    def test_shared_limit_blocks_the_request_without_a_database_lock(self, mock_urlopen):
        from django.db import connection

        from geocode.nominatim import GeocodeUpstreamError, search_nominatim

        if connection.features.has_select_for_update:
            mock_response = mock_urlopen.return_value.__enter__.return_value
            mock_response.getcode.return_value = 200
            mock_response.read.return_value = b"[]"
            self.assertEqual(search_nominatim({"q": "100 Harbor Drive"}), [])
            mock_urlopen.assert_called_once()
            self.assertIn("127.0.0.1", mock_urlopen.call_args.args[0].full_url)
            return

        with self.assertRaises(GeocodeUpstreamError):
            search_nominatim({"q": "100 Harbor Drive"})
        mock_urlopen.assert_not_called()

    @override_settings(GEOCODE_UPSTREAM_MIN_INTERVAL_SECONDS=0, GEOCODE_CACHE_SECONDS=3600)
    @patch("geocode.nominatim.urllib.request.urlopen")
    def test_durable_cache_survives_memory_reset_and_approval(self, mock_urlopen):
        from geocode.location_preview import preview_address

        mock_response = mock_urlopen.return_value.__enter__.return_value
        mock_response.getcode.return_value = 200
        mock_response.read.return_value = b'[{"place_id": 1, "lat": "32.72", "lon": "-117.17"}]'

        preview_address(address="100 Harbor Drive, 92101", city="San Diego", state="CA")
        cache.clear()
        preview_address(address="100 Harbor Drive, 92101", city="San Diego", state="CA")

        self.assertEqual(mock_urlopen.call_count, 1)
        self.assertEqual(GeocodeResultCache.objects.count(), 1)

    @override_settings(GEOCODE_UPSTREAM_MIN_INTERVAL_SECONDS=0, GEOCODE_CACHE_SECONDS=3600)
    @patch("geocode.nominatim.urllib.request.urlopen")
    def test_expired_result_cache_is_requested_again(self, mock_urlopen):
        from geocode.nominatim import search_nominatim

        mock_response = mock_urlopen.return_value.__enter__.return_value
        mock_response.getcode.return_value = 200
        mock_response.read.return_value = b'[{"place_id": 1}]'

        search_nominatim({"q": "100 Harbor Drive, San Diego"})
        GeocodeResultCache.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
        search_nominatim({"q": "100 Harbor Drive, San Diego"})

        self.assertEqual(mock_urlopen.call_count, 2)
        self.assertEqual(GeocodeResultCache.objects.count(), 1)

    @override_settings(
        GEOCODE_UPSTREAM_MIN_INTERVAL_SECONDS=0,
        GEOCODE_CACHE_SECONDS=3600,
        GEOCODE_RATE_LIMIT_PER_MINUTE=2,
    )
    @patch("geocode.nominatim.urllib.request.urlopen")
    def test_stale_negative_cache_does_not_block_corrected_street(self, mock_urlopen):
        from geocode.location_preview import preview_address
        from geocode.nominatim import _cache_key, _write_result_cache, normalize_query_params, search_nominatim

        stale_params = normalize_query_params(
            {
                "street": "315 S Hwy 101 Suite 107",
                "city": "Solana Beach",
                "state": "CA",
                "countrycodes": "us",
                "limit": "5",
                "addressdetails": "1",
                "format": "json",
            }
        )
        _write_result_cache(_cache_key(stale_params), [])
        mock_response = mock_urlopen.return_value.__enter__.return_value
        mock_response.getcode.return_value = 200
        mock_response.read.return_value = (
            b'[{"display_name":"315, South Coast Highway, Solana Beach, California, 92075, United States",'
            b'"lat":"32.9884380","lon":"-117.2715590","class":"place","addresstype":"place",'
            b'"address":{"house_number":"315","road":"South Coast Highway","city":"Solana Beach",'
            b'"state":"California","ISO3166-2-lvl4":"US-CA","postcode":"92075"}}]'
        )

        first = preview_address(
            address="315 S Hwy 101 Suite 107",
            city="Solana Beach",
            state="CA",
            client_ip="203.0.113.10",
        )
        second = preview_address(
            address="315 S Hwy 101 Suite 107",
            city="Solana Beach",
            state="CA",
            client_ip="203.0.113.10",
        )

        self.assertTrue(first["acceptable"])
        self.assertEqual(first["matched_zip"], "92075")
        self.assertEqual(second["latitude"], first["latitude"])
        self.assertEqual(mock_urlopen.call_count, 1)
        requested = mock_urlopen.call_args.args[0].full_url
        self.assertIn("street=315+S+Hwy+101", requested)
        self.assertNotIn("Suite", requested)
        self.assertEqual(search_nominatim(stale_params, client_ip="203.0.113.11"), [])
        self.assertEqual(mock_urlopen.call_count, 1)
        with self.assertRaises(GeocodeRateLimitError):
            search_nominatim({"q": "another address"}, client_ip="203.0.113.10")
        self.assertEqual(mock_urlopen.call_count, 1)

    @override_settings(GEOCODE_UPSTREAM_MIN_INTERVAL_SECONDS=0)
    @patch("geocode.nominatim.urllib.request.urlopen")
    def test_city_state_lookup_is_one_upstream_request(self, mock_urlopen):
        from geocode.nominatim import search_nominatim

        mock_response = mock_urlopen.return_value.__enter__.return_value
        mock_response.getcode.return_value = 200
        mock_response.read.return_value = b'[{"place_id": 9}]'

        results = search_nominatim(
            {
                "city": "La Jolla",
                "state": "CA",
                "format": "json",
                "addressdetails": "1",
                "limit": "1",
                "countrycodes": "us",
            }
        )

        self.assertEqual(results, [{"place_id": 9}])
        self.assertEqual(mock_urlopen.call_count, 1)
        url = mock_urlopen.call_args.args[0].full_url
        self.assertIn("city=La+Jolla", url)
        self.assertIn("state=CA", url)
        self.assertIn("limit=1", url)
        self.assertNotIn("viewbox", url)
        self.assertNotIn("q=", url)

    @override_settings(GEOCODE_UPSTREAM_MIN_INTERVAL_SECONDS=0)
    @patch("geocode.nominatim.urllib.request.urlopen")
    def test_city_suggestion_limit_does_not_call_nominatim(self, mock_urlopen):
        from geocode.nominatim import search_nominatim

        self.assertEqual(
            search_nominatim({"city": "San Diego", "state": "CA", "limit": "8"}),
            [],
        )
        mock_urlopen.assert_not_called()

    def test_normalize_filters_unknown_params(self):
        from geocode.nominatim import normalize_query_params

        params = normalize_query_params(
            {
                "q": "4440 Twain Ave",
                "secret": "ignored",
                "limit": "6",
            }
        )
        self.assertEqual(params["q"], "4440 Twain Ave")
        self.assertEqual(params["limit"], "6")
        self.assertNotIn("secret", params)
