"""Exercise the offline evidence panel with synthetic records and no browser service."""

from pathlib import Path
import shutil
import subprocess
import unittest


_ASSET = Path(__file__).resolve().parents[1] / "ispopt/studio/web/run-evidence.js"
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
            ["node", "-e", _BROWSER_FIXTURE, str(_ASSET)],
            check=True,
            capture_output=True,
            text=True,
            timeout=10,
        )
