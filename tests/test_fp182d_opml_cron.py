import pathlib
MAIN = pathlib.Path(__file__).resolve().parents[1] / "main.py"

def test_opml_import_accepts_cron_token():
    src = MAIN.read_text()
    # FP182g widened the exception to a tuple incl. unsubscribe
    assert '"api_podcasts_opml",' in src
    assert "and _cron_authorized():" in src

def test_podcast_state_cron_readback():
    src = MAIN.read_text()
    assert "denied = None if _cron_authorized() else check_mutation_access()" in src

def test_other_podcast_mutations_stay_pin_only():
    src = MAIN.read_text()
    assert src.count("_cron_authorized()") >= 2
    # free-key endpoints must not gain a cron bypass
    assert "api_podcasts_free_key_save\" and _cron_authorized" not in src
