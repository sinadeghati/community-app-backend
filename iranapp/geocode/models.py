from django.db import models


class GeocodeUpstreamSlot(models.Model):
    """One shared Nominatim reservation for every application process."""

    available_at = models.DateTimeField()

    class Meta:
        verbose_name = "Geocoding upstream slot"
