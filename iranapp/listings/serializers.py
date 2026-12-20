from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import URLValidator
from rest_framework import serializers
from django.utils import timezone
from .business_hours import normalize_business_hours
from .coordinates import PUBLISH_COORDINATES_REQUIRED, coordinates_are_valid
from .profile_content import normalize_offerings, normalize_updates
from .models import Listing, ListingImage
from .unclaimed import listing_is_unclaimed



class ListingImageSerializer(serializers.ModelSerializer):
    image_url = serializers.SerializerMethodField()

    class Meta:
        model = ListingImage
        fields = ["id", "image", "image_url", "role", "uploaded_at"]

    def get_image_url(self, obj):
        from core.media_urls import versioned_media_url

        request = self.context.get("request")
        if obj.image and request:
            return versioned_media_url(request, obj.image, obj.uploaded_at)
        return None


class ListingSerializer(serializers.ModelSerializer):
    images = serializers.SerializerMethodField()
    posted_days_ago = serializers.SerializerMethodField()
    user_id = serializers.IntegerField(source="user.id", read_only=True)
    business_name = serializers.CharField(required=False, allow_blank=True)
    website = serializers.CharField(required=False, allow_blank=True)
    email = serializers.EmailField(
        source="business_email",
        required=False,
        allow_blank=True,
    )
    cover_image = serializers.SerializerMethodField()
    logo = serializers.SerializerMethodField()
    is_verified = serializers.BooleanField(source="verified_badge", read_only=True)
    is_unclaimed = serializers.SerializerMethodField()

    class Meta:
        model = Listing
        fields = [
            "id",
            "title",
            "business_name",
            "city",
            "state",
            "address",
            "price",
            "description",
            "about",
            "contact_info",
            "phone",
            "website",
            "instagram",
            "street_address",
            "postal_code",
            "business_hours",
            "hours_configured",
            "email",
            "business_offerings",
            "business_updates",
            "category",
            "latitude",
            "longitude",
            "user_id",
            "is_featured",
            "is_sponsored",
            "is_verified",
            "cover_image",
            "logo",
            "created_at",
            "images",
            "posted_days_ago",
            "is_unclaimed",
            "status",
        ]
        read_only_fields = ["status"]

    def validate_email(self, value):
        return (value or "").strip()

    def validate_business_offerings(self, value):
        return normalize_offerings(value)

    def validate_business_updates(self, value):
        return normalize_updates(value)

    def validate_website(self, value):
        value = (value or "").strip()
        if not value:
            return ""
        if "://" not in value:
            value = f"https://{value}"
        try:
            URLValidator()(value)
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.messages)
        return value

    def validate(self, attrs):
        attrs = super().validate(attrs)
        if "business_hours" in attrs:
            attrs["business_hours"] = normalize_business_hours(attrs["business_hours"])

        configured = attrs.get("hours_configured", serializers.empty)
        hours = attrs.get("business_hours", serializers.empty)
        instance = getattr(self, "instance", None)
        effective_configured = (
            configured
            if configured is not serializers.empty
            else bool(instance and instance.hours_configured)
        )
        effective_hours = (
            hours
            if hours is not serializers.empty
            else (instance.business_hours if instance else None)
        )
        if effective_configured and not effective_hours:
            raise serializers.ValidationError(
                {"business_hours": "Business hours are required when hours are enabled."}
            )
        return attrs

    def _sync_profile_names(self, instance, validated_data):
        """Keep title and business_name aligned when the client edits the name.

        Existing rows whose display name already differs from the title are left
        unchanged unless this request explicitly sends business_name, or the
        stored name was still a copy of the previous title.
        """
        has_title = "title" in validated_data
        has_name = "business_name" in validated_data
        if has_name and not has_title:
            validated_data["title"] = validated_data["business_name"]
            return
        if has_title and not has_name and instance is not None:
            current_name = (instance.business_name or "").strip()
            current_title = (instance.title or "").strip()
            if not current_name or current_name == current_title:
                validated_data["business_name"] = validated_data["title"]

    def _sync_phone(self, validated_data):
        if "phone" in validated_data and "contact_info" not in validated_data:
            validated_data["contact_info"] = validated_data["phone"]
        elif "contact_info" in validated_data and "phone" not in validated_data:
            validated_data["phone"] = validated_data["contact_info"]

    def create(self, validated_data):
        self._sync_profile_names(None, validated_data)
        self._sync_phone(validated_data)
        listing = super().create(validated_data)
        if listing.status == Listing.Status.PUBLISHED and not coordinates_are_valid(
            listing.latitude, listing.longitude
        ):
            listing.status = Listing.Status.DRAFT
            listing.save(update_fields=["status", "updated_at"])
        return listing

    def update(self, instance, validated_data):
        self._sync_profile_names(instance, validated_data)
        self._sync_phone(validated_data)
        coordinates_in_patch = "latitude" in validated_data or "longitude" in validated_data
        if coordinates_in_patch and instance.status == Listing.Status.PUBLISHED:
            latitude = validated_data.get("latitude", instance.latitude)
            longitude = validated_data.get("longitude", instance.longitude)
            if not coordinates_are_valid(latitude, longitude):
                raise serializers.ValidationError(PUBLISH_COORDINATES_REQUIRED)
        return super().update(instance, validated_data)

    def get_images(self, obj):
        qs = obj.images.filter(media_status=ListingImage.MediaStatus.ACTIVE)
        return ListingImageSerializer(qs, many=True, context=self.context).data

    def _image_url_for_role(self, obj, role):
        from core.media_urls import versioned_media_url

        request = self.context.get("request")
        image = (
            obj.images.filter(role=role, media_status=ListingImage.MediaStatus.ACTIVE)
            .order_by("-uploaded_at", "-id")
            .first()
        )
        if image and image.image and request:
            return versioned_media_url(request, image.image, image.uploaded_at or obj.updated_at)
        return None

    def get_cover_image(self, obj):
        return self._image_url_for_role(obj, ListingImage.Role.COVER)

    def get_logo(self, obj):
        return self._image_url_for_role(obj, ListingImage.Role.LOGO)

    def get_posted_days_ago(self, obj):
        if not obj.created_at:
            return None
        return (timezone.now() - obj.created_at).days

    def get_is_unclaimed(self, obj):
        return listing_is_unclaimed(obj)
