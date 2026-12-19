"use strict";

const StudioResearch = (() => {
  const kinds = {
    linear_kernel:"线性核",separable_kernel:"可分离核",already_separated:"已分轴",intermediate_rounding:"中途舍入"
  };
  const attribution = {
    single_node:"改动限于单节点",compound:"多处联动，无法单独归因",unattributable:"缺少足够改动证据"
  };
  const fields = {
    body:"算式",inputs:"输入端口",ports:"端口",storage:"存储",bits:"位宽",signed:"符号",
    level:"尺度",kind:"类型",t:"核参数 t",coord:"坐标映射"
  };
  const measurements = {
    total:"总代价代理",logic:"逻辑",memory:"存储",routing:"布线",traffic:"访存",
    lanes:"并行通道",cycles_per_frame_proxy:"每帧周期代理",peak_replicated_cache_bits:"复制缓存峰值（bit）",
    mae:"MAE",p99:"P99",max:"最大误差",all_vs_original_mae:"整体 MAE",
    pixel_vs_original_p99:"像素误差 P99",pixel_vs_original_max:"像素最大误差",
    scene_vs_original_mae:"场景 MAE",clean_scene_mae_regression:"对干净参考的误差回归",
    static_region_mae_regression:"静态区误差回归",motion_region_mae_regression:"运动区误差回归",
    motion_ghost_regression:"拖影误差回归",read_noise_rmse_vs_input_ratio:"读噪 RMSE 比值",
    static_reference_min_response:"静态参考响应",moving_patch_min_low_response:"低运动局部响应",
    coarse_intervention_min_changed_pixels:"粗层干预后的变化像素",moving_patch_max_retention:"移动块残留",flash_max_response:"闪光响应"
  };
  const probes = {
    motion_high:"高运动", motion_low:"低运动", border_and_impulse:"边界与脉冲",edge_shifted:"平移边缘",
    edge_static:"静态边缘",flat_same:"相同平场",flat_mild_reference:"参考偏离平场",flash:"闪光",
    ramp_opposite:"反向渐变",texture_static:"静态纹理",texture_mild_reference:"参考偏离纹理"
  };
  const scopes = {read_noise:"读出噪声",static_texture:"静态纹理",translation:"平移",reveal:"遮挡揭示",
    local_motion:"局部运动",flash:"闪光",scene_cut:"切场",border:"边界"};
  const gateStates = {
    recovered:["恢复达标","good"],still_failed:["仍未达标","warn"],new_failure:["新增越界","warn"],
    not_retested:["候选无读数",""],parent_not_measured:["父版本无读数",""],measured_change:["实测变化","info"]
  };
  const roundingMethods = {none:"恒等",division:"C 整数除法",truncating_division:"C 整数除法",right_shift:"右移"};
  const storage = {line:"行缓存",frame:"帧缓存",inline:"内联",auto:"自动"};
  const operations = {added:"新增",removed:"移除",modified:"修改"};
  const rivals = {other_fused_path_change:"同批融合中的其他算式或数据路径改动"};
  const informationLimits = {
    supplied_development_trace_only:"仅限已提供的原版开发轨迹",
    singleton_buckets_do_not_test_conflicts:"同键只有一条样本时，无法检验输出冲突",
    population_quality_and_equivalence_unverified:"总体画质与算法等价性待验证",
    realization_and_cost_unmeasured:"尚未测量实现成本"
  };
  const inquiryRelations = {
    new:"独立登记",refine:"细化",combine:"组合",unlinked:"关系未确认"
  };
  const inquiryStates = {
    implementation_failed:["实现失败","warn"],duplicate:["实现重复",""],unmeasured:["缺少开发读数",""],
    quality_failed:["开发画质未达标","warn"],prediction_failed:["预测未通过","warn"],
    passing:["通过开发门槛","good"],sample_exact:["开发样本逐位一致","good"]
  };
  const inquiryNext = {
    unmeasured:"补齐开发读数",quality_failed:"查看越界的开发门槛",prediction_failed:"复核预测和开发读数"
  };
  const inquiryFailures = {invalid:"图或提交格式无效",error:"编译或开发评测异常"};
  const inquiryFailureReasons = new Set([
    "图引用了未在前序声明的节点","节点输出超出所声明的数值范围","候选槽位没有提交"
  ]);
  const prestudyStates = {
    ready:["已生成路线建议","good"],no_selection:["无入选路线","warn"],pending:["等待预研",""],
    in_progress:["预研进行中","info"],fallback:["预研回退","warn"]
  };
  const prestudyPhases = {behavior:"从输入输出推导",critique:"对照原版质疑"};
  const prestudyPhaseStates = {
    completed:["调用完成","good"],invalid_response:["响应无效","warn"],
    transport_error:["调用失败","warn"],interrupted:["调用中断","warn"]
  };
  const prestudyRouteStates = {
    shortlisted:["通过筛选","info"],rejected:["评审否决","warn"],needs_revision:["需修改假设","warn"],
    contradicted:["局部反例否决","warn"],invalid_claim:["算式声明无效","warn"]
  };
  const prestudyChecks = {counterexample:"发现局部反例",exhaustive_domain:"声明域穷举通过",sampled_domain:"抽样未发现反例"};
  const prestudyUsage = {
    requestBytes:"请求字节",responseBytes:"响应字节",inputTokens:"输入 token",outputTokens:"输出 token"
  };
  const investigationPreparation = {
    understood:"理解原理",modeled:"建立数学模型",challenged:"挑战设计假设",invented:"发明多种替代原理"
  };
  const investigationResults = {
    information_loss:["发现信息丢失","warn"],decoder_violation:["发现解码器依赖违例","warn"],
    reference_mismatch:["参考式与原版读取不符","warn"],arithmetic_mismatch:["发现算术反例","warn"],
    supported:["声明条件下获得支持","good"]
  };
  const investigationSources = {
    source_exhaustive:"原版参考穷举复核",source_sampled:"原版参考抽样复核",
    reference_mismatch:"原版参考复核不符",declared_subproblem:"模型声明的局部子问题"
  };
  const investigationStops = {
    concluded:["已提交筛选","good"],stalled:["重复检验后停止","warn"],step_limit:["达到检验步数上限","info"],
    fallback:["深研回退","warn"],in_progress:["深研进行中","info"]
  };

  const asObject = value => value && typeof value === "object" && !Array.isArray(value) ? value : {};
  const asList = (value, cap = 8) => Array.isArray(value) ? value.slice(0,cap) : [];
  const text = value => typeof value === "string" && value.trim() ? value.trim().slice(0,240) : null;
  const number = value => Number.isFinite(value) ? value.toLocaleString("zh-CN",{maximumFractionDigits:5}) : null;
  const label = (dictionary, key) => typeof key === "string" && Object.hasOwn(dictionary,key) ? dictionary[key] : null;
  const named = (dictionary, key) => label(dictionary,key) ?? text(key);
  const version = id => id === "original" ? "原版" : text(id);

  function el(tag, value, className) {
    const node = document.createElement(tag);
    if (value != null) node.textContent = value;
    if (className) node.className = className;
    return node;
  }

  function article(title, children, className = "") {
    const content = children.filter(Boolean);
    if (!content.length) return null;
    const node = el("article", null, "research-column " + className);
    node.append(el("h3",title), ...content);
    return node;
  }

  function paragraph(value, className = "research-note") {
    return value ? el("p",value,className) : null;
  }

  function changes(before, after) {
    const a = number(before);
    const b = number(after);
    return a == null && b == null ? null : (a ?? "无读数") + " → " + (b ?? "无读数");
  }

  function range(value) {
    const {min, max, minimum_bits: bits} = asObject(value);
    return [min,max].every(Number.isFinite)
      ? "[" + number(min) + ", " + number(max) + "]" + (Number.isFinite(bits) ? " · 至少 " + number(bits) + " bit" : "")
      : null;
  }

  function rounding(value, stage) {
    const {method, divisor, bias} = asObject(value);
    if (!Number.isFinite(divisor) || !Number.isFinite(bias)) return null;
    const sum = "Σ(wᵢ·pᵢ)" + (bias ? (bias < 0 ? " − " : " + ") + number(Math.abs(bias)) : "");
    const formula = divisor === 1 ? sum : "(" + sum + ") / " + number(divisor);
    return el("code",stage + "  " + formula + (divisor === 1 ? "" : "  ·  " + (named(roundingMethods,method) || "整数运算")),"research-formula");
  }

  function tapRow(raw) {
    const row = asObject(raw);
    const direction = row.axis === "x" ? "横向" : row.axis === "y" ? "纵向" : null;
    if (!direction) return null;
    const entries = asList(row.taps,24).filter(pair => Array.isArray(pair) && pair.length === 2 && pair.every(Number.isFinite));
    if (entries.length) return el("code",direction + "  " +
      entries.map(([offset,weight]) => (offset > 0 ? "+" : "") + offset + "↦" + weight).join("  "),"research-formula");
    return Number.isSafeInteger(row.tap_count) ? paragraph(direction + " · " + row.tap_count + " 个抽头") : null;
  }

  function kernelTaps(raw) {
    const values = asList(raw,24).filter(tap => Array.isArray(tap) && tap.length === 3 && tap.every(Number.isFinite));
    return values.length
      ? el("code",values.map(([y,x,w]) => "(" + y + "," + x + ")↦" + w).join("  "),"research-formula")
      : null;
  }

  function witness(raw) {
    const row = asObject(raw);
    const alternative = label({insert_early_half_up_rounding:"提前半入舍入",defer_existing_first_rounding:"推迟首段舍入"},row.alternative);
    if (!alternative) return null;
    const area = el("div",null,"research-witness");
    const effect = changes(row.original_result,row.alternative_result);
    if (!effect || !Number.isFinite(row.background) || !Number.isFinite(row.replacement)) {
      area.append(el("strong","有局部算术反例"),el("p","改动为" + alternative + "。该记录未公开输入与结果。"));
      return area;
    }
    const offsets = asList(row.replacement_axis_offsets,2);
    const location = offsets.length === 2 && offsets.every(Number.isFinite) ? "，轴偏移 (" + offsets.join(", ") + ")" : "";
    area.append(el("strong","局部算术反例"), el("code",effect,"research-reading"),
      el("p","底值 " + number(row.background) + "，单点替换为 " + number(row.replacement) + location + "。" + alternative + "后得到右侧结果。"));
    return area;
  }

  function operationCost(raw) {
    const data = asObject(raw);
    const original = asObject(data.direct_per_output);
    const split = asObject(data.separated_per_output_at_one_reused_intermediate);
    const add = changes(original.adds,split.adds);
    const multiply = changes(original.constant_multiplies,split.constant_multiplies);
    return paragraph(add && multiply ? "点积计数  加法 " + add + " · 常数乘法 " + multiply + "（按中间量复用计）" : null);
  }

  function baselineItem(raw, open) {
    const row = asObject(raw);
    const name = text(row.node);
    const kind = label(kinds,row.kind);
    if (!name || !kind) return null;
    const chain = [row.source,row.upstream,row.node].map(text).filter(Boolean).join(" → ");
    const alternative = witness(row.rounding_witness);
    const intermediate = range(asObject(row.intermediate_range).output) || range(row.intermediate);
    const content = [rounding(row.intermediate_rounding,"首段"), rounding(row.rounding,"输出"),
      ...asList(row.axes,2).map(tapRow), kernelTaps(row.kernel), paragraph(intermediate ? "中间值 " + intermediate : null),
      operationCost(row.cost_model), alternative].filter(Boolean);
    if (!content.length) return null;
    const details = el("details",null,"research-baseline-item");
    details.open = open;
    const summary = el("summary",null,"research-item-summary");
    summary.append(el("code",chain),el("span",kind,"research-kind"));
    details.append(summary,...content);
    return details;
  }

  function columnSet(value) {
    if (!Array.isArray(value) || value.length > 8 || !value.every(i => Number.isSafeInteger(i) && i >= 0 && i < 8)) return null;
    return value.length ? value.map(i => "列 " + i).join(" + ") : "空组合（常量输出）";
  }

  function informationTrack(raw, title) {
    const track = asObject(raw);
    if (!Number.isSafeInteger(track.max_error)) return null;
    const block = el("section",null,"research-info-track");
    block.append(el("strong",title + " · 最大误差门槛 " + number(track.max_error)));
    const conflict = asObject(track.conflict);
    const conflictingColumns = columnSet(conflict.columns);
    if (conflictingColumns && Number.isSafeInteger(conflict.minimum_worst_case_error)) {
      const detail = el("div",null,"research-info-conflict");
      detail.append(el("strong",conflictingColumns + " · 冲突误差下界 " + number(conflict.minimum_worst_case_error)));
      const spread = number(conflict.output_gap);
      const extraColumns = asList(conflict.distinguishing_columns).length ? columnSet(conflict.distinguishing_columns) : null;
      const hint = paragraph([spread != null ? "同键输出差 " + spread : null,extraColumns ? "该反例可由 " + extraColumns + " 区分" : null].filter(Boolean).join(" · "));
      if (hint) detail.append(hint);
      block.append(detail);
    }
    const subsets = asList(track.minimal).flatMap(item => {
      const row = asObject(item);
      const columns = columnSet(row.columns);
      const min = number(row.minimum_worst_case_error);
      if (!columns || min == null) return [];
      const counts = [Number.isSafeInteger(row.bucket_count) ? "同键桶 " + number(row.bucket_count) : null,
        row.largest_bucket === 1 ? "全为单样本桶" : Number.isSafeInteger(row.largest_bucket) ? "最大桶 " + number(row.largest_bucket) + " 条" : null].filter(Boolean);
      return [el("li",columns + " · 下界 " + min + (counts.length ? " · " + counts.join(" / ") : ""))];
    });
    if (subsets.length) {
      const list = el("ul",null,"research-info-subsets");
      list.append(...subsets);
      const disclosure = el("details",null,"research-info-minimal");
      disclosure.open = subsets.length <= 3;
      const title = "样本未反驳的极小组合";
      const count = Number.isSafeInteger(track.minimal_count) ? track.minimal_count : null;
      disclosure.append(el("summary",title + (count == null ? "" : " · " + count + " 组")),list);
      if (count > subsets.length) disclosure.append(paragraph("展开已记录的 " + subsets.length + " 组。"));
      block.append(disclosure);
    }
    return block;
  }

  function stateInterfaces(raw) {
    const study = asObject(raw);
    const items = [["exact","逐位一致"],["bounded","有界近似"]].flatMap(([track,title]) =>
      asList(study[track],2).flatMap(value => {
        const cut = asObject(value);
        const encoded = asList(cut.encoded).length ? columnSet(cut.encoded) : null;
        const retained = Array.isArray(cut.retained) && !cut.retained.length ? "无保留列" : columnSet(cut.retained);
        const {clique_lower_bound: lower, coloring_upper_bound: upper, distinct_states: states} = cut;
        if (!encoded || !retained || ![lower,upper,states].every(Number.isSafeInteger) ||
          !(1 <= lower && lower <= upper && upper <= states)) return [];
        const row = el("div",null,"research-info-state");
        const bound = lower === upper ? "样本上最少 " + number(lower) + " 个编码状态" :
          "编码状态下界 " + number(lower) + " · 着色可行上界 " + number(upper);
        const limit = Number.isSafeInteger(cut.max_error) ? "（最大误差 ≤ " + number(cut.max_error) + "）" : "";
        const kept = cut.retained.length ? "保留 " + retained : retained;
        row.append(el("strong",title + limit + " · " + encoded + " 编码 · " + kept + " · " + bound));
        const total = states * (states - 1) / 2;
        const coverage = Number.isSafeInteger(cut.tested_pairs) && cut.tested_pairs >= 0 && cut.tested_pairs <= total && total > 0
          ? "同现对覆盖 " + number(cut.tested_pairs) + " / " + number(total) + "（" + number(100 * cut.tested_pairs / total) + "%）" : null;
        const conflict = Number.isSafeInteger(cut.incompatible_pairs) ? "冲突 " + number(cut.incompatible_pairs) + " 对" : null;
        const retainedStates = Number.isSafeInteger(cut.contexts) ? "保留列组合 " + number(cut.contexts) + " 种" : null;
        const reused = Number.isSafeInteger(cut.reused_states) ? "跨组合复用 " + number(cut.reused_states) + " 个原状态" : null;
        const interval = Number.isSafeInteger(cut.interval_state_minimum) ? "连续区间分区最少 " + number(cut.interval_state_minimum) + " 段" : null;
        const note = paragraph([coverage,conflict,retainedStates,reused,interval].filter(Boolean).join(" · "));
        if (note) row.append(note);
        return [row];
      })
    );
    if (!items.length) return null;
    const area = el("section",null,"research-info-interfaces");
    area.append(el("strong","编码状态与保留列"),...items);
    return area;
  }

  function information(raw) {
    const study = asObject(raw);
    if (study.version !== 1 || study.status !== "observed") return null;
    const exact = informationTrack(study.exact,"逐位一致");
    const bounded = informationTrack(study.bounded,"有界近似");
    if (!exact && !bounded) return null;
    const coverage = asObject(study.coverage);
    const counts = [[coverage.rows,"条样本"],[coverage.signal_columns,"个输入列"],
      [coverage.subsets_examined,"个子集"],[coverage.full_signal_buckets,"个全列同键桶"]]
      .flatMap(([value,name]) => Number.isSafeInteger(value) ? [number(value) + " " + name] : []);
    const uniqueness = asList(coverage.one_to_one_columns).length ? columnSet(coverage.one_to_one_columns) : null;
    const notes = asList(study.limitations).map(key => label(informationLimits,key)).filter(Boolean);
    const area = el("section",null,"research-information");
    area.append(el("h4","信息可辨识性"));
    if (counts.length) area.append(paragraph(counts.join(" · ") + " · 列号从 0 开始"));
    if (uniqueness) {
      area.append(el("p",uniqueness + " 在样本中各自取值全不重复。无法用同键冲突检验这些单列，记住样本或得到零误差下界都不能证明泛化。","research-unique"));
    }
    area.append(...[exact,bounded,stateInterfaces(study.state_interfaces)].filter(Boolean));
    if (notes.length) area.append(paragraph(notes.join("。") + "。"));
    return area;
  }

  function gateName(raw) {
    const g = asObject(raw);
    const probe = named(probes,g.probe);
    const measure = named(measurements,g.measure);
    return [probe ? probe + "最大误差" : measure, !["overall","probe"].includes(g.scope) ? named(scopes,g.scope) : null].filter(Boolean).join(" · ");
  }

  function coordinates(value) {
    return Array.isArray(value) && value.length === 2 && value.every(Number.isSafeInteger) ? "(" + value.join(", ") + ")" : null;
  }

  function gateList(raw) {
    const list = el("ul",null,"research-gates");
    for (const item of asList(raw,8)) {
      const gate = asObject(item);
      const name = gateName(gate);
      const observed = changes(gate.before,gate.after);
      const tag = label(gateStates,gate.status);
      if (!name || !tag || !observed) continue;
      const limit = number(gate.limit);
      const reading = limit == null || !["min","max"].includes(gate.direction)
        ? observed : observed + "  ｜  " + (gate.direction === "min" ? "≥ " : "≤ ") + limit;
      const line = el("li",null,"research-gate");
      line.append(el("strong",name),el("code",reading,"research-reading"),el("span",tag[0],"pill " + tag[1]));
      const peak = asObject(gate.peak_positions);
      const old = coordinates(peak.before);
      const next = coordinates(peak.after);
      if (old && next && ["same_position","moved"].includes(peak.status)) {
        line.append(el("small",peak.status === "same_position" ? "同一峰值坐标 " + old : "峰值位置移动 " + old + " → " + next,"research-peak"));
      } else if (old || next) {
        line.append(el("small",(old ? "父版本峰 " + old : "候选峰 " + next) + " · 另一侧峰位置未记录","research-peak"));
      }
      list.append(line);
    }
    return list.childElementCount ? list : null;
  }

  function numerical(raw) {
    const series = asObject(raw);
    const values = Object.entries(measurements).flatMap(([key,name]) => {
      const data = asObject(series[key]);
      const reading = changes(data.before,data.after);
      if (!reading) return [];
      const item = el("span",null,"research-metric");
      item.append(el("span",name),el("code",reading));
      return [item];
    });
    if (!values.length) return null;
    const strip = el("div",null,"research-metrics");
    strip.append(...values);
    return strip;
  }

  function fieldValue(value) {
    return number(value) ?? (typeof value === "boolean" ? (value ? "是" : "否") : label(storage,value));
  }

  function isolatedField(raw) {
    const item = asObject(raw);
    const name = text(item.node);
    const field = label(fields,item.field);
    const before = fieldValue(item.before);
    const after = fieldValue(item.after);
    if (!name || !field) return null;
    return name + " · " + field + (before != null && after != null ? "  " + before + " → " + after : "");
  }

  function graphChange(raw) {
    const change = asObject(raw);
    const rows = asList(change.locations,8).map(item => {
      const location = asObject(item);
      const action = label(operations,location.change);
      const node = text(location.node);
      if (!action || !node) return null;
      const labels = asList(location.fields,12).map(field => label(fields,field)).filter(Boolean);
      return action + " " + node + (labels.length ? " · " + labels.join("、") : "");
    }).filter(Boolean);
    if (change.output_changed === true) rows.push("输出节点变更");
    if (change.node_order_changed === true) rows.push("共同节点顺序变更");
    if (change.other_changes === true) rows.push("另有未展开字段");
    if (!rows.length) return null;
    const list = el("ul",null,"research-changes");
    list.append(...rows.map(item => el("li",item)));
    if (Number.isSafeInteger(change.location_count) && change.location_count > asList(change.locations).length) {
      list.append(el("li","共 " + change.location_count + " 处节点改动","research-note"));
    }
    return list;
  }

  function comparison(raw, sibling = false) {
    const row = asObject(raw);
    const before = version(sibling ? row.left_id : row.parent_id);
    const after = version(sibling ? row.right_id : row.child_id);
    if (!before || !after) return null;
    const nodes = graphChange(row.graph_change);
    const resources = numerical(row.resource_changes);
    const quality = numerical(row.quality_changes);
    const gates = gateList(row.gate_comparisons);
    const controls = asObject(row.controls);
    const isolated = isolatedField(controls.isolated_field);
    const basis = asObject(row.graph_change).basis;
    const verdict = isolated ? "单字段对照" : label(attribution,row.attribution);
    const context = [verdict, basis === "recorded_parent_delta" ? "依据记录中的父图差异" : null,
      sibling && row.common_parent_id ? "共同父版本 " + version(row.common_parent_id) : null,
      sibling && Number.isSafeInteger(controls.unchanged_node_count) ? controls.unchanged_node_count + " 个节点不变" : null].filter(Boolean);
    const parts = [paragraph(context.join(" · ")),paragraph(isolated,"research-numbers"),nodes,resources,quality,gates].filter(Boolean);
    if (!parts.length) return null;
    const block = el(sibling ? "details" : "section",null,sibling ? "research-sibling" : "research-transition");
    block.append(el(sibling ? "summary" : "h4",(sibling ? "同父对照" : "实际父图") + "  " + before + " → " + after),...parts);
    return block;
  }

  function binding(raw) {
    const row = asObject(raw);
    const source = text(row.source_node);
    const target = text(row.target_node);
    const parameter = label(fields,row.field);
    if (!source || !target || !parameter) return null;
    const values = Number.isFinite(row.reference_value) && Number.isFinite(row.candidate_value)
      ? "  " + changes(row.reference_value,row.candidate_value) : "";
    const matches = Number.isSafeInteger(row.matched_contexts) ? " · " + row.matched_contexts + " 处局部算式匹配" : "";
    return paragraph(source + " → " + target + " · " + parameter + values + matches,"research-numbers");
  }

  function retest(raw) {
    const item = asObject(raw);
    const name = gateName(item.gate);
    if (!name) return null;
    const locations = asList(item.locations,4).map(value => text(asObject(value).node)).filter(Boolean);
    return paragraph("复测 " + name + (locations.length ? " · 涉及 " + [...new Set(locations)].join("、") : ""), "research-note");
  }

  function nextExperiment(raw) {
    const row = asObject(raw);
    const target = text(row.node);
    const source = text(row.source_node);
    const parameter = label(fields,row.field);
    if (row.kind !== "parameter_binding_test" || !target || !source || !parameter) return null;
    const value = number(row.reference_value);
    const edit = "仅把 " + target + " 的" + parameter + " 设为" + (value == null ? " " + source + " 的绑定值" : " " + value) +
      "，保留其余改动与开发门槛，和当前候选对照。";
    const checks = asList(row.checks,6).map(gateName).filter(Boolean);
    const alternative = label(rivals,row.rival);
    const prediction = row.prediction === "all_checks_recover" ? "是否共同恢复达标。" : "是否恢复达标。";
    const gates = asList(row.checks,6).map(item => {
      const gate = asObject(item);
      const name = gateName(gate);
      const observed = number(gate.observed);
      const limit = number(gate.limit);
      if (name && observed != null && limit != null && ["min","max"].includes(gate.direction)) {
        const original = number(gate.original);
        return name + " " + observed + "（" + (original == null ? "" : "原版 " + original + " · ") +
          "门槛 " + (gate.direction === "min" ? "≥ " : "≤ ") + limit + "）";
      }
      return null;
    }).filter(Boolean);
    const articles = [
      paragraph(edit,"research-experiment"),
      paragraph(checks.length ? "观察 " + [...new Set(checks)].join("、") + " " + prediction : null),
      paragraph(gates.length ? gates.join(" · ") : null,"research-numbers"),
      paragraph(alternative ? "竞争解释为" + alternative + "。单独恢复绑定后若仍越界，继续用单变量对照检验。" : null)
    ].filter(Boolean);
    const area = el("div",null,"research-next");
    area.append(...articles);
    return area;
  }

  function scheduleStudy(raw) {
    const report = asObject(raw);
    const status = label({
      complete:"四格均通过开发门槛",
      partial:"已有部分可比对照",
      confounded:"算式与存储同时变化，现有读数无法拆分"
    },report.status);
    const cells = asObject(report.cells);
    const contrasts = asObject(report.contrasts);
    if (report.kind !== "schedule_factorial" || !status || !cells.A0 || !cells.B1) return null;

    function cell(key) {
      const reading = asObject(cells[key]);
      const id = /^(original|c[0-9]{3,6})$/.test(reading.id) ? version(reading.id) : null;
      if (!id) return el("td","缺测");
      const cost = number(reading.cost);
      const measured = reading.status === "passing" ? cost ?? "无成本读数" :
        cost == null ? "未取得合格读数" : cost + "（未达标）";
      return el("td",id + " · " + measured);
    }

    const table = el("table",null,"research-schedule-table");
    const header = el("thead");
    const title = el("tr");
    title.append(...["计算版本","父版存储 0","候选存储 1"].map(value => el("th",value)));
    header.append(title);
    const grid = el("tbody");
    for (const [row,name] of [["A","父版计算 A"],["B","候选计算 B"]]) {
      const line = el("tr");
      line.append(el("th",name),cell(row + "0"),cell(row + "1"));
      grid.append(line);
    }
    table.append(header,grid);

    const names = {
      compute_at_0:"固定父版存储的计算差",
      compute_at_1:"固定候选存储的计算差",
      schedule_at_A:"固定父版计算的存储差",
      schedule_at_B:"固定候选计算的存储差",
      interaction:"交互项（两种存储下计算差之差）"
    };
    const differences = Object.entries(names).flatMap(([key,name]) => {
      const value = number(contrasts[key]);
      return value == null ? [] : [name + " " + (contrasts[key] > 0 ? "+" : "") + value];
    });
    return article("计算与存储四格对照",[
      paragraph("已完成的同组开发记录 · " + status),
      table,
      differences.length ? paragraph("总代价代理差（后减前） · " + differences.join(" · ")) : null
    ],"research-schedule");
  }

  function inquiryEvidence(raw, thresholds) {
    const row = asObject(raw);
    const cost = Number.isFinite(row.cost) && row.cost > 0 ? number(row.cost) : null;
    const failure = label(inquiryFailures,row.category);
    if (failure) {
      const reason = inquiryFailureReasons.has(row.reason) ? row.reason : failure;
      return [reason,cost == null ? "无代价读数" : "总代价代理 " + cost].join(" · ");
    }
    const gate = asList(row.gates,Infinity).map(asObject).find(item =>
      Number.isFinite(item.observed) && Number.isFinite(item.limit) && ["min","max"].includes(item.direction));
    const max = number(asObject(row.error).max);
    const limit = number(asObject(thresholds).max);
    const reading = gate
      ? (label(measurements,gate.measure) || "画质实测值") + " " + number(gate.observed) +
        "（门槛 " + (gate.direction === "min" ? "≥ " : "≤ ") + number(gate.limit) + "）"
      : max == null ? null : "最大误差 " + max + (limit == null ? "" : "（门槛 ≤ " + limit + "）");
    return [cost == null ? null : "总代价代理 " + cost,reading].filter(Boolean).join(" · ");
  }

  function inquiryStudy(raw, group, selected, onCandidate, thresholds) {
    const report = asObject(raw);
    if (report.version !== 1) return null;
    const hypothesisId = id => typeof id === "string" && /^h[0-9]{3,6}$/.test(id);
    const candidateId = id => typeof id === "string" && /^c[0-9]{3,6}$/.test(id);
    const anchor = id => "research-hypothesis-" + id;
    const nodes = new Map(asList(report.nodes,Infinity).map(asObject)
      .filter(node => hypothesisId(node.id) && label(inquiryRelations,node.relation) && label(inquiryStates,node.status))
      .map(node => [node.id,node]));
    if (!nodes.size) return null;
    const sources = new Map();
    for (const edge of asList(report.edges,Infinity).map(asObject)) {
      const target = nodes.get(edge.target);
      if (!target || edge.source === edge.target || !nodes.has(edge.source) ||
          !["refine","combine"].includes(edge.relation) || target.relation !== edge.relation ||
          !asList(target.sources,Infinity).includes(edge.source)) continue;
      if (!sources.has(edge.target)) sources.set(edge.target,new Set());
      sources.get(edge.target).add(edge.source);
    }
    const selectable = new Map(asList(group.attempts,Infinity).map(asObject).map(attempt => [attempt.id,attempt]));
    const cards = el("ul",null,"research-inquiry-cards");
    for (const node of nodes.values()) {
      const attempts = [...new Set(asList(node.attempts,Infinity).filter(candidateId))];
      const [status,tone] = inquiryStates[node.status];
      const card = el("li",null,"research-inquiry-card");
      card.id = anchor(node.id);
      card.tabIndex = -1;
      if (attempts.includes(selected)) card.className += " selected";
      const header = el("div",null,"research-inquiry-row");
      header.append(el("h4",node.id),el("span",inquiryRelations[node.relation],"research-note"),el("span",status,"pill " + tone));
      card.append(header);
      if (sources.has(node.id)) {
        const row = el("div",null,"research-inquiry-row");
        row.append(el("span","来源","research-note"));
        for (const id of sources.get(node.id)) {
          const link = el("a",id,"research-inquiry-link");
          link.href = "#" + anchor(id);
          row.append(link);
        }
        card.append(row);
      }
      const candidates = el("div",null,"research-inquiry-row");
      candidates.append(el("span","候选","research-note"));
      for (const id of attempts) {
        const interactive = typeof onCandidate === "function" && selectable.has(id);
        const item = el(interactive ? "button" : "code",id,"research-inquiry-attempt");
        if (interactive) {
          item.type = "button";
          item.onclick = () => onCandidate(id);
          item.setAttribute("aria-label","查看候选 " + id);
        }
        if (id === selected) item.setAttribute("aria-current","true");
        candidates.append(item);
        if (id === node.latest) candidates.append(el("span","最新","research-note"));
      }
      if (attempts.length) card.append(candidates);
      if (attempts.includes(node.latest)) {
        const evidence = paragraph(inquiryEvidence(selectable.get(node.latest),thresholds),"research-numbers");
        if (evidence) card.append(evidence);
      }
      const next = node.retryable === true ? "后续研究可修复并重试同一假设 · 未追加预算" : label(inquiryNext,node.status);
      if (next) card.append(paragraph(next));
      cards.append(card);
    }
    return article("研究假设 DAG",[paragraph("同组已完成轮次 · 状态对应最新候选"),cards],"research-inquiry");
  }

  const studyCount = value => Number.isSafeInteger(value) && value >= 0 ? number(value) : null;
  const studyDecimal = value => typeof value === "string" && /^(?:0|[1-9][0-9]{0,19})$/.test(value)
    ? value.replace(/\B(?=(\d{3})+(?!\d))/g,",") : null;

  function studyTime(value) {
    if (typeof value !== "string" || !/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,9})?(?:Z|[+-]\d\d:\d\d)$/.test(value)) return null;
    const date = new Date(value);
    return Number.isFinite(date.getTime()) ? date.toISOString().slice(0,19).replace("T"," ") + " UTC" : null;
  }

  function prestudyStage(raw) {
    const row = asObject(raw);
    const title = label(prestudyPhases,row.phase);
    const phaseState = label(prestudyPhaseStates,row.status);
    if (!title || !phaseState) return null;
    const [status,tone] = phaseState;
    const stage = el("li",null,"research-prestudy-card");
    const head = el("div",null,"research-prestudy-row");
    head.append(el("strong",title),el("span",status,"pill " + tone));
    stage.append(head);
    const start = studyTime(row.startedAt);
    const end = studyTime(row.endedAt);
    const duration = studyCount(row.durationMs);
    const timing = [start && "开始 " + start,end && "结束 " + end,duration != null ? "耗时 " + duration + " ms" : null].filter(Boolean);
    if (timing.length) stage.append(paragraph(timing.join(" · ")));
    const counters = asObject(row.usage);
    const usage = Object.entries(prestudyUsage).flatMap(([key,name]) => {
      const value = studyCount(counters[key]);
      return value == null ? [] : [name + " " + value];
    });
    if (usage.length) stage.append(paragraph(usage.join(" · ")));
    const hashes = [["请求",row.requestHash],["响应记录",row.responseHash]]
      .filter(([,value]) => typeof value === "string" && /^[0-9a-f]{64}$/.test(value));
    if (hashes.length) {
      const details = el("details",null,"research-prestudy-digests");
      details.append(el("summary","请求与响应记录摘要"),
        ...hashes.map(([name,value]) => el("code",name + " " + value,"research-formula")));
      stage.append(details);
    }
    return stage;
  }

  function prestudyReading(raw) {
    const check = asObject(raw);
    const outcome = label(prestudyChecks,check.status);
    if (!outcome) return null;
    const checked = studyCount(check.checked);
    const domain = studyDecimal(check.domain_size);
    const error = studyDecimal(check.max_error);
    const tolerance = studyDecimal(check.tolerance);
    const coverage = checked != null && domain != null ? "已查 " + checked + " / " + domain + " 点" : null;
    const metrics = [outcome,coverage,error != null ? "最大观察误差 " + error : null,
      tolerance != null ? "声明容差 " + tolerance : null];
    return paragraph(metrics.filter(Boolean).join(" · "),"research-numbers");
  }

  function prestudySection(raw,group,activeCandidate,onCandidate) {
    const report = asObject(raw);
    const reportState = label(prestudyStates,report.status);
    if (!reportState) return null;
    const [status,tone] = reportState;
    const calls = studyCount(report.calls);
    const summary = el("div",null,"research-prestudy-row");
    summary.append(el("span",status,"pill " + tone));
    if (calls != null) summary.append(el("span","记录模型调用 " + calls + " 次","research-note"));
    const cards = asList(report.stages,2).map(prestudyStage).filter(Boolean);
    const stages = cards.length ? el("ol",null,"research-prestudy-cards") : null;
    if (stages) stages.append(...cards);
    const routes = new Map(asList(report.routes,4).map(asObject).filter(row =>
      typeof row.id === "string" && /^r[1-4]$/.test(row.id) && label(prestudyRouteStates,row.status))
      .map(row => [row.id,row]));
    const selected = [...new Set(asList(report.selected,2).filter(id => routes.get(id)?.status === "shortlisted"))];
    const declarations = new Map(selected.map(id => [id,new Set()]));
    for (const attempt of asList(group?.attempts,Infinity).map(asObject)) {
      if (typeof attempt.id === "string" && /^c[0-9]{3,6}$/.test(attempt.id)) {
        declarations.get(attempt.prestudyRoute)?.add(attempt.id);
      }
    }
    const routeList = routes.size ? el("ul",null,"research-prestudy-cards") : null;
    let hasDeclarations = false;
    for (const route of routes.values()) {
      const [result,resultTone] = prestudyRouteStates[route.status];
      const priority = selected.indexOf(route.id);
      const card = el("li",null,"research-prestudy-card");
      const head = el("div",null,"research-prestudy-row");
      head.append(el("code",route.id),el("span",result,"pill " + resultTone));
      if (priority !== -1) {
        card.className += " selected";
        head.append(el("span","入选第 " + (priority + 1) + " 位","pill good"));
      }
      card.append(head);
      const reading = prestudyReading(route.check);
      if (reading) card.append(reading);
      else if (route.status === "shortlisted") card.append(paragraph("无局部算式读数"));
      const candidates = declarations.get(route.id);
      if (candidates?.size) {
        hasDeclarations = true;
        const references = el("div",null,"research-prestudy-row");
        references.append(el("span","候选申报","research-note"));
        for (const id of candidates) {
          const interactive = typeof onCandidate === "function";
          const link = el(interactive ? "button" : "code",id,"research-prestudy-candidate");
          if (interactive) {
            link.type = "button";
            link.onclick = () => onCandidate(id);
            link.setAttribute("aria-label","查看申报路线 " + route.id + " 的候选 " + id);
          }
          if (id === activeCandidate) link.setAttribute("aria-current","true");
          references.append(link);
        }
        card.append(references);
      }
      routeList.append(card);
    }
    return article("实施前预研",[summary,stages,routeList && el("h4","路线筛选"),routeList,
      routeList && paragraph("算式检查以模型声明的表达式与输入域为准，抽样结论覆盖已测点。入选是后续提案的路线建议，整图等价性、画质和实现成本仍待验证。"),
      hasDeclarations && paragraph("候选申报按声明的算法原理逐字关联，实际实现仍需核对。")
    ],"research-prestudy");
  }

  function investigationMeasurement(row) {
    const [outcome,tone] = investigationResults[row.status];
    const card = el("li",null,"research-prestudy-card");
    const head = el("div",null,"research-prestudy-row");
    head.append(el("code",row.id),el("span",outcome,"pill " + tone));
    card.append(head);
    const checked = studyCount(row.checked);
    const size = studyDecimal(row.domainSize);
    const buckets = studyCount(row.buckets);
    const ambiguous = studyCount(row.ambiguousBuckets);
    const lowerBound = studyDecimal(row.minimumWorstError);
    const error = studyDecimal(row.maxError);
    const tolerance = studyDecimal(row.tolerance);
    const reading = [
      label(investigationSources,row.source),
      checked != null && size != null ? "已查 " + checked + " / " + size + " 点" : null,
      buckets != null && ambiguous != null ? "歧义桶 " + ambiguous + " / " + buckets : null,
      lowerBound != null ? "解码最坏误差下界 " + lowerBound : null,
      error != null ? "替代式最大观察误差 " + error : null,
      tolerance != null ? "声明容差 " + tolerance : null,
      row.decoderViolation === true ? "同一可见值下替代式输出不同" : null
    ].filter(Boolean);
    if (reading.length) card.append(paragraph(reading.join(" · "),"research-numbers"));
    if (Number.isInteger(row.repairBits) && row.repairBits >= 1 && row.repairBits <= 16) {
      card.append(paragraph("低位修复建议 · 在已测点上，附加单个变量的最低 " +
        row.repairBits + " 位可区分参考结果。"));
    }
    return card;
  }

  function investigationPhase(title,status,tone) {
    const phase = el("li",null,"research-investigation-phase");
    phase.append(el("strong",title),el("span",status,"pill " + tone));
    return phase;
  }

  function investigationRound(report,group,activeCandidate,onCandidate,open) {
    const [stop,tone] = investigationStops[report.stop];
    const steps = asList(report.steps,16).map(asObject);
    const readings = steps.filter(row => typeof row.id === "string" &&
      /^d[1-8]$/.test(row.id) && label(investigationResults,row.status));
    const outcomes = new Map(readings.map(row => [row.id,row.status]));
    const selected = outcomes.size >= 2 && !["in_progress","fallback"].includes(report.stop)
      ? [...new Set(asList(report.selected,2).filter(id => outcomes.get(id) === "supported"))] : [];
    const candidates = asList(group?.attempts,Infinity).filter(row =>
      row?.round === report.round && typeof row.id === "string" && /^c\d{3,6}$/.test(row.id));
    const round = el("details",null,"research-investigation-round");
    round.open = open;
    const headline = el("summary",null,"research-prestudy-row");
    headline.append(el("strong","第 " + report.round + " 轮"),el("span",stop,"pill " + tone));
    const stages = el("ol",null,"research-investigation-phases");
    for (const [index,[status,title]] of Object.entries(investigationPreparation).entries()) {
      const row = steps[index];
      const failure = label(prestudyPhaseStates,row?.status);
      stages.append(investigationPhase(title,...(row?.index === index + 1 && row.status === status
        ? ["有阶段记录","good"] : failure || ["暂无记录",""])));
    }
    const last = steps[steps.length - 1];
    const testFailure = steps.length > 4 && report.stop === "fallback" && label(prestudyPhaseStates,last?.status);
    stages.append(investigationPhase("数学推导与主动证伪",...(testFailure ||
      (readings.length ? [readings.length + " 次检验","info"] : ["暂无检验",""]))));
    const screening = selected.length ? [selected.join("、"),"good"] :
      report.stop === "in_progress" ? ["等待筛选",""] :
      outcomes.size < 2 ? ["已测路线不足两条",""] : ["无入选路线",""];
    stages.append(investigationPhase("筛选有价值的算法结构",...screening));
    stages.append(investigationPhase("进入现有工程实现与实验闭环",...(candidates.length
      ? [candidates.length + " 个本轮候选","info"] : ["暂无候选记录",""])));
    round.append(headline,stages);
    if (readings.length) {
      const cards = el("ul",null,"research-prestudy-cards");
      cards.append(...readings.map(investigationMeasurement));
      round.append(el("h4","数学检验读数"),cards);
    }
    if (candidates.length) {
      const references = el("div",null,"research-prestudy-row");
      references.append(el("strong","本轮工程候选"));
      for (const {id} of candidates) {
        const interactive = typeof onCandidate === "function";
        const link = el(interactive ? "button" : "code",id,"research-prestudy-candidate");
        if (interactive) {
          link.type = "button";
          link.setAttribute("aria-label","查看第 " + report.round + " 轮工程候选 " + id);
          link.onclick = () => onCandidate(id);
        }
        if (id === activeCandidate) link.setAttribute("aria-current","true");
        references.append(link);
      }
      round.append(references,paragraph("候选按实际轮次列出。路线继承待工程记录确认。"));
    }
    const next = report.stop === "in_progress" ? "继续深研并记录检验结果。" :
      candidates.length ? "打开本轮工程候选，核对实际改动与开发评测。" :
      selected.length ? "入选路线可作为工程提案输入，等待本轮候选记录。" :
      "本轮未筛出可交接的路线，工程提案已暂停。请在私有研究记录中查看反例和阶段结果。";
    round.append(paragraph("下一步 · " + next));
    return round;
  }

  function investigationSection(raw,group,activeCandidate,onCandidate) {
    const rounds = asList(raw,20).map(asObject).filter(report => Number.isInteger(report.round)
      && report.round >= 1 && report.round <= 20 && label(investigationStops,report.stop))
      .sort((left,right) => right.round - left.round);
    return article("实施前深研",[
      ...rounds.map((report,index) => investigationRound(report,group,activeCandidate,onCandidate,index === 0)),
      rounds.length && paragraph("读数覆盖声明域内已测输入。整图等价性、开发画质与实现成本需由工程评测验证。")
    ],"research-investigation");
  }

  const leadRoles = {lead:"主研",reviewer:"独立评审"};
  const leadActions = {
    hypothesis:"提出假设",test:"检验假设",probe:"运行探针",program:"程序实验",science:"科学试验",
    intervene:"跨节点干预",transfer:"复验跨项目经验",review:"请求评审",critique:"评审意见",
    handoff:"提交工程试验",abstain:"停止并暂不提交",unknown:"行动未识别"
  };
  const leadOutcomes = {
    recorded:["已记录","info"],supported:["在已检验范围内获得支持","good"],counterexample:["发现反例","warn"],
    unavailable:["检验结果不可用","warn"],review_requested:["已请求评审","info"],
    challenged:["受到质疑","warn"],endorsed:["评审支持","info"],handed_off:["已交接","info"],
    abstained:["暂不提交","info"],invalid_response:["响应无效","warn"],
    transport_error:["调用失败","warn"],interrupted:["调用中断","warn"]
  };
  const leadStops = {
    handoff:["已提交工程试验","info"],abstained:["结束，暂不提交","info"],
    step_limit:["已达到步数上限","warn"],failed:["本轮研究失败","warn"],in_progress:["研究进行中","info"]
  };
  const leadSources = {
    ...investigationSources,development_trace:"已提供的开发轨迹"
  };
  const programSources = {
    source_exhaustive:"原始节点声明的有界输入域 · 穷举逐点检查",
    source_sampled:"原始节点声明的有界输入域 · 抽样逐点检查",
    development_trace:"授权开发样本 · 逐点检查"
  };
  const interventionSources = {
    graph_exhaustive:"原图局部子图 · 声明边界输入域穷举",
    graph_sampled:"原图局部子图 · 声明边界输入域抽样",
    development_intervention:"原图开发序列 · 干预前后同点配对"
  };
  const leadId = value => typeof value === "string" && /^r[1-9]\d{0,8}a[1-9]\d{0,8}$/.test(value) ? value : null;
  const digest = value => typeof value === "string" && /^[0-9a-f]{64}$/.test(value);
  const depthSources = {
    test:["source_exhaustive","source_sampled"],
    program:["source_exhaustive","source_sampled"],
    science:["source_exhaustive","source_sampled"],
    transfer:["source_exhaustive","source_sampled"],
    intervene:["graph_exhaustive","graph_sampled","development_intervention"]
  };

  // The notebook and the public action graph have separate data contracts.
  // Only validated identifiers and readings may be interpolated here.
  function describeDepth(step) {
    const data = asObject(step.depth);
    if (data.kind === "idea" && step.action === "hypothesis" && step.status === "recorded"
        && [data.focus,data.plan,data.mechanism].every(digest)) {
      return {kind:"idea",note:"已登记实验方案",focus:data.focus,plan:data.plan,mechanism:data.mechanism};
    }
    if (data.kind === "selection" && step.action === "handoff" && step.status === "handed_off") {
      const [winner,rival,support,challenge] = [data.winner,data.rival,data.support,data.challenge].map(leadId);
      const ids = [winner,rival,support,challenge];
      if (ids.every(Boolean) && new Set(ids).size === 4) return {
        kind:"selection",winner,rival,support,challenge,
        note:"入选 " + winner + " → " + support + " · 对照 " + rival + " → " + challenge
      };
    }
    if (data.kind !== "measurement" || !label(depthSources,step.action)?.includes(step.source)
        || !["supported","counterexample"].includes(step.status)
        || ![data.plan,data.panel,data.domain,data.focus,data.treatment].every(digest)
        || !Number.isSafeInteger(data.rows) || data.rows < 4 || data.rows > 4096
        || !Number.isSafeInteger(data.violations) || data.violations < 0 || data.violations > data.rows
        || !Number.isSafeInteger(step.checked) || step.checked < 1 || data.violations > step.checked
        || ![data.maxError,data.tolerance].every(v => Number.isFinite(v) && v >= 0 && v <= 2 ** 65)) return null;
    const scoped = step.action === "intervene";
    const failed = step.status === "counterexample";
    const earlyWitness = step.action === "test" && failed;
    if (scoped && data.rows >= step.checked) return null;
    if (earlyWitness && (data.rows < step.checked || data.violations > 1)) return null;
    if (!scoped && !earlyWitness && data.rows !== step.checked) return null;
    if (data.violations > 0 ? !failed || data.maxError < data.tolerance :
        data.maxError > data.tolerance || (failed && !scoped &&
          (step.action !== "test" || data.rows !== step.checked))) return null;
    const points = (scoped ? "挑战分区 " : "比较面板 ") + number(data.rows) + " 点";
    const errors = step.action === "test" && data.violations > 0 ? "已找到反例" :
      "超差 " + number(data.violations) + " 点";
    const range = "最大绝对误差 " + String(data.maxError) + " · 容差 " + String(data.tolerance);
    return {
      kind:"measurement",focus:data.focus,plan:data.plan,panel:data.panel,domain:data.domain,
      treatment:data.treatment,rows:data.rows,violations:data.violations,tolerance:data.tolerance,
      maxError:data.maxError,failed,points,errors,range,note:[points,errors,range].join(" · ")
    };
  }

  function describeLeadStep(raw) {
    const step = asObject(raw);
    const id = leadId(step.id);
    const role = label(leadRoles,step.role);
    const action = label(leadActions,step.action);
    const outcome = label(leadOutcomes,step.status);
    if (!id || !role || !action || !outcome || !Number.isSafeInteger(step.index) || step.index < 1) return null;
    const program = ["program","science","transfer"].includes(step.action);
    const intervention = step.action === "intervene";
    const sources = intervention ? interventionSources : program ? programSources : leadSources;
    const availableScope = intervention && step.source === "development_intervention"
      ? "测量最终输出的变化量。建模和挑战序列均来自开发集，独立验收另行进行。"
      : intervention
      ? "覆盖同尺度、零偏移的局部计算链。显式边界输入在干预前后保持固定。"
      : "结论限于所示输入范围，整图等价性仍需验证。";
    return {
      id,role,action,outcome,depth:describeDepth(step),
      parents:[...new Set(asList(step.parents,100).map(leadId).filter(parent => parent && parent !== id))],
      source:label(sources,step.source) ?? (program || intervention ? "检查范围未记录" : null),
      scopeNote:program || intervention ? (step.status === "unavailable"
        ? "可引用本次行动，修正后重试。"
        : availableScope) : null,
      checked:Number.isSafeInteger(step.checked) && step.checked >= 0 ? number(step.checked) : null
    };
  }

  function leadEngineering(round,group,activeCandidate,onCandidate,engineeringParent) {
    const candidates = asList(group?.attempts,Infinity).filter(row =>
      row?.round === round && typeof row.id === "string" && /^c\d{3,6}$/.test(row.id));
    const section = el("div",null,"research-lead-engineering");
    section.append(el("h4","本轮工程候选"));
    if (!candidates.length) {
      section.append(paragraph("尚无本轮工程候选记录。"));
      return section;
    }
    const list = el("ul",null,"research-lead-steps");
    for (const candidate of candidates) {
      const item = el("li",null,"research-lead-step");
      const {id} = candidate;
      const link = el(typeof onCandidate === "function" ? "button" : "code",id,"research-prestudy-candidate");
      if (typeof onCandidate === "function") {
        link.type = "button";
        link.onclick = () => onCandidate(id);
        link.setAttribute("aria-label","查看第 " + round + " 轮工程候选 " + id);
      }
      if (id === activeCandidate) link.setAttribute("aria-current","true");
      const parent = asObject(engineeringParent?.(candidate));
      const parentId = parent.id === "original" || (typeof parent.id === "string" && /^c\d{3,6}$/.test(parent.id)) ? parent.id : null;
      const hasCost = Number.isFinite(candidate.cost);
      const hasParentCost = parentId && Number.isFinite(parent.cost);
      const delta = hasCost && hasParentCost ? candidate.cost - parent.cost : null;
      const costs = hasCost && hasParentCost
        ? "总代价代理 " + changes(parent.cost,candidate.cost) + "（变化 " + (delta > 0 ? "+" : "") + number(delta) + "）"
        : [hasCost ? "总代价代理 " + number(candidate.cost) : "无候选代价读数",
          parentId ? (hasParentCost ? "父图总代价代理 " + number(parent.cost) : "无父图代价读数") : null].filter(Boolean).join(" · ");
      const quality = candidate.passes === true
        ? (candidate.exact === true ? "开发样本逐位一致" : "开发画质达标")
        : candidate.passes === false ? "开发画质未达标" : "无开发画质判定";
      const failure = label({invalid:"候选无效",error:"工程评测异常",duplicate:"重复候选"},candidate.category);
      item.append(link,paragraph(parentId ? "实际父图 · " + version(parentId) : "无有效父图记录"),
        paragraph(costs),paragraph([quality,failure].filter(Boolean).join(" · ")));
      list.append(item);
    }
    section.append(list,paragraph("候选按工程记录的轮次列出。是否采用交接路线，需由工程记录确认。"));
    return section;
  }

  function leadResearchSection(raw,{group,attempt,onCandidate,engineeringParent,onRunRecord,leadRunRecords} = {}) {
    const rounds = asList(raw,100).map(asObject)
      .filter(round => Number.isSafeInteger(round.round) && round.round >= 1 && label(leadStops,round.stop))
      .sort((left,right) => right.round - left.round);
    if (!rounds.length) return null;
    const targets = new Map();
    const descendants = new Map();
    const pendingRounds = rounds.map(report => {
      const container = el("details",null,"research-lead-round");
      const steps = [];
      for (const rawStep of asList(report.steps,100)) {
        const step = describeLeadStep(rawStep);
        if (!step || !step.id.startsWith("r" + report.round + "a") || targets.has(step.id)) continue;
        const card = el("li",null,"research-lead-step");
        card.id = "research-action-" + step.id;
        card.tabIndex = -1;
        targets.set(step.id,{card,container,step});
        for (const parent of step.parents) {
          if (!descendants.has(parent)) descendants.set(parent,[]);
          descendants.get(parent).push(step.id);
        }
        steps.push(step);
      }
      return {report,container,steps};
    });

    function references(title,ids) {
      if (!ids.length) return null;
      const row = el("div",null,"research-lead-refs");
      row.append(el("span",title,"research-note"));
      for (const id of ids) {
        const destination = targets.get(id);
        if (!destination) {
          row.append(el("span",id + "（记录不可用）","research-note"));
          continue;
        }
        const link = el("a",id,"research-inquiry-link");
        link.href = "#" + destination.card.id;
        link.setAttribute("aria-label",title + " " + id + " " + destination.step.action);
        link.onclick = () => {
          destination.container.open = true;
          destination.card.focus({preventScroll:true});
        };
        row.append(link);
      }
      return row;
    }

    function decisionSummary(steps) {
      const decision = steps.at(-1)?.depth;
      if (decision?.kind !== "selection") return null;
      const byId = new Map(steps.map(step => [step.id,step]));
      const {winner,rival,support,challenge} = decision;
      const [a,b,passed,other] = [winner,rival,support,challenge].map(id => byId.get(id)?.depth);
      function hasIdeaParent(measurement,idea) {
        const parents = byId.get(measurement).parents.filter(id => targets.get(id)?.step.depth?.kind === "idea");
        return parents.length === 1 && parents[0] === idea;
      }
      if (a?.kind !== "idea" || b?.kind !== "idea" || passed?.kind !== "measurement"
          || other?.kind !== "measurement" || a.plan !== passed.plan || b.plan !== other.plan
          || a.mechanism === b.mechanism || a.focus !== b.focus || a.focus !== passed.focus
          || a.focus !== other.focus || passed.panel !== other.panel || passed.domain !== other.domain
          || passed.treatment === other.treatment || passed.rows !== other.rows
          || passed.tolerance !== other.tolerance || passed.failed
          || !hasIdeaParent(support,winner) || !hasIdeaParent(challenge,rival)
          || !steps.at(-1).parents.includes(winner) || !steps.at(-1).parents.includes(support)
          || Math.max(steps.indexOf(byId.get(winner)),steps.indexOf(byId.get(rival))) >=
             Math.min(steps.indexOf(byId.get(support)),steps.indexOf(byId.get(challenge)))
          || (other.failed && other.violations === 0)
          || !(other.violations > 0 || passed.maxError < other.maxError)) return null;
      const section = el("section",null,"research-comparison");
      const title = el("h4","本轮选型依据");
      const reason = other.violations > 0 ? "对照方案出现超差点，入选方案通过局部检验。" :
        "两项预测均在容差内，入选方案的最大绝对误差较小。";
      const pair = el("div",null,"research-comparison-pair");
      for (const [label,idea,test,reading] of [["入选",winner,support,passed],["对照",rival,challenge,other]]) {
        const column = el("div",null,"research-comparison-arm");
        column.append(references(label + "假设与实测",[idea,test]),
          el("strong",reading.range),paragraph([reading.points,reading.errors].join(" · ")));
        pair.append(column);
      }
      section.append(title,pair,paragraph(reason + "两项实验使用相同输入和容差。整图结果见工程候选。"));
      return section;
    }

    function displayRound({report,container,steps},index) {
      container.open = index === 0;
      const [status,tone] = leadStops[report.stop];
      const heading = el("summary");
      heading.append(el("strong","第 " + report.round + " 轮"),el("span",status,"pill " + tone),
        el("span",steps.length + " 项行动","research-note"));
      container.append(heading);
      const comparison = report.stop === "handoff" && decisionSummary(steps);
      if (comparison) container.append(comparison);
      const selected = asList(report.selected,100).map(leadId).filter(Boolean);
      const handoff = report.stop === "handoff" && references("工程试验输入",selected);
      if (handoff) container.append(handoff);
      if (report.stop === "handoff") container.append(leadEngineering(report.round,group,attempt?.id,onCandidate,engineeringParent));
      if (!steps.length) {
        container.append(paragraph("暂无可查看的行动。"));
        return container;
      }
      const list = el("ol",null,"research-lead-steps");
      for (const step of steps) {
        const {card} = targets.get(step.id);
        const header = el("div",null,"research-lead-head");
        header.append(el("code",step.id),el("h4",step.action),el("span",step.role,"research-note"),
          el("span",step.outcome[0],"pill " + step.outcome[1]));
        card.append(header);
        const scope = [
          step.source,step.checked != null ? "已检验 " + step.checked + " 点" : null
        ].filter(Boolean);
        if (scope.length) card.append(paragraph(scope.join(" · ")));
        if (step.depth) card.append(paragraph(step.depth.note,"research-action-reading"));
        if (step.scopeNote) card.append(paragraph(step.scopeNote));
        const next = descendants.get(step.id) ?? [];
        for (const row of [references("依据",step.parents),references(next.length > 1 ? "后续分支" : "后续行动",next)]) {
          if (row) card.append(row);
        }
        if (typeof onRunRecord === "function" && leadRunRecords?.has(step.id)) {
          const record = el("button","查看运行记录","research-lead-record");
          record.type = "button";
          record.onclick = () => onRunRecord(leadRunRecords.get(step.id));
          card.append(record);
        }
        list.append(card);
      }
      container.append(list);
      return container;
    }

    return article("模型自主研究",[
      paragraph("每项行动可引用本轮或早前轮次的记录。检验结果以所列来源和覆盖点为限。工程试验交接后，整图等价性、开发画质与实现成本仍需验证。"),
      ...pendingRounds.map(displayRound)
    ],"research-lead");
  }

  function render({group,attempt,onCandidate,quality,prestudy,investigation,leadResearch,onRunRecord,leadRunRecords,engineeringParent} = {}) {
    const panel = document.getElementById("research");
    const link = document.getElementById("research-link");
    const body = document.getElementById("research-body");
    const caption = document.getElementById("research-context");
    panel.hidden = true;
    link.hidden = true;
    body.replaceChildren();
    caption.textContent = "";
    const data = asObject(group?.research);
    const research = data.version === 1 && data.status === "observed" ? data : {};
    const prestudyEvidence = prestudySection(prestudy,group,attempt?.id,onCandidate);
    const investigationEvidence = investigationSection(investigation,group,attempt?.id,onCandidate);
    const leadEvidence = leadResearchSection(leadResearch,{group,attempt,onCandidate,onRunRecord,leadRunRecords,engineeringParent});
    const baselineData = asObject(research.baseline);
    const baselineRows = asList(baselineData.items,8);
    const firstWitness = baselineRows.findIndex(row => row?.rounding_witness);
    const formulas = baselineRows.map((row,index) => baselineItem(row,index === 0 || index === firstWitness)).filter(Boolean);
    const baseline = article(formulas.length ? "原版算式" : "原版研究",
      [...formulas,information(baselineData.information_study)],"research-baseline");
    const id = text(attempt?.id);
    const candidates = asObject(research.candidates);
    const selected = id && Object.hasOwn(candidates,id) ? asObject(candidates[id]) : {};
    const transition = comparison(selected.parent_transition);
    const peers = id ? asList(research.sibling_contrasts,16).filter(row => row?.left_id === id || row?.right_id === id) : [];
    const bindings = asList(selected.parameter_bindings,4).map(binding).filter(Boolean);
    const plannedChecks = new Set(asList(asObject(selected.next_experiment).checks,6).map(gateName));
    const retests = asList(selected.retest_priorities,4).filter(row => !plannedChecks.has(gateName(row?.gate))).map(retest).filter(Boolean);
    const experimentPlan = nextExperiment(selected.next_experiment);
    const hypotheses = bindings.length || retests.length || experimentPlan ? el("section",null,"research-hypotheses") : null;
    if (hypotheses) {
      if (bindings.length) hypotheses.append(el("h4","可能的参数绑定损失"),...bindings);
      if (experimentPlan || retests.length) {
        hypotheses.append(el("h4",experimentPlan ? "下一实验 · 未测" : "下一轮复测"));
        if (experimentPlan) hypotheses.append(experimentPlan);
        if (retests.length) hypotheses.append(...retests);
      }
    }
    const experiment = article("候选对照", [transition, hypotheses, ...peers.map(row => comparison(row,true))],"research-candidate");
    const schedule = scheduleStudy(research.schedule_study);
    const inquiry = inquiryStudy(research.inquiry_graph,group,id,onCandidate,quality?.thresholds);
    const sections = [leadEvidence,investigationEvidence,prestudyEvidence,baseline,experiment,schedule,inquiry].filter(Boolean);
    if (!sections.length) return;
    body.append(...sections);
    caption.textContent = [research.version ? (id ? "候选 " + id : "原版") : null,
      research.version ? (research.retrospective ? "开发记录回看" : "开发证据") : null,
      formulas.length ? "算式为静态分析" : null,prestudyEvidence ? "实施前预研记录" : null,
      investigationEvidence ? "实施前深研记录" : null,leadEvidence ? "主研与独立评审记录" : null].filter(Boolean).join(" · ");
    panel.hidden = false;
    link.hidden = false;
  }

  return {render,describeLeadStep};
})();
