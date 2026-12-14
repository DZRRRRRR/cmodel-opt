/* Native single-channel samples, unsigned and row-major, in arrays or typed arrays.
 * Width and height specify the full source. The optional integer ROI uses
 * {x, y, width, height} in source coordinates and is clipped to the source.
 * Empty intersections and invalid inputs throw. Histograms cover an inclusive
 * integer domain, with bucket floor((value - min) * counts.length / (max - min + 1)).
 * Difference is always B - A. Ratios are in [0, 1], tolerance is in sample
 * units (strictly greater), and standard deviations describe the population.
 * Raster bytes are RGBA for display. Analysis always reads the native samples.
 */
(function initializeQualityMath() {
  "use strict";

  function samplePeak(bitDepth, maxValue) {
    if (!Number.isInteger(bitDepth) || bitDepth < 8 || bitDepth > 16) {
      throw new RangeError("Sample bit depth must be an integer from 8 to 16");
    }
    const canonical = 2 ** bitDepth - 1;
    if (maxValue === undefined) return canonical;
    if (!Number.isInteger(maxValue) || maxValue < 2 ** (bitDepth - 1) || maxValue > canonical) {
      throw new RangeError("Sample maximum does not match its bit depth");
    }
    return maxValue;
  }

  function isSampleArray(data) {
    return Array.isArray(data) || (ArrayBuffer.isView(data) && typeof data.length === "number");
  }

  function validateImage(a, b, width, height, bitDepth, maxValue) {
    const length = width * height;
    if (!Number.isSafeInteger(width) || !Number.isSafeInteger(height) ||
        width <= 0 || height <= 0 || !Number.isSafeInteger(length)) {
      throw new RangeError("Invalid image dimensions");
    }
    if (!isSampleArray(a) || !isSampleArray(b) || a.length !== length || b.length !== length) {
      throw new RangeError("Both sample arrays must match the image dimensions");
    }
    return samplePeak(bitDepth, maxValue);
  }

  function clippedRoi(width, height, roi) {
    if (roi === undefined) return { x: 0, y: 0, width, height };
    const right = roi?.x + roi?.width;
    const bottom = roi?.y + roi?.height;
    if (![roi?.x, roi?.y, roi?.width, roi?.height, right, bottom].every(Number.isSafeInteger) ||
        roi.width <= 0 || roi.height <= 0) {
      throw new RangeError("ROI must have integer coordinates and positive dimensions");
    }
    const x = Math.max(0, roi.x);
    const y = Math.max(0, roi.y);
    const clippedWidth = Math.min(width, right) - x;
    const clippedHeight = Math.min(height, bottom) - y;
    if (clippedWidth <= 0 || clippedHeight <= 0) throw new RangeError("ROI does not intersect the image");
    return { x, y, width: clippedWidth, height: clippedHeight };
  }

  function validatePair(valueA, valueB, peak) {
    if (!Number.isInteger(valueA) || valueA < 0 || valueA > peak ||
        !Number.isInteger(valueB) || valueB < 0 || valueB > peak) {
      throw new RangeError("Sample is outside the specified bit depth");
    }
  }

  function moments() {
    return { min: Infinity, max: -Infinity, mean: 0, sumSquaredDeviations: 0 };
  }

  function accumulate(stats, value, count) {
    stats.min = Math.min(stats.min, value);
    stats.max = Math.max(stats.max, value);
    const delta = value - stats.mean;
    stats.mean += delta / count;
    stats.sumSquaredDeviations += delta * (value - stats.mean);
  }

  function summarize(stats, count) {
    const { min, max, mean, sumSquaredDeviations } = stats;
    return { min, max, mean, stdDev: Math.sqrt(Math.max(0, sumSquaredDeviations / count)) };
  }

  function analyze(a, b, width, height, bitDepth, { roi, tolerance = 0, bins = 64, maxValue } = {}) {
    const peak = validateImage(a, b, width, height, bitDepth, maxValue);
    const region = clippedRoi(width, height, roi);
    if (!Number.isFinite(tolerance) || tolerance < 0) throw new RangeError("Invalid tolerance");
    if (!Number.isInteger(bins) || bins < 1 || bins > 65536) throw new RangeError("Invalid histogram bin count");

    const statsA = moments();
    const statsB = moments();
    const statsDiff = moments();
    const histogramA = new Array(bins).fill(0);
    const histogramB = new Array(bins).fill(0);
    const histogramDiff = new Array(bins).fill(0);
    const intensityDomain = peak + 1;
    const differenceDomain = 2 * peak + 1;
    let count = 0;
    let sumAbs = 0;
    let sumSquared = 0;
    let maxAbs = 0;
    let nonzeroCount = 0;
    let overToleranceCount = 0;

    for (let y = region.y; y < region.y + region.height; y += 1) {
      const first = y * width + region.x;
      const end = first + region.width;
      for (let offset = first; offset < end; offset += 1) {
        const valueA = a[offset];
        const valueB = b[offset];
        validatePair(valueA, valueB, peak);
        const difference = valueB - valueA;
        const magnitude = Math.abs(difference);
        count += 1;
        accumulate(statsA, valueA, count);
        accumulate(statsB, valueB, count);
        accumulate(statsDiff, difference, count);
        sumAbs += magnitude;
        sumSquared += difference * difference;
        maxAbs = Math.max(maxAbs, magnitude);
        if (magnitude !== 0) nonzeroCount += 1;
        if (magnitude > tolerance) overToleranceCount += 1;
        histogramA[Math.floor(valueA * bins / intensityDomain)] += 1;
        histogramB[Math.floor(valueB * bins / intensityDomain)] += 1;
        histogramDiff[Math.floor((difference + peak) * bins / differenceDomain)] += 1;
      }
    }

    const rmse = Math.sqrt(sumSquared / count);
    return {
      roi: region, count, peak, tolerance,
      a: summarize(statsA, count),
      b: summarize(statsB, count),
      diff: {
        ...summarize(statsDiff, count), mae: sumAbs / count, rmse, maxAbs,
        psnr: rmse === 0 ? Infinity : 20 * Math.log10(peak / rmse),
        nonzeroCount, nonzeroRatio: nonzeroCount / count,
        overToleranceCount, overToleranceRatio: overToleranceCount / count,
      },
      histogram: {
        a: { min: 0, max: peak, counts: histogramA },
        b: { min: 0, max: peak, counts: histogramB },
        diff: { min: -peak, max: peak, counts: histogramDiff },
      },
    };
  }

  // index is the absolute row/column, and start is the first sampled x/y.
  function profile(a, b, width, height, bitDepth, axis, index, { roi, maxValue } = {}) {
    const peak = validateImage(a, b, width, height, bitDepth, maxValue);
    const region = clippedRoi(width, height, roi);
    if (axis !== "horizontal" && axis !== "vertical") throw new RangeError("Invalid profile axis");
    const horizontal = axis === "horizontal";
    const crossStart = horizontal ? region.y : region.x;
    const crossLength = horizontal ? region.height : region.width;
    if (!Number.isSafeInteger(index) || index < crossStart || index >= crossStart + crossLength) {
      throw new RangeError("Profile index is outside the ROI");
    }
    const start = horizontal ? region.x : region.y;
    const length = horizontal ? region.width : region.height;
    const step = horizontal ? 1 : width;
    const first = horizontal ? index * width + start : start * width + index;
    const valuesA = new Array(length);
    const valuesB = new Array(length);
    const differences = new Array(length);
    for (let i = 0; i < length; i += 1) {
      const offset = first + i * step;
      const valueA = a[offset];
      const valueB = b[offset];
      validatePair(valueA, valueB, peak);
      valuesA[i] = valueA;
      valuesB[i] = valueB;
      differences[i] = valueB - valueA;
    }
    return { axis, index, start, a: valuesA, b: valuesB, diff: differences };
  }

  function pixel(a, b, width, height, bitDepth, x, y, maxValue) {
    const peak = validateImage(a, b, width, height, bitDepth, maxValue);
    if (!Number.isSafeInteger(x) || !Number.isSafeInteger(y) || x < 0 || y < 0 || x >= width || y >= height) {
      throw new RangeError("Pixel coordinates are outside the image");
    }
    const offset = y * width + x;
    const valueA = a[offset];
    const valueB = b[offset];
    validatePair(valueA, valueB, peak);
    return { x, y, a: valueA, b: valueB, diff: valueB - valueA };
  }

  function maximumAbsoluteDifference(a, b, width, height, bitDepth, maxValue) {
    const peak = validateImage(a, b, width, height, bitDepth, maxValue);
    let maximum = 0;
    for (let index = 0; index < a.length; index += 1) {
      const valueA = a[index];
      const valueB = b[index];
      validatePair(valueA, valueB, peak);
      maximum = Math.max(maximum, Math.abs(valueB - valueA));
    }
    return maximum;
  }

  const black = [0, 0, 0];
  const orange = [204, 58, 32];
  const yellow = [255, 230, 76];
  const neutral = [248, 250, 252];
  const blue = [38, 99, 235];
  const red = [220, 38, 38];

  function validateDisplay(mode, gain) {
    if (!["a", "b", "absolute", "signed"].includes(mode)) throw new RangeError("Invalid display mode");
    if (!Number.isFinite(gain) || gain <= 0) throw new RangeError("Gain must be finite and positive");
  }

  function blend(output, offset, from, to, amount) {
    for (let channel = 0; channel < 3; channel += 1) {
      output[offset + channel] = Math.round(from[channel] + (to[channel] - from[channel]) * amount);
    }
  }

  function writeColor(output, offset, value, peak, mode, gain) {
    if (mode === "a" || mode === "b") {
      const gray = Math.round(value * 255 / peak);
      output[offset] = gray;
      output[offset + 1] = gray;
      output[offset + 2] = gray;
      return;
    }
    const amount = Math.min(1, Math.abs(value) / peak * gain);
    if (mode === "signed") {
      blend(output, offset, neutral, value < 0 ? blue : red, amount);
    } else if (amount <= 0.5) {
      blend(output, offset, black, orange, amount * 2);
    } else {
      blend(output, offset, orange, yellow, amount * 2 - 1);
    }
  }

  // Gain controls error modes only. Values saturate at |value| = peak / gain.
  // color() also accepts fractional display values for use in a legend.
  function color(value, bitDepth, mode, gain = 1, maxValue) {
    const peak = samplePeak(bitDepth, maxValue);
    validateDisplay(mode, gain);
    const grayMode = mode === "a" || mode === "b";
    if (!Number.isFinite(value) || value < (grayMode ? 0 : -peak) || value > peak) {
      throw new RangeError("Display value is outside the sample domain");
    }
    const rgb = [0, 0, 0];
    writeColor(rgb, 0, value, peak, mode, gain);
    return rgb;
  }

  function raster(a, b, width, height, bitDepth, mode, gain = 1, maxValue) {
    const peak = validateImage(a, b, width, height, bitDepth, maxValue);
    validateDisplay(mode, gain);
    const rgba = new Uint8ClampedArray(a.length * 4);
    for (let i = 0; i < a.length; i += 1) {
      const valueA = a[i];
      const valueB = b[i];
      validatePair(valueA, valueB, peak);
      let value = valueB - valueA;
      if (mode === "a") value = valueA;
      if (mode === "b") value = valueB;
      writeColor(rgba, i * 4, value, peak, mode, gain);
      rgba[i * 4 + 3] = 255;
    }
    return rgba;
  }

  const api = Object.freeze({ analyze, profile, pixel, maximumAbsoluteDifference, color, raster });
  if (typeof module === "object" && module.exports) {
    module.exports = api;
  } else {
    globalThis.QualityMath = api;
  }
}());
