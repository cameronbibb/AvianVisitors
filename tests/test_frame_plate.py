"""Frame plate mode: the Audubon plate of the most-heard bird, full screen.

Covers selection parity with the website, layout, error classification, the
change gate (redraw only when the chosen plate or mode changes), the
temporary-outage rule, the collage fallback, and that collage mode is
untouched. The last test drives display.run() against frame/dev_site.py.
"""
from __future__ import annotations

import copy
import io
import json
import pathlib
import random
import socket
import sys
import types
import urllib.error
from unittest import mock

import pytest
from PIL import Image, ImageChops, ImageDraw

ROOT = pathlib.Path(__file__).resolve().parents[1]
FRAME = ROOT / "frame"
FIXTURES = ROOT / "tests" / "fixtures"
sys.path.insert(0, str(FRAME))

import bundle_runtime  # noqa: E402
import display  # noqa: E402
import plate  # noqa: E402

W, H = display.PANEL_W, display.PANEL_H
PAPER = (238, 230, 208)
CARDINAL_INK = (170, 40, 40)
ROBIN_INK = (40, 60, 150)
COLLAGE = (40, 200, 40)

CARDINAL = {"sci": "Cardinalis cardinalis", "com": "Northern Cardinal", "n": 42,
            "last_seen": "2026-12-21 08:00:00"}
ROBIN = {"sci": "Turdus migratorius", "com": "American Robin", "n": 10,
         "last_seen": "2026-12-21 09:00:00"}
CHICKADEE = {"sci": "Poecile carolinensis", "com": "Carolina Chickadee", "n": 90,
             "last_seen": "2026-12-21 10:00:00"}
SIX_HOURS = 6 * 3600


# --- helpers ----------------------------------------------------------------
def http_error(code):
    return urllib.error.HTTPError("http://mic/assets/plate/plates/x", code, "status", None, None)


def make_plate(size=(600, 780), ink=CARDINAL_INK, paper=PAPER):
    img = Image.new("RGB", size, paper)
    w, h = size
    ImageDraw.Draw(img).rectangle((w // 4, h // 4, 3 * w // 4, 3 * h // 4), fill=ink)
    return img


def jpeg_bytes(img, quality=90):
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=quality)
    return buf.getvalue()


def nearest(rgb):
    named = {"cardinal": CARDINAL_INK, "robin": ROBIN_INK, "collage": COLLAGE, "paper": PAPER}
    return min(named, key=lambda k: sum((a - b) ** 2 for a, b in zip(rgb, named[k])))


def kind(img):
    return nearest(img.convert("RGB").getpixel((W // 2, H // 2)))


class Frame:
    """One frame Pi: real state files and plate folder, mocked bird list,
    collage renderer and panel."""

    def __init__(self, tmp):
        self.tmp = tmp
        self.plates = tmp / "plates"
        self.plates.mkdir()
        (self.plates / "cardinalis-cardinalis.jpg").write_bytes(jpeg_bytes(make_plate()))
        (self.plates / "turdus-migratorius.jpg").write_bytes(jpeg_bytes(make_plate(ink=ROBIN_INK)))
        self.index = {"version": 1, "plates": {
            "cardinalis-cardinalis": {"file": "cardinalis-cardinalis.jpg", "title": "Cardinal Grosbeak", "plate": 159},
            "turdus-migratorius": {"file": "turdus-migratorius.jpg", "title": "American Robin", "plate": 131},
        }}
        self.write_index()
        self.state = tmp / "state.json"
        self.outage = tmp / "plate-outage.json"
        self.cfg = dict(display.DEFAULTS, mode="plate", plates_url=str(self.plates),
                        state=str(self.state), cache=str(tmp), shoot=True)
        self.now = 1_800_000_000.0
        self.bundle = None
        self.pushes = []
        self.renders = 0
        self.saves = []

    def write_index(self, raw=None):
        (self.plates / "index.json").write_text(raw if raw is not None else json.dumps(self.index))

    @property
    def signature(self):
        return json.loads(self.state.read_text())["signature"]

    def run(self, species, *, errors=None, cfg=None, preview=None, force=False,
            use_signature=True, capture=True):
        """errors maps "birds", "index.json" or a plate file name to an
        exception raised by that fetch (or to bytes served instead)."""
        errors = errors or {}
        real_fetch = plate.fetch_bytes

        def fetch(src, name, *args, **kwargs):
            if name in errors:
                if isinstance(errors[name], bytes):
                    return errors[name]
                raise errors[name]
            return real_fetch(src, name, *args, **kwargs)

        def birds(*_args, **_kwargs):
            if "birds" in errors:
                raise errors["birds"]
            return copy.deepcopy(species)

        def obtain(_cfg, _rows, _bundle, *, capture=None):
            self.renders += 1
            if capture is not None and capture_species:
                capture["species"] = copy.deepcopy(species)
            return Image.new("RGB", (W, H), COLLAGE)

        capture_species = capture
        real_save = display.save_state

        def save(path, sig, when):
            self.saves.append(sig)
            real_save(path, sig, when)

        with mock.patch.object(bundle_runtime, "active_bundle", return_value=self.bundle), \
                mock.patch.object(display, "fetch_species", side_effect=birds), \
                mock.patch.object(display, "obtain_image", side_effect=obtain), \
                mock.patch.object(display, "push_panel", side_effect=lambda img, *a, **k: self.pushes.append(kind(img))), \
                mock.patch.object(display, "save_state", side_effect=save), \
                mock.patch.object(plate, "fetch_bytes", side_effect=fetch), \
                mock.patch.object(display, "time", types.SimpleNamespace(time=lambda: self.now)):
            return display.run(cfg or self.cfg, preview=preview, force=force, use_signature=use_signature)


@pytest.fixture
def frame(tmp_path):
    return Frame(tmp_path)


# --- selection: the same rule and fixture as the website ----------------------
CASES = json.loads((FIXTURES / "plate_selection_cases.json").read_text())


@pytest.mark.parametrize("case", CASES["cases"], ids=[c["name"] for c in CASES["cases"]])
def test_selection_matches_the_website_fixture(case):
    chosen = plate.select_plate(case["species"], CASES["index"])
    assert (chosen["slug"] if chosen else None) == case["expect"]


def test_index_validation_matches_the_website():
    assert sorted(plate.valid_plates(CASES["index"])) == [
        "cardinalis-cardinalis", "cyanocitta-cristata", "thryothorus-ludovicianus", "turdus-migratorius"]
    for bad in (None, [], "x", {"plates": []}, {"plates": None}, {"plates": "x"}, {}):
        assert plate.valid_plates(bad) == {}
    tricky = {"plates": {"-lead": {"file": "a.jpg"}, "UPPER": {"file": "a.jpg"},
                         "ok": {"file": "ok.JPG"}, "ok2": {"file": "sub/ok.jpg"}, "ok3": {"file": "ok3.jpg"}}}
    assert list(plate.valid_plates(tricky)) == ["ok3"]


def test_count_parsing_matches_javascript_parseint():
    rows = lambda n: [dict(CARDINAL, n=n), dict(ROBIN, n=2)]  # noqa: E731
    # parseInt("7 calls") is 7, parseInt(2.9) is 2, true/None/"x"/-3 count as 1.
    assert plate.select_plate(rows("7 calls"), CASES["index"])["slug"] == "cardinalis-cardinalis"
    assert plate.select_plate(rows(2.9), CASES["index"])["slug"] == "turdus-migratorius"  # tie on 2, robin newer
    for n in (True, None, "x", -3, 0, float("nan")):
        assert plate.select_plate(rows(n), CASES["index"])["slug"] == "turdus-migratorius"


def test_non_list_species_selects_nothing():
    for bad in (None, {}, "x"):
        assert plate.select_plate(bad, CASES["index"]) is None


# --- compose: as large as fits, centred on the plate's own paper -------------
def edged_plate(size):
    """A paper sheet with a 2 px dark rule on its outer edge, so its placed
    extent can be measured; the corners sampled by _paper stay paper."""
    img = Image.new("RGB", size, PAPER)
    ImageDraw.Draw(img).rectangle((0, 0, size[0] - 1, size[1] - 1), outline=(20, 20, 20), width=2)
    return img


def placed_box(canvas):
    diff = ImageChops.difference(canvas, Image.new("RGB", canvas.size, PAPER)).convert("L")
    return diff.point(lambda p: 255 if p > 40 else 0).getbbox()


@pytest.mark.parametrize("size", [(600, 1000), (1000, 400), (300, 390), (1200, 1600), (5000, 6000)])
@pytest.mark.parametrize("margin", [0.0, 0.05])
def test_compose_fills_the_space_without_cropping(size, margin):
    out = plate.compose(edged_plate(size), margin)
    assert out.size == (W, H) and out.mode == "RGB"
    m = round(W * margin)
    left, top, right, bottom = placed_box(out)
    assert left >= m - 1 and top >= m - 1 and right <= W - m + 1 and bottom <= H - m + 1
    # Touches the limiting pair of edges, so nothing larger would fit.
    assert (left <= m + 1 and right >= W - m - 1) or (top <= m + 1 and bottom >= H - m - 1)
    # Centred, and the aspect ratio is kept.
    assert abs(left - (W - right)) <= 1 and abs(top - (H - bottom)) <= 1
    assert abs((right - left) / (bottom - top) - size[0] / size[1]) < 0.01
    if left > 0:
        assert out.getpixel((0, H // 2)) == PAPER and out.getpixel((W - 1, H // 2)) == PAPER
    if top > 0:
        assert out.getpixel((W // 2, 0)) == PAPER and out.getpixel((W // 2, H - 1)) == PAPER


def test_margin_of_five_percent_leaves_about_sixty_pixels():
    out = plate.compose(edged_plate((600, 1000)), 0.05)  # tall: width is not limiting here
    left, top, right, bottom = placed_box(out)
    assert abs(top - 60) <= 1 and abs((H - bottom) - 60) <= 1


def test_border_is_the_plates_own_paper_colour():
    cream = (226, 214, 180)
    out = plate.compose(make_plate((600, 1000), paper=cream), 0.0)
    assert out.getpixel((0, 0)) == cream and out.getpixel((W - 1, 0)) == cream


@pytest.mark.parametrize("value", [-0.1, 0.41, 1, "0.1", True, False, None, float("nan"), float("inf"), [0.1]])
def test_invalid_margin_logs_and_uses_zero(value, capsys):
    assert plate.plate_margin({"plate_margin": value}) == 0.0
    assert "plate_margin" in capsys.readouterr().err


def test_valid_margins():
    assert plate.plate_margin({}) == 0.0
    assert plate.plate_margin({"plate_margin": 0}) == 0.0
    assert plate.plate_margin({"plate_margin": 0.06}) == 0.06
    assert plate.plate_margin({"plate_margin": 0.4}) == 0.4


# --- error classification ----------------------------------------------------
@pytest.mark.parametrize("exc", [http_error(404), http_error(403), http_error(301), http_error(410),
                                 FileNotFoundError("no file"), IsADirectoryError("dir"),
                                 PermissionError("denied"), ValueError("bad url"),
                                 plate.PlateError("x")])
def test_permanent_errors(exc):
    assert plate.classify(exc) is False


@pytest.mark.parametrize("exc", [http_error(500), http_error(503),
                                 urllib.error.URLError("refused"),
                                 urllib.error.URLError(socket.timeout("timed out")),
                                 TimeoutError("timed out"), socket.timeout("timed out"),
                                 ConnectionResetError("reset"), ConnectionRefusedError("refused"),
                                 OSError("network is unreachable")])
def test_temporary_errors(exc):
    assert plate.classify(exc) is True


def test_wrapped_errors_follow_their_cause():
    try:
        try:
            raise urllib.error.URLError("refused")
        except urllib.error.URLError as cause:
            raise RuntimeError("BirdWeather lookup failed") from cause
    except RuntimeError as wrapped:
        assert plate.classify(wrapped) is True
    assert plate.classify(RuntimeError("BirdWeather returned an invalid response")) is False


def test_http_error_is_an_oserror_but_4xx_is_still_permanent():
    assert isinstance(http_error(404), OSError)
    assert plate.classify(http_error(404)) is False


GOOD = jpeg_bytes(make_plate())


@pytest.mark.parametrize("data", [
    b"", b"not an image at all", bytes(random.Random(1).randrange(256) for _ in range(5000)),
    GOOD[: len(GOOD) // 2],                       # truncated: Pillow raises a plain OSError
    jpeg_bytes(Image.new("RGB", (150, 300))),     # too small
    jpeg_bytes(Image.new("RGB", (300, 7000))),    # too large
], ids=["empty", "text", "random", "truncated", "too-small", "too-large"])
def test_decode_failures_are_permanent(data):
    with pytest.raises(plate.PlateError) as info:
        plate.decode_plate(data)
    assert info.value.temporary is False


def test_decode_good_plate():
    img = plate.decode_plate(GOOD)
    assert img.mode == "RGB" and img.size == (600, 780)


def test_plate_file_name_is_rechecked_before_fetching(frame):
    with mock.patch.object(plate, "fetch_bytes") as fetch:
        with pytest.raises(plate.PlateError) as info:
            plate.load_image(str(frame.plates), {"file": "../secret.jpg"}, 5)
    fetch.assert_not_called()
    assert info.value.temporary is False


def test_oversized_index_is_permanent(frame):
    frame.write_index(" " * 1_100_000 + "{}")
    with pytest.raises(plate.PlateError) as info:
        plate.load_index(str(frame.plates), 5)
    assert info.value.temporary is False


def test_plates_source_defaults():
    assert plate.plates_source(dict(display.DEFAULTS, base_url="http://birdnet.local/")) == \
        "http://birdnet.local/assets/plate/plates/"
    local = plate.plates_source(dict(display.DEFAULTS, species_source="birdweather"))
    assert pathlib.Path(local) == ROOT / "avian" / "frontend" / "assets" / "plate" / "plates"
    assert plate.plates_source(dict(display.DEFAULTS, plates_url="https://x.test/p")) == "https://x.test/p"


def test_plate_signature_ignores_counts_and_changes_with_the_plate():
    entry = {"file": "a.jpg", "plate": 1}
    assert plate.plate_signature("a", entry).startswith("plate:")
    assert plate.plate_signature("a", entry) == plate.plate_signature("a", dict(entry))
    assert plate.plate_signature("a", entry) != plate.plate_signature("b", entry)
    assert plate.plate_signature("a", entry) != plate.plate_signature("a", dict(entry, file="b.jpg"))


# --- run(): drawing and the change gate -------------------------------------
def test_plate_mode_draws_the_plate(frame):
    assert frame.run([CARDINAL, ROBIN])
    assert frame.pushes == ["cardinal"] and frame.renders == 0
    assert frame.signature.startswith("plate:")
    assert not frame.outage.exists()


def test_count_changes_under_the_same_plate_do_not_redraw(frame, capsys):
    frame.run([CARDINAL, ROBIN])
    frame.now += 600
    assert frame.run([dict(CARDINAL, n=400), dict(ROBIN, n=3), CHICKADEE])
    assert frame.pushes == ["cardinal"]
    assert "no change; skip" in capsys.readouterr().out


def test_a_new_top_bird_redraws(frame):
    frame.run([CARDINAL, ROBIN])
    frame.run([dict(CARDINAL, n=1), dict(ROBIN, n=80)])
    assert frame.pushes == ["cardinal", "robin"]


def test_switching_modes_always_redraws(frame):
    birds = [CARDINAL, ROBIN]
    frame.run(birds)                                             # plate
    frame.run(birds, cfg=dict(frame.cfg, mode="collage"))        # plate -> collage
    frame.run(birds)                                             # collage -> plate
    assert frame.pushes == ["cardinal", "collage", "cardinal"]
    frame.run([CHICKADEE])                                       # plate -> plate-fallback
    assert frame.signature.startswith("plate-fallback:")
    frame.run([CHICKADEE], cfg=dict(frame.cfg, mode="collage"))  # plate-fallback -> collage
    assert frame.pushes == ["cardinal", "collage", "cardinal", "collage", "collage"]
    assert not frame.signature.startswith("plate")


def test_quiet_hours_skip_in_plate_mode(frame, capsys):
    cfg = dict(frame.cfg, quiet_start=0, quiet_end=24)
    with mock.patch.object(plate, "load_index") as index:
        assert frame.run([CARDINAL], cfg=cfg)
    assert frame.pushes == [] and "quiet hours; skip" in capsys.readouterr().out
    index.assert_not_called()


def test_daily_heal_redraws_the_same_plate(frame, capsys):
    frame.run([CARDINAL])
    frame.now += 24 * 3600
    frame.run([CARDINAL])
    assert frame.pushes == ["cardinal", "cardinal"]
    assert "refresh: heal" in capsys.readouterr().out


def test_force_and_no_signature_redraw(frame):
    frame.run([CARDINAL])
    frame.run([CARDINAL], force=True)
    frame.run([CARDINAL], use_signature=False)
    assert frame.pushes == ["cardinal"] * 3


def test_preview_writes_the_plate_and_leaves_state_alone(frame, tmp_path):
    out = tmp_path / "preview.png"
    assert frame.run([CARDINAL], preview=str(out))
    img = Image.open(out)
    assert img.size == (W, H) and nearest(img.getpixel((W // 2, H // 2))) == "cardinal"
    assert frame.pushes == [] and not frame.state.exists() and not frame.outage.exists()


def test_preview_with_a_margin_shows_the_border(frame, tmp_path):
    out = tmp_path / "preview.png"
    frame.run([CARDINAL], cfg=dict(frame.cfg, plate_margin=0.1), preview=str(out))
    img = Image.open(out).convert("RGB")
    # 120 px of the plate's cream paper: on Spectra 6 that dithers to white
    # and yellow ink only, with no dark ink from the plate itself.
    band = img.crop((0, 0, W, 100))
    inks = {rgb for _count, rgb in band.getcolors(10)}
    assert inks <= {display.SPECTRA6[0], display.SPECTRA6[3]}


# --- fallbacks: permanent problems show the collage at once ------------------
CORRUPT = bytes(random.Random(7).randrange(256) for _ in range(4000))
TRUNCATED = GOOD[: len(GOOD) // 2]
TINY = jpeg_bytes(Image.new("RGB", (120, 160), PAPER))


@pytest.mark.parametrize("name,setup,reason", [
    ("index 404", {"index.json": http_error(404)}, "404"),
    ("index 403", {"index.json": http_error(403)}, "403"),
    ("invalid json", {"index.json": b"{not json"}, "JSON"),
    ("index not an object", {"index.json": b"[1, 2]"}, "index"),
    ("index without plates", {"index.json": b'{"version": 1}'}, "index"),
    ("malformed entry", {"index.json": json.dumps({"plates": {"cardinalis-cardinalis": {"file": "../x.jpg"}}}).encode()},
     "no bird heard has a plate"),
    ("image 404", {"cardinalis-cardinalis.jpg": http_error(404)}, "404"),
    ("corrupt image", {"cardinalis-cardinalis.jpg": CORRUPT}, "cardinalis-cardinalis.jpg"),
    ("truncated image", {"cardinalis-cardinalis.jpg": TRUNCATED}, "cardinalis-cardinalis.jpg"),
    ("image too small", {"cardinalis-cardinalis.jpg": TINY}, "too small"),
])
def test_permanent_problems_fall_back_to_the_collage(frame, capsys, name, setup, reason):
    assert frame.run([CARDINAL], errors=setup)
    err = capsys.readouterr().err
    assert frame.pushes == ["collage"]
    assert frame.signature.startswith("plate-fallback:")
    assert "showing the collage" in err and reason in err
    assert not frame.outage.exists()


def test_no_bird_with_a_plate_falls_back(frame, capsys):
    assert frame.run([CHICKADEE])
    assert frame.pushes == ["collage"]
    assert "no bird heard has a plate; showing the collage" in capsys.readouterr().err


def test_no_birds_at_all_falls_back_and_says_so(frame, capsys):
    assert frame.run([])
    assert frame.pushes == ["collage"]
    assert "no birds heard; showing the collage" in capsys.readouterr().err


def test_missing_local_plate_folder_falls_back(frame, capsys):
    assert frame.run([CARDINAL], cfg=dict(frame.cfg, plates_url=str(frame.tmp / "nowhere")))
    assert frame.pushes == ["collage"] and not frame.outage.exists()
    assert "showing the collage" in capsys.readouterr().err


@pytest.mark.parametrize("setup", [
    {"cardinalis-cardinalis.jpg": http_error(404)},
    {"cardinalis-cardinalis.jpg": CORRUPT},
    {"cardinalis-cardinalis.jpg": TRUNCATED},
    {"index.json": http_error(404)},
], ids=["image-404", "image-corrupt", "image-truncated", "index-404"])
def test_permanent_errors_while_a_plate_is_showing_fall_back_at_once(frame, setup):
    frame.run([CARDINAL])
    assert frame.pushes == ["cardinal"]
    # A new top bird forces the image fetch for the image cases; the index
    # case fails before that.
    birds = [dict(CARDINAL, n=1), dict(ROBIN, n=80)]
    if "cardinalis-cardinalis.jpg" in setup:
        setup = {"turdus-migratorius.jpg": setup["cardinalis-cardinalis.jpg"]}
    frame.now += 600
    assert frame.run(birds, errors=setup)
    assert frame.pushes == ["cardinal", "collage"]
    assert frame.signature.startswith("plate-fallback:")
    assert not frame.outage.exists()


def test_permanent_image_error_on_heal_while_a_plate_is_showing(frame):
    frame.run([CARDINAL])
    frame.now += 24 * 3600
    frame.run([CARDINAL], errors={"cardinalis-cardinalis.jpg": TRUNCATED})
    assert frame.pushes == ["cardinal", "collage"] and not frame.outage.exists()


def test_a_broken_plate_does_not_flash_the_panel_every_run(frame):
    broken = {"cardinalis-cardinalis.jpg": CORRUPT}
    frame.run([CARDINAL], errors=broken)
    frame.now += 600
    frame.run([CARDINAL], errors=broken)
    frame.now += 600
    frame.run([dict(CARDINAL, n=43)], errors=broken)
    assert frame.pushes == ["collage"]


def test_two_fallback_runs_with_the_same_birds_draw_once(frame, capsys):
    frame.run([CHICKADEE])
    first = frame.signature
    frame.now += 600
    capsys.readouterr()
    frame.run([CHICKADEE])
    assert frame.pushes == ["collage"]
    assert "no change; skip" in capsys.readouterr().out
    assert first.startswith("plate-fallback:")
    assert first == "plate-fallback:" + display.collage_signature(frame.cfg, [CHICKADEE], None)


def test_fallback_signature_is_stable_with_a_bundle_and_recaptured_species(frame, capsys):
    frame.bundle = types.SimpleNamespace(drawable_slugs=frozenset({"poecile-carolinensis"}),
                                         reference={"revision": "a" * 64, "selection_revision": "b" * 64})
    frame.run([CHICKADEE])           # the mocked renderer reports capture["species"]
    saved = frame.signature
    assert saved == "plate-fallback:" + display.collage_signature(frame.cfg, [CHICKADEE], frame.bundle)
    assert saved != "plate-fallback:" + display.collage_signature(frame.cfg, [CHICKADEE], None)
    frame.now += 600
    capsys.readouterr()
    frame.run([CHICKADEE])
    assert frame.pushes == ["collage"] and "no change; skip" in capsys.readouterr().out


def test_fallback_without_captured_species_is_stable_too(frame):
    frame.run([CHICKADEE], capture=False)
    frame.now += 600
    frame.run([CHICKADEE], capture=False)
    assert frame.pushes == ["collage"]


def test_collage_failure_in_fallback_keeps_the_last_image(frame, capsys):
    frame.run([CARDINAL])
    frame.now += 600
    with mock.patch.object(bundle_runtime, "active_bundle", return_value=None), \
            mock.patch.object(display, "fetch_species", return_value=[CHICKADEE]), \
            mock.patch.object(display, "obtain_image", side_effect=RuntimeError("shoot failed")), \
            mock.patch.object(display, "push_panel") as push, \
            mock.patch.object(display, "time", types.SimpleNamespace(time=lambda: frame.now)):
        assert display.run(frame.cfg) is False
    push.assert_not_called()
    assert frame.signature.startswith("plate:")
    assert "could not get image: shoot failed" in capsys.readouterr().err


def test_invalid_mode_logs_and_uses_the_collage(frame, capsys):
    assert frame.run([CARDINAL], cfg=dict(frame.cfg, mode="plates"))
    assert frame.pushes == ["collage"]
    assert frame.signature == display.collage_signature(frame.cfg, [CARDINAL], None)
    assert "mode" in capsys.readouterr().err
    assert not frame.outage.exists()


# --- temporary outages keep the plate ------------------------------------------
TIMEOUT = urllib.error.URLError(socket.timeout("timed out"))


@pytest.mark.parametrize("label,birds2,errors2", [
    ("index timeout", [CARDINAL], {"index.json": TIMEOUT}),
    ("index 503", [CARDINAL], {"index.json": http_error(503)}),
    ("bird list timeout", [CARDINAL], {"birds": TIMEOUT}),
    ("bird list refused", [CARDINAL], {"birds": ConnectionRefusedError("refused")}),
    # The image is only fetched when a redraw is due: here the top bird changes.
    ("image timeout", [dict(CARDINAL, n=1), dict(ROBIN, n=80)], {"turdus-migratorius.jpg": TimeoutError("timed out")}),
    ("image 503", [dict(CARDINAL, n=1), dict(ROBIN, n=80)], {"turdus-migratorius.jpg": http_error(503)}),
])
def test_one_run_outage_causes_no_redraw(frame, capsys, label, birds2, errors2):
    frame.run([CARDINAL, ROBIN])
    shown = frame.signature
    frame.now += 600
    capsys.readouterr()
    assert frame.run(birds2, errors=errors2)
    assert "keeping the current plate, retrying next run" in capsys.readouterr().err
    assert frame.signature == shown
    assert json.loads(frame.outage.read_text())["since"] == frame.now
    frame.now += 600
    assert frame.run([CARDINAL, ROBIN])
    assert frame.pushes == ["cardinal"]
    assert frame.signature == shown
    assert not frame.outage.exists()


def test_outage_keeps_its_start_time_across_runs(frame):
    frame.run([CARDINAL])
    start = frame.now = frame.now + 600
    for _ in range(3):
        frame.run([CARDINAL], errors={"index.json": TIMEOUT})
        frame.now += 3600
    assert json.loads(frame.outage.read_text())["since"] == start
    assert frame.pushes == ["cardinal"]


def test_heal_during_an_outage_keeps_the_plate(frame):
    frame.run([CARDINAL])
    frame.now += 24 * 3600
    frame.run([CARDINAL], errors={"cardinalis-cardinalis.jpg": TimeoutError("timed out")})
    assert frame.pushes == ["cardinal"] and frame.outage.exists()


def test_outage_longer_than_six_hours_falls_back(frame, capsys):
    frame.run([CARDINAL])
    frame.now += 600
    frame.run([CARDINAL], errors={"index.json": TIMEOUT})
    frame.now += SIX_HOURS - 1
    frame.run([CARDINAL], errors={"index.json": TIMEOUT})
    assert frame.pushes == ["cardinal"]
    frame.now += 2
    capsys.readouterr()
    frame.run([CARDINAL], errors={"index.json": TIMEOUT})
    assert frame.pushes == ["cardinal", "collage"]
    assert "showing the collage" in capsys.readouterr().err
    assert frame.signature.startswith("plate-fallback:")
    # The fallback is stable while the outage lasts, and the plate returns after it.
    frame.now += 600
    frame.run([CARDINAL], errors={"index.json": TIMEOUT})
    assert frame.pushes == ["cardinal", "collage"]
    frame.now += 600
    frame.run([CARDINAL])
    assert frame.pushes == ["cardinal", "collage", "cardinal"] and not frame.outage.exists()


def test_temporary_error_with_no_plate_shown_falls_back_at_once(frame, capsys):
    assert frame.run([CARDINAL], errors={"index.json": TIMEOUT})
    assert frame.pushes == ["collage"]
    assert "showing the collage" in capsys.readouterr().err


def test_temporary_error_after_a_fallback_does_not_hold(frame):
    frame.run([CHICKADEE])
    frame.now += 600
    frame.run([CARDINAL], errors={"cardinalis-cardinalis.jpg": TimeoutError("timed out")})
    assert frame.pushes == ["collage", "collage"]  # different birds, so a new fallback collage


def test_bird_list_failure_with_no_plate_shown_is_treated_as_no_change(frame, capsys):
    frame.run([CHICKADEE])
    frame.now += 600
    capsys.readouterr()
    frame.run([CHICKADEE], errors={"birds": TIMEOUT})
    assert frame.pushes == ["collage"]
    assert "no change; skip" in capsys.readouterr().out


def test_force_during_an_outage_draws_the_collage(frame):
    frame.run([CARDINAL])
    frame.run([CARDINAL], errors={"index.json": TIMEOUT}, force=True)
    assert frame.pushes == ["cardinal", "collage"]


def test_preview_never_writes_the_outage_clock(frame, tmp_path):
    frame.run([CARDINAL])
    frame.run([CARDINAL], errors={"index.json": TIMEOUT}, preview=str(tmp_path / "p.png"))
    assert not frame.outage.exists()


def test_corrupt_outage_file_is_ignored(frame):
    frame.run([CARDINAL])
    frame.outage.write_text("{oops")
    frame.now += 600
    frame.run([CARDINAL], errors={"index.json": TIMEOUT})
    assert json.loads(frame.outage.read_text())["since"] == frame.now
    assert frame.pushes == ["cardinal"]


# --- collage mode is unchanged ---------------------------------------------------
def test_collage_mode_is_the_default():
    assert display.DEFAULTS["mode"] == "collage"
    assert display.DEFAULTS["plate_margin"] == 0.0
    assert display.DEFAULTS["plates_url"] == ""


@pytest.mark.parametrize("with_mode_key", [True, False])
def test_collage_mode_never_loads_plate_code_or_touches_its_files(frame, with_mode_key):
    cfg = dict(frame.cfg)
    if with_mode_key:
        cfg["mode"] = "collage"
    else:
        cfg.pop("mode")
    saved = sys.modules.pop("plate")
    calls = []
    try:
        with mock.patch.object(bundle_runtime, "active_bundle", return_value=None), \
                mock.patch.object(display, "fetch_species", return_value=[CARDINAL]) as birds, \
                mock.patch.object(display, "obtain_image", return_value=Image.new("RGB", (W, H), COLLAGE)), \
                mock.patch.object(display, "push_panel"), \
                mock.patch.object(display.urllib.request, "urlopen", side_effect=AssertionError("no fetch")), \
                mock.patch.object(display, "save_state", side_effect=lambda *args: calls.append(args)):
            assert display.run(cfg)
        assert "plate" not in sys.modules
    finally:
        sys.modules["plate"] = saved
    assert birds.call_count == 1
    assert len(calls) == 1 and len(calls[0]) == 3
    assert calls[0][1] == display.signature([CARDINAL])
    assert not frame.outage.exists()


def test_collage_signature_helper_matches_the_old_math():
    rows = [CARDINAL, ROBIN]
    assert display.collage_signature(dict(display.DEFAULTS), rows, None) == display.signature(rows)
    bundle = types.SimpleNamespace(reference={"revision": "a" * 64})
    import hashlib
    expect = hashlib.sha256((display.signature(rows) + ":" + "a" * 64).encode()).hexdigest()[:16]
    assert display.collage_signature(dict(display.DEFAULTS), rows, bundle) == expect


# --- end to end against frame/dev_site.py ---------------------------------------
def load_dev_site():
    import importlib.util
    spec = importlib.util.spec_from_file_location("plate_frame_dev_site", FRAME / "dev_site.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def site():
    dev_site = load_dev_site()
    holder = {"fixture": "cardinal"}
    httpd = dev_site.serve(
        lambda: json.loads((FIXTURES / f"plate_site_{holder['fixture']}.json").read_text())["species"], port=0)
    holder["url"] = f"http://127.0.0.1:{httpd.server_address[1]}"
    yield holder
    httpd.shutdown()


def e2e_cfg(site, tmp_path):
    return dict(display.DEFAULTS, mode="plate", base_url=site["url"], shoot=True, timeout=60,
                state=str(tmp_path / "state.json"), cache=str(tmp_path), bundle_root=str(tmp_path / "bundles"))


def test_e2e_cardinal_plate_over_http(site, tmp_path, capsys):
    out = tmp_path / "preview.png"
    with mock.patch.object(display, "obtain_image", side_effect=AssertionError("plate mode must not shoot")):
        assert display.run(e2e_cfg(site, tmp_path), preview=str(out))
    img = Image.open(out).convert("RGB")
    assert img.size == (W, H)
    # The real cardinal plate fills the width; the top band is the plate's own
    # paper border, not a title or caption.
    top = img.crop((0, 0, W, 60)).convert("L")
    assert max(top.getdata()) - min(top.getdata()) < 120
    assert "wrote preview" in capsys.readouterr().out


def test_e2e_missing_index_is_a_real_404_and_falls_back(site, tmp_path, capsys):
    cfg = dict(e2e_cfg(site, tmp_path), plates_url=site["url"] + "/assets/plate/nowhere/")
    shot = Image.new("RGB", (W, H), COLLAGE)
    with mock.patch.object(display, "obtain_image", return_value=shot), \
            mock.patch.object(display, "push_panel") as push:
        assert display.run(cfg)
    push.assert_called_once()
    err = capsys.readouterr().err
    assert "404" in err and "showing the collage" in err
    assert not (tmp_path / "plate-outage.json").exists()


def test_e2e_mic_unreachable_is_temporary(tmp_path, capsys):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]  # closed again: connecting is refused
    with pytest.raises(plate.PlateError) as info:
        plate.load_index(f"http://127.0.0.1:{port}/assets/plate/plates/", 3)
    assert info.value.temporary is True


def test_e2e_no_plate_shows_the_real_collage(site, tmp_path, capsys):
    pytest.importorskip("playwright.sync_api")
    site["fixture"] = "none"
    out = tmp_path / "preview.png"
    assert display.run(e2e_cfg(site, tmp_path), preview=str(out))
    captured = capsys.readouterr()
    assert "no bird heard has a plate; showing the collage" in captured.err
    img = Image.open(out)
    assert img.size == (W, H)
