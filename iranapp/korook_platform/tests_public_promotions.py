from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from listings.models import Listing

from .models import Event, Promotion


class PublicPromotionListViewTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.owner = User.objects.create_user(
            username="promo_owner",
            email="promo_owner@example.com",
            password="SecurePass123!",
        )
        self.listing = Listing.objects.create(
            user=self.owner,
            owner=self.owner,
            title="Explore Cafe",
            city="San Diego",
            state="CA",
            contact_info="cafe@example.com",
        )
        self.event = Event.objects.create(
            owner=self.owner,
            title="Nowruz Night",
            starts_at=timezone.now(),
            status=Event.Status.PUBLISHED,
        )
        self.explore = Promotion.objects.create(
            advertiser_name="Partner",
            placement=Promotion.Placement.EXPLORE_HERO,
            title="Explore Banner",
            subtitle="Visible on Explore",
            cta_text="View business",
            listing=self.listing,
            is_active=True,
            status=Promotion.Status.ACTIVE,
            display_priority=1,
            sponsored_label="Sponsored",
        )
        Promotion.objects.create(
            advertiser_name="Korook",
            placement=Promotion.Placement.HOME_HERO,
            title="Home Slide",
            subtitle="Visible on Home",
            channel="editorial_culture",
            cta_text="Learn more",
            event=self.event,
            is_active=True,
            status=Promotion.Status.ACTIVE,
            display_priority=0,
        )
        Promotion.objects.create(
            advertiser_name="Partner",
            placement=Promotion.Placement.EXPLORE_HERO,
            title="Draft Explore",
            is_active=True,
            status=Promotion.Status.DRAFT,
        )
        Promotion.objects.create(
            advertiser_name="Partner",
            placement=Promotion.Placement.EXPLORE_HERO,
            title="Inactive Explore",
            is_active=False,
            status=Promotion.Status.PAUSED,
        )

    def test_explore_placement_returns_only_active_explore_banners(self):
        response = self.client.get("/api/promotions/?placement=explore_hero")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        titles = [row["title"] for row in response.data]
        self.assertEqual(titles, ["Explore Banner"])
        self.assertEqual(response.data[0]["placement"], "explore_hero")
        self.assertTrue(response.data[0]["is_active"])

    def test_draft_and_inactive_promotions_are_excluded(self):
        response = self.client.get("/api/promotions/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        titles = {row["title"] for row in response.data}
        self.assertEqual(titles, {"Explore Banner", "Home Slide"})
        self.assertNotIn("Draft Explore", titles)
        self.assertNotIn("Inactive Explore", titles)

    def test_hero_slides_default_to_home_hero(self):
        response = self.client.get("/api/hero-slides/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]["title"], "Home Slide")
        self.assertEqual(response.data[0]["placement"], "home_hero")
        self.assertEqual(response.data[0]["channel"], "editorial_culture")

    def test_public_promotions_include_listing_and_event_ids(self):
        explore = self.client.get("/api/promotions/?placement=explore_hero")
        home = self.client.get("/api/hero-slides/")
        self.assertEqual(explore.status_code, status.HTTP_200_OK)
        self.assertEqual(home.status_code, status.HTTP_200_OK)
        self.assertEqual(explore.data[0]["listing_id"], self.listing.id)
        self.assertIsNone(explore.data[0]["event_id"])
        self.assertEqual(home.data[0]["event_id"], self.event.id)
        self.assertIsNone(home.data[0]["listing_id"])
