const test = require("node:test");
const assert = require("node:assert/strict");
require("../ispopt/studio/web/quality-input.js");
const math = require("../ispopt/studio/web/quality-math.js");
const {parse, loadPair} = globalThis.StudioQualityInput;
const input = (...pieces) => Uint8Array.from(Buffer.concat(pieces.map(piece => Buffer.from(piece)))).buffer;
const file = (...pieces) => new Blob([input(...pieces)]);

test("P5 keeps whitespace and comment marker bytes when they start the raster", () => {
  assert.deepEqual([...parse(input("P5\n2 1\n255\n", [32, 35])).pixels], [32, 35]);
  assert.deepEqual([...parse(input("P5\r\n2 1\r\n255\r\n", [10, 35])).pixels], [10, 35]);
  assert.deepEqual([...parse(input("P5\n2 1\n255\r", [10, 35])).pixels], [10, 35]);
  assert.deepEqual([...parse(input("P5\n2 1\n65535\n", [0x12, 0x34, 0xfe, 0xdc])).pixels], [0x1234, 0xfedc]);
});

test("P2 reads comments, validates sample values and rejects short or extra rasters", () => {
  const data = parse(input("P2\n# title\n2 1\n1000\n 32 # sample\n 951\n"));
  assert.equal(data.bitDepth, 10);
  assert.deepEqual([...data.pixels], [32, 951]);
  assert.throws(() => parse(input("P2 2 1 1000 32")), /无效/);
  assert.throws(() => parse(input("P2 2 1 1000 32 1001")), /无效/);
  assert.throws(() => parse(input("P2 2 1 1000 32 1000 4")), /无效/);
  assert.throws(() => parse(input("P5\n2 1\n65535\n", [1, 2, 3])), /长度/);
});

test("PGM comparison checks dimensions and equal max values even within the same bit depth", async () => {
  const a = file("P2 2 1 1000 50 51");
  const b = file("P2 2 1 1000 53 55");
  const pair = await loadPair(a, b);
  assert.equal(pair.maxValue, 1000);
  await assert.rejects(loadPair(a, file("P2 2 1 1023 53 55")), /量化上限/);
  await assert.rejects(loadPair(a, file("P2 1 2 1000 53 55")), /尺寸/);
  const metrics = math.analyze(pair.original, pair.candidate, 2, 1, 10, {maxValue: 1000});
  assert.equal(metrics.peak, 1000);
  assert.equal(metrics.diff.rmse, Math.sqrt(12.5));
  assert.equal(metrics.diff.psnr, 20 * Math.log10(1000 / Math.sqrt(12.5)));
  const identical = math.analyze(pair.original, pair.original, 2, 1, 10, {maxValue: 1000});
  assert.equal(identical.diff.mae, 0);
  assert.equal(identical.diff.psnr, Infinity);
  assert.deepEqual(math.color(1000, 10, "a", 1, 1000), [255, 255, 255]);
});
