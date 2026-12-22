// The chart's own maths (anchored VWAP, date lookup, zoom and pan), run without a browser.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';

const SF = {icons:{}, drawer:[], cmds:[], terms:[], css(){}};
const ctx = vm.createContext({SF, document:{readyState:'loading', addEventListener(){}}, console});
vm.runInContext(fs.readFileSync(new URL('../../stockfinder/web/mods/chart.js', import.meta.url), 'utf8'), ctx);
const {vwap, barAt, zoomView, panView} = SF.chart;
const near = (a, b) => assert.ok(Math.abs(a - b) < 1e-9, `${a} vs ${b}`);

// typical prices 10, 20, 30 on volumes 1, 1, 2
const b = {h:[11, 21, 31], l:[9, 19, 29], c:[10, 20, 30], v:[1, 1, 2]};
let w = vwap(b, 0); near(w[0], 10); near(w[1], 15); near(w[2], 22.5);
w = vwap(b, 1); assert.equal(w[0], null); near(w[1], 20); near(w[2], 80 / 3);
assert.equal(vwap({...b, v:[0, 0, 0]}, 0)[2], null);

const t = ['2026-01-02', '2026-01-05', '2026-01-06'];
assert.equal(barAt(t, '2026-01-04'), 0);      // Sunday sits on Friday
assert.equal(barAt(t, '2026-01-05'), 1);
assert.equal(barAt(t, '2030-01-01'), 2);
assert.equal(barAt(t, '2020-01-01'), -1);

// zooming keeps the bar under the cursor still, and never leaves the data
const z = zoomView([100, 200], .25, .5, 500, 5); near(z[0], 112.5); near(z[1], 162.5);
const out = zoomView([100, 200], .5, 100, 500, 5); near(out[0], 0); near(out[1], 505);
near(zoomView([100, 200], .5, 1e-6, 500, 5)[1] - zoomView([100, 200], .5, 1e-6, 500, 5)[0], 12);
const p = panView([400, 500], 50, 500, 5); near(p[0], 405); near(p[1], 505);
near(panView([10, 50], -99, 500, 5)[0], 0);

// every glossary entry points at real fields
for(const x of SF.terms) for(const k of ['id', 'term', 'cat', 'short', 'body', 'why', 'watch']) assert.ok(x[k], `${x.id} is missing ${k}`);
console.log('chart maths ok');
