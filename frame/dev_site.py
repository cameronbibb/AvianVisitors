#!/usr/bin/env python3
"""Run the mic's website on this computer, with no mic.

Serves the checkout's avian/frontend exactly as the mic links it (index.html at
/, assets/ under /assets/), and fakes the station APIs:

  birdnet-api.php?action=recent  -> a fixture's species list (--fixture), or live
                                    BirdWeather detections near a ZIP (--zip)
  bundle-assets.php              -> 404, so the collage uses the included dims/masks
  other API calls                -> {} (the same stand-in shoot.py uses)
  cutout.php / illustrations     -> the local illustration, else GitHub's copy

  python dev_site.py --fixture ../tests/fixtures/plate_site_cardinal.json
  python dev_site.py --zip 94107 --lan      # reachable from a phone on the same Wi-Fi

--hold-atlas keeps the `lifelist` call (the Atlas's data) waiting until
/__release is requested, to test what the page does before the Atlas has
loaded. Only that one call is held: holding more would fill the browser's six
connections per host and stall unrelated requests.
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import os
import pathlib
import re
import socket
import subprocess
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parent
FRONTEND = REPO / "avian" / "frontend"
ILLUSTRATIONS = REPO / "avian" / "assets" / "illustrations"
FAVICON = REPO / "avian" / "assets" / "favicon.png"
RAW_ILLUSTRATIONS = ("https://raw.githubusercontent.com/Twarner491/AvianVisitors/"
                     "avian-visitors/avian/assets/illustrations/")

mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("font/ttf", ".ttf")
mimetypes.add_type("image/webp", ".webp")


def slugify(sci):
    return re.sub(r"[^a-z0-9]+", "-", sci.lower()).strip("-")


def species_source(args):
    """Return a zero-argument function giving the current species list."""
    if args.fixture:
        path = pathlib.Path(args.fixture)

        def from_fixture():  # re-read each time, so editing the fixture needs no restart
            data = json.loads(path.read_text(encoding="utf-8"))
            return data["species"] if isinstance(data, dict) else data
        return from_fixture
    sys.path.insert(0, str(HERE))
    import birdweather
    cache = {}

    def from_birdweather():
        if "species" not in cache:
            cache["species"] = birdweather.species_for_zip(args.zip, country=args.bw_country, days=args.bw_days)
        return cache["species"]
    return from_birdweather


def make_handler(get_species, hold_atlas):
    released = threading.Event()
    if not hold_atlas:
        released.set()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *a):
            if os.environ.get("DEV_SITE_LOG"):
                super().log_message(fmt, *a)

        def send(self, status, body=b"", ctype="text/plain; charset=utf-8", headers=None):
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def send_json(self, data, status=200):
            self.send(status, json.dumps(data).encode(), "application/json; charset=utf-8")

        def send_file(self, path):
            try:
                body = path.read_bytes()
            except OSError:
                return self.send(404, b"not found")
            ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            self.send(200, body, ctype)

        def illustration(self, slug):
            local = ILLUSTRATIONS / (slug + ".png")
            if re.fullmatch(r"[a-z0-9][a-z0-9-]*", slug) and local.is_file():
                return self.send_file(local)
            return self.send(302, headers={"Location": RAW_ILLUSTRATIONS + slug + ".png"})

        def do_HEAD(self):
            self.do_GET()

        def do_GET(self):
            url = urllib.parse.urlsplit(self.path)
            path = urllib.parse.unquote(url.path)
            query = urllib.parse.parse_qs(url.query)

            if path == "/__release":
                released.set()
                return self.send(200, b"released")
            if path == "/avian/api/birdnet-api.php":
                action = (query.get("action") or [""])[0]
                if action == "recent":
                    hours = int((query.get("hours") or ["24"])[0] or 24)
                    try:
                        species = get_species()
                    except Exception as error:  # show the failure the way the mic would
                        return self.send_json({"error": str(error)}, 502)
                    return self.send_json({"hours": hours, "species": species, "as_of": ""})
                if action == "lifelist":
                    released.wait(timeout=120)
                return self.send_json({})
            if path == "/avian/api/cutout.php":
                sci = (query.get("sci") or [""])[0]
                pose = (query.get("pose") or ["1"])[0]
                slug = slugify(sci) + ("" if pose in ("", "1") else "-" + pose)
                return self.illustration(slug)
            if path.startswith("/avian/assets/illustrations/") and path.endswith(".png"):
                return self.illustration(path.rsplit("/", 1)[1][:-4])
            if path == "/avian/api/bundle-assets.php":
                # Like a station from before downloadable bundles: the collage
                # then uses the included dims.json/masks.json, which are here.
                # Empty body: apt.js never reads a 404's body, and an unread
                # one keeps the request open in Chromium (no network idle).
                return self.send(404)
            if path.startswith("/avian/api/"):
                return self.send_json({})
            if path in ("/favicon.png", "/favicon.ico"):
                return self.send_file(FAVICON)
            if path in ("", "/"):
                path = "/index.html"
            target = (FRONTEND / path.lstrip("/")).resolve()
            if FRONTEND.resolve() not in target.parents or not target.is_file():
                return self.send(404, b"not found")
            return self.send_file(target)

    return Handler


class QuietServer(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        # A browser that closes or navigates mid-response is normal here.
        if isinstance(sys.exc_info()[1], (BrokenPipeError, ConnectionResetError)):
            return
        super().handle_error(request, client_address)


def lan_addresses():
    """Names a phone on the same Wi-Fi can reach: the Bonjour .local name
    (socket.gethostname() is often a bare name phones can't resolve) and the
    LAN IP, found by asking the OS which interface would route outward (a UDP
    connect sends no packets)."""
    out = []
    try:
        name = subprocess.run(["scutil", "--get", "LocalHostName"], capture_output=True,
                              text=True, timeout=2).stdout.strip()
        if name:
            out.append(f"{name}.local")
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            ip = s.getsockname()[0]
        if not ip.startswith("127."):
            out.append(ip)
    except OSError:
        pass
    return out or [socket.gethostname()]


def serve(get_species, host="127.0.0.1", port=8000, hold_atlas=False):
    """Start the server on a daemon thread and return it (port 0 picks a free port)."""
    httpd = QuietServer((host, port), make_handler(get_species, hold_atlas))
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


def main():
    ap = argparse.ArgumentParser(description="Serve the bird website locally with fake station data.")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--fixture", help="JSON file with a species list ({\"species\": [...]})")
    src.add_argument("--zip", help="use live BirdWeather detections near this ZIP")
    ap.add_argument("--bw-days", type=int, default=1, help="BirdWeather lookback in days (default 1)")
    ap.add_argument("--bw-country", default="us")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--lan", action="store_true", help="listen on all interfaces so a phone can connect")
    ap.add_argument("--hold-atlas", action="store_true", help="hold the Atlas's lifelist call until /__release")
    a = ap.parse_args()
    host = "0.0.0.0" if a.lan else "127.0.0.1"
    httpd = serve(species_source(a), host, a.port, a.hold_atlas)
    print(f"serving http://127.0.0.1:{httpd.server_address[1]}/", flush=True)
    if a.lan:
        port = httpd.server_address[1]
        for address in lan_addresses():
            print(f"on your phone: http://{address}:{port}/", flush=True)
        print("(same Wi-Fi; macOS may ask to allow incoming connections)", flush=True)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        httpd.shutdown()


if __name__ == "__main__":
    main()
