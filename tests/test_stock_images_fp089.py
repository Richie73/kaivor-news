"""FP089: stock photo fallback — Openverse images for imageless articles.

Server: stock_images.py derives keywords from the headline, fetches
one Openverse image (no API key), and caches per query. The
/api/stock_image route exposes it. A miss or failure is
success:false, never a 500.

Template: imageless cards render a placeholder div with the
headline; an IntersectionObserver fetches the photo when the card
scrolls into view and swaps it in with an "Illustrative photo"
caption + credit. Saving a card carries the flag and credit through
articleFromCard and normalise_article, so the Saved view shows the
same marking.
"""
from pathlib import Path
from unittest.mock import patch

import pytest

import main
import stock_images
from news_store import normalise_article

TEMPLATE = Path(__file__).resolve().parents[1] / "templates" / "index.html"

OPENVERSE_PAYLOAD = {
    "result_count": 1,
    "results": [{
        "url": "https://images.example.com/stadium.jpg",
        "title": "A football stadium",
        "creator": "Jane Doe",
        "license": "by",
        "license_version": "2.0",
        "foreign_landing_url": "https://example.com/stadium",
    }],
}


class FakeResponse:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = payload if payload is not None else {}

    def json(self):
        return self._payload


@pytest.fixture(autouse=True)
def clear_stock_cache():
    stock_images._cache.clear()
    yield
    stock_images._cache.clear()


def template_text():
    return TEMPLATE.read_text(encoding="utf-8")


# --- keywords -------------------------------------------------------

def test_keywords_from_headline():
    assert stock_images.keywords_from_headline(
        "The new football stadium opens after long delays"
    ) == ["new", "football", "stadium", "opens", "long", "delays"]
    assert stock_images.keywords_from_headline(
        "Chelsea beat Manchester City in the cup final"
    ) == ["Chelsea", "beat", "Manchester", "City", "cup", "final"]
    # "new" stays: dropping it would break New Zealand / New York.
    assert stock_images.keywords_from_headline(
        "Wales fans ecstatic after win over New Zealand"
    ) == ["Wales", "fans", "ecstatic", "win", "New", "Zealand"]
    # Two-letter words count (FP089.3): AI, UK, US and TV are
    # distinctive; the two-letter junk is in _STOPWORDS.
    assert stock_images.keywords_from_headline(
        "AI beats humans at chess"
    ) == ["AI", "beats", "humans", "chess"]


def test_keywords_two_letter_allowlist():
    # FP089.4: most two-letter words are ambiguous ("AD" is an
    # Athletic Director in a headline and an advertisement in a
    # photo tag; "PM" is a Prime Minister or an afternoon), so
    # only the six unambiguous ones survive as keywords.
    assert stock_images.keywords_from_headline(
        "AD says Utah coach stays"
    ) == ["Utah", "coach", "stays"]
    assert stock_images.keywords_from_headline(
        "PM meets EU leaders in Brussels"
    ) == ["meets", "EU", "leaders", "Brussels"]


def test_distinctive_words_drops_generic():
    # The two FP089.2 live-check failures: the generic words drove
    # both the fetch and the match, so they are dropped entirely.
    assert stock_images._distinctive_words(
        stock_images.keywords_from_headline(
            "NHL Tonight: What to watch in Sunday's five showdowns"
        )
    ) == ["NHL", "showdowns"]
    assert stock_images._distinctive_words(
        stock_images.keywords_from_headline(
            "Fanttik's S1 Pro electric screwdriver is $40 off in "
            "the run-up to Black Friday"
        )
    ) == ["Fanttik's", "electric", "screwdriver"]


def test_keywords_empty_headline():
    assert stock_images.keywords_from_headline("") == []
    assert stock_images.keywords_from_headline("The a an of to") == []
    assert stock_images.get_stock_image("The a an of to") is None


# --- candidate queries (FP089.1) ------------------------------------

def test_candidate_queries_wales_headline():
    words = stock_images._distinctive_words(
        stock_images.keywords_from_headline(
            "'We've waited 73 years to be here' - Wales fans ecstatic "
            "after win over New Zealand"
        )
    )
    # The single word is the longest word ("ecstatic") — a junk
    # last resort, but the relevance gate rejects its results, and
    # the proper-noun query hits first in practice. FP133 adds the
    # two-word fallback ("ecstatic Zealand") between them — junk
    # too, but it returns nothing on Openverse, so the chain just
    # moves on to the single word.
    assert stock_images._candidate_queries(words) == [
        "We've waited Wales fans ecstatic",
        "Wales New Zealand",
        "ecstatic Zealand",
        "ecstatic",
    ]


def test_candidate_queries_prefer_acronym():
    # An all-caps acronym is the most distinctive word in a
    # headline, so it is the single-word fallback.
    words = stock_images._distinctive_words(
        stock_images.keywords_from_headline(
            "NHL Tonight: What to watch in Sunday's five showdowns"
        )
    )
    assert stock_images._candidate_queries(words) == [
        "NHL showdowns",
        "NHL",
    ]
    # Without an acronym the longest word wins — "screwdriver"
    # beats the niche brand name "Fanttik's".
    words = stock_images._distinctive_words(
        stock_images.keywords_from_headline(
            "Fanttik's S1 Pro electric screwdriver is $40 off in "
            "the run-up to Black Friday"
        )
    )
    assert stock_images._candidate_queries(words) == [
        "Fanttik's electric screwdriver",
        "Fanttik's",
        "screwdriver Fanttik's",
        "screwdriver",
    ]


def test_candidate_queries_no_proper_nouns():
    words = stock_images._distinctive_words(
        stock_images.keywords_from_headline(
            "rain expected across the country tomorrow"
        )
    )
    assert stock_images._candidate_queries(words) == [
        "rain expected across country",
        "expected country",
        "expected",
    ]


def test_candidate_queries_single_word():
    assert stock_images._candidate_queries(["Rain"]) == ["Rain"]
    assert stock_images._candidate_queries([]) == []


def test_get_stock_image_falls_back_to_shorter_query():
    calls = []

    def fake_page(query, page=1):
        calls.append((query, page))
        if query == "We've waited Wales fans ecstatic":
            return []
        return [{"url": "https://images.example.com/wales.jpg",
                 "credit": "Jane · CC0",
                 "words": {"wales", "new", "zealand", "fans"}}]

    with patch.object(stock_images, "_fetch_openverse_page",
                      side_effect=fake_page):
        result = stock_images.get_stock_image(
            "'We've waited 73 years to be here' - Wales fans ecstatic "
            "after win over New Zealand"
        )
    assert result["url"] == "https://images.example.com/wales.jpg"
    assert result["query"] == "Wales New Zealand"
    assert calls == [("We've waited Wales fans ecstatic", 1),
                     ("Wales New Zealand", 1)]
    # Second call for the same headline costs no new lookup.
    with patch.object(stock_images, "_fetch_openverse_page",
                      side_effect=fake_page):
        assert stock_images.get_stock_image(
            "'We've waited 73 years to be here' - Wales fans ecstatic "
            "after win over New Zealand"
        )["url"] == "https://images.example.com/wales.jpg"
    assert len(calls) == 2


def test_get_stock_image_all_fail_then_cached():
    with patch.object(stock_images, "_fetch_openverse_page",
                      return_value=[]) as fetch:
        assert stock_images.get_stock_image(
            "Zxqwv jklmnop qrstuv wxyzab cdefgh"
        ) is None
        # Full query + the lone capitalised word + the two-word
        # fallback (FP133) + the longest word (FP089.3: the
        # single-word fallback is the longest word, not the longest
        # proper noun, so it is tried too).
        assert fetch.call_count == 4
        assert stock_images.get_stock_image(
            "Zxqwv jklmnop qrstuv wxyzab cdefgh"
        ) is None
        assert fetch.call_count == 4


# --- fetch + cache --------------------------------------------------

def test_fetch_returns_first_result_with_credit():
    with patch.object(stock_images.requests, "get",
                      return_value=FakeResponse(200, OPENVERSE_PAYLOAD)) as get:
        result = stock_images.get_stock_image("football stadium opens")
    assert result == {"url": "https://images.example.com/stadium.jpg",
                      "credit": "Jane Doe · CC BY 2.0",
                      "query": "football stadium opens"}
    assert get.call_count == 1
    _, kwargs = get.call_args
    assert kwargs["params"]["license_type"] == "commercial"
    assert kwargs["params"]["page_size"] == 20


def test_fetch_no_results_returns_none():
    with patch.object(stock_images.requests, "get",
                      return_value=FakeResponse(200, {"results": []})):
        assert stock_images.get_stock_image("football stadium") is None


def test_fetch_http_error_returns_none():
    with patch.object(stock_images.requests, "get",
                      return_value=FakeResponse(500, {})):
        assert stock_images.get_stock_image("football stadium") is None


def test_fetch_exception_returns_none():
    with patch.object(stock_images.requests, "get",
                      side_effect=RuntimeError("boom")):
        assert stock_images.get_stock_image("football stadium") is None


def test_cache_hit_skips_second_fetch():
    with patch.object(stock_images.requests, "get",
                      return_value=FakeResponse(200, OPENVERSE_PAYLOAD)) as get:
        first = stock_images.get_stock_image("football stadium opens")
        second = stock_images.get_stock_image("Football stadium opens!")
    # FP130: the same photo from the shared pool, one fetch. The
    # "query" string keeps each headline's own casing, so compare
    # the photo, not the whole dict.
    assert first["url"] == second["url"]
    assert first["credit"] == second["credit"]
    assert get.call_count == 1


def test_failure_is_retried_after_ttl():
    with patch.object(stock_images.requests, "get",
                      return_value=FakeResponse(200, {"results": []})) as get:
        assert stock_images.get_stock_image("football stadium") is None
        assert stock_images.get_stock_image("football stadium") is None
        # FP089.1: the first call tries both candidates ("football
        # stadium", then "football"); the repeat call is cached.
        assert get.call_count == 2
    with patch.object(stock_images.time, "time",
                      return_value=stock_images.time.time() + 61):
        with patch.object(stock_images.requests, "get",
                          return_value=FakeResponse(200, OPENVERSE_PAYLOAD)) as get:
            assert stock_images.get_stock_image("football stadium") is not None
            assert get.call_count == 1


def test_cache_evicts_oldest(monkeypatch):
    monkeypatch.setattr(stock_images, "_STOCK_CACHE_MAX_ENTRIES", 2)
    stock_images._cache_put("one", {"url": "a"})
    stock_images._cache_put("two", {"url": "b"})
    stock_images._cache_put("three", {"url": "c"})
    assert "one" not in stock_images._cache
    assert "two" in stock_images._cache
    assert "three" in stock_images._cache


def test_credit_for_variants():
    assert stock_images._credit_for(
        {"creator": "", "license": "cc0", "license_version": ""}) == "CC0"
    assert stock_images._credit_for(
        {"creator": "Jane", "license": "", "license_version": ""}) == "Jane"
    assert stock_images._credit_for(
        {"creator": "", "license": "", "license_version": ""}) == ""


# --- relevance scoring (FP089.2) ------------------------------------

# Real Openverse results from the live check on 15 Nov 2026, trimmed
# to the fields the scorer reads.
BULLDOG_ITEM = {
    "url": "https://images.example.com/bulldog.jpg",
    "title": "'Who said Kaiser' patriotic photograph World War I",
    "creator": "Archives New Zealand",
    "license": "by",
    "license_version": "2.0",
    "tags": [{"name": "archives"}, {"name": "archivesnewzealand"},
             {"name": "bulldog"}, {"name": "dogs"},
             {"name": "history"}, {"name": "newzealand"}],
}

BINGO_ITEM = {
    "url": "https://images.example.com/bingo.jpg",
    "title": "Football Commentator Bingo Card",
    "creator": "Bingo Fan",
    "license": "by",
    "license_version": "2.0",
    # FP132: the "lions" tag is load-bearing — a topical word
    # alone no longer passes, so the card needs a keyword
    # match too (it is a Lions bingo card for this game).
    "tags": [{"name": "49ers"}, {"name": "ball"}, {"name": "lions"}],
}

JET_ITEM = {
    "url": "https://images.example.com/jet.jpg",
    "title": "Lockheed Martin F-35A 'Lightning II'",
    "creator": "aeroman3",
    "license": "pdm",
    "license_version": "1.0",
    "tags": [{"name": "bellfortworthallianceairshow"},
             {"name": "fortworth"}, {"name": "texas"},
             {"name": "unitedstates"}],
}


def test_score_rejects_bulldog_picks_bingo_card():
    # The exact mismatch from Richie's screenshot, 15 Nov 2026: the
    # bulldog photo must lose to the football bingo card.
    payload = {"result_count": 2, "results": [BULLDOG_ITEM, BINGO_ITEM]}
    with patch.object(stock_images.requests, "get",
                      return_value=FakeResponse(200, payload)):
        result = stock_images.get_stock_image(
            "Follow live: Lions, Patriots face off in Munich", "Sport")
    assert result["url"] == "https://images.example.com/bingo.jpg"
    assert result["credit"] == "Bingo Fan · CC BY 2.0"


def test_score_rejects_jet_for_texas_headline():
    # The other screenshot mismatch: one keyword ("texas") and no
    # sport word is not enough for a Sport story — no photo beats
    # a fighter jet on a college football story. Four Openverse
    # calls: the full query, the proper nouns, the two-word
    # fallback (FP133) and the single word.
    payload = {"result_count": 1, "results": [JET_ITEM]}
    with patch.object(stock_images.requests, "get",
                      return_value=FakeResponse(200, payload)) as get:
        assert stock_images.get_stock_image(
            "CFP top 12 projection: Flawed Texas finding a way",
            "Sport") is None
        assert get.call_count == 4


def test_score_picks_a_passing_result_deterministically():
    # FP130: the pick is a stable hash of the headline among the
    # passing candidates, not always the top scorer — that is what
    # stops 30 AI stories sharing one photo. Both passing photos
    # are valid picks; the same headline must always get the same
    # one.
    low = {"url": "https://images.example.com/low.jpg",
           "title": "Rugby stadium in Cardiff", "creator": "",
           "license": "cc0", "license_version": "",
           "tags": [{"name": "rugby"}, {"name": "stadium"}]}
    high = {"url": "https://images.example.com/high.jpg",
            "title": "Wales rugby team celebrate in New Zealand",
            "creator": "", "license": "cc0", "license_version": "",
            "tags": [{"name": "wales"}, {"name": "rugby"}]}
    payload = {"result_count": 2, "results": [low, high]}
    with patch.object(stock_images.requests, "get",
                      return_value=FakeResponse(200, payload)):
        first = stock_images.get_stock_image(
            "Wales fans ecstatic after win over New Zealand", "Sport")
        second = stock_images.get_stock_image(
            "Wales fans ecstatic after win over New Zealand", "Sport")
    assert first["url"] in {"https://images.example.com/low.jpg",
                            "https://images.example.com/high.jpg"}
    assert first == second


def test_score_word_boundaries():
    # "patriots" must not match a photo titled "patriotic" — that
    # substring slip is how the bulldog got through.
    assert stock_images._keyword_matches(
        {"patriotic", "photo"}, ["Patriots"]) == set()
    # A trailing "s" is forgiven either way.
    assert stock_images._keyword_matches(
        {"lion", "egyptian"}, ["Lions"]) == {"lions"}
    assert stock_images._keyword_matches(
        {"lions", "den"}, ["lion"]) == {"lion"}
    assert stock_images._image_passes(
        BULLDOG_ITEM, ["Lions", "Patriots"], "Sport") is False


def test_score_ungated_category_needs_one_keyword():
    # Culture is the one ungated category left (World and UK joined
    # the gated set in FP134b after a Spain politics story got a
    # bikini beach photo on "spain" alone).
    item = {"url": "https://images.example.com/rain.jpg",
            "title": "Rain over the hills", "creator": "",
            "license": "cc0", "license_version": "",
            "tags": [{"name": "rain"}, {"name": "weather"}]}
    payload = {"result_count": 1, "results": [item]}
    with patch.object(stock_images.requests, "get",
                      return_value=FakeResponse(200, payload)):
        result = stock_images.get_stock_image(
            "Rain expected across the country tomorrow", "Culture")
    assert result["url"] == "https://images.example.com/rain.jpg"


CARTOON_ITEM = {
    "url": "https://images.example.com/cartoon.jpg",
    "title": "What are you watching tonight: Sunday show, NFL or "
             "#Emmys? #Glade",
    "creator": "David Armano",
    "license": "by",
    "license_version": "2.0",
    "tags": [{"name": "instagramapp"}, {"name": "iphoneography"},
             {"name": "square"}, {"name": "business"}],
}


def test_score_rejects_cartoon_for_nhl_headline():
    # The second FP089.2 live-check failure: the cartoon's title
    # mentions "NFL" as one TV option among several, and the
    # headline's generic words ("tonight", "sunday") used to match
    # it. With distinctive words only, "NHL" and "showdowns" match
    # nothing and a bare acronym is not enough on its own.
    payload = {"result_count": 1, "results": [CARTOON_ITEM]}
    with patch.object(stock_images.requests, "get",
                      return_value=FakeResponse(200, payload)) as get:
        assert stock_images.get_stock_image(
            "NHL Tonight: What to watch in Sunday's five showdowns",
            "Sport") is None
        assert get.call_count == 2


def test_score_acronym_with_keyword_passes():
    # FP132: an acronym category match plus a keyword match is
    # a real match only when a SECOND word matches too — a
    # photo tagged "nfl" for a story that says "NFL" is one
    # word of evidence, so the item needs a team tag as well.
    item = {"url": "https://images.example.com/nfl.jpg",
            "title": "NFL logo", "creator": "",
            "license": "cc0", "license_version": "",
            "tags": [{"name": "nfl"}, {"name": "patriots"}]}
    assert stock_images._image_passes(
        item, ["NFL", "Patriots", "Lions"], "Sport") is True


def test_score_acronym_alone_fails():
    # ... but the same photo for a story that never says "NFL"
    # proves nothing — the acronym is a tangential mention.
    item = {"url": "https://images.example.com/nfl.jpg",
            "title": "NFL logo", "creator": "",
            "license": "cc0", "license_version": "",
            "tags": [{"name": "nfl"}]}
    assert stock_images._image_passes(
        item, ["Patriots", "Lions", "Munich"], "Sport") is False


MURAL_ITEM = {
    "url": "https://images.example.com/mural.jpg",
    "title": "Levi's Ad, Utah",
    "creator": "joguldi",
    "license": "by",
    "license_version": "2.0",
    "tags": [{"name": "landscape"}],
}

TORCH_ITEM = {
    "url": "https://images.example.com/torch.jpg",
    "title": "Olympic Torch, Provo, Utah, 2002 Winter Olympics",
    "creator": "Ken Lund",
    "license": "by",
    "license_version": "2.0",
    "tags": [{"name": "2002"}, {"name": "2002olympics"},
             {"name": "olympics"}, {"name": "olympictorch"},
             {"name": "provo"}, {"name": "torch"},
             {"name": "utah"}],
}


def test_score_rejects_mural_picks_torch():
    # The one FP089.3 live-check failure: the mural is titled
    # "Levi's Ad, Utah" — "ad" (advertisement) plus "utah" gave it
    # two keyword hits for a Utah football story, where "AD" meant
    # Athletic Director. With "AD" dropped, the mural has one
    # keyword and no sport word, so it fails, and the Olympic
    # torch photo (keyword "utah" plus category word "olympic")
    # wins instead.
    payload = {"result_count": 2, "results": [MURAL_ITEM, TORCH_ITEM]}
    with patch.object(stock_images.requests, "get",
                      return_value=FakeResponse(200, payload)):
        result = stock_images.get_stock_image(
            "Coaches under pressure, fiery AD statements and Utah "
            "comes up clutch in Week 11", "Sport")
    assert result["url"] == "https://images.example.com/torch.jpg"


def test_route_passes_category():
    with patch.object(main, "get_stock_image",
                      return_value={"url": "https://images.example.com/x.jpg",
                                    "credit": "", "query": "q"}) as get_image:
        res = main.app.test_client().get(
            "/api/stock_image",
            query_string={"q": "Lions Patriots", "category": "Sport"})
    assert res.status_code == 200
    get_image.assert_called_once_with("Lions Patriots", "Sport", 0, strong=True)  # FP166


def test_template_passes_category_to_stock_endpoint():
    html = template_text()
    assert "'&category=' + encodeURIComponent(category)" in html
    assert "card.dataset.category" in html


# --- route ----------------------------------------------------------

def test_route_returns_image():
    with patch.object(main, "get_stock_image",
                      return_value={"url": "https://images.example.com/x.jpg",
                                    "credit": "Jane · CC0",
                                    "query": "football stadium"}):
        res = main.app.test_client().get(
            "/api/stock_image", query_string={"q": "football stadium"})
    assert res.status_code == 200
    assert res.get_json() == {"success": True,
                              "image_url": "https://images.example.com/x.jpg",
                              "credit": "Jane · CC0",
                              "query": "football stadium"}


def test_route_missing_headline_is_400():
    res = main.app.test_client().get("/api/stock_image")
    assert res.status_code == 400
    assert res.get_json()["success"] is False


def test_route_no_result_is_success_false():
    with patch.object(main, "get_stock_image", return_value=None):
        res = main.app.test_client().get(
            "/api/stock_image", query_string={"q": "football stadium"})
    assert res.status_code == 200
    assert res.get_json() == {"success": False, "fallback": "category"}  # FP167


# --- normalise_article ----------------------------------------------

def test_normalise_keeps_illustrative_fields():
    item = normalise_article({
        "title": "T", "link": "https://example.com/t",
        "image_url": "https://images.example.com/x.jpg",
        "image_illustrative": True, "image_credit": "Jane · CC0",
    })
    assert item["image_illustrative"] is True
    assert item["image_credit"] == "Jane · CC0"
    plain = normalise_article({"title": "T", "link": "https://example.com/t"})
    assert plain["image_illustrative"] is False
    assert plain["image_credit"] == ""


def test_normalise_drops_null_description():
    # FP089.1: some feeds carry the literal text "null"/"None" for a
    # missing summary (seen on ESPN live-blog entries, 15 Nov 2026).
    assert normalise_article(
        {"title": "T", "description": "null"})["description"] == ""
    assert normalise_article(
        {"title": "T", "description": "None"})["description"] == ""
    assert normalise_article(
        {"title": "T", "description": "Real summary"})["description"] == (
        "Real summary")


# --- template --------------------------------------------------------

def test_placeholder_in_jinja_card():
    html = template_text()
    # FP128: puzzle cards get no placeholder (no stock photos for
    # puzzles) — the elif guard replaces the plain else.
    assert '{% elif article.category != \'Puzzles\' %}<div class="card-image card-image-placeholder skeleton" data-stock-headline="{{ article.title }}" data-article-url="{{ article.link }}"></div>{% endif %}' in html  # FP165
    assert ".card-image-placeholder { cursor:default; }" in html
    assert ".stock-credit { font-size:var(--text-xs); color:var(--faint); margin:-4px 0 8px; }" in html


def test_observer_and_loader():
    html = template_text()
    assert "const stockPhotoObserver = ('IntersectionObserver' in window) ? new IntersectionObserver" in html
    assert "function observeStockPlaceholders(root = document) {" in html
    assert "async function loadStockPhoto(placeholder) {" in html
    assert "const res = await fetch('/api/article_image?q=' + encodeURIComponent(headline)" in html  # FP165
    assert "caption.textContent = 'Illustrative photo'" in html  # FP165
    assert "card.dataset.imageIllustrative = '1';" in html
    assert "if (data.credit) card.dataset.imageCredit = data.credit;" in html


def test_saved_render_carries_illustrative_marking():
    html = template_text()
    assert "<div class=\"stock-credit\">Illustrative photo${article.image_credit ? ' · ' + escapeHtml(article.image_credit) : ''}</div>" in html
    assert '<div class="card-image card-image-placeholder skeleton" data-stock-headline="${escapeAttr(article.title)}" data-article-url="${escapeAttr(article.link || \'\')}"></div>' in html  # FP165


def test_article_from_card_reads_illustrative_flags():
    html = template_text()
    assert "image_illustrative: card.dataset.imageIllustrative === '1'," in html
    assert "image_credit: card.dataset.imageCredit || ''," in html


def test_observe_called_after_renders():
    html = template_text()
    assert html.count("observeStockPlaceholders();") == 1
    assert "observeStockPlaceholders(container);" in html
