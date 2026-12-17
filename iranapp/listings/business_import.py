"""Validate a reviewed business CSV and create draft unclaimed listings."""

from __future__ import annotations

import csv
import hashlib
import io
import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from urllib.parse import urlsplit

from django.contrib.auth.models import User
from django.core.validators import EmailValidator, ValidationError
from django.db import DatabaseError, transaction

from geocode.location_match import zip_codes_in_address
from listings.categories import BUSINESS_CATEGORIES
from listings.models import Listing
from listings.unclaimed import UNCLAIMED_LISTING_USERNAME, get_unclaimed_listing_user

REQUIRED_COLUMNS = (
    "business_name",
    "category",
    "address",
    "city",
    "state",
)
OPTIONAL_COLUMNS = (
    "source_id",
    "phone",
    "website",
    "email",
    "instagram",
    "description",
    "latitude",
    "longitude",
)
# Sheet tracking notes such as Yes, Need, or Needed. These are not files or URLs.
TRACKING_COLUMNS = frozenset({"logo", "cover image"})
FORBIDDEN_COLUMNS = frozenset(
    {"photo", "image", "rating", "review", "reviews"}
)
_CANONICAL_FIELDS = {
    column.replace("_", " "): column
    for column in REQUIRED_COLUMNS + OPTIONAL_COLUMNS
}
_CANONICAL_FIELDS.update(
    {
        "zip": "zip_code",
        "zip code": "zip_code",
        "postal code": "zip_code",
        "postalcode": "zip_code",
    }
)
_ZIP_VALUE = re.compile(r"\d{5}(?:-\d{4})?")
ADMIN_CSV_MAX_BYTES = 2_000_000
ADMIN_CSV_MAX_ROWS = 10_000
PLACEHOLDER_EMAIL = "unclaimed-listings@korook.internal"
CATEGORY_VALUES = frozenset(BUSINESS_CATEGORIES)
# Reviewed sheet labels. Ambiguous labels are omitted and stay invalid.
CATEGORY_ALIASES = {
    "Restaurant": "Food",
    "Bakery": "Food",
    "Bakery and Restaurant": "Food",
    "Cafe and Bakery": "Food",
    "Grocery Market": "Retail",
    "Beauty Salon": "Beauty",
    "Dentist": "Doctors",
    "Orthodontist": "Doctors",
    "Doctor": "Doctors",
    "Family Medicine": "Doctors",
    "Dermatologist": "Doctors",
    "Law Firm": "Lawyers",
    "Mortgage Services": "Mortgage",
    "Insurance - Health, Medicare & Life": "Insurance",
    "Insurance - Auto, Home & Business": "Insurance",
    "Rugs and Flooring": "Retail",
    "Rug Gallery": "Retail",
    "Rug Cleaning": "Home Services",
    "Electrician": "Home Services",
}
_EMAIL_VALIDATOR = EmailValidator()
_FOUR_PLACES = Decimal("0.0001")


class ImportFileError(Exception):
    """The CSV cannot be imported as a file."""


class ImportAbort(Exception):
    """Apply stopped before or during writing, with nothing left saved."""


@dataclass(frozen=True)
class RowIssue:
    row_number: int
    reason: str


@dataclass(frozen=True)
class PreparedListing:
    row_number: int
    business_name: str
    category: str
    address: str
    city: str
    state: str
    source_id: str | None
    phone: str
    website: str
    email: str
    instagram: str
    description: str
    latitude: float | None
    longitude: float | None
    map_ready: bool
    source_category: str
    # Street address before a ZIP from the ZIP column was appended.
    legacy_address: str | None = None


@dataclass(frozen=True)
class ImportPlan:
    read_count: int
    valid: tuple[PreparedListing, ...]
    invalid_rows: tuple[RowIssue, ...]
    duplicate_rows: tuple[RowIssue, ...]
    not_map_ready_rows: tuple[int, ...]

    @property
    def valid_count(self) -> int:
        return len(self.valid)

    @property
    def duplicate_count(self) -> int:
        return len(self.duplicate_rows)

    @property
    def invalid_count(self) -> int:
        return len(self.invalid_rows)

    @property
    def skipped_count(self) -> int:
        return self.invalid_count + self.duplicate_count

    @property
    def not_map_ready_count(self) -> int:
        return len(self.not_map_ready_rows)


@dataclass(frozen=True)
class _MatchKeys:
    source_id: str | None
    phone: str | None
    address: str | None
    coordinates: str | None
    legacy_address: str | None = None


class _KeyIndex:
    def __init__(self) -> None:
        self.source_ids: dict[str, str] = {}
        self.phones: dict[str, str] = {}
        self.addresses: dict[str, str] = {}
        self.coordinates: dict[str, str] = {}
        self.source_listing_ids: dict[str, int] = {}
        self.phone_listing_ids: dict[str, int] = {}
        self.address_listing_ids: dict[str, int] = {}
        self.coordinate_listing_ids: dict[str, int] = {}

    def match(self, keys: _MatchKeys) -> str | None:
        if keys.source_id and keys.source_id in self.source_ids:
            return f"duplicate import_source_id ({self.source_ids[keys.source_id]})"
        if keys.phone and keys.phone in self.phones:
            return f"duplicate phone ({self.phones[keys.phone]})"
        if keys.address and keys.address in self.addresses:
            return (
                "duplicate name, address, city, and state "
                f"({self.addresses[keys.address]})"
            )
        if keys.legacy_address and keys.legacy_address in self.addresses:
            return (
                "duplicate name, address, city, and state "
                f"({self.addresses[keys.legacy_address]})"
            )
        if keys.coordinates and keys.coordinates in self.coordinates:
            return (
                "duplicate name, city, and coordinates "
                f"({self.coordinates[keys.coordinates]})"
            )
        return None

    def existing_listing_id(self, keys: _MatchKeys) -> int | None:
        if keys.source_id and keys.source_id in self.source_listing_ids:
            return self.source_listing_ids[keys.source_id]
        if keys.phone and keys.phone in self.phone_listing_ids:
            return self.phone_listing_ids[keys.phone]
        if keys.address and keys.address in self.address_listing_ids:
            return self.address_listing_ids[keys.address]
        if keys.legacy_address and keys.legacy_address in self.address_listing_ids:
            return self.address_listing_ids[keys.legacy_address]
        if keys.coordinates and keys.coordinates in self.coordinate_listing_ids:
            return self.coordinate_listing_ids[keys.coordinates]
        return None

    def add(self, keys: _MatchKeys, label: str, listing_id: int | None = None) -> None:
        if keys.source_id and keys.source_id not in self.source_ids:
            self.source_ids[keys.source_id] = label
        if keys.phone and keys.phone not in self.phones:
            self.phones[keys.phone] = label
        if keys.address and keys.address not in self.addresses:
            self.addresses[keys.address] = label
        if keys.legacy_address and keys.legacy_address not in self.addresses:
            self.addresses[keys.legacy_address] = label
        if keys.coordinates and keys.coordinates not in self.coordinates:
            self.coordinates[keys.coordinates] = label
        if listing_id is None:
            return
        if keys.source_id and keys.source_id not in self.source_listing_ids:
            self.source_listing_ids[keys.source_id] = listing_id
        if keys.phone and keys.phone not in self.phone_listing_ids:
            self.phone_listing_ids[keys.phone] = listing_id
        if keys.address and keys.address not in self.address_listing_ids:
            self.address_listing_ids[keys.address] = listing_id
        if keys.coordinates and keys.coordinates not in self.coordinate_listing_ids:
            self.coordinate_listing_ids[keys.coordinates] = listing_id


def parse_business_csv(csv_path: str) -> list[tuple[int, dict[str, str]]]:
    path = Path(csv_path)
    if not path.is_file():
        raise ImportFileError("Input file was not found.")
    try:
        with path.open(newline="", encoding="utf-8-sig") as handle:
            return _rows_from_reader(csv.DictReader(handle))
    except UnicodeDecodeError as exc:
        raise ImportFileError("Input file must be UTF-8.") from exc
    except csv.Error as exc:
        raise ImportFileError("Input file is not a valid CSV.") from exc


def parse_business_csv_content(content: bytes) -> list[tuple[int, dict[str, str]]]:
    """Parse an uploaded CSV in memory. This does not write a file or a listing."""
    if not content:
        raise ImportFileError("Input file is empty.")
    if len(content) > ADMIN_CSV_MAX_BYTES:
        raise ImportFileError("Input file exceeds 2 MB.")
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ImportFileError("Input file must be UTF-8.") from exc
    try:
        rows = _rows_from_reader(csv.DictReader(io.StringIO(text, newline="")))
    except csv.Error as exc:
        raise ImportFileError("Input file is not a valid CSV.") from exc
    if len(rows) > ADMIN_CSV_MAX_ROWS:
        raise ImportFileError(
            f"Input file exceeds {ADMIN_CSV_MAX_ROWS} data rows."
        )
    return rows


def _rows_from_reader(reader: csv.DictReader) -> list[tuple[int, dict[str, str]]]:
    fieldnames = reader.fieldnames
    if not fieldnames:
        raise ImportFileError("Input file has no header row.")
    headers = _normalized_headers(fieldnames)
    _reject_forbidden_headers(headers)
    _reject_missing_headers(headers)
    rows: list[tuple[int, dict[str, str]]] = []
    for row_number, raw in enumerate(reader, start=2):
        rows.append((row_number, _cells(raw)))
    return rows


def build_import_plan(rows: list[tuple[int, dict[str, str]]]) -> ImportPlan:
    index = _KeyIndex()
    _index_existing_listings(index)
    valid: list[PreparedListing] = []
    invalid_rows: list[RowIssue] = []
    duplicate_rows: list[RowIssue] = []
    for row_number, cells in rows:
        prepared, issues = _prepare_row(row_number, cells)
        if issues or prepared is None:
            invalid_rows.append(
                RowIssue(row_number, "; ".join(issues) or "row is invalid")
            )
            continue
        keys = _keys_for_prepared(prepared)
        duplicate = index.match(keys)
        if duplicate:
            duplicate_rows.append(RowIssue(row_number, duplicate))
            continue
        index.add(keys, f"earlier row {row_number}")
        valid.append(prepared)
    not_map_ready = tuple(
        item.row_number for item in valid if not item.map_ready
    )
    return ImportPlan(
        read_count=len(rows),
        valid=tuple(valid),
        invalid_rows=tuple(invalid_rows),
        duplicate_rows=tuple(duplicate_rows),
        not_map_ready_rows=not_map_ready,
    )


def apply_import_plan(plan: ImportPlan) -> list[Listing]:
    if not plan.valid:
        return []
    # Read-only identity check. A mismatch raises before any database write.
    user = resolve_unclaimed_user()
    try:
        with transaction.atomic():
            if user is None:
                user = resolve_unclaimed_user()
            if user is None:
                user = get_unclaimed_listing_user()
            created: list[Listing] = []
            for record in plan.valid:
                created.append(
                    Listing.objects.create(
                        user=user,
                        owner=None,
                        title=record.business_name,
                        business_name=record.business_name,
                        category=record.category,
                        address=record.address,
                        city=record.city,
                        state=record.state,
                        contact_info=record.email,
                        phone=record.phone,
                        website=record.website,
                        instagram=record.instagram,
                        description=record.description,
                        latitude=record.latitude,
                        longitude=record.longitude,
                        status=Listing.Status.DRAFT,
                        is_featured=False,
                        is_sponsored=False,
                        premium_status=Listing.PremiumStatus.NONE,
                        verified_badge=False,
                        import_source_id=stored_source_id(record),
                        import_source_category=record.source_category,
                    )
                )
            return created
    except ImportAbort:
        raise
    except DatabaseError as exc:
        raise ImportAbort("Import failed and was rolled back.") from exc


def resolve_unclaimed_user() -> User | None:
    """Return the reserved placeholder, or None when it does not exist yet.

    This function only reads. A username or email collision raises before the
    caller creates a user or a listing.
    """
    username_matches = list(
        User.objects.filter(username=UNCLAIMED_LISTING_USERNAME).order_by("id")[:2]
    )
    if len(username_matches) > 1:
        raise ImportAbort(
            "Unclaimed placeholder identity does not match the reserved account. "
            "Import aborted with no changes."
        )
    email_holders = list(
        User.objects.filter(email=PLACEHOLDER_EMAIL).order_by("id")[:2]
    )
    if any(user.username != UNCLAIMED_LISTING_USERNAME for user in email_holders):
        raise ImportAbort(
            "Unclaimed placeholder identity does not match the reserved account. "
            "Import aborted with no changes."
        )
    if len(email_holders) > 1:
        raise ImportAbort(
            "Unclaimed placeholder identity does not match the reserved account. "
            "Import aborted with no changes."
        )
    placeholder = username_matches[0] if username_matches else None
    if placeholder is None:
        return None
    if placeholder.email != PLACEHOLDER_EMAIL:
        raise ImportAbort(
            "Unclaimed placeholder identity does not match the reserved account. "
            "Import aborted with no changes."
        )
    return placeholder


def format_report(plan: ImportPlan, *, created: int, applied: bool) -> str:
    lines = [
        f"mode: {'apply' if applied else 'dry-run'}",
        f"read: {plan.read_count}",
        f"valid: {plan.valid_count}",
        f"would_create: {plan.valid_count}",
        f"created: {created if applied else 0}",
        f"duplicate: {plan.duplicate_count}",
        f"invalid: {plan.invalid_count}",
        f"skipped: {plan.skipped_count}",
        f"not_map_ready: {plan.not_map_ready_count}",
        "not_map_ready_rows: "
        + (", ".join(str(number) for number in plan.not_map_ready_rows) or "-"),
        "invalid_rows:",
    ]
    if plan.invalid_rows:
        lines.extend(
            f"row {issue.row_number}: {issue.reason}" for issue in plan.invalid_rows
        )
    else:
        lines.append("-")
    lines.append("duplicate_rows:")
    if plan.duplicate_rows:
        lines.extend(
            f"row {issue.row_number}: {issue.reason}" for issue in plan.duplicate_rows
        )
    else:
        lines.append("-")
    return "\n".join(lines)


def normalize_match_label(value: str) -> str:
    text = unicodedata.normalize("NFKD", value or "")
    text = "".join(character for character in text if not unicodedata.combining(character))
    text = text.casefold()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


def stable_source_id(record: PreparedListing) -> str:
    payload = "\n".join(
        [
            normalize_match_label(record.business_name),
            normalize_match_label(record.address),
            normalize_match_label(record.city),
            normalize_match_label(record.state),
        ]
    )
    return "csv-" + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]


def stored_source_id(record: PreparedListing) -> str:
    return record.source_id or stable_source_id(record)


@dataclass
class BatchImageTargets:
    listings: dict[int, Listing]
    aliases: dict[str, list[Listing]]


def image_targets_for_csv(csv_text: str) -> BatchImageTargets:
    """Listings in this CSV that images may use. This does not write."""
    rows = parse_business_csv_content((csv_text or "").encode("utf-8"))
    index = _KeyIndex()
    _index_existing_listings(index)
    listings: dict[int, Listing] = {}
    aliases: dict[str, list[Listing]] = {}

    def remember(listing: Listing, *labels: str) -> None:
        listings[listing.id] = listing
        for label in labels:
            key = normalize_match_label(label)
            if not key:
                continue
            bucket = aliases.setdefault(key, [])
            if all(item.id != listing.id for item in bucket):
                bucket.append(listing)

    for row_number, cells in rows:
        prepared, issues = _prepare_row(row_number, cells)
        if issues or prepared is None:
            continue
        keys = _keys_for_prepared(prepared)
        if index.match(keys):
            existing_id = index.existing_listing_id(keys)
            if existing_id:
                listing = Listing.objects.filter(pk=existing_id).first()
                if listing is not None:
                    remember(
                        listing,
                        listing.business_name,
                        listing.title,
                        prepared.business_name,
                    )
            continue
        listing = Listing.objects.filter(import_source_id=stored_source_id(prepared)).first()
        if listing is not None:
            remember(listing, listing.business_name, listing.title, prepared.business_name)
        index.add(keys, f"earlier row {row_number}")
    return BatchImageTargets(listings=listings, aliases=aliases)


def _header_key(name: str | None) -> str:
    """Compare headers ignoring case, spaces, and underscores."""
    return " ".join((name or "").strip().lower().replace("_", " ").split())


def _canonical_header(name: str) -> str:
    key = _header_key(name)
    return _CANONICAL_FIELDS.get(key, key)


def _normalized_headers(fieldnames: list[str | None]) -> list[str]:
    headers: list[str] = []
    seen: dict[str, str] = {}
    for name in fieldnames:
        original = (name or "").strip()
        if not original:
            raise ImportFileError("Input file has an empty column name.")
        header = _canonical_header(original)
        if header in seen:
            raise ImportFileError(
                "Input file has ambiguous duplicate columns: "
                f"{seen[header]} and {original}."
            )
        seen[header] = original
        headers.append(header)
    return headers


def _reject_forbidden_headers(headers: list[str]) -> None:
    found = sorted(set(headers) & FORBIDDEN_COLUMNS)
    if found:
        raise ImportFileError(
            "Input file rejected because it contains forbidden column(s): "
            + ", ".join(found)
            + "."
        )


def _reject_missing_headers(headers: list[str]) -> None:
    missing = [name for name in REQUIRED_COLUMNS if name not in headers]
    if missing:
        raise ImportFileError(
            "Input file is missing required column(s): " + ", ".join(missing) + "."
        )


def _cells(raw: dict[str | None, str | None]) -> dict[str, str]:
    cells: dict[str, str] = {}
    for key, value in raw.items():
        if key is None:
            continue
        if _header_key(key) in TRACKING_COLUMNS:
            continue
        header = _canonical_header(key)
        cells[header] = "" if value is None else value.strip()
    return cells


def compose_address_with_zip(address: str, zip_code: str) -> tuple[str, str | None]:
    """Append a ZIP column to a street address without duplicating or guessing.

    The ZIP is kept as text, so a leading zero is preserved. A five-digit
    house number is not treated as a ZIP. The original address is returned
    unchanged when the ZIP is blank, already present, or conflicting.
    """
    street = (address or "").strip()
    zip_code = (zip_code or "").strip()
    if not zip_code:
        return street, None
    if _ZIP_VALUE.fullmatch(zip_code) is None:
        return street, "ZIP code must be five digits"
    present = zip_codes_in_address(street)
    if len(present) > 1:
        return street, "address has conflicting ZIP codes"
    if len(present) == 1 and present[0] != zip_code[:5]:
        return street, "ZIP code conflicts with the ZIP already in the address"
    if len(present) == 1:
        return street, None
    if not street:
        return "", None
    return f"{street}, {zip_code}", None


def _prepare_row(
    row_number: int, cells: dict[str, str]
) -> tuple[PreparedListing | None, list[str]]:
    values = {
        column: cells.get(column, "").strip()
        for column in REQUIRED_COLUMNS + OPTIONAL_COLUMNS
    }
    original_address = values["address"]
    composed_address, zip_issue = compose_address_with_zip(
        original_address, cells.get("zip_code", "")
    )
    values["address"] = composed_address
    reasons: list[str] = []
    if zip_issue:
        reasons.append(zip_issue)
    missing = [name for name in REQUIRED_COLUMNS if not values[name]]
    if missing:
        reasons.append("missing required field: " + ", ".join(missing))
    source_category = values["category"]
    category = CATEGORY_ALIASES.get(source_category, source_category)
    if source_category and category not in CATEGORY_VALUES:
        reasons.append("category must exactly match a Korook business category")
    length_values = dict(values)
    length_values["category"] = category
    reasons.extend(_length_issues(length_values))
    source_limit = Listing._meta.get_field("import_source_category").max_length
    if source_category and source_limit and len(source_category) > source_limit:
        reasons.append(f"category exceeds {source_limit} characters")
    email = values["email"]
    if email and not _valid_email(email):
        reasons.append("email is not a valid address")
    website = values["website"]
    if website and not website_hostname(website):
        reasons.append("website has no hostname")
    latitude, longitude, coordinate_issue = _parse_coordinates(
        values["latitude"], values["longitude"]
    )
    if coordinate_issue:
        reasons.append(coordinate_issue)
    if reasons:
        return None, reasons
    source_id = values["source_id"] or None
    return (
        PreparedListing(
            row_number=row_number,
            business_name=values["business_name"],
            category=category,
            address=values["address"],
            city=values["city"],
            state=values["state"],
            source_id=source_id,
            phone=values["phone"],
            website=website,
            email=email,
            instagram=values["instagram"],
            description=values["description"],
            latitude=None if latitude is None else float(latitude),
            longitude=None if longitude is None else float(longitude),
            map_ready=latitude is not None and longitude is not None,
            source_category=source_category,
            legacy_address=(
                original_address if composed_address != original_address else None
            ),
        ),
        [],
    )


def _length_issues(values: dict[str, str]) -> list[str]:
    limits = {
        "business_name": Listing._meta.get_field("title").max_length,
        "category": Listing._meta.get_field("category").max_length,
        "address": Listing._meta.get_field("address").max_length,
        "city": Listing._meta.get_field("city").max_length,
        "state": Listing._meta.get_field("state").max_length,
        "source_id": Listing._meta.get_field("import_source_id").max_length,
        "phone": Listing._meta.get_field("phone").max_length,
        "website": Listing._meta.get_field("website").max_length,
        "email": Listing._meta.get_field("contact_info").max_length,
        "instagram": Listing._meta.get_field("instagram").max_length,
    }
    issues = []
    for name, limit in limits.items():
        if values.get(name) and limit is not None and len(values[name]) > limit:
            issues.append(f"{name} exceeds {limit} characters")
    return issues


def _valid_email(value: str) -> bool:
    try:
        _EMAIL_VALIDATOR(value)
    except ValidationError:
        return False
    return True


def _parse_coordinates(
    latitude_text: str, longitude_text: str
) -> tuple[Decimal | None, Decimal | None, str | None]:
    if latitude_text == "" and longitude_text == "":
        return None, None, None
    if latitude_text == "" or longitude_text == "":
        return (
            None,
            None,
            "latitude and longitude must both be present or both be empty",
        )
    try:
        latitude = Decimal(latitude_text)
        longitude = Decimal(longitude_text)
    except InvalidOperation:
        return None, None, "latitude and longitude must be numbers"
    if not latitude.is_finite() or not longitude.is_finite():
        return None, None, "latitude and longitude must be numbers"
    if latitude == 0 and longitude == 0:
        return None, None, "coordinates 0,0 are invalid"
    if latitude < -90 or latitude > 90 or longitude < -180 or longitude > 180:
        return None, None, "coordinates are out of range"
    return latitude, longitude, None


def _index_existing_listings(index: _KeyIndex) -> None:
    rows = Listing.objects.order_by("id").values(
        "id",
        "import_source_id",
        "phone",
        "website",
        "business_name",
        "title",
        "address",
        "city",
        "state",
        "latitude",
        "longitude",
    )
    for row in rows:
        name = row["business_name"] or row["title"] or ""
        keys = _MatchKeys(
            source_id=_blank_to_none(row["import_source_id"]),
            phone=_blank_to_none(phone_digits(row["phone"] or "")),
            address=address_key(name, row["address"] or "", row["city"] or "", row["state"] or ""),
            coordinates=coordinate_key(
                name, row["city"] or "", row["latitude"], row["longitude"]
            ),
        )
        index.add(keys, f"existing listing {row['id']}", listing_id=row["id"])


def _keys_for_prepared(record: PreparedListing) -> _MatchKeys:
    legacy_address = None
    if record.legacy_address:
        legacy_address = address_key(
            record.business_name,
            record.legacy_address,
            record.city,
            record.state,
        )
    return _MatchKeys(
        source_id=record.source_id,
        phone=_blank_to_none(phone_digits(record.phone)),
        address=address_key(
            record.business_name, record.address, record.city, record.state
        ),
        coordinates=coordinate_key(
            record.business_name, record.city, record.latitude, record.longitude
        ),
        legacy_address=legacy_address,
    )


def _blank_to_none(value: str | None) -> str | None:
    text = (value or "").strip()
    return text or None


def phone_digits(value: str) -> str:
    return re.sub(r"\D+", "", value or "")


def website_hostname(value: str) -> str:
    text = (value or "").strip()
    if not text:
        return ""
    candidate = text if "://" in text else f"http://{text}"
    try:
        host = (urlsplit(candidate).hostname or "").strip().lower()
    except ValueError:
        return ""
    if host.startswith("www."):
        host = host[4:]
    return host


def normalize_match_text(value: str) -> str:
    text = unicodedata.normalize("NFKC", value or "").casefold()
    text = re.sub(r"[^\w\s]", "", text, flags=re.UNICODE)
    return re.sub(r"\s+", " ", text).strip()


def address_key(name: str, address: str, city: str, state: str) -> str | None:
    parts = [normalize_match_text(part) for part in (name, address, city, state)]
    if any(not part for part in parts):
        return None
    return "\x1f".join(parts)


def coordinate_key(name: str, city: str, latitude, longitude) -> str | None:
    name_key = normalize_match_text(name)
    city_key = normalize_match_text(city)
    if not name_key or not city_key:
        return None
    latitude_token = round_coord(latitude)
    longitude_token = round_coord(longitude)
    if latitude_token is None or longitude_token is None:
        return None
    if Decimal(latitude_token) == 0 and Decimal(longitude_token) == 0:
        return None
    return "\x1f".join((name_key, city_key, latitude_token, longitude_token))


def round_coord(value) -> str | None:
    if value is None or value == "":
        return None
    try:
        number = value if isinstance(value, Decimal) else Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        return None
    if not number.is_finite():
        return None
    quantized = number.quantize(_FOUR_PLACES, rounding=ROUND_HALF_UP)
    return format(quantized, "f")


@dataclass(frozen=True)
class ZipRecoveryRow:
    listing_id: int | None
    business_name: str
    original_address: str
    proposed_address: str
    action: str
    reason: str


def build_zip_recovery_plan(
    csv_text: str, source_ids: list[str]
) -> tuple[ZipRecoveryRow, ...]:
    """Report ZIP address updates for imported listings. This does not write."""
    rows = parse_business_csv_content((csv_text or "").encode("utf-8"))
    grouped: dict[tuple[str, str, str, str], list[str]] = {}
    for _row_number, cells in rows:
        key = (
            cells.get("business_name", "").strip().casefold(),
            cells.get("address", "").strip().casefold(),
            cells.get("city", "").strip().casefold(),
            cells.get("state", "").strip().casefold(),
        )
        grouped.setdefault(key, []).append(cells.get("zip_code", "").strip())

    plan: list[ZipRecoveryRow] = []
    for source_id in source_ids:
        listing = Listing.objects.filter(import_source_id=source_id).first()
        if listing is None:
            plan.append(
                ZipRecoveryRow(None, "", "", "", "skip", "listing was not found")
            )
            continue
        key = (
            (listing.business_name or "").strip().casefold(),
            (listing.address or "").strip().casefold(),
            (listing.city or "").strip().casefold(),
            (listing.state or "").strip().casefold(),
        )
        matches = grouped.get(key, [])
        if not matches:
            plan.append(
                ZipRecoveryRow(
                    listing.id,
                    listing.business_name,
                    listing.address,
                    listing.address,
                    "skip",
                    "stored address no longer matches the imported CSV row",
                )
            )
            continue
        if len(matches) > 1:
            plan.append(
                ZipRecoveryRow(
                    listing.id,
                    listing.business_name,
                    listing.address,
                    listing.address,
                    "skip",
                    "more than one CSV row has this name and address",
                )
            )
            continue
        proposed, issue = compose_address_with_zip(listing.address, matches[0])
        if issue:
            plan.append(
                ZipRecoveryRow(
                    listing.id,
                    listing.business_name,
                    listing.address,
                    listing.address,
                    "skip",
                    issue,
                )
            )
            continue
        if proposed == (listing.address or "").strip():
            reason = (
                "ZIP code is blank"
                if not matches[0]
                else "ZIP is already in the address"
            )
            plan.append(
                ZipRecoveryRow(
                    listing.id,
                    listing.business_name,
                    listing.address,
                    listing.address,
                    "skip",
                    reason,
                )
            )
            continue
        plan.append(
            ZipRecoveryRow(
                listing.id,
                listing.business_name,
                listing.address,
                proposed,
                "append",
                "append ZIP",
            )
        )
    return tuple(plan)


def build_batch_zip_recovery_plan(batch) -> tuple[ZipRecoveryRow, ...]:
    """Read-only ZIP plan for one saved import batch. This does not write."""
    source_ids = [
        str(row.get("source_id") or "")
        for row in (batch.created_rows or [])
        if row.get("source_id")
    ]
    return build_zip_recovery_plan(batch.source_csv or "", source_ids)
