import pathlib, re
ROOT = pathlib.Path(__file__).resolve().parents[1]
MAIN = (ROOT / "main.py").read_text()
TPL = (ROOT / "templates/genretube.html").read_text()
INDEX = (ROOT / "templates/index.html").read_text()

def test_routes_and_gates():
    assert '@app.route("/media")' in MAIN
    assert '"api_genretube_add"' in MAIN and '"api_genretube_favourite"' in MAIN
    assert "check_mutation_access()" in MAIN.split("def api_genretube()")[1][:200]
    assert "_cron_authorized()" in MAIN.split("def api_cron_genretube_sync()")[1][:200]

def test_seed_33_unique():
    import sys; sys.path.insert(0, str(ROOT))
    from genretube_seed import SEED, GENRES
    assert len(SEED) == 33 and len({s["id"] for s in SEED}) == 33
    assert all(s["genre"] in GENRES for s in SEED)
    assert all(re.fullmatch(r"[A-Za-z0-9_-]{11}", s["id"]) for s in SEED)

def test_services_and_glyphs():
    for pkg in ["app.morphe.android.youtube","app.morphe.android.apps.youtube.music",
                "com.aspiro.tidal","com.audible.application",
                "au.com.shiftyjelly.pocketcasts","com.amazon.mp3","com.amazon.kindle"]:
        assert pkg in TPL, pkg
    for glyph in ["🌅","📰","🌤️","💬","★","📚"]:
        assert glyph in INDEX
    assert 'href="/media"' in INDEX

def test_no_localstorage_library():
    assert "gt_lib" not in TPL and "/api/genretube" in TPL
