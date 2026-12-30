"""FP202: Investing News relevance (28 Dec screenshot garbage:
Pan American Silver tagged on panel/anime stories, Amazon deal,
Samsung firmware, raw ISO dates)."""
import datetime, pathlib, sys
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import investing_store as inv

MAIN = (ROOT / "main.py").read_text()
SW = (ROOT / "static/service-worker.js").read_text()
TPL = (ROOT / "templates/investing.html").read_text()

def test_screenshot_garbage_rejected():
    # "Pan" substring matched panel/Japanese under old matcher
    assert not inv.match_company_news(
        "Samsung Display unveils an insanely fast 560Hz "
        "24.5-inch QD-OLED gaming monitor panel",
        "PAAS", "Pan American Silver", "SamMobile")
    assert not inv.match_company_news(
        "Popularity of Japanese anime and manga surges "
        "among British teenagers",
        "PAAS", "Pan American Silver", "The Guardian")
    # deals source excluded entirely
    assert not inv.match_company_news(
        "30% Off On Amazon Haul (Trending Picks) Including "
        "4 x 240W INIU 2m Cables",
        "AMZN", "Amazon", "HotUKDeals")
    # firmware post excluded even though Samsung named
    assert not inv.match_company_news(
        "Samsung Galaxy S23 Plus (SM-S916B) firmware",
        "005930", "Samsung Electronics", "SamMobile")

def test_genuine_headlines_accepted():
    assert inv.match_company_news(
        "Nvidia shares jump as data-centre demand beats "
        "forecasts", "NVDA", "Nvidia", "BBC News")
    assert inv.match_company_news(
        "Alphabet cloud revenue doubles in latest quarter",
        "GOOGL", "Alphabet", "The Guardian")
    assert inv.match_company_news(
        "Pan American Silver raises production guidance",
        "PAAS", "Pan American Silver", "Reuters")
    assert inv.match_company_news(
        "SpaceX (SPCX) closes higher after lock-up ends",
        "SPCX", "SpaceX", "Reuters")

def test_mention_not_subject_and_generic_words():
    # company buried at end = passing mention, not subject
    assert not inv.match_company_news(
        "Chip stocks rally across Asia as investors pile "
        "into suppliers linked to Nvidia",
        "NVDA", "Nvidia", "Reuters")
    # generic words alone never match
    assert not inv.match_company_news(
        "Silver prices hit record high",
        "PAAS", "Pan American Silver", "BBC News")
    assert not inv.match_company_news(
        "Gold miners rally", "B", "Barrick Mining", "BBC")

def test_human_dates():
    tz = datetime.timezone.utc
    now = datetime.datetime(2026, 12, 28, 8, 0, tzinfo=tz).timestamp()
    t = datetime.datetime(2026, 12, 28, 7, 19, tzinfo=tz).timestamp()
    assert inv.human_news_date(t, now) == "Today 07:19"
    t = datetime.datetime(2026, 12, 27, 21, 4, tzinfo=tz).timestamp()
    assert inv.human_news_date(t, now) == "Yesterday 21:04"
    t = datetime.datetime(2026, 12, 24, 15, 0, tzinfo=tz).timestamp()
    assert inv.human_news_date(t, now) == "24 Dec"
    assert inv.human_news_date(0, now) == ""
    assert inv.human_news_date("junk", now) == ""

def test_route_uses_matcher_and_human_dates():
    assert "match_company_news(" in MAIN
    assert "name.split()[0]" not in MAIN
    assert "human_news_date(" in MAIN
    assert "fp230-v1" in SW
    assert "FP202" in TPL
