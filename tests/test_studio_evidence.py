"""Exercise the offline evidence panel with synthetic records and no browser service."""

from copy import deepcopy
import json
from pathlib import Path
import re
import shutil
import subprocess
import unittest


_ROOT = Path(__file__).resolve().parents[1]
_ASSET = _ROOT / "ispopt/studio/web/run-evidence.js"
_BROWSER_FIXTURE = r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

class Element {
  constructor(tag) {
    this.tag = tag;
    this.children = [];
    this.dataset = {};
    this.listeners = {};
    this.attrs = {};
    this.content = "";
  }
  set textContent(value) { this.content = String(value); }
  get textContent() { return this.content + this.children.map(node => node.textContent).join(" "); }
  get childElementCount() { return this.children.length; }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; }
  setAttribute(key,value) { this.attrs[key] = String(value); }
  addEventListener(event,listener) { this.listeners[event] = listener; }
  click() { this.listeners.click?.(); }
  focus() { this.focused = true; }
  querySelectorAll(tag) {
    return this.children.flatMap(node => [
      ...(node.tag === tag ? [node] : []), ...node.querySelectorAll(tag)
    ]);
  }
}

const elements = new Map();
const document = {
  createElement: tag => new Element(tag),
  getElementById(id) {
    if (!elements.has(id)) elements.set(id,new Element("div"));
    return elements.get(id);
  },
};
const panel = document.getElementById("run-evidence");
const link = document.getElementById("run-evidence-link");
const body = document.getElementById("run-evidence-body");
const runtime = vm.createContext({document,Node:Element});
const viewer = vm.runInContext(fs.readFileSync(process.argv[1],"utf8") + "\nStudioRunEvidence",runtime);

const digest = "a".repeat(64);
const digest2 = "b".repeat(64);
const digest3 = "c".repeat(64);
const candidate = {id:"c001",passes:true,exact:true,error:{mae:0,p99:0,max:0},cost:80};
const group = {
  id:"system-01",locked:"c001",retained:"original",attempts:[candidate],
  audit:{outcome:"failed",cost:80,pairs:4,sampleUnit:"对帧",error:{mae:2,p99:3,max:4}},
};
const project = {
  groups:[group],
  evidence:{
    version:1,runId:"synthetic",
    executionPolicy:{mode:"process",timeoutSeconds:45},
    nodes:[
      {stage:"N0",nodeId:"spec",status:"passed",group:null,parentArtifacts:[],artifacts:{hash:digest}},
      {stage:"N6",nodeId:"probe",status:"blocked",group:"system-01",candidateId:"c001",
       owner:"worker",failureClass:"not_measured",artifacts:{hash:digest2},
       parentArtifacts:[{nodeId:"spec",hash:digest}]},
      {stage:"N11",nodeId:"accept",status:"failed",group:"system-01",candidateId:"c001",
       owner:"worker",artifacts:{hash:digest3},parentArtifacts:[{nodeId:"probe",hash:digest2}]},
    ],
    trace:{
      calls:[
        {group:"system-01",round:1,retry:1,disposition:"transport_error",durationMs:null},
        {group:"system-01",round:1,retry:2,disposition:"received",durationMs:15,inputTokens:0},
      ],
      slots:[{group:"system-01",id:"c001",parent:"original",probeStatus:"unknown",compileMs:0}],
    },
  }
};
const byText = text => body.querySelectorAll("button").find(button => button.textContent.includes(text));
let selected;
assert.equal(viewer.validate(project),true);
viewer.render({project,group,attempt:candidate,onCandidate:id => selected = id});
assert.equal(panel.hidden,false);
assert.equal(link.hidden,false);
assert.match(body.textContent,/N11 · 独立验收/);
assert.match(body.textContent,/15 ms（1\/2 条已记录）/);
assert.match(body.textContent,/输入 token 0（1\/2 条已记录）/);
assert.match(body.textContent,/编译耗时 0 ms/);
assert.match(body.textContent,/未提供硬件测量/);
byText("查看候选 c001").click();
assert.equal(selected,"c001");
byText("N6 · probe").click();
assert.match(body.textContent,/N6 · 局部探针.*未测量/);
byText("N0 · spec").click();
assert.match(body.textContent,/N0 · 规格冻结/);

const falseHash = structuredClone(project);
falseHash.evidence.nodes[1].parentArtifacts[0].hash = digest3;
assert.throws(() => viewer.validate(falseHash));
const cycle = structuredClone(project);
cycle.evidence.nodes[0].parentArtifacts.push({nodeId:"accept",hash:digest3});
assert.throws(() => viewer.validate(cycle));

const enriched = structuredClone(project);
const assurance = {
  version:1,developmentSamples:4,holdoutSamples:6,sampleUnit:"samples",
  maxRelativeCostUncertainty:.1,regressions:[{caseHash:digest,metric:"max",limit:4}]
};
enriched.evidence.assurance = assurance;
enriched.evidence.semantics = {
  version:1,representation:"declared_dag",topology:{nodeCount:8,activeNodeCount:7,bypassedNodeCount:1},
  hotspots:{largestComponent:"memory",componentProxy:{memory:200},peakReplicatedCacheBits:320},
  reads:{physicalEvidence:"llvm_schedule_proxy"},resolution:{width:1920,height:1080},
  limitations:["equivalence_unproven","rtl_and_physical_area_unmeasured"],
};
enriched.evidence.frontiers = {"system-01":{final:{
  lanes:{
    sample_exact:{passing_count:3,frontier_count:1,cohorts:[{axes:["proxy.total","error.mae"],members:["c001"]}]},
    bounded_quality:{passing_count:0,frontier_count:0,cohorts:[]},
  },
  lock_routes:{cheapest:{selected:"original",ties_before_id:[]},
               exact_preferred:{selected:"c001",ties_before_id:["c001"]}}
}}};
enriched.evidence.readiness = {version:1,ready:false,checks:[
  {id:"real_project",passed:false},{id:"sample_contract",passed:true}
]};
Object.assign(enriched.evidence.trace.slots[0],{
  design:{
    version:1,scope:"development_actual_parent",structure_family:"cache",
    expected_delta:{total:-20,memory:-18},observed_delta:{total:-14,memory:null},
    falsifier:{metric:"total_delta",op:"gt",threshold:-20},
    falsifier_result:{status:"falsified",observed:-14},
    preserved_invariants:["interface","quality_limits"],path_hashes:[digest2],
  },
  checks:{sampleCount:4,sampleUnit:"samples",observed:{[digest]:3},failed:[],
          costUncertainty:{method:"sensitivity",relative:.07},withinCostRisk:true},
  historicalGates:{previouslyFailed:3,passed:1,failed:1,unmeasured:1},
});
viewer.render({project:enriched,group,attempt:candidate});
assert.match(body.textContent,/预测变化.*开发观测变化.*总代价代理 -20 -14/);
assert.match(body.textContent,/存储代理 -18 未记录/);
assert.match(body.textContent,/总代价代理变化 > -20.*已反证/);
assert.match(body.textContent,/实测开发覆盖 4 个样本/);
assert.match(body.textContent,/相对成本不确定度 7%/);
assert.match(body.textContent,/此次未测 1 项/);
assert.match(body.textContent,/声明计算 DAG.*总节点 8.*可达节点 7.*代理分项最大 存储代理/);
assert.match(body.textContent,/全预算非支配集.*开发通过 3 项 · 非支配 1 项/);
assert.match(body.textContent,/总代价代理、MAE.*c001/);
assert.match(body.textContent,/两条规则的锁定项 不同/);
assert.match(body.textContent,/工程接入前置条件 · 有 1 项缺口.*真实项目 缺口.*样本合同 已满足/);

const paired = structuredClone(project);
paired.groups.push({...group,id:"direct-01"});
paired.evidence.nodes.push({
  stage:"N10",nodeId:"direct-lock",status:"passed",group:"direct-01",candidateId:"c001",
  artifacts:{hash:"9".repeat(64)},parentArtifacts:[{nodeId:"spec",hash:digest}]
});
paired.evidence.nodes[2].parentArtifacts.push({nodeId:"direct-lock",hash:"9".repeat(64)});
assert.equal(viewer.validate(paired),true);
const pairedView = {
  project:paired,group:paired.groups[0],attempt:candidate,
  onGroup(id) {
    this.group = paired.groups.find(item => item.id === id);
    viewer.render(this);
  },
};
viewer.render(pairedView);
byText("独立验收").click();
assert.match(body.textContent,/监督器开启登记.*监督器结果登记/);
byText("N10 · direct-lock").click();
assert.equal(pairedView.group.id,"direct-01");
assert.equal(body.querySelectorAll("button").find(node => node.dataset.evidenceFocus === "direct-lock")?.focused,true);

const investigated = structuredClone(project);
investigated.evidence.nodes.push(
  {stage:"N4",nodeId:"prep",status:"passed",group:group.id,parentArtifacts:[],artifacts:{hash:digest,
    round:1,step:{index:1,status:"understood",durationMs:3}}},
  {stage:"N4",nodeId:"measure",status:"passed",group:group.id,parentArtifacts:[{nodeId:"prep",hash:digest}],
    artifacts:{hash:digest2,round:1,step:{index:5,status:"information_loss",id:"d1",source:"source_sampled",
      checked:4096,domainSize:"18446744073709551616",ambiguousBuckets:2,buckets:2,minimumWorstError:"1",
      maxError:"2",tolerance:"0",repairBits:2,durationMs:7,usage:{inputTokens:17,outputTokens:0},
      requestHash:digest2,responseHash:digest3,reason:"PRIVATE_REASON"}}},
  {stage:"N4",nodeId:"call",status:"passed",group:group.id,parentArtifacts:[{nodeId:"measure",hash:digest2}],
    artifacts:{hash:digest3,round:1,attempt:1,durationMs:11}},
);
viewer.render({project:investigated,group,attempt:candidate});
byText("研究与提案调用").click();
assert.match(body.textContent,/N4 · 深研第 1 步 · 理解原理 已记录.*阶段结果 已记录原理.*耗时 3 ms/);
byText("深研第 5 步").click();
assert.match(body.textContent,/N4 · 深研第 5 步 · 数学检验 · d1 已记录.*阶段结果 发现信息丢失/);
assert.match(body.textContent,/原版参考抽样复核.*已检验点 4,096.*声明域点数 18,446,744,073,709,551,616/);
assert.match(body.textContent,/歧义桶 \/ 总桶 2 \/ 2.*解码最坏误差下界 1.*替代式最大观察误差 2.*声明容差 0.*低位修复建议 2 位/);
assert.match(body.textContent,/耗时 7 ms.*输入 token 17.*输出 token 0.*请求摘要.*响应记录摘要/);
assert.doesNotMatch(body.textContent,/PRIVATE_REASON/);
body.querySelectorAll("button").find(button => button.dataset.evidenceFocus === "call").click();
assert.match(body.textContent,/N4 · 提案调用.*提案调用 1.*耗时 11 ms/);

const app = fs.readFileSync(process.argv[2],"utf8");
vm.runInContext(app.slice(0,app.lastIndexOf("\nbindEvents();")),runtime);
const graphLayout = vm.runInContext("graphLayout",runtime);
const layout = graphLayout({
  externalInputs:["input/1","input/2"],
  nodes:[{id:"n1",inputs:["input/1"]},{id:"n2",inputs:[{source:"n1"}]}],
  output:"n2"
});
assert.equal(layout.points.get("input/2").rank,0);
assert.equal(layout.points.get("n1").rank,1);
assert.equal(layout.points.get("n2").rank,2);

assert.equal(viewer.validate({groups:[group]}),false);
viewer.render({project:{groups:[group]},group});
assert.equal(panel.hidden,true);
assert.equal(link.hidden,true);
assert.equal(body.textContent,"");
"""


class StudioRunEvidenceTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "Node.js is unavailable")
    def test_nodes_follow_recorded_artifacts_and_keep_unmeasured_fields_unknown(self):
        subprocess.run(
            [
                "node",
                "-e",
                _BROWSER_FIXTURE,
                str(_ASSET),
                str(_ASSET.with_name("app.js")),
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=10,
        )

    def test_published_v2_evidence_matches_its_json_schemas(self):
        try:
            from jsonschema import Draft202012Validator
        except ImportError:
            self.skipTest("Optional jsonschema dependency is unavailable")

        page = (_ROOT / "docs/studio/workflow-v2.html").read_text(encoding="utf-8")
        embedded = re.search(
            r'<script type="application/json" id="studio-data">(.*?)</script>',
            page,
            re.DOTALL,
        )
        self.assertIsNotNone(embedded)
        evidence = json.loads(embedded[1])["cases"][0]["evidence"]
        delivery = {
            "version": 2,
            "id": evidence["runId"],
            "protocolHash": evidence["protocolHash"],
            "runtimeHash": evidence["runtimeHash"],
        }

        def validator(name, instance):
            schema = json.loads(
                (_ROOT / "docs/contracts" / f"{name}.schema.json").read_text(
                    encoding="utf-8"
                )
            )
            Draft202012Validator.check_schema(schema)
            checked = Draft202012Validator(schema)
            checked.validate(instance)
            return checked

        envelope = validator("delivery-v2", delivery)
        self.assertFalse(envelope.is_valid({**delivery, "unexpected": None}))
        self.assertFalse(envelope.is_valid({**delivery, "runtimeHash": "unrecorded"}))

        nodes = validator("nodes-v1", evidence)
        damaged = deepcopy(evidence)
        failed = next(row for row in damaged["nodes"] if row["stage"] == "N11")
        failed["failureClass"] = "unrecognized_anonymous_failure"
        self.assertFalse(nodes.is_valid(damaged))

        damaged = deepcopy(evidence)
        damaged["nodes"][0]["artifacts"]["unexpected"] = None
        self.assertFalse(nodes.is_valid(damaged))

        damaged = deepcopy(evidence)
        artifact = next(
            row["artifacts"] for row in damaged["nodes"] if row["stage"] == "N11"
        )
        next(row for row in damaged["nodes"] if row["stage"] == "N0")["artifacts"] = (
            artifact
        )
        self.assertFalse(nodes.is_valid(damaged))
