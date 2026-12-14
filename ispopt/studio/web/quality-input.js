"use strict";

globalThis.StudioQualityInput = (() => {
  const maxPixels = 10_000_000;
  const maxBytes = 72 * 1024 * 1024;
  const whitespace = byte => byte === 32 || byte >= 9 && byte <= 13;

  function parse(buffer) {
    const bytes = new Uint8Array(buffer);
    if (!bytes.length || bytes.length > maxBytes) throw new Error("文件大小超过本机 PGM 限制。");
    let pos = 0;
    const error = () => new Error("PGM 头部或像素数据无效。");
    function skip() {
      while (pos < bytes.length) {
        if (whitespace(bytes[pos])) pos++;
        else if (bytes[pos] === 35) {
          while (pos < bytes.length && bytes[pos] !== 10 && bytes[pos] !== 13) pos++;
        } else return;
      }
    }
    function integer() {
      skip();
      const start = pos;
      let value = 0;
      while (bytes[pos] >= 48 && bytes[pos] <= 57) {
        value = value * 10 + bytes[pos++] - 48;
        if (!Number.isSafeInteger(value) || pos - start > 12) throw error();
      }
      if (start === pos || pos < bytes.length && !whitespace(bytes[pos]) && bytes[pos] !== 35) throw error();
      return value;
    }

    const magic = bytes[1];
    if (bytes[0] !== 80 || (magic !== 50 && magic !== 53) || !whitespace(bytes[2])) throw new Error("请选择 PGM P2 或 P5 灰度图。");
    pos = 2;
    const width = integer(), height = integer(), maxValue = integer();
    const size = width * height;
    if (width < 1 || height < 1 || width > 16384 || height > 16384 || size > maxPixels) throw new Error("图像尺寸超出本机查看上限。");
    if (maxValue < 128 || maxValue > 65535) throw new Error("PGM 量化范围必须为 8–16 bit。");
    const pixels = new (maxValue < 256 ? Uint8Array : Uint16Array)(size);
    if (magic === 53) {
      if (!whitespace(bytes[pos])) throw error();
      // A raw raster can begin with whitespace or '#'. Consume only the header delimiter.
      const octets = maxValue < 256 ? 1 : 2;
      const rasterBytes = size * octets;
      if (bytes[pos++] === 13 && bytes[pos] === 10 && bytes.length - pos === rasterBytes + 1) pos++;
      if (bytes.length - pos !== rasterBytes) throw new Error("P5 光栅长度与图像尺寸或量化范围不符。");
      for (let index = 0; index < size; index++) {
        const value = octets === 1 ? bytes[pos++] : bytes[pos++] * 256 + bytes[pos++];
        if (value > maxValue) throw error();
        pixels[index] = value;
      }
    } else {
      for (let index = 0; index < size; index++) {
        const value = integer();
        if (value > maxValue) throw error();
        pixels[index] = value;
      }
      skip();
      if (pos !== bytes.length) throw error();
    }
    return {width, height, bitDepth: Math.ceil(Math.log2(maxValue + 1)), maxValue, pixels};
  }

  async function loadPair(fileA, fileB) {
    if (!fileA || !fileB) throw new Error("请选择两张 PGM 图像。");
    if (fileA.size > maxBytes || fileB.size > maxBytes) throw new Error("每张 PGM 文件最大 72 MiB。");
    const a = parse(await fileA.arrayBuffer());
    const b = parse(await fileB.arrayBuffer());
    if (a.width !== b.width || a.height !== b.height) throw new Error("A 和 B 图像的尺寸必须一致。");
    if (a.maxValue !== b.maxValue) throw new Error("A 和 B 的声明量化上限必须一致。");
    const {width, height, bitDepth, maxValue} = a;
    return {width,height,bitDepth,maxValue,original:a.pixels,candidate:b.pixels,
      originX:0,originY:0,fullWidth:width,fullHeight:height,crop:"full",local:true,label:"本地 A/B"};
  }

  return {parse, loadPair};
})();
