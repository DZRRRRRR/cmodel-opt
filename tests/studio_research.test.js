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
    this.dataset = {};
    this.value = "";
    this.hidden = false;
  }
  set innerHTML(_) { throw new Error("Use textContent for research evidence"); }
  set textContent(value) { this.value = String(value); this.children = []; }
  get textContent() { return [this.value,...this.children.map(child => child.textContent)].join(" "); }
  get childElementCount() { return this.children.length; }
  setAttribute(name,value) { this.attributes[name] = String(value); }
  addEventListener(name,callback) { this["on" + name] = callback; }
  focus() {}
  scrollIntoView() {}
  querySelectorAll(tag) {
    return this.children.flatMap(child => [
      ...(child.tagName === tag ? [child] : []),...child.querySelectorAll(tag)
    ]);
  }
  append(...items) { this.children.push(...items); }
  replaceChildren(...items) { this.value = ""; this.children = items; }
}

function fixture() {
  const nodes = new Map([
    "research","research-link","research-body","research-context",
    "run-evidence","run-evidence-link","run-evidence-body","run-evidence-scope"
  ].map(id => [id,new Element(id)]));
  const document = {createElement: name => new Element(name), getElementById: id => nodes.get(id)};
  const context = vm.createContext({document,Node:Element});
  vm.runInContext(script,context);
  const {render} = vm.runInContext("StudioResearch",context);
  vm.runInContext(readFileSync(resolve(web,"run-evidence.js"),"utf8"),context);
  const evidence = vm.runInContext("StudioRunEvidence",context);
  return {render,evidence,nodes};
}

test("shows program experiments and safe scope on both research and run evidence pages", () => {
  const {render,evidence,nodes} = fixture();
  const outcomes = [
    ["counterexample","source_exhaustive",4,/发现反例.*有界输入域 · 穷举逐点检查/],
    ["supported","source_sampled",2,/在已检验范围内获得支持.*有界输入域 · 抽样逐点检查/],
    ["supported","development_trace",1,/在已检验范围内获得支持.*授权开发样本 · 逐点检查/],
    ["unavailable","hiddenSource",0,/检验结果不可用.*检查范围未记录.*修正后重试/],
  ];
  const steps = outcomes.map(([status,source,checked],i) => ({
    id:"r1a" + (i+1),index:i+1,action:"program",role:"lead",status,source,checked,
    parents:i ? ["r1a" + i] : [],
    program:"privateProgram",witness:{value:"privateWitness"},comment:"privateComment"
  }));
  const runNodes = steps.map(step => ({
    nodeId:"N4/demo/r1/lead/" + step.index,stage:"N4",group:"demo",status:"passed",
    artifacts:{round:1,step,hash:"ab".repeat(32),privateMetadata:"cd".repeat(32)}
  }));
  const group = {id:"demo",attempts:[]};
  const project = {evidence:{version:1,runId:"demo",nodes:runNodes}};
  const context = {project,group};
  render({group,leadResearch:[{round:1,stop:"abstained",steps}],leadRunRecords:evidence.leadRecords(project,group),
    onRunRecord:id => evidence.openNode(context,id)});
  const study = nodes.get("research-body");
  const trace = nodes.get("run-evidence-body");
  const links = study.querySelectorAll("button");
  assert.equal(links.length,4);
  assert.equal(study.textContent.match(/程序实验/g).length,4);
  assert.match(study.textContent,/整图等价性仍需验证/);
  for (const [i,[,,checked,expected]] of outcomes.entries()) {
    assert.match(study.textContent,expected);
    assert.match(study.textContent,new RegExp("已检验 " + checked + " 点"));
    links[i].onclick();
    assert.match(trace.textContent,new RegExp("N4 · r1a" + (i+1) + " · 主研 · 程序实验"));
    assert.match(trace.textContent,expected);
    assert.match(trace.textContent,new RegExp("已检验点 " + checked));
    assert.doesNotMatch(trace.textContent,/privateProgram|privateWitness|privateComment|privateMetadata|hiddenSource/);
  }
  assert.doesNotMatch(study.textContent,/privateProgram|privateWitness|privateComment|hiddenSource/);
});

test("labels v2 actions with only public research evidence in both panels", () => {
  const {render,evidence,nodes} = fixture();
  const cases = [
    ["intervene","graph_exhaustive","跨节点干预","声明边界输入域穷举"],
    ["intervene","graph_sampled","跨节点干预","声明边界输入域抽样"],
    ["science","source_exhaustive","科学试验","穷举逐点检查"],
    ["transfer","development_trace","复验跨项目经验","授权开发样本"],
  ];
  const steps = cases.map(([action,source],i) => ({
    action,source,role:"lead",id:"r1a" + (i+1),index:i+1,status:"supported",checked:32,
    model:{coefficient:"privateModel"},witness:{value:"privateWitness"}
  }));
  const nodesForRun = steps.map(step => ({
    nodeId:"N4/demo/r1/lead/" + step.index,stage:"N4",group:"demo",status:"passed",
    artifacts:{round:1,step,hash:"ab".repeat(32),privateMetadata:"cd".repeat(32)}
  }));
  const group = {id:"demo",attempts:[]};
  const project = {evidence:{version:1,runId:"demo",nodes:nodesForRun}};
  render({group,leadResearch:[{round:1,stop:"abstained",steps}],leadRunRecords:evidence.leadRecords(project,group),
    onRunRecord:id => evidence.openNode({project,group},id)});
  const study = nodes.get("research-body");
  const trace = nodes.get("run-evidence-body");
  for (const [i,[,,action,scope]] of cases.entries()) {
    assert.match(study.textContent,new RegExp(action + ".*" + scope));
    study.querySelectorAll("button")[i].onclick();
    assert.match(trace.textContent,new RegExp("N4 · r1a" + (i+1) + " · 主研 · " + action));
    assert.match(trace.textContent,new RegExp(scope));
    assert.doesNotMatch(trace.textContent,/privateModel|privateWitness|privateMetadata/);
  }
  assert.match(study.textContent,/显式边界输入在干预前后保持固定/);
  assert.doesNotMatch(study.textContent,/privateModel|privateWitness/);
});

function deepReport() {
  const digest = role => role.repeat(64);
  const idea = (plan,mechanism) => ({
    kind:"idea",focus:digest("f"),plan:digest(plan),mechanism:digest(mechanism)
  });
  const measure = (plan,treatment,maxError,violations) => ({
    kind:"measurement",focus:digest("f"),panel:digest("e"),domain:digest("d"),
    plan:digest(plan),treatment:digest(treatment),rows:24,violations,maxError,tolerance:0
  });
  const step = (index,action,status,parents,depth,computed = {}) => ({
    index,id:"r1a" + index,action,status,role:"lead",parents,depth,...computed,
    witness:"LEAK_PRIVATE_WITNESS",prediction:"LEAK_PRIVATE_PREDICTION",raw:"LEAK_PRIVATE_ROWS"
  });
  const paired = {source:"development_intervention",checked:96};
  return {round:1,stop:"handoff",selected:["r1a1","r1a3"],steps:[
    step(1,"hypothesis","recorded",[],idea("1","3")),
    step(2,"hypothesis","recorded",[],idea("2","4")),
    step(3,"intervene","supported",["r1a1"],measure("1","a",0,0),paired),
    step(4,"intervene","counterexample",["r1a2"],measure("2","b",2,3),paired),
    step(5,"handoff","handed_off",["r1a1","r1a3"],{
      kind:"selection",winner:"r1a1",rival:"r1a2",support:"r1a3",challenge:"r1a4",
      reason:"LEAK_PRIVATE_SELECTION_REASON"
    })
  ]};
}

function deepView(report) {
  const {render,evidence,nodes} = fixture();
  const group = {id:"demo",attempts:[]};
  const project = {groups:[group],evidence:{version:1,runId:"demo",nodes:report.steps.map(step => ({
    nodeId:"N4/demo/r1/lead/" + step.index,stage:"N4",group:"demo",status:"passed",
    artifacts:{round:1,step,hash:"a".repeat(64),privateMetadata:"c".repeat(64)}
  }))}};
  render({group,leadResearch:[report],leadRunRecords:evidence.leadRecords(project,group),
    onRunRecord:id => evidence.openNode({project,group},id)});
  const body = nodes.get("research-body");
  const descendants = node => [node,...node.children.flatMap(descendants)];
  const elements = descendants(body);
  const comparison = elements.find(node => node.className === "research-comparison");
  const action = index => elements.find(node => node.id === "research-action-r1a" + index);
  return {body,comparison,action,trace:nodes.get("run-evidence-body")};
}

test("shows the selected and rival plans on the same challenge with linked action receipts", () => {
  const {body,comparison,action,trace} = deepView(deepReport());
  assert.ok(comparison);
  assert.match(comparison.textContent,/本轮选型依据.*入选假设与实测 r1a1 r1a3.*最大绝对误差 0 · 容差 0.*挑战分区 24 点 · 超差 0 点/);
  assert.match(comparison.textContent,/对照假设与实测 r1a2 r1a4.*最大绝对误差 2 · 容差 0.*挑战分区 24 点 · 超差 3 点/);
  assert.match(comparison.textContent,/对照方案出现超差点，入选方案通过局部检验/);
  assert.match(action(4).textContent,/已检验 96 点.*挑战分区 24 点.*独立验收另行进行/);
  const links = comparison.querySelectorAll("a");
  assert.deepEqual(links.map(link => link.href),[1,3,2,4].map(i => "#research-action-r1a" + i));
  const focused = [];
  for (const index of [1,2,3,4]) action(index).focus = () => focused.push(index);
  for (const link of links) link.onclick();
  assert.deepEqual(focused,[1,3,2,4]);
  action(4).querySelectorAll("button")[0].onclick();
  assert.match(trace.textContent,/N4 · r1a4 · 主研 · 跨节点干预/);
  assert.match(trace.textContent,/已检验点 96.*挑战分区 24 点 · 超差 3 点/);
  assert.doesNotMatch(body.textContent + trace.textContent,/LEAK_|privateMetadata|cccccccc|ffffffff|eeeeeeee/);
});

test("distinguishes both passing plans without rounding a nonzero residual to zero", () => {
  const report = deepReport();
  const [, , winner,rival] = report.steps;
  winner.depth.tolerance = 1e-7;
  winner.depth.maxError = 1.0000000001e-12;
  rival.status = "supported";
  Object.assign(rival.depth,{tolerance:1e-7,violations:0,maxError:1.0000000002e-12});
  const {comparison,action,trace} = deepView(report);
  assert.match(comparison.textContent,/两项预测均在容差内，入选方案的最大绝对误差较小/);
  assert.match(comparison.textContent,/最大绝对误差 1\.0000000001e-12/);
  assert.match(comparison.textContent,/最大绝对误差 1\.0000000002e-12/);
  assert.doesNotMatch(comparison.textContent,/最大绝对误差 0 ·/);
  action(3).querySelectorAll("button")[0].onclick();
  assert.match(trace.textContent,/最大绝对误差 1\.0000000001e-12/);
});

test("omits invalid deep evidence and mismatched or unsupported comparison receipts", () => {
  for (const alter of [
    report => { report.steps.at(-1).depth.challenge = "<LEAK_BAD_ID>"; },
    report => { report.steps[3].source = "development_trace"; },
    report => { report.steps[3].depth.rows = report.steps[3].checked; },
    report => { report.steps[3].depth.maxError = "LEAK_BAD_NUMBER"; },
    report => { report.steps[3].depth.violations = 25; },
    report => { report.steps[3].depth.tolerance = 2; report.steps[3].depth.violations = 0; },
    report => { report.steps[3].depth.plan = "f".repeat(64); },
    report => { report.steps[3].depth.panel = "a".repeat(64); },
    report => { report.steps[3].depth.domain = "b".repeat(64); },
    report => { report.steps[3].parents.push("r1a1"); },
  ]) {
    const report = deepReport();
    alter(report);
    const {body,comparison,action,trace} = deepView(report);
    assert.equal(comparison,undefined);
    action(4).querySelectorAll("button")[0].onclick();
    assert.doesNotMatch(body.textContent + trace.textContent,/LEAK_|privateMetadata/);
  }
});

test("links lead research branches and cross-round revisions without disclosing private records", () => {
  const {render,nodes} = fixture();
  const call = (id,index,role,action,status,parents = [],reading = {}) => ({
    id,index,role,action,status,parents,privateInstruction:"hidden prompt",...reading
  });
  const leadResearch = [
    {round:1,stop:"abstained",selected:[],steps:[
      call("r1a1",1,"lead","hypothesis","recorded"),
      call("r1a2",2,"reviewer","critique","challenged",["r1a1"]),
      call("r1a3",3,"lead","probe","counterexample",["r1a1"],{source:"development_trace",checked:17}),
      call("r1a4",4,"lead","abstain","abstained",["r1a3"])
    ]},
    {round:2,stop:"handoff",selected:["r2a1"],steps:[
      call("r2a1",1,"lead","hypothesis","recorded",["r1a2","r1a3"]),
      call("r2a2",2,"lead","test","supported",["r2a1"],{source:"source_sampled",checked:12}),
      call("r2a3",3,"lead","handoff","handed_off",["r2a2"]),
      call("<unsafe>",4,"lead","unknown","invalid_response")
    ]}
  ];
  const visited = [];
  render({group:{id:"demo"},leadResearch,onRunRecord:id => visited.push(id),
    leadRunRecords:new Map([["r2a1","N4/demo/r2/lead/1"]])});
  const panel = nodes.get("research");
  const body = nodes.get("research-body");
  const visible = body.textContent;
  assert.equal(panel.hidden,false);
  assert.match(visible,/已提交工程试验/);
  assert.match(visible,/工程试验输入 r2a1/);
  assert.match(visible,/独立评审 受到质疑/);
  assert.match(visible,/发现反例 已提供的开发轨迹 · 已检验 17 点/);
  assert.match(visible,/原版参考抽样复核 · 已检验 12 点/);
  assert.match(visible,/后续分支 r1a2 r1a3/);
  assert.match(visible,/整图等价性、开发画质与实现成本仍需验证/);
  assert.doesNotMatch(visible,/hidden prompt|unsafe/);
  const [latest,prior] = body.children[0].children.filter(node => node.tagName === "details");
  assert.equal(latest.open,true);
  assert.equal(prior.open,false);
  const find = (element,predicate) => predicate(element) ? element : element.children.map(child => find(child,predicate)).find(Boolean);
  const target = find(prior,node => node.id === "research-action-r1a2");
  let focused = false;
  target.focus = () => { focused = true; };
  const reference = find(latest,node => node.href === "#research-action-r1a2");
  reference.onclick();
  assert.equal(prior.open,true);
  assert.equal(focused,true);
  find(latest,node => node.tagName === "button" && typeof node.onclick === "function").onclick();
  assert.deepEqual(visited,["N4/demo/r2/lead/1"]);
  render({group:{id:"direct"}});
  assert.equal(panel.hidden,true);
  assert.equal(body.childElementCount,0);
});

test("links only matching public N4 action records from the selected group", () => {
  const context = vm.createContext({});
  vm.runInContext(script,context);
  vm.runInContext(readFileSync(resolve(web,"run-evidence.js"),"utf8"),context);
  const {leadRecords} = vm.runInContext("StudioRunEvidence",context);
  const step = {index:3,id:"r2a3",role:"reviewer",action:"critique",status:"challenged"};
  const node = {stage:"N4",group:"demo",nodeId:"N4/demo/r2/lead/3",artifacts:{round:2,step}};
  const project = {evidence:{nodes:[
    node,{...node,nodeId:"N4/other/r2/reviewer/3",group:"other"},
    {...node,nodeId:"N4/demo/r2/lead/2"},
    {...node,nodeId:"N4/demo/r1/reviewer/3",artifacts:{round:1,step}}
  ]}};
  assert.deepEqual(Array.from(leadRecords(project,{id:"demo"}),entry => [...entry]),[["r2a3",node.nodeId]]);
});

test("shows actual same-round engineering candidates and compares each with its recorded parent", () => {
  const {render,nodes} = fixture();
  const calls = [];
  const measured = {id:"c003",round:2,parent:"c001",cost:80,passes:true,exact:true};
  const bounded = {id:"c004",round:2,parent:"original",cost:121,passes:true,exact:false};
  const incomplete = {id:"c005",round:2,parent:"c002",category:"error",reason:"private failure text"};
  const engineeringParent = row => ({
    id:row.parent,cost:{c001:100,original:120}[row.parent]
  });
  render({
    group:{id:"demo",attempts:[
      {id:"c001",round:1,cost:100},measured,bounded,incomplete,{id:"c006",round:2,cost:70}
    ]},
    attempt:measured,engineeringParent,onCandidate:id => calls.push(id),
    leadResearch:[{round:1,stop:"abstained"},{round:2,stop:"handoff"},{round:3,stop:"handoff"}]
  });
  const body = nodes.get("research-body");
  const find = (element,predicate) => predicate(element) ? element : element.children.map(child => find(child,predicate)).find(Boolean);
  const [,second,first] = body.children[0].children.filter(node => node.tagName === "details");
  const candidate = find(second,node => node.attributes["aria-label"] === "查看第 2 轮工程候选 c003");
  assert.equal(candidate.attributes["aria-current"],"true");
  candidate.onclick();
  assert.deepEqual(calls,["c003"]);
  assert.match(body.textContent,/尚无本轮工程候选记录/);
  assert.match(second.textContent,/c003 实际父图 · c001 总代价代理 100 → 80（变化 -20） 开发样本逐位一致/);
  assert.match(second.textContent,/c004 实际父图 · 原版 总代价代理 120 → 121（变化 \+1） 开发画质达标/);
  assert.match(second.textContent,/c005 实际父图 · c002 无候选代价读数 · 无父图代价读数 无开发画质判定 · 工程评测异常/);
  assert.match(second.textContent,/c006 无有效父图记录 总代价代理 70 无开发画质判定/);
  assert.match(second.textContent,/是否采用交接路线，需由工程记录确认/);
  assert.doesNotMatch(second.textContent,/private failure text/);
  assert.doesNotMatch(first.textContent,/本轮工程候选/);
});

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
  assert.match(app,/const prestudies = record\(project\.autonomy\?\.prestudy\)/);
  assert.match(app,/const investigations = record\(project\.autonomy\?\.investigation\)/);
  assert.match(app,/StudioResearch\.render\(\{\s*group, attempt: state\.attempt, onCandidate: openCandidateReview, quality: project\.quality,\s*prestudy: Object\.hasOwn\(prestudies,group\.id\) \? prestudies\[group\.id\] : null/);
  assert.match(app,/function openCandidateReview\(id\) \{\s*useAttempt\(id\)/);
  assert.ok(manifest.scripts.indexOf("research.js") < manifest.scripts.indexOf("app.js"));
  assert.notEqual(manifest.scripts.indexOf("research.js"),-1);
  assert.ok(manifest.styles.includes("research.css"));
});

test("shows the seven deep investigation stages, measured revisions and only actual round candidates", () => {
  const {render,nodes} = fixture();
  const group = {id:"single-01",attempts:[
    {id:"c001",round:1},{id:"c002",round:2},{id:"LEAK_CANDIDATE",round:2}
  ]};
  const steps = ["understood","modeled","challenged","invented"].map((status,index) =>
    ({index:index + 1,status,prompt:"LEAK_PROMPT"}));
  const measured = {
    index:5,id:"d1",status:"information_loss",source:"declared_subproblem",
    checked:4096,domainSize:"4096",buckets:127,ambiguousBuckets:96,minimumWorstError:"1",
    maxError:"1",tolerance:"0",repairBits:2,decoderViolation:false,witness:"LEAK_WITNESS",
  };
  const investigation = [
    {round:1,stop:"fallback",steps:[{index:1,status:"invalid_response",error:"LEAK_ERROR"}],selected:["d1"]},
    {round:2,stop:"concluded",steps:[
      ...steps,measured,
      {...measured,index:6,status:"supported",source:"source_exhaustive",ambiguousBuckets:0,
        minimumWorstError:"0",maxError:"0",repairBits:null},
      {...measured,index:7,id:"d2",status:"decoder_violation",source:"source_sampled",decoderViolation:true},
      {index:8,status:"concluded"}
    ],selected:["d1","d2","LEAK_SELECTION"]}
  ];
  const opened = [];
  render({group,investigation,attempt:{id:"c002"},onCandidate:id => opened.push(id)});
  const body = nodes.get("research-body");
  const descendants = node => [node,...node.children.flatMap(descendants)];
  assert.equal(nodes.get("research").hidden,false);
  assert.match(nodes.get("research-context").textContent,/实施前深研记录/);
  assert.match(body.textContent,/第 2 轮.*理解原理.*建立数学模型.*挑战设计假设.*发明多种替代原理.*数学推导与主动证伪.*筛选有价值的算法结构 d1.*进入现有工程实现与实验闭环/);
  assert.match(body.textContent,/d1.*发现信息丢失.*歧义桶 96 \/ 127.*解码最坏误差下界 1.*低位修复建议.*最低 2 位/);
  assert.match(body.textContent,/d1.*声明条件下获得支持.*原版参考穷举复核.*解码最坏误差下界 0/);
  assert.match(body.textContent,/d2.*发现解码器依赖违例.*同一可见值下替代式输出不同/);
  assert.match(body.textContent,/本轮工程候选 c002.*候选按实际轮次列出.*路线继承待工程记录确认.*下一步/);
  assert.match(body.textContent,/第 1 轮.*深研回退.*理解原理 响应无效.*建立数学模型 暂无记录/);
  assert.match(body.textContent,/整图等价性、开发画质与实现成本需由工程评测验证/);
  assert.doesNotMatch(body.textContent,/LEAK_/);
  const candidate = descendants(body).find(node => node.attributes["aria-label"] === "查看第 2 轮工程候选 c002");
  assert.equal(candidate.attributes["aria-current"],"true");
  candidate.onclick();
  assert.deepEqual(opened,["c002"]);
  render({group});
  assert.equal(nodes.get("research").hidden,true);
  assert.equal(body.textContent,"");
});

test("shows public pre-search calls, scoped formula checks, rankings, and declared candidate links", () => {
  const {render,nodes} = fixture();
  const group = {id:"theory",attempts:[
    {id:"c001",prestudyRoute:"r3"},{id:"c002",prestudyRoute:"r2"},{id:"c003"},
    {id:"LEAK_CANDIDATE",prestudyRoute:"r1"}
  ]};
  const hashes = {requestHash:"a".repeat(64),responseHash:"b".repeat(64)};
  const prestudy = {
    status:"ready",calls:2,
    stages:[
      {phase:"behavior",status:"completed",startedAt:"2026-12-19T05:59:59.127Z",
        endedAt:"2026-12-19T06:00:00.127Z",durationMs:1000,...hashes,
        usage:{inputTokens:23,responseBytes:190,unknown:"LEAK_USAGE"},prompt:"LEAK_PROMPT"},
      {phase:"critique",status:"completed",startedAt:"2026-12-19T06:00:00.127Z",
        endedAt:"2026-12-19T06:00:02.128Z",durationMs:2001,usage:{outputTokens:34}}
    ],
    routes:[
      {id:"r1",status:"shortlisted",verdict:"advance",check:null,reason:"LEAK_REASON"},
      {id:"r2",status:"contradicted",verdict:"advance",check:{status:"counterexample",
        checked:4,domain_size:"4",max_error:"3",tolerance:"0",witness:"LEAK_WITNESS"}},
      {id:"r3",status:"shortlisted",verdict:"advance",check:{status:"sampled_domain",
        checked:4096,domain_size:"18446744073709551616",max_error:"0",tolerance:"0"}},
      {id:"r4",status:"rejected",verdict:"reject",check:null}
    ],selected:["r3","r1"]
  };
  const opened = [];
  render({group,prestudy,attempt:{id:"c001"},onCandidate:id => opened.push(id)});
  const body = nodes.get("research-body");
  const descendants = node => [node,...node.children.flatMap(descendants)];
  assert.equal(nodes.get("research").hidden,false);
  assert.equal(nodes.get("research-link").hidden,false);
  assert.match(nodes.get("research-context").textContent,/实施前预研记录/);
  assert.match(body.textContent,/已生成路线建议.*记录模型调用 2 次/);
  assert.match(body.textContent,/从输入输出推导.*调用完成.*开始 2026-12-19 05:59:59 UTC.*耗时 1,000 ms.*输入 token 23.*对照原版质疑.*输出 token 34/);
  assert.match(body.textContent,new RegExp("请求 " + hashes.requestHash + ".*响应记录 " + hashes.responseHash));
  assert.match(body.textContent,/r1.*入选第 2 位.*无局部算式读数/);
  assert.match(body.textContent,/r2.*局部反例否决.*发现局部反例 · 已查 4 \/ 4 点 · 最大观察误差 3 · 声明容差 0/);
  assert.match(body.textContent,/r3.*入选第 1 位.*已查 4,096 \/ 18,446,744,073,709,551,616 点.*候选申报.*c001/);
  assert.match(body.textContent,/r4.*评审否决/);
  assert.match(body.textContent,/抽样结论覆盖已测点.*整图等价性、画质和实现成本仍待验证/);
  assert.match(body.textContent,/按声明的算法原理逐字关联，实际实现仍需核对/);
  assert.doesNotMatch(body.textContent,/LEAK_|c002|c003/);
  const candidate = descendants(body).find(node => node.attributes["aria-label"] === "查看申报路线 r3 的候选 c001");
  assert.equal(candidate.attributes["aria-current"],"true");
  candidate.onclick();
  assert.deepEqual(opened,["c001"]);
});

test("shows pending or invalid pre-search stages without inventing outcomes and resets on group switch", () => {
  const {render,nodes} = fixture();
  const body = nodes.get("research-body");
  render({group:{id:"before"},prestudy:{status:"pending",calls:0,stages:[],routes:[],selected:[]}});
  assert.match(body.textContent,/等待预研.*记录模型调用 0 次/);
  assert.doesNotMatch(body.textContent,/调用完成|路线筛选|候选申报/);
  render({group:scenario(),prestudy:{status:"fallback",calls:1,stages:[
    {phase:"behavior",status:"invalid_response",durationMs:6,responseHash:"LEAK_HASH"}
  ],routes:[],selected:[]}});
  assert.match(body.textContent,/预研回退.*记录模型调用 1 次.*从输入输出推导.*响应无效.*耗时 6 ms.*原版算式/);
  assert.doesNotMatch(body.textContent,/对照原版质疑|路线筛选|LEAK_HASH/);
  render({group:scenario()});
  assert.doesNotMatch(body.textContent,/实施前预研|模型调用|候选申报/);
  assert.match(body.textContent,/原版算式/);
  render({group:{id:"legacy"}});
  assert.equal(nodes.get("research").hidden,true);
  assert.equal(body.textContent,"");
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
