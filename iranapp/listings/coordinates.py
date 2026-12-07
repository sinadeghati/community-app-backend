"""Coordinate checks used before a business can be published."""

PUBLISH_COORDINATES_REQUIRED = (
    "A business needs approved coordinates before it can be published."
)


def coordinates_are_valid(latitude, longitude) -> bool:
    """True when both coordinates are present, finite, in range, and not 0,0."""
    if latitude in (None, "") or longitude in (None, ""):
        return False
    try:
        lat = float(latitude)
        lon = float(longitude)
    except (TypeError, ValueError):
        return False
    if lat != lat or lon != lon:
        return False
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        return False
    if lat == 0.0 and lon == 0.0:
        return False
    return True
