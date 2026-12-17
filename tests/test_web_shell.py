"""v3 web shell: the stylesheet, fonts and shell script ship with the app and get cache-busting stamps."""
import re

from stockfinder import server


def test_index_stamps_css_and_js():
    server._index_memo.clear()
    html = server._index_html()
    assert re.search(r'/static/css/sf\.css\?v=\d+"', html)
    assert re.search(r'/static/shell\.js\?v=\d+"', html)
    assert re.search(r'/static/app\.js\?v=\d+"', html)
    # all styling lives in the stylesheet now
    assert "<style>" not in html
    # shell.js must load after the registry and before app.js
    order = [html.index(s) for s in ("sf-registry.js", "shell.js", "/static/app.js")]
    assert order == sorted(order)


def test_bundled_fonts_and_tokens_present():
    web = server.WEB_DIR
    fonts = list((web / "fonts").glob("*.woff2"))
    assert len(fonts) >= 3
    assert sum(f.stat().st_size for f in fonts) < 400_000
    css = (web / "css" / "sf.css").read_text(encoding="utf-8")
    for token in ("--bg:#0D0A1C", "--r-legendary", "--f-display", "--panel:var(--s1)", ".bento", ".span-12"):
        assert token in css
    for f in fonts:
        assert f"../fonts/{f.name}" in css
