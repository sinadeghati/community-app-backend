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
_DIRECTIONS = {
    "north": "n",
    "n": "n",
    "south": "s",
    "s": "s",
    "east": "e",
    "e": "e",
    "west": "w",
    "w": "w",
}
# Coastal San Diego imports say "S Hwy 101". Nominatim names that road
# "South Coast Highway" and does not repeat the route number.
_STREET_ALIASES = {
    "s hwy 101": "south coast hwy",
    "hwy 101": "south coast hwy",
    "s coast hwy": "south coast hwy",
    "coast hwy": "south coast hwy",
    "pacific coast hwy": "south coast hwy",
    "pch": "south coast hwy",
}
_ORDINAL_FLOOR = re.compile(r"(?:,\s*|\s+)\d+(?:st|nd|rd|th)\s+floor\b", re.IGNORECASE)
_DESIGNATOR = re.compile(
    r"(?:,\s*|\s+)(?P<label>suite|unit|floor|studio)\.?"
    r"(?:\s+#?\s*(?P<ident>[a-z0-9-]+(?:\s+[a-z])?))?"
    r"(?=\s*(?:,|$))",
    re.IGNORECASE,
)
_TRAILING_MIXED_UNIT = re.compile(
    r"\s+(?=[A-Za-z0-9-]*[A-Za-z])(?=[A-Za-z0-9-]*\d)[A-Za-z0-9-]+$"
)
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
    matched_zip: str = ""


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


def address_with_retrieved_zip(address: str, matched_zip: str) -> str:
    """Append a verified ZIP without removing suite, unit, floor, or studio text."""
    if not re.fullmatch(r"\d{5}", matched_zip or ""):
        return address
    if extract_zip(address or ""):
        return address
    trimmed = (address or "").rstrip().rstrip(",")
    if not trimmed:
        return address
    return f"{trimmed}, {matched_zip}"


def _tokens(value: str) -> list[str]:
    parts = re.findall(r"[a-z0-9]+", (value or "").casefold())
    normalized = []
    for part in parts:
        if part in _DIRECTIONS:
            normalized.append(_DIRECTIONS[part])
        else:
            normalized.append(_STREET_SUFFIXES.get(part, part))
    return normalized


def _strip_designator(match: re.Match) -> str:
    ident = match.group("ident") or ""
    tokens = _tokens(ident)
    has_digit = any(character.isdigit() for character in ident)
    if ident and not has_digit and any(token in _STREET_SUFFIXES or token in _DIRECTIONS for token in tokens):
        return match.group(0)
    return ""


def geocode_street(street: str) -> str:
    """Remove suite, unit, floor, and studio details from a geocoding query.

    The stored business address is not modified. A street whose name is
    "Studio Street" stays intact because that word is the street, not a unit.
    """
    text = street or ""
    text = _ORDINAL_FLOOR.sub("", text)
    previous = None
    while previous != text:
        previous = text
        text = _DESIGNATOR.sub(_strip_designator, text)
    tokens = _tokens(text)
    if any(token in _STREET_SUFFIXES for token in tokens[:-1]):
        text = _TRAILING_MIXED_UNIT.sub("", text)
    return re.sub(r"\s{2,}", " ", text).strip(" ,")


def _canonical_street(tokens: list[str]) -> str:
    text = " ".join(tokens)
    return _STREET_ALIASES.get(text, text)


def _street_name(address: str) -> str:
    street = geocode_street((address or "").split(",")[0])
    street = re.sub(r"^\s*\d+\s*", "", street)
    street = re.sub(r"\b\d{5}(?:-\d{4})?\b", "", street)
    return _canonical_street(_tokens(street))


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


def _city_matches(city: str, details: dict) -> bool:
    stored = city.strip().casefold()
    if not stored:
        return False
    names = _locality_names(details)
    if stored in names:
        return True
    # "La Jolla" is the stored city when Nominatim returns "La Jolla Village".
    # A one-word fragment such as "Jolla" or "San" does not qualify.
    if " " not in stored:
        return False
    prefix = stored + " "
    return any(name.startswith(prefix) for name in names)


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
    result_street = _canonical_street(
        _tokens(str(details.get("road") or details.get("pedestrian") or ""))
    )
    if not stored_street or stored_street != result_street:
        problems.append("street name")

    if not _city_matches(city, details):
        problems.append("city")

    result_state = _state_code(str(details.get("ISO3166-2-lvl4") or details.get("state") or ""))
    if _state_code(state) != result_state:
        problems.append("state")

    stored_zip = extract_zip(address)
    result_zip = ""
    postcode = str(details.get("postcode") or "")
    postcode_match = re.match(r"(\d{5})", postcode)
    if postcode_match:
        result_zip = postcode_match.group(1)
    matched_zip = ""
    if stored_zip:
        if result_zip != stored_zip:
            problems.append("ZIP")
        else:
            matched_zip = result_zip
    elif result_zip:
        matched_zip = result_zip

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
            "Not accepted because the " + ", ".join(problems) + " did not match.",
            matched,
            latitude,
            longitude,
        )
    if not (-90.0 <= latitude <= 90.0 and -180.0 <= longitude <= 180.0):
        return LocationCandidate(
            False,
            "The geocoder coordinates are not a valid location.",
            matched,
            latitude,
            longitude,
        )
    if stored_zip:
        warning = ""
    elif matched_zip:
        warning = f"ZIP {matched_zip} was retrieved from the verified address match."
    else:
        warning = "ZIP was not on the stored address, so it was not checked."
    return LocationCandidate(
        True,
        warning,
        matched,
        latitude,
        longitude,
        matched_zip,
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
