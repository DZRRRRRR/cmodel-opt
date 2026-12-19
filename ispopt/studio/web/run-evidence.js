"use strict";

const StudioRunEvidence = (() => {
  const stages = {
    N0:"规格冻结", N1:"基线复现", N2:"语义与图", N3:"成本热点",
    N4:"研究与提案调用", N5:"静态检查", N6:"局部探针", N7:"开发评测",
    N8:"双轨筛选", N9:"结构复核", N10:"全组锁定", N11:"独立验收"
  };
  const statuses = {passed:"通过",failed:"失败",blocked:"阻断",cancelled:"取消",unknown:"未记录"};
  const dispositions = {received:"已返回",transport_error:"传输失败",interrupted:"中断"};
  const failures = {
    not_measured:"未测量", invalid:"候选无效", duplicate:"重复候选", compile_failed:"编译失败",
    compile_error:"编译异常", quality_failed:"画质未达标", execution_error:"执行错误",
    evaluation_error:"评测异常", interrupted:"执行中断", timeout:"执行超时",
    transport_error:"传输失败", invalid_response:"响应无效", invalid_measurement:"测量结果无效", infra_error:"执行环境异常",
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
  const costTerms = {
    logic:"逻辑代理",memory:"存储代理",routing:"布线代理",traffic:"访存代理",
    total:"总代价代理",boundary_interface:"边界接口"
  };
  const families = {
    cache:"缓存组织", fusion:"算子融合", arithmetic:"计算式", precision:"精度",
    representation:"数据表示", sampling:"采样", temporal:"时序",
    topology:"图拓扑", recomputation:"重算", other:"其他"
  };
  const invariants = {
    interface:"接口",iq:"IQ",border:"边界",phase:"相位",rounding:"舍入",
    signedness:"符号",saturation:"饱和",temporal_state:"时域状态",causality:"因果性",
    sample_exact:"样本逐位一致",quality_limits:"画质门槛",latency:"延迟",
    throughput:"吞吐",resource_budget:"资源预算",other:"其他"
  };
  const qualityTerms = {
    mae:"MAE",p99:"P99",max:"最大误差",passes:"开发门槛",exact:"逐位一致"
  };
  const pilotChecks = {
    real_project:"真实项目",isolated_evaluator:"评估器隔离",restricted_provider:"提案提供方受控",
    distinct_splits:"数据划分分离",independent_holdout:"独立留出",sample_contract:"样本合同",
    numeric_quality_limits:"数值画质门槛",operator_semantics:"算子语义约束",structured_design:"结构化设计",
    required_regressions:"冻结的回归项",proxy_breakdown:"代理资源分项",cost_risk_bound:"成本风险上限"
  };
  const researchPreparation = ["理解原理","建立数学模型","挑战设计假设","发明多种替代原理"];
  const researchOutcomes = {
    understood:"已记录原理",modeled:"已记录数学模型",challenged:"已质疑设计假设",invented:"已记录替代原理",
    information_loss:"发现信息丢失",decoder_violation:"发现解码器依赖违例",reference_mismatch:"参考式与原版读取不符",
    arithmetic_mismatch:"发现算术反例",supported:"声明条件下获得支持",concluded:"已提交筛选",duplicate:"重复检验",
    invalid_response:"响应无效",transport_error:"传输失败",interrupted:"执行中断"
  };
  const researchSources = {
    source_exhaustive:"原版参考穷举复核",source_sampled:"原版参考抽样复核",
    reference_mismatch:"原版参考复核不符",declared_subproblem:"模型声明的局部子问题"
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

  function signed(value) {
    return Number.isFinite(value)
      ? (value > 0 ? "+" : "") + value.toLocaleString("zh-CN",{maximumFractionDigits:4})
      : unavailable;
  }

  function failure(value) {
    return known(failures,value) ?? identifier(value);
  }

  function code(value) {
    return value ? el("code",value) : null;
  }

  function status(value, label) {
    const state = known(statuses,value) ? value : "unknown";
    return el("span",label ?? statuses[state],"evidence-status " + state);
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

  function table(headers,data) {
    const sheet = el("table",null,"evidence-table");
    const heading = el("tr");
    for (const title of headers) {
      const column = el("th",title);
      column.scope = "col";
      heading.append(column);
    }
    const head = el("thead");
    head.append(heading);
    const body = el("tbody");
    for (const values of data) {
      const row = el("tr");
      for (const value of values) {
        const cell = el("td");
        if (value instanceof Node) cell.append(value);
        else cell.textContent = value;
        row.append(cell);
      }
      body.append(row);
    }
    sheet.append(head,body);
    const scroll = el("div",null,"evidence-table-scroll");
    scroll.append(sheet);
    return scroll;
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
      const headers = ["轮次","调用","结果","耗时","请求 / 响应","输入 / 输出 token"];
      const data = calls.map(call => [
          number(call.round),number(call.retry),known(dispositions,call.disposition) ?? unavailable,
          number(call.durationMs," ms"), [number(call.requestBytes," B"),number(call.responseBytes," B")].join(" / "),
          [number(call.inputTokens),number(call.outputTokens)].join(" / ")
      ]);
      panel.append(detail("查看逐次模型调用",table(headers,data)));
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
      const counts = states.filter(([,count]) => count).map(([name,count]) =>
        (id === "N4" && name === "passed" ? "已完成" : statuses[name]) + " " + count);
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
        const call = researchCall(node);
        const label = call ? call.title : [identifier(node.group) ?? "全组",
          stage === "N4" ? "提案调用" : identifier(node.candidateId)].filter(Boolean).join(" · ");
        const control = button(label,() => select(stage,node.nodeId,node.nodeId),"evidence-node-choice");
        control.dataset.evidenceFocus = node.nodeId;
        control.setAttribute("aria-pressed",String(node === selected));
        control.append(status(node.status,call && node.status === "passed" ? "已记录" : null));
        list.append(control);
      }
      const goToParent = parent => {
        const targetGroup = parent.group ?? group.id;
        if (targetGroup === group.id) {
          select(parent.stage,parent.nodeId,parent.nodeId);
        } else if (context.project.groups.some(item => item.id === targetGroup)) {
          selections.set(scopeKey(evidence,targetGroup),{stage:parent.stage,nodeId:parent.nodeId});
          context.onGroup(targetGroup);
          const body = document.getElementById("run-evidence-body");
          Array.from(body.querySelectorAll("button"))
            .find(item => item.dataset.evidenceFocus === parent.nodeId)?.focus({preventScroll:true});
        }
      };
      flow.append(list,nodePanel(selected,byId,context,goToParent));
      section.append(flow);
    }
    container.replaceChildren(section);
  }

  function publicDecimal(value) {
    return typeof value === "string" && /^(?:0|[1-9][0-9]{0,19})$/.test(value)
      ? value.replace(/\B(?=(\d{3})+(?!\d))/g,",") : null;
  }

  function leadResearchCall(node) {
    const data = object(node.artifacts);
    const step = object(data.step);
    const nodeId = identifier(node.nodeId);
    if (node.stage !== "N4" || typeof StudioResearch === "undefined" ||
        !Number.isSafeInteger(data.round) || data.round < 1 ||
        !nodeId || !["lead","reviewer"].includes(step.role)) return null;
    const entry = StudioResearch.describeLeadStep(step);
    if (!entry || !entry.id.startsWith("r" + data.round + "a")) return null;
    const roundPath = "/r" + data.round + "/";
    if (!nodeId.endsWith(roundPath + "lead/" + step.index) &&
        !nodeId.endsWith(roundPath + step.role + "/" + step.index)) return null;
    return {
      id:entry.id,
      title:[entry.id,entry.role,entry.action].join(" · "),record:step,
      facts:[
        ["轮次",measurement(data.round)],["行动结果",entry.outcome[0]],["上游引用",entry.parents.join("、") || null],
        ["参考范围",entry.source],["已检验点",entry.checked],
        ["深研记录",entry.depth?.note],["说明",entry.scopeNote]
      ]
    };
  }

  function researchCall(node) {
    if (node.stage !== "N4") return null;
    const lead = leadResearchCall(node);
    if (lead) return lead;
    const data = object(node.artifacts);
    const step = object(data.step);
    const outcome = known(researchOutcomes,step.status);
    if (outcome && Number.isInteger(step.index) && step.index >= 1 && step.index <= 16) {
      const route = typeof step.id === "string" && /^d[1-8]$/.test(step.id) ? step.id : null;
      const phase = researchPreparation[step.index - 1] ?? (step.status === "concluded" ? "筛选算法结构" : "数学检验");
      return {
        title:["深研第 " + step.index + " 步",phase,route].filter(Boolean).join(" · "), record:step,
        facts:[
          ["轮次",measurement(data.round)],["阶段结果",outcome],["参考范围",known(researchSources,step.source)],
          ["已检验点",measurement(step.checked)],["声明域点数",publicDecimal(step.domainSize)],
          ["歧义桶 / 总桶",Number.isSafeInteger(step.ambiguousBuckets) && Number.isSafeInteger(step.buckets)
            ? number(step.ambiguousBuckets) + " / " + number(step.buckets) : null],
          ["解码最坏误差下界",publicDecimal(step.minimumWorstError)],
          ["替代式最大观察误差",publicDecimal(step.maxError)],["声明容差",publicDecimal(step.tolerance)],
          ["已测点上的低位修复建议", measurement(step.repairBits," 位")],
          ["同一可见值下替代式输出不同",step.decoderViolation === true ? "是" : null]
        ]
      };
    }
    const stage = object(data.stage);
    const phase = known({behavior:"从输入输出推导",critique:"对照原版质疑"},stage.phase);
    const disposition = known({completed:"调用完成",invalid_response:"响应无效",transport_error:"传输失败",interrupted:"执行中断"},stage.status);
    if (!phase || !disposition) return null;
    const selected = Array.isArray(data.selected) ? data.selected.filter(id => typeof id === "string" && /^r[1-4]$/.test(id)).slice(0,2) : [];
    return {title:"预研 · " + phase,record:stage,facts:[["阶段结果",disposition],
      ["入选路线",selected.join("、") || null]]};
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
    const call = researchCall(node);
    const heading = el("div",null,"evidence-node-heading");
    const title = call?.title ?? (node.stage === "N4" ? "提案调用" : stages[node.stage]);
    heading.append(el("h4",node.stage + " · " + title),status(node.status,call && node.status === "passed" ? "已记录" : null));
    panel.append(heading);
    const data = object(node.artifacts);
    const usage = object(call?.record.usage);
    const values = call ? [...call.facts,["耗时",measurement(call.record.durationMs," ms")],
      ["输入 token",measurement(usage.inputTokens)],["输出 token",measurement(usage.outputTokens)],
      ["请求字节",measurement(usage.requestBytes)],["响应字节",measurement(usage.responseBytes)]
    ].filter(([,value]) => value != null) : artifactFacts(node.stage,data);
    panel.append(facts([
      ["记录 ID",code(identifier(node.nodeId))],
      ["策略组",identifier(node.group) ?? "全组"],
      ["候选",identifier(node.candidateId)],
      ["执行者",identifier(node.owner)],
      ["执行工具",[identifier(tool.id),identifier(tool.version)].filter(Boolean).join(" · ") || null],
      ["工具配置摘要",code(digest(tool.configHash))],
      [node.stage === "N11" ? "监督器开启登记" : "开始",time(node.startedAt)],
      [node.stage === "N11" ? "监督器结果登记" : "结束",time(node.endedAt)],
      ...(node.status !== "passed" || node.failureClass ? [["原因",failure(node.failureClass)]] : []),
      ...values
    ]));
    if (node.stage === "N11") {
      panel.append(el("p","登记区间可能包含流程中断、恢复和产物写入。"));
    }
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
      .filter(([key,value]) => (call?.id ? key === "hash" : identifier(key)) && digest(value))
      .map(([key,value]) => [key === "hash" ? "节点产物摘要" : key,code(value)]);
    if (call) {
      for (const [label, value] of [["请求摘要",call.record.requestHash],["响应记录摘要",call.record.responseHash]]) {
        if (digest(value)) artifacts.push([label,code(value)]);
      }
    }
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

  function designPanel(slot) {
    const design = object(slot?.design);
    if (design.version !== 1 || design.scope !== "development_actual_parent" ||
        !known(families,design.structure_family)) return null;
    const panel = section("机制预测与开发观测","evidence-design");
    const expected = object(design.expected_delta);
    const observed = object(design.observed_delta);
    const terms = ["total","logic","memory","traffic"].filter(term =>
      Number.isFinite(expected[term]) || Number.isFinite(observed[term])
    );
    panel.append(el("p","变化量以实际父项为基准。负值表示代理成本下降。"));
    panel.append(table(
      ["资源项","预测变化","开发观测变化"],
      terms.map(term => [costTerms[term],signed(expected[term]),signed(observed[term])])
    ));
    const falsifier = object(design.falsifier);
    const result = object(design.falsifier_result);
    const operation = known({lt:"<",le:"≤",gt:">",ge:"≥",eq:"=",ne:"≠"},falsifier.op);
    const deltaTerm = typeof falsifier.metric === "string" && falsifier.metric.endsWith("_delta")
      ? known(costTerms,falsifier.metric.slice(0,-6)) : null;
    const metric = known(qualityTerms,falsifier.metric) ?? (deltaTerm ? deltaTerm + "变化" : null);
    const threshold = Number.isFinite(falsifier.threshold)
      ? falsifier.threshold.toLocaleString("zh-CN",{maximumFractionDigits:4}) : null;
    const verdict = known({
      falsified:"已反证",not_falsified:"在已测开发样本中未反证",unmeasured:"条件未测量"
    },result.status);
    panel.append(facts([
      ["结构机制",families[design.structure_family]],
      ["反证条件",metric && operation && threshold != null ? `${metric} ${operation} ${threshold}` : null],
      ["条件观测",Number.isFinite(result.observed) ? signed(result.observed) : null],
      ["反证状态",verdict],
    ]));
    const invariancePlan = Array.isArray(design.preserved_invariants)
      ? design.preserved_invariants.map(key => known(invariants,key)).filter(Boolean) : [];
    const pathHashes = Array.isArray(design.path_hashes) ? design.path_hashes.filter(digest) : [];
    panel.append(detail("查看假设与受影响路径摘要",facts([
      ["计划保持",invariancePlan.join("、") || null],
      ["假设摘要",code(digest(design.design_hash))],
      ...pathHashes.map((value,index) => [`路径 ${index + 1}`,code(value)])
    ])));
    return panel;
  }

  function assurancePanel(slot, controls, baselineChecks) {
    const checks = object(slot?.checks ?? (slot ? null : baselineChecks));
    const history = object(slot?.historicalGates);
    if (!Object.keys(checks).length && !Object.keys(history).length && controls.version !== 1) return null;
    const panel = section("开发回归与成本不确定度","evidence-assurance");
    const checkUnit = checks.sampleUnit ?? controls.sampleUnit;
    const unit = checkUnit === "frame_pairs" ? " 对帧" : checkUnit === "samples" ? " 个样本" : "";
    const risk = object(checks.costUncertainty);
    const methods = {sensitivity:"敏感性",calibration:"校准",upper_bound:"上界"};
    const within = value => value === true ? "满足上限" : value === false ? "超过上限" : null;
    const riskValue = value => measurement(finite(value) ? value * 100 : null,"%");
    panel.append(facts([
      ["冻结开发覆盖",measurement(controls.developmentSamples,unit)],
      ["实测开发覆盖",measurement(checks.sampleCount,unit)],
      ["相对成本不确定度",riskValue(risk.relative)],
      ["不确定度方法",known(methods,risk.method)],
      ["冻结不确定度上限",riskValue(controls.maxRelativeCostUncertainty)],
      ["成本判断",within(checks.withinCostRisk)],
    ]));
    if (Object.keys(history).length) {
      panel.append(el("h4","既往失败门槛的开发复测"));
      panel.append(facts([
        ["先前失败",measurement(history.previouslyFailed," 项")],
        ["此次通过",measurement(history.passed," 项")],
        ["此次仍失败",measurement(history.failed," 项")],
        ["此次未测",measurement(history.unmeasured," 项")],
      ]));
    }
    const cases = rows(controls.regressions).filter(item => digest(item.caseHash));
    if (cases.length) {
      const readings = object(checks.observed);
      const failed = new Set(Array.isArray(checks.failed) ? checks.failed : []);
      const metrics = cases.map(item => {
        const value = readings[item.caseHash];
        return [
          code(item.caseHash),known(qualityTerms,item.metric) ?? unavailable,number(item.limit),
          number(value),finite(value) ? (failed.has(item.caseHash) ? "未通过" : "通过") : unavailable,
        ];
      });
      panel.append(detail("查看冻结的局部回归项",table(["样本摘要","度量","上限","实测","状态"],metrics)));
    }
    return panel;
  }

  function semanticPanel(profile) {
    if (profile.version !== 1) return null;
    const representation = known({
      declared_dag:"声明计算 DAG",point_kernel:"逐点内核",native_opaque:"仅有适配器原生表示"
    },profile.representation);
    const topology = object(profile.topology);
    const reads = object(profile.reads);
    const formats = object(profile.formats);
    const contracts = object(profile.contracts);
    const hotspots = object(profile.hotspots);
    const resolution = object(profile.resolution);
    const contractLabels = {boundary:"边界",state:"状态",rounding:"舍入",saturation:"饱和"};
    const declared = {declared:"已声明",unspecified:"未声明"};
    const limitations = {
      equivalence_unproven:"等价性尚未证明",rtl_and_physical_area_unmeasured:"RTL 和物理面积未测量",
      unsupported_native_graph:"原生表示暂未解析",source_reads_are_lexical:"源码读取为词法统计",
      reachability_uses_declared_edges:"可达性根据声明的边计算",
      physical_consumers_unavailable:"物理读取关系未提供",
      physical_consumers_from_schedule_proxy:"读取关系来自调度代理",
      boundary_contract_unspecified:"边界契约未声明",state_contract_unspecified:"状态契约未声明",
      rounding_contract_unspecified:"舍入契约未声明",saturation_contract_unspecified:"饱和契约未声明"
    };
    const notes = Array.isArray(profile.limitations)
      ? profile.limitations.map(item => known(limitations,item)).filter(Boolean) : [];
    const components = Object.entries(object(hotspots.componentProxy)).filter(([key,value]) =>
      known(costTerms,key) && finite(value)
    ).map(([key,value]) => [costTerms[key],number(value)]);
    const bits = rows(formats.bitWidths).filter(item => finite(item.bits) && finite(item.nodes))
      .map(item => `${item.bits} 位 × ${item.nodes} 节点`);
    return detail("查看基线语义、结构与资源热点",facts([
      ["结构表示",representation],["总节点",measurement(topology.nodeCount)],
      ["可达节点",measurement(topology.activeNodeCount)],
      ["绕过节点",measurement(topology.bypassedNodeCount)],
      ["输入帧",measurement(topology.inputFrameCount)],
      ["节点位宽",bits.join("、") || null],
      ["源码下标引用",measurement(reads.literalIndexReferences)],
      ["动态下标位置",measurement(reads.dynamicIndexSites)],
      ["未解析端口",measurement(reads.unresolvedSourcePorts)],
      ...Object.entries(contractLabels).map(([key,label]) => [label,known(declared,contracts[key])]),
      ["代理分项最大",known(costTerms,hotspots.largestComponent)],...components,
      ["调度读取证据",known({llvm_schedule_proxy:"LLVM 调度代理",unavailable:"未提供"},reads.physicalEvidence)],
      ["单并行通道峰值读取端口",measurement(hotspots.maxStageReadPortsPerLane)],
      ["单并行通道峰值逻辑代理",measurement(hotspots.maxStageLogicPerLane)],
      ["峰值复制缓存代理",measurement(hotspots.peakReplicatedCacheBits," bit")],
      ["代理画幅",finite(resolution.width) && finite(resolution.height)
        ? `${resolution.width} × ${resolution.height}${resolution.conflict ? "（记录规格冲突）" : ""}` : null],
      ["画幅依据",known({
        proxy_configuration:"代理配置",proxy_measurement:"代理测量",
        qualification_declaration:"合格范围声明",unavailable:"未提供"
      },resolution.basis)],
      ["证据范围",notes.join("。") || null],
      ["结构摘要",code(digest(profile.structureHash))]
    ]));
  }

  function candidateControl(context, id) {
    return id === "original" || context.group.attempts.some(item => item.id === id)
      ? button(id === "original" ? "原版" : id,() => context.onCandidate(id),"evidence-link-button")
      : null;
  }

  function axisLabel(axis) {
    if (typeof axis !== "string") return null;
    const [type,key] = axis.split(".");
    if (type === "proxy") return known(costTerms,key);
    if (type === "error") return known(qualityTerms,key);
    return null;
  }

  function frontierPanel(evidence,context) {
    const entry = object(object(evidence.frontiers)[context.group.id]);
    const final = object(entry.final);
    const lanes = object(final.lanes);
    if (!lanes.sample_exact || !lanes.bounded_quality) return null;
    const panel = section("全预算非支配集","evidence-frontiers");
    panel.append(el("p","同轨候选按相同的指标集合比较。"));
    for (const [key,label] of [["sample_exact","样本逐位一致轨"],["bounded_quality","画质有界轨"]]) {
      const lane = object(lanes[key]);
      panel.append(facts([[label,
        `开发通过 ${number(lane.passing_count)} 项 · 非支配 ${number(lane.frontier_count)} 项`
      ]]));
      const groups = rows(lane.cohorts);
      if (groups.length) {
        const comparison = el("ul",null,"evidence-cohorts");
        for (const cohort of groups) {
          const members = Array.isArray(cohort.members)
            ? cohort.members.map(id => candidateControl(context,id)).filter(Boolean) : [];
          if (!members.length) continue;
          const axes = Array.isArray(cohort.axes) ? cohort.axes.map(axisLabel).filter(Boolean) : [];
          const row = el("li");
          const candidates = el("div",null,"evidence-cohort-members");
          candidates.append(...members);
          row.append(el("strong",axes.join("、") || "指标未记录"),candidates);
          comparison.append(row);
        }
        if (comparison.childElementCount) {
          panel.append(detail("查看" + label + "的非支配候选",comparison));
        }
      }
    }
    const routes = object(final.lock_routes);
    const cheapest = object(routes.cheapest);
    const exact = object(routes.exact_preferred);
    const actualPolicy = known({"cheapest":"最低成本","exact-preferred":"样本精确优先"},context.project.selection);
    const choices = [["最低成本规则",cheapest],["样本精确优先规则",exact]];
    const rowsByPolicy = [["本次冻结规则",actualPolicy],["实际锁定",candidateControl(context,context.group.locked)]];
    for (const [name,route] of choices) {
      rowsByPolicy.push([name,candidateControl(context,route.selected)]);
      const ties = Array.isArray(route.ties_before_id)
        ? route.ties_before_id.map(id => candidateControl(context,id)).filter(Boolean) : [];
      if (ties.length > 1) {
        const group = el("div",null,"evidence-cohort-members");
        group.append(...ties);
        rowsByPolicy.push([name + "排序并列",group]);
      }
    }
    if (typeof cheapest.selected === "string" && typeof exact.selected === "string") {
      rowsByPolicy.push(["两条规则的锁定项",cheapest.selected === exact.selected ? "相同" : "不同"]);
    }
    panel.append(detail("查看实际锁定与两条规则的选择",facts(rowsByPolicy)));
    return panel;
  }

  function readinessPanel(readiness) {
    if (readiness.version !== 1 || typeof readiness.ready !== "boolean") return null;
    const checks = rows(readiness.checks)
      .filter(item => known(pilotChecks,item.id) && typeof item.passed === "boolean");
    if (!checks.length) return null;
    const entries = checks.map(item => [pilotChecks[item.id],item.passed ? "已满足" : "缺口"]);
    const missing = checks.filter(item => !item.passed).length;
    const disposition = readiness.ready ? "已满足" : `有 ${missing} 项缺口`;
    return detail("工程接入前置条件 · " + disposition,
      el("p","接入条件只覆盖这次流程的工程证据。硬件验证在独立记录中评估。"),facts(entries));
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
    const baselineNode = rows(evidence.nodes).find(node => node.stage === "N1");
    const checks = object(baselineNode?.artifacts).checks;
    const semantic = semanticPanel(object(evidence.semantics));
    const prediction = designPanel(selectedSlot);
    const assurance = assurancePanel(selectedSlot,object(evidence.assurance),attempt ? null : checks);
    const frontier = frontierPanel(evidence,context);
    const readiness = readinessPanel(object(evidence.readiness));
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
      ...[prediction,assurance,frontier].filter(Boolean),
      workflow,
      tracePanel(calls,slots),
      ...[slotPanel(context,selectedSlot),semantic,readiness,frozen].filter(Boolean)
    );
  }

  function leadRecords(project,group) {
    const records = new Map();
    for (const node of rows(project.evidence?.nodes)) {
      if (node.group !== group.id) continue;
      const call = leadResearchCall(node);
      if (call) records.set(call.id,node.nodeId);
    }
    return records;
  }

  function openNode(context,nodeId) {
    const {project,group} = context;
    const evidence = object(project.evidence);
    const node = rows(evidence.nodes).find(row => row.nodeId === nodeId && row.group === group.id);
    if (!node || !known(stages,node.stage)) return;
    selections.set(scopeKey(evidence,group.id),{stage:node.stage,nodeId});
    render(context);
    const body = document.getElementById("run-evidence-body");
    const control = Array.from(body.querySelectorAll("button"))
      .find(item => item.dataset.evidenceFocus === nodeId);
    control?.focus({preventScroll:true});
    control?.scrollIntoView({block:"nearest"});
  }

  return {render,validate,leadRecords,openNode};
})();
