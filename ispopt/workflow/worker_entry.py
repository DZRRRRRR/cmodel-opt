"""Private JSON endpoint for one evaluator operation."""

from contextlib import redirect_stdout
import importlib
import json
from pathlib import Path
import resource
import sys
from types import ModuleType


MAX_JSON = 8 * 1024 * 1024


def _limit(kind, requested):
    _, hard_limit = resource.getrlimit(kind)
    limit = (
        requested
        if hard_limit == resource.RLIM_INFINITY
        else min(requested, hard_limit)
    )
    resource.setrlimit(kind, (limit, limit))


def _limits(seconds):
    _limit(resource.RLIMIT_CORE, 0)
    _limit(resource.RLIMIT_CPU, seconds)
    _limit(resource.RLIMIT_FSIZE, 256 * 1024 * 1024)
    _limit(resource.RLIMIT_NOFILE, 128)
    if sys.platform == "linux":
        _limit(resource.RLIMIT_AS, 4 * 1024**3)


def _adapter(request):
    project_dir = Path(request["projectDir"])
    if request["mode"] == "process":
        sys.path.insert(0, request["runtime"])
        project_module = importlib.import_module("ispopt.workflow.project")
        project = project_module.Project(request["config"], project_dir)
        return project.load_adapter(trust_plugin=request["trustPlugin"])

    # The master validated and staged the sandbox manifest. The absent holdout
    # role is intentional during development. Do not construct Project here.
    sys.path.insert(0, str(project_dir))
    plugin_path = project_dir / request["plugin"]["file"]
    module = ModuleType("_ispopt_sandbox_adapter")
    module.__file__ = str(plugin_path)
    sys.modules[module.__name__] = module
    exec(compile(plugin_path.read_bytes(), str(plugin_path), "exec"), module.__dict__)
    return getattr(module, request["plugin"]["factory"])(request["config"], project_dir)


def _invoke(request):
    method = request["method"]
    if method == "probe":
        return True
    adapter = _adapter(request)
    if method == "describe":
        name, objective = adapter.name, adapter.objective
        if not isinstance(name, str) or not name or not isinstance(objective, dict):
            raise ValueError("adapter description is invalid")
        for hook in ("identity", "baseline", "normalize", "evaluate", "audit"):
            if not callable(getattr(adapter, hook, None)):
                raise ValueError("adapter is missing a required hook")
        return {"name": name, "objective": objective}
    if method == "failure_guidance":
        diagnose = getattr(adapter, method, None)
        if diagnose is None:
            return None
        error, graph, delta = request["args"]
        return diagnose(ValueError(error), graph, delta)
    if method not in ("identity", "baseline", "normalize", "evaluate", "audit"):
        raise ValueError("worker operation is unknown")
    return getattr(adapter, method)(*request["args"])


def _encode(response):
    return json.dumps(
        response, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    ).encode()


def main():
    wire = sys.stdout.buffer
    payload = sys.stdin.buffer.read(MAX_JSON + 1)
    if len(payload) > MAX_JSON:
        return 2
    try:
        request = json.loads(payload)
        _limits(request["timeoutSeconds"])
    except (OSError, ValueError, KeyError, TypeError):
        wire.write(_encode({"ok": False, "code": "worker_setup"}))
        return 0
    try:
        # Adapter prints belong to suppressed stderr. Reserve stdout for one
        # trusted result envelope. C-level output is treated as protocol failure.
        with redirect_stdout(sys.stderr):
            value = _invoke(request)
        response = _encode({"ok": True, "result": value})
    except Exception as error:
        diagnostic = None if request["method"] == "audit" else str(error)[:300]
        response = _encode(
            {
                "ok": False,
                "code": "adapter_error",
                "diagnostic": diagnostic,
            }
        )
    if len(response) > MAX_JSON:
        response = _encode({"ok": False, "code": "worker_limit"})
    wire.write(response)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
