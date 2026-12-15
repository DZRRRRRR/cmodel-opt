"""Evaluate through bounded local subprocesses and an opt-in OS sandbox."""

from contextlib import ExitStack
from hashlib import sha256
import json
import os
from pathlib import Path
import selectors
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time

from ispopt.explore.decode import dump
from ispopt.explore.engine import EvaluationBlocked

from .project import ROOT, digest
from .worker_entry import MAX_JSON


_ENTRY = Path(__file__).with_name("worker_entry.py").resolve()
_RETRYABLE = frozenset({"worker_timeout", "worker_crashed", "worker_unavailable"})
DEFAULT_POLICY = {"mode": "process", "timeoutSeconds": 180}


class WorkerError(ValueError):
    """Stable worker error code with an optional private adapter diagnostic."""

    def __init__(self, code, diagnostic=None):
        self.code = code
        self.retryable = code in _RETRYABLE
        self.diagnostic = diagnostic
        super().__init__(f"{code}: {diagnostic}" if diagnostic else code)


class WorkerSourceChanged(WorkerError, EvaluationBlocked):
    """A staged file no longer matches the project verified by the parent."""

    def __init__(self):
        super().__init__("sandbox_source_changed")


def _check_policy(policy):
    if (
        not isinstance(policy, dict)
        or set(policy) != {"mode", "timeoutSeconds"}
        or policy["mode"] not in ("process", "sandbox")
        or type(policy["timeoutSeconds"]) is not int
        or not 1 <= policy["timeoutSeconds"] <= 3600
    ):
        raise WorkerError("worker_policy_invalid")
    return dict(policy)


def _backend(mode):
    if mode == "process":
        if sys.platform not in ("darwin", "linux"):
            raise WorkerError("worker_unavailable")
        return "process", None
    if sys.platform == "darwin" and Path("/usr/bin/sandbox-exec").is_file():
        return "seatbelt", Path("/usr/bin/sandbox-exec")
    if sys.platform == "linux" and (launcher := shutil.which("bwrap", path=os.defpath)):
        return "bubblewrap", Path(launcher).resolve()
    raise WorkerError("sandbox_unavailable")


def worker_identity(policy):
    """Frozen policy and launcher fingerprints without starting a worker."""
    policy = _check_policy(policy)
    name, executable = _backend(policy["mode"])
    try:
        return {
            **policy,
            "backend": name,
            "backendSha256": digest(executable) if executable is not None else None,
            "pythonSha256": digest(Path(sys.executable).resolve(strict=True)),
            "pythonVersion": list(sys.version_info[:3]),
            "implementation": {
                "parent": digest(Path(__file__)),
                "entry": digest(_ENTRY),
            },
            "pathSha256": sha256(
                os.environ.get("PATH", os.defpath).encode()
            ).hexdigest()
            if name == "process"
            else None,
        }
    except OSError as error:
        raise WorkerError("worker_unavailable") from error


def _system_reads(backend):
    if backend == "seatbelt":
        paths = (
            "/System/Library",
            "/usr/lib",
            "/usr/bin",
            "/bin",
            "/Library/Developer/CommandLineTools",
            "/private/var/db/dyld",
        )
    else:
        paths = ("/usr", "/bin", "/sbin", "/lib", "/lib64", "/etc/ld.so.cache")
    roots = {Path(path) for path in paths if Path(path).exists()}
    for path in (Path(sys.base_prefix), Path(sys.executable).resolve()):
        # Do not allow a development interpreter rooted in an arbitrary private
        # home tree. Permit only the interpreter's own installation.
        resolved = path.resolve()
        if resolved == Path("/"):
            raise WorkerError("sandbox_unavailable")
        if resolved == Path("/usr") and backend == "seatbelt":
            continue
        roots.add(resolved)
    return tuple(sorted(roots))


def _check_private_paths(project, private_paths, roots):
    paths = (project.directory, *project.paths.values(), *map(Path, private_paths))
    resolved_roots = {root.resolve() for root in roots}
    if any(
        path.resolve().is_relative_to(root) for path in paths for root in resolved_roots
    ):
        raise WorkerError("sandbox_path_overlap")


def _plain_relative(value):
    path = Path(value)
    if not path.parts or path.is_absolute() or ".." in path.parts:
        raise WorkerError("sandbox_project_paths")
    return path


def _read_project_file(project_dir, source, stack, *, metadata_only=False):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY
    parent = os.open(project_dir, flags)
    stack.callback(os.close, parent)
    parts = source.relative_to(project_dir).parts
    for name in parts[:-1]:
        parent = os.open(name, flags, dir_fd=parent)
        stack.callback(os.close, parent)
    handle = None
    if metadata_only:
        identity = os.stat(parts[-1], dir_fd=parent, follow_symlinks=False)
    else:
        fd = os.open(
            parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent
        )
        handle = stack.enter_context(os.fdopen(fd, "rb"))
        identity = os.fstat(fd)
    if not stat.S_ISREG(identity.st_mode):
        raise WorkerSourceChanged()
    return handle, (identity.st_dev, identity.st_ino)


class _SandboxProject:
    def __init__(self, project, private_paths, roots):
        if not project.plugin:
            raise WorkerError("sandbox_adapter_unsupported")
        _check_private_paths(project, private_paths, roots)
        self.plugin = {
            "file": str(_plain_relative(project.plugin[1])),
            "factory": project.plugin[2],
        }
        assets = project.config["assets"]
        self.entries = {
            role: _plain_relative(assets[role])
            for role in assets
            if role != "dependencies"
        }
        self.entries.update(
            {
                f"dependency-{index}": _plain_relative(path)
                for index, path in enumerate(assets.get("dependencies", []))
            }
        )
        self.entries["adapter"] = Path(self.plugin["file"])
        self.sources = dict(project.paths)
        self.project_dir = project.directory
        self.expected = project.frozen_assets()
        holdout = self.sources["holdout"]
        try:
            with ExitStack() as stack:
                _, self.holdout_identity = _read_project_file(
                    self.project_dir, holdout, stack, metadata_only=True
                )
            for role, source in self.sources.items():
                if role != "holdout" and source == holdout:
                    raise WorkerError("sandbox_holdout_alias")
        except OSError as error:
            raise WorkerError("sandbox_project_unavailable") from error

    def stage(self, target, audit):
        target.mkdir(mode=0o700)
        copied = {}
        for role, relative in self.entries.items():
            if role == "holdout" and not audit:
                continue
            output = target / relative
            try:
                with ExitStack() as stack:
                    source, identity = _read_project_file(
                        self.project_dir, self.sources[role], stack
                    )
                    if role != "holdout" and (
                        identity == self.holdout_identity
                        or relative == self.entries["holdout"]
                    ):
                        raise WorkerError("sandbox_holdout_alias")
                    if relative not in copied:
                        output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                        staged = stack.enter_context(output.open("xb"))
                    else:
                        staged = None
                    actual = sha256()
                    while chunk := source.read(1024 * 1024):
                        actual.update(chunk)
                        if staged is not None:
                            staged.write(chunk)
                    file_hash = actual.hexdigest()
                    if (
                        file_hash != self.expected[role]
                        or copied.get(relative, file_hash) != file_hash
                    ):
                        raise WorkerSourceChanged()
                    copied[relative] = file_hash
            except OSError as error:
                raise WorkerSourceChanged() from error


def _seatbelt_command(launcher, roots, stage, scratch, argv):
    def criterion(kind, path):
        return f"({kind} {json.dumps(str(path), ensure_ascii=False)})"

    readable = [*roots, stage, scratch]
    allow_read = " ".join(
        criterion("subpath" if path.is_dir() else "literal", path) for path in readable
    )
    ancestors = sorted({ancestor for path in readable for ancestor in path.parents})
    metadata = " ".join(criterion("literal", path) for path in ancestors)
    write = criterion("subpath", scratch)
    profile = (
        "(version 1) (deny default) "
        "(allow process-exec process-fork sysctl-read) "
        "(allow process-info* (target self)) "
        f'(allow file-read* {allow_read} (literal "/") (literal "/dev/null") '
        '(literal "/dev/random") (literal "/dev/urandom")) '
        f"(allow file-read-metadata {metadata}) "
        f'(allow file-write* {write} (literal "/dev/null"))'
    )
    return [str(launcher), "-p", profile, *argv]


def _bubblewrap_command(launcher, roots, stage, scratch, argv):
    command = [
        str(launcher),
        "--unshare-all",
        "--die-with-parent",
        "--new-session",
        "--cap-drop",
        "ALL",
        "--proc",
        "/proc",
        "--dev",
        "/dev",
        "--dir",
        str(stage.parent),
    ]
    for path in roots:
        if path.is_symlink():
            command.extend(("--symlink", os.readlink(path), str(path)))
        elif not any(path != root and path.is_relative_to(root) for root in roots):
            command.extend(("--ro-bind", str(path), str(path)))
    return [
        *command,
        "--ro-bind",
        str(stage),
        str(stage),
        "--bind",
        str(scratch),
        str(scratch),
        "--chdir",
        str(stage / "project"),
        "--",
        *argv,
    ]


def _read_response(child, deadline):
    data = bytearray()
    with selectors.DefaultSelector() as selector:
        selector.register(child.stdout, selectors.EVENT_READ)
        while True:
            wait = deadline - time.monotonic()
            if wait <= 0 or not selector.select(wait):
                raise WorkerError("worker_timeout")
            chunk = os.read(child.stdout.fileno(), min(65536, MAX_JSON + 1 - len(data)))
            if not chunk:
                break
            data.extend(chunk)
            if len(data) > MAX_JSON:
                raise WorkerError("worker_limit")
    try:
        status = child.wait(timeout=max(0, deadline - time.monotonic()))
    except subprocess.TimeoutExpired as error:
        raise WorkerError("worker_timeout") from error
    if status:
        raise WorkerError("worker_crashed")
    return bytes(data)


def _no_duplicates(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError("duplicate worker response key")
        result[key] = value
    return result


def _response(raw):
    try:
        envelope = json.loads(raw, object_pairs_hook=_no_duplicates)
        dump(envelope)  # Reject NaN, infinities, and values outside the JSON contract.
        if set(envelope) == {"ok", "result"} and envelope["ok"] is True:
            return envelope["result"]
        if envelope["ok"] is False and set(envelope) <= {"ok", "code", "diagnostic"}:
            code = envelope["code"]
            diagnostic = envelope.get("diagnostic")
            if code in ("adapter_error", "worker_limit", "worker_setup") and (
                diagnostic is None
                or isinstance(diagnostic, str)
                and len(diagnostic) <= 300
            ):
                raise WorkerError(code, diagnostic)
    except WorkerError:
        raise
    except (TypeError, KeyError, ValueError, RecursionError):
        pass
    raise WorkerError("worker_protocol")


class WorkerAdapter:
    """Engine-compatible adapter proxy. Every method starts a fresh process."""

    def __init__(self, project, *, trust_plugin, policy, private_paths=()):
        self.policy = _check_policy(policy)
        self.backend, self.launcher = _backend(self.policy["mode"])
        self.python = Path(sys.executable).resolve()
        self.project = project
        self.trust_plugin = trust_plugin
        self.roots = ()
        self.sandbox = None
        if project.plugin and not trust_plugin:
            raise WorkerError("adapter_trust_required")
        if self.backend != "process":
            self.roots = _system_reads(self.backend)
            self.sandbox = _SandboxProject(project, private_paths, self.roots)
            try:
                if self._call("probe") is not True:
                    raise WorkerError("worker_protocol")
            except WorkerError as error:
                if error.code.startswith("worker_"):
                    raise WorkerError("sandbox_unavailable") from error
                raise
        description = self._call("describe")
        if (
            not isinstance(description, dict)
            or not isinstance(description.get("name"), str)
            or not isinstance(description.get("objective"), dict)
        ):
            raise WorkerError("worker_protocol")
        self.name = description["name"]
        self.objective = description["objective"]

    def _command(self, stage, scratch):
        if not self.sandbox:
            return [sys.executable, "-I", "-B", str(_ENTRY)]
        argv = [str(self.python), "-I", "-B", "-S", str(stage / "worker_entry.py")]
        if self.backend == "seatbelt":
            return _seatbelt_command(self.launcher, self.roots, stage, scratch, argv)
        return _bubblewrap_command(self.launcher, self.roots, stage, scratch, argv)

    def _call(self, method, *args):
        with tempfile.TemporaryDirectory(prefix="ispopt-worker-") as temp:
            base = Path(temp).resolve()
            scratch = base / "scratch"
            scratch.mkdir(mode=0o700)
            stage = base / "stage"
            project_dir = self.project.directory
            request = {
                **self.policy,
                "method": method,
                "args": args,
                "config": self.project.config,
                "trustPlugin": self.trust_plugin,
            }
            if self.sandbox:
                stage.mkdir(mode=0o700)
                project_dir = stage / "project"
                if method == "probe":
                    project_dir.mkdir(mode=0o700)
                else:
                    self.sandbox.stage(project_dir, method == "audit")
                request["plugin"] = self.sandbox.plugin
                shutil.copyfile(_ENTRY, stage / "worker_entry.py")
            else:
                request["runtime"] = str(ROOT)
            request["projectDir"] = str(project_dir)
            try:
                wire = dump(request).encode()
            except (TypeError, ValueError, RecursionError) as error:
                raise WorkerError("worker_protocol") from error
            if len(wire) > MAX_JSON:
                raise WorkerError("worker_limit")
            env = {
                "PATH": os.defpath
                if self.sandbox
                else os.environ.get("PATH", os.defpath),
                "HOME": str(scratch),
                "TMPDIR": str(scratch),
                "TMP": str(scratch),
                "TEMP": str(scratch),
                "LC_ALL": "C",
                "LANG": "C",
                "OMP_NUM_THREADS": "1",
                "OPENBLAS_NUM_THREADS": "1",
            }
            with tempfile.TemporaryFile(dir=scratch) as stdin:
                stdin.write(wire)
                stdin.seek(0)
                deadline = time.monotonic() + self.policy["timeoutSeconds"]
                try:
                    child = subprocess.Popen(
                        self._command(stage, scratch),
                        cwd=project_dir,
                        env=env,
                        stdin=stdin,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.DEVNULL,
                        start_new_session=True,
                    )
                except OSError as error:
                    raise WorkerError("worker_unavailable") from error
                try:
                    return _response(_read_response(child, deadline))
                except OSError as error:
                    raise WorkerError("worker_unavailable") from error
                finally:
                    try:
                        os.killpg(child.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    child.wait()
                    child.stdout.close()

    def identity(self):
        return self._call("identity")

    def baseline(self):
        return self._call("baseline")

    def normalize(self, graph):
        return self._call("normalize", graph)

    def evaluate(self, graph):
        return self._call("evaluate", graph)

    def audit(self, graph, seed):
        return self._call("audit", graph, seed)

    def failure_guidance(self, error, graph, delta):
        detail = (
            error.diagnostic if isinstance(error, WorkerError) else str(error)[:300]
        )
        return self._call("failure_guidance", detail or "", graph, delta)
