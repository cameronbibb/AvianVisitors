/* Plate view: the Audubon "Birds of America" plate of the most-heard bird
 * over the last 24 hours (the same window the e-ink frame uses).
 *
 * Self-contained on purpose. apt.js only owns the fourth tab (#v3) and fires
 * an `avian:view` event from go(); everything else lives here. Load this
 * before apt.js so the listener exists when apt.js restores a saved view.
 *
 * The pure helpers (slugify, validPlates, selectPlate, romanPlate) are also
 * exported for node tests, and must stay in step with the frame's Python
 * selection: tests/fixtures/plate_selection_cases.json is shared by both.
 */
(function (factory) {
  var api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  if (typeof window !== 'undefined' && typeof document !== 'undefined') api.boot(window, document);
})(function () {
  'use strict';

  var PLATE_VIEW = 3;
  var HOURS = 24;
  var REFRESH_MS = 5 * 60 * 1000;
  var ATLAS_WAIT_MS = 3000;
  var RECENT_URL = './avian/api/birdnet-api.php?action=recent&hours=' + HOURS;
  var PLATE_DIR = './assets/plate/plates/';
  var INDEX_URL = PLATE_DIR + 'index.json';
  var SLUG_RE = /^[a-z0-9][a-z0-9-]*$/;
  var FILE_RE = /^[a-z0-9][a-z0-9-]*\.jpg$/;
  var SOURCE_RE = /^https:\/\/www\.audubon\.org\//;

  // Same as frame/display.py: re.sub(r"[^a-z0-9]+", "-", sci.lower()).strip("-")
  function slugify(sci) {
    return String(sci == null ? '' : sci).toLowerCase()
      .replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '');
  }

  function validPlates(index) {
    var out = {};
    var plates = index && typeof index === 'object' ? index.plates : null;
    if (!plates || typeof plates !== 'object' || Array.isArray(plates)) return out;
    Object.keys(plates).forEach(function (slug) {
      var entry = plates[slug];
      if (!SLUG_RE.test(slug) || !entry || typeof entry !== 'object' || Array.isArray(entry)) return;
      if (typeof entry.file !== 'string' || !FILE_RE.test(entry.file)) return;
      out[slug] = entry;
    });
    return out;
  }

  // display.py counts a missing or zero n as 1 (`int(s.get("n") or 1)`).
  function callCount(n) {
    var v = parseInt(n, 10);
    return v > 0 ? v : 1;
  }

  function byCode(a, b) { return a < b ? -1 : a > b ? 1 : 0; }

  // Most calls wins; ties go to the most recently heard, then to the
  // scientific name, so the choice never flickers between equal birds.
  function selectPlate(species, index) {
    if (!Array.isArray(species)) return null;
    var plates = validPlates(index);
    var candidates = [];
    species.forEach(function (row) {
      if (!row || typeof row !== 'object' || typeof row.sci !== 'string') return;
      var slug = slugify(row.sci);
      if (!slug || !Object.prototype.hasOwnProperty.call(plates, slug)) return;
      candidates.push({
        sci: row.sci,
        com: typeof row.com === 'string' ? row.com : '',
        n: callCount(row.n),
        last_seen: typeof row.last_seen === 'string' ? row.last_seen : '',
        slug: slug,
        plate: plates[slug]
      });
    });
    candidates.sort(function (a, b) {
      return (b.n - a.n) || byCode(b.last_seen, a.last_seen) || byCode(a.sci, b.sci);
    });
    return candidates[0] || null;
  }

  // Havell's engraved plates count the four hundreds additively (CCCC).
  function romanPlate(n) {
    n = typeof n === 'number' ? Math.floor(n) : NaN;
    if (!(n > 0) || n > 999) return '';
    var out = new Array(Math.floor(n / 100) + 1).join('C');
    n %= 100;
    [[90, 'XC'], [50, 'L'], [40, 'XL'], [10, 'X'], [9, 'IX'], [5, 'V'], [4, 'IV'], [1, 'I']]
      .forEach(function (pair) { while (n >= pair[0]) { out += pair[1]; n -= pair[0]; } });
    return out;
  }

  function boot(win, doc) {
    // The frame screenshots only the collage; never spend a request on it.
    if (win.__avianFrameCapture) return;
    var section = doc.getElementById('v3');
    if (!section || section.__plateView) return;
    section.__plateView = true;

    section.innerHTML =
      '<div class="plate-view" data-state="idle">' +
        '<figure class="plate-figure">' +
          '<div class="plate-frame"><img class="plate-img" alt="" decoding="async"></div>' +
          '<figcaption class="plate-caption">' +
            '<button type="button" class="plate-name"></button>' +
            '<p class="plate-meta"></p>' +
            '<p class="plate-count"></p>' +
            '<p class="plate-credit">J. J. Audubon, <i>The Birds of America</i>' +
              '<span class="plate-source"> · <a target="_blank" rel="noopener">audubon.org</a></span></p>' +
          '</figcaption>' +
        '</figure>' +
        '<p class="plate-message" role="status" aria-live="polite">' +
          '<span class="plate-message-text"></span>' +
          '<button type="button" class="plate-to-collage" hidden>see the collage</button>' +
        '</p>' +
      '</div>';

    var root = section.firstChild;
    var img = root.querySelector('.plate-img');
    var nameBtn = root.querySelector('.plate-name');
    var meta = root.querySelector('.plate-meta');
    var count = root.querySelector('.plate-count');
    var source = root.querySelector('.plate-source');
    var sourceLink = source.querySelector('a');
    var message = root.querySelector('.plate-message');
    var messageText = message.querySelector('.plate-message-text');
    var toCollage = message.querySelector('.plate-to-collage');

    var active = false;
    var timer = 0;
    var loadedAt = 0;
    var generation = 0;
    var shownSlug = '';
    var currentSci = '';

    function setState(state, text, offerCollage) {
      root.setAttribute('data-state', state);
      messageText.textContent = text || '';
      toCollage.hidden = !offerCollage;
    }

    toCollage.addEventListener('click', function () {
      var tab = doc.querySelector('#slider button[data-i="0"]');
      if (tab) tab.click();
    });

    function fetchJson(url) {
      return win.fetch(url, { cache: 'no-store' }).then(function (r) {
        if (!r.ok) throw new Error('HTTP ' + r.status);
        return r.json();
      });
    }

    function render(picked, heard) {
      if (!picked) {
        shownSlug = '';
        currentSci = '';
        img.removeAttribute('src');
        if (heard) setState('empty', 'None of today\u2019s birds has an Audubon plate yet.', true);
        else setState('empty', 'No birds heard in the last 24 hours.');
        return;
      }
      var entry = picked.plate;
      var roman = romanPlate(entry.plate);
      var title = typeof entry.title === 'string' && entry.title ? entry.title : (picked.com || picked.sci);
      currentSci = picked.sci;
      nameBtn.textContent = picked.com || picked.sci;
      nameBtn.setAttribute('aria-label', 'Open the postcard for ' + (picked.com || picked.sci));
      meta.textContent = (roman ? 'Plate ' + roman + ' \u00b7 ' : '') + title;
      count.textContent = picked.n + (picked.n === 1 ? ' call' : ' calls') + ' in the last 24 hours';
      var href = typeof entry.source === 'string' && SOURCE_RE.test(entry.source) ? entry.source : '';
      source.hidden = !href;
      if (href) sourceLink.href = href; else sourceLink.removeAttribute('href');
      img.alt = title + (roman ? ', plate ' + roman : '') + ', from Audubon\u2019s The Birds of America';
      if (entry.width > 0 && entry.height > 0) {
        img.width = entry.width;
        img.height = entry.height;
      }
      if (picked.slug === shownSlug && img.complete && img.naturalWidth) {
        setState('ready');
        return;
      }
      shownSlug = picked.slug;
      setState('loading');
      img.src = PLATE_DIR + entry.file;
    }

    img.addEventListener('load', function () {
      if (root.getAttribute('data-state') === 'loading') setState('ready');
    });
    img.addEventListener('error', function () {
      if (!img.getAttribute('src')) return;
      shownSlug = '';
      setState('error', 'The plate image could not be loaded. It will try again shortly.');
    });

    function load() {
      var mine = ++generation;
      if (root.getAttribute('data-state') === 'idle') setState('loading');
      return Promise.all([fetchJson(RECENT_URL), fetchJson(INDEX_URL)]).then(function (parts) {
        if (mine !== generation) return;
        loadedAt = Date.now();
        var species = parts[0] && Array.isArray(parts[0].species) ? parts[0].species : [];
        render(selectPlate(species, parts[1]), species.length > 0);
      }).catch(function (error) {
        if (mine !== generation) return;
        if (win.console) win.console.warn('plate view fetch failed', error);
        // Keep a plate that is already showing; only explain when there is none.
        if (!shownSlug) setState('error', 'Couldn\u2019t reach the bird station just now. It will try again shortly.');
      });
    }

    function schedule() {
      win.clearTimeout(timer);
      if (!active) return;
      timer = win.setTimeout(function () {
        if (active && !doc.hidden) load();
        schedule();
      }, REFRESH_MS);
    }

    function show(isActive) {
      active = isActive;
      doc.body.classList.toggle('plate-view-active', active);
      if (!active) { win.clearTimeout(timer); return; }
      if (!loadedAt || Date.now() - loadedAt > REFRESH_MS / 5) load();
      schedule();
    }

    doc.addEventListener('avian:view', function (event) {
      show(!!(event.detail && event.detail.view === PLATE_VIEW));
    });
    doc.addEventListener('visibilitychange', function () {
      if (active && !doc.hidden && Date.now() - loadedAt > REFRESH_MS) load();
    });

    // apt.js's openDetailModal only waits for the Atlas while the URL hash
    // names the bird, so a tap on a fresh page load would otherwise vanish.
    // Wait here instead, then open whatever card is available.
    nameBtn.addEventListener('click', function () {
      var sci = currentSci;
      var open = win.__openDetailModal;
      if (!sci || typeof open !== 'function' || nameBtn.getAttribute('aria-busy') === 'true') return;
      var started = Date.now();
      (function attempt() {
        var ready = !!doc.querySelector('#atlasGrid .bird-card');
        if (ready || Date.now() - started >= ATLAS_WAIT_MS) {
          nameBtn.removeAttribute('aria-busy');
          if (sci === currentSci) open(sci, ready ? 0 : 15);
          return;
        }
        nameBtn.setAttribute('aria-busy', 'true');
        win.setTimeout(attempt, 100);
      })();
    });
  }

  return {
    slugify: slugify,
    validPlates: validPlates,
    selectPlate: selectPlate,
    romanPlate: romanPlate,
    boot: boot
  };
});
