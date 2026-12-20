"""Staff preview of a precise location. Preview does not save the business."""

from geocode.location_match import choose_location_candidate, extract_zip, geocode_street
from geocode.providers import get_geocode_provider


def search_nominatim(params, *, client_ip: str = ""):
    """Call the configured provider. Tests patch this function."""

    return get_geocode_provider().search(params, client_ip=client_ip)


def preview_address(
    *,
    address: str,
    city: str,
    state: str,
    client_ip: str = "",
) -> dict:
    stored_address = ", ".join(
        part.strip() for part in (address, city, state) if part and part.strip()
    )
    street = geocode_street((address or "").split(",")[0])
    params = {
        "street": street,
        "city": city.strip(),
        "state": state.strip(),
        "countrycodes": "us",
        "limit": "5",
        "addressdetails": "1",
        "format": "json",
    }
    zip_code = extract_zip(address)
    if zip_code:
        params["postalcode"] = zip_code
    provider = get_geocode_provider()
    results = search_nominatim(params, client_ip=client_ip)
    candidate = choose_location_candidate(address, city, state, results)
    return {
        "stored_address": stored_address,
        "matched_address": candidate.matched_address,
        "latitude": candidate.latitude,
        "longitude": candidate.longitude,
        "acceptable": candidate.acceptable,
        "warning": candidate.warning,
        "matched_zip": candidate.matched_zip,
        "provider": provider.name,
    }
