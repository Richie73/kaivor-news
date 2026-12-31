"""FP244-249 Encore Podcasts packs (31 Dec 2026).

Fixture tests for the pure logic: per-show skip report +
slipped-through feedback (FP244), new-episode alert change
detection (FP245), listening diary aggregation (FP246),
journey fill (FP247, JS via node), chapter-ad span detection
(FP248, Python + JS mirror), and template/SW pins (FP249).
No database, no network, no PIN session: nothing here proves
the signed-in UI visually — that stays Richie's screenshot.
"""
import pathlib
import shutil
import subprocess
import sys
import types
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# podcast_store / podcasts import deployment-only helpers.
sys.modules.setdefault("db_ensure", types.SimpleNamespace(
    advisory_lock_sql=lambda name: "",
    ensure_once=lambda key, fn: fn(),
    with_deadlock_retry=lambda fn: fn()))
sys.modules.setdefault("source_manager", types.SimpleNamespace(
    FeedCheckError=Exception,
    fetch_feed_safely=lambda *a, **k: None))

import podcast_store as store_lib  # noqa: E402
import podcasts as podcast_lib  # noqa: E402

TEMPLATE = (ROOT / "templates" / "genretube.html").read_text()
MAIN = (ROOT / "main.py").read_text()


class SkipReportTests(unittest.TestCase):
    def test_per_show_ad_only_and_slipped(self):
        report = store_lib.aggregate_skip_report(
            [("Show A", "ad", 90), ("Show A", "ad", 30),
             ("Show A", "self_promo", 600),
             ("Show B", "ad", 600), ("", "ad", 60)],
            [("Show A", 2), ("Show C", 1)])
        rows = {r["show_title"]: r for r in report["per_show"]}
        self.assertEqual(rows["Show A"]["ad_skips"], 2)
        self.assertEqual(rows["Show A"]["ad_skipped_seconds"], 120)
        self.assertEqual(rows["Show A"]["minutes_saved"], 2.0)
        self.assertEqual(rows["Show A"]["slipped"], 2)
        # slipped-only show still appears; promos never count
        self.assertEqual(rows["Show C"]["ad_skips"], 0)
        self.assertEqual(rows["Show C"]["slipped"], 1)
        self.assertEqual(rows["Unknown show"]["ad_skips"], 1)
        self.assertEqual(report["slipped_total"], 3)
        # sorted by time saved, biggest first
        self.assertEqual(report["per_show"][0]["show_title"], "Show B")

    def test_empty_report_is_honest(self):
        report = store_lib.aggregate_skip_report([], [])
        self.assertEqual(report, {"per_show": [], "slipped_total": 0})

    def test_feedback_cleaning(self):
        cleaned = store_lib.clean_skip_feedback(
            {"key": "k1", "show_title": "Show A", "title": "Ep 1"},
            754.5)
        self.assertEqual(cleaned, ("k1", "Show A", "Ep 1", 754.5))
        self.assertIsNone(store_lib.clean_skip_feedback({}, 10))
        self.assertIsNone(store_lib.clean_skip_feedback(None, 10))
        # position clamped, never invented or negative
        self.assertEqual(
            store_lib.clean_skip_feedback({"key": "k"}, -5)[3], 0.0)
        self.assertEqual(
            store_lib.clean_skip_feedback(
                {"key": "k"}, float("nan"))[3], 0.0)
        self.assertLessEqual(
            store_lib.clean_skip_feedback({"key": "k"}, 999999)[3],
            6 * 3600)


class NewEpisodeAlertTests(unittest.TestCase):
    EP = {"title": "Ep 2", "published": "2026-12-31T06:00:00+00:00",
          "description": "A chat with Jane Doe about things."}

    def test_no_alert_on_first_ever_fill(self):
        self.assertIsNone(podcast_lib.new_episode_alert(
            "", "", self.EP, "Show A"))

    def test_no_alert_when_unchanged_or_backwards(self):
        self.assertIsNone(podcast_lib.new_episode_alert(
            self.EP["published"], "Ep 2", self.EP, "Show A"))
        self.assertIsNone(podcast_lib.new_episode_alert(
            "2027-01-07T06:00:00+00:00", "Ep 3", self.EP, "Show A"))

    def test_alert_names_show_episode_and_guest(self):
        alert = podcast_lib.new_episode_alert(
            "2026-12-24T06:00:00+00:00", "Ep 1", self.EP, "Show A")
        self.assertEqual(alert["title"], "🎧 Show A")
        self.assertIn("Ep 2", alert["body"])
        self.assertIn("Jane Doe", alert["body"])
        self.assertIn("show-a", alert["dedupe_key"])
        self.assertIn("2026-12-31", alert["dedupe_key"])
        # dedupe is stable for the same episode
        again = podcast_lib.new_episode_alert(
            "2026-12-24T06:00:00+00:00", "Ep 1", self.EP, "Show A")
        self.assertEqual(alert["dedupe_key"], again["dedupe_key"])

    def test_guest_in_title_not_duplicated(self):
        ep = dict(self.EP, title="Ep 2 with Jane Doe",
                  description="")
        alert = podcast_lib.new_episode_alert(
            "2026-12-24T06:00:00+00:00", "Ep 1", ep, "Show A")
        self.assertEqual(alert["body"].count("Jane Doe"), 1)


class DiaryTests(unittest.TestCase):
    def test_diary_aggregation(self):
        finished = [
            {"episode": {"title": "Ep with Jane Doe",
                         "show_title": "Show A",
                         "guests": [{"name": "Jane Doe"}]},
             "updated_at": "2026-12-30T10:00:00+00:00"},
            {"episode": {"title": "Chat with John Smith",
                         "show_title": "Show B"},
             "updated_at": "2026-12-29T10:00:00+00:00"},
            {"episode": {"title": "Old ep with Jane Doe",
                         "show_title": "Show A",
                         "guests": [{"name": "Jane Doe"}]},
             "updated_at": "2026-11-30T10:00:00+00:00"},
        ]
        diary = store_lib.aggregate_diary(
            finished,
            [("2026-12-31", 1800), ("2026-12-30", 600),
             ("2026-12-01", 9999)],
            today="2026-12-31",
            guest_extractor=podcast_lib.extract_guests)
        self.assertEqual(len(diary["finished_recent"]), 3)
        self.assertEqual(diary["finished_recent"][0]["title"],
                         "Ep with Jane Doe")
        days = diary["listening_by_day"]
        self.assertEqual(len(days), 14)
        self.assertEqual(days[0]["day"], "2026-12-18")
        self.assertEqual(days[-1],
                         {"day": "2026-12-31", "seconds": 1800})
        self.assertEqual(days[-2]["seconds"], 600)
        self.assertEqual(days[0]["seconds"], 0)  # honest zero gap
        guests = {g["name"]: g["episodes"]
                  for g in diary["top_guests_month"]}
        # payload guest + title-extracted guest; November excluded
        self.assertEqual(guests, {"Jane Doe": 1, "John Smith": 1})

    def test_diary_empty(self):
        diary = store_lib.aggregate_diary([], [], today="2026-12-31")
        self.assertEqual(diary["finished_recent"], [])
        self.assertEqual(diary["top_guests_month"], [])
        self.assertEqual(len(diary["listening_by_day"]), 14)


class ChapterSpanTests(unittest.TestCase):
    def test_ad_chapter_titles_only(self):
        for title in ("Ads", "Advertisement", "Sponsors",
                      "Ad Break", "Sponsored segment", "2. Ads",
                      "Commercial break"):
            self.assertTrue(
                podcast_lib.is_ad_chapter_title(title), title)
        for title in ("Talking about ads", "Sponsor chat with Dave",
                      "Introduction", "The advert industry"):
            self.assertFalse(
                podcast_lib.is_ad_chapter_title(title), title)

    def test_chapter_spans_boundaries_and_caps(self):
        spans = podcast_lib.chapter_ad_spans(
            [{"start": 0, "title": "Intro"},
             {"start": 60, "title": "Ads"},
             {"start": 150, "title": "Chat"},
             {"start": 3000, "title": "Sponsors"}], 3600)
        self.assertEqual(
            [(s["start"], s["end"]) for s in spans],
            [(60.0, 150.0), (3000.0, 3600.0)])
        self.assertTrue(all(s["kind"] == "ad" for s in spans))
        self.assertTrue(all(s["source"] == "chapter" for s in spans))
        # last chapter with unknown duration: dropped, not guessed
        self.assertEqual(podcast_lib.chapter_ad_spans(
            [{"start": 10, "title": "Ads"}], 0), [])
        # mislabelled mega-chapter is capped
        capped = podcast_lib.chapter_ad_spans(
            [{"start": 0, "title": "Ads"},
             {"start": 7200, "title": "Chat"}], 7200)
        self.assertEqual(capped[0]["end"], 1800.0)


@unittest.skipUnless(shutil.which("node"), "node not available")
class JsHelperTests(unittest.TestCase):
    def run_js(self, checks):
        start = TEMPLATE.index("// FP247-248 pure helpers start")
        end = TEMPLATE.index("// FP247-248 pure helpers end")
        script = TEMPLATE[start:end] + "\n" + checks
        proc = subprocess.run(
            ["node", "-e", script], capture_output=True, text=True,
            timeout=30)
        self.assertEqual(proc.returncode, 0,
                         proc.stdout + proc.stderr)

    def test_journey_fill(self):
        self.run_js("""
const assert=require('assert');
const pool=[
 {key:'a',duration:1800,ready:true},
 {key:'b',duration:3600,ready:true,played:true},
 {key:'c',duration:3600,ready:false},
 {key:'d',duration:0,ready:true},
 {key:'e',duration:7200,ready:true,downloaded:true},
 {key:'f',duration:3600,ready:true}];
let fill=podTripJourneyFill(pool,7200);
assert.deepStrictEqual(fill.keys,['a','d','f']);
assert.strictEqual(fill.totalSeconds,7200);
assert.strictEqual(fill.estimated,1);
assert.strictEqual(fill.shortfall,0);
fill=podTripJourneyFill(pool,28800);
assert.deepStrictEqual(fill.keys,['a','d','f']);
assert.ok(fill.shortfall>0);
fill=podTripJourneyFill([],3600);
assert.deepStrictEqual(fill.keys,[]);
""")

    def test_chapter_spans_and_merge_js(self):
        self.run_js("""
const assert=require('assert');
assert.strictEqual(podIsAdChapterTitle('Ads'),true);
assert.strictEqual(podIsAdChapterTitle('Sponsor chat'),false);
const spans=podChapterAdSpans(
 [{start:0,title:'Intro'},{start:60,title:'Ads'},
  {start:150,title:'Chat'}],3600);
assert.strictEqual(spans.length,1);
assert.strictEqual(spans[0].end,150);
// mapped span overlapping a chapter span merges, mapped wins
const merged=podMergeSkipSpans(
 [{start:90,end:200,kind:'ad',source:'model'}],spans);
assert.strictEqual(merged.length,1);
assert.strictEqual(merged[0].start,60);
assert.strictEqual(merged[0].end,200);
assert.strictEqual(merged[0].source,'model');
// denied mapped spans never merge back in
assert.strictEqual(podMergeSkipSpans(
 [{start:0,end:50,kind:'ad',status:'denied'}],[]).length,0);
const cur=podCurrentChapter(
 [{start:0,title:'Intro'},{start:60,title:'Ads'},
  {start:150,title:'Chat'}],100);
assert.strictEqual(cur.chapter.title,'Ads');
assert.strictEqual(cur.index,1);
""")

    def test_wifi_block_js(self):
        self.run_js("""
const assert=require('assert');
assert.strictEqual(podWifiBlock({},null),'');
assert.strictEqual(podWifiBlock(
 {wifi_only_downloads:true},{type:'wifi'}),'');
assert.strictEqual(podWifiBlock(
 {wifi_only_downloads:true},null),'unknown');
assert.ok(podWifiBlock({wifi_only_downloads:true},
 {type:'cellular'}).includes('mobile data'));
""")


class WiringTests(unittest.TestCase):
    def test_guarded_endpoints_and_routes(self):
        for name in ("api_podcasts_notify_new",
                     "api_podcasts_skip_feedback"):
            self.assertIn('"%s"' % name, MAIN)
        self.assertIn("/api/podcasts/skip-feedback", MAIN)
        self.assertIn("/notify-new", MAIN)
        # cron captures previous latest before overwriting it
        cron = MAIN[MAIN.index("def api_cron_podcasts_refresh"):]
        self.assertLess(cron.index("prev_at"),
                        cron.index("store.update_feed_meta"))
        self.assertIn("new_episode_alert", cron)
        self.assertIn('record_and_dispatch(\n                            "encore"',
                      cron)

    def test_template_surface(self):
        for needle in ("Advert slipped through",
                       "data-pod-notify-toggle",
                       "data-pod-trip-journey",
                       "Listening diary",
                       "Adverts by show",
                       "podChapPrev", "podChapNext",
                       "Skipped chapter: ",
                       "Trip downloads delete themselves",
                       "grid-template-columns:repeat(3,1fr)"):
            self.assertIn(needle, TEMPLATE)
        # Jinja trap: a CSS/JS '{#' would start a Jinja comment
        self.assertNotIn("{#", TEMPLATE)

    def test_template_compiles(self):
        try:
            import jinja2
        except ImportError:
            self.skipTest("jinja2 not installed in this env")
        jinja2.Environment().from_string(TEMPLATE)

    def test_service_worker_bumped(self):
        sw = (ROOT / "static" / "service-worker.js").read_text()
        self.assertIn("const VERSION = 'fp257-v1';", sw)


if __name__ == "__main__":
    unittest.main()
