from django.db import models


class GeocodeUpstreamSlot(models.Model):
    """One shared Nominatim reservation for every application process."""

    available_at = models.DateTimeField()

    class Meta:
        verbose_name = "Geocoding upstream slot"


class GeocodeResultCache(models.Model):
    """Shared Nominatim response cache. It survives a worker restart."""

    cache_key = models.CharField(max_length=128, unique=True)
    payload = models.JSONField()
    expires_at = models.DateTimeField(db_index=True)

    class Meta:
        verbose_name = "Geocoding result cache"
