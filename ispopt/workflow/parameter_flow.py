"""Find possible parameter binding losses when an active C kernel is fused."""

import re


_NODE_ID = re.compile(r"[A-Za-z_][A-Za-z_0-9]{0,31}\Z")
_TOKENS = re.compile(
    r"""(?P<comment>//[^\r\n]*|/\*[\s\S]*?(?:\*/|\Z))"""
    r"""|(?P<literal>"(?:\\[\s\S]|[^"\\])*"|'(?:\\[\s\S]|[^'\\])*')"""
    r"|(?P<token>[A-Za-z_]\w*|[0-9][A-Za-z_0-9.]*|->|[^\s])",
    re.ASCII,
)
_TYPES = {
    "_Bool",
    "char",
    "const",
    "double",
    "float",
    "int",
    "long",
    "short",
    "signed",
    "unsigned",
    "volatile",
    "int8_t",
    "uint8_t",
    "int16_t",
    "uint16_t",
    "int32_t",
    "uint32_t",
    "int64_t",
    "uint64_t",
    "size_t",
}
_MAX_NODES = 64
_MAX_PORTS = 128
_MAX_BODY = 10_000
_MAX_RESULTS = 8
_MAX_PARAMETER = 1023
_CONTEXT = 4
_MIN_MATCHES = 2


def _reachable(start, edges):
    found = set()
    pending = [start]
    while pending:
        name = pending.pop()
        if name in edges and name not in found:
            found.add(name)
            pending.extend(edges[name])
    return found


def _topology(graph):
    if not isinstance(graph, dict):
        return {}, {}
    rows, output = graph.get("nodes"), graph.get("output")
    if (
        not isinstance(rows, list)
        or len(rows) > _MAX_NODES
        or not isinstance(output, str)
    ):
        return {}, {}
    nodes, inputs = {}, {}
    for row in rows:
        if not isinstance(row, dict):
            return {}, {}
        name, ports = row.get("id"), row.get("inputs", [])
        if (
            not isinstance(name, str)
            or not _NODE_ID.fullmatch(name)
            or name in nodes
            or not isinstance(ports, list)
            or len(ports) > _MAX_PORTS
        ):
            return {}, {}
        nodes[name] = row
        sources = (
            port.get("source") if isinstance(port, dict) else port for port in ports
        )
        inputs[name] = [source for source in sources if isinstance(source, str)]
    active = _reachable(output, inputs)
    consumers = {name: [] for name in active}
    for name in active:
        for source in inputs[name]:
            if source in consumers:
                consumers[source].append(name)
    return {name: nodes[name] for name in sorted(active)}, consumers


def _contexts(node):
    body = node.get("body")
    if not isinstance(body, str) or len(body) > _MAX_BODY or not body.isascii():
        return set()
    # C splices lines before recognizing comments, including // comments.
    body = re.sub(r"\\\r?\n", "", body)
    tokens = [
        match.group() if match.lastgroup == "token" else "<literal>"
        for match in _TOKENS.finditer(body)
        if match.lastgroup != "comment"
    ]
    if any(token in {"#", '"', "'", "$", "\\"} for token in tokens):
        return set()
    contexts = set()
    for index, token in enumerate(tokens):
        if token != "t":
            continue
        previous = tokens[index - 1] if index else None
        following = tokens[index + 1] if index + 1 < len(tokens) else None
        if previous in _TYPES:
            # A local declaration can shadow the explicit kernel parameter.
            return set()
        if previous in {".", "->", "goto"} or (
            following == ":" and previous in {None, ";", "{", "}"}
        ):
            continue
        if _CONTEXT <= index < len(tokens) - _CONTEXT:
            window = tuple(tokens[index - _CONTEXT : index + _CONTEXT + 1])
            if "<literal>" not in window:
                contexts.add(window)
    return contexts


def parameter_flow(reference_graph, candidate_graph):
    """Return bounded lexical evidence, without inferring equivalence or changing a graph."""
    reference, old_consumers = _topology(reference_graph)
    candidate, new_consumers = _topology(candidate_graph)
    sources = {
        name: (_reachable(name, old_consumers) - {name}, _contexts(node))
        for name, node in reference.items()
        if name not in candidate
    }
    evidence = []
    for target, node in candidate.items():
        before = reference.get(target, {})
        value = node.get("t")
        if type(value) is not int or node.get("body") == before.get("body"):
            continue
        moved = _contexts(node) - _contexts(before)
        if len(moved) < _MIN_MATCHES:
            continue
        # An inserted kernel must feed an old downstream operation still active.
        downstream = (
            {target} if before else _reachable(target, new_consumers) & reference.keys()
        )
        matches = []
        for source, (descendants, contexts) in sources.items():
            count = len(moved & contexts)
            if downstream & descendants and count >= _MIN_MATCHES:
                matches.append((source, count))
        if len(matches) != 1:
            continue
        source, count = matches[0]
        expected = reference[source].get("t")
        if (
            type(expected) is int
            and abs(expected) <= _MAX_PARAMETER
            and abs(value) <= _MAX_PARAMETER
            and expected != value
        ):
            evidence.append(
                {
                    "source_node": source,
                    "target_node": target,
                    "field": "t",
                    "reference_value": expected,
                    "candidate_value": value,
                    "matched_contexts": count,
                    "strength": "high",
                }
            )
    return sorted(
        evidence,
        key=lambda item: (
            -item["matched_contexts"],
            item["source_node"],
            item["target_node"],
        ),
    )[:_MAX_RESULTS]
