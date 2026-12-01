"""FP106: Met Office Weather Warnings for Puddington.

Reads the National Severe Weather Warnings Service (NSWWS) API:
an Atom feed entry point, then the GeoJSON "issued" collection it
links to (rel="related"). Two signup routes give the same shape —
v1.0 via the Met Office contact form (key in the `x-api-key`
header) and v1.1 via the Weather DataHub (key in the `apikey`
header) — so both headers are sent with the same key and the feed
URL + key are config (KAIVOR_WARNINGS_FEED_URL,
KAIVOR_WARNINGS_API_KEY). Docs verified 16 Nov 2026:
metoffice.github.io/nswws-public-api/ (v1.0) and
datahub.metoffice.gov.uk/docs/g/category/warnings/overview (v1.1).

Warnings are filtered to the ones whose polygon actually covers
Puddington (point-in-polygon on the MultiPolygon outer rings) —
a warning for Cumbria must not alert him just because it shares
the North West region. The collection covers the next 7 days, so
future warnings are shown too, with their valid from/to times.
Results are cached for 15 minutes, like travel.

FP134: the NSWWS feed has started refusing requests, which left
the warnings card dark (it hides on error). The Met Office also
publishes a public North West warnings RSS feed that needs no key,
so fetch_warnings now falls back to it whenever the NSWWS chain
is not configured or errors. RSS items are region-level, so they
are kept only when their listed areas include somewhere local
(Cheshire, Wirral, Merseyside…) or no areas are listed at all.
"""

import re
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import requests

LONDON = ZoneInfo("Europe/London")

NW_RSS_URL = "https://www.metoffice.gov.uk/public/data/PWSCache/WarningsRSS/Region/NW"

# Areas close enough to Puddington to matter. Matched on word
# boundaries, so "Chester" never matches "Manchester".
_LOCAL_AREAS = (
    "cheshire", "wirral", "merseyside", "liverpool", "chester",
    "warrington", "halton", "knowsley", "sefton", "st helens",
)

_RSS_TYPES = (
    "rain", "wind", "snow", "ice", "fog", "thunderstorm",
    "lightning", "extreme heat", "heat",
)

_RSS_VALID_RE = re.compile(
    r"valid from (\d{4}) \w{3} (\d{2}) (\w{3}) to (\d{4}) \w{3} (\d{2}) (\w{3})",
    re.IGNORECASE,
)

PUDDINGTON_LAT = 53.25332
PUDDINGTON_LON = -3.00877

WARNINGS_TTL = 900

LEVEL_ORDER = {"RED": 0, "AMBER": 1, "YELLOW": 2}

_WARNINGS_CACHE = {"data": None, "fetched_at": 0}

_ATOM_NS = "http://www.w3.org/2005/Atom"


class WarningsError(Exception):
    """The warnings feed or GeoJSON call failed."""


def point_in_polygon(lat, lon, ring):
    """Ray casting: is (lat, lon) inside a ring of [lon, lat] points?"""
    inside = False
    count = len(ring)
    if count < 3:
        return False
    j = count - 1
    for i in range(count):
        xi, yi = ring[i][0], ring[i][1]
        xj, yj = ring[j][0], ring[j][1]
        # Edge straddles the horizontal line through the point, and
        # the point is left of the edge's crossing x.
        if (yi > lat) != (yj > lat):
            crossing_x = xi + (lat - yi) * (xj - xi) / (yj - yi)
            if lon < crossing_x:
                inside = not inside
        j = i
    return inside


def point_in_multipolygon(lat, lon, multipolygon):
    """True when any polygon's outer ring contains the point.

    Holes are ignored on purpose: a hole would mean "not warned"
    inside it, and for warnings the safe error is to show it.
    """
    for polygon in multipolygon or []:
        if not polygon:
            continue
        if point_in_polygon(lat, lon, polygon[0]):
            return True
    return False


def parse_atom_related_link(feed_xml):
    """The 'related' link href at the head of the Atom feed.

    That link is the GeoJSON "issued" collection, and its URL
    changes every time the feed updates — always follow it fresh.
    """
    try:
        root = ET.fromstring(feed_xml)
    except ET.ParseError as exc:
        raise WarningsError("The warnings feed was not valid XML.") from exc
    for tag in (f"{{{_ATOM_NS}}}link", "link"):
        for link in root.findall(tag):
            if link.get("rel") == "related" and link.get("href"):
                return link.get("href")
    raise WarningsError("The warnings feed had no latest-warnings link.")


def parse_warnings(feature_collection, lat=PUDDINGTON_LAT, lon=PUDDINGTON_LON):
    """Features covering (lat, lon), mapped + sorted by level then date."""
    features = (feature_collection or {}).get("features") or []
    warnings = []
    for feature in features:
        if not isinstance(feature, dict):
            continue
        props = feature.get("properties") or {}
        geometry = feature.get("geometry") or {}
        if geometry.get("type") != "MultiPolygon":
            continue
        if not point_in_multipolygon(lat, lon, geometry.get("coordinates")):
            continue
        level = str(props.get("warningLevel") or "").upper()
        warnings.append(
            {
                "level": level,
                "types": [str(t) for t in (props.get("weatherType") or []) if t],
                "headline": (props.get("warningHeadline") or "").strip(),
                "valid_from": props.get("validFromDate"),
                "valid_to": props.get("validToDate"),
                "impact": props.get("warningImpact"),
                "likelihood": props.get("warningLikelihood"),
                "what_to_expect": [
                    str(item) for item in (props.get("whatToExpect") or []) if item
                ][:3],
                "further_details": (props.get("warningFurtherDetails") or "").strip(),
                "areas": [
                    str(area.get("regionName"))
                    for area in (props.get("affectedAreas") or [])
                    if isinstance(area, dict) and area.get("regionName")
                ],
                "warning_id": props.get("warningId"),
            }
        )
    warnings.sort(
        key=lambda w: (LEVEL_ORDER.get(w["level"], 9), w["valid_from"] or "")
    )
    return warnings


def _headers(api_key):
    # v1.0 reads x-api-key, DataHub v1.1 reads apikey; sending both
    # with the same value works for either signup route.
    return {"x-api-key": api_key, "apikey": api_key}


def _rss_covers_local(description):
    """True when an RSS item's listed areas include somewhere local."""
    text = (description or "").lower()
    if ":" not in text:
        return True  # no area list: show it rather than hide a warning
    areas_part = text.split(":", 1)[1].split("valid from")[0]
    if not areas_part.strip():
        return True
    return any(
        re.search(r"\b" + re.escape(area) + r"\b", areas_part)
        for area in _LOCAL_AREAS
    )


def _parse_rss_valid(description):
    """(valid_from, valid_to) ISO strings from 'valid from … to …'."""
    match = _RSS_VALID_RE.search(description or "")
    if not match:
        return None, None
    year = datetime.now(LONDON).year
    parsed = []
    for hhmm, day, mon in (
        (match.group(1), match.group(2), match.group(3)),
        (match.group(4), match.group(5), match.group(6)),
    ):
        try:
            parsed.append(
                datetime.strptime(f"{hhmm} {day} {mon} {year}", "%H%M %d %b %Y").replace(
                    tzinfo=LONDON
                )
            )
        except ValueError:
            return None, None
    valid_from, valid_to = parsed
    if valid_from < datetime.now(LONDON) - timedelta(days=60):
        valid_from = valid_from.replace(year=year + 1)
        valid_to = valid_to.replace(year=year + 1)
    return valid_from.isoformat(), valid_to.isoformat()


def _parse_rss_areas(description):
    """Area names from the '…: Cumbria, Lancashire valid from…' part."""
    text = description or ""
    if ":" not in text:
        return []
    areas_part = text.split(":", 1)[1].split("valid from")[0]
    return [a.strip() for a in areas_part.split(",") if a.strip()]


def fetch_rss_warnings():
    """North West warnings RSS (no key), local-area filtered (FP134)."""
    try:
        response = requests.get(NW_RSS_URL, timeout=15)
    except requests.RequestException:
        return {"status": "error", "error": "Could not reach the warnings feed."}
    if response.status_code != 200:
        return {"status": "error", "error": "The warnings feed refused the request."}
    try:
        root = ET.fromstring(response.text)
    except ET.ParseError:
        return {"status": "error", "error": "The warnings feed was not valid XML."}
    warnings = []
    for item in root.iter("item"):
        title = (item.findtext("title") or "").strip()
        description = (item.findtext("description") or "").strip()
        if not _rss_covers_local(description):
            continue
        level = "YELLOW"
        level_match = re.match(r"(red|amber|yellow)\b", title, re.IGNORECASE)
        if level_match:
            level = level_match.group(1).upper()
        valid_from, valid_to = _parse_rss_valid(description)
        warnings.append(
            {
                "level": level,
                "types": [t for t in _RSS_TYPES if t in title.lower()],
                "headline": description or title,
                "valid_from": valid_from,
                "valid_to": valid_to,
                "impact": None,
                "likelihood": None,
                "what_to_expect": [],
                "further_details": "",
                "areas": _parse_rss_areas(description),
                "warning_id": (item.findtext("guid") or "").strip() or None,
            }
        )
    warnings.sort(
        key=lambda w: (LEVEL_ORDER.get(w["level"], 9), w["valid_from"] or "")
    )
    return {"status": "ok", "warnings": warnings}


def _fetch_nswws(feed_url, api_key):
    """NSWWS chain: feed -> related link -> GeoJSON -> Puddington filter."""
    try:
        feed_response = requests.get(feed_url, headers=_headers(api_key), timeout=15)
    except requests.RequestException:
        return {"status": "error", "error": "Could not reach the warnings feed."}
    if feed_response.status_code == 403:
        return {"status": "error", "error": "The Met Office refused the warnings key."}
    if feed_response.status_code != 200:
        return {"status": "error", "error": "The warnings feed refused the request."}
    try:
        issued_url = parse_atom_related_link(feed_response.text)
    except WarningsError as exc:
        return {"status": "error", "error": str(exc)}
    try:
        geo_response = requests.get(issued_url, headers=_headers(api_key), timeout=15)
    except requests.RequestException:
        return {"status": "error", "error": "Could not reach the warnings data."}
    if geo_response.status_code != 200:
        return {"status": "error", "error": "The warnings data refused the request."}
    try:
        collection = geo_response.json()
    except ValueError:
        return {"status": "error", "error": "The warnings data was not valid JSON."}
    return {"status": "ok", "warnings": parse_warnings(collection)}


def fetch_warnings(feed_url, api_key):
    """NSWWS first (polygon-accurate); North West RSS fallback (FP134)."""
    if feed_url and api_key:
        result = _fetch_nswws(feed_url, api_key)
        if result.get("status") == "ok":
            return result
    return fetch_rss_warnings()


def get_warnings(feed_url, api_key):
    """Cached fetch (15 min). Errors are cached too, like travel."""
    now = time.time()
    if _WARNINGS_CACHE["data"] is not None and now - _WARNINGS_CACHE["fetched_at"] < WARNINGS_TTL:
        return _WARNINGS_CACHE["data"]
    result = fetch_warnings(feed_url, api_key)
    _WARNINGS_CACHE["data"] = result
    _WARNINGS_CACHE["fetched_at"] = now
    return result

