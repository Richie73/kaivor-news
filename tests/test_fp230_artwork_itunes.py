import pathlib, sys
ROOT=pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import podcasts as P

def test_http_is_not_real_and_upgrades():
    assert not P.real_artwork("http://www.dancarlin.com/graphics/DC_HH_iTunes.jpg")
    assert not P.real_artwork(P.monogram_artwork("Dan Carlin"))
    assert P.real_artwork("https://is1-ssl.mzstatic.com/x.jpg")
    item={"title":"Dan Carlin's Hardcore History","artwork":"http://www.dancarlin.com/graphics/DC_HH_iTunes.jpg"}
    assert P.ensure_artwork(item)
    assert item["artwork"].startswith("https://www.dancarlin.com/")

class Resp:
    def __init__(self,results): self._r=results
    def raise_for_status(self): pass
    def json(self): return {"results":self._r}

def getter_factory(results):
    return lambda url,params: Resp(results)

def test_itunes_match_by_feed_then_title():
    P._ITUNES_ART_CACHE.clear()
    results=[
      {"collectionName":"Grounded with Louis Theroux","feedUrl":"https://podcasts.files.bbci.co.uk/p089sfrz.rss","artworkUrl600":"https://is1-ssl.mzstatic.com/grounded.jpg"},
      {"collectionName":"Dan Carlin's Hardcore History: Addendum","feedUrl":"https://rss.libsyn.com/x.xml","artworkUrl600":"https://is1-ssl.mzstatic.com/addendum.jpg"},
      {"collectionName":"Dan Carlin's Hardcore History","feedUrl":"https://feeds.feedburner.com/dancarlin/history?format=xml","artworkUrl600":"https://is1-ssl.mzstatic.com/carlin.jpg"}]
    g=getter_factory(results)
    assert P.itunes_artwork("Grounded with Louis Theroux","https://podcasts.files.bbci.co.uk/p089sfrz.rss",getter=g).endswith("grounded.jpg")
    assert P.itunes_artwork("Dan Carlin's Hardcore History","https://feeds.feedburner.com/dancarlin/history?format=xml",getter=g).endswith("carlin.jpg")
    # no fuzzy steal
    assert P.itunes_artwork("Nonexistent Show XYZ","https://example.com/f.xml",getter=g)==""

def test_backfill_replaces_http_and_monogram():
    P._ITUNES_ART_CACHE.clear()
    results=[{"collectionName":"Dan Carlin's Hardcore History","feedUrl":"https://feeds.feedburner.com/dancarlin/history?format=xml","artworkUrl600":"https://is1-ssl.mzstatic.com/carlin.jpg"}]
    show={"title":"Dan Carlin's Hardcore History","feed_url":"https://feeds.feedburner.com/dancarlin/history?format=xml","artwork":"http://www.dancarlin.com/graphics/DC_HH_iTunes.jpg"}
    eps=[{"artwork":show["artwork"]},{"artwork":"https://cdn.example/ep.jpg"}]
    P.backfill_artwork(show,eps,getter=getter_factory(results))
    assert show["artwork"].endswith("carlin.jpg") and show["artwork_source"]=="itunes"
    assert eps[0]["artwork"].endswith("carlin.jpg")
    assert eps[1]["artwork"]=="https://cdn.example/ep.jpg"
    # https feed art untouched, no lookup needed
    show2={"title":"X","feed_url":"f","artwork":"https://cdn.example/a.jpg"}
    P.backfill_artwork(show2,[],getter=getter_factory([]))
    assert show2["artwork"]=="https://cdn.example/a.jpg"

def test_wiring_store_and_sw():
    store=(ROOT/"podcast_store.py").read_text()
    assert 'startswith("data:")' in store  # never store monogram
    main=(ROOT/"main.py").read_text()
    assert "real_artwork" in main and "artwork_monogram" in main
    tpl=(ROOT/"templates/genretube.html").read_text()
    assert "{#" not in tpl and "replace(/^http:" in tpl
    assert "fp231-v1" in (ROOT/"static/service-worker.js").read_text()
