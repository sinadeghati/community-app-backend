"""Decide whether a Nominatim result is a precise match for a stored address."""

from __future__ import annotations

import re
from dataclasses import dataclass

SAN_DIEGO_PLACEHOLDER = (32.7157, -117.1611)
PLACEHOLDER_EPSILON = 0.002

_STREET_SUFFIXES = {
    "avenue": "ave",
    "ave": "ave",
    "street": "st",
    "st": "st",
    "road": "rd",
    "rd": "rd",
    "boulevard": "blvd",
    "blvd": "blvd",
    "drive": "dr",
    "dr": "dr",
    "lane": "ln",
    "ln": "ln",
    "court": "ct",
    "ct": "ct",
    "place": "pl",
    "pl": "pl",
    "terrace": "ter",
    "ter": "ter",
    "parkway": "pkwy",
    "pkwy": "pkwy",
    "circle": "cir",
    "cir": "cir",
    "highway": "hwy",
    "hwy": "hwy",
}
_CITY_LEVEL_TYPES = {
    "city",
    "town",
    "village",
    "municipality",
    "administrative",
    "state",
    "county",
    "postcode",
    "boundary",
}
_STATE_NAMES = {
    "california": "CA",
    "ca": "CA",
}


@dataclass(frozen=True)
class LocationCandidate:
    acceptable: bool
    warning: str
    matched_address: str
    latitude: float | None
    longitude: float | None


_ZIP_TOKEN = re.compile(r"\b(\d{5})(?:-\d{4})?\b")


def zip_codes_in_address(address: str) -> list[str]:
    """Return ZIP codes in the address, excluding a leading house number.

    A five-digit house number is not treated as a ZIP. Distinct values keep
    their original order. The result is empty when the ZIP is ambiguous.
    """
    text = address or ""
    house = ""
    house_match = re.match(r"\s*(\d+)", text.split(",")[0])
    if house_match:
        house = house_match.group(1)
    found: list[str] = []
    for match in _ZIP_TOKEN.finditer(text):
        value = match.group(1)
        prefix = text[: match.start()]
        if value == house and prefix.strip() == "":
            continue
        if value not in found:
            found.append(value)
    return found


def extract_zip(address: str) -> str:
    codes = zip_codes_in_address(address)
    if len(codes) == 1:
        return codes[0]
    return ""


def _tokens(value: str) -> list[str]:
    parts = re.findall(r"[a-z0-9]+", (value or "").casefold())
    return [_STREET_SUFFIXES.get(part, part) for part in parts]


def _street_name(address: str) -> str:
    street = (address or "").split(",")[0]
    street = re.sub(r"^\s*\d+\s*", "", street)
    street = re.sub(r"\b\d{5}(?:-\d{4})?\b", "", street)
    return " ".join(_tokens(street))


def _street_number(address: str) -> str:
    match = re.match(r"\s*(\d+)", (address or "").split(",")[0])
    return match.group(1) if match else ""


def _state_code(value: str) -> str:
    text = (value or "").strip()
    iso = text.upper()
    if iso.startswith("US-") and len(iso) == 5:
        return iso[3:]
    normalized = _STATE_NAMES.get(text.casefold())
    if normalized:
        return normalized
    if len(text) == 2:
        return text.upper()
    return text.casefold()


_LOCALITY_KEYS = (
    "city",
    "town",
    "village",
    "municipality",
    "hamlet",
    "suburb",
    "neighbourhood",
    "city_district",
    "borough",
    "quarter",
    "locality",
)


def _locality_names(address: dict) -> set[str]:
    """Exact locality labels. County, state, postcode, and country are excluded."""
    names: set[str] = set()
    for key in _LOCALITY_KEYS:
        value = str(address.get(key) or "").strip().casefold()
        if value:
            names.add(value)
    return names


def _is_placeholder(latitude: float, longitude: float) -> bool:
    return (
        abs(latitude - SAN_DIEGO_PLACEHOLDER[0]) < PLACEHOLDER_EPSILON
        and abs(longitude - SAN_DIEGO_PLACEHOLDER[1]) < PLACEHOLDER_EPSILON
    )


def _is_city_level(result: dict) -> bool:
    kind = str(result.get("addresstype") or result.get("type") or "").casefold()
    category = str(result.get("class") or "").casefold()
    return kind in _CITY_LEVEL_TYPES or category in {"boundary", "place"}


def _evaluate_one(address: str, city: str, state: str, result: dict) -> LocationCandidate:
    matched = str(result.get("display_name") or "").strip()
    try:
        latitude = float(result["lat"])
        longitude = float(result["lon"])
    except (KeyError, TypeError, ValueError):
        return LocationCandidate(False, "The geocoder result did not include coordinates.", matched, None, None)
    if latitude == 0.0 and longitude == 0.0:
        return LocationCandidate(False, "Coordinates 0,0 were rejected.", matched, latitude, longitude)
    if _is_placeholder(latitude, longitude):
        return LocationCandidate(
            False,
            "This is the generic San Diego downtown location and was not accepted.",
            matched,
            latitude,
            longitude,
        )

    details = result.get("address") if isinstance(result.get("address"), dict) else {}
    problems: list[str] = []
    number = _street_number(address)
    result_number = str(details.get("house_number") or "").strip()
    if number:
        if result_number != number:
            problems.append("street number")
    elif not result_number:
        problems.append("street number")

    stored_street = _street_name(address)
    result_street = " ".join(_tokens(str(details.get("road") or details.get("pedestrian") or "")))
    if not stored_street or stored_street != result_street:
        problems.append("street name")

    stored_city = city.strip().casefold()
    if not stored_city or stored_city not in _locality_names(details):
        problems.append("city")

    result_state = _state_code(str(details.get("ISO3166-2-lvl4") or details.get("state") or ""))
    if _state_code(state) != result_state:
        problems.append("state")

    stored_zip = extract_zip(address)
    result_zip = str(details.get("postcode") or "")[:5]
    zip_note = ""
    if stored_zip:
        if result_zip != stored_zip:
            problems.append("ZIP")
    else:
        zip_note = " ZIP was not on the stored address, so it was not checked."

    if _is_city_level(result) and (not result_number or "street number" in problems):
        return LocationCandidate(
            False,
            "This result is a city or area center, not the street address.",
            matched,
            latitude,
            longitude,
        )
    if problems:
        return LocationCandidate(
            False,
            "Not accepted because the " + ", ".join(problems) + " did not match." + zip_note,
            matched,
            latitude,
            longitude,
        )
    return LocationCandidate(
        True,
        zip_note.strip(),
        matched,
        latitude,
        longitude,
    )


def choose_location_candidate(address: str, city: str, state: str, results: list[dict]) -> LocationCandidate:
    """Return the first precise result. A leading weak result is not accepted."""
    if not results:
        return LocationCandidate(False, "No location matched this address.", "", None, None)
    evaluated = [_evaluate_one(address, city, state, result) for result in results]
    for candidate in evaluated:
        if candidate.acceptable:
            return candidate
    return evaluated[0]
