"""FP208-212 episode-info packs (29 Dec 2026)."""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import podcasts as p

ROOT = os.path.join(os.path.dirname(__file__), "..")

def test_clean_description():
    out = p.clean_description(
        "<p>Hello world, this is the episode.</p>"
        "<p>Support us on Patreon https://example.com/x</p>"
        "<p>More detail about the topic at length here.</p>"
        "<p>Hello world, this is the episode.</p>")
    assert "Hello world" in out and "More detail" in out
    assert "Patreon" not in out and "http" not in out
    assert out.count("Hello world") == 1

def test_guests_explicit_only():
    g = p.extract_guests("The Fall of Rome with Mary Beard")
    assert g and g[0]["name"] == "Mary Beard"
    assert g[0]["confidence"] == "high"
    g = p.extract_guests("Ep 12", "Joined by Dr Jane Smith "
                                   "to discuss the dig.")
    assert g and g[0]["name"] == "Jane Smith"
    g = p.extract_guests("Interview with Professor Brian Cox")
    assert g and g[0]["name"] == "Brian Cox"
    # No invented guests from plain titles.
    assert p.extract_guests(
        "S09E04 - Planned Parenthood and Margaret Sanger") == []
    assert p.extract_guests("Talking with the Enemy") == []
    assert p.extract_guests("History of the World") == []

def test_brief_parse_and_basis():
    ep = {"title": "X", "show_title": "Y",
          "description": "A long description of the episode "
                         "covering the fall of Rome in detail "
                         "with sources and argument."}
    out = p.generate_episode_brief(
        ep, llm=lambda s, u: '{"brief":"Rome falls slowly, '
        'then all at once, in this account of the late '
        'empire.","topics":["Rome","empire"]}')
    assert out["basis"] == "description"
    assert out["topics"] == ["Rome", "empire"]
    out = p.generate_episode_brief(
        ep, transcript=[{"text": "word " * 60}],
        llm=lambda s, u: '{"brief":"Transcript based brief '
        'that is long enough to pass validation here.",'
        '"topics":[]}')
    assert out["basis"] == "transcript"
    assert p.generate_episode_brief(
        {"title": "X", "description": "short"},
        llm=lambda s, u: "{}") is None
    assert p.parse_episode_brief("not json") is None

def test_filters():
    eps = [
        {"key": "a", "duration": 1200, "played": False,
         "ad_ready": True, "guests": [{"name": "Jane Smith"}],
         "published": "2026-12-02"},
        {"key": "b", "duration": 7200, "played": True,
         "ad_ready": False, "guests": [],
         "published": "2026-12-03"},
        {"key": "c", "duration": 3000, "played": False,
         "ad_ready": False, "guests": [],
         "published": "2026-12-01"}]
    assert [e["key"] for e in p.filter_episodes(
        eps, length="short")] == ["a"]
    assert [e["key"] for e in p.filter_episodes(
        eps, length="long")] == ["b"]
    assert [e["key"] for e in p.filter_episodes(
        eps, guest_only=True)] == ["a"]
    assert [e["key"] for e in p.filter_episodes(
        eps, unplayed=True, ad_ready=True)] == ["a"]
    assert [e["key"] for e in p.filter_episodes(eps)] == \
        ["b", "a", "c"]

def test_start_here_and_similar():
    eps = [
        {"key": "a", "title": "Rome with Mary Beard",
         "show_title": "History", "duration": 2700,
         "description": "x" * 400, "played": False},
        {"key": "b", "title": "Rome part 2",
         "show_title": "History", "duration": 20000,
         "description": "short", "played": True}]
    pick = p.start_here(eps)
    assert pick["key"] == "a" and pick["basis"]
    pool = eps + [
        {"key": "c", "title": "Empires with Mary Beard",
         "show_title": "Other", "duration": 2700,
         "description": "Rome empire decline discussion"},
        {"key": "d", "title": "Cooking basics",
         "show_title": "Food", "duration": 1800,
         "description": "Pasta and sauce"}]
    sim = p.similar_episodes(eps[0], pool)
    assert sim and sim[0]["key"] == "c"
    assert "same guest" in sim[0]["similar_basis"][0]
    assert all(e["key"] != "d" for e in sim)

def test_wiring_and_gating():
    main = open(os.path.join(ROOT, "main.py")).read()
    ui = open(os.path.join(
        ROOT, "templates/genretube.html")).read()
    sw = open(os.path.join(
        ROOT, "static/service-worker.js")).read()
    assert '"/api/podcasts/brief"' in main
    assert '"api_podcasts_brief"' in main  # guarded mutation
    assert '"/api/podcasts/similar"' in main
    assert "start_here" in main and "match_basis" in main
    for needle in ("data-pod-details", "data-pod-guest",
                   "Start here", "Brief me on this episode",
                   "More like this", "Guest episodes",
                   "Under 30 min", "About this episode"):
        assert needle in ui, needle
    assert "fp217-v1" in sw
    # Grid density approved 27 Dec stays three-across.
    assert "podgrid" in ui
