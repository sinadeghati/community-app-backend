"""Replaceable geocoding providers.

Location preview calls this seam one address at a time. Nominatim remains the
default and is still subject to the shared upstream rate limit. Set
GEOCODE_PROVIDER to a dotted class path to replace it. This module does not
add a scheduled or large-scale Nominatim job.
"""

import importlib

from django.conf import settings


class NominatimGeocodeProvider:
    name = "Nominatim"

    def search(self, params, *, client_ip: str = ""):
        from geocode.nominatim import search_nominatim

        return search_nominatim(params, client_ip=client_ip)


def get_geocode_provider():
    dotted = str(getattr(settings, "GEOCODE_PROVIDER", "") or "").strip()
    if not dotted:
        return NominatimGeocodeProvider()
    module_name, separator, class_name = dotted.rpartition(".")
    if not separator or not module_name or not class_name:
        raise ImportError("GEOCODE_PROVIDER must be a dotted class path.")
    module = importlib.import_module(module_name)
    provider = getattr(module, class_name)
    return provider() if isinstance(provider, type) else provider
