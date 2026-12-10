from rest_framework import serializers
from django.utils import timezone
from .coordinates import PUBLISH_COORDINATES_REQUIRED, coordinates_are_valid
from .models import Listing, ListingImage
from .unclaimed import listing_is_unclaimed



class ListingImageSerializer(serializers.ModelSerializer):
    image_url = serializers.SerializerMethodField()

    class Meta:
        model = ListingImage
        fields = ["id", "image", "image_url", "role", "uploaded_at"]

    def get_image_url(self, obj):
        from core.media_urls import absolute_media_url

        request = self.context.get("request")
        if obj.image and request:
            return absolute_media_url(request, obj.image)
        return None


class ListingSerializer(serializers.ModelSerializer):
    images = serializers.SerializerMethodField()
    posted_days_ago = serializers.SerializerMethodField()
    user_id = serializers.IntegerField(source="user.id", read_only=True)
    business_name = serializers.CharField(read_only=True)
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

    def create(self, validated_data):
        listing = super().create(validated_data)
        if listing.status == Listing.Status.PUBLISHED and not coordinates_are_valid(
            listing.latitude, listing.longitude
        ):
            listing.status = Listing.Status.DRAFT
            listing.save(update_fields=["status", "updated_at"])
        return listing

    def update(self, instance, validated_data):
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
        from core.media_urls import absolute_media_url

        request = self.context.get("request")
        image = obj.images.filter(role=role, media_status=ListingImage.MediaStatus.ACTIVE).first()
        if image and image.image and request:
            return absolute_media_url(request, image.image)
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
