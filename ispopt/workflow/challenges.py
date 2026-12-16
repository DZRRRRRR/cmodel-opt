"""Derive small, falsifiable research questions from public development inputs."""

from collections import Counter

from .model_context import _number, _obj, _public_name, _token

try:
    from pycparser import c_ast as ast

    from ispopt.intcode import ASSIGN, BINARY, bounds, literal, parse
except ModuleNotFoundError as error:
    if error.name != "pycparser":
        raise
    ast = None


_OUTPUT_ERROR_NAMES = {
    "mae": ("mae", "all_vs_original_mae"),
    "p99": ("p99", "pixel_vs_original_p99"),
    "max": ("max", "pixel_vs_original_max"),
}


def source_analysis_available():
    """Whether the optional checked integer AST parser is installed."""
    return ast is not None


def _name(value):
    return _token(value) and _public_name(value)


def _behavior_question(objective):
    """Use only public observation constraints. Omit native measure names."""
    limits = _obj(objective.get("quality_limits"))
    errors = {}
    for metric, names in _OUTPUT_ERROR_NAMES.items():
        values = {
            limits[name]
            for name in names
            if _number(limits.get(name)) and limits[name] >= 0
        }
        if len(values) == 1:
            errors[metric] = values.pop()
    quality_bound_count = sum(
        _name(key) and _number(value) for key, value in limits.items()
    )
    probe_directions = Counter()
    for key, value in _obj(objective.get("external_probe_limits")).items():
        if not _name(key) or not _number(value):
            continue
        words = set(key.lower().replace("-", "_").replace(".", "_").split("_"))
        minimum = bool(words & {"min", "minimum"})
        maximum = bool(words & {"max", "maximum"})
        direction = "unspecified" if minimum == maximum else "min" if minimum else "max"
        probe_directions[direction] += 1
    exact_preferred = objective.get("selection") == "exact-preferred"
    if not (probe_directions or quality_bound_count or exact_preferred):
        return None
    if probe_directions["min"] and probe_directions["max"]:
        contrast = (
            "Choose one public minimum-response bound and one public maximum-response "
            "bound. Derive matched admissible input pairs that require a response in one "
            "condition and constrain it in the other."
        )
    elif probe_directions:
        contrast = (
            "Choose a public response bound. Derive a controlled input pair and the "
            "observable change that would cross that bound."
        )
    else:
        contrast = (
            "Choose a public quality bound, or sample equality if required. Derive "
            "admissible input pairs whose reference outputs must remain distinguishable."
        )
    return {
        "kind": "behavior_first",
        "scope": "public_behavior",
        "evidence": {
            "output_error_limits": errors,
            "quality_bound_count": quality_bound_count,
            "probe_bound_counts": dict(sorted(probe_directions.items())),
            "sample_exact_preferred": exact_preferred,
        },
        "test": (
            f"{contrast} Using the public input and output contract, derive the minimum "
            "distinctions a cheaper input-to-output rule would need to preserve. "
            "Predict a failing case, including input extremes, adjacent integer values at "
            "a decision boundary, and spatial boundaries where applicable. Compare original "
            "and proposed outputs on those same pairs using the public bounds."
        ),
    }


class _ReturnSlice:
    """Backwards may-dependence on input ports in the checked integer subset."""

    def __init__(self, port_count):
        self.port_count = port_count
        self.remaining = 6000

    def _tick(self):
        self.remaining -= 1
        if self.remaining < 0:
            raise ValueError("slice budget exceeded")

    def _check_declarations(self, node, names):
        """Reject shadowing so backward variable names identify one binding."""
        self._tick()
        if isinstance(node, ast.Compound):
            local = names.copy()
            for statement in node.block_items or []:
                self._check_declarations(statement, local)
        elif isinstance(node, ast.Decl):
            if node.name in names:
                raise ValueError("shadowed declaration")
            names.add(node.name)
        elif isinstance(node, ast.For):
            local = names.copy()
            if isinstance(node.init, ast.DeclList):
                for declaration in node.init.decls:
                    self._check_declarations(declaration, local)
            self._check_declarations(node.stmt, local)
        elif isinstance(node, ast.If):
            self._check_declarations(node.iftrue, names.copy())
            self._check_declarations(node.iffalse, names.copy())

    def _expr(self, node, ranges):
        self._tick()
        if isinstance(node, ast.Constant):
            literal(node)
            return set()
        if isinstance(node, ast.ID) and node.name != "p":
            return {node.name}
        if (
            isinstance(node, ast.ArrayRef)
            and isinstance(node.name, ast.ID)
            and node.name.name == "p"
        ):
            address = self._expr(node.subscript, ranges)
            span = bounds(node.subscript, ranges)
            low, high = (0, self.port_count - 1) if span is None else span
            if not 0 <= low <= high < self.port_count:
                raise ValueError("invalid port range")
            return address.union(range(low, high + 1))
        if isinstance(node, ast.BinaryOp) and node.op in BINARY:
            return self._expr(node.left, ranges) | self._expr(node.right, ranges)
        if isinstance(node, ast.UnaryOp) and node.op in ("!", "~", "-", "+"):
            return self._expr(node.expr, ranges)
        if isinstance(node, ast.TernaryOp):
            return set().union(
                *(self._expr(child, ranges) for _, child in node.children())
            )
        raise ValueError("unsupported expression")

    def _block(self, node, live, ranges):
        self._tick()
        if node is None:
            return live, False
        if isinstance(node, ast.Compound):
            relevant = False
            for statement in reversed(node.block_items or []):
                live, effect = self._block(statement, live, ranges)
                relevant |= effect
            return live, relevant
        if isinstance(node, ast.Return):
            return self._expr(node.expr, ranges), True
        if (
            isinstance(node, ast.Decl)
            and node.init is not None
            and isinstance(node.type, ast.TypeDecl)
        ):
            return self._assign(node.name, node.init, live, ranges)
        if (
            isinstance(node, ast.Assignment)
            and isinstance(node.lvalue, ast.ID)
            and node.op in ASSIGN
        ):
            return self._assign(
                node.lvalue.name, node.rvalue, live, ranges, update=node.op != "="
            )
        if isinstance(node, ast.If):
            condition = bounds(node.cond, ranges)
            if condition == (0, 0) or (
                condition and not condition[0] <= 0 <= condition[1]
            ):
                branch = node.iffalse if condition == (0, 0) else node.iftrue
                return self._block(branch, live, ranges)
            left, left_effect = self._block(node.iftrue, live, ranges)
            right, right_effect = self._block(node.iffalse, live, ranges)
            if left_effect or right_effect:
                return left | right | self._expr(node.cond, ranges), True
            return live, False
        if isinstance(node, ast.For):
            return self._loop(node, live, ranges)
        raise ValueError("unsupported statement")

    def _assign(self, name, value, live, ranges, *, update=False):
        if name not in live:
            return live, False
        other = live if update else live - {name}
        return other | self._expr(value, ranges), True

    def _loop(self, node, live, ranges):
        init, cond, step = node.init, node.cond, node.next
        if not isinstance(init, ast.DeclList) or len(init.decls) != 1:
            raise ValueError("unsupported loop initializer")
        declaration = init.decls[0]
        name = declaration.name
        if not (
            isinstance(cond, ast.BinaryOp)
            and cond.op in ("<", "<=")
            and isinstance(cond.left, ast.ID)
            and cond.left.name == name
            and isinstance(step, ast.UnaryOp)
            and step.op in ("++", "p++")
            and isinstance(step.expr, ast.ID)
            and step.expr.name == name
        ):
            raise ValueError("unsupported loop bounds")
        start, stop = literal(declaration.init), literal(cond.right) + (cond.op == "<=")
        if not 0 < stop - start <= 1024:
            raise ValueError("invalid loop bounds")
        inner = {**ranges, name: (start, stop - 1)}
        current, relevant = live, False
        for iteration in range(stop - start):
            before, effect = self._block(node.stmt, current, inner)
            relevant |= effect
            # Use the declared interval each pass. Join possible earlier uses once
            # multiple iterations may contribute to the returned result.
            joined = before if iteration == 0 else current | before
            if joined == current:
                break
            current = joined
        return current - {name}, relevant

    def reads(self, body):
        if not isinstance(body, str) or not 1 <= len(body) <= 10000:
            return set()
        try:
            function = parse("int candidate(const int *p, int t) {\n" + body + "\n}")
            self._check_declarations(function.body, {"p", "t"})
            live, _ = self._block(function.body, set(), {})
        except (ValueError, RecursionError, AttributeError):
            return set()
        ports = {item for item in live if type(item) is int}
        return ports if live <= ports | {"t"} else set()


def _graph_edges(graph, objective):
    """Trace back from the declared output and slice reachable checked bodies."""
    rows = graph.get("nodes")
    if type(graph.get("version", 1)) is not int or graph.get("version", 1) != 1:
        return {}, {}, {}
    if not isinstance(rows, list) or not 1 <= len(rows) <= 128:
        return {}, {}, {}
    frames = _obj(objective.get("graph")).get("input_frames")
    if frames is not None and (
        not isinstance(frames, list)
        or len(frames) > 128
        or any(not _name(frame) for frame in frames)
        or len(set(frames)) != len(frames)
    ):
        return {}, {}, {}
    external = set(frames or [])
    nodes, order = {}, {}
    for index, row in enumerate(rows):
        name = _obj(row).get("id")
        if not _name(name) or name in nodes or name in external:
            return {}, {}, {}
        nodes[name], order[name] = row, index
    root = graph.get("output")
    if not _name(root) or root not in nodes:
        return {}, {}, {}

    declared, pending = {}, {root}
    for name in reversed(nodes):
        if name not in pending:
            continue
        ports = nodes[name].get("inputs")
        if not isinstance(ports, list) or len(ports) > 128:
            return {}, {}, {}
        sources = {}
        for index, port in enumerate(ports):
            if (
                isinstance(port, dict)
                and "source" not in port
                and _name(port.get("coord"))
            ):
                continue
            source = port if isinstance(port, str) else _obj(port).get("source")
            if not _name(source) or order.get(source, -1) >= order[name]:
                return {}, {}, {}
            if source in nodes or source in external:
                sources[index] = source
                if source in nodes:
                    pending.add(source)
            elif frames is not None and source not in external:
                return {}, {}, {}
        declared[name] = sources

    inputs, active = {}, {root}
    for name in reversed(nodes):
        if name in active:
            node = nodes[name]
            reads = _ReturnSlice(len(node["inputs"])).reads(node.get("body"))
            inputs[name] = {
                index: source
                for index, source in declared[name].items()
                if index in reads
            }
            active.update(inputs[name].values())
    # An input is listed only if the return slice reaches it through a reader.
    active_nodes = {name: {} for name in frames or [] if name in active}
    active_nodes.update({name: nodes[name] for name in nodes if name in active})
    order.update(
        {name: index - len(external) for index, name in enumerate(frames or [])}
    )
    return active_nodes, inputs, order


def _level(node):
    level = node.get("level", 0)
    return level if type(level) is int and 0 <= level <= 31 else None


def _paths(graph, objective, source_math):
    nodes, inputs, order = _graph_edges(graph, objective)
    consumers = {name: {} for name in nodes}
    for reader, ports in inputs.items():
        for index, source in ports.items():
            consumers[source].setdefault(reader, []).append(index)

    descendants, shortest, ancestors = {}, {}, {}
    for name in reversed(nodes):
        children = consumers[name]
        descendants[name] = set().union(
            *(descendants[child] for child in children), children
        )
        next_hop = min(
            children,
            key=lambda child: (len(shortest[child]), order[child]),
            default=None,
        )
        shortest[name] = [name, *shortest[next_hop]] if next_hop is not None else [name]
    for name in nodes:
        parents = set(inputs.get(name, {}).values())
        ancestors[name] = set().union(
            *(ancestors[parent] for parent in parents), parents
        )

    ranking = []
    for source, children in consumers.items():
        for consumer, ports in children.items():
            others = sorted(set(children) - {consumer}, key=order.__getitem__)
            path = [source, *shortest[consumer]]
            joins = set()
            for other in others:
                common = ({consumer} | descendants[consumer]) & (
                    {other} | descendants[other]
                )
                joins.update(name for name in common if not (ancestors[name] & common))
            computed = source in inputs
            source_level = _level(nodes[source]) if computed else None
            target_level = _level(nodes[consumer])
            crosses = (
                source_level is not None
                and target_level is not None
                and source_level != target_level
            )
            siblings = set(inputs[consumer].values()) - {source}
            edge = {
                "basis": "static_return_slice",
                "influence": "unverified",
                "source": source,
                "source_kind": "computed_node" if computed else "external_input",
                "consumer": consumer,
                "ports": ports[:8],
                "port_count": len(ports),
                "levels": [source_level, target_level],
                "other_consumers": others[:4],
                "other_inputs": sorted(siblings, key=order.__getitem__)[:4],
                "rejoins_at": sorted(joins, key=order.__getitem__)[:3],
                "output_path_prefix": path[:6],
                "edges_to_output": len(path) - 1,
            }
            links = _math_links(source_math, edge, ancestors[source])
            rank = (
                not computed,
                -sum((bool(others), bool(siblings), crosses)),
                -len(joins),
                -len(others),
                not any(link["relation"] == "edge_endpoint" for link in links),
                len(path),
                order[source],
                order[consumer],
            )
            ranking.append((rank, {**edge, "source_math": links}))
    ranking.sort(key=lambda row: row[0])
    return [evidence for _, evidence in ranking]


_MATH_KINDS = {
    "separable_kernel",
    "intermediate_rounding",
    "already_separated",
    "linear_kernel",
}


def _math_links(source_math, edge, ancestors):
    items = _obj(source_math).get("items")
    if not isinstance(items, list):
        return []
    endpoints = {edge["source"], edge["consumer"]}
    links = []
    for index, item in enumerate(items[:4]):
        finding = _obj(item)
        kind = finding.get("kind")
        if not isinstance(kind, str) or kind not in _MATH_KINDS:
            continue
        names = {
            finding[key] for key in ("node", "upstream") if _name(finding.get(key))
        }
        peers = finding.get("same_shape_peers")
        if isinstance(peers, list):
            for peer in peers[:3]:
                names.update(
                    _obj(peer)[key]
                    for key in ("node", "upstream")
                    if _name(_obj(peer).get(key))
                )
        if names & (endpoints | ancestors):
            link = {
                "item_index": index,
                "kind": kind,
                "relation": "edge_endpoint" if names & endpoints else "upstream",
            }
            witness = _obj(finding.get("rounding_witness"))
            original = witness.get("original_result")
            alternative = witness.get("alternative_result")
            # Grouped peers share shape, but the witness belongs to the stated
            # separator. Its relevance to this path must be checked by the model.
            if type(original) is type(alternative) is int and original != alternative:
                link["local_rounding_witness"] = True
            links.append(link)
    return sorted(
        links,
        key=lambda link: (link["relation"] != "edge_endpoint", link["item_index"]),
    )[:2]


_SOURCE_TESTS = {
    "ablate_under_limits": (
        "Trace the listed edge to the final output. Derive an admissible neutral or "
        "cancellation condition for its contribution. Predict which limit cases allow "
        "its removal and which require it. Compare original output with one controlled "
        "ablation of all reads on this edge, leaving other inputs and consumers fixed. Search "
        "on both sides of a gate, at integer rounding transitions and signed extrema, "
        "and at image borders and sampling phases where relevant. A single difference "
        "refutes exact removal; compare response and error bounds for bounded removal."
    ),
    "replace_information": (
        "Derive a cheaper statistic computed from admissible inputs that could replace "
        "the signal on the listed edge. Construct two inputs with the same proposed "
        "statistic and the same other retained information, then seek different original "
        "outputs or failure of a public response bound. Check the actual integers on "
        "both sides of a rounding or gating threshold, saturation, and image borders "
        "or sampling phases where relevant. State where the statistic fails and what "
        "additional information would distinguish those inputs."
    ),
}


def challenge_set(graph, objective, source_math, *, round_number=1):
    """Return a behavior view and up to two source challenges, with no measurements."""
    objective = _obj(objective)
    behavior = _behavior_question(objective)
    questions = [behavior] if behavior is not None else []
    if not source_analysis_available():
        return questions
    paths = _paths(_obj(graph), objective, source_math)
    if not paths:
        return questions
    round_index = (
        round_number - 1 if type(round_number) is int and round_number > 0 else 0
    )
    preferred = [
        path for path in paths if path["source_kind"] == "computed_node"
    ] or paths
    anchors = {}
    for path in preferred:
        anchors.setdefault(path["source"], path)
    pool = (list(anchors.values()) if len(anchors) > 1 else preferred)[:3]
    first = pool[round_index % len(pool)]
    second = next((path for path in pool if path["source"] != first["source"]), None)
    if second is None:
        second = next((path for path in preferred if path is not first), first)
    for approach, evidence in zip(_SOURCE_TESTS, (first, second), strict=True):
        test = _SOURCE_TESTS[approach]
        if any(link.get("local_rounding_witness") for link in evidence["source_math"]):
            test += (
                " For a linked rounding witness, check whether its local input is reachable "
                "and whether its difference survives to the final output."
            )
        questions.append(
            {
                "kind": "challenge_dependency",
                "scope": "development_hypothesis",
                "approach": approach,
                "test": test,
                "evidence": evidence,
            }
        )
    return questions
