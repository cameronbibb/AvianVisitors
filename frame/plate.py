"""Plate mode: the Audubon *Birds of America* plate of the most-heard bird.

display.py imports this only when ``mode = "plate"``, so collage mode never
loads it. The bird is chosen by the same rule as the website's plate tab
(avian/frontend/assets/plate/plate-view.js); both are tested against
tests/fixtures/plate_selection_cases.json.

Errors are split into two kinds, because display.py treats them differently:

* temporary: a timeout, refused or dropped connection, or HTTP 5xx while
  fetching. A plate already on the panel stays up for a while.
* permanent: anything else, including HTTP 4xx, bad JSON, a malformed index,
  and every image decode failure. The frame shows the collage at once.

HTTPError and Pillow's decode errors are both OSError subclasses, so the
order matters: HTTPError is classified before the OSError catch-all, and
decoding runs separately from fetching, on bytes already in memory, so a
decode failure can never be mistaken for a network one.
"""
from __future__ import annotations

import functools
import hashlib
import http.client
import io
import json
import math
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

from PIL import Image

from display import PANEL_H, PANEL_W, _paper, slugify

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
FILE_RE = re.compile(r"^[a-z0-9][a-z0-9-]*\.jpg$")
INDEX_LIMIT = 1_000_000
IMAGE_LIMIT = 20_000_000
MIN_SIDE, MAX_SIDE = 200, 6000
MAX_MARGIN = 0.4
OUTAGE_FILE = "plate-outage.json"
CHECKOUT_PLATES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                               "avian", "frontend", "assets", "plate", "plates")


class PlateError(Exception):
    """Why a plate can't be shown. ``temporary`` is True for a network
    hiccup worth riding out, False for anything that needs the collage now."""

    def __init__(self, reason, temporary=False):
        super().__init__(reason)
        self.temporary = temporary


def classify(exc):
    """True if ``exc`` is a temporary fetch failure. HTTPError comes first:
    it is an OSError, but only 5xx is temporary."""
    seen = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        if isinstance(exc, PlateError):
            return exc.temporary
        if isinstance(exc, urllib.error.HTTPError):
            return 500 <= exc.code <= 599
        if isinstance(exc, (FileNotFoundError, IsADirectoryError, NotADirectoryError, PermissionError)):
            return False  # a local plates folder that isn't there: a config problem
        if isinstance(exc, (urllib.error.URLError, TimeoutError, ConnectionError,
                            http.client.HTTPException, OSError)):
            return True
        exc = exc.__cause__  # e.g. BirdWeatherError("lookup failed") from URLError
    return False


# --- where plates come from -----------------------------------------------------
def plates_source(cfg):
    """``plates_url`` if set; else the mic's plate folder, or this checkout's
    copy when the birds come from BirdWeather (there is no mic to ask)."""
    src = cfg.get("plates_url") or ""
    if isinstance(src, str) and src.strip():
        return src.strip()
    if cfg.get("species_source") == "birdweather":
        return CHECKOUT_PLATES
    return cfg["base_url"].rstrip("/") + "/assets/plate/plates/"


def fetch_bytes(src, name, timeout, auth=None, limit=IMAGE_LIMIT):
    """Read ``name`` from a plates URL or folder. Network and file I/O only:
    raises the raw exception, never decodes."""
    if re.match(r"^https?://", src):
        url = urllib.parse.urljoin(src if src.endswith("/") else src + "/", name)
        req = urllib.request.Request(url, headers={"User-Agent": "AvianVisitors-frame/1.0"})
        if auth:
            req.add_header("Authorization", auth)
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = r.read(limit + 1)
    else:
        with open(os.path.join(os.path.expanduser(src), name), "rb") as f:
            data = f.read(limit + 1)
    if len(data) > limit:
        raise PlateError(f"{name} is larger than {limit} bytes")
    return data


def _get(src, name, timeout, auth, limit):
    try:
        return fetch_bytes(src, name, timeout, auth, limit)
    except PlateError:
        raise
    except Exception as exc:
        raise PlateError(f"could not fetch {name} ({exc})", classify(exc)) from exc


# --- index and selection -----------------------------------------------------------
def valid_plates(index):
    """The index entries the website would accept, in index order."""
    plates = index.get("plates") if isinstance(index, dict) else None
    if not isinstance(plates, dict):
        return {}
    return {slug: entry for slug, entry in plates.items()
            if isinstance(slug, str) and SLUG_RE.match(slug) and isinstance(entry, dict)
            and isinstance(entry.get("file"), str) and FILE_RE.match(entry["file"])}


def load_index(src, timeout, auth=None):
    data = _get(src, "index.json", timeout, auth, INDEX_LIMIT)
    try:
        index = json.loads(data)
    except ValueError as exc:
        raise PlateError(f"plate index is not valid JSON ({exc})") from exc
    if not isinstance(index, dict) or not isinstance(index.get("plates"), dict):
        raise PlateError("plate index has no plates object")
    return index


def _count(n):
    """JavaScript ``parseInt(n, 10)``, then a missing, zero or junk count is 1."""
    if isinstance(n, bool) or n is None:
        return 1
    if isinstance(n, int):
        v = n
    elif isinstance(n, float):
        if not math.isfinite(n):
            return 1
        v = int(n)
    elif isinstance(n, str):
        m = re.match(r"\s*([+-]?\d+)", n)
        v = int(m.group(1)) if m else 0
    else:
        return 1
    return v if v > 0 else 1


def _by_code(a, b):
    return (a > b) - (a < b)


def _compare(a, b):
    return (b["n"] - a["n"]) or _by_code(b["last_seen"], a["last_seen"]) or _by_code(a["sci"], b["sci"])


def select_plate(species, index):
    """Most calls wins; ties go to the most recently heard, then to the
    scientific name. Only birds with a valid plate count. None if none has one."""
    if not isinstance(species, list):
        return None
    plates = valid_plates(index)
    candidates = []
    for row in species:
        if not isinstance(row, dict) or not isinstance(row.get("sci"), str):
            continue
        slug = slugify(row["sci"])
        if not slug or slug not in plates:
            continue
        candidates.append({
            "sci": row["sci"],
            "com": row["com"] if isinstance(row.get("com"), str) else "",
            "n": _count(row.get("n")),
            "last_seen": row["last_seen"] if isinstance(row.get("last_seen"), str) else "",
            "slug": slug,
            "plate": plates[slug],
        })
    candidates.sort(key=functools.cmp_to_key(_compare))
    return candidates[0] if candidates else None


def plate_signature(slug, entry):
    """Changes when the chosen plate (or its index entry) changes, never with call counts."""
    material = json.dumps([slug, entry], sort_keys=True, separators=(",", ":"))
    return "plate:" + hashlib.sha256(material.encode()).hexdigest()[:16]


# --- image -------------------------------------------------------------------------
def load_image(src, entry, timeout, auth=None):
    """Fetch the plate's bytes. The file name is checked again here, so a
    path never reaches the network or the disk unvalidated."""
    name = entry.get("file") if isinstance(entry, dict) else None
    if not isinstance(name, str) or not FILE_RE.match(name):
        raise PlateError(f"plate file name {name!r} is not allowed")
    return _get(src, name, timeout, auth, IMAGE_LIMIT)


def decode_plate(data, name="plate"):
    """Decode in memory. Every failure here is permanent: an undecodable,
    truncated or wrongly sized file won't fix itself on the next run."""
    try:
        img = Image.open(io.BytesIO(data))
        img.load()  # decode now, so a truncated file fails here
        w, h = img.size
        if min(w, h) < MIN_SIDE:
            raise ValueError(f"{w}x{h} is too small")
        if max(w, h) > MAX_SIDE:
            raise ValueError(f"{w}x{h} is too large")
        return img.convert("RGB")
    except Exception as exc:
        raise PlateError(f"could not decode {name} ({exc})") from exc


def plate_margin(cfg):
    value = cfg.get("plate_margin", 0.0)
    if isinstance(value, bool) or not isinstance(value, (int, float)) \
            or not math.isfinite(value) or not 0 <= value <= MAX_MARGIN:
        print(f"plate_margin must be a number from 0 to {MAX_MARGIN}, not {value!r}; using 0",
              file=sys.stderr)
        return 0.0
    return float(value)


def compose(img, margin):
    """Scale the plate as large as fits inside the panel minus the margin
    (never cropped) and centre it on the plate's own paper colour."""
    m = round(PANEL_W * margin)
    box_w, box_h = PANEL_W - 2 * m, PANEL_H - 2 * m
    s = min(box_w / img.width, box_h / img.height)
    nw = min(box_w, max(1, round(img.width * s)))
    nh = min(box_h, max(1, round(img.height * s)))
    canvas = Image.new("RGB", (PANEL_W, PANEL_H), _paper(img))
    canvas.paste(img.resize((nw, nh), Image.LANCZOS), ((PANEL_W - nw) // 2, (PANEL_H - nh) // 2))
    return canvas


# --- outage clock ---------------------------------------------------------------------
class Outage:
    """When temporary failures began, in ``{cache}/plate-outage.json``.
    Plate mode only; state.json is never touched."""

    def __init__(self, cache):
        self.path = os.path.join(os.path.expanduser(cache), OUTAGE_FILE)

    def since(self):
        try:
            with open(self.path) as f:
                value = json.load(f)["since"]
            return float(value) if math.isfinite(float(value)) else None
        except Exception:
            return None

    def start(self, now):
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w") as f:
            json.dump({"since": now}, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.path)

    def clear(self):
        try:
            os.remove(self.path)
        except FileNotFoundError:
            pass
