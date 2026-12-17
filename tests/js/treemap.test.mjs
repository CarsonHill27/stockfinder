// Squarified treemap core (stockfinder/web/mods/desk.js). Run: node tests/js/treemap.test.mjs
// No npm deps: loads the browser module into a bare vm context (no SF → the UI part is skipped).
import fs from 'node:fs';
import vm from 'node:vm';
import assert from 'node:assert/strict';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const src = fs.readFileSync(path.join(here, '..', '..', 'stockfinder', 'web', 'mods', 'desk.js'), 'utf8');
const ctx = vm.createContext({});
vm.runInContext(src, ctx);
const { squarify, layout, worst, diverge, lum } = ctx.SFTreemap;

let passed = 0;
const test = (name, fn) => { fn(); passed++; console.log('ok -', name); };
const area = r => r.w * r.h;
const near = (a, b, eps = 1e-6) => Math.abs(a - b) <= eps * Math.max(1, Math.abs(b));
const overlap = (a, b) => Math.max(0, Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x)) * Math.max(0, Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y));

test('areas are proportional to values and sum to the box', () => {
  const vals = [33, 13, 10.5, 10, 9, 8.5, 5.2, 3, 2.5, 2, 1.8];
  const W = 1200, H = 700, rects = squarify(vals, 0, 0, W, H);
  const total = vals.reduce((s, v) => s + v, 0);
  assert.equal(rects.length, vals.length);
  assert.ok(near(rects.reduce((s, r) => s + area(r), 0), W * H, 1e-9));
  rects.forEach((r, i) => assert.ok(near(area(r), vals[i] / total * W * H, 1e-9), `rect ${i} area`));
});

test('rects stay inside the box and never overlap', () => {
  const vals = Array.from({ length: 40 }, (_, i) => ((i * 7919) % 97) + 1);
  const X = 10, Y = 20, W = 900, H = 500, rects = squarify(vals, X, Y, W, H);
  for (const r of rects) {
    assert.ok(r.x >= X - 1e-9 && r.y >= Y - 1e-9 && r.x + r.w <= X + W + 1e-6 && r.y + r.h <= Y + H + 1e-6);
  }
  for (let i = 0; i < rects.length; i++) for (let j = i + 1; j < rects.length; j++) assert.ok(overlap(rects[i], rects[j]) < 1e-6, `overlap ${i}/${j}`);
});

test('aspect ratios are reasonable (squarified, not slices)', () => {
  const vals = [6, 6, 4, 3, 2, 2, 1];              // the example from the paper
  const rects = squarify(vals, 0, 0, 6, 4);
  const ar = r => Math.max(r.w / r.h, r.h / r.w);
  assert.ok(Math.max(...rects.map(ar)) <= 3.0, 'paper example worst ratio');
  const many = Array.from({ length: 60 }, (_, i) => 100 / (i + 1));
  const rs = squarify(many, 0, 0, 1600, 900), ratios = rs.map(ar).sort((a, b) => a - b);
  assert.ok(ratios[Math.floor(ratios.length / 2)] < 2.5, 'median aspect ratio');
  assert.ok(ratios[ratios.length - 1] < 8, 'worst aspect ratio');
});

test('deterministic, input order preserved, ties broken by index', () => {
  const vals = [5, 5, 5, 5, 1];
  const a = JSON.stringify(squarify(vals, 0, 0, 400, 300)), b = JSON.stringify(squarify(vals, 0, 0, 400, 300));
  assert.equal(a, b);
  const r = squarify([1, 9], 0, 0, 100, 100);
  assert.ok(area(r[1]) > area(r[0]));             // output index matches input index
});

test('zero, negative and junk values get empty rects', () => {
  const r = squarify([0, -3, NaN, 'x', 4], 0, 0, 100, 50);
  [0, 1, 2, 3].forEach(i => assert.equal(area(r[i]), 0));
  assert.ok(near(area(r[4]), 5000));
  assert.deepEqual(JSON.parse(JSON.stringify(squarify([], 0, 0, 10, 10))), []);
  assert.equal(area(squarify([1, 2], 0, 0, 0, 10)[0]), 0);
});

test('worst() matches the paper definition', () => {
  assert.ok(near(worst([6], 4), 16 * 6 / 36));        // one 6-area cell on a side of 4: 4 x 1.5 → 2.67
  assert.ok(near(worst([6, 6], 4), 1.5));             // two cells stacked in a column 3 wide: 3 x 2 each → 1.5
  assert.equal(worst([], 4), Infinity);
});

test('grouped layout: groups sized by their totals, children inside their group', () => {
  const items = [{ value: 30, group: 'A' }, { value: 10, group: 'A' }, { value: 20, group: 'B' }, { value: 20, group: 'B' }, { value: 20, group: 'C' }];
  const L = layout(items, 1000, 600, { pad: 3, header: 20 });
  assert.equal(L.groups.length, 3);
  const gA = L.groups.find(g => g.name === 'A'), gB = L.groups.find(g => g.name === 'B');
  assert.ok(near(gA.w * gA.h, 1000 * 600 * 40 / 100, 1e-9) && near(gB.w * gB.h, 1000 * 600 * 40 / 100, 1e-9));
  for (const c of L.cells) {
    const g = L.groups.find(G => G.name === items[c.i].group);
    assert.ok(c.x >= g.x && c.y >= g.y && c.x + c.w <= g.x + g.w + 1e-6 && c.y + c.h <= g.y + g.h + 1e-6);
  }
  assert.equal(L.cells.length, items.length);
  assert.equal(layout(items, 500, 300, { groups: false }).groups.length, 0);
});

test('diverging colour: centred at 0, clamps, null is neutral', () => {
  const P = '#22E5A0', N = '#FF4D78', M = '#251F45';
  assert.deepEqual([...diverge(0, 3, P, N, M).rgb], [0x25, 0x1F, 0x45]);
  assert.deepEqual([...diverge(3, 3, P, N, M).rgb], [0x22, 0xE5, 0xA0]);
  assert.deepEqual([...diverge(-99, 3, P, N, M).rgb], [0xFF, 0x4D, 0x78]);
  assert.deepEqual([...diverge(null, 3, P, N, M).rgb], [0x25, 0x1F, 0x45]);
  assert.ok(diverge(1, 3, P, N, M).t < diverge(2, 3, P, N, M).t);
  assert.ok(lum([255, 255, 255]) > 0.99 && lum([0, 0, 0]) === 0);
});

console.log(`\n${passed} passed`);
