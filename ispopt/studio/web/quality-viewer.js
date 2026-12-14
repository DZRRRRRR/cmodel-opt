"use strict";

globalThis.QualityViewer = (() => {
  const sourceLabels = new Map([
    ["original", "原版输出"], ["candidate", "候选输出"], ["current", "当前帧"], ["reference", "参考帧"]
  ]);
  const modeLabels = new Map([
    ["pair", "同步双窗"], ["split", "滑动分割"], ["blink", "A/B 闪切"], ["absolute", "绝对差"], ["signed", "有符号差"]
  ]);
  const number = (value, digits = 2) => Number.isFinite(value) ? value.toLocaleString("zh-CN", {maximumFractionDigits: digits}) : "—";
  const clamp = (value, min, max) => Math.min(max, Math.max(min, value));

  function el(tag, text, className) {
    const node = document.createElement(tag);
    if (text != null) node.textContent = text;
    if (className) node.className = className;
    return node;
  }

  function button(text, handler, className) {
    const control = el("button", text, className);
    control.type = "button";
    if (handler) control.onclick = handler;
    return control;
  }

  function select(label, options, initial, change) {
    const control = el("select");
    const field = el("label", label, "qv-field");
    field.append(control);
    optionsFor(control, options, initial);
    control.onchange = () => change(control.value);
    return {field, control};
  }

  function optionsFor(control, options, initial) {
    control.replaceChildren(...options.map(([value, label]) => {
      const option = el("option", label);
      option.value = value;
      return option;
    }));
    control.value = initial;
  }

  function usableSamples(samples) {
    const valid = [];
    for (const image of samples) {
      const {width, height, bitDepth} = image || {};
      if (!Number.isInteger(width) || !Number.isInteger(height) || width < 1 || height < 1 ||
          width * height > 10_000_000 || width > 16384 || height > 16384 || !Number.isInteger(bitDepth) || bitDepth < 8 || bitDepth > 16) continue;
      const peak = image.maxValue ?? 2 ** bitDepth - 1;
      if (!Number.isInteger(peak) || peak < 2 ** (bitDepth - 1) || peak > 2 ** bitDepth - 1) continue;
      const channels = [...sourceLabels.keys()].filter(key => (Array.isArray(image[key]) || ArrayBuffer.isView(image[key]) && typeof image[key].length === "number") &&
        image[key].length === width * height && image[key].every(value => Number.isInteger(value) && value >= 0 && value <= peak));
      if (channels.length < 2) continue;
      const {originX, originY, fullWidth, fullHeight} = image;
      const hasOrigin = [originX, originY, fullWidth, fullHeight].every(Number.isSafeInteger) &&
        originX >= 0 && originY >= 0 && originX + width <= fullWidth && originY + height <= fullHeight;
      valid.push({image, width, height, bitDepth, peak, channels, hasOrigin});
    }
    return valid;
  }

  function chartLine(parent, attrs) {
    const name = Object.hasOwn(attrs, "d") ? "path" : "line";
    const line = document.createElementNS("http://www.w3.org/2000/svg", name);
    for (const [key, value] of Object.entries(attrs)) line.setAttribute(key, value);
    parent.append(line);
  }

  function chartText(parent, x, y, text, end = false) {
    const label = document.createElementNS("http://www.w3.org/2000/svg", "text");
    label.setAttribute("x", x);
    label.setAttribute("y", y);
    if (end) label.setAttribute("text-anchor", "end");
    label.textContent = text;
    parent.append(label);
  }

  function visibleExtrema(values, limit) {
    const indices = [];
    const bucketWidth = Math.max(1, Math.ceil(values.length / limit));
    for (let start = 0; start < values.length; start += bucketWidth) {
      let low = start, high = start;
      for (let i = start + 1; i < Math.min(values.length, start + bucketWidth); i++) {
        if (values[i] < values[low]) low = i;
        if (values[i] > values[high]) high = i;
      }
      indices.push(Math.min(low, high));
      if (low !== high) indices.push(Math.max(low, high));
    }
    return indices;
  }

  function plot(svg, series, {low, high, xFirst, xLast, baseline, bars = false}) {
    svg.replaceChildren();
    const top = 12, bottom = 92, left = 38, right = 342;
    const sy = value => bottom - (bottom - top) * (value - low) / (high - low || 1);
    const sx = (index, length) => left + (right - left) * (length === 1 ? 0.5 : index / (length - 1));
    for (const value of [...new Set([low, baseline ?? (low + high) / 2, high])]) {
      const y = sy(value);
      chartLine(svg, {x1: left, x2: right, y1: y, y2: y, class: "qv-chart-guide"});
      chartText(svg, left - 4, y + 3, number(value, 0), true);
    }
    chartText(svg, left, 106, number(xFirst, 0));
    chartText(svg, right, 106, number(xLast, 0), true);
    for (const [values, kind] of series) {
      let d = "";
      if (bars) {
        const step = (right - left) / values.length;
        const floor = sy(0);
        for (let i = 0; i < values.length; i++) {
          const x = left + step * i;
          const y = sy(values[i]);
          d += "M" + x + " " + floor + "V" + y + "h" + step + "V" + floor + "Z";
        }
      } else {
        for (const i of visibleExtrema(values, 350)) {
          d += (d ? "L" : "M") + sx(i, values.length).toFixed(2) + " " + sy(values[i]).toFixed(2);
        }
        if (values.length === 1) d += "h1";
      }
      if (d) chartLine(svg, {d, class: "qv-chart-series " + kind + (bars ? " histogram" : "")});
    }
  }

  function makeChart(title) {
    const panel = el("article", null, "qv-analysis-card");
    const header = el("header");
    const heading = el("h4", title);
    header.append(heading);
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", "0 0 355 111");
    svg.setAttribute("role", "img");
    svg.setAttribute("aria-label", title);
    panel.append(header, svg);
    return {panel, header, svg};
  }

  function metricGrid() {
    const table = el("table", null, "qv-stat-table");
    const head = el("thead");
    const labels = el("tr");
    for (const label of ["通道", "均值", "标准差", "最小", "最大"]) {
      const field = el("th", label);
      field.scope = "col";
      labels.append(field);
    }
    head.append(labels);
    const body = el("tbody");
    table.append(head, body);
    const errors = el("dl", null, "qv-contrast-metrics");
    return {table, body, errors};
  }

  function mount(panel, samples, settings = {}) {
    const content = el("div", null, "qv-content");
    const local = el("details", null, "qv-local");
    local.append(el("summary", "本地 PGM 对比"));
    const form = el("form", null, "qv-local-form");
    const children = ["A 文件","B 文件"].map(label => {
      const field = el("label", label, "qv-field");
      const input = el("input");
      input.type = "file";
      input.accept = ".pgm,image/x-portable-graymap";
      field.append(input);
      return {field,input};
    });
    const submit = button("打开 A/B");
    submit.type = "submit";
    const feedback = el("p", null, "qv-local-feedback");
    feedback.setAttribute("role", "status");
    const back = button("返回实验样本");
    back.hidden = true;
    form.append(...children.map(({field}) => field), submit, back);
    local.append(el("p", "同尺寸、同量化上限的 PGM P2／P5 灰度图，8–16 bit，每张最多 1,000 万像素。文件在当前浏览器读取。", "qv-coordinate-note"), form, feedback);
    panel.replaceChildren(content,...(globalThis.StudioQualityInput ? [local] : []));
    let dispose = mountViewer(content,samples,settings);
    let active = true;
    form.onsubmit = async event => {
      event.preventDefault();
      submit.disabled = true;
      feedback.textContent = "正在读取本地像素…";
      try {
        const pair = await globalThis.StudioQualityInput.loadPair(...children.map(({input}) => input.files[0]));
        if (!active) return;
        dispose();
        dispose = mountViewer(content,[pair],{...settings,source:"本地文件 A / B · 独立分析"});
        feedback.textContent = "已打开两张 PGM 图像。";
        local.open = false;
        back.hidden = false;
      } catch (error) {
        if (active) feedback.textContent = error.message;
      } finally {
        if (active) submit.disabled = false;
      }
    };
    back.onclick = () => {
      dispose();
      dispose = mountViewer(content,samples,settings);
      back.hidden = true;
      feedback.textContent = "已返回实验样本。";
    };
    return () => {active = false; dispose();};
  }

  function mountViewer(panel, samples, settings = {}) {
    const entries = usableSamples(samples);
    const math = globalThis.QualityMath;
    panel.replaceChildren();
    if (!entries.length || !math) {
      panel.append(el("h3", "图像分析"), el("p", settings.empty || "可比较的原始像素样本未提供。位深需要 8–16 bit。", "note"));
      return () => {};
    }

    const board = el("div", null, "qv-board");
    const heading = el("header", null, "qv-heading");
    const title = el("div");
    const subtitle = el("p", settings.source || "记录中的原始量化像素", "qv-subtitle");
    title.append(el("h3", "画质评审台"), subtitle);
    const meta = el("p", null, "qv-meta");
    const expanded = button("展开大图", toggleExpanded, "qv-expand");
    const headingActions = el("div", null, "qv-heading-actions");
    headingActions.append(meta, expanded);
    heading.append(title, headingActions);
    const toolbar = el("div", null, "qv-toolbar");
    const local = entries[0].image.local === true;
    const labels = local ? new Map([["original","PGM 文件 A"],["candidate","PGM 文件 B"]]) : sourceLabels;
    const scenes = entries.map(({image}, i) => [String(i), settings.sceneName?.(image) || image.label || image.id || "样本 " + (i + 1)]);
    const sample = select("场景", scenes, "0", value => setSample(Number(value)));
    const channelA = select("A", [], "", value => setChannel("a", value));
    const channelB = select("B", [], "", value => setChannel("b", value));
    channelA.field.classList.add("qv-field-a");
    channelB.field.classList.add("qv-field-b");
    toolbar.append(sample.field, channelA.field, channelB.field);

    const modes = el("div", null, "qv-mode");
    modes.setAttribute("role", "group");
    modes.setAttribute("aria-label", "对比方式");
    const modeButtons = new Map([...modeLabels].map(([key, label]) => [key, button(label, () => setMode(key))]));
    modes.append(...modeButtons.values());
    toolbar.append(modes);

    const viewport = el("div", null, "qv-viewport");
    viewport.tabIndex = 0;
    viewport.setAttribute("role", "region");
    viewport.setAttribute("aria-label", "同步图像视口。滚轮缩放，拖动平移。加减键缩放，0 适屏，1 原像素。");
    const canvas = el("canvas");
    canvas.setAttribute("aria-hidden", "true");
    const paneA = el("span", null, "qv-pane-tag a");
    const paneB = el("span", null, "qv-pane-tag b");
    viewport.append(canvas, paneA, paneB);

    const pictureTools = el("div", null, "qv-picture-tools");
    const navigation = el("div", null, "qv-tool-group");
    navigation.setAttribute("role", "group");
    navigation.setAttribute("aria-label", "缩放和平移");
    const zoomText = el("output", null, "qv-zoom");
    const zoomOut = button("−", () => zoomAt(1 / 1.25));
    zoomOut.setAttribute("aria-label", "缩小图像");
    const zoomIn = button("+", () => zoomAt(1.25));
    zoomIn.setAttribute("aria-label", "放大图像");
    const fitButton = button("适屏", () => resetView("fit"));
    const unitButton = button("1:1", () => resetView("unit"));
    unitButton.title = "每个原像素占一个 CSS 像素";
    const resetViewButton = button("复位", () => resetView("fit", true));
    navigation.append(zoomOut, zoomText, zoomIn, fitButton, unitButton, resetViewButton);
    const tools = el("div", null, "qv-tool-group");
    tools.setAttribute("role", "group");
    tools.setAttribute("aria-label", "像素网格与取样区域");
    const pixelButton = button("像素网格", () => {state.grid = !state.grid; drawSoon();});
    const roiButton = button("框选 ROI", () => {state.roiMode = !state.roiMode; drawSoon();});
    const resetRoi = button("清除 ROI", () => setRoi(null));
    const navNote = el("p", "滚轮按指针缩放 · 拖移画面 · 点击定位像素", "qv-coordinate-note qv-nav-note");
    tools.append(pixelButton, roiButton, resetRoi);
    pictureTools.append(navigation, tools);
    const modeTools = el("div", null, "qv-mode-tools");
    const splitRange = el("input");
    splitRange.type = "range";
    splitRange.min = "0";
    splitRange.max = "100";
    splitRange.value = "50";
    const splitField = el("label", "A / B 分割", "qv-field qv-split-field");
    splitRange.oninput = () => {state.split = Number(splitRange.value) / 100; drawSoon();};
    splitField.append(splitRange);
    const hold = button("按住看 B");
    const flash = button("自动闪切", () => {
      if (blinkTimer == null) {
        blinkTimer = setInterval(() => {
          state.blink = !state.blink;
          drawSoon();
        }, 500);
      } else stopFlash();
      drawSoon();
    });
    const blinkTools = el("div", null, "qv-tool-group");
    blinkTools.append(hold, flash);
    const gains = [["auto", "自动·当前图"], ...[1, 2, 4, 8, 16, 32, 64, 128].map(value => [String(value), value + "×"])];
    const gain = select("热图增益", gains, "auto", value => {
      state.gain = value === "auto" ? null : Number(value);
      surfaces.delete("heat");
      drawSoon();
    });
    const scale = el("div", null, "qv-color-scale");
    const scaleBar = el("span", null, "qv-scale-bar");
    const scaleText = el("span", null, "qv-scale-text");
    const scaleNumbers = el("span", null, "qv-scale-numbers");
    scale.append(scaleBar, scaleNumbers, scaleText);
    modeTools.append(splitField, blinkTools, gain.field, scale);
    const frameTools = el("div", null, "qv-viewer-toolbar");
    frameTools.append(pictureTools, modeTools);

    const pixels = el("div", null, "qv-pixels");
    const position = el("span", "移动指针或点触定位像素");
    const pixelA = el("span", "A —", "qv-pixel-a");
    const pixelB = el("span", "B —", "qv-pixel-b");
    const delta = el("span", "B − A —", "qv-pixel-delta");
    pixels.append(position, pixelA, pixelB, delta);
    const note = el("p", null, "qv-coordinate-note");
    const evidence = el("div", null, "qv-analysis");
    const stats = el("article", null, "qv-analysis-card qv-stats");
    const statsHead = el("header");
    const statsScope = el("span", null, "qv-stat-scope");
    statsHead.append(el("h4", "区域统计"), statsScope);
    const statsTable = metricGrid();
    const sameSource = el("p", "A / B 当前使用同一通道。", "qv-coordinate-note");
    sameSource.hidden = true;
    stats.append(statsHead, statsTable.table, statsTable.errors, sameSource);
    const charts = el("div", null, "qv-charts");
    const histogram = makeChart("像素直方图");
    const histMode = select("分布", [["channels", "A / B 叠加"], ["diff", "有符号差"]], "channels", value => {
      state.histogram = value;
      renderHistogram();
    });
    histogram.header.append(histMode.field);
    const profile = makeChart("像素剖面");
    const profileAxis = select("方向", [["horizontal", "水平"], ["vertical", "垂直"]], "horizontal", value => {
      state.profileAxis = value;
      renderProfile();
    });
    const profileMode = select("读数", [["channels", "A / B"], ["diff", "B − A"]], "channels", value => {
      state.profileMode = value;
      renderProfile();
    });
    const profileControls = el("div", null, "qv-profile-controls");
    profileControls.append(profileAxis.field, profileMode.field);
    profile.header.append(profileControls);
    const profileIndex = el("p", null, "qv-profile-index");
    profile.panel.append(profileIndex);
    const legend = el("div", null, "qv-chart-legend");
    legend.append(el("span", "A", "qv-legend-a"), el("span", "B", "qv-legend-b"), el("span", "B − A", "qv-legend-diff"));
    charts.append(histogram.panel, profile.panel, legend);
    evidence.append(stats, charts);
    const dialog = el("dialog", null, "qv-dialog");
    dialog.setAttribute("aria-label", "画质评审大图");
    panel.append(board, dialog);
    board.append(heading, toolbar, frameTools, viewport, pixels, navNote, note, evidence);

    const state = {
      sample: entries[0], a: null, b: null, mode: "pair", gain: null, split: 0.5, zoom: 1,
      cx: 0, cy: 0, fit: true, grid: false, roiMode: false, roi: null, hover: null, lockedPixel: null,
      blink: false, histogram: "channels", profileAxis: "horizontal", profileMode: "channels"
    };
    const context = canvas.getContext("2d");
    const surfaces = new Map();
    const sampleMaxima = new WeakMap();
    const pointers = new Map();
    let gesture, frame, blinkTimer, metrics, profileKey, legendKey;
    let viewWidth = 0, viewHeight = 0, keyboardHold = false;

    function toggleExpanded() {
      if (dialog.open) dialog.close();
      else {
        dialog.append(board);
        expanded.textContent = "退出大图";
        dialog.showModal();
        viewport.focus({preventScroll: true});
      }
    }

    dialog.onclose = () => {
      panel.insertBefore(board, dialog);
      expanded.textContent = "展开大图";
      expanded.focus({preventScroll: true});
    };

    function sources() {
      const {sample: {image, width, height, bitDepth}, a, b} = state;
      return [image[a], image[b], width, height, bitDepth];
    }

    function sampleMaximum(wholeImageMaximum) {
      const {sample: current, a, b} = state;
      let maxima = sampleMaxima.get(current);
      if (!maxima) {
        maxima = new Map();
        sampleMaxima.set(current, maxima);
      }
      const pair = [a, b].sort().join("/");
      if (wholeImageMaximum !== undefined) maxima.set(pair, wholeImageMaximum);
      if (!maxima.has(pair)) maxima.set(pair, a === b ? 0 : math.maximumAbsoluteDifference(...sources(), current.peak));
      return maxima.get(pair);
    }

    function heatRange() {
      const {gain: fixedGain, sample: {peak}} = state;
      const maximum = sampleMaximum();
      return {
        automatic: fixedGain === null,
        zero: maximum === 0,
        limit: fixedGain === null ? maximum : peak / fixedGain,
        gain: fixedGain ?? (maximum === 0 ? 1 : peak / maximum)
      };
    }

    function setSample(index) {
      state.sample = entries[index];
      const channels = state.sample.channels;
      state.a = channels.includes("original") ? "original" : channels[0];
      state.b = channels.includes("candidate") && state.a !== "candidate" ? "candidate" : channels.find(key => key !== state.a);
      const options = channels.map(key => [key, labels.get(key)]);
      optionsFor(channelA.control, options, state.a);
      optionsFor(channelB.control, options, state.b);
      state.roi = null;
      state.hover = null;
      state.lockedPixel = null;
      state.roiMode = false;
      surfaces.clear();
      stopFlash();
      resetView("fit", true);
      updateMetrics();
    }

    function setChannel(side, value) {
      state[side] = value;
      surfaces.clear();
      updateMetrics();
      drawSoon();
    }

    function stopFlash() {
      clearInterval(blinkTimer);
      blinkTimer = null;
      state.blink = false;
    }

    function setMode(mode) {
      if (mode === state.mode) return;
      state.mode = mode;
      surfaces.delete("heat");
      stopFlash();
      if (state.fit) resetView("fit");
      drawSoon();
    }

    function resetView(mode, clearCursor = false) {
      const {width, height} = state.sample;
      state.fit = mode === "fit";
      state.zoom = state.fit ? fitZoom() : 1;
      state.cx = width / 2;
      state.cy = height / 2;
      if (clearCursor) {state.hover = null; state.lockedPixel = null;}
      drawSoon();
    }

    function boundsFor(px) {
      if (state.mode !== "pair") return {x: 0, width: viewWidth};
      const split = Math.floor(viewWidth / 2);
      return px < split ? {x: 0, width: split} : {x: split, width: viewWidth - split};
    }

    function fitZoom() {
      const {width, height} = state.sample;
      const pane = boundsFor(0);
      return Math.max(0.01, Math.min((pane.width - 18) / width, (viewHeight - 18) / height, 128));
    }

    function coordinates(px, py) {
      const pane = boundsFor(px);
      return {
        x: state.cx + (px - pane.x - pane.width / 2) / state.zoom,
        y: state.cy + (py - viewHeight / 2) / state.zoom
      };
    }

    function zoomAt(factor, px = boundsFor(0).width / 2, py = viewHeight / 2, previous = null) {
      const before = previous || coordinates(px, py);
      state.fit = false;
      state.zoom = clamp(state.zoom * factor, Math.min(0.05, fitZoom()), 128);
      const after = coordinates(px, py);
      state.cx += before.x - after.x;
      state.cy += before.y - after.y;
      updateHover(px, py);
      drawSoon();
    }

    function xy(event) {
      const rect = viewport.getBoundingClientRect();
      return {x: event.clientX - rect.left, y: event.clientY - rect.top};
    }

    function samplePoint(point, clip) {
      const {width, height} = state.sample;
      const x = Math.floor(point.x), y = Math.floor(point.y);
      if (clip) return {x: clamp(x, 0, width - 1), y: clamp(y, 0, height - 1)};
      return x >= 0 && x < width && y >= 0 && y < height ? {x, y} : null;
    }

    function updateHover(px, py) {
      state.hover = samplePoint(coordinates(px, py), false);
    }

    function dragPoint(point) {
      const initial = gesture.pane;
      return samplePoint({
        x: state.cx + (point.x - initial.x - initial.width / 2) / state.zoom,
        y: state.cy + (point.y - viewHeight / 2) / state.zoom
      }, true);
    }

    function roiBetween(start, end) {
      return {
        x: Math.min(start.x, end.x), y: Math.min(start.y, end.y),
        width: Math.abs(start.x - end.x) + 1, height: Math.abs(start.y - end.y) + 1
      };
    }

    function setRoi(roi) {
      state.roi = roi;
      state.roiMode = false;
      updateMetrics();
      drawSoon();
    }

    function pairGesture() {
      const [a, b] = [...pointers.values()];
      return {x: (a.x + b.x) / 2, y: (a.y + b.y) / 2, distance: Math.hypot(a.x - b.x, a.y - b.y)};
    }

    viewport.addEventListener("wheel", event => {
      event.preventDefault();
      const {x, y} = xy(event);
      const amount = event.deltaY * (event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? viewHeight : 1);
      zoomAt(Math.exp(clamp(-amount / 220, -0.65, 0.65)), x, y);
    }, {passive: false});

    viewport.onpointerdown = event => {
      if (event.button !== 0) return;
      const point = xy(event);
      pointers.set(event.pointerId, point);
      viewport.setPointerCapture(event.pointerId);
      viewport.focus({preventScroll: true});
      if (pointers.size === 2) {
        gesture = {kind: "pinch", ...pairGesture()};
        drawSoon();
        return;
      }
      if (pointers.size !== 1) return;
      const pick = samplePoint(coordinates(point.x, point.y), false);
      const pane = boundsFor(point.x);
      const splitPoint = pane.width * state.split;
      const kind = state.roiMode && pick ? "roi" : state.mode === "split" && !state.roiMode && Math.abs(point.x - splitPoint) <= 14 ? "divider" : "pan";
      gesture = {kind, point, start: pick, pane, id: event.pointerId, moved: false};
    };

    viewport.onpointermove = event => {
      const point = xy(event);
      if (pointers.has(event.pointerId)) pointers.set(event.pointerId, point);
      updateHover(point.x, point.y);
      if (gesture?.kind === "pinch" && pointers.size === 2) {
        const next = pairGesture();
        const factor = next.distance / Math.max(1, gesture.distance);
        zoomAt(factor, next.x, next.y, coordinates(gesture.x, gesture.y));
        Object.assign(gesture, next);
      } else if (gesture?.id === event.pointerId) {
        const dx = point.x - gesture.point.x, dy = point.y - gesture.point.y;
        gesture.moved ||= Math.hypot(dx, dy) > 3;
        if (gesture.kind === "pan" && gesture.moved) {
          state.fit = false;
          state.cx -= dx / state.zoom;
          state.cy -= dy / state.zoom;
          gesture.point = point;
          updateHover(point.x, point.y);
        } else if (gesture.kind === "divider") {
          state.split = clamp(point.x / viewWidth, 0, 1);
          splitRange.value = Math.round(state.split * 100);
        } else if (gesture.kind === "roi") {
          gesture.preview = roiBetween(gesture.start, dragPoint(point));
        }
      }
      drawSoon();
    };

    function finishPointer(event, commit) {
      pointers.delete(event.pointerId);
      if (gesture?.kind === "pinch" && pointers.size) return;
      if (commit && gesture?.id === event.pointerId) {
        const point = xy(event);
        if (gesture.kind === "roi") setRoi(roiBetween(gesture.start, dragPoint(point)));
        else if (gesture.kind === "pan" && !gesture.moved) {
          state.lockedPixel = samplePoint(coordinates(point.x, point.y), false);
        }
      }
      gesture = null;
      drawSoon();
    }

    viewport.onpointerup = event => finishPointer(event, true);
    viewport.onpointercancel = event => finishPointer(event, false);
    viewport.onpointerleave = () => {if (!gesture) {state.hover = null; drawSoon();}};
    viewport.onkeydown = event => {
      if (event.key === "+" || event.key === "=") zoomAt(1.25);
      else if (event.key === "-") zoomAt(1 / 1.25);
      else if (event.key === "0") resetView("fit");
      else if (event.key === "1") resetView("unit");
      else if (event.code === "Space" && state.mode === "blink") {keyboardHold = true; drawSoon();}
      else return;
      event.preventDefault();
    };
    viewport.onkeyup = event => {
      if (event.code === "Space" && keyboardHold) {keyboardHold = false; drawSoon();}
    };
    viewport.onblur = () => {keyboardHold = false; drawSoon();};
    hold.onpointerdown = event => {hold.setPointerCapture(event.pointerId); keyboardHold = true; drawSoon();};
    hold.onpointerup = hold.onpointercancel = hold.onlostpointercapture = hold.onblur = () => {keyboardHold = false; drawSoon();};
    hold.onkeydown = event => {
      if (event.code === "Space" || event.key === "Enter") {event.preventDefault(); keyboardHold = true; drawSoon();}
    };
    hold.onkeyup = event => {
      if (event.code === "Space" || event.key === "Enter") {event.preventDefault(); keyboardHold = false; drawSoon();}
    };

    function surface(kind, heatGain) {
      if (surfaces.has(kind)) return surfaces.get(kind);
      const [, , width, height] = sources();
      const raster = math.raster(...sources(), kind === "heat" ? state.mode : kind, heatGain, state.sample.peak);
      const image = el("canvas");
      image.width = width;
      image.height = height;
      image.getContext("2d").putImageData(new ImageData(raster, width, height), 0, 0);
      surfaces.set(kind, image);
      return image;
    }

    function imageRect(pane) {
      return {
        x: pane.x + pane.width / 2 - state.cx * state.zoom,
        y: viewHeight / 2 - state.cy * state.zoom,
        width: state.sample.width * state.zoom,
        height: state.sample.height * state.zoom
      };
    }

    function beginClip(x, y, width, height) {
      context.save();
      context.beginPath();
      context.rect(x, y, width, height);
      context.clip();
    }

    function drawPane(pane, kind, other = null, heatGain = 1) {
      const r = imageRect(pane), z = state.zoom;
      const drawImage = channel => context.drawImage(surface(channel, heatGain), r.x, r.y, r.width, r.height);
      beginClip(pane.x, 0, pane.width, viewHeight);
      drawImage(kind);
      if (other) {
        const divider = viewWidth * state.split;
        beginClip(divider, 0, viewWidth - divider, viewHeight);
        drawImage(other);
        context.restore();
      }

      if (state.grid && z >= 8) {
        context.beginPath();
        for (let x = Math.max(0, Math.ceil((pane.x - r.x) / z)); x <= Math.min(state.sample.width, (pane.x + pane.width - r.x) / z); x++) {
          context.moveTo(r.x + x * z, r.y);
          context.lineTo(r.x + x * z, r.y + r.height);
        }
        for (let y = Math.max(0, Math.ceil(-r.y / z)); y <= Math.min(state.sample.height, (viewHeight - r.y) / z); y++) {
          context.moveTo(r.x, r.y + y * z);
          context.lineTo(r.x + r.width, r.y + y * z);
        }
        context.strokeStyle = "#ebfbff65";
        context.lineWidth = 1;
        context.stroke();
      }

      const roi = gesture?.preview || state.roi;
      if (roi) {
        context.strokeStyle = "#ffc360";
        context.fillStyle = "#ffc36022";
        context.lineWidth = 2;
        context.strokeRect(r.x + roi.x * z, r.y + roi.y * z, roi.width * z, roi.height * z);
        context.fillRect(r.x + roi.x * z, r.y + roi.y * z, roi.width * z, roi.height * z);
      }
      const point = state.hover || state.lockedPixel;
      if (point) {
        const x = r.x + (point.x + 0.5) * z;
        const y = r.y + (point.y + 0.5) * z;
        context.beginPath();
        context.moveTo(r.x, y); context.lineTo(r.x + r.width, y);
        context.moveTo(x, r.y); context.lineTo(x, r.y + r.height);
        context.lineWidth = 2;
        context.strokeStyle = "#00272a";
        context.stroke();
        context.lineWidth = 1;
        context.strokeStyle = "#70ffc8";
        context.stroke();
        if (z >= 7) context.strokeRect(r.x + point.x * z, r.y + point.y * z, z, z);
      }
      context.restore();
    }

    function setCanvasSize() {
      const ratio = Math.min(2, window.devicePixelRatio || 1);
      const width = viewport.clientWidth, height = viewport.clientHeight;
      if (!width || !height) return false;
      if (width !== viewWidth || height !== viewHeight) {
        viewWidth = width;
        viewHeight = height;
        canvas.width = Math.round(width * ratio);
        canvas.height = Math.round(height * ratio);
        if (state.fit) state.zoom = fitZoom();
      }
      context.setTransform(ratio, 0, 0, ratio, 0, 0);
      context.imageSmoothingEnabled = false;
      context.clearRect(0, 0, width, height);
      return true;
    }

    function updateHeatLegend({automatic,zero,limit}, mode) {
      const key = [automatic,zero,limit,mode].join("/");
      if (legendKey === key) return;
      legendKey = key;
      const {peak,bitDepth} = state.sample;
      const signed = mode === "signed";
      const zeroOnly = automatic && zero;
      const values = signed ? [-peak,-peak / 2,0,peak / 2,peak] : [0,peak / 4,peak / 2,peak * 0.75,peak];
      const rgb = value => "rgb(" + math.color(value,bitDepth,mode,1,peak).join(",") + ")";
      scaleBar.style.background = zeroOnly ? rgb(0) : "linear-gradient(90deg," + values.map(rgb).join(",") + ")";
      const formatted = number(limit,7);
      scaleNumbers.textContent = zeroOnly ? "0" : signed ? "−" + formatted + "　　0　　+" + formatted : "0　　 " + formatted;
      const scope = zero ? "当前整张样本无差异" : automatic ? "当前整张样本" : "固定倍率 · 超限饱和";
      scaleText.textContent = (signed ? "B − A" : "|B − A|") + " · 码值 · " + scope;
    }

    function draw() {
      frame = null;
      if (!setCanvasSize()) return;
      const {sample: current, mode, a, b, zoom} = state;
      const diff = mode === "signed" || mode === "absolute";
      const range = diff ? heatRange() : null;
      const blinkB = state.blink || keyboardHold;
      canvas.dataset.zoom = String(zoom);
      canvas.dataset.cx = String(state.cx);
      canvas.dataset.cy = String(state.cy);
      viewport.dataset.tool = state.roiMode ? "roi" : "pan";
      modeButtons.forEach((control, key) => control.setAttribute("aria-pressed", key === mode));
      zoomText.textContent = number(zoom * 100, 1) + "%";
      pixelButton.setAttribute("aria-pressed", state.grid);
      roiButton.setAttribute("aria-pressed", state.roiMode);
      resetRoi.disabled = !state.roi;
      fitButton.setAttribute("aria-pressed", state.fit);
      unitButton.setAttribute("aria-pressed", !state.fit && zoom === 1);
      flash.setAttribute("aria-pressed", blinkTimer != null);
      splitField.hidden = mode !== "split";
      blinkTools.hidden = mode !== "blink";
      gain.field.hidden = !diff;
      scale.hidden = !diff;
      modeTools.hidden = mode === "pair";
      paneA.hidden = diff;
      paneB.hidden = mode !== "pair" && mode !== "split";
      paneA.textContent = mode === "blink" && blinkB ? "B · " + labels.get(b) : "A · " + labels.get(a);
      paneA.classList.toggle("b", mode === "blink" && blinkB);
      paneB.textContent = "B · " + labels.get(b);
      paneB.classList.toggle("split", mode === "split");

      if (mode === "pair") {
        const left = boundsFor(0);
        drawPane(left, "a");
        drawPane(boundsFor(viewWidth - 1), "b");
        context.fillStyle = "#4c617b";
        context.fillRect(left.width, 0, 1, viewHeight);
      } else {
        drawPane(boundsFor(0), diff ? "heat" : mode === "blink" && blinkB ? "b" : "a", mode === "split" ? "b" : null, range?.gain);
        if (mode === "split") {
          const at = viewWidth * state.split;
          context.fillStyle = "#effafd";
          context.fillRect(at - 1, 0, 2, viewHeight);
          context.beginPath();
          context.arc(at, viewHeight / 2, 9, 0, Math.PI * 2);
          context.fill();
        }
      }
      if (range) updateHeatLegend(range,mode);

      meta.textContent = [current.width + " × " + current.height + " px", current.bitDepth + " bit", "码值 0–" + current.peak].join(" · ");
      const {image, hasOrigin} = current;
      const cropped = image.crop === "center" || (hasOrigin && (image.fullWidth !== current.width || image.fullHeight !== current.height));
      const synthetic = image.source === "synthetic-holdout";
      const source = synthetic ? "MATF 独立留出合成样本" : settings.source || "像素来源未提供";
      subtitle.textContent = image.local ? "本地文件 A / B · 独立分析" : source;
      if (image.local) {
        note.textContent = "本地 A/B 文件 · 仅此浏览器 · 样本/ROI 统计独立于验收数据。";
      } else if (cropped) {
        const cropKind = synthetic ? "合成留出裁切" : "图像裁切";
        const position = hasOrigin ? "原图 " + image.fullWidth + " × " + image.fullHeight + " · 原图起点 (" + image.originX + ", " + image.originY + ")" : "当前坐标相对于裁切起点";
        note.textContent = cropKind + " · " + position + "。整集误差见上方验收表。";
      } else {
        const imageKind = synthetic && image.crop === "full" ? "合成留出整帧" : image.crop === "full" || hasOrigin ? "整张样本图" : "当前图像（原图范围未提供）";
        note.textContent = imageKind + " · 画布读数针对当前样本。整集误差见上方验收表。";
      }
      refreshPixel();
      renderProfile();
    }

    function drawSoon() {
      if (frame == null) frame = requestAnimationFrame(draw);
    }

    function refreshPixel() {
      const point = state.hover || state.lockedPixel;
      if (!point) {
        position.textContent = "移动指针或点触定位像素";
        pixelA.textContent = "A —";
        pixelB.textContent = "B —";
        delta.textContent = "B − A —";
        return;
      }
      const {hasOrigin, image} = state.sample;
      const p = math.pixel(...sources(), point.x, point.y, state.sample.peak);
      const coords = "(" + point.x + ", " + point.y + ")";
      position.textContent = hasOrigin && (image.originX || image.originY) ?
        "原图 (" + (point.x + image.originX) + ", " + (point.y + image.originY) + ") · 裁切 " + coords :
        (image.crop === "center" && !hasOrigin ? "裁切 " : "像素 ") + coords;
      pixelA.textContent = "A " + p.a;
      pixelB.textContent = "B " + p.b;
      delta.textContent = "B − A " + (p.diff > 0 ? "+" : "") + p.diff;
    }

    function updateMetrics() {
      metrics = math.analyze(...sources(), {roi: state.roi ?? undefined, maxValue: state.sample.peak});
      profileKey = null;
      sameSource.hidden = state.a !== state.b;
      const {roi, count, a, b, diff} = metrics;
      if (!state.roi) sampleMaximum(diff.maxAbs);
      const ox = state.sample.hasOrigin ? state.sample.image.originX : 0;
      const oy = state.sample.hasOrigin ? state.sample.image.originY : 0;
      statsScope.textContent = (state.roi ? "ROI (" + (roi.x + ox) + ", " + (roi.y + oy) + ") · " + roi.width + " × " + roi.height : "整张样本") + " · " + number(count, 0) + " 像素";
      statsTable.body.replaceChildren();
      for (const [title, values, kind] of [["A", a, "a"], ["B", b, "b"]]) {
        const row = el("tr");
        const label = el("th", title, "qv-pixel-" + kind);
        label.scope = "row";
        row.append(label);
        for (const x of [values.mean, values.stdDev, values.min, values.max]) row.append(el("td", number(x)));
        statsTable.body.append(row);
      }
      statsTable.errors.replaceChildren();
      const measurements = [
        ["MAE", number(diff.mae, 3)], ["RMSE", number(diff.rmse, 3)],
        ["最大绝对误差", number(diff.maxAbs, 0)], ["PSNR", diff.psnr === Infinity ? "∞ dB" : number(diff.psnr, 2) + " dB"],
        ["差异像素", number(diff.nonzeroCount, 0) + " / " + number(count, 0)]
      ];
      for (const [label, value] of measurements) {
        const term = el("div");
        term.append(el("dt", label), el("dd", value));
        statsTable.errors.append(term);
      }
      renderHistogram();
      renderProfile();
    }

    function renderHistogram() {
      if (!metrics) return;
      const h = metrics.histogram;
      const diff = state.histogram === "diff";
      const range = diff ? h.diff : h.a;
      const series = diff ? [[h.diff.counts, "diff"]] : [[h.a.counts, "a"], [h.b.counts, "b"]];
      const high = Math.max(1, ...series.flatMap(([values]) => values));
      plot(histogram.svg, series, {low: 0, high, xFirst: range.min, xLast: range.max, bars: true});
    }

    function renderProfile() {
      if (!metrics) return;
      const {roi} = metrics;
      const point = state.hover || state.lockedPixel || {x: roi.x + Math.floor(roi.width / 2), y: roi.y + Math.floor(roi.height / 2)};
      const horizontal = state.profileAxis === "horizontal";
      const index = horizontal ? clamp(point.y, roi.y, roi.y + roi.height - 1) : clamp(point.x, roi.x, roi.x + roi.width - 1);
      const key = [state.profileAxis, state.profileMode, index].join("/");
      if (profileKey === key) return;
      profileKey = key;
      const p = math.profile(...sources(), state.profileAxis, index, {roi, maxValue: state.sample.peak});
      const isDiff = state.profileMode === "diff";
      const series = isDiff ? [[p.diff, "diff"]] : [[p.a, "a"], [p.b, "b"]];
      let peak = state.sample.peak;
      if (isDiff) {
        peak = 1;
        for (const value of p.diff) peak = Math.max(peak, Math.abs(value));
      }
      const shiftX = state.sample.hasOrigin ? state.sample.image.originX : 0;
      const shiftY = state.sample.hasOrigin ? state.sample.image.originY : 0;
      const positionShift = horizontal ? shiftX : shiftY;
      const indexShift = horizontal ? shiftY : shiftX;
      plot(profile.svg, series, {low: isDiff ? -peak : 0, high: peak,
        xFirst: p.start + positionShift, xLast: p.start + positionShift + p.a.length - 1, baseline: isDiff ? 0 : null});
      const space = state.sample.image.crop === "center" && !state.sample.hasOrigin ? "裁切坐标" : "图像坐标";
      profileIndex.textContent = (horizontal ? "行 y = " : "列 x = ") + (index + indexShift) + " · " + space + " · " + (isDiff ? "有符号码值" : "码值");
    }

    const observer = new ResizeObserver(drawSoon);
    observer.observe(viewport);
    setSample(0);
    return () => {
      observer.disconnect();
      stopFlash();
      if (frame != null) cancelAnimationFrame(frame);
      dialog.onclose = null;
      if (dialog.open) dialog.close();
    };
  }

  return {mount};
})();
