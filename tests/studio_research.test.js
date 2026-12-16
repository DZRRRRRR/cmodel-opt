"use strict";

const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const {resolve} = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const web = resolve(__dirname,"../ispopt/studio/web");
const script = readFileSync(resolve(web,"research.js"),"utf8");

class Element {
  constructor(name) {
    this.tagName = name;
    this.children = [];
    this.attributes = {};
    this.value = "";
    this.hidden = false;
  }
  set innerHTML(_) { throw new Error("Use textContent for research evidence"); }
  set textContent(value) { this.value = String(value); this.children = []; }
  get textContent() { return [this.value,...this.children.map(child => child.textContent)].join(" "); }
  get childElementCount() { return this.children.length; }
  setAttribute(name,value) { this.attributes[name] = String(value); }
  append(...items) { this.children.push(...items); }
  replaceChildren(...items) { this.value = ""; this.children = items; }
}

function fixture() {
  const nodes = new Map(["research","research-link","research-body","research-context"].map(id => [id,new Element(id)]));
  const document = {createElement: name => new Element(name), getElementById: id => nodes.get(id)};
  const context = vm.createContext({document});
  vm.runInContext(script,context);
  const {render} = vm.runInContext("StudioResearch",context);
  return {render,nodes};
}

function scenario(name = "stage1") {
  const gate = {
    measure:"probe.motion_high.output_max_delta",probe:"motion_high",scope:"probe",
    direction:"max",limit:12,before:27,after:8,status:"recovered",
    peak_positions:{before:[10,11],after:[10,11],status:"same_position"}
  };
  return {
    id:name,
    research:{
      version:1,retrospective:true,status:"observed",
      baseline:{items:[{kind:"already_separated",node:name,upstream:"stage0",source:"input",
        axes:[{axis:"x",taps:[[-1,1],[0,2],[1,1]]},{axis:"y",taps:[[-1,1],[0,2],[1,1]]}],
        rounding:{method:"right_shift",divisor:16,bias:8},intermediate_rounding:{method:"none",divisor:1,bias:0},
        rounding_witness:{alternative:"insert_early_half_up_rounding",background:0,replacement:2,
          replacement_axis_offsets:[0,1],original_result:0,alternative_result:1}}]},
      candidates:{c006:{
        parent_id:"c004",
        parent_transition:{parent_id:"c004",child_id:"c006",attribution:"compound",
          graph_change:{basis:"full_graphs",locations:[{node:"result",change:"modified",fields:["body","t"]}]},
          resource_changes:{total:{before:27309,after:27300}},
          gate_comparisons:[gate,{...gate,probe:"border_and_impulse",before:17,after:15,status:"still_failed",
            peak_positions:{before:[24,29],after:[23,30],status:"moved"}},
          {measure:"moving_patch_min_low_response",direction:"min",limit:0.5,before:0,after:null,status:"not_retested"}]},
        parameter_bindings:[{source_node:"estimator",target_node:"result",field:"t",reference_value:14,candidate_value:0,matched_contexts:4,strength:"high"}],
        next_experiment:{kind:"parameter_binding_test",node:"result",source_node:"estimator",field:"t",reference_value:14,
          rival:"other_fused_path_change",checks:[gate]},
        retest_priorities:[],
      }},
      sibling_contrasts:[{left_id:"c005",right_id:"c006",common_parent_id:"c003",controls:{
        isolated_field:{node:"result",field:"storage",before:"line",after:"inline"},unchanged_node_count:10},
        graph_change:{basis:"full_graphs",locations:[{node:"result",change:"modified",fields:["storage"]}]}}],
    },
  };
}

test("renders section through the shared selection and the standalone asset manifest", () => {
  const html = readFileSync(resolve(web,"index.html"),"utf8");
  const app = readFileSync(resolve(web,"app.js"),"utf8");
  const manifest = JSON.parse(readFileSync(resolve(web,"assets.json"),"utf8"));
  assert.match(html,/id="research-link" href="#research" hidden/);
  assert.match(html,/id="research" class="panel research" aria-labelledby="research-title" hidden/);
  assert.match(app,/StudioResearch\.render\(\{group, attempt: state\.attempt, onCandidate: openCandidateReview, quality: project\.quality\}\)/);
  assert.match(app,/function openCandidateReview\(id\) \{\s*useAttempt\(id\)/);
  assert.ok(manifest.scripts.indexOf("research.js") < manifest.scripts.indexOf("app.js"));
  assert.notEqual(manifest.scripts.indexOf("research.js"),-1);
  assert.ok(manifest.styles.includes("research.css"));
});

test("distinguishes actual parent, sibling control, probe recovery and moving peaks", () => {
  const {render,nodes} = fixture();
  render({group:scenario(),attempt:{id:"c006",parentId:"c001"}});
  const body = nodes.get("research-body").textContent;
  assert.equal(nodes.get("research").hidden,false);
  assert.equal(nodes.get("research-link").hidden,false);
  assert.match(nodes.get("research-context").textContent,/候选 c006 · 开发记录回看/);
  assert.match(body,/原版算式.*已分轴/);
  assert.match(body,/横向.*0↦2/);
  assert.match(body,/局部算术反例.*0 → 1/);
  assert.match(body,/实际父图  c004 → c006/);
  assert.doesNotMatch(body,/c001/);
  assert.match(body,/多处联动，无法单独归因/);
  assert.match(body,/恢复达标 同一峰值坐标 \(10, 11\)/);
  assert.match(body,/仍未达标 峰值位置移动 \(24, 29\) → \(23, 30\)/);
  assert.match(body,/0 → 无读数.*候选无读数/);
  assert.match(body,/可能的参数绑定损失.*estimator → result.*14 → 0/);
  assert.match(body,/下一实验 · 未测.*仅把 result 的核参数 t 设为 14/);
  assert.match(body,/观察 高运动最大误差 是否恢复达标/);
  assert.match(body,/竞争解释为同批融合中的其他算式或数据路径改动/);
  assert.match(body,/同父对照.*共同父版本 c003.*行缓存 → 内联/);
});

test("switching group or returning to original clears the earlier candidate evidence", () => {
  const {render,nodes} = fixture();
  render({group:scenario("first"),attempt:{id:"c006"}});
  const group = scenario("second");
  delete group.research.candidates.c006;
  group.research.sibling_contrasts = [];
  render({group,attempt:{id:"c006"}});
  assert.match(nodes.get("research-body").textContent,/second/);
  assert.doesNotMatch(nodes.get("research-body").textContent,/first|实际父图|同父对照/);
  render({group:scenario(),attempt:null});
  assert.match(nodes.get("research-context").textContent,/^原版/);
  assert.doesNotMatch(nodes.get("research-body").textContent,/候选对照|c006|可能的参数绑定损失/);
  render({group:{id:"legacy"},attempt:{id:"c006"}});
  assert.equal(nodes.get("research").hidden,true);
  assert.equal(nodes.get("research-link").hidden,true);
  assert.equal(nodes.get("research-body").textContent,"");
  assert.equal(nodes.get("research-context").textContent,"");
});

test("shows redacted observations without inventing values or parsing text as markup", () => {
  const {render,nodes} = fixture();
  const group = scenario("<img src=x onerror=alert(1)>");
  const item = group.research.baseline.items[0];
  item.axes = [{axis:"x",tap_count:3},{axis:"y",tap_count:3}];
  delete item.rounding;
  delete item.intermediate_rounding;
  delete item.rounding_witness.background;
  const row = group.research.candidates.c006;
  delete row.parameter_bindings[0].reference_value;
  delete row.parameter_bindings[0].candidate_value;
  delete row.next_experiment.reference_value;
  render({group,attempt:{id:"c006"}});
  const view = nodes.get("research-body");
  assert.match(view.textContent,/<img src=x onerror=alert\(1\)>/);
  assert.match(view.textContent,/横向 · 3 个抽头/);
  assert.match(view.textContent,/有局部算术反例.*未公开输入与结果/);
  assert.match(view.textContent,/设为 estimator 的绑定值/);
  assert.doesNotMatch(view.textContent,/14 → 0/);
});

test("renders anonymous signal subsets, error lower bounds and singleton support", () => {
  const {render,nodes} = fixture();
  const group = scenario();
  const minimal = [
    {columns:[2],minimum_worst_case_error:0,bucket_count:4,largest_bucket:1},
    {columns:[0,1],minimum_worst_case_error:0,bucket_count:3,largest_bucket:2}
  ];
  group.research.baseline = {items:[],information_study:{
    version:1,status:"observed", columns:["LEAK_PRIVATE_COLUMN"],
    coverage:{rows:4,signal_columns:3,subsets_examined:8,full_signal_buckets:4,one_to_one_columns:[2]},
    exact:{max_error:0,minimal_count:2,minimal,conflict:{columns:[1],output_gap:20,
      minimum_worst_case_error:10,distinguishing_columns:[0,2]}},
    bounded:{max_error:5,minimal_count:1,minimal:[{columns:[],minimum_worst_case_error:5,bucket_count:1,largest_bucket:4}],conflict:null},
    limitations:["supplied_development_trace_only","population_quality_and_equivalence_unverified","LEAK_ARBITRARY_LIMITATION"]
  }};
  render({group,attempt:null});
  const view = nodes.get("research-body").textContent;
  assert.match(view,/信息可辨识性.*4 条样本.*8 个子集.*列号从 0 开始/);
  assert.match(view,/列 2 在样本中各自取值全不重复/);
  assert.match(view,/逐位一致.*列 1 · 冲突误差下界 10.*同键输出差 20.*列 0 \+ 列 2/);
  assert.match(view,/样本未反驳的极小组合 · 2 组.*列 2 · 下界 0.*全为单样本桶.*列 0 \+ 列 1/);
  assert.match(view,/有界近似 · 最大误差门槛 5.*空组合（常量输出）/);
  assert.match(view,/仅限已提供的原版开发轨迹.*总体画质与算法等价性待验证/);
  assert.doesNotMatch(view,/LEAK_/);
  render({group:scenario(),attempt:null});
  assert.doesNotMatch(nodes.get("research-body").textContent,/信息可辨识性|冲突误差下界/);
});

test("distinguishes measured state bounds from coincident bounds and missing interval results", () => {
  const {render,nodes} = fixture();
  const group = scenario();
  group.research.baseline = {items:[],information_study:{
    version:1,status:"observed",coverage:{},
    exact:{max_error:0,minimal:[]},
    state_interfaces:{
      exact:[{encoded:[0],retained:[1],distinct_states:4,contexts:3,tested_pairs:3,
        incompatible_pairs:2,clique_lower_bound:2,coloring_upper_bound:3,interval_state_minimum:4,reused_states:2},
      {encoded:[0,1],retained:[],distinct_states:3,contexts:1,tested_pairs:3,
        incompatible_pairs:1,clique_lower_bound:2,coloring_upper_bound:2,interval_state_minimum:null,reused_states:0}],
      bounded:[]
    }
  }};
  render({group,attempt:null});
  const body = nodes.get("research-body").textContent;
  assert.match(body,/编码状态与保留列/);
  assert.match(body,/列 0 编码 · 保留 列 1 · 编码状态下界 2 · 着色可行上界 3/);
  assert.match(body,/同现对覆盖 3 \/ 6（50%）.*冲突 2 对.*复用 2 个原状态.*连续区间分区最少 4 段/);
  assert.match(body,/列 0 \+ 列 1 编码 · 无保留列 · 样本上最少 2 个编码状态/);
  assert.equal((body.match(/连续区间分区最少/g) || []).length,1);
});

test("shows measured original response, candidate reading and hypothetical joint recovery separately", () => {
  const {render,nodes} = fixture();
  const group = scenario();
  group.research.candidates.c006.next_experiment = {
    kind:"parameter_binding_test",node:"result",source_node:"estimator",field:"t",reference_value:14,
    rival:"other_fused_path_change",prediction:"all_checks_recover",
    checks:[
      {measure:"coarse_intervention_min_changed_pixels",scope:"probe",direction:"min",observed:0,original:1015,limit:8},
      {measure:"moving_patch_min_low_response",scope:"probe",direction:"min",observed:0,original:3,limit:0.5},
      {measure:"static_reference_min_response",scope:"probe",direction:"min",observed:0,original:3,limit:0.5}
    ]
  };
  render({group,attempt:{id:"c006"}});
  const view = nodes.get("research-body").textContent;
  assert.match(view,/下一实验 · 未测.*是否共同恢复达标/);
  assert.match(view,/粗层干预后的变化像素 0（原版 1,015 · 门槛 ≥ 8）/);
  assert.match(view,/低运动局部响应 0（原版 3 · 门槛 ≥ 0\.5）/);
  assert.match(view,/静态参考响应 0（原版 3 · 门槛 ≥ 0\.5）/);
});

test("renders retrospective schedule costs and only the measured comparisons", () => {
  const {render,nodes} = fixture();
  const group = scenario();
  group.research.schedule_study = {
    kind:"schedule_factorial",status:"partial",
    cells:{A0:{id:"original",status:"passing",cost:100},
      A1:{id:"c004",status:"passing",cost:84},
      B0:{id:"c005",status:"ineligible",cost:80},
      B1:{id:"c006",status:"passing",cost:68}},
    contrasts:{compute_at_1:-16,schedule_at_A:-16},next_control:{cell:"LEAK_TEST"}
  };
  render({group,attempt:{id:"c006"}});
  const view = nodes.get("research-body").textContent;
  assert.match(view,/计算与存储四格对照.*已完成的同组开发记录/);
  assert.match(view,/原版 · 100.*c004 · 84.*c005 · 80（未达标）.*c006 · 68/);
  assert.match(view,/固定候选存储的计算差 -16.*固定父版计算的存储差 -16/);
  assert.doesNotMatch(view,/交互项|LEAK_TEST/);

  Object.assign(group.research.schedule_study,{status:"confounded",contrasts:{}});
  Object.assign(group.research.schedule_study.cells,{A1:null,B0:null});
  render({group,attempt:null});
  const confounded = nodes.get("research-body").textContent;
  assert.match(confounded,/现有读数无法拆分.*缺测.*缺测/);
  assert.doesNotMatch(confounded,/总代价代理差/);

  render({group:scenario(),attempt:null});
  assert.doesNotMatch(nodes.get("research-body").textContent,/计算与存储四格对照/);
});

test("shows recorded hypothesis edges, retries, and candidate shortcuts with no graph-only text", () => {
  const {render,nodes} = fixture();
  const group = {
    attempts:[{id:"c001"},{id:"c002"},{id:"c003"},{id:"c004",cost:92,error:{max:0}},
      {id:"c005",category:"invalid",reason:"图引用了未在前序声明的节点"},
      {id:"c006",cost:60,gates:[{measure:"all_vs_original_mae",observed:5,limit:3,direction:"max"}]},
      {id:"c007",category:"error",reason:"LEAK_RAW_FAILURE"}],
    research:{version:1,retrospective:true,status:"observed",inquiry_graph:{version:1,nodes:[
      {id:"h001",relation:"new",sources:[],attempts:["c001","c004"],latest:"c004",status:"sample_exact",retryable:false},
      {id:"h002",relation:"new",sources:[],attempts:["c002"],latest:"c002",status:"passing",retryable:false},
      {id:"h003",relation:"combine",sources:["h001","h002"],attempts:["c003"],latest:"c003",status:"prediction_failed",retryable:false,
        hypothesis:"LEAK_TEXT",graph:{body:"LEAK_SOURCE"}},
      {id:"h005",relation:"new",sources:[],attempts:["c005"],latest:"c005",status:"implementation_failed",retryable:true},
      {id:"h006",relation:"refine",sources:["h003"],attempts:["c006"],latest:"c006",status:"quality_failed",retryable:false},
      {id:"h007",relation:"unlinked",sources:[],attempts:["c007"],latest:"c007",status:"implementation_failed",retryable:false},
      {id:"LEAK_ID",relation:"new",attempts:["c001"],latest:"c001",status:"passing"}
    ],edges:[
      {source:"h001",target:"h003",relation:"combine"},{source:"h002",target:"h003",relation:"combine"},
      {source:"h003",target:"h006",relation:"refine"},{source:"h005",target:"h007",relation:"refine"},
      {source:"h999",target:"h006",relation:"refine"}
    ]}}
  };
  const selected = [];
  render({group,attempt:{id:"c004"},onCandidate:id => selected.push(id),quality:{thresholds:{max:12}}});
  const body = nodes.get("research-body");
  const descendants = node => [node,...node.children.flatMap(descendants)];
  const elements = descendants(body);
  const card = id => elements.find(node => node.id === "research-hypothesis-" + id);
  assert.equal(nodes.get("research").hidden,false);
  assert.match(body.textContent,/研究假设 DAG.*同组已完成轮次 · 状态对应最新候选/);
  assert.match(card("h001").textContent,/独立登记.*开发样本逐位一致.*c001.*c004.*最新/);
  assert.match(card("h001").textContent,/总代价代理 92 · 最大误差 0（门槛 ≤ 12）/);
  assert.match(card("h001").className,/selected/);
  assert.match(card("h002").textContent,/独立登记.*通过开发门槛/);
  assert.match(card("h007").textContent,/关系未确认.*实现失败.*编译或开发评测异常 · 无代价读数/);
  assert.doesNotMatch(card("h007").textContent,/来源|重试/);
  assert.match(card("h003").textContent,/组合.*预测未通过.*来源.*h001.*h002/);
  assert.match(card("h005").textContent,/实现失败.*图引用了未在前序声明的节点 · 无代价读数.*后续研究可修复并重试同一假设 · 未追加预算/);
  assert.match(card("h006").textContent,/细化.*开发画质未达标.*来源.*h003.*总代价代理 60 · 整体 MAE 5（门槛 ≤ 3）/);
  assert.deepEqual(descendants(card("h003")).filter(node => node.tagName === "a").map(node => node.href),
    ["#research-hypothesis-h001","#research-hypothesis-h002"]);
  assert.doesNotMatch(body.textContent,/LEAK_|h999/);
  const previousCandidate = elements.find(node => node.attributes["aria-label"] === "查看候选 c001");
  assert.equal(previousCandidate.tagName,"button");
  previousCandidate.onclick();
  assert.deepEqual(selected,["c001"]);

  render({group:scenario(),attempt:null});
  assert.doesNotMatch(body.textContent,/研究假设 DAG|h001|未追加预算/);
});
