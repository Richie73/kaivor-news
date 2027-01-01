"""FP251-255 Encore Podcasts visual packs (31 Dec 2026)."""
import pathlib, re, subprocess, unittest
ROOT=pathlib.Path(__file__).resolve().parent.parent
T=(ROOT/"templates"/"genretube.html").read_text()
SW=(ROOT/"static"/"service-worker.js").read_text()
class Visual(unittest.TestCase):
    def test_no_jinja_trap(self): self.assertNotIn("{#",T)
    def test_shelves_artwork_cards(self):
        for m in ["podShelfCard","podshelf","playbadge","⭐ For you","✂ ad-ready","scroll-snap-type:x mandatory"]:
            self.assertIn(m,T)
        # For you no longer text rows
        self.assertIn("recList.map(ep=>podShelfCard",T)
    def test_show_header(self):
        for m in ["podshowhead","podShow.description","episodes</span>","unplayed</span>"]:
            self.assertIn(m,T)
    def test_player_polish(self):
        for m in ["#podNP.playing .art","passed","text-wrap:balance"]:
            self.assertIn(m,T)
    def test_design_motion(self):
        for m in ["--pod-r","prefers-reduced-motion","podslideup","podfade"]:
            self.assertIn(m,T)
    def test_grid_unchanged(self):
        self.assertIn("grid-template-columns:repeat(3,1fr)",T)
    def test_sw(self): self.assertIn("fp274-v1",SW)
    def test_js_syntax(self):
        js=re.search(r"<script>(.*)</script>",T,re.S).group(1)
        p=pathlib.Path("/tmp/gt251.js");p.write_text(js)
        r=subprocess.run(["node","--check",str(p)],capture_output=True,text=True)
        self.assertEqual(r.returncode,0,r.stderr)
if __name__=="__main__": unittest.main()
