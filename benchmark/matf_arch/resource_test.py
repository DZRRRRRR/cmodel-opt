"""Focused resource-schedule regression checks. Run as a unittest module."""

import unittest

from .graph import validate
from .resource import Plan, profile, score, shape


def map_node(name, inputs, body, *, level=0, storage="frame"):
    return {
        "id": name,
        "inputs": inputs,
        "body": body,
        "level": level,
        "storage": storage,
        "bits": 10,
    }


def port(source, dy=0, dx=0):
    return {"source": source, "dy": dy, "dx": dx}


def graph(*nodes):
    return {"version": 1, "nodes": list(nodes), "output": nodes[-1]["id"]}


class ResourceTests(unittest.TestCase):
    def test_dead_port_and_stage_do_not_change_score(self):
        simple = map_node("out", [port("current")], "return p[0];")
        dead = map_node("dead", [port("reference")], "return p[0] + 1;")
        with_dead = map_node("out", [port("current"), port("dead")], "return p[0];")
        self.assertEqual(score(graph(simple)), score(graph(dead, with_dead)))

    def test_line_rows_and_frame_sensitivity(self):
        source = map_node("s", [port("current")], "return p[0];", storage="line")
        output = map_node("out", [port("s", -2), port("s", 2)], "return (p[0]+p[1])/2;")
        topology = graph(source, output)
        declared = score(topology)
        self.assertEqual(declared["caches"]["s"]["rows"], 5)
        self.assertEqual(score(topology, layout="frame")["caches"]["s"]["rows"], 1080)
        self.assertLess(declared["total"], score(topology, layout="frame")["total"])

    def test_inlined_requests_deduplicate_by_clipped_point(self):
        coarse = map_node(
            "c", [port("current")], "return p[0];", storage="inline", level=1
        )
        output = map_node("out", [port("c"), port("c", dx=-1)], "return (p[0]+p[1])/2;")
        plan = Plan(validate(graph(coarse, output)), "declared")
        dims = {"out": (17, 19), "current": (17, 19), "c": shape(1, 17, 19)}
        work, accesses, _ = plan.expand("out", 0, 0, dims)
        self.assertEqual(len(work), 2)
        self.assertEqual(accesses, {("current", 0, 0)})
        self.assertEqual(profile(plan, "out", dims)["max_expanded_calls_per_point"], 3)

    def test_line_multi_consumer_requires_frame_or_recompute(self):
        shared = map_node("s", [port("current")], "return p[0];", storage="line")
        b = map_node("b", [port("s"), port("reference")], "return (p[0]+p[1])/2;")
        output = map_node("out", [port("s"), port("b")], "return (p[0]+p[1])/2;")
        topology = graph(shared, b, output)
        with self.assertRaisesRegex(ValueError, "exactly one raster consumer"):
            score(topology)
        self.assertEqual(score(topology, layout="auto")["active_layout"]["s"], "frame")

    def test_bank_pressure_is_charged_to_external_buffers(self):
        ports = [port("current", dy, dx) for dy in range(3) for dx in range(3)]
        body = "return (" + "+".join(f"p[{i}]" for i in range(9)) + ")/9;"
        measured = score(graph(map_node("out", ports, body)))
        self.assertEqual(measured["source_read_ports_per_frame_buffer"]["current"], 2)
        self.assertEqual(measured["external_input_replica_bits"], 1920 * 1080 * 10)


if __name__ == "__main__":
    unittest.main()
