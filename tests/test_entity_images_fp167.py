"""FP167: Wikipedia entity lead images + category tiles.

Richie disliked the FP166 publisher-branding tiles. Chain now:
feed image -> publisher og:image -> Wikipedia lead image of the
headline's main named entity (exact-title match only) ->
strong/strict stock -> category illustration tile. Sampled
19 Dec 2026 on 80 live blocked-publisher headlines: entity
33/80 relevant hits, strict stock 1/16.
"""
from pathlib import Path
from unittest.mock import patch

import entity_images
import main
from entity_images import entity_candidates, get_entity_image

ROOT = Path(__file__).resolve().parents[1]


class FakeResponse:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code

    def json(self):
        return self._payload


def fake_wiki(pages, redirects=None, credit_meta=None):
    def get(url, params=None, headers=None, timeout=None):
        assert "KaivorNews" in headers["User-Agent"]
        if params.get("prop") == "imageinfo":
            return FakeResponse({"query": {"pages": {"1": {
                "imageinfo": [{"extmetadata": credit_meta or {}}]}}}})
        return FakeResponse({"query": {
            "pages": {str(i): page for i, page in enumerate(pages)},
            "redirects": redirects or [],
        }})
    return get


def page(title, thumb="https://thumb.wikimedia.org/x.jpg",
         pageimage="X.jpg", **extra):
    out = {"title": title, "pageimage": pageimage,
           "thumbnail": {"source": thumb}}
    out.update(extra)
    return out


def test_candidates_quoted_names_and_surnames():
    assert entity_candidates(
        "Tidings from ‘A Christmas Carol’ for the IPO market"
    )[0] == "A Christmas Carol"
    cands = entity_candidates(
        "Trump holds meeting with feuding cabinet members "
        "Lutnick and Bessent")
    assert "Lutnick" in cands and "Trump" in cands
    assert entity_candidates(
        "FT People of the Year: Dario and Daniela Amodei"
    )[:2] == ["Dario Amodei", "Daniela Amodei"] or \
        "Dario Amodei" in entity_candidates(
            "FT People of the Year: Dario and Daniela Amodei")
    # Generic furniture never becomes a candidate.
    assert "Trustee" not in entity_candidates(
        "First Brands’ Trustee Objects to Weil’s $165 Million Fees")
    assert entity_candidates("Could Christmas toys beat the market?") == []


def test_exact_title_accepted_with_credit():
    get = fake_wiki(
        [page("Gabriel Attal")],
        credit_meta={
            "Artist": {"value": "<a href='#'>Jane Doe</a>"},
            "LicenseShortName": {"value": "CC BY 4.0"},
        })
    result = get_entity_image(
        "Gabriel Attal takes aim at French pensioners",
        session_get=get)
    assert result["entity"] == "Gabriel Attal"
    assert result["credit"] == "Wikimedia Commons · Jane Doe · CC BY 4.0"


def test_surname_redirect_accepted_other_redirect_rejected():
    get = fake_wiki(
        [page("Howard Lutnick")],
        redirects=[{"from": "Lutnick", "to": "Howard Lutnick"}])
    result = get_entity_image(
        "Lutnick lays blame elsewhere", session_get=get)
    assert result["entity"] == "Howard Lutnick"

    entity_images._cache.clear()
    get = fake_wiki(
        [page("Brand management")],
        redirects=[{"from": "First Brands", "to": "Brand management"}])
    assert get_entity_image(
        "First Brands’ Trustee Objects to fees",
        session_get=get) is None


def test_disambiguation_flag_and_logo_rejected():
    for bad in (
            page("Burnham", pageprops={"disambiguation": ""}),
            page("Russia", pageimage="Flag_of_Russia.svg"),
            page("Nvidia", pageimage="Nvidia_logo.svg"),
            page("China", pageimage="Flag_of_China.svg.png")):
        entity_images._cache.clear()
        headline = bad["title"] + " in the news today"
        assert get_entity_image(
            headline, session_get=fake_wiki([bad])) is None


def test_endpoint_entity_between_publisher_and_stock():
    client = main.app.test_client()
    entity = {"url": "https://thumb.wikimedia.org/attal.jpg",
              "entity": "Gabriel Attal",
              "credit": "Wikimedia Commons · Jane Doe · CC BY 4.0"}
    with patch.object(main, "get_publisher_image", return_value=None), \
            patch.object(main, "get_entity_image", return_value=entity), \
            patch.object(main, "get_stock_image",
                         side_effect=AssertionError("stock not reached")):
        data = client.get(
            "/api/article_image?q=Gabriel%20Attal%20takes%20aim"
            "&category=World&source=Financial%20Times"
            "&url=https://www.ft.com/content/x").get_json()
    assert data["source"] == "wikimedia"
    assert data["illustrative"] is True
    assert data["credit"].startswith("Wikimedia Commons")

    # Duplicate rotation (attempt > 0) skips the entity step so
    # the same photo never repeats on the page.
    with patch.object(main, "get_publisher_image", return_value=None), \
            patch.object(main, "get_entity_image",
                         side_effect=AssertionError("entity skipped")), \
            patch.object(main, "get_stock_image", return_value=None):
        data = client.get(
            "/api/article_image?q=Gabriel%20Attal%20takes%20aim"
            "&category=World&attempt=1&stock_only=1").get_json()
    assert data == {"success": False, "fallback": "category"}


def test_no_spoofed_ua_in_entity_module():
    src = (ROOT / "entity_images.py").read_text(encoding="utf-8")
    assert "KaivorNews/1.0" in src
    for bot in ("Twitterbot", "facebookexternalhit", "Slackbot"):
        assert bot not in src
