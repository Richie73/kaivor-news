"""
Kaivor Shopping Hub — price checks (FP125).

Generic price extraction from a product page: JSON-LD Product
offers first, then the og:price:amount / product:price:amount
meta tags. Only GBP prices are accepted. Anything else — a
bot wall, a page without structured data, a non-GBP price —
comes back as unavailable, and the stored price is left alone.
A failed check never invents a price.

Only items flagged checkable are ever fetched (see
shopping_store.py for why the Tapo triple and the Pixel deal
are not). Amazon and AliExpress block automated checks, so
their items are manual by design.
"""
from __future__ import annotations

import html as html_lib
import json
import re
from urllib.parse import urlparse

import requests

_USER_AGENT = (
    "Mozilla/5.0 (Linux; Android 14; Pixel 6a) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Mobile Safari/537.36"
)

_JSON_LD_RE = re.compile(
    r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
    re.IGNORECASE | re.DOTALL,
)
_META_PRICE_RE = re.compile(
    r'<meta[^>]+property=["\'](?:og:price:amount|product:price:amount)["\'][^>]+content=["\']([\d.]+)["\']',
    re.IGNORECASE,
)
_META_PRICE_RE_ALT = re.compile(
    r'<meta[^>]+content=["\']([\d.]+)["\'][^>]+property=["\'](?:og:price:amount|product:price:amount)["\']',
    re.IGNORECASE,
)
_OG_TITLE_RE = re.compile(
    r'<meta[^>]+property=["\']og:title["\'][^>]+content=["\']([^"\']+)["\']',
    re.IGNORECASE,
)
_OG_TITLE_RE_ALT = re.compile(
    r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:title["\']',
    re.IGNORECASE,
)
_TITLE_RE = re.compile(
    r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL
)

# FP140: hosts that block automated checks. A lookup on one of
# these never fetches the page — the caller is told to type the
# price in by hand. No proxies, no headless browsers, no evasion.
_MANUAL_DOMAINS = (
    "amazon.co.uk", "amazon.com", "amazon.de", "amazon.fr",
    "aliexpress.com", "aliexpress.us",
)

# FP140: shop display names for the hosts Richie tracks. Anything
# not listed falls back to its bare domain (www. stripped).
_STORE_BY_HOST = {
    "uk.ugreen.com": "UGREEN UK",
    "uk.esrtech.com": "ESR UK",
    "www.anker.com": "Anker",
    "anker.com": "Anker",
    "www.argos.co.uk": "Argos",
    "argos.co.uk": "Argos",
    "www.currys.co.uk": "Currys",
    "currys.co.uk": "Currys",
}


def _price_from_offers(offers):
    """A GBP price from a JSON-LD offers object, or None."""
    if isinstance(offers, list):
        for offer in offers:
            price = _price_from_offers(offer)
            if price is not None:
                return price
        return None
    if not isinstance(offers, dict):
        return None
    currency = offers.get("priceCurrency")
    if currency is not None and str(currency).upper() != "GBP":
        return None
    for key in ("price", "lowPrice"):
        value = offers.get(key)
        if value is None:
            continue
        try:
            price = float(str(value).replace(",", "").replace("£", ""))
        except ValueError:
            continue
        if price > 0:
            return price
    return None


def _price_from_json_ld(data):
    """Walk parsed JSON-LD looking for a Product's offers price."""
    if isinstance(data, list):
        for entry in data:
            price = _price_from_json_ld(entry)
            if price is not None:
                return price
        return None
    if not isinstance(data, dict):
        return None
    graph = data.get("@graph")
    if graph is not None:
        return _price_from_json_ld(graph)
    offers = data.get("offers")
    if offers is not None:
        price = _price_from_offers(offers)
        if price is not None:
            return price
    return None


def extract_price_from_html(html):
    """A GBP price from a product page's structured data, or None."""
    for block in _JSON_LD_RE.findall(html or ""):
        try:
            data = json.loads(block.strip())
        except (ValueError, TypeError):
            continue
        price = _price_from_json_ld(data)
        if price is not None:
            return price
    for pattern in (_META_PRICE_RE, _META_PRICE_RE_ALT):
        match = pattern.search(html or "")
        if match:
            try:
                price = float(match.group(1))
            except ValueError:
                continue
            if price > 0:
                return price
    return None


def check_price(url, timeout=15):
    """Fetch a product page and extract its GBP price.

    Returns {"status": "ok", "price": float} on success,
    {"status": "unavailable"} when the page loads but carries no
    usable price (including bot walls that return a 200 with no
    product data), and {"status": "error"} on a fetch failure.
    Only http(s) URLs are fetched.
    """
    if not isinstance(url, str) or not url.startswith(("http://", "https://")):
        return {"status": "error", "reason": "not a web address"}
    try:
        response = requests.get(
            url, timeout=timeout,
            headers={"User-Agent": _USER_AGENT, "Accept-Language": "en-GB"},
        )
    except requests.RequestException as exc:
        return {"status": "error", "reason": str(exc)[:120]}
    if response.status_code != 200:
        return {"status": "unavailable", "reason": f"HTTP {response.status_code}"}
    price = extract_price_from_html(response.text or "")
    if price is None:
        return {"status": "unavailable", "reason": "no price found on the page"}
    return {"status": "ok", "price": price}


def _clean_name(text):
    """Plain product name from a raw title: entities decoded,
    whitespace collapsed, capped at 200 chars."""
    if not isinstance(text, str):
        return None
    cleaned = html_lib.unescape(text)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if not cleaned:
        return None
    return cleaned[:200]


def _name_from_json_ld(data, product_only=True):
    """A Product node's name from parsed JSON-LD, or None.

    With product_only, only a node whose @type mentions Product
    counts — so a WebSite or BreadcrumbList name never wins over
    the product. A second pass with product_only=False takes any
    name at all.
    """
    if isinstance(data, list):
        for entry in data:
            name = _name_from_json_ld(entry, product_only)
            if name is not None:
                return name
        return None
    if not isinstance(data, dict):
        return None
    graph = data.get("@graph")
    if graph is not None:
        name = _name_from_json_ld(graph, product_only)
        if name is not None:
            return name
    name = data.get("name")
    if isinstance(name, str) and name.strip():
        types = data.get("@type")
        if isinstance(types, str):
            types = [types]
        if not product_only:
            return _clean_name(name)
        if isinstance(types, list) and any(
            "product" in str(item).lower() for item in types
        ):
            return _clean_name(name)
    return None


def extract_name_from_html(html):
    """A product name from a page's structured data, or None.

    JSON-LD Product name first, then the og:title meta tag, then
    the <title> element (with a trailing " | Shop" suffix cut).
    """
    for block in _JSON_LD_RE.findall(html or ""):
        try:
            data = json.loads(block.strip())
        except (ValueError, TypeError):
            continue
        name = _name_from_json_ld(data, product_only=True)
        if name is not None:
            return name
    for block in _JSON_LD_RE.findall(html or ""):
        try:
            data = json.loads(block.strip())
        except (ValueError, TypeError):
            continue
        name = _name_from_json_ld(data, product_only=False)
        if name is not None:
            return name
    for pattern in (_OG_TITLE_RE, _OG_TITLE_RE_ALT):
        match = pattern.search(html or "")
        if match:
            name = _clean_name(match.group(1))
            if name is not None:
                return name
    match = _TITLE_RE.search(html or "")
    if match:
        title = _clean_name(match.group(1))
        if title is not None:
            # "Product name | Shop" — keep the product half.
            return title.split(" | ")[0].strip() or title
    return None


def _is_manual_host(host):
    """True when a host is one of the shops that block automated
    checks (Amazon / AliExpress, any subdomain)."""
    host = (host or "").lower().strip()
    return any(host == domain or host.endswith("." + domain)
               for domain in _MANUAL_DOMAINS)


def _store_for_host(host):
    """Display name for a shop host, or its bare domain."""
    host = (host or "").lower().strip()
    if host in _STORE_BY_HOST:
        return _STORE_BY_HOST[host]
    if host.startswith("www."):
        host = host[4:]
    return host


def lookup_product(url, timeout=15):
    """Fetch a product page and extract its name, price and shop.

    Returns {"status": "ok", "name", "price", "store",
    "checkable"} on success — "name" may be None and "price" may
    be None when only one of them could be read; "checkable" is
    True only when a price was read, so an item with no readable
    price is stored manual. Returns {"status": "manual"} with a
    plain reason for Amazon/AliExpress hosts (the page is never
    fetched — no evasion, no proxies, no headless tricks),
    {"status": "unavailable"} when the page loads but carries no
    usable product details, and {"status": "error"} on a fetch
    failure. Only http(s) URLs are fetched, and a price is never
    invented.
    """
    if not isinstance(url, str) or not url.startswith(("http://", "https://")):
        return {"status": "error", "reason": "not a web address"}
    host = urlparse(url).hostname or ""
    if _is_manual_host(host):
        return {
            "status": "manual",
            "reason": "Amazon and AliExpress block automatic checks — "
                      "type the price in by hand.",
        }
    try:
        response = requests.get(
            url, timeout=timeout,
            headers={"User-Agent": _USER_AGENT, "Accept-Language": "en-GB"},
        )
    except requests.RequestException as exc:
        return {"status": "error", "reason": str(exc)[:120]}
    if response.status_code != 200:
        return {"status": "unavailable", "reason": f"HTTP {response.status_code}"}
    page = response.text or ""
    price = extract_price_from_html(page)
    name = extract_name_from_html(page)
    if price is None and name is None:
        return {
            "status": "unavailable",
            "reason": "no product details found on the page",
        }
    return {
        "status": "ok",
        "name": name,
        "price": price,
        "store": _store_for_host(host),
        "checkable": price is not None,
    }
