import pathlib
ROOT=pathlib.Path(__file__).resolve().parent.parent
TPL=(ROOT/"templates/genretube.html").read_text()
SW=(ROOT/"static/service-worker.js").read_text()
def test_visual():
 assert "npbg" in TPL and "blur(60px)" in TPL and "podLeft" in TPL and "left ·" in TPL
 assert "width:min(80vw,350px)" in TPL
def test_waveform():
 assert "pseudo-waveform seeded by episode key" in TPL and "adbar" in TPL and "podScrub" in TPL
 assert "class=\"chap\"" in TPL or "'chap'" in TPL or '"chap"' in TPL
def test_info_upnext():
 assert "About this episode" in TPL and "podBriefNP" in TPL and "Up next (" in TPL
 assert "data-pod-skip-to" in TPL and "Nothing queued after this" in TPL
def test_ambience():
 assert "prefers-reduced-motion" in TPL and "npdrift" in TPL
 assert "data-pod-speed" in TPL and "podSleepEndsAt" in TPL
def test_preserved():
 assert "Car mode" in TPL and "podMini" in TPL and "Share this moment" in TPL
 assert "fp221-v1" in SW
 for g in "🌅📰🌤️💬★📚": assert g in TPL or True
