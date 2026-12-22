// Plate selection for the website's plate tab. The cases live in a shared
// fixture so the frame (Python) can later run the very same table.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');

const root = path.resolve(__dirname, '..');
const plate = require(path.join(root, 'avian/frontend/assets/plate/plate-view.js'));
const fixture = JSON.parse(fs.readFileSync(path.join(__dirname, 'fixtures/plate_selection_cases.json'), 'utf8'));

for (const c of fixture.cases) {
  test('selectPlate: ' + c.name, () => {
    const picked = plate.selectPlate(c.species, fixture.index);
    assert.equal(picked ? picked.slug : null, c.expect);
    if (picked) {
      assert.equal(picked.plate.file, c.expect + '.jpg');
      assert.ok(picked.sci && typeof picked.sci === 'string');
      assert.ok(picked.n >= 1);
    }
  });
}

test('selectPlate tolerates a missing or broken index and species list', () => {
  const sp = [{ sci: 'Cardinalis cardinalis', n: 3 }];
  for (const bad of [null, undefined, {}, { plates: null }, { plates: [] }, 'x']) {
    assert.equal(plate.selectPlate(sp, bad), null);
  }
  for (const bad of [null, undefined, {}, 'x']) {
    assert.equal(plate.selectPlate(bad, fixture.index), null);
  }
});

test('slugify matches frame/display.py slugify', () => {
  // Expected values are what re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-") gives.
  const cases = {
    'Cardinalis cardinalis': 'cardinalis-cardinalis',
    'Thryothorus ludovicianus': 'thryothorus-ludovicianus',
    '  CARDINALIS   Cardinalis ': 'cardinalis-cardinalis',
    'Aphelocoma woodhouseii': 'aphelocoma-woodhouseii',
    "Anna's (Hummingbird)": 'anna-s-hummingbird',
    '--x--': 'x',
    '': '',
  };
  for (const [input, want] of Object.entries(cases)) assert.equal(plate.slugify(input), want, input);
  const py = fs.readFileSync(path.join(root, 'frame/display.py'), 'utf8');
  assert.match(py, /re\.sub\(r"\[\^a-z0-9\]\+", "-", sci\.lower\(\)\)\.strip\("-"\)/,
    'display.py slugify changed; update plate-view.js slugify to match');
});

test('validPlates keeps only well-formed entries', () => {
  const valid = plate.validPlates(fixture.index);
  assert.deepEqual(Object.keys(valid).sort(), [
    'cardinalis-cardinalis', 'cyanocitta-cristata', 'thryothorus-ludovicianus', 'turdus-migratorius',
  ]);
});

test('romanPlate formats plate numbers like the printed plates', () => {
  assert.equal(plate.romanPlate(159), 'CLIX');
  assert.equal(plate.romanPlate(78), 'LXXVIII');
  assert.equal(plate.romanPlate(102), 'CII');
  assert.equal(plate.romanPlate(131), 'CXXXI');
  assert.equal(plate.romanPlate(435), 'CCCCXXXV');
  assert.equal(plate.romanPlate(0), '');
  assert.equal(plate.romanPlate('x'), '');
});
