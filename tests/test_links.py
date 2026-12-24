import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from brain_kit.web import CannotFetch, check_url


class Site(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/private":
            self.send_response(403)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(b"<title>Kites</title><article><h2>Lift</h2><p>" + b"A kite needs steady wind to stay up. " * 6 + b"</p></article>")

    def log_message(self, *a):
        pass


@pytest.fixture
def site(monkeypatch):
    monkeypatch.setenv("BRAIN_ALLOW_LOCAL_URLS", "1")
    s = HTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{s.server_port}"
    s.shutdown()


def test_link_is_saved_with_date_and_address(world, site):
    assert world.cli("add", site + "/kites") == 0
    world.run()
    snap = next(p for p in (world.v / "raw/study").glob("*.md"))
    text = snap.read_text()
    assert "steady wind" in text and f"url: {site}/kites" in text and "saved:" in text
    assert "steady wind" in world.prompts()
    page = next((world.v / "wiki/study").glob("*.md")).read_text()
    assert site in page and snap.name in page


def test_blocked_link_is_kept_as_pending(world, site):
    world.drop("read later.txt", site + "/private\n")
    world.run()
    page = (world.v / "wiki/study/notes-on-read-later.md").read_text()
    assert "status: pending" in page and site + "/private" in page
    assert (world.v / "raw/study/read later.txt").exists()


@pytest.mark.parametrize("url", ["http://127.0.0.1/x", "http://localhost:8080", "http://192.168.1.1/", "file:///etc/passwd", "http://[::1]/"])
def test_private_addresses_are_refused(url):
    with pytest.raises(CannotFetch):
        check_url(url)


def test_refiling_after_undo_keeps_the_saved_page(world, site):
    world.drop("kites.url", f"[InternetShortcut]\nURL={site}/kites\n")
    world.run()
    assert world.cli("undo") == 0 and not list((world.v / "raw/study").glob("*.md"))
    assert world.cli("review", "accept", str(world.item("kites.url")["id"]), "--area", "personal") == 0
    assert "steady wind" in next((world.v / "raw/personal").glob("*.md")).read_text()
