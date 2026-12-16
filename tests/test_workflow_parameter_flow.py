import unittest

from ispopt.workflow.parameter_flow import parameter_flow


KERNEL = """
int value = p[0] + 10;
int threshold = value + t * 3;
int residual = (value - 2 * t) / 3;
return threshold + residual;
"""


def node(name, *sources, t=0, body="return p[0];"):
    row = {
        "id": name,
        "inputs": [{"source": source} for source in sources],
        "body": body,
    }
    if t is not None:
        row["t"] = t
    return row


def graph(*nodes, output="result"):
    return {"nodes": list(nodes), "output": output}


def fusion(*, source_t=17, target_t=-2, body=KERNEL):
    old = graph(
        node("estimator", "current", t=source_t, body=KERNEL),
        node("result", "estimator"),
    )
    new = graph(node("result", "current", t=target_t, body=body))
    return old, new


class ParameterFlowTests(unittest.TestCase):
    def test_reports_parameter_binding_when_active_kernel_is_fused(self):
        self.assertEqual(
            parameter_flow(*fusion()),
            [
                {
                    "source_node": "estimator",
                    "target_node": "result",
                    "field": "t",
                    "reference_value": 17,
                    "candidate_value": -2,
                    "matched_contexts": 2,
                    "strength": "high",
                }
            ],
        )

    def test_ignores_layout_and_comments_in_migrated_code(self):
        old, new = fusion(body=KERNEL.replace("+ t *", "+/**/t/* t */ *"))
        old["nodes"][0]["storage"] = "line"
        new["nodes"][0]["storage"] = "inline"
        self.assertEqual(len(parameter_flow(old, new)), 1)

    def test_inserted_target_can_replace_input_to_retained_consumer(self):
        old, _ = fusion()
        new = graph(
            node("replacement", "current", t=3, body=KERNEL),
            node("result", "replacement"),
        )
        (result,) = parameter_flow(old, new)
        self.assertEqual(result["target_node"], "replacement")

    def test_disabled_old_kernel_is_still_a_possible_source(self):
        old, new = fusion()
        new["nodes"].insert(0, old["nodes"][0])
        self.assertEqual(len(parameter_flow(old, new)), 1)
        new["nodes"][1]["inputs"].append({"source": "estimator"})
        self.assertEqual(parameter_flow(old, new), [])

    def test_ignores_nodes_outside_the_related_active_path(self):
        source = node("estimator", "current", t=17, body=KERNEL)
        sibling = node("filter", "current")
        old = graph(source, sibling, node("result", "estimator", "filter"))
        new = graph(node("filter", "current", body=KERNEL), node("result", "filter"))
        self.assertEqual(parameter_flow(old, new), [])
        old["output"] = "filter"
        self.assertEqual(parameter_flow(old, new), [])

    def test_ignores_preexisting_contexts_and_changed_body_with_one_match(self):
        old, new = fusion()
        old["nodes"][-1]["body"] = KERNEL.replace("threshold + residual", "threshold")
        self.assertEqual(parameter_flow(old, new), [])
        old, new = fusion(body=KERNEL.replace("(value - 2 * t) / 3", "p[1]"))
        self.assertEqual(parameter_flow(old, new), [])

    def test_ignores_t_in_comments_literals_fields_and_longer_identifiers(self):
        examples = (
            "// ignored \\\n" + KERNEL.replace("\n", "\\\n") + "\nreturn p[0];",
            f"/* {KERNEL} */ return p[0];",
            f'const char *message = "{KERNEL.replace(chr(10), " ")}"; return p[0];',
            KERNEL.replace(" t", " settings.t"),
            KERNEL.replace(" t", " settings->t"),
            KERNEL.replace(" t", " shift_t"),
            KERNEL.replace(" t", " t2"),
            "{ int t = 3;" + KERNEL + "}",
        )
        for body in examples:
            with self.subTest(body=body):
                old, new = fusion(body=body)
                old["nodes"][0]["body"] = body
                self.assertEqual(parameter_flow(old, new), [])

    def test_skips_implicit_equal_or_invalid_values(self):
        for source_t, target_t in ((None, 0), (1, None), (3, 3), (True, 3), (3, 1024)):
            with self.subTest(source_t=source_t, target_t=target_t):
                self.assertEqual(
                    parameter_flow(*fusion(source_t=source_t, target_t=target_t)), []
                )

    def test_reports_no_unique_binding_when_two_sources_match(self):
        old, new = fusion()
        old["nodes"].insert(1, node("alternate", "current", t=-2, body=KERNEL))
        old["nodes"][-1]["inputs"].append({"source": "alternate"})
        self.assertEqual(parameter_flow(old, new), [])

    def test_limits_body_node_and_output_size(self):
        old, new = fusion(body=KERNEL + " " * 10_000)
        self.assertEqual(parameter_flow(old, new), [])
        old, new = fusion()
        old["nodes"].extend(node(f"spare_{i}", "current") for i in range(65))
        self.assertEqual(parameter_flow(old, new), [])

        old_nodes, new_nodes, results = [], [], []
        for i in reversed(range(10)):
            source, target = f"estimator_{i:02d}", f"fused_{i:02d}"
            old_nodes.extend(
                [node(source, "current", t=3, body=KERNEL), node(target, source)]
            )
            new_nodes.append(node(target, "current", body=KERNEL))
            results.append(target)
        old = graph(*old_nodes, node("result", *results))
        new = graph(*new_nodes, node("result", *results))
        output = parameter_flow(old, new)
        self.assertEqual(
            [row["target_node"] for row in output],
            [f"fused_{i:02d}" for i in range(8)],
        )


if __name__ == "__main__":
    unittest.main()
