"use strict";

const StudioRunEvidence = (() => {
  const stages = {
    N0:"规格冻结", N1:"基线复现", N2:"语义与图", N3:"成本热点",
    N4:"提案调用", N5:"静态检查", N6:"局部探针", N7:"开发评测",
    N8:"双轨筛选", N9:"结构复核", N10:"全组锁定", N11:"独立验收"
  };
  const statuses = {passed:"通过",failed:"失败",blocked:"阻断",cancelled:"取消",unknown:"未记录"};
  const dispositions = {received:"已返回",transport_error:"传输失败",interrupted:"中断"};
  const failures = {
    not_measured:"未测量", invalid:"候选无效", duplicate:"重复候选", compile_failed:"编译失败",
    compile_error:"编译异常", quality_failed:"画质未达标", execution_error:"执行错误",
    evaluation_error:"评测异常", interrupted:"执行中断", timeout:"执行超时",
    transport_error:"传输失败", invalid_measurement:"测量结果无效", infra_error:"执行环境异常",
    missing_breakdown:"无资源分项测量", not_cheaper:"候选代理成本未低于原版",
    no_valid_graph:"未产出有效候选图", cost_mismatch:"独立评测成本与锁定值不一致",
    exact_required:"未达到锁定的逐位一致门槛", inconsistent_exact:"误差与逐位一致声明矛盾",
    audit_execution_failed:"独立留出执行失败", audit_interrupted:"独立留出中断",
    retained_original:"记录保留原版", incomplete_evidence:"独立证据缺失"
  };
  const identityFields = {
    runId:"运行 ID", protocolHash:"协议摘要", runtimeHash:"运行时摘要", evaluatorHash:"评估器摘要",
    baselineHash:"基线摘要", strategyHash:"策略摘要", objectiveHash:"目标摘要", workerHash:"执行器摘要"
  };
  const selections = new Map();
  const unavailable = "未记录";

  function el(tag, text, className) {
    const node = document.createElement(tag);
    if (text != null) node.textContent = text;
    if (className) node.className = className;
    return node;
  }

  function object(value) {
    return value && typeof value === "object" && !Array.isArray(value) ? value : {};
  }

  function rows(value) {
    return Array.isArray(value) ? value.filter(item => Object.keys(object(item)).length) : [];
  }

  function known(map, key) {
    return typeof key === "string" && Object.hasOwn(map,key) ? map[key] : null;
  }

  function identifier(value) {
    return typeof value === "string" && /^[a-zA-Z0-9][a-zA-Z0-9_.:/-]{0,127}$/.test(value) ? value : null;
  }

  function digest(value) {
    return typeof value === "string" && /^[0-9a-f]{64}$/.test(value) ? value : null;
  }

  function time(value) {
    return typeof value === "string" && /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d)$/.test(value)
      ? value : null;
  }

  function finite(value) {
    return Number.isFinite(value) && value >= 0;
  }

  function number(value, unit = "") {
    return finite(value) ? value.toLocaleString("zh-CN",{maximumFractionDigits:4}) + unit : unavailable;
  }

  function measurement(value, unit = "") {
    return finite(value) ? number(value,unit) : null;
  }

  function failure(value) {
    return known(failures,value) ?? identifier(value);
  }

  function code(value) {
    return value ? el("code",value) : null;
  }

  function status(value) {
    const state = known(statuses,value) ? value : "unknown";
    return el("span",statuses[state],"evidence-status " + state);
  }

  function button(title, action, className) {
    const control = el("button",title,className);
    control.type = "button";
    control.addEventListener("click",action);
    return control;
  }

  function facts(entries) {
    const list = el("dl",null,"evidence-facts");
    for (const [key,value] of entries) {
      const item = el("div");
      const content = el("dd");
      if (value instanceof Node) content.append(value);
      else content.textContent = value ?? unavailable;
      item.append(el("dt",key),content);
      list.append(item);
    }
    return list;
  }

  function detail(title, ...content) {
    const panel = el("details",null,"evidence-disclosure");
    panel.append(el("summary",title),...content);
    return panel;
  }

  function section(title,className) {
    const panel = el("section",null,className);
    panel.append(el("h3",title));
    return panel;
  }

  function aggregate(items, field, unit = "") {
    const values = items.map(item => item[field]).filter(finite);
    if (!values.length) return unavailable;
    const total = values.reduce((sum,value) => sum + value,0);
    const coverage = values.length === items.length ? "" : `（${values.length}/${items.length} 条已记录）`;
    return number(total,unit) + coverage;
  }

  function sampleText(audit) {
    const unit = audit.sampleUnit === "对帧" ? " 对帧" : audit.sampleUnit === "个样本" ? " 个样本" : "";
    return measurement(audit.pairs,unit);
  }

  function errorText(reading) {
    return ["mae","p99","max"].map(key => number(object(reading.error)[key])).join(" / ");
  }

  function evaluationPanel(project,group,attempt,slot) {
    const panel = section("当前候选的评估证据","evidence-evaluation");
    const subject = attempt?.id ?? "original";
    const matches = subject === group.locked;
    const developed = attempt ?? project.baseline;
    const audit = object(group.audit);
    const probe = object(slot);
    const records = [
      ["开发评测", developed?.passes === true ? "已通过" : developed?.passes === false ? "未通过" : unavailable,
        [["逐位一致", developed?.exact === true ? "是" : developed?.exact === false ? "否" : null],
         ["误差 MAE / P99 / 最大",developed ? errorText(developed) : null],
         ["资源代理",measurement(developed?.cost)]]],
      ["局部探针",known(statuses,probe.probeStatus) ?? unavailable,[]],
      ["独立留出",matches && known({passed:"通过",failed:"未通过",execution_error:"执行失败",unverified:"证据不足"},audit.outcome) || unavailable,
        [["锁定版本",identifier(group.locked)],["已测样本",matches ? sampleText(audit) : null],
         ["误差 MAE / P99 / 最大",matches && audit.cost != null ? errorText(audit) : null],
         ["最终保留",identifier(group.retained)]]],
      ["硬件验证","未提供硬件测量",[]]
    ];
    const grid = el("div",null,"evidence-eval-grid");
    for (const [name,result,entries] of records) {
      const card = el("article",null,"evidence-assessment");
      card.append(el("h4",name),el("strong",result));
      if (entries.length) card.append(facts(entries));
      grid.append(card);
    }
    panel.append(grid);
    return panel;
  }

  function tracePanel(calls,slots) {
    const panel = section("模型与工具开销","evidence-costs");
    panel.append(facts([
      ["模型调用记录",number(calls.length," 次")],
      ["模型调用耗时",aggregate(calls,"durationMs"," ms")],
      ["输入 token",aggregate(calls,"inputTokens")],
      ["输出 token",aggregate(calls,"outputTokens")],
      ["请求体",aggregate(calls,"requestBytes"," B")],
      ["响应体",aggregate(calls,"responseBytes"," B")],
      ["候选累计耗时",aggregate(slots,"elapsedMs"," ms")],
      ["候选累计编译耗时",aggregate(slots,"compileMs"," ms")]
    ]));
    if (calls.length) {
      const table = el("table",null,"evidence-table");
      const headers = ["轮次","调用","结果","耗时","请求 / 响应","输入 / 输出 token"];
      const heading = el("tr");
      for (const title of headers) {
        const column = el("th",title);
        column.scope = "col";
        heading.append(column);
      }
      const head = el("thead");
      head.append(heading);
      const body = el("tbody");
      for (const call of calls) {
        const row = el("tr");
        const values = [
          number(call.round),number(call.retry),known(dispositions,call.disposition) ?? unavailable,
          number(call.durationMs," ms"), [number(call.requestBytes," B"),number(call.responseBytes," B")].join(" / "),
          [number(call.inputTokens),number(call.outputTokens)].join(" / ")
        ];
        row.append(...values.map(value => el("td",value)));
        body.append(row);
      }
      table.append(head,body);
      const scroll = el("div",null,"evidence-table-scroll");
      scroll.append(table);
      panel.append(detail("查看逐次模型调用",scroll));
    }
    return panel;
  }

  function scopeKey(evidence,group) {
    return [evidence.runId,group].join("|");
  }

  function drawNodes(context,evidence,container) {
    const {group,attempt} = context;
    const candidate = attempt?.id ?? "original";
    const all = rows(evidence.nodes).filter(node => known(stages,node.stage) && identifier(node.nodeId));
    const byId = new Map(all.map(node => [node.nodeId,node]));
    const inScope = all.filter(node => node.group == null || node.group === group.id);
    const byStage = new Map(Object.keys(stages).map(stage => [stage,[]]));
    for (const node of inScope) byStage.get(node.stage).push(node);
    const key = scopeKey(evidence,group.id);
    const previous = selections.get(key);
    const stage = previous?.stage ?? (byStage.get("N11").length ? "N11" : inScope.at(-1)?.stage);
    const stageRows = byStage.get(stage) ?? [];
    const selected = stageRows.find(node => node.nodeId === previous?.nodeId)
      ?? stageRows.find(node => node.candidateId === candidate) ?? stageRows[0];
    const section = el("section",null,"evidence-node-section");
    section.append(el("h3","流程节点记录"));
    const tabs = el("div",null,"evidence-stage-picker");
    tabs.setAttribute("role","group");
    tabs.setAttribute("aria-label","按阶段查看记录");
    const select = (targetStage,targetId,focusKey) => {
      selections.set(key,{stage:targetStage,nodeId:targetId});
      drawNodes(context,evidence,container);
      if (focusKey) {
        const control = Array.from(container.querySelectorAll("button"))
          .find(item => item.dataset.evidenceFocus === focusKey);
        control?.focus({preventScroll:true});
      }
    };
    for (const [id,items] of byStage) {
      const control = button(null,() => select(id,null,id),"evidence-stage");
      control.dataset.evidenceFocus = id;
      control.disabled = !items.length;
      control.setAttribute("aria-pressed",String(id === stage));
      control.append(el("small",id),el("strong",stages[id]));
      const states = Object.keys(statuses).map(name =>
        [name,items.filter(item => (known(statuses,item.status) ? item.status : "unknown") === name).length]
      );
      const counts = states.filter(([,count]) => count).map(([name,count]) => statuses[name] + " " + count);
      control.append(el("span",counts.length ? counts.join(" / ") : unavailable));
      tabs.append(control);
    }
    section.append(tabs);
    if (selected) {
      const flow = el("div",null,"evidence-node-flow");
      const list = el("div",null,"evidence-node-list");
      list.setAttribute("role","group");
      list.setAttribute("aria-label",stages[stage] + "节点记录");
      for (const node of stageRows) {
        const label = [identifier(node.group) ?? "全组",identifier(node.candidateId)].filter(Boolean).join(" · ");
        const control = button(label,() => select(stage,node.nodeId,node.nodeId),"evidence-node-choice");
        control.dataset.evidenceFocus = node.nodeId;
        control.setAttribute("aria-pressed",String(node === selected));
        control.append(status(node.status));
        list.append(control);
      }
      const goToParent = parent => {
        const targetGroup = parent.group ?? group.id;
        if (targetGroup === group.id) {
          select(parent.stage,parent.nodeId,parent.nodeId);
        } else if (context.project.groups.some(item => item.id === targetGroup)) {
          selections.set(scopeKey(evidence,targetGroup),{stage:parent.stage,nodeId:parent.nodeId});
          context.onGroup(targetGroup);
        }
      };
      flow.append(list,nodePanel(selected,byId,context,goToParent));
      section.append(flow);
    }
    container.replaceChildren(section);
  }

  function artifactFacts(stage, data) {
    const yesNo = value => value === true ? "是" : value === false ? "否" : null;
    const split = {development:"开发集",fixed_probes:"固定探针",holdout:"独立留出"};
    const measurements = {
      logic:"逻辑",routing:"布线",memory:"存储",traffic:"访存"
    };
    const resources = Object.entries(object(data.components)).filter(([key,value]) =>
      known(measurements,key) && finite(value)
    ).map(([key,value]) => [measurements[key],number(value)]);
    const reading = object(data.reading);
    const count = measurement(data.sampleCount, data.sampleUnit === "frame_pairs" ? " 对帧" : " 个样本");
    const qualification = {
      holdout_qualified:"独立留出达到门槛",smoke:"脚本流程验收",unqualified:"未通过验收"
    };
    const details = {
      N0:[["总槽位",measurement(data.slots)],["选择规则",identifier(data.selection)]],
      N1:[["原版资源代理",measurement(data.cost)],["基线复现次数",measurement(data.reproductions)]],
      N3:[["代理单位",identifier(data.unit)],...resources,["硬件测量",null]],
      N4:[["轮次",measurement(data.round)],["提案调用",measurement(data.attempt)],
          ["耗时",measurement(data.durationMs," ms")],["输入 token",measurement(data.inputTokens)],
          ["输出 token",measurement(data.outputTokens)]],
      N5:[["记录父项",identifier(data.parent)]],
      N6:[["测量来源",known(split,data.split)],["正式证明",null]],
      N7:[["测量来源",known(split,data.split)],["代理单位",identifier(data.unit)],
          ["候选资源代理",measurement(reading.cost)],["误差 MAE / P99 / 最大",data.reading ? errorText(reading) : null],
          ["编译耗时",measurement(data.compileMs," ms")]],
      N8:[["满足画质及降成本",yesNo(data.eligible)],["原版资源代理",measurement(data.baselineCost)]],
      N9:[["记录父项",identifier(data.parent)]],
      N10:[["锁定项",identifier(data.id)],["锁定资源代理",measurement(data.cost)],
           ["要求逐位一致",yesNo(data.require_exact)],["全组槽位已完成",yesNo(data.allSlotsComplete)]],
      N11:[["测量来源",known(split,data.split)],["已测样本",count],["验收范围",known(qualification,data.releaseState)],
           ["最终保留",identifier(data.retained)],["回退",yesNo(data.fallback)],
           ["有效资源代理",measurement(data.effectiveCost)],["硬件测量",null]],
    };
    return details[stage] ?? [];
  }

  function nodePanel(node, byId, context, goToParent) {
    const panel = el("article",null,"evidence-node-detail");
    panel.setAttribute("aria-live","polite");
    const tool = object(node.toolIdentity);
    const heading = el("div",null,"evidence-node-heading");
    heading.append(el("h4",node.stage + " · " + stages[node.stage]),status(node.status));
    panel.append(heading);
    const data = object(node.artifacts);
    panel.append(facts([
      ["记录 ID",code(identifier(node.nodeId))],
      ["策略组",identifier(node.group) ?? "全组"],
      ["候选",identifier(node.candidateId)],
      ["执行者",identifier(node.owner)],
      ["执行工具",[identifier(tool.id),identifier(tool.version)].filter(Boolean).join(" · ") || null],
      ["工具配置摘要",code(digest(tool.configHash))],
      ["开始",time(node.startedAt)],
      ["结束",time(node.endedAt)],
      ...(node.status !== "passed" || node.failureClass ? [["原因",failure(node.failureClass)]] : []),
      ...artifactFacts(node.stage,data)
    ]));
    if (node.group === context.group.id && context.group.attempts.some(item => item.id === node.candidateId)) {
      panel.append(button("查看候选 " + node.candidateId,() => context.onCandidate(node.candidateId),"evidence-link-button"));
    }
    const parents = rows(node.parentArtifacts).filter(parent => identifier(parent.nodeId) && digest(parent.hash));
    if (parents.length) {
      panel.append(el("h5","上游证据"));
      const refs = el("ul",null,"evidence-parents");
      for (const parent of parents) {
        const target = byId.get(parent.nodeId);
        const row = el("li");
        if (target) row.append(button(target.stage + " · " + parent.nodeId,() => goToParent(target),"evidence-link-button"));
        else row.append(el("span",parent.nodeId));
        row.append(code(parent.hash));
        refs.append(row);
      }
      panel.append(refs);
    }
    const artifacts = Object.entries(data)
      .filter(([key,value]) => identifier(key) && digest(value))
      .map(([key,value]) => [key === "hash" ? "节点产物摘要" : key,code(value)]);
    if (artifacts.length) panel.append(detail("查看产物摘要",facts(artifacts)));
    return panel;
  }

  function slotPanel(context,slot) {
    if (!slot) return null;
    const title = "候选 " + slot.id + " 的槽位记录";
    const parent = identifier(slot.parent);
    const usable = parent && (parent === "original" || context.group.attempts.some(item => item.id === parent));
    const fields = facts([
      ["记录父项",usable ? button(parent,() => context.onCandidate(parent),"evidence-link-button") : parent],
      ["候选图摘要",code(digest(slot.graphHash))],
      ["结构摘要",code(digest(slot.structureHash))],
      ["开始",time(slot.startedAt)],
      ["结束",time(slot.endedAt)],
      ["累计耗时",measurement(slot.elapsedMs," ms")],
      ["编译耗时",measurement(slot.compileMs," ms")],
      ["失败分类",failure(slot.failureClass)]
    ]);
    const operations = {normalize:"规范化",evaluate:"开发评测"};
    const outcomes = {completed:"完成",adapter_error:"适配器异常",invalid:"无效"};
    const steps = rows(slot.steps).filter(step => known(operations,step.operation));
    if (!steps.length) return detail(title,fields);
    const list = el("ol",null,"evidence-slot-steps");
    for (const step of steps) {
      const outcome = known(outcomes,step.outcome) ?? failure(step.outcome) ?? unavailable;
      list.append(el("li",[
        known(operations,step.operation),
        finite(step.attempt) ? "尝试 " + number(step.attempt) : null,
        outcome,
        measurement(step.elapsedMs," ms")
      ].filter(Boolean).join(" · ")));
    }
    return detail(title,fields,el("h5","已记录的执行步骤"),list);
  }

  function validate(project) {
    if (project.evidence == null) return false;
    const evidence = object(project.evidence);
    const invalid = () => new Error("运行证据缺失节点、有效摘要或实际依赖。");
    if (evidence.version !== 1 || !identifier(evidence.runId) || !Array.isArray(evidence.nodes) ||
        !evidence.nodes.length || evidence.nodes.length > 50000) throw invalid();
    const groups = new Set(project.groups.map(group => group.id));
    const nodes = new Map();
    const successors = new Map();
    const degree = new Map();
    for (const node of evidence.nodes) {
      const id = identifier(node?.nodeId);
      if (!id || nodes.has(id) || !known(stages,node.stage) || !known(statuses,node.status) ||
          (node.group != null && !groups.has(node.group)) || !digest(node.artifacts?.hash) ||
          !Array.isArray(node.parentArtifacts)) throw invalid();
      nodes.set(id,node);
      successors.set(id,[]);
      degree.set(id,node.parentArtifacts.length);
    }
    for (const [id,node] of nodes) {
      const parents = new Set();
      for (const reference of node.parentArtifacts) {
        const parent = nodes.get(reference?.nodeId);
        if (!parent || parent === node || parents.has(parent.nodeId) ||
            parent.artifacts.hash !== reference.hash) throw invalid();
        parents.add(parent.nodeId);
        successors.get(parent.nodeId).push(id);
      }
    }
    const ready = Array.from(degree).filter(([,count]) => count === 0).map(([id]) => id);
    for (let index = 0; index < ready.length; index++) {
      for (const id of successors.get(ready[index])) {
        const count = degree.get(id) - 1;
        degree.set(id,count);
        if (count === 0) ready.push(id);
      }
    }
    if (ready.length !== nodes.size) throw invalid();
    return true;
  }

  function render(context) {
    const {project,group,attempt} = context;
    const evidence = object(project.evidence);
    const panel = document.getElementById("run-evidence");
    const link = document.getElementById("run-evidence-link");
    const body = document.getElementById("run-evidence-body");
    const available = evidence.version === 1 && identifier(evidence.runId) && Array.isArray(evidence.nodes);
    panel.hidden = !available;
    link.hidden = !available;
    if (!available) {
      body.replaceChildren();
      return;
    }
    document.getElementById("run-evidence-scope").textContent =
      `策略组 ${group.id} · 当前候选 ${attempt?.id ?? "原版"}`;
    const trace = object(evidence.trace);
    const calls = rows(trace.calls).filter(item => item.group === group.id);
    const slots = rows(trace.slots).filter(item => item.group === group.id);
    const selectedSlot = slots.find(slot => slot.id === attempt?.id);
    const policy = object(evidence.executionPolicy);
    const identity = object(evidence.identity);
    const identityRows = Object.entries(identityFields).map(([key,label]) =>
      [label,code(key === "runId" ? identifier(evidence.runId) : digest(evidence[key] ?? identity[key]))]
    );
    const sources = Object.entries(object(identity.sources))
      .filter(([key,value]) => identifier(key) && digest(value))
      .map(([key,value]) => [key,code(value)]);
    const frozen = detail("查看冻结身份与执行策略",facts([
      ["执行边界",known({process:"独立进程",sandbox:"沙箱"},policy.mode)],
      ["超时上限",measurement(policy.timeoutSeconds," s")],
      ...identityRows,...sources
    ]));
    const workflow = el("div");
    drawNodes(context,evidence,workflow);
    body.replaceChildren(
      evaluationPanel(project,group,attempt,selectedSlot),
      workflow,
      tracePanel(calls,slots),
      ...[slotPanel(context,selectedSlot),frozen].filter(Boolean)
    );
  }

  return {render,validate};
})();
