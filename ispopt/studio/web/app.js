"use strict";

const byId = id => document.getElementById(id);
const iconPaths = {
  network: [["path", {d:"M7 6h5m1 1-3 5m-2 2H5m5 0h6m-3-7 4 5"}],["circle",{cx:5,cy:6,r:2}],["circle",{cx:14,cy:6,r:2}],["circle",{cx:3,cy:14,r:2}],["circle",{cx:9,cy:14,r:2}],["circle",{cx:18,cy:14,r:2}]],
  upload: [["path",{d:"M4 12v5h12v-5M10 3v10M6.5 6.5 10 3l3.5 3.5"}]],
  fit: [["path",{d:"M3 7V3h4m6 0h4v4m0 6v4h-4m-6 0H3v-4"}]],
  source: [["path",{d:"M5 3h7l3 3v11H5zM8 9h4M8 12h4"}]],
  branch: [["path",{d:"M6 6v8m0-4c0 3 8 1 8 4"}],["circle",{cx:6,cy:4,r:2}],["circle",{cx:6,cy:16,r:2}],["circle",{cx:14,cy:16,r:2}]],
  run: [["path",{d:"m7 4 9 6-9 6z"}]],
  feedback: [["path",{d:"M15 8a6 6 0 1 0 0 5m0-9v4h-4"}]],
  lock: [["rect",{x:5,y:8,width:10,height:9,rx:2}],["path",{d:"M7 8V6a3 3 0 0 1 6 0v2m-3 4v2"}]],
  target: [["circle",{cx:10,cy:10,r:7}],["circle",{cx:10,cy:10,r:3}]]
};
const outcomes = {
  exact:["逐位一致","good"], bounded:["有界近似","info"], quality_failed:["画质未达标","warn"],
  invalid:["无效","warn"], duplicate:["重复","warn"], compile_failed:["编译失败","warn"],
  evaluation_failed:["评估失败","warn"], error:["评估异常","warn"], reserved:["已预留","info"], no_improvement:["未改善","warn"], pending:["待评估","info"],
  accepted:["验收门槛通过","good"], rejected:["验收门槛未通过","warn"], baseline:["基准","info"],
  retained:["实验保留","good"], fallback:["回退原版","warn"], unknown:["未提供",""],
  通过:["独立留出通过","good"], 回退:["回退原版","warn"], 未通过:["独立留出未通过","warn"]
};
const fieldLabels = {
  bits:"位宽", signed:"符号", storage:"存储", level:"尺度层级", kind:"算子类型",
  inputs:"输入端口", t:"核参数 t", body:"计算表达式", output:"输出", arithmetic:"表达式中的运算类别"
};
const resourceLabels = {
  logic:"逻辑", memory:"存储", routing:"布线", traffic:"读写流量", lanes:"并行通道",
  cycles_per_frame_proxy:"每帧周期代理", peak_replicated_cache_bits:"复制缓存峰值（bit）",
  registers:"寄存器", cache_bits:"缓存（bit）", line_bits:"行缓存（bit）", frame_bits:"帧缓存（bit）"
};
const sceneLabels = {
  read_noise:"读出噪声", motion_high:"高运动", flat_same:"静态平场", border_and_impulse:"边缘与脉冲",
  border:"边界", local_motion:"局部运动", reveal:"遮挡揭示", static_texture:"静态纹理", translation:"平移",
  static:"静态", moving:"运动", scene_cut:"切场", flash:"闪光", edge:"边缘", fine_texture:"细纹理",
  exposure_change:"曝光变化", motion_edge:"运动边缘", motion:"运动", texture:"纹理"
};
const imageModes = [["original","原版输出"],["candidate","候选输出"],["current","当前帧"],["reference","参考帧"],["difference","绝对差异"]];
const state = {project:null, group:null, attempt:null, mode:"compare", nodeView:"candidate", split:"development", node:null, evolutionNode:null, feedback:false, stage:null, filter:"all"};
let dataset;
const graphViews = [
  {name:"original",svgId:"graph",canvasId:"graph-canvas"},
  {name:"candidate",svgId:"graph-candidate",canvasId:"graph-candidate-canvas"}
].map(view => ({...view, layout:null, camera:{scale:1,fit:1,x:0,y:0,pointer:null}}));
const visibleGraphViews = () => graphViews.filter(view => !byId("graph-" + view.name + "-pane").hidden);

function element(tag, value, className) {
  const item = document.createElement(tag);
  if (className) item.className = className;
  if (value !== undefined && value !== null) item.textContent = String(value);
  return item;
}

function graphic(tag, attributes = {}, value) {
  const item = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [name, attribute] of Object.entries(attributes)) item.setAttribute(name, attribute);
  if (value !== undefined) item.textContent = String(value);
  return item;
}

function icon(name) {
  const item = graphic("svg", {viewBox:"0 0 20 20",class:"icon","aria-hidden":"true"});
  item.append(...(iconPaths[name] || iconPaths.network).map(([tag, attrs]) => graphic(tag, attrs)));
  return item;
}

function put(id, ...nodes) { byId(id).replaceChildren(...nodes); }
function write(id, text) { byId(id).textContent = text; }
function array(value) { return Array.isArray(value) ? value : []; }
function record(value) { return value && typeof value === "object" && !Array.isArray(value) ? value : {}; }
function finite(value) { return Number.isFinite(value); }
function fmt(value, maximumFractionDigits = 2) {
  return finite(value) ? value.toLocaleString("zh-CN", {maximumFractionDigits}) : "未提供";
}
function size(raw) { return finite(raw) ? raw : 0; }
function outcome(value) { return Object.hasOwn(outcomes,value) ? outcomes[value] : [value || "暂无记录", ""]; }
function stageName(value) {
  return ({search:"搜索中",development:"开发评估",locking:"锁定中",locked:"已锁定",auditing:"留出验收中",audited:"已完成盲验",audit:"已完成盲验"})[value] || value || "实验记录";
}
function armName(arm) { return ({direct:"直接",system:"系统",single:"单组"})[arm] || arm || "策略"; }
function sceneName(id) { return Object.hasOwn(sceneLabels,id) ? sceneLabels[id] + " · " + id : id; }
function pill(label, tone) { return element("span", label, "pill" + (tone ? " " + tone : "")); }
function note(message) { return element("p", message, "note"); }
function armLabel(group) { return armName(group.arm) + (group.repeat ? " " + group.repeat : "") + " · " + group.id; }
function locked() { return (state.attempt?.id ?? "original") === state.group?.locked; }

function selectOptions(id, choices, selected) {
  const input = byId(id);
  input.replaceChildren(...choices.map(([value, label]) => {
    const option = element("option", label);
    option.value = value;
    return option;
  }));
  input.value = selected ?? "";
  input.disabled = !choices.length;
}

function validate(payload) {
  if (payload?.version !== 1 || !Array.isArray(payload.cases) || !payload.cases.length || payload.cases.length > 100) {
    throw new Error("需要工作台导出的 version 1 实验 JSON。");
  }
  for (const project of payload.cases) {
    if (typeof project?.id !== "string" || !Array.isArray(project.groups) || !project.groups.length || project.groups.length > 40) {
      throw new Error("实验需要有效 ID 和至少一个策略组。");
    }
    const hasExecutionEvidence = StudioRunEvidence.validate(project);
    for (const group of project.groups) {
      if (typeof group?.id !== "string" || !Array.isArray(group.attempts) || group.attempts.length > 2000 ||
        group.attempts.some(attempt => typeof attempt?.id !== "string")) {
        throw new Error("策略组需要有效 ID 和候选记录。");
      }
      if (group.evolution != null || hasExecutionEvidence) validateEvolution(group.evolution, group, hasExecutionEvidence);
    }
  }
  return payload;
}

function useDataset(payload, initialCase, initialGroup) {
  dataset = validate(payload);
  state.feedback = false;
  qualityKey = null;
  const requested = dataset.cases.find(project => project.id === initialCase);
  const caseId = requested?.id || dataset.defaultCase || dataset.cases[0].id;
  const groupId = requested ? initialGroup || (caseId === dataset.defaultCase ? dataset.defaultGroup : null) : dataset.defaultGroup;
  setCaseOptions(caseId);
  useCase(caseId,groupId);
}

function setCaseOptions(selected) {
  selectOptions("case-select", dataset.cases.map(project => {
    const title = project.title || project.id;
    const [,stage] = title.split(" · ");
    return [project.id, stage && project.stage === project.id ? project.id + " · " + stage : title];
  }), selected);
}

function setGroupOptions(selected) {
  selectOptions("group-select", state.project.groups.map(group => [group.id, group.arm && group.repeat ? armName(group.arm) + " " + group.repeat : armLabel(group)]), selected);
}

function useCase(id, groupId) {
  state.project = dataset.cases.find(project => project.id === id) || dataset.cases[0];
  byId("case-select").value = state.project.id;
  setGroupOptions(groupId || state.project.groups[0].id);
  useGroup(groupId);
}

function useGroup(id) {
  state.group = state.project.groups.find(group => group.id === id) || state.project.groups[0];
  byId("group-select").value = state.group.id;
  const preferred = preferredAttempt(state.group);
  setAttemptOptions(preferred?.id, "all");
  state.filter = "all";
  state.stage = null;
  byId("evolution-canvas").scrollLeft = 0;
  byId("evolution-canvas").scrollTop = 0;
  useAttempt(preferred?.id);
}

function preferredAttempt(group) {
  return group.locked === "original" ? null : group.attempts.find(attempt => attempt.id === group.locked) || group.attempts.at(-1);
}

function setAttemptOptions(selected, round) {
  const {attempts, locked: lockedId} = state.group;
  selectOptions("attempt-select", [["", lockedId === "original" ? "原版 · 已锁定" : "原版"], ...attempts.map(attempt => [attempt.id, attempt.id + (attempt.id === lockedId ? " · 锁定" : "")])], selected);
  const rounds = [...new Set(attempts.map(attempt => attempt.round).filter(finite))].sort((a,b) => a - b);
  state.filter = round !== "all" && rounds.some(value => String(value) === round) ? round : "all";
  selectOptions("round-filter", [["all", "全部轮次"], ...rounds.map(value => [String(value), "第 " + value + " 轮"])], state.filter);
}

function useAttempt(id, evolutionNode = null, evidenceSplit = null) {
  if (!evolutionNode) state.stage = null;
  state.attempt = state.group.attempts.find(attempt => attempt.id === id) || null;
  byId("attempt-select").value = state.attempt?.id ?? "";
  state.node = null;
  state.evolutionNode = evolutionNode;
  state.split = evidenceSplit ?? (locked() && state.group.audit ? "audit" : "development");
  state.mode = state.attempt ? "compare" : "original";
  state.nodeView = state.attempt?.graph ? "candidate" : "original";
  render();
}

function openCandidateReview(id) {
  useAttempt(id);
  const title = byId("review-title");
  title.tabIndex = -1;
  title.focus({preventScroll:true});
  byId("candidate-review").scrollIntoView({block:"start"});
}

function render() {
  const {project,group} = state;
  const module = project.review?.module;
  write("case-title", typeof module === "string" ? module + " · 算法结构评审" : project.title || project.id);
  write("case-stage", stageName(project.phase || project.stage));
  write("case-source", project.source || "实验来源未提供");
  const tool = project.review?.tool;
  const toolVersion = tool?.name || "评估器未提供";
  const budget = project.budget;
  const slots = finite(budget?.rounds) && finite(budget?.batch) ? fmt(budget.rounds,0) + " 轮 × " + fmt(budget.batch,0) + " 槽" : null;
  write("case-description", [armLabel(group), slots, toolVersion].filter(Boolean).join("  /  "));
  write("footer-source", [project.id, project.source, "Studio JSON v" + dataset.version].filter(Boolean).join(" · "));
  write("search-summary", armLabel(group) + " · " + group.attempts.length + " 个候选");
  renderAutonomy();
  const prestudies = record(project.autonomy?.prestudy);
  const investigations = record(project.autonomy?.investigation);
  const leadResearch = record(project.autonomy?.leadResearch);
  const runContext = {project,group,attempt:state.attempt,onGroup:useGroup,onCandidate:openCandidateReview};
  StudioResearch.render({
    group, attempt: state.attempt, onCandidate: openCandidateReview, quality: project.quality,
    prestudy: Object.hasOwn(prestudies,group.id) ? prestudies[group.id] : null,
    investigation: Object.hasOwn(investigations,group.id) ? investigations[group.id] : null,
    leadResearch: Object.hasOwn(leadResearch,group.id) ? leadResearch[group.id] : null,
    leadRunRecords: StudioRunEvidence.leadRecords(project,group),
    onRunRecord: id => StudioRunEvidence.openNode(runContext,id),
    engineeringParent: candidate => {
      const id = actualParent(candidate,group);
      const parent = id === "original" ? project.baseline : group.attempts.find(item => item.id === id);
      return {id,cost:parent?.cost};
    },
  });
  StudioRunEvidence.render(runContext);
  renderReview();
  renderEvolution();
  renderGraph();
  renderResources();
  renderRoundRecord();
  renderAttempts();
  renderQuality();
}

const unknown = "未提供";
const storageNames = {line:"行缓存",frame:"帧缓存",inline:"内联",scalar:"标量"};
const metricNames = {
  logic:"逻辑代理", memory:"存储代理", routing:"布线代理", traffic:"访存代理",
  lanes:"并行通道", cycles_per_frame_proxy:"每帧周期代理", cycle_budget:"每帧周期预算",
  peak_replicated_cache_bits:"复制缓存峰值代理", peak_logical_cache_bits:"峰值逻辑缓存",
  read_bits_per_frame_proxy:"每帧读取量代理", write_bits_per_frame_proxy:"每帧写入量代理",
  registers:"寄存器", cache_bits:"缓存", line_bits:"行缓存", frame_bits:"帧缓存"
};
const byteMetrics = new Set(["peak_replicated_cache_bits","peak_logical_cache_bits","read_bits_per_frame_proxy","write_bits_per_frame_proxy","cache_bits","line_bits","frame_bits"]);
const errors = [["mae","平均绝对误差"],["p99","99 分位绝对误差"],["max","最大绝对误差"]];

function scopeValue(scope) {
  if (typeof scope === "string") return scope;
  return scope?.label || scope?.description || scope?.source || null;
}

function known(value) {
  return value == null || value === "" ? unknown : String(value);
}

function metricNumber(key, value, abbreviated = false) {
  if (!finite(value)) return unknown;
  return (abbreviated ? compact(value) : fmt(value, 0)) + (byteMetrics.has(key) ? " bit" : "");
}

function percent(before,after) {
  return finite(before) && before !== 0 && finite(after) ? (after-before) * 100 / before : null;
}

function sign(value,precision = 2) {
  if (!finite(value)) return unknown;
  return (value > 0 ? "+" : value < 0 ? "−" : "") + fmt(Math.abs(value),precision);
}

function measurementText(error) {
  return errors.map(([key]) => fmt(error?.[key], 4)).join(" / ");
}

function versionLabel(id) {
  return id === "original" ? "原版" : known(id);
}

function actualParent(attempt,group) {
  const review = attempt?.review?.version === 1 ? attempt.review : {};
  const recorded = Object.hasOwn(review,"parentId") ? review.parentId : attempt?.parent;
  if (!recorded || attempt?.usableParent === false) return null;
  if (recorded === "original") return recorded;
  const prior = group.attempts.find(item => item.id === recorded);
  return prior && finite(prior.round) && finite(attempt.round) && prior.round < attempt.round ? prior.id : null;
}

function reviewSelection() {
  const {project,group,attempt} = state;
  const base = project.baseline;
  const id = attempt?.id ?? "original";
  const review = attempt?.review?.version === 1 ? attempt.review : {};
  const parentId = actualParent(attempt,group);
  const parent = parentId === "original" ? base : group.attempts.find(item => item.id === parentId);
  const selected = attempt ?? base;
  const processNode = array(group.evolution?.nodes).find(node => node.kind === "attempt" && (node.attemptId ?? node.id) === attempt?.id);
  const holdout = locked() ? group.audit : null;
  return {project,group,attempt,base,id,parentId,parent,selected,processNode,holdout,review};
}

function developmentStatus(subject, original = false) {
  if (!subject) return "开发评测未提供";
  if (subject.category === "no_improvement") return "代理成本未降低";
  if (subject.passes === true && subject.exact === true) return original ? "开发基准 · 自比较" : "开发样本逐位一致";
  if (subject.passes === true) return "开发画质门槛通过";
  if (subject.category && !["bounded","exact"].includes(subject.category)) return outcome(subject.category)[0];
  if (subject.passes === false) return "开发画质门槛未通过";
  return "开发结果未提供";
}

function auditOutcome(audit) {
  if (!audit) return null;
  if (audit.outcome) return audit.outcome;
  if (audit.status === "回退") return audit.passes == null ? "execution_error" : "failed";
  if (audit.status === "未通过" || audit.passes === false) return "failed";
  if (audit.status === "通过" || audit.passes === true) return "passed";
  return "unverified";
}

function auditFallback(audit,group) {
  if (!audit) return false;
  if (typeof audit.fallback === "boolean") return audit.fallback;
  return audit.status === "回退" && group.locked !== "original" && group.retained === "original";
}

function holdoutStatus({group,holdout,id}) {
  if (!group.locked) return "尚未锁定验收项";
  if (id !== group.locked) return "本项未参加留出";
  if (!holdout) return "独立留出未执行";
  const status = auditOutcome(holdout);
  if (auditFallback(holdout,group)) return status === "execution_error" ? "验收执行失败 · 回退原版" : "留出后回退至原版";
  if (status === "failed") return "独立留出未通过";
  if (status === "execution_error") return "独立留出执行失败";
  if (status === "skipped") return "原版锁定 · 未执行留出";
  if (status === "passed") return holdout.exact === true ? "留出样本逐位一致" : "独立留出门槛通过";
  return "独立留出结果未提供";
}

function decisionStatus(selection) {
  const {group,holdout,id,attempt} = selection;
  const status = auditOutcome(holdout);
  if (auditFallback(holdout,group)) return ["已回退至原版", holdoutStatus(selection), "warn"];
  if (!attempt && group.retained === "original" && group.locked !== "original" && auditFallback(group.audit,group)) {
    return ["回退保留原版", "锁定版本 " + versionLabel(group.locked) + " 在验收后回退", "warn"];
  }
  if (status === "failed" || status === "execution_error") return [holdoutStatus(selection), holdout?.reason || "查看留出门槛与失败证据", "warn"];
  if (group.retained === id && ["passed","skipped"].includes(status)) return [id === "original" ? "实验保留原版" : "实验保留候选", "实际面积未评估", "good"];
  if (group.locked === id) return [id === "original" ? "已锁定原版" : "已锁定待验收", "实际面积未评估", "info"];
  if (attempt?.passes === true && attempt.category !== "no_improvement") return ["仅有开发集证据", "此候选未锁定", "info"];
  if (!attempt) return ["原版基线", "作为开发集和留出比较基准", "info"];
  return [developmentStatus(attempt), "查看候选诊断", "warn"];
}

function pairText(count, unit) {
  if (!finite(count)) return "样本数未提供";
  return fmt(count,0) + (unit ? " " + unit : "（单位未提供）");
}

function factSheet(rows) {
  const list = element("dl",null,"review-facts");
  for (const [label,value] of rows) {
    const row = element("div");
    row.append(element("dt",label));
    const result = element("dd");
    result.append(value instanceof Node ? value : document.createTextNode(known(value)));
    row.append(result);
    list.append(row);
  }
  return list;
}

function disclosure(label,...content) {
  const details = element("details",null,"review-disclosure");
  details.append(element("summary",label),...content);
  return details;
}

function stageTag(value,tone) {
  const status = element("span",value,"stage-tag");
  if (tone) status.dataset.tone = tone;
  return status;
}

function reviewMetric(label, value, detail, href, tone = "", split = null) {
  const item = element("a",null,"review-metric");
  item.href = href;
  if (tone) item.dataset.tone = tone;
  if (split) item.onclick = () => { state.split = split; renderQuality(); };
  item.append(element("span",label),element("strong",value),element("small",detail));
  return item;
}

function renderReview() {
  const selection = reviewSelection();
  const {project,group,attempt,id,parentId,processNode,holdout,selected,base,review} = selection;
  const title = attempt ? candidateTitle(processNode,attempt) : "原版算法基线";
  write("review-candidate", attempt ? [id,finite(attempt.round) ? "第 " + attempt.round + " 轮" : null, "父版本 " + versionLabel(parentId)].filter(Boolean).join(" · ") : "原版 · 本组比较基准");
  write("review-title", title);
  write("review-summary", attempt ? reviewSubtitle(selection) : "");
  const [decision,detail,tone] = decisionStatus(selection);
  byId("review-decision").dataset.tone = tone;
  write("review-readiness",decision);
  write("review-readiness-detail",detail);

  const cacheKey = "peak_replicated_cache_bits";
  const before = base?.resources?.[cacheKey];
  const after = selected?.resources?.[cacheKey];
  const relative = attempt ? percent(before,after) : null;
  const mbit = value => finite(value) ? fmt(value/1e6,2) + " Mbit" : unknown;
  const cacheText = relative == null ? mbit(after) : sign(relative) + "%";
  const cacheDetail = (attempt ? mbit(before) + " → " + mbit(after) : "原版 " + mbit(after)) + " · 含读口副本";
  const scoreDelta = attempt ? percent(base?.cost,selected?.cost) : null;
  const scoreDetail = attempt ? fmt(base?.cost,0) + " → " + fmt(selected?.cost,0) + " · 相对原版" : "原版 · 评分";
  const scoreText = scoreDelta == null ? fmt(selected?.cost,0) : sign(scoreDelta) + "%";
  const developmentSamples = project.quality?.developmentPairs;
  const holdoutSamples = holdout ? holdout.pairs : null;
  put("metrics",
    reviewMetric("综合资源代理", scoreText, scoreDetail, "#resources", scoreDelta < 0 ? "good" : scoreDelta > 0 ? "warn" : ""),
    reviewMetric("复制缓存峰值代理", cacheText, cacheDetail, "#resources", relative < 0 ? "good" : relative > 0 ? "warn" : ""),
    reviewMetric("开发集", developmentStatus(selected,!attempt), pairText(developmentSamples,project.quality?.sampleUnit) + (Object.values(record(selected?.error)).some(finite) ? " · MAE / P99 / 最大 " + measurementText(selected.error) : ""), "#quality","","development"),
    reviewMetric("独立留出", holdoutStatus(selection), holdout ? pairText(holdoutSamples,holdout.sampleUnit || project.quality?.sampleUnit) + (Object.values(record(holdout.error)).some(finite) ? " · MAE / P99 / 最大 " + measurementText(holdout.error) : "") : group.locked ? "锁定版本 " + versionLabel(group.locked) : "没有锁定记录", "#quality","","audit"));
  renderBaseline(selection);
  renderCandidateEvidence(selection);
  renderEngineeringConclusion(selection);
}

function reviewSubtitle(selection) {
  const {attempt,processNode} = selection;
  if (!attempt) return "";
  if (attempt.reason && !attempt.passes) return attempt.reason;
  const {parent} = reviewDiffs(selection);
  const width = array(parent?.modified).flatMap(node => array(node?.fields).filter(field => field?.field === "bits" && finite(field.before) && finite(field.after))
    .map(field => node.node + " " + field.before + " → " + field.after + " bit"));
  if (width.length) return "位宽 · " + width.slice(0,2).join(" · ");
  return selection.parentId && processNode?.shortQualifier && !/节点位宽/.test(processNode.shortQualifier) ? processNode.shortQualifier : "";
}

function baselinePorts(graph) {
  const nodes = array(graph?.nodes);
  const internals = new Set(nodes.map(node => node.id));
  const inputs = [...new Set(nodes.flatMap(sources).filter(id => !internals.has(id)))];
  const output = nodes.find(node => node.id === graph?.output);
  return {inputs:inputs.map(id => ({id})),outputs:graph?.output ? [{id:graph.output,bitDepth:output?.bits}] : []};
}

function portList(ports) {
  if (!ports.length) return unknown;
  return ports.filter(Boolean).map(port => typeof port === "string" ? port : [port.description || port.label || port.id, finite(port.bitDepth) ? fmt(port.bitDepth,0) + " bit" : null].filter(Boolean).join(" · ")).filter(Boolean).join(" / ") || unknown;
}

function renderBaseline({base,project}) {
  const review = project.review?.version === 1 ? project.review : {};
  const graph = base?.graph;
  const ports = baselinePorts(graph);
  const nodes = array(graph?.nodes);
  const levels = [...new Set(nodes.map(node => node.level).filter(finite))].sort((a,b) => a-b);
  const profile = record(review.scope?.hardware);
  const hotspots = array(review.hotspots);
  const hotspot = hotspots[0];
  const graphHotspot = nodes.filter(node => finite(node.resources?.replicated_bits)).sort((a,b) => b.resources.replicated_bits - a.resources.replicated_bits)[0];
  const hotspotMetrics = record(hotspot?.metrics);
  const peak = hotspotMetrics.replicated_bits ?? hotspot?.replicatedBits ?? graphHotspot?.resources.replicated_bits;
  const hotspotName = typeof hotspot?.node === "string" ? hotspot.node : hotspot?.node?.id ?? graphHotspot?.id;
  const topology = nodes.length ? fmt(nodes.length,0) + " 个算子" + (levels.length ? " · " + levels.map(level => "L" + level).join(" / ") : "") : null;
  const immediate = nodes.find(node => node.id === graph?.output);
  const outputPath = immediate ? [...sources(immediate),immediate.id].join(" → ") : null;
  const facts = [
    ["输入", portList(array(review.inputs).length ? review.inputs : ports.inputs)],
    ["输出", portList(array(review.outputs).length ? review.outputs : ports.outputs)],
    ["数据路径", array(review.dataflow).map(item => item?.title).filter(Boolean).join(" → ") || outputPath],
    ["结构", topology],
    ["缓存热点", hotspotName ? hotspotName + (finite(peak) ? " · " + fmt(peak/1e6,2) + " Mbit（含读口副本）" : "") : null]
  ];
  const extra = [];
  for (const [label,items] of [["路径记录",review.dataflow],["规格不变量",review.invariants]]) {
    if (!array(items).length) continue;
    const parts = items.filter(Boolean).map(item => [item.title || item.label, [item.description,item.source].filter(Boolean).join(" · ") || null]);
    extra.push(disclosure(label,factSheet(parts)));
  }
  if (finite(profile.modeledWidth) && finite(profile.modeledHeight)) facts.push(["资源估算规格", fmt(profile.modeledWidth,0) + " × " + fmt(profile.modeledHeight,0)]);
  const source = element("p", "来源 · " + (graph ? "原版图与节点资源记录" : "项目规格与基线评测记录"), "review-provenance");
  put("baseline-facts",factSheet(facts), ...extra, source);
}

function descriptorId(node) {
  return typeof node === "string" ? node : node?.id || node?.node;
}

function listIds(items) {
  return array(items).map(descriptorId).filter(Boolean);
}

function diffCounts(diff) {
  if (!diff) return unknown;
  return [["+","added"],["~","modified"],["−","removed"]].map(([prefix,key]) => Array.isArray(diff[key]) ? prefix + fmt(diff[key].length,0) : unknown).join(" / ");
}

function oldDiff(changes) {
  if (!changes) return null;
  return {...changes,modified:array(changes.modified).map(node => ({node,fields:array(changes.modifiedFields?.[node]).map(field => ({field}))}))};
}

function displayStructureDiff(diff) {
  if (!diff) return note("结构差异未提供。");
  const add = Array.isArray(diff.added) ? listIds(diff.added).join("、") || "无新增" : null;
  const remove = Array.isArray(diff.removed) ? listIds(diff.removed).join("、") || "无移除" : null;
  const modified = array(diff.modified);
  const changedOutput = diff.output ? known(diff.output.before) + " → " + known(diff.output.after) : diff.outputChanged === false || Object.hasOwn(diff,"output") ? "输出节点不变" : null;
  const path = array(diff.affectedOutputPath).map(descriptorId).filter(Boolean).join(" → ");
  const facts = factSheet([
    ["新增",add],["修改",modified.map(item => descriptorId(item)).filter(Boolean).join("、") || (Array.isArray(diff.modified) ? "无修改" : null)],
    ["移除",remove],["输出",changedOutput],["涉及输出链",path || null]
  ]);
  if (!modified.length) return facts;
  const rows = table(["节点", "属性", "变更前", "变更后"]);
  for (const item of modified) {
    for (const field of array(item?.fields)) {
      addRow(rows.body,[[descriptorId(item),"code-cell"],[fieldLabels[field.field] || field.field],[displayDiff(field.before)],[displayDiff(field.after)]]);
    }
  }
  const block = element("div");
  block.append(facts);
  if (rows.body.children.length) block.append(rows.wrap);
  return block;
}

function conciseNames(values, max = 3) {
  const names = listIds(values);
  if (!Array.isArray(values)) return null;
  return names.slice(0,max).join("、") + (names.length > max ? " 等 " + names.length + " 项" : "") || "无";
}

function reviewDiffs({review,attempt,parentId}) {
  const original = review.structure?.original ?? oldDiff(attempt?.changes);
  const parent = parentId ? review.structure?.parent ?? oldDiff(attempt?.parentChanges) ?? (parentId === "original" ? original : null) : null;
  return {original,parent};
}

function renderCandidateEvidence(selection) {
  const {attempt,parentId,processNode,review} = selection;
  if (!attempt) return put("evidence-cards",note("当前为原版。选择候选即可审阅其真实父版本与结构差异。"));
  const {parent,original} = reviewDiffs(selection);
  const diffs = [["新增",conciseNames(parent?.added)],["修改",conciseNames(parent?.modified)],["移除",conciseNames(parent?.removed)]];
  const actual = factSheet([["比较基准",parentId ? versionLabel(parentId) + "（父版本）" : attempt.parent ? "无有效父引用" : unknown],...diffs]);
  const hypothesis = scopeValue(review.purpose) || attempt.proposalEvidence?.intent || (attempt.proposalEvidence?.hypothesisRecorded ? "已记录，原文留在本机" : null);
  const deltas = selection.parent ? ["logic","memory","write_bits_per_frame_proxy"].map(key => {
    const before = selection.parent.resources?.[key];
    const after = attempt.resources?.[key];
    if (!finite(before) || !finite(after)) return null;
    return [key,after-before];
  }).filter(Boolean) : [];
  const comparison = element("span",null,"review-inline-deltas");
  for (const [key,value] of deltas) {
    comparison.append(element("span",metricNames[key] + " " + sign(value,0) + (byteMetrics.has(key) ? " bit" : ""),value < 0 ? "delta-down" : value > 0 ? "delta-up" : ""));
  }
  const hypothesisRow = factSheet([["设计假设",hypothesis],["资源代理 · 对父",deltas.length ? comparison : null]]);
  const detail = disclosure(parentId === "original" ? "查看完整结构差异" : "查看相对父版本与原版的结构差异",
    element("h3","相对父版本 · " + versionLabel(parentId) + " · " + diffCounts(parent)),displayStructureDiff(parent));
  if (parentId !== "original") detail.append(element("h3","相对原版 · " + diffCounts(original)),displayStructureDiff(original));
  const guidance = attempt.diagnostics || attempt.proposalEvidence?.failureGuidance;
  const failure = !attempt.passes && attempt.reason ? candidateDiagnostics(attempt,guidance) : null;
  const source = element("p","来源 · 候选台账、父图与原版图差异" + (processNode?.shortTitle ? " · 图结构短名" : ""),"review-provenance");
  put("evidence-cards",actual,hypothesisRow,detail,...(failure ? [failure] : []),source);
}

function candidateDiagnostics(attempt,guidance) {
  const parts = [note([attempt.reason,guidance?.stage,guidance?.code].filter(Boolean).join(" · "))];
  const gates = array(attempt.gates);
  if (gates.length) {
    const failures = table(["未满足门槛","范围","观测","阈值"]);
    for (const gate of gates) addRow(failures.body,[[gate.measure],[gate.scope ? sceneName(gate.scope) : unknown],[fmt(gate.observed,4),"numeric"],[fmt(gate.limit,4),"numeric"]]);
    parts.push(failures.wrap);
  }
  if (array(attempt.counterexamples).length) {
    parts.push(factSheet(array(attempt.counterexamples).map(example => [sceneName(example.scene),fmt(example.error,4)])));
  }
  return disclosure("查看失败门槛和反例",...parts);
}

function renderEngineeringConclusion(selection) {
  const {project,attempt,base,selected,holdout,parentId,review} = selection;
  const {parent} = reviewDiffs(selection);
  const tool = project.review?.tool;
  const total = percent(base?.cost,selected?.cost);
  const area = scopeValue(review.area) || scopeValue(project.review?.scope?.hardware);
  const formal = scopeValue(review.validation?.formal);
  const [decision,detail,tone] = decisionStatus(selection);
  const impact = attempt && finite(total) ? "综合资源代理相对原版 " + sign(total) + "% · 查看存储、逻辑、周期和流量分项" : "代理变化未提供";
  const structure = attempt ? (parent ? "父版本 " + versionLabel(parentId) + " · 新增 / 修改 / 移除 " + diffCounts(parent) : "父版本结构差异未提供") : "原版作为本次实验比较基准";
  const quality = [developmentStatus(selected,!attempt),holdoutStatus(selection),holdout ? pairText(holdout.pairs,holdout.sampleUnit || project.quality?.sampleUnit) : null].filter(Boolean).join(" · ");
  put("engineering-conclusion",
    factSheet([["结构事实",structure],["资源证据",impact],["画质证据",quality],["评估工具",tool?.name ? tool.name + " · 版本 " + known(tool.version) : null],["形式证明",formal],["面积工具接口",area || "实际面积结果未提供 · 可接入外部面积评估器"]]),
    element("div",null,"conclusion-status"));
  byId("engineering-conclusion").lastElementChild.append(stageTag(decision,tone),element("p",detail));
}

function sources(node) {
  return [...new Set(array(node?.inputs).map(port => typeof port === "string" ? port : port?.source).filter(source => typeof source === "string"))];
}

function graphLayout(graph) {
  const declaredNodes = array(graph?.nodes).filter(node => typeof node?.id === "string");
  const nodes = declaredNodes.slice(0, 100);
  if (!nodes.length) return null;
  const ids = new Set(declaredNodes.map(node => node.id));
  const externalIds = Array.isArray(graph?.externalInputs) ? graph.externalInputs : nodes.flatMap(sources);
  const externals = [...new Set(externalIds.filter(source => typeof source === "string" && !ids.has(source)))].slice(0, 30);
  const all = [...externals.map(id => ({id, external:true})), ...nodes];
  const ranks = new Map(externals.map(id => [id,0]));
  const visited = new Set();
  const byName = new Map(all.map(node => [node.id, node]));
  function assignRank(node) {
    if (ranks.has(node.id)) return ranks.get(node.id);
    if (visited.has(node.id)) return 0;
    visited.add(node.id);
    const parents = sources(node).map(source => byName.get(source)).filter(Boolean);
    const rank = Math.min(19, 1 + Math.max(0, ...parents.map(assignRank)));
    ranks.set(node.id, rank);
    visited.delete(node.id);
    return rank;
  }
  const output = typeof graph.output === "string" ? graph.output : null;
  const columns = new Map();
  for (const node of all) {
    const rank = assignRank(node);
    if (!columns.has(rank)) columns.set(rank, []);
    columns.get(rank).push(node);
  }
  const maxRank = Math.max(...columns.keys());
  const pitch = 112;
  const boxWidth = 98;
  const width = (maxRank + 1) * pitch + 16;
  const height = Math.max(320, Math.max(...[...columns.values()].map(column => column.length)) * 73 + 70);
  const points = new Map();
  for (let rank = 0; rank <= maxRank; rank++) {
    const column = columns.get(rank) || [];
    const ordinal = node => {
      const parents = sources(node).map(source => points.get(source)?.y).filter(finite);
      return parents.length ? parents.reduce((total, y) => total + y, 0) / parents.length : size(node.level) * 30;
    };
    column.sort((a,b) => ordinal(a) - ordinal(b));
    column.forEach((node, index) => {
      const step = Math.min(97, (height - 57) / Math.max(1, column.length));
      points.set(node.id, {x:12 + rank * pitch, y:(height - (column.length - 1) * step)/2 + index * step + 6, rank});
    });
  }
  return {width,height,pitch,boxWidth,all,nodes,points,output,maxRank,columns};
}

function nodeTone(node, attempt, viewName) {
  const changes = record(attempt?.changes);
  const baseIds = new Set(array(state.project.baseline?.graph?.nodes).map(entry => entry.id));
  const candidate = array(attempt?.graph?.nodes).find(entry => entry.id === node.id);
  const isRemoved = array(changes.removed).includes(node.id) || array(attempt?.graph?.removed).includes(node.id) || (!candidate && Boolean(attempt?.graph) && viewName === "original");
  if (isRemoved) return "removed";
  if (!baseIds.has(node.id) && !node.external) return "added";
  if (node.changed || candidate?.changed || array(candidate?.diff).length || array(changes.modified).includes(node.id)) return "modified";
  return "same";
}

function renderGraph() {
  const {attempt,project,mode} = state;
  for (const button of byId("graph-mode").children) {
    button.setAttribute("aria-pressed", button.dataset.mode === mode);
    button.disabled = button.dataset.mode === "candidate" ? !attempt : button.dataset.mode === "compare" ? !attempt : !project.baseline?.graph;
  }
  write("graph-caption", attempt ? versionLabel(attempt.id) + " 与原版 · 高亮结构差异" : "原版数据路径");
  write("graph-candidate-title", attempt ? "候选 " + attempt.id : "候选");
  for (const view of graphViews) {
    const pane = byId("graph-" + view.name + "-pane");
    pane.hidden = mode !== "compare" && mode !== view.name;
    const graph = view.name === "candidate" ? attempt?.graph : project.baseline?.graph;
    if (!pane.hidden) renderGraphView(view,graph,attempt);
  }
  const available = visibleGraphViews().filter(view => view.layout);
  if (!available.length) {
    write("graph-meta","结构数据未提供。");
    put("node-detail",element("h3","节点详情"),note("节点证据未提供。"));
    return;
  }
  const selected = available.find(view => view.name === state.nodeView) || available[0];
  const preferred = selected.layout.nodes.find(node => node.changed || nodeTone(node,attempt,selected.name) === "modified");
  if (!selected.layout.points.has(state.node)) state.node = preferred?.id || selected.layout.output || selected.layout.nodes[0].id;
  pickNode(state.node,selected);
  write("graph-meta", available.map(view => (view.name === "original" ? "原版" : "候选") + " " + view.layout.nodes.length + " 个算子").join(" · ") + " · 拖动图面平移，点选节点查看端口与差异");
  available.forEach(view => fitGraph(view,true));
}

function renderGraphView(view,graph,attempt) {
  const svg = byId(view.svgId);
  svg.replaceChildren();
  const layout = view.layout = graphLayout(graph);
  byId("graph-" + view.name + "-empty").hidden = Boolean(layout);
  svg.hidden = !layout;
  if (!layout) return;
  const defs = graphic("defs");
  const marker = graphic("marker", {id:"arrow-"+view.name, viewBox:"0 0 10 10", refX:8.5, refY:5, markerWidth:5.4, markerHeight:5.4, orient:"auto-start-reverse"});
  marker.append(graphic("path",{d:"M0 0 10 5 0 10z",fill:"#647e9c"}));
  const focus = marker.cloneNode(true);
  focus.id = "arrow-focus-"+view.name;
  focus.firstChild.setAttribute("fill", "#147661");
  defs.append(marker,focus);
  const world = graphic("g",{class:"graph-world"});
  svg.append(defs,world);
  const lines = graphic("g",{"aria-hidden":"true"});
  const edges = [];
  for (const node of layout.nodes) {
    const from = sources(node).filter(source => layout.points.has(source));
    for (const [index,source] of from.entries()) {
      const origin = layout.points.get(source);
      const target = layout.points.get(node.id);
      const x1 = origin.x + layout.boxWidth + 1;
      const x2 = target.x - 2;
      const y2 = target.y + (index - (from.length - 1)/2) * Math.min(4, 19 / from.length);
      const y1 = origin.y;
      const dip = target.rank > origin.rank + 1 ? (y1 <= y2 ? -1 : 1) * Math.min(46, 13 + (target.rank - origin.rank) * 6) : 0;
      let path = "M " + x1 + " " + y1 + " C " + (x1 + (x2-x1)*.44) + " " + (y1+dip) + " " + (x1+(x2-x1)*.56) + " " + (y2+dip) + " " + x2 + " " + y2;
      if (x2 <= x1) path = "M " + x1 + " " + y1 + " Q " + (x1+24) + " " + (y1+26) + " " + x2 + " " + y2;
      edges.push({source, target:node.id, path});
    }
  }
  for (const edge of edges) {
    const line = graphic("path",{d:edge.path,fill:"none","data-source":edge.source,"data-target":edge.target});
    lines.append(line);
  }
  world.append(lines);
  for (const [rank,column] of layout.columns) {
    if (!column.length) continue;
    world.append(graphic("text",{x:12+layout.boxWidth/2+rank*layout.pitch,y:25,fill:"#596e88","text-anchor":"middle","font-size":10,"font-weight":700},rank===0?"输入":"依赖层 "+rank));
  }
  for (const node of layout.all) {
    const {x,y} = layout.points.get(node.id);
    const tone = nodeTone(node, attempt,view.name);
    const colors = node.external ? ["#e8eff9","#93a9c3","#305171"] : tone === "removed" ? ["#fff2e9","#cf9a7d","#853a1b"] : tone !== "same" ? ["#e6f5ee","#6ba58d","#17604e"] : ["#fff","#a9b8c9","#24374e"];
    const group = graphic("g",{class:"dag-node","data-node":node.id,role:"button",tabindex:"0","aria-label":node.id,transform:"translate("+x+" "+y+")"});
    group.append(graphic("title",{},node.id));
    group.append(graphic("rect",{x:0,y:-20,width:layout.boxWidth,height:40,rx:6,fill:colors[0],stroke:colors[1],"data-border":colors[1]}));
    if (tone !== "same" && !node.external) group.append(graphic("rect",{x:0,y:-13,width:3,height:26,rx:1.5,fill:colors[1]}));
    const label = String(node.label || node.id);
    group.append(graphic("text",{x:7,y:-2,fill:colors[2],"font-family":"var(--mono)","font-size":label.length>15?9:11,"font-weight":700},label.length>19?label.slice(0,18)+"…":label));
    const detail = node.external ? "输入" : [finite(node.level) ? "L"+node.level : null,storageNames[node.storage] || node.storage, node.id === layout.output ? "输出" : finite(node.bits) ? node.bits+"b" : null].filter(Boolean).join(" · ");
    group.append(graphic("text",{x:7,y:12,fill:"#465c77","font-size":9.5},detail));
    group.onclick = () => { if (!view.camera.pointer?.moved) pickNode(node.id,view); };
    group.onkeydown = event => {
      if (event.key === " " || event.key === "Enter") { event.preventDefault(); pickNode(node.id,view); }
    };
    world.append(group);
  }
}

function pickNode(id,selectedView) {
  state.node = id;
  state.nodeView = selectedView.name;
  for (const view of visibleGraphViews()) {
    const svg = byId(view.svgId);
    for (const group of svg.querySelectorAll(".dag-node")) {
      const selected = group.dataset.node === id;
      const box = group.querySelector("rect");
      box.setAttribute("stroke", selected ? "#126d59" : box.dataset.border);
      box.setAttribute("stroke-width", selected ? "2.4" : "1");
      group.setAttribute("aria-pressed", selected);
    }
    for (const edge of svg.querySelectorAll("path[data-source]")) {
      const active = edge.dataset.source === id || edge.dataset.target === id;
      edge.setAttribute("stroke",active ? "#147661" : "#7086a0");
      edge.setAttribute("stroke-width",active ? "2" : "1.2");
      edge.setAttribute("opacity",active ? "1" : ".72");
      edge.setAttribute("marker-end","url(#arrow-" + (active ? "focus-" : "") + view.name + ")");
      if (active) edge.parentNode.append(edge);
    }
  }
  const layout = selectedView.layout;
  renderNode(layout?.all.find(node => node.id === id),selectedView);
  updateCamera(selectedView);
}

function displayDiff(value) {
  if (value === undefined || value === null) return unknown;
  if (Array.isArray(value)) return value.map(displayDiff).join("、") || "无条目";
  if (typeof value === "object") return Object.entries(value).map(([key, entry]) => key + "=" + displayDiff(entry)).join(" · ");
  return String(value);
}

function renderNode(node,view) {
  if (!node) return;
  const attempt = state.attempt;
  const candidateNode = array(attempt?.graph?.nodes).find(candidate => candidate.id === node.id);
  const {layout,name} = view;
  const tone = nodeTone(node,attempt,name);
  const status = {removed:["候选移除","warn"],added:["候选新增","good"],modified:["结构已修改","good"],same:["其余节点","info"]}[tone];
  const title = element("h3",node.id);
  const header = element("div",null,"diff-head");
  header.append(pill(node.external ? "输入" : status[0],node.external ? "info" : status[1]));
  if (node.id === layout.output) header.append(pill("输出","info"));
  const detail = [element("div",(name === "original" ? "原版" : state.attempt?.id) + " · 节点详情","eyebrow"),title,header];
  const role = node.description || node.label;
  if (role) detail.push(element("p",role));
  if (!node.external) {
    const specs = element("div",null,"node-specs");
    for (const [label,value] of [["层级",node.level],["位宽",finite(node.bits) ? node.bits + " bit" : null],["存储",storageNames[node.storage] || node.storage],["输入端口",Array.isArray(node.inputs) ? node.inputs.length : null]]) {
      const item = element("div");
      item.append(element("span",label),element("strong",value ?? unknown));
      specs.append(item);
    }
    detail.push(specs);
  }
  const parents = sources(node);
  const following = layout.nodes.filter(next => sources(next).includes(node.id)).map(next => next.id);
  if (parents.length) detail.push(element("p","上游 · " + parents.join("、")));
  if (following.length) detail.push(element("p","下游 · " + following.join("、")));
  const diff = array(candidateNode?.diff || node.diff);
  if (diff.length) {
    const diffList = element("div",null,"node-diff");
    diffList.append(element("h4","原版 → 候选"));
    for (const entry of diff) {
      diffList.append(element("strong",fieldLabels[entry?.field] || entry?.field || "结构"),
        element("code","− "+displayDiff(entry?.before)),element("code","+ "+displayDiff(entry?.after),"after"));
    }
    detail.push(diffList);
  } else if (tone === "removed") {
    detail.push(note("候选结构中已移除此算子。"));
  } else if (tone === "added") {
    detail.push(note("原版中无此算子。"));
  }
  put("node-detail",...detail);
}

function updateCamera(view) {
  const {camera,svgId} = view;
  const world = byId(svgId).querySelector(".graph-world");
  if (!world) return;
  world.setAttribute("transform","translate("+camera.x+" "+camera.y+") scale("+camera.scale+")");
  if (state.nodeView === view.name) write("zoom-value",Math.round(camera.scale / camera.fit * 100)+"%");
}

function fitGraph(view,readable = false) {
  const {layout,camera,canvasId} = view;
  if (!layout) return;
  const canvas = byId(canvasId);
  const width = canvas.clientWidth;
  const height = canvas.clientHeight;
  if (!width || !height) return;
  camera.fit = Math.min((width-12)/layout.width,(height-12)/layout.height);
  camera.scale = readable ? Math.max(camera.fit,.72) : camera.fit;
  camera.x = Math.max(5,(width-layout.width*camera.scale)/2);
  camera.y = Math.max(7,(height-layout.height*camera.scale)/2);
  if (readable && camera.scale > camera.fit) {
    const selected = layout.points.get(state.node) || layout.points.get(layout.nodes[0].id);
    camera.x = Math.min(5, Math.max(width-layout.width*camera.scale-5,width/2-(selected.x+layout.boxWidth/2)*camera.scale));
  }
  updateCamera(view);
}

function zoom(view,multiplier,x,y) {
  const {layout,camera,canvasId} = view;
  if (!layout) return;
  const canvas = byId(canvasId);
  const centerX = x ?? canvas.clientWidth/2;
  const centerY = y ?? canvas.clientHeight/2;
  const next = Math.max(camera.fit*.5,Math.min(Math.max(camera.fit*5,1.8),camera.scale*multiplier));
  camera.x = centerX - (centerX-camera.x)*next/camera.scale;
  camera.y = centerY - (centerY-camera.y)*next/camera.scale;
  camera.scale = next;
  updateCamera(view);
}

function compact(value) {
  if (!finite(value)) return "未提供";
  if (Math.abs(value) >= 1e8) return fmt(value/1e8,2) + " 亿";
  if (Math.abs(value) >= 1e4) return fmt(value/1e4,2) + " 万";
  return fmt(value,1);
}

function relativeCell(before,after,precision = 0) {
  if (!finite(before) || !finite(after)) return [unknown,"numeric"];
  const relative = percent(before,after);
  const delta = after - before;
  const value = sign(delta,precision) + (relative == null ? "" : " (" + sign(relative) + "%)");
  return [value,"numeric " + (delta < 0 ? "delta-down" : delta > 0 ? "delta-up" : "")];
}

function renderResources() {
  const {project,base,attempt,parent,parentId,selected,review} = reviewSelection();
  const baseNumbers = record(base?.resources);
  const parentNumbers = record(parent?.resources);
  const chosen = record(selected?.resources);
  const keys = Object.keys(metricNames).filter(key => [baseNumbers,parentNumbers,chosen].some(values => finite(values[key])));
  const tool = project.review?.tool;
  const hardware = project.review?.scope?.hardware;
  const source = [tool?.name || "资源评估器未提供", "工具版本 " + known(tool?.version),
    finite(hardware?.modeledWidth) && finite(hardware?.modeledHeight) ? "估算规格 " + fmt(hardware.modeledWidth,0) + " × " + fmt(hardware.modeledHeight,0) : null].filter(Boolean).join(" · ");
  const provenance = element("p",source,"review-provenance");
  if (!keys.length && ![base?.cost,selected?.cost].some(finite)) return put("resource",provenance,note("资源结果未提供。"));
  const showParent = Boolean(attempt && parentId && parentId !== "original");
  const summary = table(["评估项","原版",...(showParent ? ["父版本 " + parentId] : []),
    ...(attempt ? [attempt.id,"相对原版",...(showParent ? ["相对父版本"] : [])] : [])]);
  for (const key of keys) {
    const before = baseNumbers[key];
    const prior = parentNumbers[key];
    const after = chosen[key];
    addRow(summary.body,[[metricNames[key]],[metricNumber(key,before),"numeric"],...(showParent ? [[metricNumber(key,prior),"numeric"]] : []),
      ...(attempt ? [[metricNumber(key,after),"numeric"],relativeCell(before,after),...(showParent ? [relativeCell(prior,after)] : [])] : [])]);
  }
  if ([base?.cost,selected?.cost].some(finite)) {
    addRow(summary.body,[["综合资源代理（评分）"],[fmt(base?.cost,0),"numeric"],...(showParent ? [[fmt(parent?.cost,0),"numeric"]] : []),
      ...(attempt ? [[fmt(selected?.cost,0),"numeric"],relativeCell(base?.cost,selected?.cost),...(showParent ? [relativeCell(parent?.cost,selected?.cost)] : [])] : [])],"resource-total");
  }
  const qualityRows = table(["开发误差（相对原版输出）","原版",...(showParent ? ["父版本 " + parentId] : []),
    ...(attempt ? [attempt.id,"相对原版误差变化",...(showParent ? ["相对父版本误差变化"] : [])] : [])]);
  for (const [key,label] of errors) {
    addRow(qualityRows.body,[[label],[fmt(base?.error?.[key],4),"numeric"],...(showParent ? [[fmt(parent?.error?.[key],4),"numeric"]] : []),
      ...(attempt ? [[fmt(selected?.error?.[key],4),"numeric"],relativeCell(base?.error?.[key],selected?.error?.[key],4),...(showParent ? [relativeCell(parent?.error?.[key],selected?.error?.[key],4)] : [])] : [])]);
  }
  const areaTool = element("p", "面积评估接口 · " + (scopeValue(review.area) || scopeValue(hardware) || "真实工具结果未提供"), "review-provenance");
  const sensitivity = Object.entries(record(review.area?.memorySensitivity));
  const compare = table(["缓存权重参数","原版代理成本","候选代理成本","相对原版变化"]);
  for (const [weight,measure] of sensitivity) {
    addRow(compare.body,[[weight,"numeric"],[fmt(measure.before,2),"numeric"],[fmt(measure.after,2),"numeric"],relativeCell(measure.before,measure.after,2)]);
  }
  put("resource",provenance,summary.wrap,disclosure("查看开发误差的同基准比较",qualityRows.wrap),
    ...(sensitivity.length ? [disclosure("查看缓存权重敏感性",compare.wrap)] : []),areaTool);

}

function table(headers) {
  const wrap = element("div",null,"table-wrap");
  const grid = element("table");
  const thead = element("thead");
  const heading = element("tr");
  for (const label of headers) {
    const cell = element("th",label);
    cell.scope = "col";
    heading.append(cell);
  }
  thead.append(heading);
  const body = element("tbody");
  grid.append(thead,body);
  wrap.append(grid);
  return {wrap,body};
}

function addRow(body, cells, className) {
  const row = element("tr",null,className);
  for (const [value,cellClass] of cells) {
    const cell = element("td",null,cellClass);
    cell.append(value instanceof Node ? value : document.createTextNode(value ?? "—"));
    row.append(cell);
  }
  body.append(row);
}

function renderRoundRecord() {
  const {project,group} = state;
  const roundGrid = table(["策略组","轮次","提交数","开发画质达标","较原版降低代理成本","当轮最低合格代理成本"]);
  for (const arm of project.groups) {
    const rounds = [...new Set(arm.attempts.map(item => item.round).filter(finite))].sort((a,b) => a-b);
    for (const round of rounds) {
      const attempts = arm.attempts.filter(item => item.round === round);
      const qualified = attempts.filter(item => item.passes === true);
      const eligible = qualified.filter(item => finite(item.cost) && finite(project.baseline?.cost) && item.cost < project.baseline.cost);
      addRow(roundGrid.body,[[armLabel(arm)],[fmt(round,0),"numeric"],[fmt(attempts.length,0),"numeric"],
        [fmt(qualified.length,0),"numeric"],[finite(project.baseline?.cost) ? fmt(eligible.length,0) : unknown,"numeric"],
        [eligible.length ? fmt(Math.min(...eligible.map(item => item.cost)),0) : "无合格降幅","numeric"]],arm.id === group.id ? "selected" : "");
    }
  }
  put("round-record",roundGrid.body.children.length ? roundGrid.wrap : note("已提交轮次未提供。"));
}

function renderAttempts() {
  const group = state.group;
  const attempts = group.attempts.filter(attempt => state.filter==="all" || String(attempt.round)===state.filter);
  if (!attempts.length) return put("attempts",note("此轮暂无提交。"));
  const grid = table(["轮次", "候选", "父候选", "开发结果", "代理分数", "MAE / P99 / Max", "正式状态", "反馈与失败原因"]);
  for (const attempt of attempts) {
    const target = element("button",attempt.id,"table-select");
    target.type = "button";
    target.onclick = () => { useAttempt(attempt.id); byId("review").scrollIntoView({block:"start"}); };
    const tag = developmentStatus(attempt);
    const tone = attempt.passes && attempt.category !== "no_improvement" ? "good" : "warn";
    const error = record(attempt.error);
    const status = attempt.id===group.retained ? pill("本次实验保留","good") : attempt.id===group.locked ? pill("已锁定供验收","info") : "未锁定";
    const failures = array(attempt.gates).slice(0,4).map(gate => gate.measure+" "+fmt(gate.observed)+" / "+fmt(gate.limit));
    const parentId = actualParent(attempt,group);
    const changes = record(parentId ? attempt.parentChanges : null);
    const delta = parentId && attempt.parentChanges ? "相对父候选 +" + array(changes.added).length + " / ~" + array(changes.modified).length + " / −" + array(changes.removed).length : null;
    const reason = [attempt.reason,...failures,delta].filter(Boolean).join(" · ") || "—";
    addRow(grid.body,[[fmt(attempt.round,0),"numeric"],[target],[parentId ? versionLabel(parentId) : attempt.parent ? "无有效父引用" : unknown,"numeric"],[pill(tag,tone)],[fmt(attempt.cost,0),"numeric"],[[error.mae,error.p99,error.max].map(value => fmt(value,3)).join(" / "),"numeric"],[status],[reason,"reason"]],attempt.id===state.attempt?.id ? "selected" : "");
  }
  put("attempts",grid.wrap);
}

let qualityDispose;
let qualityKey;

function renderQuality() {
  const {project,group,attempt,split} = state;
  const audit = split === "audit";
  const subject = audit ? locked() ? group.audit : null : attempt ?? project.baseline;
  const pairs = audit ? subject ? subject.pairs : null : project.quality?.developmentPairs;
  const quality = byId("quality-metrics");
  const scenePanel = byId("quality-scenes");
  for (const button of byId("quality-mode").children) button.setAttribute("aria-pressed",button.dataset.split===split);
  quality.replaceChildren(element("h3",audit?"独立留出误差":"开发集误差"));
  if (audit && locked()) {
    const status = holdoutStatus({group,holdout:subject,id:attempt?.id ?? "original"});
    const outcome = auditOutcome(subject);
    quality.append(stageTag(status,outcome === "passed" ? "good" : ["failed","execution_error"].includes(outcome) ? "warn" : "info"));
    if (subject?.reason && !["passed","skipped"].includes(outcome)) quality.append(note(subject.reason));
  }
  if (audit && !locked()) quality.append(note("此候选未锁定，本组独立留出只评估 "+(group.locked || "锁定版本")+"。"));
  else if (!subject || !Object.values(record(subject.error)).some(finite)) quality.append(note("当前阶段暂无该版本的像素误差记录。"));
  else {
    quality.append(element("p",[attempt?.id ?? "原版",pairText(pairs, (audit ? subject.sampleUnit : null) || project.quality?.sampleUnit),"与原版输出比较",subject.exact?"样本逐位一致":null, project.review?.scope?.synthetic ? "合成样本" : null].filter(Boolean).join(" · "),"muted"));
    const grid = table(["统计量","观测误差","验收上限"]);
    for (const [key,label] of [["mae","MAE · 平均绝对误差"],["p99","P99 · 第 99 百分位"],["max","Max · 最大绝对误差"]]) {
      addRow(grid.body,[[label],[fmt(subject.error[key],4),"numeric"],[fmt(project.quality?.thresholds?.[key],4),"numeric"]]);
    }
    quality.append(grid.wrap);
    const details = array(subject.gates).length ? array(subject.gates) : array(subject.margins);
    if (details.length) {
      const expander = element("details");
      expander.append(element("summary",array(subject.gates).length ? "查看未满足的画质门槛" : "查看分项画质门槛"));
      const detailGrid = table(["统计项","范围","观测","阈值","余量"]);
      for (const gate of details) addRow(detailGrid.body,[[gate.measure],[gate.scope ? sceneName(gate.scope) : "未提供"],[fmt(gate.observed,4),"numeric"],[fmt(gate.limit,4),"numeric"],[fmt(gate.margin,4),"numeric"]]);
      expander.append(detailGrid.wrap);
      quality.append(expander);
    }
  }
  scenePanel.replaceChildren(element("h3","分场景误差"));
  const scenes = array(subject?.scenes);
  if (scenes.length) {
    const grid = table(["场景","MAE","P99","Max"]);
    for (const scene of scenes) addRow(grid.body,[[sceneName(scene.id)],[fmt(scene.mae,4),"numeric"],[fmt(scene.p99,4),"numeric"],[fmt(scene.max,4),"numeric"]]);
    scenePanel.append(grid.wrap);
  } else scenePanel.append(note("当前划分暂无按场景发布的误差数据。"));
  const samples = audit && locked() ? array(attempt?.images) : [];
  const nextKey = [project.id,group.id,attempt?.id,split,samples.length,samples[0]?.id];
  if (qualityKey && nextKey.every((part,index) => part === qualityKey[index])) return;
  qualityKey = nextKey;
  qualityDispose?.();
  if (typeof QualityViewer !== "undefined") {
    qualityDispose = QualityViewer.mount(byId("image-panel"),samples,{
      empty: audit ? "此版本的留出记录暂无可公开的像素样本。" : "开发集提供统计，切换独立留出可查看公开像素样本。",
      source:project.quality?.imageSource,
      sceneName:image => image.label || sceneName(image.id)
    });
  } else {
    renderImages(samples,audit);
  }
}

function validImage(image) {
  if (!Number.isInteger(image?.width) || !Number.isInteger(image?.height) || image.width < 1 || image.height < 1 || image.width*image.height > 1000000) return false;
  return ["original","candidate"].every(key => Array.isArray(image[key]) && image[key].length===image.width*image.height);
}

function pixelData(image,mode,index) {
  if (mode === "difference" && !Array.isArray(image.difference)) return Math.abs(size(image.candidate[index])-size(image.original[index]));
  return image[mode]?.[index];
}

function renderImages(samples, audit) {
  const panel = byId("image-panel");
  panel.replaceChildren(element("h3","像素样本"));
  const images = samples.filter(validImage);
  if (!images.length) {
    panel.append(note(audit ? "当前留出记录没有公开的像素样本，误差证据见上方统计。" : "开发集包只提供统计。已锁定且带公开预览的版本可在独立留出查看样本。"));
    return;
  }
  const intro = element("p",state.project.quality?.imageSource || "锁定后独立验收归档样本","muted");
  const toolbar = element("div",null,"pixel-toolbar");
  const scene = element("select");
  const left = element("select");
  const right = element("select");
  const scale = element("select");
  const wipe = element("input");
  const wipeLabel = element("label","滑动对照 ");
  const mode = element("button","启用滑片");
  mode.type = "button";
  wipe.type = "range";
  wipe.min = "0";
  wipe.max = "100";
  wipe.value = "50";
  wipe.setAttribute("aria-label","滑片位置");
  wipeLabel.append(wipe);
  wipeLabel.hidden = true;
  let compare = false;
  const chart = element("div",null,"pixels");
  const first = element("div",null,"pixel-viewport");
  const second = element("div",null,"pixel-viewport");
  const firstCanvas = element("canvas");
  const secondCanvas = element("canvas");
  const readout = element("div","指向或轻触样本查看像素值。","pixel-readout");
  first.append(firstCanvas);
  second.append(secondCanvas);
  chart.append(first,second);
  function options(select,choices,selected) {
    select.replaceChildren(...choices.map(([value,label]) => {
      const option = element("option",label);
      option.value = value;
      return option;
    }));
    select.value = selected;
  }
  options(scene,images.map((image,index)=>[String(index),image.label||sceneName(image.id)]),"0");
  options(scale,[["1","1×"],["3","3×"],["6","6×"],["10","10×"],["16","16×"]],"6");
  function sourceOptions() {
    const image = images[Number(scene.value)];
    const available = imageModes.filter(([key]) => key==="difference" || Array.isArray(image[key]));
    options(left,available,left.value && available.some(([key])=>key===left.value)?left.value:"original");
    options(right,available,right.value && available.some(([key])=>key===right.value)?right.value:"candidate");
  }
  sourceOptions();
  for (const [label, control] of [["场景 ",scene],["左图 ",left],["右图 ",right],["像素缩放 ",scale]]) {
    const field = element("label",label);
    field.append(control);
    toolbar.append(field);
  }
  toolbar.append(mode,wipeLabel);
  const caption = element("p",null,"muted");
  function draw() {
    const image = images[Number(scene.value)];
    const {width,height} = image;
    const gain = Math.max(1,size(image.errorGain) || 32);
    const maxCode = 2**Math.max(1,Math.min(16,image.bitDepth || 10))-1;
    for (const [canvas,channel] of [[firstCanvas,left.value],[secondCanvas,right.value]]) {
      canvas.width = width;
      canvas.height = height;
      canvas.style.width = width*Number(scale.value)+"px";
      canvas.style.height = height*Number(scale.value)+"px";
      canvas.setAttribute("aria-label",imageModes.find(([key])=>key===channel)?.[1] || "像素样本");
      const context = canvas.getContext("2d");
      const frame = context.createImageData(width,height);
      for (let index=0; index<width*height; index++) {
        const source = compare && canvas===firstCanvas && index%width >= width*Number(wipe.value)/100 ? right.value : channel;
        const raw = size(pixelData(image,source,index));
        const luminance = Math.min(255,Math.max(0,Math.round(raw*(source==="difference"?gain:1)*255/maxCode)));
        const offset = index*4;
        frame.data.set([luminance,luminance,luminance,255],offset);
      }
      if (compare && canvas===firstCanvas && Number(wipe.value)>0 && Number(wipe.value)<100) {
        const divider = Math.min(width-1,Math.floor(width*Number(wipe.value)/100));
        for (let row=0; row<height; row++) frame.data.set([53,225,174,255],(row*width+divider)*4);
      }
      context.putImageData(frame,0,0);
    }
    caption.textContent = (image.crop === "center" ? "合成留出中心裁切 · " : "") + width+" × "+height+" px · 差异模式取 |候选 − 原版|，显示亮度增益 "+gain+"×。像素读数使用原始量化单位。";
    second.hidden = compare;
    chart.style.gridTemplateColumns = compare ? "minmax(0, 1fr)" : "";
  }
  function inspect(event) {
    const image = images[Number(scene.value)];
    const bounds = event.currentTarget.getBoundingClientRect();
    const x = Math.min(image.width-1,Math.max(0,Math.floor((event.clientX-bounds.left)*image.width/bounds.width)));
    const y = Math.min(image.height-1,Math.max(0,Math.floor((event.clientY-bounds.top)*image.height/bounds.height)));
    const index = y*image.width+x;
    const values = imageModes.filter(([key]) => key==="difference" || Array.isArray(image[key]))
      .map(([key,label]) => label+" "+fmt(pixelData(image,key,index),0));
    readout.textContent = "("+x+", "+y+") · "+values.join(" / ");
  }
  for (const canvas of [firstCanvas,secondCanvas]) {
    canvas.addEventListener("pointermove",inspect);
    canvas.addEventListener("pointerdown",inspect);
  }
  scene.onchange = () => { sourceOptions(); draw(); readout.textContent = "指向或轻触样本查看像素值。"; };
  for (const select of [left,right,scale]) select.onchange = draw;
  wipe.oninput = draw;
  mode.onclick = () => {
    compare = !compare;
    mode.textContent = compare ? "切换双图" : "启用滑片";
    wipeLabel.hidden = !compare;
    draw();
  };
  panel.append(intro,toolbar,chart,readout,caption);
  draw();
}

const evolutionKinds = {baseline:"原版", attempt:"候选", lock:"锁定供验收", audit:"独立留出", retained:"实验处置", event:"流程事件"};
const evolutionEdges = {parent:"版本派生", decision:"实验选择与验收", feedback:"有记录的规划参考"};
const evolutionFocus = new Map();

function validateEvolution(graph, group, requireLedgerBinding = false) {
  const badGraph = () => new Error("方案演化图需要有效的 version 1 节点与关系。");
  if (graph?.version !== 1 || !Array.isArray(graph.nodes) || !graph.nodes.length || graph.nodes.length > 2100 ||
      !Array.isArray(graph.edges) || graph.edges.length > 9000) throw badGraph();
  const ids = new Map();
  const attemptIds = new Set(group.attempts.map(attempt => attempt.id));
  for (const node of graph.nodes) {
    if (typeof node?.id !== "string" || !node.id || ids.has(node.id) ||
      typeof node.kind !== "string" || !Object.hasOwn(evolutionKinds, node.kind) ||
      [node.title,node.shortTitle,node.shortQualifier,node.status,node.summary].some(value => value != null && typeof value !== "string") ||
      (node.cost != null && !finite(node.cost)) ||
      (node.column != null && (!Number.isSafeInteger(node.column) || node.column < 0)) ||
      (node.round != null && (!Number.isSafeInteger(node.round) || node.round < 0)) ||
      (node.slot != null && (!Number.isSafeInteger(node.slot) || node.slot < 0)) ||
      (node.attemptId != null && node.attemptId !== "original" && !attemptIds.has(node.attemptId))) throw badGraph();
    ids.set(node.id, node);
  }
  const edges = new Map(graph.nodes.map(({id}) => [id, new Set()]));
  for (const edge of graph.edges) {
    if (!edge || !ids.has(edge.source) || !ids.has(edge.target) || edge.source === edge.target ||
        typeof edge.kind !== "string" || !Object.hasOwn(evolutionEdges, edge.kind) ||
        (edge.label != null && typeof edge.label !== "string")) throw badGraph();
    const source = ids.get(edge.source);
    const target = ids.get(edge.target);
    if (edge.kind === "parent" && source.kind === "attempt" &&
        (!finite(source.round) || !finite(target.round) || source.round >= target.round)) throw badGraph();
    const key = JSON.stringify([edge.target, edge.kind]);
    if (edges.get(edge.source).has(key)) throw badGraph();
    edges.get(edge.source).add(key);
  }
  if (evolutionOrder(graph).length !== graph.nodes.length) throw badGraph();
  if (requireLedgerBinding) {
    const root = ids.get("original");
    const audit = group.audit;
    const lock = ids.get("lock");
    const measured = ids.get("audit");
    const retained = ids.get("retained");
    const retainedStatus = audit?.fallback ? "fallback" : audit?.outcome === "passed" ? "retained" : "unverified";
    if (root?.kind !== "baseline" || lock?.kind !== "lock" || measured?.kind !== "audit" ||
        retained?.kind !== "retained" || !audit || ids.size !== attemptIds.size + 4 ||
        lock.attemptId !== group.locked || measured.attemptId !== group.locked ||
        retained.attemptId !== group.retained || lock.cost !== ids.get(group.locked)?.cost ||
        measured.cost !== audit.cost || measured.status !== audit.status ||
        retained.cost !== group.retainedCost || retained.status !== retainedStatus) throw badGraph();
    const requiredDecisions = new Set([
      JSON.stringify([group.locked,"lock"]),
      JSON.stringify(["lock","audit"]),
      JSON.stringify(["audit","retained"]),
    ]);
    const requiredParents = new Set();
    for (const attempt of group.attempts) {
      const node = ids.get(attempt.id);
      if (node?.kind !== "attempt" || node.attemptId !== attempt.id ||
          node.status !== attempt.category ||
          ["round","slot","cost","parent"].some(field => node[field] !== attempt[field])) throw badGraph();
      if (attempt.usableParent) requiredParents.add(JSON.stringify([attempt.parent,attempt.id]));
    }
    for (const edge of graph.edges) {
      const key = JSON.stringify([edge.source,edge.target]);
      if ((edge.kind === "decision" && !requiredDecisions.delete(key)) ||
          (edge.kind === "parent" && !requiredParents.delete(key))) throw badGraph();
    }
    if (requiredDecisions.size || requiredParents.size) throw badGraph();
  }
}

function evolutionOrder({nodes,edges}) {
  const next = new Map(nodes.map(node => [node.id, []]));
  const degree = new Map(nodes.map(node => [node.id, 0]));
  for (const {source,target} of edges) {
    next.get(source).push(target);
    degree.set(target, degree.get(target) + 1);
  }
  const order = nodes.filter(node => !degree.get(node.id)).map(node => node.id);
  for (let i=0; i<order.length; i++) {
    for (const target of next.get(order[i])) {
      degree.set(target, degree.get(target) - 1);
      if (!degree.get(target)) order.push(target);
    }
  }
  return order;
}

function evolutionLayout(graph) {
  const columns = new Map();
  const position = new Map();
  const nodes = new Map(graph.nodes.map(node => [node.id,node]));
  const preceding = new Map(graph.nodes.map(node => [node.id,[]]));
  for (const edge of graph.edges) if (edge.kind !== "feedback") preceding.get(edge.target).push(edge.source);
  const depth = new Map();
  for (const id of evolutionOrder(graph)) {
    const node = nodes.get(id);
    const dependencies = preceding.get(id);
    const previous = dependencies.length ? Math.max(...dependencies.map(parent => depth.get(parent))) + 1 : 0;
    const planned = finite(node.round) && node.kind === "attempt" ? node.round : node.column;
    depth.set(id, finite(planned) ? planned : previous);
  }
  for (const node of graph.nodes) {
    const value = depth.get(node.id);
    if (!columns.has(value)) columns.set(value, []);
    columns.get(value).push(node);
  }
  const ordered = [...columns.values()];
  ordered.sort((a,b) => depth.get(a[0].id) - depth.get(b[0].id));
  const maxRows = Math.max(...ordered.map(column => column.length),1);
  const columnWidth = 138, nodeWidth = 116, rowHeight = 96, nodeHeight = 85;
  const width = 24 + ordered.length * columnWidth;
  const height = 92 + maxRows * rowHeight;
  ordered.forEach((items,column) => {
    items.sort((a,b) => (a.slot ?? Infinity) - (b.slot ?? Infinity));
    items.forEach((node,row) => position.set(node.id, {
      column, x:16 + column * columnWidth,
      y:53 + (row + (maxRows - items.length) / 2) * rowHeight,
      w:nodeWidth,h:nodeHeight
    }));
  });
  return { columns:ordered, position, width, height };
}

function evolutionColumn(nodes) {
  const [first] = nodes;
  if (first.kind === "attempt" && finite(first.round) && nodes.every(node => node.round === first.round)) return "第 " + first.round + " 轮";
  if (nodes.length === 1) return evolutionKinds[first.kind];
  return "并行记录";
}

function evolutionPath(source,target,offset,height,feedback) {
  const fromY = source.y+source.h/2+(feedback ? 9 : 0);
  const toY = target.y+target.h/2+(feedback ? 9 : 0);
  const fromX = source.x+source.w;
  if (source.column === target.column) {
    const track = fromX+10+offset%5;
    return `M${fromX} ${fromY} C${track+6} ${fromY} ${track+6} ${toY} ${fromX+2} ${toY}`;
  }
  if (target.column === source.column+1) {
    const middle = (fromX+target.x)/2;
    return `M${fromX} ${fromY} C${middle} ${fromY} ${middle} ${toY} ${target.x-2} ${toY}`;
  }
  const endX = target.x-2;
  const track = feedback || target.column < source.column ? height-9-offset%7*3 : 41-offset%7*3;
  return `M${fromX} ${fromY} H${fromX+7} V${track} H${endX-6} V${toY} H${endX}`;
}

function evolutionSelection(graph, id) {
  const incoming = new Map(graph.nodes.map(node => [node.id,[]]));
  for (const edge of graph.edges) if (edge.kind !== "feedback") incoming.get(edge.target).push(edge);
  const ancestors = new Set([id]);
  const strong = new Set();
  for (const queue = [id]; queue.length;) {
    for (const edge of incoming.get(queue.pop())) {
      strong.add(edge);
      if (!ancestors.has(edge.source)) {
        ancestors.add(edge.source);
        queue.push(edge.source);
      }
    }
  }
  const related = new Set();
  for (const edge of graph.edges) {
    if (edge.source === id || edge.target === id) {
      strong.add(edge);
      related.add(edge.source);
      related.add(edge.target);
    }
  }
  return {ancestors,strong,related};
}

function selectEvolution(node, focus = false) {
  const canvas = byId("evolution-canvas");
  const {scrollLeft,scrollTop} = canvas;
  const attemptId = node.attemptId ?? (node.kind === "attempt" ? node.id : "original");
  const selected = state.group.attempts.find(attempt => attempt.id === attemptId);
  const split = (selected?.id ?? "original") === state.group.locked && state.group.audit && ["audit","retained"].includes(node.kind) ? "audit" : "development";
  useAttempt(selected?.id, node.id, split);
  canvas.scrollLeft = scrollLeft;
  canvas.scrollTop = scrollTop;
  if (focus) evolutionFocus.get(node.id)?.focus({preventScroll:true});
}

function candidateTitle(node, attempt) {
  const short = node?.shortTitle;
  const parentId = actualParent(attempt,state.group);
  if (parentId && short && !/^(新增|修改|删除|移除)\s*\d+\s*(个|项)/.test(short)) return short;
  const differences = parentId ? attempt?.review?.structure?.parent ?? attempt?.parentChanges : null;
  const categories = [["新增","added"],["修改","modified"],["移除","removed"]];
  for (const [verb,key] of categories) {
    const ids = listIds(differences?.[key]);
    if (ids.length) return verb + " " + ids.slice(0,2).join(" / ") + (ids.length > 2 ? " 等" : "");
  }
  return attempt && !attempt.graph ? developmentStatus(attempt) : "结构改动未提供";
}

function processTitle(node) {
  return node.kind === "attempt" ? node.id : node.kind === "retained" ?
    (node.status === "fallback" ? "回退原版" : "本次实验保留项") : evolutionKinds[node.kind];
}

function processStatus(node) {
  if (node.kind === "attempt") {
    const candidate = state.group.attempts.find(item => item.id === (node.attemptId ?? node.id));
    return [developmentStatus(candidate), candidate?.passes ? "good" : "warn"];
  }
  if (node.kind === "audit") {
    const group = state.group;
    const id = group.locked;
    const holdout = group.audit;
    const status = auditOutcome(holdout);
    const tone = status === "passed" ? "good" : ["failed","execution_error"].includes(status) ? "warn" : "info";
    return [holdoutStatus({group,holdout,id}),tone];
  }
  return node.status ? outcome(node.status) : [evolutionKinds[node.kind],"info"];
}

function evaluationFacts(selection,intent) {
  const {project,attempt,parentId,selected,holdout,review} = selection;
  const {parent} = reviewDiffs(selection);
  const [decision] = decisionStatus(selection);
  const quality = project.quality;
  const diagnostics = record(attempt?.diagnostics ?? attempt?.proposalEvidence?.failureGuidance);
  const errorsPresent = subject => Object.values(record(subject?.error)).some(finite);
  const facts = [
    ["父版本",versionLabel(parentId)],
    ["结构差异（增 / 改 / 删）",diffCounts(parent)],
    ["开发画质",developmentStatus(selected)],
    ["开发样本",pairText(quality?.developmentPairs,quality?.sampleUnit)],
    ["开发误差（均值 / P99 / 最大）",errorsPresent(selected) ? measurementText(selected.error) : unknown],
    ["独立留出",holdoutStatus(selection)],
    ["留出样本",holdout ? pairText(holdout.pairs,holdout.sampleUnit || quality?.sampleUnit) : unknown],
    ["留出误差（均值 / P99 / 最大）",errorsPresent(holdout) ? measurementText(holdout.error) : unknown],
    ["失败诊断",!attempt?.passes ? [attempt?.reason,diagnostics.code,diagnostics.stage].filter(Boolean).join(" · ") || unknown : null],
    ["实验处置",decision],
    ["实际面积","未提供"]
  ].filter(([,value]) => value !== null).map(([label,value]) => ({label,value}));
  const components = Object.entries(record(attempt?.resources)).filter(([key,value]) => finite(value) && ["logic","memory","routing","traffic"].includes(key))
    .map(([key,value]) => ({label:metricNames[key],value:fmt(value,0)}));
  return [evolutionFacts("候选证据",facts),evolutionFacts("开发资源分项",components),evolutionFacts("提议理由",intent)];
}

function renderEvolution() {
  const fullGraph = state.group.evolution;
  evolutionFocus.clear();
  if (!fullGraph) {
    write("evolution-caption", "当前策略组暂无已导出的演化关系。");
    put("evolution-legend");
    put("evolution-canvas", note("使用新版工作台导出实验后即可查看方案演化图。"));
    put("evolution-detail");
    write("evolution-meta", "");
    return;
  }
  const fullLayout = evolutionLayout(fullGraph);
  const visibleColumns = fullLayout.columns.slice(0, state.stage ?? fullLayout.columns.length);
  const visible = new Set(visibleColumns.flat().map(node => node.id));
  const graph = {
    nodes:fullGraph.nodes.filter(node => visible.has(node.id)),
    edges:fullGraph.edges.filter(edge => visible.has(edge.source) && visible.has(edge.target))
  };
  const selected = graph.nodes.find(node => node.id === state.evolutionNode) ||
    graph.nodes.find(node => node.kind === "attempt" && (node.attemptId ?? node.id) === state.attempt?.id) ||
    graph.nodes.find(node => node.kind === "baseline") || graph.nodes[0];
  const {columns,position,width,height} = evolutionLayout(graph);
  const plotted = {...graph, edges:graph.edges.filter(edge => edge.kind !== "feedback" || state.feedback && typeof edge.evidence === "string" && edge.evidence.trim())};
  const {ancestors,related,strong} = evolutionSelection(plotted,selected.id);
  const links = new Set(fullGraph.edges.filter(edge => edge.kind !== "feedback" || typeof edge.evidence === "string" && edge.evidence.trim()).map(edge => edge.kind));
  write("evolution-caption", armLabel(state.group) + " · 每列为同一轮候选或一个验收事件。");
  const legend = Object.entries(evolutionEdges).filter(([kind]) => links.has(kind)).map(([kind,label]) => {
    const item = element("span", label, "relation-key " + kind);
    return item;
  });
  const locate = element("button", "定位所选", "evolution-locate");
  locate.type = "button";
  locate.onclick = () => {
    const button = evolutionFocus.get(selected.id);
    button?.scrollIntoView({block:"nearest",inline:"center"});
    button?.focus({preventScroll:true});
  };
  const replayLabel = element("label","图显示到","evolution-switch");
  const replay = element("select");
  const replayOptions = [["", "全部阶段"], ...fullLayout.columns.map((nodes,index) => [index+1,evolutionColumn(nodes)])];
  for (const [value, label] of replayOptions) {
    const option = element("option",label);
    option.value = value;
    replay.append(option);
  }
  replay.value = state.stage ?? "";
  replay.onchange = () => {
    state.stage = replay.value ? Number(replay.value) : null;
    const allowed = fullLayout.columns.slice(0,state.stage ?? fullLayout.columns.length).flat();
    const current = allowed.find(node => node.id === selected.id);
    const fallback = fullLayout.columns[(state.stage ?? fullLayout.columns.length)-1][0];
    selectEvolution(current || fallback);
    byId("evolution-legend").querySelector("select")?.focus({preventScroll:true});
  };
  replayLabel.append(replay);
  const feedbackLabel = element("label",null,"evolution-switch");
  const feedback = element("input");
  feedback.type = "checkbox";
  feedback.checked = state.feedback;
  feedback.onchange = () => {
    state.feedback = feedback.checked;
    renderEvolution();
    byId("evolution-legend").querySelector("input")?.focus({preventScroll:true});
  };
  feedbackLabel.append(feedback, document.createTextNode("显示规划参考"));
  put("evolution-legend", ...legend, replayLabel, ...(links.has("feedback") ? [feedbackLabel] : []), locate);
  const plot = element("div", null, "evolution-plot");
  plot.style.width = width+"px";
  plot.style.height = height+"px";
  const svg = graphic("svg",{width,height,viewBox:`0 0 ${width} ${height}`,"aria-hidden":"true"});
  const defs = graphic("defs");
  for (const kind of Object.keys(evolutionEdges)) {
    for (const mode of ["base","active"]) {
      const marker = graphic("marker",{id:`evo-${kind}-${mode}`,viewBox:"0 0 8 8",refX:7,refY:4,markerWidth:6,markerHeight:6,orient:"auto"});
      marker.append(graphic("path",{d:"M0 0 8 4 0 8Z",class:`evolution-tip ${kind} ${mode}`}));
      defs.append(marker);
    }
  }
  svg.append(defs);
  const edgeLayer = graphic("g");
  [...plotted.edges].sort((a,b) => Number(strong.has(a))-Number(strong.has(b))).forEach((edge,index) => {
    const active = strong.has(edge);
    const path = graphic("path",{
      d:evolutionPath(position.get(edge.source),position.get(edge.target),index,height,edge.kind === "feedback"),
      class:`evolution-edge ${edge.kind}${active ? " active" : ""}`,
      "marker-end":`url(#evo-${edge.kind}-${active ? "active" : "base"})`
    });
    path.append(graphic("title",{},edge.label || evolutionEdges[edge.kind]));
    edgeLayer.append(path);
  });
  svg.append(edgeLayer);
  plot.append(svg);
  for (const nodes of columns) {
    const column = element("div",evolutionColumn(nodes),"evolution-column");
    column.style.left = position.get(nodes[0].id).x+"px";
    plot.append(column);
    for (const node of nodes) {
      const {x,y,w,h} = position.get(node.id);
      const [label,tone] = processStatus(node);
      const card = element("button", null, "evolution-node " + tone);
      card.type = "button";
      card.style.left = x+"px";
      card.style.top = y+"px";
      card.style.width = w+"px";
      card.style.height = h+"px";
      if (ancestors.has(node.id)) card.classList.add("ancestor");
      else if (related.has(node.id)) card.classList.add("related");
      card.setAttribute("aria-pressed",node.id === selected.id);
      const title = node.kind === "attempt" ? node.id : processTitle(node);
      card.setAttribute("aria-label",[title,title !== node.id ? node.id : null,node.kind === "attempt" ? candidateTitle(node,state.group.attempts.find(item => item.id === node.id)) : null,label].filter(Boolean).join(" · "));
      card.title = card.getAttribute("aria-label");
      const heading = element("span",null,"evolution-card-heading");
      heading.append(element("strong",title),pill(label,tone));
      card.append(heading);
      const shortTitle = node.kind === "attempt" ? candidateTitle(node, state.group.attempts.find(item => item.id === (node.attemptId ?? node.id))) : null;
      if (shortTitle) card.append(element("span",shortTitle,"evolution-card-summary" + (node.shortQualifier ? " qualified" : "")));
      if (node.kind === "attempt") {
        const entry = state.group.attempts.find(item => item.id === (node.attemptId ?? node.id));
        const selection = {attempt:entry,processNode:node,parentId:actualParent(entry,state.group),review:record(entry?.review)};
        const qualifier = entry ? reviewSubtitle(selection) : null;
        if (qualifier) card.append(element("span",qualifier,"evolution-card-qualifier"));
      }
      card.onclick = () => selectEvolution(node,true);
      evolutionFocus.set(node.id,card);
      plot.append(card);
    }
  }
  put("evolution-canvas",plot);
  const shown = plotted.edges.length;
  const hidden = graph.edges.length-shown;
  write("evolution-meta", graph.nodes.length + " 个节点 · " + shown + " 条关系" +
    (hidden ? " · 已隐藏 " + hidden + " 条反馈" : "") + " · 可横向滚动");
  renderEvolutionDetail(selected,graph);
}

function evolutionFacts(label, facts) {
  if (!array(facts).length) return null;
  const section = element("section",null,"evolution-facts");
  const list = element("dl");
  for (const item of facts) {
    if (typeof item?.label !== "string" || !["string","number","boolean"].includes(typeof item.value)) continue;
    const row = element("div");
    row.append(element("dt",item.label),element("dd",finite(item.value) ? fmt(item.value,4) : String(item.value)));
    list.append(row);
  }
  if (!list.childElementCount) return null;
  section.append(element("h4",label),list);
  return section;
}

function renderEvolutionDetail(node,graph) {
  const [label,tone] = processStatus(node);
  const top = element("div",null,"evolution-detail-top");
  top.append(element("span",evolutionKinds[node.kind],"detail-kicker"),pill(label,tone));
  const title = node.kind === "attempt" ? candidateTitle(node, state.attempt) : processTitle(node);
  const id = title !== node.id ? element("code",node.id) : null;
  const summary = element("p",node.kind === "attempt" ? reviewSubtitle(reviewSelection()) : node.kind === "audit" ? state.group.audit?.reason : null,"evolution-summary");
  const evidence = array(node.evidence);
  const intent = array(node.intent).concat(evidence.filter(item => ["规划实验意图","提交假设"].includes(item?.label)));
  const recorded = evidence.filter(item => !intent.includes(item) && !["MAE","P99","MAX","最终保留","验收样本数"].includes(item?.label));
  const changes = evolutionFacts("实验事件记录",array(node.details).filter(item => !/评分|代理分/.test(item?.label || "")));
  const measurements = evolutionFacts("评测证据",recorded);
  const facts = node.kind === "attempt" ? evaluationFacts(reviewSelection(),intent) : [measurements,changes];
  const links = element("div",null,"evolution-relations");
  const linkDisclosure = element("details",null,"evolution-link-disclosure");
  const nodes = new Map(graph.nodes.map(item => [item.id,item]));
  for (const edge of graph.edges) {
    const outgoing = edge.source === node.id;
    if (!outgoing && edge.target !== node.id) continue;
    if (edge.kind === "feedback" && (typeof edge.evidence !== "string" || !edge.evidence.trim())) continue;
    const endpoint = nodes.get(outgoing ? edge.target : edge.source);
    const button = element("button", (outgoing ? "→ " : "← ") + processTitle(endpoint) + " · " + (edge.label || evolutionEdges[edge.kind]));
    button.type = "button";
    button.onclick = () => {
      selectEvolution(endpoint,true);
      evolutionFocus.get(endpoint.id)?.scrollIntoView({block:"nearest",inline:"nearest"});
    };
    const item = element("div");
    item.append(button);
    if (typeof edge.evidence === "string" && edge.evidence) item.append(element("p",edge.evidence));
    links.append(item);
  }
  if (links.childElementCount) linkDisclosure.append(element("summary","关联与依据 · " + links.childElementCount),links);
  const evidenceNav = element("nav",null,"evolution-evidence-nav");
  const eventFacts = node.kind === "audit" ? evolutionFacts("留出记录",[
    {label:"锁定版本",value:versionLabel(state.group.locked)},
    {label:"验收样本",value:pairText(state.group.audit?.pairs,state.group.audit?.sampleUnit || state.project.quality?.sampleUnit)},
    {label:"处置",value:state.group.retained ? "本次实验保留 " + versionLabel(state.group.retained) : unknown}
  ]) : node.kind === "lock" ? evolutionFacts("锁定记录",[{label:"待验收版本",value:versionLabel(state.group.locked)}]) :
    node.kind === "retained" ? evolutionFacts("实验证据",[{label:"本次实验保留",value:versionLabel(state.group.retained)}]) : null;
  evidenceNav.setAttribute("aria-label","所选方案对应视图");
  for (const [target,name] of [["#algorithm","算法 DAG"],["#resources","面积分项"],["#quality","画质"]]) {
    const link = element("a",name);
    link.href = target;
    evidenceNav.append(link);
  }
  put("evolution-detail",...[top,element("h3",title),id,summary,evidenceNav,linkDisclosure.childElementCount ? linkDisclosure : null,eventFacts,...facts].filter(Boolean));
}

const autonomyStates = {
  prepared:["已冻结启动授权","info"], running:["自主优化运行中","info"],
  blocked:["流程阻断","warn"], delivered:["交付包已生成","good"]
};
const autonomyRoutes = {
  anchor:"建立或推进精确路径",repair_quality:"修复画质门槛",repair_structure:"修复图结构",
  pivot:"切换实现路径",innovate:"探索新机制",converge:"收敛到可验证改动"
};
const autonomyReasons = {
  no_lower_cost_exact_anchor:"此前没有降成本且在开发样本上逐位一致的候选",
  low_cost_narrow_gate_failure:"有较低代理成本的候选，仅少量开发画质门槛未满足",
  joint_response_loss:"多项开发探针共同失去响应，可检验是否存在共因",
  parameter_binding_test:"融合路径疑似丢失核参数绑定，可用单变量实验检验",
  localized_structure_failure:"已有结构失败可定位到局部",
  repeated_development_gate:"开发数据重复触发同一画质门槛",
  recent_wasted_slots:"近期出现重复或无效提交",
  last_available_batch:"这是预算内最后一轮，优先验证已有路径",
  thin_quality_margin:"已有候选的开发画质余量较窄",
  unexplored_output_mechanism:"还有未探索的活跃输出机制",
  protect_sample_exact_frontier:"保护已在开发样本上逐位一致的候选"
};
const autonomyBlocks = {
  provider_retries_exhausted:"已用尽本轮提案调用重试",
  provider_changed:"提供方与启动时冻结的记录不一致",
  workflow_failed:"冻结工作流执行失败",
  delivery_conflict:"已有交付与本次冻结记录冲突",
  interrupted:"流程中断",
  guidance_changed:"规划器实现与启动时记录不一致",provider_unavailable:"无法连接启动时指定的提案提供方",
  offline_provider_required:"研究模式只允许本地命令、本机回环或使用私有 IP 的内网 HTTPS 网关",
  request_changed:"本轮请求与已冻结记录不一致",delivery_invalid:"交付包校验不通过"
};
const autonomyStrategies = {
  direct:"直接提案",released:"闭环策略", "planner-b":"规划器 B","planner-c":"规划器 C",autonomous:"自主闭环",research:"算法研究"
};
const autonomyEvents = {
  prepared:"冻结启动授权",started:"启动自动优化",provider_attempt:"发起提案调用",provider_result:"提案调用返回",
  round_completed:"完成开发评测",locking:"按规则锁定候选",auditing:"执行独立留出",
  delivering:"生成实验交付包",delivered:"交付包已生成",blocked:"流程阻断"
};
const autonomyMeasurements = {
  mae:"平均绝对误差",p99:"P99",max:"最大绝对误差",
  all_vs_original_mae:"全体像素平均绝对误差",pixel_vs_original_p99:"像素误差 P99",pixel_vs_original_max:"像素最大误差",
  scene_vs_original_mae:"分场景平均绝对误差",clean_scene_mae_regression:"干净参考场景误差回归",
  static_region_mae_regression:"静态区域误差回归",motion_region_mae_regression:"运动区域误差回归",
  motion_ghost_regression:"拖影误差回归",read_noise_rmse_vs_input_ratio:"读噪相对输入 RMSE 比值",
  output_max_delta:"输出最大变化",probe_max_error:"探针最大误差",static_min_response:"静态响应下限",motion_max_retention:"运动残留上限",
  clean_static_mae_regression:"干净参考静态误差回归",clean_motion_mae_regression:"干净参考运动误差回归",static_reference_min_response:"静态参考响应下限",
  moving_patch_min_low_response:"低运动局部响应下限",moving_patch_max_retention:"运动残留上限",
  flash_max_response:"闪光响应上限",coarse_intervention_min_changed_pixels:"粗层干预的最少变化像素"
};
const autonomyProbes = {
  flat_same:"相同平场",flat_mild_reference:"参考帧轻微偏离",motion_low:"低运动",motion_high:"高运动",
  flash:"闪光",edge_static:"静态边缘",edge_shifted:"平移边缘",ramp_opposite:"反向渐变",
  texture_static:"静态纹理",texture_mild_reference:"纹理参考轻微偏离",border_and_impulse:"边界与脉冲"
};

function autonomyLabel(map,key) {
  return typeof key === "string" && Object.hasOwn(map,key) ? map[key] : null;
}

function autoCount(value) {
  return Number.isSafeInteger(value) && value >= 0 ? value : null;
}

function autonomySnapshot(project) {
  const data = record(project.autonomy);
  return data.version === 1 && (autonomyLabel(autonomyStates,data.execution) || data.card) ? data : null;
}

function autoAction(data,events) {
  const last = events.at(-1);
  if (data.execution === "blocked") return autonomyLabel(autonomyBlocks,data.reason) || "阻断原因未提供";
  if (data.execution === "delivered") return "查看锁定版本、独立留出与保留记录";
  if (data.execution === "prepared") return "等待任务启动";
  if (data.execution !== "running") return "下一步未提供";
  return (last && ({
    provider_attempt:"等待本轮提案",
    provider_result:last.disposition === "transport_error" ? "按冻结规则重试或阻断" : "编译并进行开发评测",
    round_completed:"按开发结果和剩余预算自动安排下一轮或锁定",
    locking:"按锁定版本启动独立留出",
    auditing:"按留出结果保留方案或回退",
    delivering:"等待实验交付包写入"
  })[last.kind]) || "推进下一项已授权操作";
}

function autoLimits(card) {
  const budget = record(card.budget);
  const rounds = autoCount(budget.rounds);
  const perRound = autoCount(budget.batch);
  const quality = record(card.quality);
  const thresholds = record(quality.thresholds);
  const hasCore = errors.some(([key]) => finite(thresholds[key]));
  const boundaries = record(card.boundaries);
  const rules = record(card.rules);
  const providers = {local:"本地命令", "openai-compatible":"OpenAI 兼容提供方"};
  const units = {"adapter-cost-proxy":"适配器资源代理",weighted_llvm_ir_proxy:"加权 LLVM IR 代理",matf_arch_llvm_schedule_proxy_v1:"MATF 调度资源代理"};
  const retries = autoCount(rules.providerAttemptsPerRound);
  const frozenIq = record(card.iq);
  const interfaceSpec = record(card.interface);
  const iqValues = [
    autoCount(frozenIq.input_bits) ? "输入 " + frozenIq.input_bits + " bit" : null,
    autoCount(frozenIq.black_level) != null ? "黑电平 " + frozenIq.black_level : null,
    autoCount(frozenIq.gain_numerator) != null && autoCount(frozenIq.gain_denominator) ?
      "增益 " + frozenIq.gain_numerator + "/" + frozenIq.gain_denominator : null
  ].filter(Boolean).join(" · ");
  const io = [
    autoCount(interfaceSpec.inputs) ? interfaceSpec.inputs + " 路输入" : null,
    autoCount(interfaceSpec.inputBits) ? "输入 " + interfaceSpec.inputBits + " bit" : null,
    autoCount(interfaceSpec.outputBits) ? "输出 " + interfaceSpec.outputBits + " bit" : null
  ].filter(Boolean).join(" · ");
  const sizes = record(card.resourceResolution);
  const resolution = autoCount(sizes.width) && autoCount(sizes.height) ?
    fmt(sizes.width,0) + " × " + fmt(sizes.height,0) : null;
  const development = record(card.development);
  const unit = autonomyLabel({frame_pairs:"对帧",samples:"个样本"},development.unit);
  const layers = array(card.allowedLevels).filter(value => autoCount(value) !== null).map(value => "L" + value);
  const parameters = array(card.kernelParameters).filter(item =>
    autoCount(item?.level) !== null && Number.isSafeInteger(item?.t)).map(item => "L" + item.level + " · t = " + item.t);
  const factRows = [
    ["试验方式",autonomyLabel({single:"单策略",comparison:"等预算配对"},card.mode)],
    ["提案提供方",autonomyLabel(providers,card.provider)],
    ["评估单位",autonomyLabel(units,card.costUnit)],
    ...(resolution ? [["资源评估规格",resolution]] : []),
    ["可提案范围",autonomyLabel({"matf-native-graph":"MATF 原生算法图","adapter-native-graph":"适配器原生算法图"},card.candidateScope)],
    ...(io ? [["冻结接口",io]] : []),
    ...(layers.length ? [["可用尺度",layers.join("、")]] : []),
    ...(parameters.length ? [["原版核参数 t",parameters.join(" / ")]] : []),
    ["每组预算",rounds != null && perRound != null ? rounds + " 轮 × " + perRound + " 槽" : null],
    ["锁定规则",autonomyLabel({cheapest:"开发达标中代理成本最低","exact-preferred":"优先开发样本逐位一致"},card.selection)],
    ["质量阈值",hasCore ? errors.map(([key,label]) => label + " " + fmt(thresholds[key],4)).join(" / ") : null],
    ...(autoCount(development.sampleCount) ? [["开发集范围",pairText(development.sampleCount,unit)]] : []),
    ["IQ 与质量资产",card.assets?.iq === true && card.assets?.quality === true ? ["已冻结",iqValues].filter(Boolean).join(" · ") : null],
    ["提供方可见",boundaries.development === "development-evidence" ?
      "开发证据" + (boundaries.modelMayReceiveCandidateSource === true ? "及授权候选源码" : boundaries.modelMayReceiveCandidateSource === false ? "，候选源码受限" : "，源码授权未提供") : null],
    ["独立留出",boundaries.holdout === "never-sent" ? "不发送给提案提供方" : null],
    ["后续处置",rules.retention === "verify-or-original" ? "验收满足规则则保留，否则回退原版" : null],
    ["调用与恢复",[retries ? "每轮最多 " + retries + " 次调用" : null,rules.restart === "resume-frozen" ? "按冻结边界恢复" : null].filter(Boolean).join(" · ")]
  ];
  const gates = array(quality.numericRules).filter(item => finite(item?.value) &&
    autonomyLabel(autonomyMeasurements,item.key) && !["mae","p99","max"].includes(item.key));
  const content = [factSheet(factRows)];
  if (gates.length) content.push(disclosure("查看冻结的分项画质约束",factSheet(gates.map(gate =>
    [autonomyMeasurements[gate.key],(gate.direction === "min" ? "≥ " : gate.direction === "max" ? "≤ " : "") + fmt(gate.value,4)]))));
  return content;
}

function autoCandidateLink(id, group = state.group) {
  const valid = id === "original" || group.attempts.some(item => item.id === id);
  if (!valid) return document.createTextNode(unknown);
  const control = element("button",versionLabel(id),"auto-candidate-link");
  control.type = "button";
  control.onclick = () => {
    if (group !== state.group) useGroup(group.id);
    useAttempt(id);
    byId("candidate-review").scrollIntoView({block:"start"});
  };
  return control;
}

function autoEvidenceRow(id,group) {
  const baseline = id === "original";
  const attempt = baseline ? state.project.baseline : group.attempts.find(item => item.id === id);
  if (!attempt) return null;
  const body = element("div",null,"auto-evidence-row");
  const parts = [
    baseline ? "开发基线" : developmentStatus(attempt),
    !baseline && actualParent(attempt,group) ? "实际父图 " + versionLabel(actualParent(attempt,group)) : null,
    finite(attempt.cost) ? "资源代理 " + fmt(attempt.cost,0) : null,
    Object.values(record(attempt.error)).some(finite) ? "误差（MAE / P99 / 最大）" + measurementText(attempt.error) : null,
  ];
  const failure = array(attempt.gates)[0];
  if (failure) {
    const metric = autonomyLabel(autonomyMeasurements,failure.measure);
    if (metric) parts.push(metric + " " + fmt(failure.observed,4) + "／阈值 " + fmt(failure.limit,4));
  }
  body.append(autoCandidateLink(id,group),element("span",parts.filter(Boolean).join(" · ")));
  return body;
}

function autoRound(group,round,events,expanded) {
  const planned = events.filter(event => autonomyLabel(autonomyRoutes,event.decision?.mode)).at(-1)?.decision;
  const responses = events.filter(event => event.kind === "provider_result");
  const final = events.some(event => event.kind === "round_completed");
  const submissions = group.attempts.filter(item => item.round === round);
  const passing = submissions.filter(item => item.passes === true).length;
  const summary = final ? ("开发评测结束 · " + submissions.length + " 个槽位 / " + passing + " 个画质达标") :
    responses.at(-1)?.disposition === "transport_error" ? "提案调用失败" : "本轮执行中";
  const node = element("details",null,"auto-round");
  node.dataset.round = round;
  node.open = expanded;
  const head = element("summary");
  head.append(element("strong","第 " + round + " 轮"),element("span",autonomyLabel(autonomyRoutes,planned?.mode) || (group.strategy === "direct" ? "直接提案" : "路线未提供")),element("small",summary));
  node.append(head);
  const detail = element("div",null,"auto-round-detail");
  if (planned) {
    const why = array(planned.reasons).map(code => autonomyLabel(autonomyReasons,code)).filter(Boolean);
    detail.append(factSheet([
      ["决策原因",why.length ? why.join("。") : null],
      ["规划参考",planned.reference ? autoCandidateLink(planned.reference,group) : null]
    ]));
    const refs = [...new Set([...array(planned.evidence),planned.reference].filter(Boolean))];
    const evidence = refs.map(id => autoEvidenceRow(id,group)).filter(Boolean);
    if (evidence.length) detail.append(element("h4","作出决策前的开发证据"),...evidence);
    const front = record(planned.frontier);
    const verified = [["当前精确参照",front.exact_anchor],["开发最低合格成本候选",front.lowest_cost_pass],["当时的锁定建议",front.lock_candidate]];
    const frontRows = verified.filter(([,id]) => id).map(([label,id]) => [label,autoCandidateLink(id,group)]);
    if (frontRows.length) detail.append(factSheet(frontRows));
    const slots = array(planned.slots).filter(slot => autoCount(slot?.slot) && autonomyLabel(autonomyRoutes,slot.mode));
    const slotFacts = slots.map(slot => {
      const cited = array(slot.gates).filter(gate => finite(gate?.observed) && finite(gate.limit) && autonomyLabel(autonomyMeasurements,gate.metric));
      const gateText = cited.map(gate => {
        const scope = autonomyLabel(autonomyProbes,gate.probe) || autonomyLabel(sceneLabels,gate.scope) || (gate.scope === "probe" ? "探针" : null);
        const rule = gate.direction === "min" ? "≥ " : gate.direction === "max" ? "≤ " : "";
        const slack = finite(gate.margin) ? "，余量 " + fmt(gate.margin,4) : "";
        return (scope ? scope + " · " : "") + autonomyMeasurements[gate.metric] + " " + fmt(gate.observed,4) + "（门槛 " + rule + fmt(gate.limit,4) + slack + "）";
      }).join("、");
      const description = [
        autonomyRoutes[slot.mode], autonomyLabel(metricNames,slot.focus),
        slot.reference && "参考 " + versionLabel(slot.reference),
        gateText && "开发门槛 " + gateText
      ].filter(Boolean).join(" · ");
      return ["规划槽 " + slot.slot,description];
    });
    if (slotFacts.length) detail.append(disclosure("查看逐槽规划及引用门槛",factSheet(slotFacts)));
  }
  if (submissions.length) detail.append(element("h4","本轮实际提交与评测"),...submissions.map(item => autoEvidenceRow(item.id,group)).filter(Boolean));
  const durations = responses.map(event => event.durationMs).filter(value => finite(value) && value >= 0);
  if (durations.length) detail.append(element("p","记录的提案调用耗时合计 " + fmt(durations.reduce((sum,value) => sum + value,0),0) + " ms","review-provenance"));
  if (!detail.childElementCount) detail.append(note("本轮没有已导出的结构化路线或开发结果。"));
  node.append(detail);
  return node;
}

function renderAutonomy() {
  const {project,group} = state;
  const panel = byId("autonomy");
  const data = autonomySnapshot(project);
  panel.hidden = !data;
  byId("autonomy-link").hidden = !data;
  if (!data) {
    put("autonomy-body");
    return;
  }
  const [title,tone] = autonomyLabel(autonomyStates,data.execution) || ["执行状态未提供",""];
  const card = record(data.card);
  const events = array(data.events).filter(event => autonomyLabel(autonomyEvents,event?.kind));
  const budget = record(card.budget);
  const total = autoCount(budget.totalSlots);
  const used = project.groups.reduce((sum,item) => sum + item.attempts.length,0);
  const dispatched = events.filter(event => event.kind === "provider_attempt").length;
  const audit = group.audit;
  const terminal = element("div",null,"auto-run-result");
  terminal.append(factSheet([
    ["当前策略",autonomyLabel(autonomyStrategies,array(card.groups).find(row => row?.id === group.id)?.strategy) || autonomyLabel(autonomyStrategies,group.strategy)],
    ["锁定版本",group.locked ? autoCandidateLink(group.locked) : null],
    ["独立留出",group.locked ? holdoutStatus({group,id:group.locked,holdout:audit}) : "待锁定"],
    ["已测留出样本",audit?.pairs != null ? pairText(audit.pairs,audit.sampleUnit || project.quality?.sampleUnit) : null],
    ["实验保留",group.retained ? autoCandidateLink(group.retained) : null]
  ]));
  const summary = element("div",null,"auto-run-summary");
  const heading = element("div",null,"auto-run-status");
  heading.setAttribute("role","status");
  const smoke = project.intent === "smoke" || card.intent === "smoke";
  heading.append(stageTag(title,tone),element("p",autoAction(data,events)));
  if (smoke) heading.append(element("small","脚本流程验收 · 使用预写提案"));
  const counts = element("div",null,"auto-run-budget");
  counts.append(element("strong",total !== null ? fmt(used,0) + " / " + fmt(total,0) + " 个候选槽" : fmt(used,0) + " 个已记录候选槽"));
  if (total !== null && total >= used && total > 0) {
    const progress = element("progress");
    progress.max = total;
    progress.value = used;
    progress.setAttribute("aria-label","候选槽位消耗");
    counts.append(progress,element("small","剩余 " + fmt(total-used,0) + " 个槽 · 含失败尝试"));
  } else counts.append(element("small","剩余槽位未提供"));
  const calls = element("div",null,"auto-run-calls");
  calls.append(element("strong",events.length ? "提案调用 " + fmt(dispatched,0) + " 次" : "提案调用未提供"),
    element("small","调用与候选槽位独立计数"));
  summary.append(heading,counts,calls);

  const milestones = element("ol",null,"auto-run-stages");
  milestones.setAttribute("aria-label","自主流程进度");
  const completedPhases = new Set(events.map(event => event.phase));
  const currentPhase = events.at(-1)?.phase;
  for (const [phase,label] of [["prepare","冻结"],["search","开发评测"],["lock","锁定"],["audit","独立留出"],["delivery","交付"]]) {
    const seen = completedPhases.has(phase);
    const current = phase === currentPhase && data.execution !== "delivered";
    const item = element("li",null,"auto-run-stage");
    item.append(element("span",label),element("small",current ? data.execution === "blocked" ? "阻断" : data.execution === "prepared" ? "已记录" : "当前阶段" : seen ? "已记录" : "待执行"));
    if (current) item.setAttribute("aria-current","step");
    milestones.append(item);
  }

  const columns = element("div",null,"auto-run-columns");
  const frozen = element("section",null,"auto-run-frozen");
  frozen.append(element("h3","启动前的冻结边界"),element("p","启动后按冻结规则执行，流程内没有人工签核步骤。","review-provenance"));
  if (data.card) frozen.append(...autoLimits(card));
  else frozen.append(note("启动任务卡未提供。"));

  const history = element("section",null,"auto-run-history");
  history.append(element("h3","逐轮决策与结果"));
  const groupTotal = autoCount(budget.rounds) * autoCount(budget.batch);
  if (groupTotal > 0 && group.attempts.length <= groupTotal) {
    history.append(element("p",armLabel(group) + " · 已用 " + group.attempts.length + " / " + groupTotal + " 个候选槽","review-provenance"));
  }
  const byRound = new Map();
  for (const event of events) {
    if (event.group !== group.id || !autoCount(event.round)) continue;
    if (!byRound.has(event.round)) byRound.set(event.round,[]);
    byRound.get(event.round).push(event);
  }
  const selected = [project.id,group.id].join("/");
  const prior = panel.dataset.selection === selected ? new Map([...panel.querySelectorAll(".auto-round")].map(item => [Number(item.dataset.round),item.open])) : new Map();
  panel.dataset.selection = selected;
  const rounds = [...byRound.keys()].sort((a,b)=>b-a);
  if (!rounds.length) history.append(note("当前组尚无逐轮记录。"));
  else history.append(...rounds.map((round,index) => autoRound(group,round,byRound.get(round),prior.get(round) ?? index === 0)));
  if (data.execution === "delivered" || data.execution === "blocked" || group.locked || audit) history.append(terminal);
  columns.append(frozen,history);
  put("autonomy-body",summary,milestones,columns);
}

const watch = {enabled:false, paused:false, timer:null, request:null, etag:null};

function refreshDataset(payload) {
  const next = validate(payload);
  const {project,group,attempt} = state;
  const sameCase = next.cases.find(item => item.id === project.id);
  const sameGroup = sameCase?.groups.find(item => item.id === group.id);
  const scroll = ["evolution-canvas","evolution-detail","node-detail"].map(id => {
    const item = byId(id);
    return [item,item.scrollLeft,item.scrollTop];
  });
  const view = {x:window.scrollX, y:window.scrollY, cameras:graphViews.map(item => ({...item.camera,pointer:null}))};
  const evolutionFocusId = [...evolutionFocus].find(([,button]) => button === document.activeElement)?.[0];
  dataset = next;
  if (!sameGroup) {
    setCaseOptions(sameCase?.id || next.defaultCase || next.cases[0].id);
    useCase(sameCase?.id || next.defaultCase, next.defaultGroup);
  } else {
    state.project = sameCase;
    state.group = sameGroup;
    state.attempt = attempt ? sameGroup.attempts.find(item => item.id === attempt.id) || preferredAttempt(sameGroup) : null;
    if (!state.attempt) state.mode = "original";
    if (!locked() || !state.group.audit) state.split = "development";
    if (!array(sameGroup.evolution?.nodes).some(node => node.id === state.evolutionNode)) state.evolutionNode = null;
    if (state.stage != null) {
      const count = sameGroup.evolution ? evolutionLayout(sameGroup.evolution).columns.length : 0;
      state.stage = count ? Math.min(state.stage,count) : null;
    }
    setCaseOptions(state.project.id);
    setGroupOptions(state.group.id);
    setAttemptOptions(state.attempt?.id,state.filter);
    render();
    graphViews.forEach((item,index) => { Object.assign(item.camera,view.cameras[index]); updateCamera(item); });
  }
  for (const [item,left,top] of scroll) {
    item.scrollLeft = left;
    item.scrollTop = top;
  }
  if (evolutionFocusId) evolutionFocus.get(evolutionFocusId)?.focus({preventScroll:true});
  window.scrollTo({left:view.x,top:view.y,behavior:"instant"});
}

function watchStatus(status) {
  write("watch-status",status);
}

function activeWatchStatus() {
  const execution = autonomySnapshot(state.project)?.execution;
  if (execution === "blocked") return "实时追踪 · 流程阻断";
  if (execution === "delivered") return "实时追踪 · 交付包已生成";
  return watch.complete ? "实时追踪 · 已有验收结果" : "实时追踪中";
}

function scheduleWatch() {
  if (watch.enabled && !watch.paused) watch.timer = setTimeout(pollWatch,2000);
}

async function pollWatch() {
  watch.timer = null;
  const request = new AbortController();
  watch.request = request;
  const deadline = setTimeout(() => request.abort(),7000);
  try {
    const headers = watch.etag ? {"If-None-Match":watch.etag} : {};
    const response = await fetch("/snapshot.json",{headers,cache:"no-store",redirect:"error",credentials:"omit",signal:request.signal});
    if (watch.request !== request) return;
    if (response.status !== 304) {
      if (!response.ok) throw new Error("快照暂不可读");
      const payload = await response.json();
      if (watch.request !== request) return;
      refreshDataset(payload);
      watch.etag = response.headers.get("ETag");
      watch.complete = payload.complete ?? Boolean(state.group.audit);
    }
    watchStatus(activeWatchStatus());
  } catch {
    if (watch.request === request) watchStatus("连接中断 · 正在重试");
  } finally {
    clearTimeout(deadline);
    if (watch.request === request) {
      watch.request = null;
      scheduleWatch();
    }
  }
}

function pauseWatch() {
  watch.paused = true;
  clearTimeout(watch.timer);
  watch.timer = null;
  const request = watch.request;
  watch.request = null;
  request?.abort();
}

function startWatch(complete) {
  watch.enabled = true;
  watch.complete = complete === true;
  byId("watch").hidden = false;
  byId("watch-toggle").onclick = () => {
    const control = byId("watch-toggle");
    if (watch.paused) {
      watch.paused = false;
      control.textContent = "暂停";
      watchStatus("正在连接");
      pollWatch();
    } else {
      pauseWatch();
      control.textContent = "恢复";
      watchStatus("追踪已暂停");
    }
  };
  watchStatus(activeWatchStatus());
  scheduleWatch();
}

function stopWatchForImport() {
  pauseWatch();
  watch.enabled = false;
  byId("watch-toggle").hidden = true;
  watchStatus("已导入 · 实时追踪已停止");
}

function bindGraphEvents(view) {
  const {camera,canvasId} = view;
  const canvas = byId(canvasId);
  canvas.addEventListener("wheel",event => {
    if (!event.ctrlKey && !event.metaKey) return;
    event.preventDefault();
    const rect = canvas.getBoundingClientRect();
    zoom(view,event.deltaY<0?1.18:.85,event.clientX-rect.left,event.clientY-rect.top);
  },{passive:false});
  canvas.addEventListener("pointerdown",event => {
    if (event.button!==0) return;
    camera.pointer = {id:event.pointerId,x:event.clientX,y:event.clientY,moved:false};
  });
  canvas.addEventListener("pointermove",event => {
    const pointer = camera.pointer;
    if (!pointer || pointer.id!==event.pointerId) return;
    const dx = event.clientX-pointer.x;
    const dy = event.clientY-pointer.y;
    if (!pointer.moved && Math.hypot(dx,dy)<4) return;
    if (!pointer.moved) canvas.setPointerCapture(event.pointerId);
    pointer.moved = true;
    canvas.classList.add("dragging");
    camera.x += dx;
    camera.y += dy;
    pointer.x = event.clientX;
    pointer.y = event.clientY;
    updateCamera(view);
  });
  for (const eventName of ["pointerup","pointercancel","lostpointercapture","pointerleave"]) {
    canvas.addEventListener(eventName,() => { camera.pointer = null; canvas.classList.remove("dragging"); });
  }
  canvas.addEventListener("keydown",event => {
    if (event.key==="+" || event.key==="=") zoom(view,1.25);
    else if (event.key==="-") zoom(view,.8);
    else if (event.key==="0") fitGraph(view);
    else {
      const delta = {ArrowUp:[0,26],ArrowDown:[0,-26],ArrowLeft:[26,0],ArrowRight:[-26,0]}[event.key];
      if (!delta) return;
      camera.x += delta[0];
      camera.y += delta[1];
      updateCamera(view);
    }
    event.preventDefault();
  });
  new ResizeObserver(() => fitGraph(view,true)).observe(canvas);
}

function bindEvents() {
  for (const item of document.querySelectorAll("[data-icon]")) item.append(icon(item.dataset.icon));
  byId("case-select").onchange = event => useCase(event.target.value);
  byId("group-select").onchange = event => useGroup(event.target.value);
  byId("attempt-select").onchange = event => useAttempt(event.target.value);
  byId("round-filter").onchange = event => { state.filter = event.target.value; renderAttempts(); };
  byId("graph-mode").onclick = event => {
    const selected = event.target.closest("[data-mode]");
    if (selected) { state.mode = selected.dataset.mode; renderGraph(); }
  };
  byId("quality-mode").onclick = event => {
    const selected = event.target.closest("[data-split]");
    if (selected) { state.split = selected.dataset.split; renderQuality(); }
  };
  byId("zoom-in").onclick = () => visibleGraphViews().forEach(view => zoom(view,1.25));
  byId("zoom-out").onclick = () => visibleGraphViews().forEach(view => zoom(view,.8));
  byId("zoom-reset").onclick = () => visibleGraphViews().forEach(view => fitGraph(view));
  graphViews.forEach(bindGraphEvents);
  byId("import").onchange = async event => {
    const file = event.target.files[0];
    event.target.value = "";
    if (!file) return;
    const notice = byId("notice");
    notice.hidden = true;
    try {
      if (file.size > 35*1024*1024) throw new Error("JSON 文件超过工作台 35 MiB 导入上限。");
      useDataset(JSON.parse(await file.text()));
      if (watch.enabled) stopWatchForImport();
    } catch (error) {
      notice.textContent = "导入失败 · " + error.message;
      notice.hidden = false;
    }
  };
}

bindEvents();
try {
  const embedded = JSON.parse(byId("studio-data").textContent);
  const params = new URLSearchParams(location.search);
  useDataset(embedded,params.get("case"),params.get("group"));
  const anchor = document.getElementById(location.hash.slice(1));
  if (anchor?.matches("main section, #resources")) requestAnimationFrame(() => anchor.scrollIntoView({block:"start",behavior:"instant"}));
  if (embedded.live === true && location.protocol === "http:" && location.hostname === "127.0.0.1") startWatch(embedded.complete);
} catch (error) {
  byId("notice").hidden = false;
  write("notice","嵌入实验数据暂不可用。可通过「导入实验」打开工作台 JSON。");
}
