// Keep the file:// dashboard standalone. Exercise its actual inline parser.
const { readFileSync } = require("node:fs");
const { test } = require("node:test");
const assert = require("node:assert/strict");
const html = readFileSync(require.resolve("../Liberator.html"), "utf8");
const source = html.slice(html.indexOf("function parseJob"), html.indexOf("let job = null"));
const parse = Function(source + "\nreturn parseJob;")();

test("groups by extrusion height, excluding travel and Z hops", () => {
  const job = parse(`G28
G90
M82
G0 X10 Y10 Z0.2
G1 X30 E2 ; perimeter
G1 Z1
G0 Y20
G1 Z0.2
G1 X10 E4
G92 E0
G1 Z0.4
G1 Y10 E1`);
  assert.deepEqual(job.layers, [[0.2, [10,10,30,10,30,20,10,20]], [0.4,[10,20,10,10]]]);
  assert.equal(job.count, 3);
  assert.equal(job.x1 - job.x0, 20);
});

test("relative axes, retraction recovery and independent extrusion mode", () => {
  const job = parse("g91\ng1z.2\ng1e-2\ng1x5e2\ng1y5e1\ng90\nm83\ng1x8e1");
  assert.deepEqual(job.layers, [[0.2,[5,0,5,5,5,5,8,5]]]);
});

test("rejects incomplete previews", () => {
  for (const line of ["G2 X3", "G20", "G1 Xoops", "G92 X2", "G1 Z1 X4 E3", "T1"])
    assert.throws(() => parse("G1 X2 E1\n" + line), /Unsupported/);
  assert.throws(() => parse("G0 X1\nG1 E3"), /No linear/);
});
