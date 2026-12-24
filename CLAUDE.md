# AvianVisitors — Claude Instructions

## What this project is

A bird-detection picture frame, built on my fork of Twarner491/AvianVisitors. Two Raspberry Pis work together:

- **Mic** (`birdnet`) — Pi Zero 2 W (512 MB RAM) with a Movo M1 USB mic running BirdNET-Pi + the Avian Visitors overlay. Listens for birds and serves the detection API.
- **Frame** (`birdpic`) — Pi 3 A+ with a Pimoroni Inky Impression 13.3" e-ink panel. Fetches detections from the mic, renders a collage, and pushes it to the display.

The frame reaches the mic over the local Wi-Fi at `birdnet.local`.

Personal details (where the Pis live, SSH access, my local demo config) are in `CLAUDE.local.md`, which is gitignored. Never copy them into tracked files.

## Repo layout

- `frame/` — the e-ink frame code. **This is where my changes go.**
- `avian/` — Theodore's Avian Visitors overlay (the collage web UI on the mic). Leave it alone, except `avian/frontend/` for the plate view (see Scope rule).
- Everything else — upstream BirdNET-Pi. Leave it alone.
- `tests/` — existing tests, including `tests/test_frame_*.py` for the frame.

## Scope rule

Changes may go in:

- **`frame/`** — anything.
- **`avian/frontend/`** — the plate view only. Put new plate-view code in its own new files. Edits to existing `avian/frontend/` files should be minimal hooks that load or call the plate view, nothing more.
- **`tests/`** — new test files for frame and plate-view code (e.g. `tests/test_frame_plate.py`). Don't modify existing tests unless I ask.

Everything else (the rest of `avian/` and upstream BirdNET-Pi) is off limits unless I explicitly ask.

Do not change anything on the mic Pi unless I ask.

## Git workflow

- `origin` = my standalone repo (cameronbibb/AvianVisitors, not a GitHub fork), `upstream` = Twarner491/AvianVisitors. Work on the `avian-visitors` branch.
- Because `origin` isn't a GitHub fork, pull requests to Theodore's repo can't be opened from it. To contribute something upstream, make a separate fork just for that pull request.
- Never push to `upstream`.
- Commit in small, working steps with clear messages. Ask before force-pushing or rewriting history.
- To pull Theodore's updates: `git pull upstream avian-visitors`.

## Testing

Every feature needs all of these before you call it done:

1. **Unit tests** for new logic, added under `tests/` next to the existing `test_frame_*.py` files.
2. **Run the frame test suite** from the repo root and confirm nothing existing broke:

   ```bash
   frame/.venv/bin/python -m pytest tests/test_frame_*.py frame/ -q
   ```

   The full suite takes a little over 2 minutes. For quick checks while developing, run just the relevant test file (e.g. `frame/.venv/bin/python -m pytest tests/test_frame_birdweather.py -q`), then run the full suite before saying a feature is done.

   About 57 tests are skipped on the Mac because they need root or a disposable root container (mostly installer security). That's expected; don't spend time trying to make them run.
3. **Visual preview** on the Mac, from `frame/` with `.venv` active:

   ```bash
   python display.py --config demo.toml --preview preview.png --force
   ```

   `--preview` writes a dithered PNG instead of driving the panel. `--force` bypasses the change-detection guard. Output: `frame/preview.png`.

I do the hardware checks on the real frame myself. Tell me what to look for.

`demo.toml` is my local test config (gitignored; details in `CLAUDE.local.md`). Don't commit it.

## Remote access

SSH details are in `CLAUDE.local.md`. Ask before running anything that restarts services, reboots, deletes files or changes config on a Pi.

## Mic Pi: current state (intentional, don't undo)

- 2 GB swapfile added; Wi-Fi power saving off (NetworkManager `wifi.powersave = 2`).
- `RECORDING_LENGTH=30` in `/etc/birdnet/birdnet.conf` (the Zero 2 W can't keep up with 15s clips).
- Disabled to free CPU: `livestream`, `spectrogram_viewer`, `chart_viewer`, `birdnet_stats`, `web_terminal`. Live audio can't share the USB mic anyway.
- Healthy = `ls ~/BirdSongs/StreamData | wc -l` stays around 4 and doesn't grow.
- Don't add workloads to this Pi. It has no CPU or memory to spare.

## Frame Pi: status

Not set up yet (panel just arrived). Plan: Raspberry Pi OS Lite 64-bit, hostname `birdpic`, frame installer from `frame/README.md` pointed at `birdnet.local`, then my fork's `frame/` code, then remote access (see `CLAUDE.local.md`).

## Hardware reference

| Component | Detail |
|---|---|
| Panel | Pimoroni Inky Impression 13.3" (1600×1200, Spectra 6 inks) |
| Panel orientation | Portrait — `display.py` treats it as 1200×1600 internally |
| Panel buttons | 4 rear buttons, currently unused by the frame code |
| Config example | `frame/config.example.toml` |
| Demo config | `frame/demo.toml` (local only) |

## Features in progress

### Plate mode (built on branch `plate-view`; Part A deployed to the mic on `cameron-live`)
Full-screen Audubon *Birds of America* plate (public domain) of the most-heard bird over the last 24 hours (the frame's window).
- **Website (Part A, built on branch `plate-view`):** fourth tab "plate", code in `avian/frontend/assets/plate/` (`plate-view.js`, `plate-view.css`). Hooks in existing files are kept minimal: `index.html` (tab, section, CSS/JS tags; `plate-view.js` loads before `bundle-ui.js`, which must stay directly before `apt.js`) and four one-line edits in `apt.js` (`VIEW_TITLES`, `go()` clamp + `avian:view` event, scroll list).
- **Plates:** `avian/frontend/assets/plate/plates/<slug>.jpg` plus `index.json` listing them. `<slug>` matches the project's species slugs (lowercase scientific name, hyphenated: `cardinalis-cardinalis.jpg`). Unpadded JPEG, sRGB, quality 88, fit within 1200×1600 at the plate's own aspect ratio; the website letterboxes with CSS and the frame pads with its paper colour. Add plates with `frame/make_plate.py`.
- **Selection:** most calls wins, ties by most recent `last_seen`, then scientific name; only birds with a plate count. Website and frame must agree: both test against `tests/fixtures/plate_selection_cases.json`. If none has a plate, the website shows a message and the frame falls back to the collage.
- **Mic serving:** the mic's Caddy only serves allowlisted files. The plate rule lives in `frame/deploy/plate-overlay.caddy`, installed on the mic as `/etc/caddy/avian-site-overlay.caddy` (root:caddy 0640), which `scripts/update_caddyfile.sh` imports. Don't edit `update_caddyfile.sh` for this.
- **Deploying to the mic:** `scripts/update_birdnet.sh` (also the weekly auto-update) refuses a non-official origin, other branches and local commits, so deploy manually on a separate `cameron-live` branch from the fork, leaving `origin`/`avian-visitors` untouched. Ask before doing anything on the mic.
  - **Current state (deployed 2026-12-23):** the mic runs `cameron-live` (`8b10a48d`, `plate-view` on top of upstream `ceb787eb`) from a fork remote named `cameron`; its `origin` is still Twarner491. The plate overlay is installed and `avian-caddy-refresh` added its import to the Caddyfile; the pre-deploy Caddyfile is backed up as `/etc/caddy/Caddyfile.bak-plate`. Only the website (Part A) is live; the frame isn't set up yet.
  - **While on `cameron-live`:** the Sunday auto-update refuses and changes nothing. To take upstream updates, merge them into `plate-view` on the Mac, test, fast-forward `cameron-live`, push, then `git pull --ff-only` on the mic. If an update changes the root helpers in `/usr/local/sbin`, switch the mic back to `avian-visitors`, run the official updater, then switch back.
  - **Rollback:** on the mic, `git switch avian-visitors`, `sudo rm /etc/caddy/avian-site-overlay.caddy`, `sudo /usr/local/sbin/avian-caddy-refresh` (if that fails, restore `Caddyfile.bak-plate` and `sudo systemctl reload caddy`).
  - `model/labels_flickr.txt` on the mic is an untracked symlink made by the BirdNET-Pi installer; it's expected, leave it alone.
- **Local testing:** `frame/.venv/bin/python frame/dev_site.py --fixture tests/fixtures/plate_site_cardinal.json` (or `--zip <ZIP>` for live BirdWeather data; `--lan` to open it on a phone). Plate tests: `node --test tests/plate_view.test.js` and `frame/.venv/bin/python -m pytest tests/test_plate_assets.py tests/test_plate_view_browser.py -q`. Also run every `tests/smoke_*.mjs` with `node` when touching `index.html` or `apt.js`.
- **Frame (Part B, built):** `frame/plate.py`, loaded by `display.py` only when `mode = "plate"`. Config keys: `mode` (`collage` default, or `plate`), `plate_margin` (border as a fraction of panel width, 0–0.4), `plates_url` (default: the mic's `/assets/plate/plates/`, or the checkout's copy in BirdWeather mode). The frame shows only the plate, as large as fits without cropping, on the plate's own paper colour.
  - Change detection keys on the chosen plate (`plate:` signature), so counts alone never redraw; switching mode always redraws. Quiet hours and `heal_hours` apply as in collage mode.
  - Fallback to the collage uses a `plate-fallback:` + collage signature, so it is drawn once, not every run. Permanent problems (4xx, bad index, any image decode failure, no bird with a plate) fall back at once. Temporary ones (timeout, refused connection, 5xx) keep a plate that is already showing for up to 6 hours; the outage start is in `{cache}/plate-outage.json`, written only in plate mode.
  - Collage mode must stay byte-for-byte the same path: never import `plate.py` there, and keep `save_state(path, sig, when)` at three arguments.
  - Tests: `frame/.venv/bin/python -m pytest tests/test_frame_plate.py -q` (included in the frame suite). Mac preview: run `dev_site.py` as above, then from `frame/`: `.venv/bin/python display.py --config dev-plate.toml --preview preview.png --force`.
- **Known upstream failure:** `tests/smoke_bundle_catalog_parity.mjs` expects 12 regional packs but upstream's catalog now has 14. It fails on upstream too; leave it alone.

## Planned features (not yet built)

### Mode toggle button
Small service using `gpiod` that watches one rear Inky button, flips `mode` in the frame config, and runs `display.py --force`. Pin numbers come from Pimoroni's Inky button examples. Must survive reboots.

### Wi-Fi setup QR code
When no known network is found: start a hotspot (comitup is the likely base), draw a QR code on the Inky to join it (`qrcode` library + the existing `push_panel`), and serve a page where the owner picks their network. Both Pis will need the home Wi-Fi.

### Quiet hours
`quiet_start = 22`, `quiet_end = 6` so the panel doesn't flash at night.

### Battery (later)
Likely a PiSugar S Plus. The plan is wake → redraw → full shutdown on a schedule, since e-ink holds its image with no power. Keep power draw in mind when touching the refresh loop.
