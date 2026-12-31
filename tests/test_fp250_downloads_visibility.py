"""FP250 Encore Podcasts downloads visibility (31 Dec 2026).

Richie's Downloads panel showed only per-show totals for his
2 downloaded Lex Fridman episodes (272.8 MB) with no episode
list. FP250 lists every offline copy as a compact row and
reconciles Cache Storage against localStorage metadata on
panel open. Pure logic + rendered-row HTML run in node with
stubs; nothing here proves the signed-in UI visually or that
a real phone cache plays — that stays Richie's screenshot
and tap test.
"""
import pathlib
import shutil
import subprocess
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
TEMPLATE = (ROOT / "templates" / "genretube.html").read_text()


def run_js(checks):
    start = TEMPLATE.index("// FP250 pure helpers start")
    end = TEMPLATE.index("function podAllSpans(){")
    stubs = """
const esc=s=>String(s).replace(/[&<>"]/g,
 c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const podArt=(url,title)=>'<img src="'+esc(url||'mono')+'">';
const podDate=iso=>iso?String(iso).slice(0,10):'';
const podFmt=s=>Math.floor(s/3600)+'h'+String(
 Math.floor(s%3600/60)).padStart(2,'0');
const podMB=b=>b?(b/1048576).toFixed(1)+' MB':'size unknown';
const podFindEpisode=()=>null;
const podTripHTML=()=>'<div>trip picks</div>';
let podState={ad_ready_keys:['lex1']};
let podOpenFolds=new Set(['downloads']);
let podDownloaded=new Set(),podDlMeta={};
let podDlRows=null,podDlChecking=false,podDlError='';
let podDlLastCheck=0,podDlMenuKey='',podDlConfirmKey='';
const lsSet=()=>{};
"""
    script = stubs + TEMPLATE[start:end] + "\n" + checks
    proc = subprocess.run(["node", "-e", script],
                          capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, proc.stdout + proc.stderr


@unittest.skipUnless(shutil.which("node"), "node not available")
class ReconcileTests(unittest.TestCase):
    def test_existing_lex_meta_rows_appear(self):
        # The exact old metadata shape Richie already has.
        run_js("""
const assert=require('assert');
const meta={
 lex1:{show_title:'Lex Fridman Podcast',title:'Episode One',
  bytes:140000000,at:2000,audio_url:'https://cdn.example/lex1.mp3'},
 lex2:{show_title:'Lex Fridman Podcast',title:'Episode Two',
  bytes:132800000,at:1000,audio_url:'https://cdn.example/lex2.mp3'}};
const cache=[{url:'https://cdn.example/lex1.mp3',bytes:140000000},
 {url:'https://cdn.example/lex2.mp3',bytes:132800000}];
const res=podDlReconcile(['lex1','lex2'],meta,cache);
assert.strictEqual(res.rows.length,2);
assert.strictEqual(res.rows[0].key,'lex1'); // newest first
assert.strictEqual(res.rows[0].episode.title,'Episode One');
assert.strictEqual(res.rows[0].episode.show_title,
 'Lex Fridman Podcast');
assert.deepStrictEqual(res.staleKeys,[]);
assert.deepStrictEqual(res.orphanUrls,[]);
assert.strictEqual(res.totalBytes,272800000);
""")

    def test_orphan_and_stale_are_honest(self):
        run_js("""
const assert=require('assert');
const meta={gone:{show_title:'Show',title:'Lost copy',bytes:5,
 at:3000,audio_url:'https://cdn.example/gone.mp3'}};
const cache=[{url:'https://cdn.example/mystery.mp3',bytes:999}];
const res=podDlReconcile(['gone'],meta,cache);
assert.deepStrictEqual(res.staleKeys,['gone']);
assert.deepStrictEqual(res.orphanUrls,
 ['https://cdn.example/mystery.mp3']);
const orphan=res.rows.find(r=>r.orphan);
assert.strictEqual(orphan.bytes,999);
assert.strictEqual(orphan.episode,null);
const missing=res.rows.find(r=>r.missing);
assert.strictEqual(missing.key,'gone');
assert.strictEqual(res.rows[res.rows.length-1].key,'gone');
assert.strictEqual(res.totalBytes,999);
""")

    def test_url_normalisation_matches_cache_key(self):
        run_js("""
const assert=require('assert');
const meta={k:{title:'T',bytes:10,at:1,
 audio_url:'https://cdn.example/a b.mp3'}};
const res=podDlReconcile(['k'],meta,
 [{url:'https://cdn.example/a%20b.mp3',bytes:10}]);
assert.deepStrictEqual(res.staleKeys,[]);
assert.deepStrictEqual(res.orphanUrls,[]);
assert.strictEqual(res.rows[0].cache_url,
 'https://cdn.example/a%20b.mp3');
""")

    def test_enriched_meta_and_labels(self):
        run_js("""
const assert=require('assert');
const ep={key:'k',guid:'g',title:'T',show_title:'S',
 audio_url:'https://cdn.example/x.mp3',
 artwork:'https://img.example/x.jpg',
 published:'2026-12-30T00:00:00Z',duration:5400,
 feed_url:'https://feed.example/rss',
 description:'d'.repeat(9000),guests:[{name:'Guest'}],
 chapters_url:'https://cdn.example/ch.json',
 position:120,played:false,archived:false};
const m=podDlMetaForDownload(ep,12345,true,true,777,true);
assert.strictEqual(m.artwork,ep.artwork);
assert.strictEqual(m.published,ep.published);
assert.strictEqual(m.duration,5400);
assert.strictEqual(m.ad_ready,true);
assert.strictEqual(m.pinned,true);
assert.strictEqual(m.trip,true);
assert.strictEqual(m.episode.audio_url,ep.audio_url);
assert.strictEqual(m.episode.description.length,6000);
assert.deepStrictEqual(podDlLabels(m,m.episode,[]),
 ['✂ ad-ready','📌 pinned copy','🧳 trip']);
// unknown pinned/ad-ready state is not invented
assert.deepStrictEqual(
 podDlLabels({title:'old'},{key:'k'},[]),[]);
assert.deepStrictEqual(
 podDlLabels({pinned:false},{key:'k'},[]),
 ['not pinned — adverts may differ']);
""")

    def test_backfill_fills_gaps_never_overwrites(self):
        run_js("""
const assert=require('assert');
const meta={show_title:'Lex Fridman Podcast',title:'Episode One',
 bytes:140000000,at:2000,audio_url:'https://cdn.example/lex1.mp3'};
const live={key:'lex1',title:'Other title',
 show_title:'Lex Fridman Podcast',
 audio_url:'https://cdn.example/lex1.mp3',
 artwork:'https://img.example/lex.jpg',
 published:'2026-12-29T00:00:00Z',duration:7200,
 feed_url:'https://feed.example/lex'};
assert.strictEqual(podDlBackfillMeta(meta,live,['lex1']),true);
assert.strictEqual(meta.title,'Episode One');
assert.strictEqual(meta.artwork,'https://img.example/lex.jpg');
assert.strictEqual(meta.duration,7200);
assert.strictEqual(meta.ad_ready,true);
assert.strictEqual(meta.episode.title,'Other title');
assert.strictEqual(podDlBackfillMeta(meta,live,['lex1']),false);
""")


@unittest.skipUnless(shutil.which("node"), "node not available")
class RenderTests(unittest.TestCase):
    def test_panel_rows_total_and_actions(self):
        run_js("""
const assert=require('assert');
podDlMeta={
 lex1:{show_title:'Lex Fridman Podcast',title:'Episode One',
  bytes:140000000,at:Date.parse('2026-12-31T08:00:00Z'),
  audio_url:'https://cdn.example/lex1.mp3',pinned:true,
  artwork:'https://img.example/lex.jpg',
  published:'2026-12-29T00:00:00Z',duration:7200,ad_ready:true},
 lex2:{show_title:'Lex Fridman Podcast',title:'Episode Two',
  bytes:132800000,at:Date.parse('2026-12-30T08:00:00Z'),
  audio_url:'https://cdn.example/lex2.mp3'}};
podDownloaded=new Set(['lex1','lex2']);
podDlRows=podDlReconcile([...podDownloaded],podDlMeta,[
 {url:'https://cdn.example/lex1.mp3',bytes:140000000},
 {url:'https://cdn.example/lex2.mp3',bytes:132800000},
 {url:'https://cdn.example/mystery.mp3',bytes:1048576}]).rows;
const html=podDownloadsHTML({});
assert.ok(html.includes('Downloads (3)'));
assert.ok(html.includes('261.2 MB on this phone'));
assert.ok(html.includes('Episode One'));
assert.ok(html.includes('Episode Two'));
assert.ok(html.includes('Lex Fridman Podcast'));
assert.ok(html.includes('2026-12-29'));
assert.ok(html.includes('2h00'));
assert.ok(html.includes('133.5 MB'));
assert.ok(html.includes('downloaded 2026-12-31'));
assert.ok(html.includes('✂ ad-ready'));
assert.ok(html.includes('📌 pinned copy'));
assert.ok(html.includes('details unknown'));
assert.ok(html.includes('data-pod-dl-play="lex1"'));
assert.ok(html.includes('data-pod-dl-delete="lex1"'));
assert.ok(html.includes('data-pod-dl-menu="lex1"'));
assert.ok(html.includes('trip picks'));
assert.ok(html.includes('Delete all offline copies'));
// menu opens with details/mark/archive
podDlMenuKey='lex1';
const menu=podDownloadsHTML({});
assert.ok(menu.includes('data-pod-dl-details="lex1"'));
assert.ok(menu.includes('data-pod-dl-mark="lex1"'));
assert.ok(menu.includes('data-pod-dl-archive="lex1"'));
// delete asks inline before deleting
podDlMenuKey='';podDlConfirmKey='lex2';
const confirm=podDownloadsHTML({});
assert.ok(confirm.includes('data-pod-dl-delete-yes="lex2"'));
assert.ok(confirm.includes('data-pod-dl-delete-no="lex2"'));
""")

    def test_missing_and_empty_states(self):
        run_js("""
const assert=require('assert');
podDlRows=[{key:'gone',cache_url:'https://cdn.example/g.mp3',
 meta:{title:'Lost copy',show_title:'Show',at:1000,
  audio_url:'https://cdn.example/g.mp3'},
 episode:{key:'gone',title:'Lost copy',show_title:'Show',
  audio_url:'https://cdn.example/g.mp3'},
 bytes:0,missing:true,orphan:false}];
let html=podDownloadsHTML({});
assert.ok(html.includes('Downloads (0)'));
assert.ok(html.includes('offline copy missing'));
assert.ok(html.includes('data-pod-dl-remove="gone"'));
assert.ok(!html.includes('data-pod-dl-play="gone"'));
podDlRows=[];
html=podDownloadsHTML({});
assert.ok(html.includes('Downloads (0)'));
assert.ok(html.includes('No offline copies on this phone yet.'));
assert.ok(html.includes('Nothing downloaded yet'));
assert.ok(!html.includes('Delete all offline copies'));
""")


class WiringTests(unittest.TestCase):
    def test_panel_replaces_totals_only_block(self):
        self.assertIn("body+=podDownloadsHTML(s);", TEMPLATE)
        self.assertNotIn("byShow[show]", TEMPLATE)
        self.assertIn("podDlReconcileNow(true)", TEMPLATE)
        self.assertIn("caches.open('kaivor-podcasts')", TEMPLATE)
        self.assertIn("cache.keys()", TEMPLATE)

    def test_play_is_offline_only(self):
        self.assertIn("ep._offline_only=true;", TEMPLATE)
        self.assertIn("ep.audio_url=row.cache_url||ep.audio_url;",
                      TEMPLATE)
        self.assertIn("it has not streamed instead", TEMPLATE)
        # cache proven before play, missing copy never streams
        play = TEMPLATE[TEMPLATE.index("[data-pod-dl-play]"):]
        self.assertLess(play.index("cache.match"),
                        play.index("podPlay(ep)"))

    def test_download_stores_enriched_meta(self):
        self.assertIn("podDlMetaForDownload(ep,blob.size,pinned,",
                      TEMPLATE)
        self.assertIn("proc&&proc.status==='ready'", TEMPLATE)
        self.assertIn("podDlRows=null; // FP250", TEMPLATE)

    def test_preserved_surfaces(self):
        # compact rows, grid, Cut ads, PIN letter keyboard, glyphs
        for needle in ("podEpisodeRow", "grid-template-columns:repeat(3,1fr)",
                       "Cut ads", "podMenuKey===ep.key"):
            self.assertIn(needle, TEMPLATE)
        self.assertNotIn("{#", TEMPLATE)

    def test_template_compiles(self):
        try:
            import jinja2
        except ImportError:
            self.skipTest("jinja2 not installed in this env")
        jinja2.Environment().from_string(TEMPLATE)

    def test_service_worker_bumped(self):
        sw = (ROOT / "static" / "service-worker.js").read_text()
        self.assertIn("const VERSION = 'fp255-v1';", sw)


if __name__ == "__main__":
    unittest.main()
