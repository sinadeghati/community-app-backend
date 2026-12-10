from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from .nominatim import (
    GeocodeRateLimitError,
    GeocodeUpstreamError,
    search_nominatim,
)


def _client_ip(request) -> str:
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR", "")


def _complete_address(value: str) -> bool:
    query = value.strip()
    return len(query) >= 8 and any(ch.isdigit() for ch in query) and any(ch.isalpha() for ch in query)


def _limit_value(raw: dict) -> int | None:
    text = str(raw.get("limit") or "").strip()
    if not text:
        return None
    try:
        return int(text)
    except ValueError:
        return None


def explicit_nominatim_lookup(raw: dict) -> bool:
    """Allow a finished address lookup. Refuse typeahead and map-biased search."""
    if str(raw.get("viewbox") or "").strip() or str(raw.get("bounded") or "").strip():
        return False
    limit = _limit_value(raw)
    query = str(raw.get("q") or "").strip()
    city = str(raw.get("city") or "").strip()
    state = str(raw.get("state") or "").strip()
    street = str(raw.get("street") or "").strip()
    if query:
        if street or not _complete_address(query):
            return False
        return limit is not None and 1 <= limit <= 8
    if city and state and (limit is None or limit == 1):
        return True
    return False


class GeocodeSuggestView(APIView):
    """Read-only lookup for installed clients.

    Keystroke autocomplete and map-biased searches return an empty list and
    do not call Nominatim. One finished street address, or one submitted
    city or neighborhood with a state, returns a JSON list.
    """

    permission_classes = [AllowAny]

    def get(self, request):
        q = (request.query_params.get("q") or "").strip()
        street = (request.query_params.get("street") or "").strip()
        city = (request.query_params.get("city") or "").strip()
        state = (request.query_params.get("state") or "").strip()
        if not q and not street and not (city and state):
            return Response(
                {"detail": "Query parameter q, street, or city and state is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if q and len(q) < 2:
            return Response([], status=status.HTTP_200_OK)

        raw_params = {
            key: value
            for key, value in request.query_params.items()
            if value is not None
        }
        if not explicit_nominatim_lookup(raw_params):
            return Response([], status=status.HTTP_200_OK)

        try:
            results = search_nominatim(raw_params, client_ip=_client_ip(request))
        except GeocodeRateLimitError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_429_TOO_MANY_REQUESTS)
        except GeocodeUpstreamError as exc:
            upstream_status = exc.status_code or status.HTTP_502_BAD_GATEWAY
            if upstream_status == 429:
                return Response({"detail": str(exc)}, status=status.HTTP_429_TOO_MANY_REQUESTS)
            return Response({"detail": str(exc)}, status=status.HTTP_502_BAD_GATEWAY)

        return Response(results, status=status.HTTP_200_OK)
