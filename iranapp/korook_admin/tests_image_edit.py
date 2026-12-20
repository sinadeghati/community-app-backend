import io

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase
from PIL import Image, ImageDraw

from korook_admin.image_edit import prepare_edited_file
from listings.models import Listing, ListingImage

User = get_user_model()


def image_file(size, color, name, kind="JPEG", text=None):
    image = Image.new("RGBA" if kind == "PNG" else "RGB", size, color)
    if text:
        draw = ImageDraw.Draw(image)
        draw.text((12, size[1] // 2), text, fill=(10, 31, 68, 255))
    buffer = io.BytesIO()
    image.save(buffer, format=kind)
    content_type = "image/png" if kind == "PNG" else "image/jpeg"
    return SimpleUploadedFile(name, buffer.getvalue(), content_type=content_type)


class ImageEditTests(TestCase):
    def setUp(self):
        self.client = Client(enforce_csrf_checks=False)
        self.staff = User.objects.create_user(
            username="image-editor",
            email="image-editor@korook.com",
            password="StaffPass!234",
            is_staff=True,
        )
        self.client.post(
            "/api/admin/auth/login/",
            {"username": "image-editor", "password": "StaffPass!234"},
            content_type="application/json",
        )
        self.listing = Listing.objects.create(
            user=self.staff,
            title="Healinque",
            city="San Diego",
            state="CA",
            category="Wellness",
            contact_info="hello@healinque.test",
        )
        self.other = Listing.objects.create(
            user=self.staff,
            title="Other business",
            city="Irvine",
            state="CA",
            contact_info="other@example.test",
        )

    def _upload(self, uploaded, role="cover"):
        return self.client.post(
            f"/api/admin/businesses/{self.listing.id}/images/",
            {"image": uploaded, "role": role},
        )

    def test_wide_banner_keeps_original_and_saves_a_fitted_display(self):
        banner = image_file((2400, 500), (244, 239, 230), "healinque.jpg", text="HEALINQUE")
        upload = self._upload(banner)
        self.assertEqual(upload.status_code, 201)
        image = ListingImage.objects.get(pk=upload.json()["id"])
        original_name = image.image.name
        original_bytes = image.image.read()
        image.image.close()

        framed = image_file((1170, 780), (10, 31, 68), "framed.jpg")
        edited = self.client.post(
            f"/api/admin/businesses/{self.listing.id}/images/{image.id}/edit/",
            {"image": framed},
        )
        self.assertEqual(edited.status_code, 200)
        image.refresh_from_db()
        self.assertTrue(image.original_image)
        self.assertEqual(image.original_image.read(), original_bytes)
        image.original_image.close()
        self.assertNotEqual(image.image.name, original_name)
        with Image.open(image.image) as saved:
            self.assertEqual(saved.size, (1170, 780))
        from django.core.files.storage import default_storage

        self.assertFalse(default_storage.exists(original_name))
        self.assertIn("v=", edited.json()["image_url"])
        self.assertTrue(edited.json()["original_image_url"])

        again = self.client.post(
            f"/api/admin/businesses/{self.listing.id}/images/{image.id}/edit/",
            {"image": image_file((1170, 780), (255, 255, 255), "second.jpg")},
        )
        self.assertEqual(again.status_code, 200)
        image.refresh_from_db()
        with Image.open(image.original_image) as preserved:
            self.assertEqual(preserved.size, (2400, 500))

        listing = self.client.get(f"/api/admin/businesses/{self.listing.id}/")
        self.assertEqual(listing.status_code, 200)
        saved_url = listing.json()["images"][0]["image_url"]
        self.assertEqual(saved_url, again.json()["image_url"])

    def test_invalid_edit_does_not_replace_the_published_file(self):
        upload = self._upload(image_file((900, 400), (255, 255, 255), "cover.jpg"))
        image = ListingImage.objects.get(pk=upload.json()["id"])
        previous = image.image.name
        previous_bytes = image.image.read()
        image.image.close()
        rejected = self.client.post(
            f"/api/admin/businesses/{self.listing.id}/images/{image.id}/edit/",
            {
                "image": SimpleUploadedFile(
                    "notes.gif", b"not-an-image", content_type="image/gif"
                )
            },
        )
        self.assertEqual(rejected.status_code, 400)
        image.refresh_from_db()
        self.assertEqual(image.image.name, previous)
        self.assertEqual(image.image.read(), previous_bytes)
        self.assertFalse(image.original_image)

    def test_edit_is_limited_to_the_requested_business_and_staff(self):
        upload = self._upload(image_file((200, 200), (0, 0, 0), "logo.jpg"), role="logo")
        image = ListingImage.objects.get(pk=upload.json()["id"])
        before = image.image.read()
        image.image.close()
        foreign = self.client.post(
            f"/api/admin/businesses/{self.other.id}/images/{image.id}/edit/",
            {"image": image_file((200, 200), (255, 0, 0), "nope.jpg")},
        )
        self.assertEqual(foreign.status_code, 404)
        image.refresh_from_db()
        self.assertEqual(image.image.read(), before)

        stranger = Client(enforce_csrf_checks=False)
        denied = stranger.post(
            f"/api/admin/businesses/{self.listing.id}/images/{image.id}/edit/",
            {"image": image_file((200, 200), (255, 0, 0), "nope.jpg")},
        )
        self.assertIn(denied.status_code, (401, 403))

    def test_portrait_square_low_resolution_and_transparent_png(self):
        portrait = prepare_edited_file(
            image_file((800, 1600), (20, 40, 80), "portrait.jpg"), "cover"
        )
        with Image.open(portrait) as saved:
            self.assertLessEqual(saved.width, 1170)
            self.assertLessEqual(saved.height, 780)
            self.assertEqual(saved.size, (390, 780))

        low_res = prepare_edited_file(image_file((40, 40), (255, 255, 255), "tiny.jpg"), "logo")
        with Image.open(low_res) as saved:
            self.assertEqual(saved.size, (40, 40))

        transparent = Image.new("RGBA", (120, 120), (0, 0, 0, 0))
        ImageDraw.Draw(transparent).ellipse((10, 10, 110, 110), fill=(24, 211, 197, 255))
        buffer = io.BytesIO()
        transparent.save(buffer, format="PNG")
        uploaded = SimpleUploadedFile(
            "logo.png", buffer.getvalue(), content_type="image/png"
        )
        prepared = prepare_edited_file(uploaded, "logo")
        self.assertTrue(prepared.name.endswith(".png"))
        with Image.open(prepared) as saved:
            self.assertEqual(saved.mode, "RGBA")
            self.assertEqual(saved.getpixel((0, 0))[3], 0)

        huge = SimpleUploadedFile(
            "big.jpg", b"x" * (8 * 1024 * 1024 + 1), content_type="image/jpeg"
        )
        from rest_framework.exceptions import ValidationError

        with self.assertRaises(ValidationError):
            prepare_edited_file(huge, "gallery")

    def test_fit_keeps_a_wide_banner_inside_the_phone_header(self):
        frame = (1170, 780)
        banner = Image.new("RGB", (2400, 500), (244, 239, 230))
        draw = ImageDraw.Draw(banner)
        draw.rectangle((0, 0, 40, 499), fill=(255, 0, 0))
        draw.rectangle((2360, 0, 2399, 499), fill=(0, 255, 0))
        draw.text((120, 220), "HEALINQUE", fill=(10, 31, 68))
        scale = min(frame[0] / banner.width, frame[1] / banner.height)
        resized = banner.resize(
            (round(banner.width * scale), round(banner.height * scale)),
            Image.Resampling.NEAREST,
        )
        fitted = Image.new("RGB", frame, (10, 31, 68))
        origin = ((frame[0] - resized.width) // 2, (frame[1] - resized.height) // 2)
        fitted.paste(resized, origin)
        self.assertEqual(resized.width, 1170)
        self.assertLess(resized.height, 780)
        sample_y = origin[1] + resized.height // 2
        self.assertEqual(fitted.getpixel((origin[0] + 4, sample_y)), (255, 0, 0))
        self.assertEqual(fitted.getpixel((origin[0] + resized.width - 4, sample_y)), (0, 255, 0))
        fill_scale = max(frame[0] / banner.width, frame[1] / banner.height)
        self.assertGreater(round(banner.width * fill_scale), frame[0])
