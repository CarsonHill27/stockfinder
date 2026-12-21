"""Web shell smoke test: index.html links the stylesheet and scripts, and the bundled fonts resolve."""
import re

from stockfinder import server


def test_index_stamps_css_and_js():
    server._index_memo.clear()
    html = server._index_html()
    assert re.search(r'/static/css/sf\.css\?v=\d+"', html)
    assert re.search(r'/static/shell\.js\?v=\d+"', html)
    assert re.search(r'/static/app\.js\?v=\d+"', html)
    # load order the current code relies on: registry, then shell, then app
    order = [html.index(s) for s in ("sf-registry.js", "shell.js", "/static/app.js")]
    assert order == sorted(order)


def test_bundled_fonts_resolve():
    web = server.WEB_DIR
    css = (web / "css" / "sf.css").read_text(encoding="utf-8")
    # any font the stylesheet points at should actually ship with the app
    for name in re.findall(r"\.\./fonts/([\w.-]+\.woff2)", css):
        assert (web / "fonts" / name).exists(), name
