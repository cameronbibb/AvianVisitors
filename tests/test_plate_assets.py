"""The plate view's files, its plate set, and the Caddy overlay that publishes them."""
import json
import os
import pathlib
import re
import shutil
import socket
import subprocess
import tempfile
import time
import urllib.error
import urllib.request

import pytest
from PIL import Image

ROOT = pathlib.Path(__file__).resolve().parents[1]
PLATE_DIR = ROOT / "avian/frontend/assets/plate"
PLATES = PLATE_DIR / "plates"
OVERLAY = ROOT / "frame/deploy/plate-overlay.caddy"
CADDYFILE_SCRIPT = ROOT / "scripts/update_caddyfile.sh"
SITE_OVERLAY = "/etc/caddy/avian-site-overlay.caddy"


def slugify(sci):
    """Same as frame/display.py."""
    return re.sub(r"[^a-z0-9]+", "-", sci.lower()).strip("-")


def overlay_regex():
    text = OVERLAY.read_text()
    match = re.search(r"^@publicPlate path_regexp publicPlate (\S+)$", text, re.M)
    assert match, "plate-overlay.caddy lost its @publicPlate matcher"
    return re.compile(match.group(1))


def load_index():
    return json.loads((PLATES / "index.json").read_text())


def test_index_entries_have_fitted_jpegs():
    index = load_index()
    assert index["version"] == 1
    assert index["plates"], "no plates listed"
    for slug, entry in index["plates"].items():
        assert slug == slugify(slug), slug
        assert entry["file"] == slug + ".jpg"
        assert isinstance(entry["title"], str) and entry["title"]
        assert isinstance(entry["plate"], int) and 1 <= entry["plate"] <= 435
        assert entry.get("source", "https://www.audubon.org/").startswith("https://www.audubon.org/")
        with Image.open(PLATES / entry["file"]) as img:
            assert img.format == "JPEG"
            assert img.mode == "RGB"
            assert img.width <= 1200 and img.height <= 1600, slug
            assert max(img.width / 1200, img.height / 1600) > 0.99, f"{slug} is not fitted to 1200x1600"
            assert (entry["width"], entry["height"]) == img.size


def test_no_unlisted_or_unexpected_files():
    listed = {entry["file"] for entry in load_index()["plates"].values()}
    on_disk = {p.name for p in PLATES.iterdir() if not p.name.startswith(".")}
    assert on_disk == listed | {"index.json"}
    top = {p.name for p in PLATE_DIR.iterdir() if not p.name.startswith(".")}
    assert top == {"plate-view.js", "plate-view.css", "plates"}


def test_overlay_publishes_every_plate_file_and_nothing_else():
    rx = overlay_regex()
    for path in PLATE_DIR.rglob("*"):
        if path.is_file() and not path.name.startswith("."):
            url = "/assets/" + path.relative_to(PLATE_DIR.parent).as_posix()
            assert rx.match(url), f"{url} would 404 on the mic"
    for url in ("/assets/plate/x.php", "/assets/plate/plates/x.php", "/assets/plate/a/b.jpg",
                "/assets/plate/../stamp/x.jpg", "/assets/plate/.hidden.jpg", "/assets/plate/X.JPG",
                "/assets/plate/plates/index.json.bak", "/assets/stamp/owl.jpg", "/assets/plate/"):
        assert not rx.match(url), url


def test_update_caddyfile_still_imports_the_overlay_first():
    """Guards against an upstream change that would silently drop the overlay."""
    script = CADDYFILE_SCRIPT.read_text()
    assert f"site_overlay={SITE_OVERLAY}" in script
    assert 'site_overlay_import="  import $site_overlay"' in script
    site = script.index("http:// {\n${site_overlay_import}")
    assets_404 = script.index("handle /assets/* {\n    respond 404")
    assert site < assets_404


# --- real Caddy (skipped unless a caddy binary is available) ---------------
def caddy_binary():
    return os.environ.get("CADDY_BIN") or shutil.which("caddy")


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def status(url):
    try:
        with urllib.request.urlopen(url, timeout=5) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


@pytest.mark.skipif(not caddy_binary(), reason="needs a caddy binary on PATH or in CADDY_BIN")
def test_real_caddy_serves_plates_and_keeps_other_assets_private():
    # The /assets and /avian/assets rules, copied verbatim from the generator,
    # with the overlay imported first exactly where update_caddyfile.sh puts it.
    script = CADDYFILE_SCRIPT.read_text()
    start = script.index("  # Only finished bird PNGs")
    end = script.index("  # Only the reviewed production API")
    rules = script[start:end]
    assert "${" not in rules
    with tempfile.TemporaryDirectory() as tmp:
        tmp = pathlib.Path(tmp)
        web = tmp / "web"
        (web / "assets").mkdir(parents=True)
        (web / "assets/plate").symlink_to(PLATE_DIR)  # link_webroot.sh links assets/ the same way
        (web / "assets/stamp").mkdir()
        (web / "assets/stamp/private.png").write_bytes(b"x")
        (web / "assets/plate-private.txt").write_text("x")
        overlay = tmp / "avian-site-overlay.caddy"
        overlay.write_text(OVERLAY.read_text())
        port = free_port()
        (tmp / "Caddyfile").write_text(
            "{\n  admin off\n  auto_https off\n  persist_config off\n}\n"
            f"http://127.0.0.1:{port} {{\n  import {overlay}\n  root * {web}\n\n{rules}"
            "  handle {\n    respond 404\n  }\n}\n")
        proc = subprocess.Popen([caddy_binary(), "run", "--config", str(tmp / "Caddyfile"),
                                 "--adapter", "caddyfile"], stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, cwd=tmp, env={**os.environ, "HOME": str(tmp)})
        try:
            base = f"http://127.0.0.1:{port}"
            for _ in range(100):
                try:
                    status(base + "/")
                    break
                except OSError:
                    time.sleep(0.05)
            else:
                pytest.fail("caddy did not start: " + proc.stdout.read1(4000).decode(errors="replace"))
            for entry in load_index()["plates"].values():
                assert status(f"{base}/assets/plate/plates/{entry['file']}") == 200
            for path in ("plate-view.js", "plate-view.css", "plates/index.json"):
                assert status(f"{base}/assets/plate/{path}") == 200, path
            for path in ("/assets/plate/plates/missing.jpg", "/assets/plate/x.php",
                         "/assets/plate-private.txt", "/assets/stamp/private.png"):
                assert status(base + path) == 404, path
            with urllib.request.urlopen(base + "/assets/plate/plates/index.json") as r:
                assert r.headers["X-Content-Type-Options"] == "nosniff"
        finally:
            proc.terminate()
            proc.wait(timeout=10)
