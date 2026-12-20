from __future__ import annotations

import functools
import http.server
import threading
from pathlib import Path

import pytest

DIST_DIR = Path(__file__).resolve().parent.parent / "frontend" / "dist"


def test_browser_dist_renders_without_runtime_errors():
    """Browser smoke test: built frontend/dist renders in headless Chromium with zero uncaught page errors."""
    if not DIST_DIR.exists() or not (DIST_DIR / "index.html").exists():
        pytest.skip("frontend/dist not built yet")

    playwright_mod = pytest.importorskip("playwright.sync_api")
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(DIST_DIR))

    class _QuietHandler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(DIST_DIR), **kwargs)

        def log_message(self, format, *args):
            return

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _QuietHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    page_errors = []
    try:
        with playwright_mod.sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page()
            page.on("pageerror", lambda err: page_errors.append(str(err)))
            page.goto(f"http://127.0.0.1:{port}/", wait_until="domcontentloaded", timeout=15000)
            page.wait_for_timeout(1200)
            body_text = page.inner_text("body")
            browser.close()
    finally:
        server.shutdown()
        server.server_close()

    assert page_errors == [], f"Uncaught browser page errors: {page_errors}"
    assert "AU" in body_text or "Nirnay" in body_text or len(body_text.strip()) > 0
