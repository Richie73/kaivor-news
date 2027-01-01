"""FP261-264 News packs (1 Jan 2027): story clusters, since-last-
visit, topic follows, read-later queue."""
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
MAIN = (ROOT / "main.py").read_text()
TPL = (ROOT / "templates/index.html").read_text()
SW = (ROOT / "static/service-worker.js").read_text()


def _collapse():
    fn = MAIN[MAIN.index("def collapse_story_clusters"):
              MAIN.index('@app.route("/")')]
    ns = {}
    exec(fn, ns)
    return ns["collapse_story_clusters"]


def _art(**kw):
    base = dict(category="UK", source="BBC News", title="Energy bills rise",
                link="https://bbc.example/1", id="a1", cluster_id="c1",
                report_count=2, published_ts=100, relevance_score=10,
                image_url="")
    base.update(kw)
    return base


def test_fp261_cluster_collapses_to_one_card_with_chips():
    out = _collapse()([
        _art(),
        _art(id="a2", source="Sky News", link="https://sky.example/2",
             published_ts=200),
        _art(id="a3", cluster_id="c2", report_count=1,
             link="https://bbc.example/3"),
    ])
    assert [a["id"] for a in out] == ["a2", "a3"]  # newest is rep
    chips = out[0]["cluster_members"]
    assert [c["source"] for c in chips] == ["Sky News", "BBC News"]
    assert chips[0]["representative"] is True
    assert out[0]["cluster_size"] == 2


def test_fp261_deals_never_collapsed_and_index_uses_it():
    out = _collapse()([
        _art(category="Deals"),
        _art(id="a2", category="Deals", link="https://x.example/2"),
    ])
    assert len(out) == 2
    assert "articles = collapse_story_clusters(articles)" in MAIN
    assert "fp261-chips" in TPL and "fp261OpenCluster" in TPL
    # Read clean stays the filled primary on the collapsed card.
    assert "btn-primary fp172-read-clean" in TPL


def test_fp262_since_last_visit_and_read_dimming():
    assert "kaivor-last-visit-snapshot" in TPL
    assert "New since last visit" in TPL
    # Generic <2h pill removed where the since pill lands (one pill).
    seg = TPL[TPL.index("function applySinceLastVisit"):]
    assert "generic.remove()" in seg[:2000]
    # Read clean + cluster chips mark read (FP144 only watched links).
    assert "'.fp172-read-clean,.fp261-chip'" in TPL
    assert "card.classList.add('fp144-read')" in TPL
    assert "#articles-container .card.fp144-read { opacity:.68; }" in TPL


def test_fp263_topic_follows_shelf_and_badge():
    for topic in ("liverpool", "cheshire", "ai"):
        assert "id: '%s'" % topic in TPL
    assert "kaivor-topic-follows" in TPL
    assert "fp263-topics-chip" in TPL and "showTopicsShelf" in TPL
    assert "newTopicCount" in TPL and "lastSeen" in TPL
    # Existing follow-a-story is extended, not duplicated away.
    assert "kaivor-followed" in TPL and "Follow story" in TPL


def test_fp264_read_later_queue():
    assert "kaivor-read-later" in TPL
    assert "LATER_MAX_AGE_MS = 7 * 24 * 60 * 60 * 1000" in TPL
    assert "pruneLaterQueue" in TPL and "readingMins" in TPL
    # Offline text reuses the existing on-device store + Read clean.
    assert "fp163OfflinePut" in TPL and "fp163OfflineAll" in TPL
    assert "fp264OpenLater" in TPL and "btn-read-later" in TPL
    assert "fp264-later-chip" in TPL


def test_bottom_nav_glyphs_unchanged_and_no_jinja_trap():
    for glyph in ("🌅", "📰", "🌤️", "💬", "★", "📚"):
        assert glyph in TPL
    assert "{#" not in TPL
    assert "fp274-v1" in SW
    # PIN fields stay letter-keyboard (no numeric inputmode added).
    assert 'inputmode="numeric"' not in TPL.split("FP261-264")[1]
