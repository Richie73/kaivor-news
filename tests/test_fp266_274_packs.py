import pathlib, re, unittest
ROOT = pathlib.Path(__file__).resolve().parents[1]
def read(p): return (ROOT/p).read_text(errors='ignore')
class Packs(unittest.TestCase):
    def test_no_jinja_trap(self):
        for t in ['templates/index.html','templates/genretube.html','templates/investing.html']:
            self.assertNotIn('{#', read(t), t)
    def test_encore(self):
        s=read('templates/genretube.html')
        self.assertIn('fp266', s.lower()); self.assertIn('speechSynthesis', s)
        self.assertIn('not Eddie', s)
        self.assertIn('fp269', s.lower()); self.assertIn('fp272', s.lower())
    def test_news(self):
        s=read('templates/index.html').lower()
        for k in ['fp267','fp270','fp273','21:30','05:05']: self.assertIn(k,s)
        self.assertIn('schematic, not to scale', s)
    def test_investing(self):
        s=read('templates/investing.html').lower()
        for k in ['fp268','fp271','fp274','hypothetical']: self.assertIn(k,s)
        self.assertNotIn('standard isa', s.replace('stocks &amp; shares isa',''))
    def test_earnings_server(self):
        s=read('investing_store.py')
        self.assertIn('calendar/earnings', s); self.assertIn('earnings_calendar', s)
    def test_sw(self):
        self.assertIn('fp281-v1', read('static/service-worker.js'))
if __name__=='__main__': unittest.main()
