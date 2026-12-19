"""Exercise bounded numerical programs in the native local sandbox."""

import json
import os
from pathlib import Path
import socket
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from ispopt.workflow import lab_experiment, science, science_worker


def _require_native(test):
    try:
        science._backend("sandbox")
        science._runtime()
    except ValueError as error:
        if os.environ.get("ISPOPT_TEST_REQUIRE_SANDBOX"):
            test.fail(str(error))
        test.skipTest(str(error))
    if sys.platform == "linux":
        try:
            science.evaluate("result = x", {"x": [1]})
        except ValueError as error:
            if str(error) == "native science sandbox or worker unavailable":
                if os.environ.get("ISPOPT_TEST_REQUIRE_SANDBOX"):
                    test.fail(str(error))
                test.skipTest("bubblewrap user namespaces are unavailable")
            raise


class ScienceTests(unittest.TestCase):
    def test_linux_sandbox_mounts_libraries_readonly_and_preserves_loader_aliases(self):
        with TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            system = root / "usr/lib64"
            system.mkdir(parents=True)
            loader = root / "lib64"
            loader.symlink_to(system, target_is_directory=True)
            runtime = root / "runtime"
            runtime.mkdir()
            actual = runtime / "libpython.so.1.0"
            actual.touch()
            lib = runtime / "libpython.so"
            lib.symlink_to(actual)
            executable = runtime / "python"
            executable.touch()
            stage, scratch = root / "stage", root / "scratch"
            stage.mkdir()
            scratch.mkdir()
            with patch.object(science, "_system", return_value={system, loader}):
                command = science._sandbox_command(
                    "bubblewrap",
                    "/usr/bin/bwrap",
                    executable,
                    {lib},
                    stage,
                    scratch,
                    [str(executable)],
                )
            triples = zip(command, command[1:], command[2:])
            entries = set(triples)
            self.assertIn(("--ro-bind", str(system), str(system)), entries)
            self.assertIn(("--ro-bind", str(actual), str(actual)), entries)
            self.assertIn(("--symlink", str(system), str(loader)), entries)
            self.assertIn(("--symlink", str(actual), str(lib)), entries)
            self.assertIn(("--bind", str(scratch), str(scratch)), entries)
            self.assertNotIn(str(root), command)
            self.assertIn("--unshare-all", command)

    def test_trace_passes_only_selected_inputs_to_worker_and_is_ordered(self):
        columns = ["visible", "withheld", "original_output"]
        trace = {
            "objective": {"information_columns": columns},
            "baseline": {
                "passes": True,
                "exact": True,
                "diagnostics": {
                    "information_trace": {
                        "version": 1,
                        "columns": columns,
                        "rows": [[4, 91, 5], [2, 92, 10]],
                    }
                },
            },
        }
        proposal = {
            "action": "science",
            "target": {"kind": "trace", "bindings": {"x": "visible"}},
            "code": "result = x",
            "parents": [],
            "tolerance": 0,
        }
        with patch.object(science, "evaluate", return_value=[4.0, 2.0]) as evaluate:
            record = lab_experiment.run({}, trace, proposal, [])
        evaluate.assert_called_once_with("result = x", {"x": [4, 2]})
        self.assertEqual(record["panel_type"], "ordered_development_observations")
        self.assertEqual(record["witness"]["inputs"], {"x": 2})
        self.assertEqual(record["witness"]["reference"], 10)

    def test_native_matrix_neighborhood_temporal_and_fft(self):
        _require_native(self)
        programs = science.describe()["examples"]
        inputs = {"x": [1, 2, 3, 4], "y": [4, 3, 2, 1]}
        cases = {
            "neighborhood": [1.0, 2.0, 3.0, 2.75],
            "matrix": [1.75, 2.25, 2.75, 3.25],
            "temporal": [0.25, 0.6875, 1.265625, 1.94921875],
            "spectral": [1, 2, 3, 4],
        }
        for kind, expected in cases.items():
            with self.subTest(kind=kind):
                actual = science.evaluate(programs[kind], inputs)
                for got, want in zip(actual, expected, strict=True):
                    self.assertAlmostEqual(got, want, places=10)
        self.assertEqual(
            science.evaluate("result = np.where(x > 0, x, -x)", {"x": [-2, 3]}),
            [2.0, 3.0],
        )
        self.assertEqual(science.evaluate("result = x > 0", {"x": [-2, 3]}), [0, 1])

    def test_native_assignment_matches_numpy_aliases_views_and_dtypes(self):
        _require_native(self)
        import numpy as np

        inputs = {"x": [0, 1, 2, 3]}
        programs = (
            "a = np.array(x)\nb = a\na += 1\nresult = b",
            "a = np.array(x)\nb = a[::2]\nb += 2\nresult = a",
            "a = np.array(x)\nb = a\na[1:] += a[:-1]\nresult = b",
            "a = np.array(x)\nb = np.reshape(a, (2, 2))\nb[:, 1] *= 3\nresult = a",
            "a = np.array([1, 2, 3, 4])\nb = a\na[0] += 1.5\nresult = b",
            "a = np.array([9007199254740991])\na += 2\n"
            "result = x + (a - 9007199254740991)",
            "a = np.array([9007199254740991])\na += 2\nresult = np.stack([a[0], a[0], a[0], a[0]])",
        )
        for code in programs:
            with self.subTest(code=code):
                x = np.array(inputs["x"], dtype=np.float64)
                x.flags.writeable = False
                namespace = {"np": np, "x": x}
                exec(code, namespace)
                actual = science.evaluate(code, inputs)
                self.assertEqual(actual, namespace["result"].tolist())
                self.assertIs(type(actual[0]), type(namespace["result"].tolist()[0]))

        for code in (
            "a = x\na += 1\nresult = a",
            "a = x[1:]\na += 1\nresult = x",
            "a = np.array([1, 2, 3, 4])\na += 1.5\nresult = a",
        ):
            with self.subTest(code=code):
                with self.assertRaises((ValueError, TypeError)):
                    exec(code, {"np": np, "x": x})
                with self.assertRaisesRegex(ValueError, "numeric operation"):
                    science.evaluate(code, inputs)

    def test_native_rejects_unchecked_casts_integer_overflow_and_nonfinite_results(
        self,
    ):
        _require_native(self)
        programs = (
            "a = np.array([9007199254740991]) + 2\nresult = x + a",
            "a = np.array([9007199254740991]) + 2\nresult = np.where(x > 0, 0.0, a)",
            "a = np.array([9007199254740991]) + 2\nb = np.array([a[0], 0.0])\nresult = x",
            "a = np.array([9007199254740991]) * 4096\nresult = x",
            "a = np.array([1, 2])\na[0] = 1e20\nresult = x",
            "a = x + 1e100\na = a * 1e100\na = a * 1e100\n"
            "result = x + np.where(a @ a > 0, 0, 1)",
        )
        for code in programs:
            with (
                self.subTest(code=code),
                self.assertRaisesRegex(ValueError, "numeric operation"),
            ):
                science.evaluate(code, {"x": [0, 1]})

    def test_matrix_finite_check_catches_silent_nonfinite_native_output(self):
        import numpy as np

        with (
            patch.object(np, "matmul", return_value=np.float64(np.inf)),
            self.assertRaisesRegex(ValueError, "arithmetic"),
        ):
            science_worker.run(np, "result = np.where(x @ x > 0, x, -x)", {"x": [0, 1]})

    def test_fail_closed_and_validate_input_before_launch(self):
        with (
            patch.object(science, "_backend", side_effect=ValueError),
            patch.object(science, "_launch") as launch,
        ):
            with self.assertRaisesRegex(
                ValueError, "native science sandbox is required"
            ):
                science.evaluate("result = x", {"x": [1]})
            launch.assert_not_called()
        for inputs in (
            {"reference": [1]},
            {"x": [1], "y": [1, 2]},
            {"x": [True]},
            {"x": [2**53]},
            {"x": []},
            {"x": [1] * 4097},
        ):
            with self.subTest(inputs=tuple(inputs)), self.assertRaises(ValueError):
                science.evaluate("result = x", inputs)

    def test_rejects_untrusted_syntax_bad_output_and_bounded_work(self):
        _require_native(self)
        programs = {
            "import os\nresult = x": "syntax",
            "result = np.load('same')": "syntax",
            "result = x.__class__": "syntax",
            "result = np.fft.fft.__globals__": "syntax",
            "result = open('same')": "syntax",
            "result = [item for item in x]": "syntax",
            "if 0:\n    import os\nresult = x": "syntax",
            "result = 1 / (x - x)": "numeric operation",
            "result = np.zeros((1024, 1024))": "budget",
            "result = np.zeros((4096,1)) + np.zeros((1,4096))": "budget",
            "result = np.convolve(np.zeros(4096), np.zeros(4096), 'same')": "budget",
            "result = np.fft.fft(x)": "finite real vector",
            "result = np.sum(x)": "finite real vector",
            "alias = x\nalias[0] = 0\nresult = alias": "numeric operation",
            "for i in range(4097):\n    result = x": "budget",
            "for i in range(4096):\n    for j in range(4096):\n        result = i+j": "budget",
        }
        for code, reason in programs.items():
            with self.subTest(code=code), self.assertRaisesRegex(ValueError, reason):
                science.evaluate(code, {"x": [1, 2]})

    def test_native_policy_denies_external_files_network_and_mac_fork(self):
        _require_native(self)
        backend, launcher = science._backend("sandbox")
        executable, libraries, _ = science._runtime()
        with TemporaryDirectory() as directory, socket.socket() as listener:
            # A listening loopback socket demonstrates the sandbox restriction
            # without accessing an external host.
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            port = listener.getsockname()[1]
            root = Path(directory).resolve()
            stage, scratch = root / "stage", root / "scratch"
            stage.mkdir()
            scratch.mkdir()
            secret = root / "outside-stage"
            secret.write_text("fixture")
            harness = stage / "verify.py"
            harness.write_text(
                """import json, os, socket, sys
result = {}
try:
    with open(sys.argv[1], 'r') as private:
        private.read()
    result['private'] = True
except OSError:
    result['private'] = False
try:
    with socket.create_connection(('127.0.0.1', int(sys.argv[2])), timeout=1):
        result['network'] = True
except OSError:
    result['network'] = False
if sys.platform == 'darwin':
    try:
        pid = os.fork()
        if not pid:
            os._exit(0)
        os.waitpid(pid, 0)
        result['fork'] = True
    except OSError:
        result['fork'] = False
result['protected_env'] = 'ISPOPT_TEST_SECRET' in os.environ
print(json.dumps(result))
"""
            )
            command = science._sandbox_command(
                backend,
                launcher,
                executable,
                libraries,
                stage,
                scratch,
                [
                    str(executable),
                    "-I",
                    "-S",
                    "-B",
                    str(harness),
                    str(secret),
                    str(port),
                ],
            )
            with patch.dict("os.environ", {"ISPOPT_TEST_SECRET": "fixture-secret"}):
                observed = json.loads(science._launch(command, scratch, b""))
            self.assertEqual(observed["private"], False)
            self.assertEqual(observed["network"], False)
            self.assertEqual(observed["protected_env"], False)
            if backend == "seatbelt":
                self.assertEqual(observed["fork"], False)

    def test_supervisor_enforces_response_byte_and_time_caps(self):
        _require_native(self)
        backend, launcher = science._backend("sandbox")
        executable, libraries, _ = science._runtime()
        with TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            stage, scratch = root / "stage", root / "scratch"
            stage.mkdir()
            scratch.mkdir()
            programs = (
                ("print('0' * 4096)", {"_MAX_OUTPUT": 128}, "response limit"),
                ("import time; time.sleep(30)", {"_TIMEOUT": 0.2}, "time limit"),
            )
            for code, caps, reason in programs:
                command = science._sandbox_command(
                    backend,
                    launcher,
                    executable,
                    libraries,
                    stage,
                    scratch,
                    [str(executable), "-I", "-S", "-B", "-c", code],
                )
                with self.subTest(reason=reason), patch.multiple(science, **caps):
                    with self.assertRaisesRegex(ValueError, reason):
                        science._launch(command, scratch, b"")

    def test_science_residuals_and_paired_revisions_share_integer_digest(self):
        _require_native(self)
        graph = {
            "version": 1,
            "output": "point",
            "nodes": [{"id": "point", "inputs": ["x"], "body": "return p[0];"}],
        }
        target = {
            "kind": "node",
            "node": "point",
            "bindings": {"x": "p[0]"},
            "variables": {"x": [0, 3]},
        }
        original = {
            "action": "program",
            "target": target,
            "tolerance": 0,
            "parents": [],
            "code": "result = x",
        }
        scientific = original | {"action": "science", "code": "result = x * 1.0"}
        reference = lab_experiment.run(graph, {}, original, [])
        science_reading = lab_experiment.run(graph, {}, scientific, [])
        self.assertEqual(reference["outputDigest"], science_reading["outputDigest"])
        self.assertEqual(reference["panel"], science_reading["panel"])
        self.assertEqual(science_reading["panel_type"], "exhaustive_node_grid")
        control = {"id": "r1a1", "proposal": scientific, "evidence": science_reading}
        changed = scientific | {"parents": ["r1a1"], "code": "result = x + 0.5"}
        reading = lab_experiment.run(graph, {}, changed, [control])
        self.assertEqual(reading["status"], "counterexample")
        self.assertEqual(reading["comparison"]["regressed"], 4)
        self.assertEqual(
            reading["residuals"], {"mean_error": 0.5, "mae": 0.5, "rmse": 0.5}
        )
        self.assertEqual(reading["witness"]["alternative"], 0.5)
        integer_revision = lab_experiment.run(
            graph, {}, original | {"parents": ["r1a1"]}, [control]
        )
        self.assertEqual(integer_revision["comparison"]["both_pass"], 4)

    def test_science_reports_aliased_mutation_as_a_counterexample(self):
        _require_native(self)
        graph = {
            "version": 1,
            "output": "point",
            "nodes": [{"id": "point", "inputs": ["source"], "body": "return p[0];"}],
        }
        proposal = {
            "action": "science",
            "target": {
                "kind": "node",
                "node": "point",
                "bindings": {"x": "p[0]"},
                "variables": {"x": [0, 1]},
            },
            "tolerance": 0,
            "parents": [],
            "code": "a = np.array(x)\nb = a\na += 1\nresult = b",
        }
        reading = lab_experiment.run(graph, {}, proposal, [])
        self.assertEqual(reading["status"], "counterexample")
        self.assertEqual(reading["violating_rows"], 2)
        self.assertEqual(reading["witness"]["alternative"], 1)
