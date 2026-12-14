"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");
const { analyze, color, maximumAbsoluteDifference, pixel, profile, raster } = require("../ispopt/studio/web/quality-math.js");

function closeTo(actual, expected) {
  assert.ok(Math.abs(actual - expected) < 1e-10, `${actual} should equal ${expected}`);
}

test("clipped ROI keeps native precision and reports population statistics", () => {
  const a = [100, 101, 800, 102, 103, 900];
  const b = new Uint16Array([100, 103, 0, 101, 102, 1023]);
  const result = analyze(a, b, 3, 2, 10, {
    roi: { x: -1, y: 0, width: 3, height: 2 }, tolerance: 1, bins: 5,
  });

  assert.deepEqual(result.roi, { x: 0, y: 0, width: 2, height: 2 });
  assert.equal(result.count, 4);
  assert.equal(result.peak, 1023);
  assert.deepEqual(result.a, { min: 100, max: 103, mean: 101.5, stdDev: Math.sqrt(1.25) });
  assert.equal(result.b.min, 100);
  assert.equal(result.b.max, 103);
  closeTo(result.b.mean, 101.5);
  closeTo(result.b.stdDev, Math.sqrt(1.25));
  assert.equal(result.diff.min, -1);
  assert.equal(result.diff.max, 2);
  closeTo(result.diff.mean, 0);
  closeTo(result.diff.stdDev, Math.sqrt(1.5));
  assert.equal(result.diff.mae, 1);
  assert.equal(result.diff.rmse, Math.sqrt(1.5));
  assert.equal(result.diff.maxAbs, 2);
  closeTo(result.diff.psnr, 20 * Math.log10(1023 / Math.sqrt(1.5)));
  assert.equal(result.diff.nonzeroCount, 3);
  assert.equal(result.diff.nonzeroRatio, 0.75);
  assert.equal(result.diff.overToleranceCount, 1);
  assert.equal(result.diff.overToleranceRatio, 0.25);
  assert.deepEqual(result.histogram.a.counts, [4, 0, 0, 0, 0]);
  assert.deepEqual(result.histogram.b.counts, [4, 0, 0, 0, 0]);
  assert.deepEqual(result.histogram.diff.counts, [0, 0, 4, 0, 0]);
});

test("uniform positive bias, zero error and sparse full-scale errors", () => {
  const biased = analyze([1, 2, 3], [5, 6, 7], 3, 1, 8, { tolerance: 4 });
  assert.equal(biased.diff.mean, 4);
  assert.equal(biased.diff.stdDev, 0);
  assert.equal(biased.diff.mae, 4);
  assert.equal(biased.diff.nonzeroRatio, 1);
  assert.equal(biased.diff.overToleranceRatio, 0);
  closeTo(biased.diff.psnr, 20 * Math.log10(255 / 4));

  const zero = analyze([65535], [65535], 1, 1, 16);
  assert.equal(zero.diff.psnr, Infinity);
  for (const name of ["mean", "stdDev", "mae", "rmse", "maxAbs", "nonzeroRatio", "overToleranceRatio"]) {
    assert.equal(zero.diff[name], 0);
  }

  const sparse = analyze([0, 65535, 9, 9], [65535, 0, 9, 9], 2, 2, 16, { bins: 3 });
  assert.deepEqual(sparse.histogram.diff, { min: -65535, max: 65535, counts: [1, 2, 1] });
  assert.deepEqual(sparse.histogram.a, { min: 0, max: 65535, counts: [3, 0, 1] });
  assert.equal(sparse.diff.maxAbs, 65535);
  assert.equal(sparse.diff.nonzeroRatio, 0.5);
  closeTo(sparse.diff.psnr, 10 * Math.log10(2));
});

test("pixel and profiles use absolute coordinates and preserve signed polarity", () => {
  const a = [1, 2, 3, 4, 5, 6];
  const b = [9, 2, 1, 5, 7, 4];
  const roi = { x: 1, y: 0, width: 3, height: 2 };
  assert.deepEqual(profile(a, b, 3, 2, 8, "horizontal", 1, { roi }), {
    axis: "horizontal", index: 1, start: 1, a: [5, 6], b: [7, 4], diff: [2, -2],
  });
  assert.deepEqual(profile(a, b, 3, 2, 8, "vertical", 2, { roi }), {
    axis: "vertical", index: 2, start: 0, a: [3, 6], b: [1, 4], diff: [-2, -2],
  });
  assert.deepEqual(pixel(a, b, 3, 2, 8, 2, 1), { x: 2, y: 1, a: 6, b: 4, diff: -2 });
  assert.throws(() => profile(a, b, 3, 2, 8, "vertical", 0, { roi }), RangeError);
  assert.throws(() => profile(a, b, 3, 2, 8, "horizontal", 2), RangeError);
  assert.throws(() => profile(a, b, 3, 2, 8, "other", 1), RangeError);
  assert.throws(() => pixel(a, b, 3, 2, 8, 3, 0), RangeError);
});

test("heatmaps share legend colors and saturate at the native units set by gain", () => {
  const a = [16, 0, 28, 4095];
  const b = [0, 16, 28, 4095];
  const signed = raster(a, b, 2, 2, 12, "signed", 256);
  const absolute = raster(a, b, 2, 2, 12, "absolute", 256);

  assert.ok(signed instanceof Uint8ClampedArray);
  assert.deepEqual([...signed], [
    ...color(-16, 12, "signed", 256), 255,
    ...color(16, 12, "signed", 256), 255,
    ...color(0, 12, "signed", 256), 255,
    ...color(0, 12, "signed", 256), 255,
  ]);
  assert.deepEqual([...signed.slice(0, 12)], [38, 99, 235, 255, 220, 38, 38, 255, 248, 250, 252, 255]);
  assert.deepEqual([...absolute], [255, 230, 76, 255, 255, 230, 76, 255, 0, 0, 0, 255, 0, 0, 0, 255]);
  assert.deepEqual(color(0.5 * 4095 / 256, 12, "absolute", 256), [204, 58, 32]);
  assert.deepEqual([...raster([0, 1023], [1023, 0], 2, 1, 10, "b", 8)], [255, 255, 255, 255, 0, 0, 0, 255]);
  assert.deepEqual([...raster([0, 1023], [1023, 0], 2, 1, 10, "a")], [0, 0, 0, 255, 255, 255, 255, 255]);
});

test("whole-image difference gives one-code errors the full display range at 10 and 16 bits", () => {
  for (const [bitDepth, maxValue] of [[10, 1000], [16, 65535]]) {
    const a = [maxValue, maxValue - 1, 0];
    const b = new Uint16Array([maxValue - 1, maxValue, 0]);
    const maximum = maximumAbsoluteDifference(a, b, 3, 1, bitDepth, maxValue);
    assert.equal(maximum, 1);
    assert.equal(maximumAbsoluteDifference(b, a, 3, 1, bitDepth, maxValue), maximum);
    const gain = maxValue / maximum;
    assert.deepEqual([...raster(a,b,3,1,bitDepth,"absolute",gain,maxValue)],
      [255,230,76,255,255,230,76,255,0,0,0,255]);
    assert.deepEqual([...raster(a,b,3,1,bitDepth,"signed",gain,maxValue)],
      [38,99,235,255,220,38,38,255,248,250,252,255]);
  }
});

test("whole-image and ROI maxima stay distinct and equal images have zero maximum", () => {
  const a = [200, 200, 200];
  const b = [200, 200, 196];
  assert.equal(maximumAbsoluteDifference(a,b,3,1,10),4);
  assert.equal(analyze(a,b,3,1,10,{roi:{x:0,y:0,width:2,height:1}}).diff.maxAbs,0);
  assert.equal(maximumAbsoluteDifference(a,[...a],3,1,10),0);
  assert.throws(() => maximumAbsoluteDifference(a,[200,200],3,1,10),RangeError);
  assert.throws(() => maximumAbsoluteDifference(a,[200,200,1024],3,1,10),RangeError);
});

test("empty regions and malformed dimensions, samples, options and gain fail explicitly", () => {
  assert.throws(() => analyze([], [], 0, 1, 10), RangeError);
  assert.throws(() => analyze([0], [0], 1.5, 1, 10), RangeError);
  assert.throws(() => analyze([0], [0], 2, 1, 10), RangeError);
  assert.throws(() => analyze([0], [0], 1, 1, 17), RangeError);
  assert.throws(() => analyze([0], [256], 1, 1, 8), RangeError);
  assert.throws(() => analyze([0], [0.5], 1, 1, 8), RangeError);
  assert.throws(() => analyze([0], [NaN], 1, 1, 8), RangeError);
  assert.throws(() => analyze([0], [0], 1, 1, 8, { roi: { x: 5, y: 0, width: 1, height: 1 } }), RangeError);
  assert.throws(() => analyze([0], [0], 1, 1, 8, { roi: { x: 0, y: 0, width: 0, height: 1 } }), RangeError);
  assert.throws(() => analyze([0], [0], 1, 1, 8, { bins: 0 }), RangeError);
  assert.throws(() => analyze([0], [0], 1, 1, 8, { tolerance: -1 }), RangeError);
  assert.throws(() => raster([0], [0], 1, 1, 8, "signed", 0), RangeError);
});
