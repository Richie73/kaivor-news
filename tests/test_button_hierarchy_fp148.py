"""FP148: story-card action button hierarchy.

Richie chose "Keep them, add the hierarchy tweak": Open in
Chrome/app is the filled primary action, Subscription and
Summarise pasted text are quieter outlined secondaries, and the
subscription label is shortened with the publisher kept.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def index():
    return (ROOT / "templates" / "index.html").read_text(encoding="utf-8")


def test_primary_in_both_render_paths_and_reader():
    html = index()
    # Server-rendered card + JS-rendered card + reader top/bottom.
    assert html.count('class="btn-link btn-primary"') == 4
    assert '{% if article.app_link %}Open in app{% else %}Open in Chrome{% endif %}' in html
    assert '${article.app_link ? "Open in app" : "Open in Chrome"}' in html
    assert 'id="reader-chrome-link" class="btn-link btn-primary"' in html
    assert 'id="reader-chrome-link-bottom" class="btn-link btn-primary"' in html


def test_secondary_actions_and_shortened_label():
    html = index()
    # Summarise pasted text in both render paths.
    assert html.count(
        '<button class="btn-secondary" onclick="openManualTextBrief(this)">'
        "Summarise pasted text</button>") == 2
    # Shortened subscription label, publisher kept, both paths.
    assert "Subscription · {{ article_subscription_access(article).publisher }}" in html
    assert "Subscription · ${escapeHtml(match[1])}" in html
    assert "Subscription Reader" not in html
    # Tooltips retained.
    assert 'title="{{ article_subscription_access(article).label }}"' in html
    assert 'title="Open using your existing subscription"' in html
    # FP164: +1 for Unlock via Freedium joining the secondary style.
    assert html.count('class="btn-link btn-secondary"') == 3


def test_hierarchy_css_themes_and_touch_target():
    html = index()
    css = html.split("FP148: story-card action hierarchy")[1].split("</style>")[0]
    assert ".btn-primary {" in css and "var(--brand)" in css
    assert "color:var(--on-brand)" in css and "font-weight:600" in css
    assert ".btn-secondary {" in css and "border:1px solid" in css
    # Newspaper darkens the seed for readable paper-white text;
    # Retro LED keeps red fill with on-brand text.
    assert 'html[data-theme="newspaper"] .btn-primary' in css
    assert 'html[data-theme="led"] .btn-primary' in css
    assert "min-height:var(--touch-min)" in css
    # Press squash from FP146 still applies to all buttons.
    assert "button:active, .btn-link:active { transform:scale(.94)" in html


def test_fp147_nav_glyphs_preserved():
    html = index()
    assert re.findall(r'class="nav-icon">([^<]+)<', html) == \
        ["🌅", "📰", "🌤️", "💬", "★", "📚"]
