import csv
import os
import tempfile
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError
from django.test import TestCase

from geocode.location_match import extract_zip
from listings.business_import import (
    PLACEHOLDER_EMAIL,
    build_zip_recovery_plan,
    image_targets_for_csv,
)
from django.core.files.base import ContentFile

from listings.models import Listing, ListingImage
from listings.unclaimed import UNCLAIMED_LISTING_USERNAME

DEFAULT_FIELDS = [
    "business_name",
    "category",
    "address",
    "city",
    "state",
    "source_id",
    "phone",
    "website",
    "email",
    "instagram",
    "description",
    "latitude",
    "longitude",
]


class BusinessImportTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(
            username="listing_owner",
            email="listing-owner@example.com",
            password="SecurePass123!",
        )

    def write_csv(self, rows, fieldnames=None):
        columns = list(fieldnames or DEFAULT_FIELDS)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "businesses.csv"
        with path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=columns)
            writer.writeheader()
            for row in rows:
                writer.writerow({column: row.get(column, "") for column in columns})
        return str(path)

    def row(self, **overrides):
        data = {
            "business_name": "Negin Kitchen",
            "category": "Food",
            "address": "500 Westwood Blvd",
            "city": "Los Angeles",
            "state": "CA",
            "source_id": "",
            "phone": "",
            "website": "",
            "email": "",
            "instagram": "",
            "description": "",
            "latitude": "",
            "longitude": "",
        }
        data.update(overrides)
        return data

    def run_import(self, path, *, apply=False, environment="production"):
        output = StringIO()
        with patch.dict(os.environ, {"RAILWAY_ENVIRONMENT_NAME": environment}):
            args = [path, "--apply"] if apply else [path]
            call_command("import_businesses", *args, stdout=output)
        return output.getvalue()

    def placeholder_count(self):
        return User.objects.filter(username=UNCLAIMED_LISTING_USERNAME).count()

    def existing(self, **overrides):
        data = {
            "user": self.owner,
            "title": "Existing Business",
            "business_name": "Existing Business",
            "city": "San Diego",
            "state": "CA",
            "address": "9 Harbor Dr",
            "contact_info": "existing@example.com",
            "status": Listing.Status.PUBLISHED,
        }
        data.update(overrides)
        return Listing.objects.create(**data)

    def test_dry_run_performs_zero_writes(self):
        path = self.write_csv(
            [self.row(source_id="src-dry", email="dry@example.com")]
        )
        before_users = User.objects.count()
        before_listings = Listing.objects.count()
        with patch("listings.business_import.get_unclaimed_listing_user") as helper:
            output = self.run_import(path, apply=False, environment="production")
        helper.assert_not_called()
        self.assertIn("mode: dry-run", output)
        self.assertIn("read: 1", output)
        self.assertIn("valid: 1", output)
        self.assertIn("would_create: 1", output)
        self.assertIn("created: 0", output)
        self.assertEqual(User.objects.count(), before_users)
        self.assertEqual(Listing.objects.count(), before_listings)
        self.assertEqual(self.placeholder_count(), 0)
        self.assertNotIn("dry@example.com", output)

    def test_apply_creates_only_draft_unclaimed_rows(self):
        path = self.write_csv(
            [
                self.row(
                    business_name="Negin Kitchen",
                    source_id="src-negin",
                    phone="(310) 555-0148",
                    website="https://neginkitchen.example",
                    email="hello@neginkitchen.example",
                    instagram="neginkitchen",
                    description="Family kitchen",
                    latitude="34.0635",
                    longitude="-118.4455",
                )
            ]
        )
        output = self.run_import(path, apply=True)
        self.assertIn("mode: apply", output)
        self.assertIn("created: 1", output)
        self.assertIn("not_map_ready: 0", output)
        self.assertNotIn("hello@neginkitchen.example", output)
        self.assertEqual(Listing.objects.count(), 1)
        listing = Listing.objects.get()
        self.assertEqual(listing.status, Listing.Status.DRAFT)
        self.assertIsNone(listing.owner_id)
        self.assertEqual(listing.user.username, UNCLAIMED_LISTING_USERNAME)
        self.assertFalse(listing.user.is_active)
        self.assertFalse(listing.user.has_usable_password())
        self.assertEqual(listing.title, "Negin Kitchen")
        self.assertEqual(listing.business_name, "Negin Kitchen")
        self.assertEqual(listing.category, "Food")
        self.assertEqual(listing.contact_info, "hello@neginkitchen.example")
        self.assertEqual(listing.phone, "(310) 555-0148")
        self.assertEqual(listing.website, "https://neginkitchen.example")
        self.assertEqual(listing.instagram, "neginkitchen")
        self.assertEqual(listing.description, "Family kitchen")
        self.assertFalse(listing.about)
        self.assertEqual(listing.import_source_id, "src-negin")
        self.assertFalse(listing.is_featured)
        self.assertFalse(listing.is_sponsored)
        self.assertEqual(listing.premium_status, Listing.PremiumStatus.NONE)
        self.assertFalse(listing.verified_badge)
        self.assertEqual(listing.logo_url, "")
        self.assertEqual(listing.gallery_urls, "")
        self.assertEqual(listing.images.count(), 0)
        self.assertAlmostEqual(listing.latitude, 34.0635)
        self.assertAlmostEqual(listing.longitude, -118.4455)

    def test_valid_placeholder_is_reused_without_account_changes(self):
        placeholder = User.objects.create_user(
            username=UNCLAIMED_LISTING_USERNAME,
            email=PLACEHOLDER_EMAIL,
            password="PlaceholderPassword123!",
            first_name="Reserved",
            last_name="Placeholder",
        )
        placeholder.is_active = False
        placeholder.save(update_fields=["is_active"])
        before = self.account_snapshot(placeholder)
        path = self.write_csv(
            [
                self.row(
                    business_name="Reused Placeholder Cafe",
                    address="10 Reserved St",
                    source_id="src-reused-placeholder",
                )
            ]
        )
        with patch(
            "listings.business_import.get_unclaimed_listing_user",
            side_effect=AssertionError("placeholder write"),
        ):
            output = self.run_import(path, apply=True)
        self.assertIn("created: 1", output)
        listing = Listing.objects.get()
        self.assertEqual(listing.user_id, placeholder.id)
        self.assertEqual(listing.status, Listing.Status.DRAFT)
        self.assertIsNone(listing.owner_id)
        self.assertEqual(User.objects.filter(username=UNCLAIMED_LISTING_USERNAME).count(), 1)
        placeholder.refresh_from_db()
        self.assertEqual(self.account_snapshot(placeholder), before)
        self.assertTrue(placeholder.check_password("PlaceholderPassword123!"))

    def test_username_collision_aborts_before_any_write(self):
        real = User.objects.create_user(
            username=UNCLAIMED_LISTING_USERNAME,
            email="real-person@example.com",
            password="RealPassword123!",
            first_name="Real",
            last_name="Owner",
        )
        path = self.write_csv(
            [
                self.row(
                    business_name="Should Not Create",
                    address="1 Collision St",
                    source_id="src-username-collision",
                )
            ]
        )
        self.assert_apply_aborts_without_writes(path, real)

    def test_email_collision_aborts_before_any_write(self):
        real = User.objects.create_user(
            username="real_email_owner",
            email=PLACEHOLDER_EMAIL,
            password="RealPassword123!",
            first_name="Real",
            last_name="Email",
        )
        path = self.write_csv(
            [
                self.row(
                    business_name="Should Not Create Email",
                    address="2 Collision St",
                    source_id="src-email-collision",
                )
            ]
        )
        self.assert_apply_aborts_without_writes(path, real)
        self.assertEqual(self.placeholder_count(), 0)

    def account_snapshot(self, user):
        user.refresh_from_db()
        return {
            "id": user.id,
            "username": user.username,
            "email": user.email,
            "password": user.password,
            "is_active": user.is_active,
            "is_staff": user.is_staff,
            "is_superuser": user.is_superuser,
            "first_name": user.first_name,
            "last_name": user.last_name,
        }

    def assert_apply_aborts_without_writes(self, path, account):
        before_users = User.objects.count()
        before_account = self.account_snapshot(account)
        with patch.object(
            Listing.objects,
            "create",
            side_effect=AssertionError("listing write"),
        ):
            with patch(
                "listings.business_import.get_unclaimed_listing_user",
                side_effect=AssertionError("placeholder write"),
            ):
                with self.assertRaises(CommandError) as caught:
                    self.run_import(path, apply=True)
        message = str(caught.exception)
        self.assertIn("no changes", message)
        self.assertNotIn(account.email, message)
        self.assertNotIn("RealPassword123!", message)
        account.refresh_from_db()
        self.assertEqual(self.account_snapshot(account), before_account)
        self.assertTrue(account.check_password("RealPassword123!"))
        self.assertEqual(User.objects.count(), before_users)
        self.assertEqual(Listing.objects.count(), 0)

    def test_duplicate_import_source_id(self):
        existing = self.existing(
            import_source_id="src-kept",
            is_featured=True,
            title="Kept Name",
            business_name="Kept Name",
        )
        path = self.write_csv(
            [
                self.row(
                    business_name="Different Name",
                    address="100 Other St",
                    city="Irvine",
                    state="CA",
                    source_id="src-kept",
                    phone="(949) 555-0101",
                    website="https://different.example",
                )
            ]
        )
        output = self.run_import(path, apply=True)
        self.assertIn("duplicate: 1", output)
        self.assertIn("row 2: duplicate import_source_id (existing listing", output)
        self.assertIn("created: 0", output)
        existing.refresh_from_db()
        self.assertEqual(existing.title, "Kept Name")
        self.assertTrue(existing.is_featured)
        self.assertEqual(existing.status, Listing.Status.PUBLISHED)
        self.assertEqual(Listing.objects.count(), 1)

    def test_duplicate_phone(self):
        existing = self.existing(phone="(310) 555-0199")
        path = self.write_csv(
            [
                self.row(
                    business_name="Phone Match",
                    address="77 Other Ave",
                    city="Irvine",
                    phone="310.555.0199",
                    source_id="src-phone",
                )
            ]
        )
        output = self.run_import(path, apply=True)
        self.assertIn("row 2: duplicate phone (existing listing", output)
        self.assertNotIn("5550199", output)
        self.assertNotIn("555-0199", output)
        existing.refresh_from_db()
        self.assertEqual(existing.phone, "(310) 555-0199")
        self.assertEqual(existing.business_name, "Existing Business")
        self.assertEqual(Listing.objects.count(), 1)

    def test_shared_website_does_not_collapse_separate_csv_branches(self):
        path = self.write_csv(
            [
                self.row(
                    business_name="Marketplace Grille - La Jolla",
                    address="1030 Torrey Pines Rd Ste C",
                    city="La Jolla",
                    state="CA",
                    source_id="branch-la-jolla",
                    phone="(858) 555-2101",
                    website="https://www.marketplacegrille.example/la-jolla",
                    latitude="32.8428503",
                    longitude="-117.2724765",
                ),
                self.row(
                    business_name="Marketplace Grille - Mira Mesa",
                    address="6755 Mira Mesa Blvd Ste 101",
                    city="San Diego",
                    state="CA",
                    source_id="branch-mira-mesa",
                    phone="(858) 555-2102",
                    website="http://marketplacegrille.example/locations",
                    latitude="32.9060896",
                    longitude="-117.1721043",
                ),
            ]
        )
        output = self.run_import(path, apply=True)
        self.assertIn("read: 2", output)
        self.assertIn("valid: 2", output)
        self.assertIn("created: 2", output)
        self.assertIn("duplicate: 0", output)
        self.assertNotIn("duplicate website", output)
        self.assertEqual(Listing.objects.count(), 2)
        created = {
            listing.import_source_id: listing
            for listing in Listing.objects.all()
        }
        self.assertEqual(created["branch-la-jolla"].address, "1030 Torrey Pines Rd Ste C")
        self.assertEqual(created["branch-mira-mesa"].address, "6755 Mira Mesa Blvd Ste 101")
        self.assertEqual(created["branch-la-jolla"].status, Listing.Status.DRAFT)
        self.assertIsNone(created["branch-mira-mesa"].owner_id)

    def test_shared_website_with_existing_branch_is_not_a_duplicate(self):
        existing = self.existing(
            title="Namino - Poway",
            business_name="Namino - Poway",
            address="12636 Poway Rd Ste 8",
            city="Poway",
            state="CA",
            phone="(858) 555-2201",
            website="https://www.naamino.example/poway",
            latitude=32.9550659,
            longitude=-117.0578887,
            import_source_id="branch-poway",
        )
        path = self.write_csv(
            [
                self.row(
                    business_name="Namino - La Jolla",
                    address="3211 Holiday Ct Ste 100",
                    city="La Jolla",
                    state="CA",
                    source_id="branch-la-jolla",
                    phone="(858) 555-2202",
                    website="http://naamino.example/",
                    latitude="32.8698635",
                    longitude="-117.2327659",
                )
            ]
        )
        output = self.run_import(path, apply=True)
        self.assertIn("created: 1", output)
        self.assertIn("duplicate: 0", output)
        self.assertNotIn("duplicate website", output)
        self.assertEqual(Listing.objects.count(), 2)
        existing.refresh_from_db()
        self.assertEqual(existing.business_name, "Namino - Poway")
        self.assertEqual(existing.address, "12636 Poway Rd Ste 8")
        self.assertEqual(existing.website, "https://www.naamino.example/poway")
        created = Listing.objects.get(import_source_id="branch-la-jolla")
        self.assertEqual(created.business_name, "Namino - La Jolla")
        self.assertEqual(created.status, Listing.Status.DRAFT)
        self.assertIsNone(created.owner_id)

    def test_same_website_and_same_name_address_is_still_duplicate(self):
        existing = self.existing(
            title="Joe's Cafe",
            business_name="Joe's Cafe",
            address="123 Main St.",
            city="Los Angeles",
            state="CA",
            website="https://www.joes.example/menu?x=1#top",
        )
        path = self.write_csv(
            [
                self.row(
                    business_name="joes cafe",
                    address="123 main st",
                    city="los angeles",
                    state="ca",
                    website="http://joes.example/other",
                    source_id="src-address-web",
                    phone="(310) 555-2301",
                    latitude="34.1000",
                    longitude="-118.2000",
                )
            ]
        )
        output = self.run_import(path, apply=True)
        self.assertIn(
            "row 2: duplicate name, address, city, and state (existing listing",
            output,
        )
        self.assertNotIn("duplicate website", output)
        self.assertNotIn("joes.example", output)
        existing.refresh_from_db()
        self.assertEqual(existing.business_name, "Joe's Cafe")
        self.assertEqual(existing.address, "123 Main St.")
        self.assertEqual(Listing.objects.count(), 1)

    def test_phone_match_skips_same_location_when_website_also_matches(self):
        existing = self.existing(
            title="Bandar Restaurant",
            business_name="Bandar Restaurant",
            address="845 4th Ave, San Diego, CA 92101",
            city="San Diego",
            state="CA",
            phone="(619) 555-0142",
            website="https://bandar.example/menu",
            latitude=32.714093,
            longitude=-117.1609763,
        )
        path = self.write_csv(
            [
                self.row(
                    business_name="Bandar Restaurant",
                    address="845 4th Ave",
                    city="San Diego",
                    state="CA",
                    phone="619.555.0142",
                    website="https://www.bandar.example/",
                    latitude="32.714093",
                    longitude="-117.1609763",
                    source_id="korook-sd-food-004",
                )
            ]
        )
        output = self.run_import(path, apply=True)
        self.assertIn("row 2: duplicate phone (existing listing", output)
        self.assertNotIn("duplicate website", output)
        self.assertNotIn("5550142", output)
        self.assertNotIn("555-0142", output)
        existing.refresh_from_db()
        self.assertEqual(existing.phone, "(619) 555-0142")
        self.assertEqual(existing.address, "845 4th Ave, San Diego, CA 92101")
        self.assertEqual(Listing.objects.count(), 1)

    def test_duplicate_name_address_city_state(self):
        existing = self.existing(
            title="Joe's Cafe",
            business_name="Joe's Cafe",
            address="123 Main St.",
            city="Los Angeles",
            state="CA",
        )
        path = self.write_csv(
            [
                self.row(
                    business_name="joes cafe",
                    address="123 main st",
                    city="los angeles",
                    state="ca",
                    source_id="src-address",
                )
            ]
        )
        output = self.run_import(path, apply=True)
        self.assertIn(
            "row 2: duplicate name, address, city, and state (existing listing",
            output,
        )
        existing.refresh_from_db()
        self.assertEqual(existing.business_name, "Joe's Cafe")
        self.assertEqual(existing.status, Listing.Status.PUBLISHED)
        self.assertEqual(Listing.objects.count(), 1)

    def test_duplicate_name_city_coordinates(self):
        existing = self.existing(
            title="Atlas Dental",
            business_name="Atlas Dental",
            address="10 Oak Ave",
            city="Irvine",
            state="CA",
            latitude=34.05221,
            longitude=-118.24371,
        )
        path = self.write_csv(
            [
                self.row(
                    business_name="Atlas Dental",
                    address="99 Pine Rd",
                    city="Irvine",
                    state="CA",
                    latitude="34.05224",
                    longitude="-118.24374",
                    source_id="src-coord",
                )
            ]
        )
        output = self.run_import(path, apply=True)
        self.assertIn(
            "row 2: duplicate name, city, and coordinates (existing listing",
            output,
        )
        existing.refresh_from_db()
        self.assertEqual(existing.address, "10 Oak Ave")
        self.assertEqual(Listing.objects.count(), 1)

    def test_duplicate_rows_within_one_csv(self):
        path = self.write_csv(
            [
                self.row(
                    business_name="First Cafe",
                    address="1 First St",
                    source_id="batch-1",
                    phone="(310) 555-0101",
                ),
                self.row(
                    business_name="Second Cafe",
                    address="2 Second St",
                    source_id="batch-1",
                    phone="(310) 555-0102",
                ),
                self.row(
                    business_name="Third Cafe",
                    address="3 Third St",
                    source_id="batch-2",
                    phone="(310) 555-0103",
                ),
            ]
        )
        output = self.run_import(path, apply=True)
        self.assertIn("read: 3", output)
        self.assertIn("valid: 2", output)
        self.assertIn("created: 2", output)
        self.assertIn("duplicate: 1", output)
        self.assertIn("row 3: duplicate import_source_id (earlier row 2)", output)
        names = set(Listing.objects.values_list("business_name", flat=True))
        self.assertEqual(names, {"First Cafe", "Third Cafe"})

    def test_repeated_import_is_idempotent(self):
        path = self.write_csv(
            [self.row(business_name="Once Cafe", source_id="src-once")]
        )
        first = self.run_import(path, apply=True)
        self.assertIn("created: 1", first)
        listing = Listing.objects.get()
        second = self.run_import(path, apply=True)
        self.assertIn("created: 0", second)
        self.assertIn("would_create: 0", second)
        self.assertIn("duplicate: 1", second)
        self.assertIn("row 2: duplicate import_source_id (existing listing", second)
        self.assertEqual(Listing.objects.count(), 1)
        listing.refresh_from_db()
        self.assertEqual(listing.business_name, "Once Cafe")
        self.assertEqual(listing.status, Listing.Status.DRAFT)
        self.assertEqual(listing.import_source_id, "src-once")

    def test_invalid_category_and_missing_required_fields(self):
        path = self.write_csv(
            [
                self.row(
                    business_name="Bad Category Cafe",
                    category="Restaurants",
                    address="1 Bad St",
                    source_id="src-bad-category",
                ),
                self.row(
                    business_name="Missing City Cafe",
                    city="",
                    address="2 Bad St",
                    source_id="src-missing-city",
                ),
                self.row(
                    business_name="Valid Cafe",
                    address="3 Good St",
                    source_id="src-valid",
                ),
            ]
        )
        output = self.run_import(path, apply=True)
        self.assertIn("read: 3", output)
        self.assertIn("valid: 1", output)
        self.assertIn("invalid: 2", output)
        self.assertIn("skipped: 2", output)
        self.assertIn("created: 1", output)
        self.assertIn(
            "row 2: category must exactly match a Korook business category",
            output,
        )
        self.assertIn("row 3: missing required field: city", output)
        self.assertEqual(
            list(Listing.objects.values_list("business_name", flat=True)),
            ["Valid Cafe"],
        )

    def test_one_sided_and_zero_coordinates_are_rejected(self):
        path = self.write_csv(
            [
                self.row(
                    business_name="Latitude Only",
                    address="1 Coord St",
                    latitude="34.05",
                    longitude="",
                    source_id="src-lat",
                ),
                self.row(
                    business_name="Longitude Only",
                    address="2 Coord St",
                    latitude="",
                    longitude="-118.25",
                    source_id="src-lng",
                ),
                self.row(
                    business_name="Null Island",
                    address="3 Coord St",
                    latitude="0.0",
                    longitude="0.0",
                    source_id="src-zero",
                ),
                self.row(
                    business_name="Has Coordinates",
                    address="4 Coord St",
                    latitude="34.0500",
                    longitude="-118.2500",
                    source_id="src-good-coord",
                ),
            ]
        )
        output = self.run_import(path, apply=True)
        self.assertIn("invalid: 3", output)
        self.assertIn("created: 1", output)
        self.assertIn(
            "row 2: latitude and longitude must both be present or both be empty",
            output,
        )
        self.assertIn(
            "row 3: latitude and longitude must both be present or both be empty",
            output,
        )
        self.assertIn("row 4: coordinates 0,0 are invalid", output)
        self.assertEqual(
            list(Listing.objects.values_list("business_name", flat=True)),
            ["Has Coordinates"],
        )

    def test_missing_coordinates_are_allowed_but_not_map_ready(self):
        path = self.write_csv(
            [self.row(business_name="No Map Cafe", source_id="src-no-map")],
            fieldnames=[
                "business_name",
                "category",
                "address",
                "city",
                "state",
                "source_id",
            ],
        )
        output = self.run_import(path, apply=True)
        self.assertIn("valid: 1", output)
        self.assertIn("created: 1", output)
        self.assertIn("invalid: 0", output)
        self.assertIn("not_map_ready: 1", output)
        self.assertIn("not_map_ready_rows: 2", output)
        listing = Listing.objects.get()
        self.assertIsNone(listing.latitude)
        self.assertIsNone(listing.longitude)
        self.assertEqual(listing.status, Listing.Status.DRAFT)
        self.assertEqual(listing.business_name, "No Map Cafe")

    def test_claimed_and_published_listings_remain_unchanged(self):
        claimed = self.existing(
            user=self.owner,
            owner=self.owner,
            title="Claimed Published",
            business_name="Claimed Published",
            phone="(213) 555-0177",
            status=Listing.Status.PUBLISHED,
            is_featured=True,
            is_sponsored=True,
            premium_status=Listing.PremiumStatus.ACTIVE,
            verified_badge=True,
        )
        published_unclaimed = self.existing(
            user=self.owner,
            owner=None,
            title="Published Unclaimed",
            business_name="Published Unclaimed",
            address="50 Public Ave",
            website="https://www.published.example/path",
            status=Listing.Status.PUBLISHED,
        )
        before = {
            claimed.pk: self.snapshot(claimed),
            published_unclaimed.pk: self.snapshot(published_unclaimed),
        }
        path = self.write_csv(
            [
                self.row(
                    business_name="Should Not Replace Claimed",
                    address="8 New St",
                    city="Fresno",
                    phone="213.555.0177",
                    source_id="src-claimed",
                ),
                self.row(
                    business_name="Should Not Replace Published",
                    address="9 New St",
                    city="Fresno",
                    website="http://published.example/other",
                    source_id="src-published",
                ),
            ]
        )
        output = self.run_import(path, apply=True)
        self.assertIn("created: 1", output)
        self.assertIn("duplicate: 1", output)
        self.assertIn("row 2: duplicate phone (existing listing", output)
        self.assertNotIn("duplicate website", output)
        self.assertEqual(Listing.objects.count(), 3)
        created = Listing.objects.get(import_source_id="src-published")
        self.assertEqual(created.business_name, "Should Not Replace Published")
        self.assertEqual(created.status, Listing.Status.DRAFT)
        self.assertIsNone(created.owner_id)
        claimed.refresh_from_db()
        published_unclaimed.refresh_from_db()
        self.assertEqual(self.snapshot(claimed), before[claimed.pk])
        self.assertEqual(self.snapshot(published_unclaimed), before[published_unclaimed.pk])
        self.assertEqual(claimed.status, Listing.Status.PUBLISHED)
        self.assertEqual(claimed.owner_id, self.owner.id)
        self.assertTrue(claimed.is_featured)
        self.assertTrue(claimed.is_sponsored)
        self.assertEqual(claimed.premium_status, Listing.PremiumStatus.ACTIVE)
        self.assertEqual(published_unclaimed.status, Listing.Status.PUBLISHED)
        self.assertIsNone(published_unclaimed.owner_id)

    def test_forbidden_columns_reject_the_file(self):
        path = self.write_csv(
            [self.row(business_name="Should Not Import", source_id="src-forbidden")],
            fieldnames=[
                "business_name",
                "category",
                "address",
                "city",
                "state",
                "photo",
                "Reviews",
            ],
        )
        with self.assertRaises(CommandError) as caught:
            self.run_import(path, apply=True, environment="production")
        message = str(caught.exception)
        self.assertIn("forbidden", message)
        self.assertIn("photo", message)
        self.assertIn("reviews", message)
        self.assertEqual(Listing.objects.count(), 0)
        self.assertEqual(self.placeholder_count(), 0)

    def test_logo_and_cover_image_columns_are_tracking_notes(self):
        existing = self.existing(import_source_id="src-tracked-existing")
        kept = ListingImage.objects.create(
            listing=existing,
            role=ListingImage.Role.LOGO,
            image=ContentFile(
                b"\x89PNG\r\n\x1a\nexisting-logo",
                name="existing-logo.png",
            ),
        )
        original_name = kept.image.name
        path = self.write_csv(
            [
                self.row(
                    business_name="Tracked Kitchen",
                    address="8 Track St",
                    source_id="src-tracked-new",
                    **{"Logo": "Yes", "Cover Image": "Need"},
                ),
                self.row(
                    business_name="Existing Business",
                    address="9 Harbor Dr",
                    city="San Diego",
                    source_id="src-tracked-existing",
                    **{"Logo": "Needed", "Cover Image": ""},
                ),
            ],
            fieldnames=DEFAULT_FIELDS + ["Logo", "Cover Image"],
        )
        dry_run = self.run_import(path, apply=False)
        self.assertIn("mode: dry-run", dry_run)
        self.assertIn("valid: 1", dry_run)
        self.assertIn("created: 0", dry_run)
        self.assertEqual(Listing.objects.count(), 1)
        self.assertEqual(ListingImage.objects.count(), 1)

        applied = self.run_import(path, apply=True)
        self.assertIn("created: 1", applied)
        created = Listing.objects.get(import_source_id="src-tracked-new")
        self.assertEqual(created.status, Listing.Status.DRAFT)
        self.assertEqual(created.logo_url, "")
        self.assertEqual(created.gallery_urls, "")
        self.assertEqual(created.images.count(), 0)
        kept.refresh_from_db()
        self.assertEqual(kept.listing_id, existing.id)
        self.assertEqual(kept.role, ListingImage.Role.LOGO)
        self.assertEqual(kept.image.name, original_name)
        self.assertEqual(ListingImage.objects.count(), 1)

        rejected = self.write_csv(
            [self.row(business_name="Unsafe Image", source_id="src-image-url")],
            fieldnames=DEFAULT_FIELDS + ["image"],
        )
        with self.assertRaises(CommandError) as caught:
            self.run_import(rejected, apply=True)
        self.assertIn("forbidden", str(caught.exception))
        self.assertIn("image", str(caught.exception))
        self.assertEqual(Listing.objects.filter(import_source_id="src-image-url").count(), 0)

    def test_google_sheet_headers_normalize_without_importing_images(self):
        fields = [
            "Business Name",
            "Category",
            "Address",
            "City",
            "State",
            "Source ID",
            "Phone",
            "Website",
            "Email",
            "Logo",
            "Cover Image",
        ]
        path = self.write_csv(
            [
                {
                    "Business Name": "Sheet Kitchen",
                    "Category": "Food",
                    "Address": "8 Sheet St",
                    "City": "San Diego",
                    "State": "CA",
                    "Source ID": "src-sheet",
                    "Phone": "(619) 555-0188",
                    "Website": "https://sheet.example",
                    "Email": "sheet@example.com",
                    "Logo": "Yes",
                    "Cover Image": "Need",
                }
            ],
            fieldnames=fields,
        )
        dry_run = self.run_import(path, apply=False)
        self.assertIn("mode: dry-run", dry_run)
        self.assertIn("valid: 1", dry_run)
        self.assertIn("created: 0", dry_run)
        self.assertEqual(Listing.objects.count(), 0)
        self.assertEqual(ListingImage.objects.count(), 0)

        applied = self.run_import(path, apply=True)
        self.assertIn("created: 1", applied)
        created = Listing.objects.get(import_source_id="src-sheet")
        self.assertEqual(created.business_name, "Sheet Kitchen")
        self.assertEqual(created.status, Listing.Status.DRAFT)
        self.assertEqual(created.phone, "(619) 555-0188")
        self.assertEqual(created.website, "https://sheet.example")
        self.assertEqual(created.contact_info, "sheet@example.com")
        self.assertEqual(created.logo_url, "")
        self.assertEqual(created.images.count(), 0)

    def test_header_aliases_do_not_hide_duplicates_or_unknown_columns(self):
        underscore = self.write_csv(
            [
                {
                    "Business_Name": "Underscore Kitchen",
                    "Category": "Food",
                    "Address": "8 Underscore St",
                    "City": "San Diego",
                    "State": "CA",
                    "source_id": "src-underscore",
                }
            ],
            fieldnames=[
                "Business_Name",
                "Category",
                "Address",
                "City",
                "State",
                "source_id",
            ],
        )
        output = self.run_import(underscore, apply=True)
        self.assertIn("created: 1", output)
        created = Listing.objects.get(import_source_id="src-underscore")
        self.assertEqual(created.business_name, "Underscore Kitchen")
        self.assertEqual(created.phone, "")

        ambiguous = self.write_csv(
            [self.row(business_name="Twice", source_id="src-twice")],
            fieldnames=[
                "Business Name",
                "business_name",
                "category",
                "address",
                "city",
                "state",
            ],
        )
        with self.assertRaises(CommandError) as caught:
            self.run_import(ambiguous, apply=True)
        self.assertIn("ambiguous duplicate", str(caught.exception))
        self.assertEqual(Listing.objects.filter(import_source_id="src-twice").count(), 0)

        unrelated = self.write_csv(
            [
                {
                    "Business": "Not The Name",
                    "Category": "Food",
                    "Address": "1 Main",
                    "City": "San Diego",
                    "State": "CA",
                    "Phone Number": "6195550199",
                }
            ],
            fieldnames=[
                "Business",
                "Category",
                "Address",
                "City",
                "State",
                "Phone Number",
            ],
        )
        with self.assertRaises(CommandError) as caught:
            self.run_import(unrelated, apply=True)
        self.assertIn("business_name", str(caught.exception))
        self.assertEqual(Listing.objects.count(), 1)

    def test_category_aliases_map_only_new_drafts_and_keep_the_source_label(self):
        existing = self.existing(
            import_source_id="src-alias-existing",
            category="Food",
            phone="(619) 555-0142",
        )
        before = self.snapshot(existing)
        path = self.write_csv(
            [
                self.row(
                    business_name="Alias Kitchen",
                    category="Restaurant",
                    address="8 Alias St",
                    source_id="src-alias-new",
                    phone="(619) 555-0191",
                ),
                self.row(
                    business_name="Existing Business",
                    category="Restaurant",
                    address="9 Harbor Dr",
                    city="San Diego",
                    source_id="src-alias-existing",
                    phone="(619) 555-0142",
                ),
                self.row(
                    business_name="Needs Review Spa",
                    category="Medical Spa",
                    address="3 Review St",
                    source_id="src-alias-spa",
                    phone="(619) 555-0192",
                ),
            ]
        )
        dry_run = self.run_import(path, apply=False)
        self.assertIn("valid: 1", dry_run)
        self.assertIn("duplicate: 1", dry_run)
        self.assertIn("invalid: 1", dry_run)
        self.assertIn("created: 0", dry_run)
        self.assertIn("not_map_ready: 1", dry_run)
        self.assertEqual(Listing.objects.count(), 1)

        applied = self.run_import(path, apply=True)
        self.assertIn("created: 1", applied)
        created = Listing.objects.get(import_source_id="src-alias-new")
        self.assertEqual(created.status, Listing.Status.DRAFT)
        self.assertEqual(created.category, "Food")
        self.assertEqual(created.import_source_category, "Restaurant")
        self.assertIsNone(created.latitude)
        self.assertIsNone(created.longitude)
        self.assertEqual(created.images.count(), 0)
        self.assertFalse(Listing.objects.filter(import_source_id="src-alias-spa").exists())
        self.assertFalse(Listing.objects.filter(category="Other", import_source_id="src-alias-spa").exists())
        existing.refresh_from_db()
        self.assertEqual(existing.category, "Food")
        self.assertEqual(existing.import_source_category, "")
        self.assertEqual(existing.status, Listing.Status.PUBLISHED)
        self.assertEqual(self.snapshot(existing), before)

        repeated = self.run_import(path, apply=True)
        self.assertIn("created: 0", repeated)
        self.assertIn("duplicate: 2", repeated)
        created.refresh_from_db()
        self.assertEqual(created.category, "Food")
        self.assertEqual(created.import_source_category, "Restaurant")
        self.assertEqual(Listing.objects.count(), 2)

    def test_blank_source_id_is_assigned_only_on_new_drafts(self):
        existing = self.existing(import_source_id="src-kept", phone="(619) 555-0177")
        path = self.write_csv(
            [
                self.row(
                    business_name="New Draft",
                    address="1 New St",
                    city="San Diego",
                    state="CA",
                    source_id="",
                    phone="(619) 555-0188",
                ),
                self.row(
                    business_name="Existing Business",
                    address="9 Harbor Dr",
                    city="San Diego",
                    state="CA",
                    source_id="",
                    phone="(619) 555-0177",
                ),
            ]
        )
        output = self.run_import(path, apply=True)
        self.assertIn("created: 1", output)
        created = Listing.objects.get(business_name="New Draft")
        self.assertTrue(created.import_source_id.startswith("csv-"))
        existing.refresh_from_db()
        self.assertEqual(existing.import_source_id, "src-kept")
        self.assertEqual(existing.status, Listing.Status.PUBLISHED)
        repeated = self.run_import(path, apply=True)
        self.assertIn("created: 0", repeated)
        created.refresh_from_db()
        self.assertTrue(created.import_source_id.startswith("csv-"))
        self.assertEqual(Listing.objects.filter(business_name="New Draft").count(), 1)

    def test_apply_allows_normalized_production_environment_name(self):
        for index, name in enumerate(("production", "Production", "PRODUCTION"), start=1):
            with self.subTest(environment=name):
                path = self.write_csv(
                    [
                        self.row(
                            business_name=f"Gate Business {index}",
                            address=f"{index}00 Gate Road",
                            source_id=f"src-gate-{index}",
                        )
                    ]
                )
                before = Listing.objects.count()
                output = self.run_import(path, apply=True, environment=name)
                self.assertIn("mode: apply", output)
                self.assertIn("created: 1", output)
                self.assertEqual(Listing.objects.count(), before + 1)
                listing = Listing.objects.get(import_source_id=f"src-gate-{index}")
                self.assertEqual(listing.status, Listing.Status.DRAFT)
                self.assertIsNone(listing.owner_id)
                self.assertEqual(listing.user.username, UNCLAIMED_LISTING_USERNAME)
        self.assertEqual(self.placeholder_count(), 1)

    def test_apply_refused_outside_production(self):
        path = self.write_csv(
            [self.row(business_name="Not Written", source_id="src-outside")]
        )
        cases = (
            ("staging", {"RAILWAY_ENVIRONMENT_NAME": "Staging"}, False),
            ("blank", {"RAILWAY_ENVIRONMENT_NAME": ""}, False),
            ("unset", {}, True),
            ("obsolete", {"RAILWAY_ENVIRONMENT": "production"}, True),
        )
        for label, environment, clear_name in cases:
            with self.subTest(environment=label):
                with patch(
                    "listings.business_import.get_unclaimed_listing_user"
                ) as helper:
                    with patch.dict(os.environ, environment, clear=False):
                        if clear_name:
                            os.environ.pop("RAILWAY_ENVIRONMENT_NAME", None)
                        with self.assertRaises(CommandError) as caught:
                            call_command("import_businesses", path, "--apply")
                helper.assert_not_called()
                self.assertIn("RAILWAY_ENVIRONMENT_NAME", str(caught.exception))
                self.assertIn("No rows were written", str(caught.exception))
                self.assertEqual(Listing.objects.count(), 0)
                self.assertEqual(self.placeholder_count(), 0)

    def test_database_failure_rolls_back_the_full_transaction(self):
        path = self.write_csv(
            [
                self.row(
                    business_name="First Rollback",
                    address="1 Rollback St",
                    source_id="src-rollback-1",
                ),
                self.row(
                    business_name="Second Rollback",
                    address="2 Rollback St",
                    source_id="src-rollback-2",
                ),
            ]
        )
        real_create = Listing.objects.create
        calls = {"count": 0}

        def fail_on_second_create(**kwargs):
            calls["count"] += 1
            if calls["count"] >= 2:
                raise IntegrityError("forced failure")
            return real_create(**kwargs)

        with patch.dict(os.environ, {"RAILWAY_ENVIRONMENT_NAME": "production"}):
            with patch.object(Listing.objects, "create", side_effect=fail_on_second_create):
                with self.assertRaises(CommandError) as caught:
                    call_command("import_businesses", path, "--apply")
        self.assertIn("rolled back", str(caught.exception))
        self.assertEqual(calls["count"], 2)
        self.assertEqual(Listing.objects.count(), 0)
        self.assertEqual(self.placeholder_count(), 0)
        self.assertFalse(
            Listing.objects.filter(business_name="First Rollback").exists()
        )

    def test_zip_code_column_is_appended_as_text(self):
        path = self.write_csv(
            [
                self.row(
                    business_name="Leading Zero Market",
                    address="100 Market St",
                    city="Boston",
                    state="MA",
                    **{"ZIP Code": "02134"},
                )
            ],
            fieldnames=DEFAULT_FIELDS + ["ZIP Code"],
        )
        output = self.run_import(path, apply=True)
        self.assertIn("created: 1", output)
        created = Listing.objects.get(business_name="Leading Zero Market")
        self.assertEqual(created.address, "100 Market St, 02134")
        self.assertIsNone(created.latitude)
        self.assertEqual(created.status, Listing.Status.DRAFT)
        self.assertTrue(created.import_source_id.startswith("csv-"))
        self.assertEqual(extract_zip(created.address), "02134")

        repeated = self.run_import(path, apply=True)
        self.assertIn("duplicate: 1", repeated)
        self.assertEqual(Listing.objects.filter(business_name="Leading Zero Market").count(), 1)
        created.refresh_from_db()
        self.assertEqual(created.address, "100 Market St, 02134")

    def test_existing_address_without_zip_remains_a_duplicate(self):
        listing = self.existing(
            business_name="Taba Rug Gallery",
            title="Taba Rug Gallery",
            address="7848 Girard Ave",
            city="La Jolla",
            state="CA",
            status=Listing.Status.DRAFT,
            latitude=32.8458,
            longitude=-117.2743,
            import_source_id="csv-existing-gallery",
        )
        path = self.write_csv(
            [
                self.row(
                    business_name="Taba Rug Gallery",
                    address="7848 Girard Ave",
                    city="La Jolla",
                    state="CA",
                    **{"ZIP Code": "92037"},
                )
            ],
            fieldnames=DEFAULT_FIELDS + ["ZIP Code"],
        )
        output = self.run_import(path, apply=True)
        self.assertIn("duplicate: 1", output)
        self.assertEqual(Listing.objects.filter(business_name="Taba Rug Gallery").count(), 1)
        listing.refresh_from_db()
        self.assertEqual(listing.address, "7848 Girard Ave")
        self.assertEqual(listing.latitude, 32.8458)
        self.assertEqual(listing.longitude, -117.2743)
        self.assertEqual(listing.status, Listing.Status.DRAFT)
        self.assertEqual(listing.import_source_id, "csv-existing-gallery")
        targets = image_targets_for_csv(Path(path).read_text(encoding="utf-8"))
        self.assertIn(listing.id, targets.listings)

    def test_conflicting_or_existing_zip_is_not_appended(self):
        conflict = self.write_csv(
            [
                self.row(
                    business_name="Conflict Shop",
                    address="10 Main St, 92101",
                    **{"ZIP Code": "92037"},
                )
            ],
            fieldnames=DEFAULT_FIELDS + ["ZIP Code"],
        )
        rejected = self.run_import(conflict, apply=True)
        self.assertIn("ZIP code conflicts", rejected)
        self.assertFalse(Listing.objects.filter(business_name="Conflict Shop").exists())

        ambiguous = self.write_csv(
            [
                self.row(
                    business_name="Ambiguous Shop",
                    address="10 Main St, 92037, 92101",
                    **{"ZIP Code": "92037"},
                )
            ],
            fieldnames=DEFAULT_FIELDS + ["ZIP Code"],
        )
        self.assertIn("conflicting ZIP codes", self.run_import(ambiguous, apply=True))
        self.assertFalse(Listing.objects.filter(business_name="Ambiguous Shop").exists())

        present = self.write_csv(
            [
                self.row(
                    business_name="Same Zip Shop",
                    address="10 Main St, 92037",
                    **{"ZIP Code": "92037"},
                )
            ],
            fieldnames=DEFAULT_FIELDS + ["ZIP Code"],
        )
        self.assertIn("created: 1", self.run_import(present, apply=True))
        saved = Listing.objects.get(business_name="Same Zip Shop")
        self.assertEqual(saved.address, "10 Main St, 92037")

        house = self.write_csv(
            [
                self.row(
                    business_name="Five Digit House",
                    address="10000 Main St",
                    **{"ZIP Code": "92037"},
                )
            ],
            fieldnames=DEFAULT_FIELDS + ["ZIP Code"],
        )
        self.assertIn("created: 1", self.run_import(house, apply=True))
        house_listing = Listing.objects.get(business_name="Five Digit House")
        self.assertEqual(house_listing.address, "10000 Main St, 92037")
        self.assertEqual(extract_zip(house_listing.address), "92037")

        blank = self.write_csv(
            [self.row(business_name="No Zip Shop", address="12 Plain St", **{"ZIP Code": ""})],
            fieldnames=DEFAULT_FIELDS + ["ZIP Code"],
        )
        self.assertIn("created: 1", self.run_import(blank, apply=True))
        self.assertEqual(
            Listing.objects.get(business_name="No Zip Shop").address,
            "12 Plain St",
        )

    def test_zip_recovery_plan_does_not_write(self):
        listing = self.existing(
            business_name="Recovered Gallery",
            title="Recovered Gallery",
            address="7848 Girard Ave",
            city="La Jolla",
            state="CA",
            status=Listing.Status.DRAFT,
            latitude=32.8,
            longitude=-117.2,
            import_source_id="csv-recover",
        )
        skipped = self.existing(
            business_name="Blank Zip Gallery",
            title="Blank Zip Gallery",
            address="1 Blank St",
            city="La Jolla",
            state="CA",
            status=Listing.Status.PUBLISHED,
            import_source_id="csv-blank",
        )
        csv_text = (
            "Business Name,Category,Address,City,State,ZIP Code\n"
            "Recovered Gallery,Retail,7848 Girard Ave,La Jolla,CA,92037\n"
            "Blank Zip Gallery,Retail,1 Blank St,La Jolla,CA,\n"
        )
        before = (listing.address, listing.latitude, listing.status, listing.import_source_id)
        plan = build_zip_recovery_plan(csv_text, ["csv-recover", "csv-blank", "csv-missing"])
        listing.refresh_from_db()
        skipped.refresh_from_db()
        self.assertEqual(
            (listing.address, listing.latitude, listing.status, listing.import_source_id),
            before,
        )
        self.assertEqual(skipped.status, Listing.Status.PUBLISHED)
        self.assertEqual(plan[0].action, "append")
        self.assertEqual(plan[0].listing_id, listing.id)
        self.assertEqual(plan[0].original_address, "7848 Girard Ave")
        self.assertEqual(plan[0].proposed_address, "7848 Girard Ave, 92037")
        self.assertEqual(plan[1].action, "skip")
        self.assertEqual(plan[1].reason, "ZIP code is blank")
        self.assertEqual(plan[2].reason, "listing was not found")

    def snapshot(self, listing):
        return {
            "title": listing.title,
            "business_name": listing.business_name,
            "status": listing.status,
            "owner_id": listing.owner_id,
            "user_id": listing.user_id,
            "phone": listing.phone,
            "website": listing.website,
            "address": listing.address,
            "city": listing.city,
            "state": listing.state,
            "is_featured": listing.is_featured,
            "is_sponsored": listing.is_sponsored,
            "premium_status": listing.premium_status,
            "verified_badge": listing.verified_badge,
            "import_source_id": listing.import_source_id,
            "updated_at": listing.updated_at,
        }
