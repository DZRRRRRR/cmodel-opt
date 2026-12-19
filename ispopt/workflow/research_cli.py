"""Read-only source and supplied-trace research entry point."""

import argparse
import json
from math import isfinite
from pathlib import Path
import re
import sys

from .challenges import challenge_set, source_analysis_available
from .intervention import capabilities
from .model_context import _public_name, _signal_study, _token
from .research import _junctions
from .source_math import source_math

_GRAPH_BYTES = 1024 * 1024
_METADATA_BYTES = 128 * 1024
_MATF_GRAPH = Path(__file__).resolve().parents[2] / "benchmark/matf_arch/original.json"
_NODE_NAME = re.compile(r"[A-Za-z_][A-Za-z_0-9]{0,31}\Z")
_I32 = (-(2**31), 2**31 - 1)
_KINDS = {
    "already_separated": "源码已有横纵分离",
    "intermediate_rounding": "源码已有横纵分离及中间舍入",
    "separable_kernel": "检测到可分解的二维整数核",
    "linear_kernel": "识别出线性核，当前样式未识别出分离结构",
}
_ALTERNATIVES = {
    "insert_early_half_up_rounding": "提前插入半向上舍入",
    "defer_existing_first_rounding": "推迟已有的第一次舍入",
}
_VALIDATION = (
    "核对完整整数运算域，包括边界扩展、相位、符号、累加位宽和归一化位置。",
    "固定输入条件与其余计算，构造保留信号相同但所需原版输出不同的输入，尝试证伪信号充分性。",
    "若提出不同实现，另行测量质量门槛、缓冲与全图资源代理。当前报告无此类测量。",
)


class _InputError(ValueError):
    pass


class _Arguments(argparse.ArgumentParser):
    def error(self, message):
        raise _InputError("参数无效，请使用 --help 查看用法。")


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise _InputError("JSON 含重复键。")
        result[key] = value
    return result


def _constant(_value):
    raise _InputError("JSON 含非有限数值。")


def _float(text):
    value = float(text)
    if not isfinite(value):
        _constant(text)
    return value


def _integer(text):
    if len(text) > 20:
        raise _InputError("JSON 整数超出支持范围。")
    value = int(text)
    if not -(2**63) <= value < 2**63:
        raise _InputError("JSON 整数超出支持范围。")
    return value


def _read(path, byte_limit, label):
    try:
        if not path.is_file():
            raise OSError()
        with path.open("rb") as handle:
            data = handle.read(byte_limit + 1)
    except (OSError, ValueError):
        raise _InputError(f"无法读取{label}。") from None
    if len(data) > byte_limit:
        raise _InputError(f"{label}超过允许的 JSON 大小。")
    try:
        result = json.loads(
            data.decode("utf-8"),
            object_pairs_hook=_object,
            parse_constant=_constant,
            parse_float=_float,
            parse_int=_integer,
        )
    except (UnicodeError, json.JSONDecodeError, RecursionError):
        raise _InputError(f"{label}不是有效的 UTF-8 JSON。") from None
    if not isinstance(result, dict):
        raise _InputError(f"{label}必须是 JSON 对象。")
    return result


def _identifier(value):
    return (
        isinstance(value, str)
        and _NODE_NAME.fullmatch(value) is not None
        and _public_name(value)
    )


def _graph_contract(graph, objective):
    nodes = graph.get("nodes")
    output = graph.get("output")
    if (
        type(graph.get("version")) is not int
        or graph["version"] != 1
        or not isinstance(nodes, list)
        or not 1 <= len(nodes) <= 128
        or not _identifier(output)
    ):
        raise _InputError("图必须包含 version=1、输出节点及 1 至 128 个节点。")

    ids = set()
    for row in nodes:
        if (
            not isinstance(row, dict)
            or not _identifier(row.get("id"))
            or row["id"] in ids
        ):
            raise _InputError("节点标识无效或重复。")
        ids.add(row["id"])
    if output not in ids:
        raise _InputError("输出标识必须指向图中的节点。")

    contract = objective.get("graph", {})
    if not isinstance(contract, dict):
        raise _InputError("目标中的 graph 必须是对象。")
    declared = contract.get("input_frames")
    if "input_frames" in contract and (
        not isinstance(declared, list)
        or len(declared) > 16
        or not all(_identifier(name) and name not in ids for name in declared)
        or len(set(declared)) != len(declared)
    ):
        raise _InputError("input_frames 必须是至多 16 个唯一且与节点不重名的输入标识。")

    # Resolve external streams independently of node order. A forward node
    # reference cannot become an inferred external input.
    normalized, external, preceding = [], set(), set()
    for row in nodes:
        inputs = row.get("inputs")
        if not isinstance(inputs, list) or len(inputs) > 128:
            raise _InputError("每个节点必须声明至多 128 个有序输入端口。")
        if "body" in row and not isinstance(row["body"], str):
            raise _InputError("节点 body 必须是字符串。")
        ports = []
        for port in inputs:
            if isinstance(port, str):
                port = {"source": port}
            if not isinstance(port, dict):
                raise _InputError("节点端口必须是输入标识或对象。")
            if "source" not in port and isinstance(port.get("coord"), str):
                ports.append({"coord": port["coord"]})
                continue
            source = port.get("source")
            if not _identifier(source) or (source in ids and source not in preceding):
                raise _InputError("端口源标识无效，或引用未按拓扑顺序声明。")
            if source not in ids:
                external.add(source)
                if len(external) > 16:
                    raise _InputError("图使用了超过 16 个外部输入。")
            if any(
                field in port and type(port[field]) is not int for field in ("dx", "dy")
            ):
                raise _InputError("空间端口的偏移必须是整数。")
            ports.append(port)
        normalized.append({**row, "inputs": ports})
        preceding.add(row["id"])
    if declared is not None and not external <= set(declared):
        raise _InputError("图引用了目标中未声明的外部输入。")
    frames = list(declared) if declared is not None else sorted(external)

    ranges = contract.get("input_ranges", {})
    if not isinstance(ranges, dict) or any(
        key not in frames
        or not isinstance(bounds, list)
        or len(bounds) != 2
        or not all(
            type(value) is int and _I32[0] <= value <= _I32[1] for value in bounds
        )
        or bounds[0] > bounds[1]
        for key, bounds in ranges.items()
    ):
        raise _InputError("input_ranges 必须给已知输入声明有序的有符号 32 位区间。")
    return (
        {"version": 1, "nodes": normalized, "output": output},
        {
            **objective,
            "graph": {**contract, "input_frames": frames, "input_ranges": ranges},
        },
        {
            "streams": frames,
            "declarations": "declared" if declared is not None else "inferred",
            "ranges": ranges,
        },
    )


def _study(trace, objective):
    if trace is None:
        return None
    names = objective.get("information_columns")
    if (
        not isinstance(names, list)
        or not 2 <= len(names) <= 9
        or not all(
            _token(name) and len(name) <= 40 and _public_name(name) for name in names
        )
        or len(set(names)) != len(names)
        or names[-1] != "original_output"
        or trace.get("columns") != names
    ):
        raise _InputError(
            "轨迹列必须匹配目标中预先声明的 information_columns，最后一列为 original_output。"
        )
    baseline = {
        "evaluation": {
            "passes": True,
            "exact": True,
            "diagnostics": {"information_trace": trace},
        }
    }
    try:
        result = _signal_study(baseline, objective)
    except (ValueError, TypeError, OverflowError):
        raise _InputError("目标中的误差门槛无效或冲突。") from None
    if not result or result.get("status") != "observed":
        raise _InputError(
            "轨迹格式或数值无效。需提交 1 至 512 行等宽的有符号 32 位整数。"
        )
    return result


def _report(graph, objective, trace, target):
    graph, objective, contract = _graph_contract(graph, objective)
    arithmetic = source_math(graph, objective)
    return {
        "version": 1,
        "target": target,
        "scope": "static_source_and_supplied_trace",
        "measured_evaluation": False,
        "equivalence_proven": False,
        "input_contract": contract,
        "source_math": arithmetic,
        "capabilities": capabilities(graph),
        "source_analysis_available": source_analysis_available(),
        "challenges": challenge_set(graph, objective, arithmetic),
        "junctions": _junctions(graph, objective),
        "information_study": _study(trace, objective),
        "validation_questions": list(_VALIDATION),
    }


def _subset(columns, indices):
    return "、".join(f"`{columns[index]}`" for index in indices) or "空集（常数预测）"


def _track(title, track, columns, row_count):
    if track is None:
        return [f"- {title}未计算。目标未声明像素最大误差门槛。"]
    lines = [
        f"- {title}最大误差门槛为 {track['max_error']}，有 {track['minimal_count']} 个包含关系下的最小候选子集。"
    ]
    for subset in track["minimal"]:
        detail = _subset(columns, subset["columns"])
        singleton_lower_bound = max(0, 2 * subset["bucket_count"] - row_count)
        if singleton_lower_bound == row_count:
            note = "。此子集的桶全部是单例"
        elif singleton_lower_bound:
            note = f"。其中至少有 {singleton_lower_bound} 个单例桶"
        else:
            note = ""
        lines.append(
            f"  - {detail}，共 {subset['bucket_count']} 个桶，最大桶 {subset['largest_bucket']} 行，"
            f"最坏整数误差下界 {subset['minimum_worst_case_error']}{note}。"
        )
    if example := track["conflict"]:
        detail = _subset(columns, example["columns"])
        differing = example["distinguishing_columns"]
        distinction = (
            f"可区分的未选信号为 {_subset(columns, differing)}。"
            if differing
            else "其余提供的信号也未能区分这对样本。"
        )
        lines.append(
            f"  - 冲突示例中，{detail} 相同的样本所需原版输出相差 {example['output_gap']}，"
            f"最坏整数误差至少 {example['minimum_worst_case_error']}。{distinction}"
        )
    return lines


def _interfaces(study):
    interfaces = study.get("state_interfaces") or {}
    lines = ["", "## 有限轨迹中的状态接口", ""]
    for name, track in (("精确", "exact"), ("有界", "bounded")):
        for cut in interfaces.get(track, []):
            encoded = _subset(study["columns"], cut["encoded"])
            retained = (
                _subset(study["columns"], cut["retained"])
                if cut["retained"]
                else "无（全局上下文）"
            )
            states = cut["distinct_states"]
            possible = states * (states - 1) // 2
            lines.extend(
                [
                    f"- {name}轨，最大误差上限 {cut['max_error']}。编码端 X 为 {encoded}，"
                    f"下游保留端 Y 为 {retained}。",
                    f"  - 样本内任意编码所需状态数下界为 {cut['clique_lower_bound']}，"
                    f"上界为 {cut['coloring_upper_bound']}。",
                    f"  - 不同 X 在相同 Y 上实际同现的可比较对为 {cut['tested_pairs']} / {possible}，"
                    f"其中 {cut['incompatible_pairs']} 对不能共用一码。"
                    f"记录包含 {cut['contexts']} 个 Y 上下文，"
                    f"其中 {cut['reused_states']} 个 X 跨多个上下文出现。",
                ]
            )
            if (minimum := cut.get("interval_state_minimum")) is not None:
                lines.append(
                    f"  - 若要求单列 X 按数值划分成连续区间，最少需要 {minimum} 段。"
                )
    if len(lines) == 3:
        lines.append("提供的轨迹中没有可报告的状态接口。")
    else:
        lines.append("")
        lines.append(
            "状态数只受已提供轨迹约束。未在同一上下文同现的 X 对不能用来确认可合并，"
            "状态上界也未验证未见输入、实际实现或资源收益。"
        )
    return lines


def _markdown(report):
    contract = report["input_contract"]
    items = report["source_math"]["items"]
    lines = [
        "# ISP 静态研究报告",
        "",
        "分析基于整数源码结构和可选的用户提供轨迹。未运行开发评测、独立留出或硬件测量，未证明整体等价。",
        "",
        "## 可分离性与数值条件",
        "",
    ]
    if contract["streams"]:
        streams = [
            f"`{name}` [{contract['ranges'][name][0]}, {contract['ranges'][name][1]}]"
            if name in contract["ranges"]
            else f"`{name}`（数值域未声明）"
            for name in contract["streams"]
        ]
        basis = (
            "目标声明的输入源"
            if contract["declarations"] == "declared"
            else "从外部端口推断的输入源"
        )
        lines.append(f"{basis}包括 {'、'.join(streams)}。")
        lines.append("")
    if not items:
        lines.append("此静态分析子集未识别出可报告的整数核结构。")
    for item in items:
        heading = _KINDS[item["kind"]]
        lines.append(f"- `{item['node']}`。{heading}。")
        if intermediate := item.get("intermediate") or item.get(
            "intermediate_range", {}
        ).get("output"):
            lines.append(
                f"  - 在当前输入域假设下，中间结果范围为 [{intermediate['min']}, {intermediate['max']}]，"
                f"至少需要 {intermediate['minimum_bits']} 位。"
            )
        if "int32_accumulators_fit" in item:
            fits = "能" if item["int32_accumulators_fit"] else "不能"
            lines.append(
                f"  - 拟议累加次序在当前数值域假设下{fits}用有符号 32 位表示。"
            )
        if witness := item.get("rounding_witness"):
            alt = _ALTERNATIVES[witness["alternative"]]
            offs = witness["replacement_axis_offsets"]
            lines.append(
                f"  - 局部算术反例中，背景为 {witness['background']}，"
                f"沿两轴偏移 ({offs[0]}, {offs[1]}) 的一个样本改为 {witness['replacement']}。"
                f"原式输出 {witness['original_result']}，{alt}后输出 {witness['alternative_result']}。"
            )
    lines += ["", "## 输入汇聚点", ""]
    if not report["junctions"]:
        lines.append("当前声明的依赖中没有识别到可追踪到输出的首次多输入汇聚。")
    for junction in report["junctions"]:
        sources = "、".join(f"`{source}`" for source in junction["streams"])
        lines.append(f"- `{junction['node']}` 汇聚 {sources}。此处仅报告声明的依赖。")
    capability = report["capabilities"]
    lines += [
        "",
        "## 局部干预可测能力",
        "",
        f"按声明的输出依赖列出活动节点。每次局部干预最多绑定 {capability['alias_limit']} 个独立输入，"
        f"域较大时确定性抽样，最多检查 {capability['sample_limit']} 行。",
        "语法可读仅说明符合有限表达式形式。执行前还须验证端口绑定、数值范围和运算语义。",
        "局部连边受限时，应使用经授权的开发集干预回放或整图测量。",
    ]
    limits = {
        "unsupported_reference_syntax": "超出单返回整数语法",
        "reference_syntax_unsupported": "至少一端超出单返回整数语法",
        "reference_syntax_limit": "超出表达式复杂度上限",
        "invalid_source_port": "读取未声明端口",
        "non_map_stage": "包含非逐点映射节点",
        "unknown_node_mapping_or_format": "节点坐标映射或数值格式无法确认",
        "cross_scale_or_offset_edge": "仅有跨尺度或带偏移的连边",
        "no_variable_boundaries": "没有可变边界",
        "boundary_dimension_limit": "独立输入数超过上限",
        "no_readable_internal_source": "没有可用的内部源节点",
    }
    for node in capability["nodes"]:
        syntax = (
            "参考语法可读"
            if node["reference_syntax"] == "readable"
            else f"参考语法受限（{limits[node['reference_reason']]}）"
        )
        local = (
            "局部连边结构可用"
            if node["local_intervention"] == "structurally_available"
            else f"局部连边受限（{limits[node['reason']]}）"
        )
        lines.append(f"- `{node['node']}`。{syntax}，{local}。")
        for pair in node["incoming"]:
            dimensions = pair["independent_boundary_dimensions"]
            dimension = (
                "独立边界维度未确定"
                if dimensions is None
                else f"{dimensions} 个独立边界输入"
            )
            reason = f"，{limits[pair['reason']]}" if pair["reason"] else ""
            lines.append(
                f"  - `{pair['source']}` → `{node['node']}`。{dimension}{reason}。"
            )
    lines += ["", "## 信号子集与冲突", ""]
    if (study := report["information_study"]) is None:
        lines.append("没有提供轨迹。")
    else:
        coverage = study["coverage"]
        lines.append(
            f"在 {coverage['rows']} 行提供的轨迹上检查了 {coverage['subsets_examined']} 个信号子集。"
            "单例桶没有同键样本可进行冲突检验，样本内无冲突不能证明未见输入上的充分性。"
        )
        lines.append("")
        lines.extend(
            _track("轨迹内精确候选", study["exact"], study["columns"], coverage["rows"])
        )
        lines.extend(
            _track(
                "轨迹内有界候选", study["bounded"], study["columns"], coverage["rows"]
            )
        )
    if study is not None:
        lines.extend(_interfaces(study))
    lines += ["", "## 下一轮研究问题", ""]
    if not report["source_analysis_available"]:
        lines.append("未安装 pycparser，跳过从返回值反向追踪输入端口的步骤。")
    for question in report["challenges"]:
        if question["kind"] == "behavior_first":
            lines.append(
                "- 从输出约束出发，构造必须区分的两组输入。先推导替代规则，再核对原图。"
            )
            continue
        edge = question["evidence"]
        focus = (
            "推导贡献为零或相互抵消的条件。保持其他路径不变，找出删去此支路会改变输出的最小反例。"
            if question["approach"] == "ablate_under_limits"
            else "设计下游可用的更小表示。固定其他输入，寻找编码相同但所需结果不同的反例。"
        )
        ports = ", ".join(map(str, edge["ports"]))
        lines.append(
            f"- `{edge['source']}` → `{edge['consumer']}`，端口 {ports}"
            + (
                f" 等 {edge['port_count']} 个"
                if edge["port_count"] > len(edge["ports"])
                else ""
            )
            + f"。{focus}"
        )
        if edge["rejoins_at"]:
            joins = "、".join(f"`{name}`" for name in edge["rejoins_at"])
            lines.append(f"  - 可在 {joins} 检查分支再次汇合时的舍入、相位和边界。")
    if any(q["kind"] == "challenge_dependency" for q in report["challenges"]):
        lines.append("这些通路来自源码静态分析，未测量它们对输出的实际影响。")
    lines += ["", "## 后续验证问题", ""]
    lines.extend(f"- {question}" for question in report["validation_questions"])
    return "\n".join(lines)


def main(argv=None):
    parser = _Arguments(
        prog="ispopt.workflow research",
        description="静态分析 ISP 图及可选的、已声明列名的开发轨迹。",
    )
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument(
        "--matf", action="store_true", help="读取随仓库公开的 MATF 原图"
    )
    source.add_argument("--graph", type=Path, help="读取版本 1 图 JSON")
    parser.add_argument(
        "--objective", type=Path, help="读取含输入域或冻结轨迹列名的目标 JSON"
    )
    parser.add_argument(
        "--trace", type=Path, help="读取版本 1 轨迹 JSON，最后一列为 original_output"
    )
    parser.add_argument("--format", choices=("markdown", "json"), default="markdown")
    try:
        args = parser.parse_args(argv)
        if args.matf:
            if args.objective or args.trace:
                raise _InputError(
                    "--matf 使用固定公开输入域。自定义目标或轨迹请使用 --graph。"
                )
            graph = _read(_MATF_GRAPH, _GRAPH_BYTES, "内置 MATF 图")
            objective = {
                "selection": "exact-preferred",
                "graph": {
                    "input_frames": ["current", "reference"],
                    "input_ranges": {"current": [0, 1023], "reference": [0, 1023]},
                },
            }
        else:
            graph = _read(args.graph, _GRAPH_BYTES, "图")
            objective = (
                _read(args.objective, _METADATA_BYTES, "目标") if args.objective else {}
            )
        trace = _read(args.trace, _METADATA_BYTES, "轨迹") if args.trace else None
        result = _report(
            graph, objective, trace, "matf" if args.matf else "supplied_graph"
        )
    except _InputError as error:
        print(error, file=sys.stderr)
        return 2
    print(
        json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2)
        if args.format == "json"
        else _markdown(result)
    )
    return 0
