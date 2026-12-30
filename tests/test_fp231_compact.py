import pathlib, sys
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import podcasts as P

TPL = (ROOT / "templates/genretube.html").read_text()


def test_compact_row_play_plus_menu():
    row = TPL[TPL.index("function podEpisodeRow"):TPL.index("function podFindEpisode")]
    assert "width:44px;height:44px" in row
    assert 'data-pod-play=' in row and 'data-pod-menu=' in row
    # every old action still reachable in the menu
    for attr in ("data-pod-details", "data-pod-queue", "data-pod-next",
                 "data-pod-ads", "data-pod-mark-played", "data-pod-archive"):
        assert attr in row, attr
    assert "podMenuKey===ep.key" in row
    # no more two big button rows
    assert 'class="row" style="margin-top:8px"' not in row
    assert ".podep .gt{" in TPL and "-webkit-line-clamp:2" in TPL


def test_pagination_20_load_more():
    assert "let podEpShown=20" in TPL
    assert "shownEps.slice(0,podEpShown)" in TPL
    assert 'id="podLoadMore"' in TPL and "podEpShown+=20" in TPL
    # filters reset paging, counts over the full filtered set
    assert TPL.count("podEpShown=20;render()") >= 6
    assert "of ${shownEps.length} matching (${podEpisodes.length} total)" in TPL


def test_detail_collapsed_sections():
    assert 'id="podDescToggle"' in TPL and "Show more" in TPL
    assert 'id="podChaptersToggle"' in TPL and "Show chapters" in TPL
    assert "Chapters (${chaps.length})" in TPL or "(${chaps.length})" in TPL
    assert 'id="podTranscriptToggle"' in TPL
    assert 'class="chaprow"' in TPL
    assert "{#" not in TPL
    assert "fp231-v1" in (ROOT / "static/service-worker.js").read_text()


def test_description_footer_stripped():
    desc = (
        "Great episode about sleep and protocols in depth here.\n"
        "He explains:\n"
        "His ten protocols to become the healthiest version of yourself\n"
        "00:00:00 Intro\n01:00:24 Ads\n"
        "01:02:26 Could A Peptide Improve REM Sleep?\n"
        "Independent Fact Check:\nTake the Protocols quiz here!\n"
        "Follow Andrew Huberman:\nHuberman Lab Podcast\n"
        "Previous guests mentioned in this episode:\nDr. Roger Seheult:\n"
        "Join DOAC circle here\nBuy The Diary Of A CEO book here\n"
        "Get email updates\nFollow Steven\nLinkedIn Marketing\n"
        "Function Health")
    out = P.clean_description(desc)
    assert "Great episode about sleep" in out
    assert "ten protocols" in out
    for junk in ("00:00:00", "Peptide Improve", "Fact Check", "quiz",
                 "Huberman Lab Podcast", "Seheult", "DOAC", "Function Health",
                 "LinkedIn"):
        assert junk not in out, junk
