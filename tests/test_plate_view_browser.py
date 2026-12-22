"""Real Chromium checks for the website's plate tab, served by frame/dev_site.py."""
import importlib.util
import json
import pathlib

import pytest

pw = pytest.importorskip("playwright.sync_api")
ROOT = pathlib.Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
READY = ("() => { const v = document.querySelector('.plate-view');"
         " return !!v && ['ready', 'empty', 'error'].includes(v.dataset.state); }")


def load_dev_site():
    spec = importlib.util.spec_from_file_location("plate_dev_site", ROOT / "frame" / "dev_site.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Site:
    def __init__(self, hold_atlas=False):
        self.fixture = "cardinal"
        dev_site = load_dev_site()
        self.httpd = dev_site.serve(self.species, port=0, hold_atlas=hold_atlas)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/"

    def species(self):
        return json.loads((FIXTURES / f"plate_site_{self.fixture}.json").read_text())["species"]

    def close(self):
        self.httpd.shutdown()


@pytest.fixture(scope="module")
def site():
    s = Site()
    yield s
    s.close()


@pytest.fixture(scope="module")
def browser():
    with pw.sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()


def open_plate(browser, url, viewport=None, capture=False, wait_until="load"):
    ctx = browser.new_context(viewport=viewport or {"width": 1280, "height": 820}, color_scheme="light")
    script = "localStorage.setItem('bird:view', '3');"
    if capture:
        script += "window.__avianFrameCapture = true;"
    ctx.add_init_script(script)
    page = ctx.new_page()
    page.errors = []
    page.on("pageerror", lambda e: page.errors.append(str(e)))
    page.requested = []
    page.on("request", lambda r: page.requested.append(r.url))
    page.goto(url, wait_until=wait_until)
    return ctx, page


def plate_state(page):
    page.wait_for_function(READY, timeout=15000)
    return page.evaluate("""() => {
      const v = document.querySelector('.plate-view');
      const img = v.querySelector('.plate-img');
      return {state: v.dataset.state, src: img.getAttribute('src') || '',
              loaded: img.complete && img.naturalWidth > 0,
              name: v.querySelector('.plate-name').textContent,
              meta: v.querySelector('.plate-meta').textContent,
              count: v.querySelector('.plate-count').textContent,
              message: v.querySelector('.plate-message-text').textContent,
              collageLink: !v.querySelector('.plate-to-collage').hidden,
              pickerHidden: getComputedStyle(document.querySelector('.window-pick')).visibility === 'hidden',
              title: document.getElementById('staticTitle').textContent,
              tab: document.querySelector('#slider button[aria-current="true"]').dataset.i};
    }""")


def test_shows_the_most_heard_bird_with_a_plate(site, browser):
    site.fixture = "cardinal"
    ctx, page = open_plate(browser, site.url)
    try:
        s = plate_state(page)
        assert s["state"] == "ready" and s["loaded"]
        assert s["src"].endswith("/plates/cardinalis-cardinalis.jpg")
        assert s["name"] == "Northern Cardinal"
        assert s["meta"] == "Plate CLIX \u00b7 Cardinal Grosbeak"
        assert s["count"] == "42 calls in the last 24 hours"
        assert s["pickerHidden"] and s["title"] == "Most Heard" and s["tab"] == "3"
        assert any("action=recent&hours=24" in u for u in page.requested)
        assert not page.errors
    finally:
        ctx.close()


def test_falls_back_to_the_next_bird_with_a_plate(site, browser):
    site.fixture = "fallback"  # top bird (Carolina Chickadee) has no plate
    ctx, page = open_plate(browser, site.url)
    try:
        s = plate_state(page)
        assert s["state"] == "ready"
        assert s["src"].endswith("/plates/cyanocitta-cristata.jpg")
        assert s["name"] == "Blue Jay"
        assert not page.errors
    finally:
        ctx.close()


def test_friendly_message_when_no_bird_has_a_plate(site, browser):
    site.fixture = "none"
    ctx, page = open_plate(browser, site.url)
    try:
        s = plate_state(page)
        assert s["state"] == "empty"
        assert "has an Audubon plate yet" in s["message"]
        assert s["collageLink"]
        page.click(".plate-to-collage")
        page.wait_for_function("() => document.querySelector('#slider button[aria-current=\"true\"]').dataset.i === '0'")
        assert not page.evaluate("document.body.classList.contains('plate-view-active')")
        assert not page.errors
    finally:
        ctx.close()


def test_message_when_nothing_was_heard(site, browser):
    site.fixture = "empty"
    ctx, page = open_plate(browser, site.url)
    try:
        s = plate_state(page)
        assert s["state"] == "empty"
        assert s["message"] == "No birds heard in the last 24 hours."
        assert not s["collageLink"]
        assert not page.errors
    finally:
        ctx.close()


@pytest.mark.parametrize("viewport", [{"width": 390, "height": 844}, {"width": 360, "height": 640},
                                      {"width": 844, "height": 390}])
def test_fits_a_phone_screen(site, browser, viewport):
    site.fixture = "cardinal"
    ctx, page = open_plate(browser, site.url, viewport=viewport)
    try:
        assert plate_state(page)["state"] == "ready"
        # The views slide into place (~480 ms); measure once #v3 has arrived.
        page.wait_for_function("() => Math.abs(document.getElementById('v3').getBoundingClientRect().left) < 1")
        page.wait_for_timeout(100)
        box = page.evaluate("""() => {
          const r = e => e.getBoundingClientRect();
          const img = document.querySelector('.plate-img');
          // object-fit: contain: work out the painted picture inside the box.
          const b = r(img), s = Math.min(b.width / img.naturalWidth, b.height / img.naturalHeight);
          const w = img.naturalWidth * s, h = img.naturalHeight * s;
          return {scrollW: document.documentElement.scrollWidth, clientW: document.documentElement.clientWidth,
                  pic: {left: b.left + (b.width - w) / 2, right: b.left + (b.width + w) / 2,
                        top: b.top + (b.height - h) / 2, bottom: b.top + (b.height + h) / 2, w, h},
                  head: r(document.querySelector('.static-head')).bottom,
                  caption: r(document.querySelector('.plate-caption')),
                  slider: r(document.getElementById('slider')).top,
                  vw: innerWidth};
        }""")
        assert box["scrollW"] <= box["clientW"], "page scrolls sideways"
        pic = box["pic"]
        assert pic["left"] >= 0 and pic["right"] <= box["vw"]
        assert pic["top"] >= box["head"] - 1, "plate runs under the title"
        assert box["caption"]["bottom"] <= box["slider"] + 1, "caption hidden behind the tab bar"
        assert pic["bottom"] <= box["slider"] + 1, "plate hidden behind the tab bar"
        beside = box["caption"]["left"] >= pic["right"] - 1  # short landscape screens
        assert beside or pic["bottom"] <= box["caption"]["top"] + 1, "caption overlaps the plate"
        assert pic["h"] >= 150, "plate is too small to see"
        assert not page.errors
    finally:
        ctx.close()


def test_frame_capture_leaves_the_plate_view_inert(site, browser):
    site.fixture = "cardinal"
    ctx, page = open_plate(browser, site.url, capture=True)
    try:
        page.wait_for_load_state("networkidle")
        assert page.evaluate("document.querySelector('#v3 .plate-view')") is None
        assert not any("/assets/plate/plates/" in u for u in page.requested)
        assert not any("hours=24" in u and "action=recent" in u and "plate" in u for u in page.requested)
        assert not page.errors
    finally:
        ctx.close()


def test_tapping_the_name_before_the_atlas_has_loaded_opens_the_postcard(browser):
    held = Site(hold_atlas=True)  # the Atlas's lifelist call waits until released
    ctx = None
    try:
        held.fixture = "cardinal"
        # Held API calls keep the load event pending, so start once the DOM is ready.
        ctx, page = open_plate(browser, held.url, wait_until="domcontentloaded")
        assert plate_state(page)["state"] == "ready"
        assert page.evaluate("!document.querySelector('#atlasGrid .bird-card')"), "atlas loaded too early"
        page.click(".plate-name")
        page.wait_for_function(
            "() => document.getElementById('postcard-modal').getAttribute('aria-hidden') === 'false'",
            timeout=8000)
        common = page.evaluate("document.getElementById('modalCommon').textContent")
        assert common in ("Northern Cardinal", "Cardinalis cardinalis"), common
        assert page.evaluate("document.querySelector('.plate-name').getAttribute('aria-busy')") is None
        page.request.get(held.url + "__release")
        page.wait_for_timeout(1500)
        assert not page.errors, page.errors
    finally:
        if ctx is not None:
            ctx.close()
        held.close()
