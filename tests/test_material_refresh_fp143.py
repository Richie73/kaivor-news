"""FP143: Material refresh.

Richie approved the full Material refresh after seeing a mockup:
Material 3 Expressive shapes and motion adapted to his dark
misty-forest palette (tonal green-black surfaces, muted sage
accent), pill navigation with a sliding indicator, springy card
entrances, ripple presses, haptic ticks, an accent theme picker
(sage / LFC red / amber / violet) persisted in localStorage, and
a header glow that shifts with time of day and weather. Plain
CSS/JS in the existing templates — no libraries, no web fonts,
no backend changes, and the Reading PIN, in-app reader and app
deep links are untouched.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INDEX = ROOT / "templates" / "index.html"
READING = ROOT / "templates" / "reading.html"


def index():
    return INDEX.read_text(encoding="utf-8")


def reading():
    return READING.read_text(encoding="utf-8")


def test_material_tokens_and_sage_accent():
    html = index()
    for marker in (
        "FP143: Material refresh",
        "--bg:#0a0f0b",
        "--surface:#151c16",
        "--brand:#8fa98f",
        "--radius-md:20px",
        "--radius-lg:28px",
        "--ease-spring:cubic-bezier(.2,.9,.25,1.25)",
        "backdrop-filter:blur(16px) saturate(1.35)",
        "border-radius:38% 62% 55% 45% / 48% 40% 60% 52%",
    ):
        assert marker in html, marker


def test_accent_themes_defined():
    html = index()
    for theme in ("lfc", "amber", "violet"):
        assert f'html[data-accent="{theme}"]' in html, theme
    assert "--brand:#e05252" in html  # LFC red
    assert "--brand:#e8b04b" in html  # amber
    assert "--brand:#a78bfa" in html  # violet


def test_accent_picker_in_settings_and_persisted():
    html = index()
    assert "🎨 Appearance" in html
    assert 'id="settings-appearance"' in html
    assert "renderAccentPicker();" in html
    assert "window.kaivorSetAccent" in html
    assert "localStorage.getItem('kaivor-accent')" in html
    assert "localStorage.setItem('kaivor-accent', name)" in html
    for choice in ("'sage'", "'lfc'", "'amber'", "'violet'"):
        assert choice in html, choice
    assert "LFC red" in html


def test_daypart_and_weather_tint():
    html = index()
    for part in ("dawn", "day", "dusk", "night"):
        assert f"'{part}'" in html, part
    assert "data-daypart" in html
    assert "data-weather" in html
    assert "applyWeatherTint" in html


def test_motion_ripple_haptics_and_nav_indicator():
    html = index()
    for marker in (
        "@keyframes fp143-rise",
        "@keyframes fp143-sheet",
        "@keyframes fp143-ripple",
        ".fp143-ripple",
        "#fp143-nav-indicator",
        "moveNavIndicator",
        "navigator.vibrate(8)",
        "animation:fp143-rise .55s var(--ease-spring) both",
        "#articles-container .card:nth-child(8)",
    ):
        assert marker in html, marker


def test_reduced_motion_disables_new_animation():
    html = index()
    block = html.split("FP143: Material refresh", 1)[1]
    assert "@media (prefers-reduced-motion: reduce)" in block
    assert ".fp143-ripple { display:none; }" in block
    assert "animation:none" in block


def test_no_new_external_assets():
    html = index()
    # Leaflet was already there; FP143 adds no libraries or fonts.
    assert html.count("unpkg.com") == 2
    assert "fonts.googleapis" not in html
    assert "cdn." not in html.split("FP143: Material refresh", 1)[1].split("</style>")[0]


def test_existing_flows_preserved():
    html = index()
    for marker in (
        'id="reader-overlay"',
        'id="bottom-nav"',
        'id="nav-hub"',
        'id="nav-reading"',
        'href="/reading"',
        "function showSettings(element)",
        "function closeReader()",
    ):
        assert marker in html, marker


def test_reading_page_matches():
    html = reading()
    for marker in (
        "FP143: Material refresh",
        "--accent:#8fa98f",
        'html[data-accent="lfc"]',
        "localStorage.getItem('kaivor-accent')",
        "@media (prefers-reduced-motion:reduce)",
        'id="bottom-nav"',
        'name="pin"',
    ):
        assert marker in html, marker
