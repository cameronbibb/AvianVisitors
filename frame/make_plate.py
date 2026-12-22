#!/usr/bin/env python3
"""Add one Audubon plate to the website's plate set.

Takes a full-resolution scan, fits it within 1200x1600 at its own aspect ratio
(no padding: the website letterboxes with CSS and the frame pads with its own
paper colour), saves it as an sRGB progressive JPEG named after the species
slug, and records it in plates/index.json.

  python make_plate.py plate-159-cardinal-grosbeak.jpg \
      --sci "Cardinalis cardinalis" --title "Cardinal Grosbeak" --plate 159 \
      --source https://www.audubon.org/birds-of-america/cardinal-grosbeak
"""
from __future__ import annotations

import argparse
import io
import json
import os
import re
import tempfile

from PIL import Image, ImageCms, ImageOps

MAX_W, MAX_H = 1200, 1600
QUALITY = 88
HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_OUT = os.path.join(HERE, "..", "avian", "frontend", "assets", "plate", "plates")


def slugify(sci):
    """Same as display.py's slugify."""
    return re.sub(r"[^a-z0-9]+", "-", sci.lower()).strip("-")


def to_srgb(img):
    """Convert an embedded colour profile to sRGB, then drop it."""
    icc = img.info.get("icc_profile")
    if icc:
        try:
            src = ImageCms.ImageCmsProfile(io.BytesIO(icc))
            img = ImageCms.profileToProfile(img, src, ImageCms.createProfile("sRGB"), outputMode="RGB")
        except (ImageCms.PyCMSError, OSError):
            pass
    return img.convert("RGB")


def fit_plate(img):
    img = to_srgb(ImageOps.exif_transpose(img))
    if img.width > MAX_W or img.height > MAX_H:
        img = ImageOps.contain(img, (MAX_W, MAX_H), Image.LANCZOS)
    return img


def _atomic_write(path, data):
    directory = os.path.dirname(path)
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=".tmp-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def add_plate(src, sci, title, plate, source="", out_dir=DEFAULT_OUT):
    slug = slugify(sci)
    if not slug:
        raise ValueError("scientific name gives an empty slug")
    if source and not source.startswith("https://www.audubon.org/"):
        raise ValueError("source must be an https://www.audubon.org/ page")
    os.makedirs(out_dir, exist_ok=True)
    with Image.open(src) as raw:
        img = fit_plate(raw)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=QUALITY, progressive=True, optimize=True)
    filename = slug + ".jpg"
    _atomic_write(os.path.join(out_dir, filename), buf.getvalue())

    index_path = os.path.join(out_dir, "index.json")
    try:
        with open(index_path, encoding="utf-8") as f:
            index = json.load(f)
    except FileNotFoundError:
        index = {"version": 1, "plates": {}}
    entry = {"file": filename, "title": title, "plate": int(plate),
             "width": img.width, "height": img.height}
    if source:
        entry["source"] = source
    index["plates"][slug] = entry
    index["plates"] = dict(sorted(index["plates"].items()))
    _atomic_write(index_path, (json.dumps(index, indent=2, ensure_ascii=False) + "\n").encode())
    return slug, img.size, len(buf.getvalue())


def main():
    ap = argparse.ArgumentParser(description="Add an Audubon plate to the website's plate set.")
    ap.add_argument("image", help="full-resolution plate scan")
    ap.add_argument("--sci", required=True, help="scientific name, e.g. 'Cardinalis cardinalis'")
    ap.add_argument("--title", required=True, help="Audubon's plate title, e.g. 'Cardinal Grosbeak'")
    ap.add_argument("--plate", required=True, type=int, help="plate number, e.g. 159")
    ap.add_argument("--source", default="", help="audubon.org page for the plate")
    ap.add_argument("--out-dir", default=DEFAULT_OUT)
    a = ap.parse_args()
    slug, size, nbytes = add_plate(a.image, a.sci, a.title, a.plate, a.source, a.out_dir)
    print(f"{slug}: {size[0]}x{size[1]}, {nbytes // 1024} KB")


if __name__ == "__main__":
    main()
