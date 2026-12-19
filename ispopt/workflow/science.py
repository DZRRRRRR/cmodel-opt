"""Launch bounded numerical experiments in a mandatory native sandbox."""

import importlib.machinery
import json
from math import isfinite
import os
from pathlib import Path
import selectors
import shutil
import signal
import subprocess
import sys
import sysconfig
from tempfile import TemporaryDirectory, TemporaryFile
from time import monotonic

from .worker import _backend


MAX_SOURCE = 4096
_MAX_ROWS = 4096
_MAX_INPUT = 768 * 1024
_MAX_OUTPUT = 192 * 1024
_TIMEOUT = 8
_ALIASES = frozenset("xyzwuvst")
_EXACT_INTEGER = 2**53 - 1
_ENTRY = Path(__file__).with_name("science_worker.py")
_ERRORS = {
    "syntax": "unsupported numerical program syntax",
    "budget": "numerical program exceeded its work or array budget",
    "arithmetic": "numeric operation failed or produced a nonfinite value",
    "result": "assign result to a finite real vector matching the input length",
    "library": "NumPy or an interpreter library is unavailable inside the sandbox",
    "protocol": "invalid science worker input",
}


def describe():
    return {
        "syntax": (
            "Write statements in the numerical Python subset; NumPy is prebound as np. "
            "No imports, arbitrary attributes, filesystem, network, or host execution. "
            "Use local assignment and +=, if/else on scalar conditions, and for i in range(n) "
            "where n is a literal or len(input), at most 4096. Use numeric scalars, "
            "arrays, list/tuple constructors, arithmetic + - * / // % @, comparisons, "
            "and array indexing/slicing. Inputs are read-only float64 vectors. "
            "NumPy infers array dtypes. Integer operations must have a checkable signed "
            "range, and integer operands converted to float64 must fit within ±2^53. "
            "Assign result a finite real vector of equal length. Nonfinite intermediates fail. "
            "Node rows follow the generated test grid, not image neighborhoods or time. "
            "Trace rows retain their declared order, with no inferred geometry or timing. "
            "Examples of available np functions: array, zeros, reshape, stack, convolve, roll, "
            "diff, dot, sum, mean, min, max, clip, where, real, imag, abs, sqrt, "
            "sin, cos, exp, log, floor, ceil, trunc, sign, minimum, maximum, and "
            "np.fft.fft, ifft, rfft, irfft. Arguments are positional. "
            "Code: up to 4096 ASCII characters. Arrays: up to 65536 elements. "
            "Aggregate operation budget applies."
        ),
        "examples": {
            "neighborhood": "result = np.convolve(x, [0.25, 0.5, 0.25], 'same')",
            "matrix": "panel = np.stack([x,y], 1)\nresult = panel @ np.array([0.75,0.25])",
            "temporal": (
                "state = 0\nresult = np.zeros(len(x))\nfor i in range(len(x)):\n"
                "    state = 0.75 * state + 0.25 * x[i]\n    result[i] = state"
            ),
            "spectral": "result = np.real(np.fft.ifft(np.fft.fft(x)))",
        },
    }


def _payload(code, inputs):
    if (
        type(code) is not str
        or not 1 <= len(code) <= MAX_SOURCE
        or not code.isascii()
        or not code.strip()
    ):
        raise ValueError("provide 1 to 4096 ASCII characters of numerical code")
    if (
        type(inputs) is not dict
        or not 1 <= len(inputs) <= len(_ALIASES)
        or any(type(key) is not str or key not in _ALIASES for key in inputs)
    ):
        raise ValueError("input keys must be selected from x,y,z,w,u,v,s,t")
    size = None
    for column in inputs.values():
        if (
            type(column) is not list
            or not 1 <= len(column) <= _MAX_ROWS
            or (size is not None and len(column) != size)
            or any(type(x) is not int or abs(x) > _EXACT_INTEGER for x in column)
        ):
            raise ValueError(
                "supply matching vectors of 1 to 4096 exactly representable integers"
            )
        size = len(column)
    raw = json.dumps(
        {"code": code, "inputs": inputs}, ensure_ascii=True, separators=(",", ":")
    ).encode()
    if len(raw) > _MAX_INPUT:
        raise ValueError("science input exceeds the byte limit")
    return raw, size


def _runtime():
    executable = Path(sys.executable).resolve(strict=True)
    if (
        sys.platform == "darwin"
        and sysconfig.get_config_var("PYTHONFRAMEWORK") == "Python"
    ):
        # Framework bin/python launches an app executable using posix_spawn.
        # Execute that fixed bundled interpreter directly while denying forks.
        prefix = Path(sys.base_prefix).resolve()
        app = prefix / "Resources/Python.app/Contents/MacOS/Python"
        if app.is_file() and app.resolve().is_relative_to(prefix):
            executable = app.resolve(strict=True)
    standard = [
        Path(sysconfig.get_path(key)).resolve(strict=True)
        for key in ("stdlib", "platstdlib")
    ]
    libraries = {
        path
        for root in standard
        for path in root.iterdir()
        if path.stem in sys.stdlib_module_names or path.name == "lib-dynload"
    }
    prefixes = {Path(sys.base_prefix).resolve(), Path(sys.prefix).resolve()}
    for prefix in prefixes:
        libraries.update((prefix / "lib").glob("lib*.dylib"))
        libraries.update((prefix / "lib").glob("lib*.so*"))

    sites = list(
        dict.fromkeys(sysconfig.get_path(key) for key in ("platlib", "purelib"))
    )
    spec = importlib.machinery.PathFinder.find_spec("numpy", sites)
    if not spec or not spec.origin or not spec.submodule_search_locations:
        raise ValueError("NumPy is not installed in the selected Python environment")
    package = Path(spec.origin).resolve(strict=True).parent
    libraries.add(package)
    adjacent = package.with_name("numpy.libs")
    if adjacent.is_dir():
        libraries.add(adjacent)
    if sys.platform == "darwin":
        libraries.update(_mach_libraries([executable, *sorted(package.rglob("*.so"))]))
    return executable, libraries, package.parent


def _mach_libraries(binaries):
    """Permit exact external linked libraries, including Homebrew OpenBLAS."""
    inspector = Path("/usr/bin/otool")
    if not inspector.is_file():
        return set()
    seen, libraries = set(), set()
    pending = list(binaries)
    while pending and len(seen) < 128:
        batch = sorted(set(pending) - seen)[: 128 - len(seen)]
        if not batch:
            break
        seen.update(batch)
        pending = []
        try:
            linked = subprocess.run(
                [str(inspector), "-L", *map(str, batch)],
                check=True,
                capture_output=True,
                env={"PATH": os.defpath, "LANG": "C"},
                timeout=1,
            ).stdout
        except (OSError, subprocess.SubprocessError):
            continue
        binary = None
        known = {str(path): path for path in batch}
        for line in linked.decode("utf-8", errors="replace").splitlines():
            if not line.startswith("\t"):
                binary = known.get(line.removesuffix(":"))
                continue
            if binary is None:
                continue
            dependency = line.strip().split(" (", 1)[0]
            library = Path(dependency)
            if dependency.startswith(("@loader_path/", "@rpath/")):
                library = binary.parent / dependency.partition("/")[2]
            if (
                library.is_absolute()
                and not library.is_relative_to("/System")
                and not library.is_relative_to("/usr/lib")
                and library.is_file()
            ):
                libraries.add(library)
                libraries.add(library.parent.resolve() / library.name)
                pending.append(library.resolve())
    return libraries


def _system(backend):
    paths = (
        ("/System/Library", "/usr/lib", "/private/var/db/dyld")
        if backend == "seatbelt"
        else ("/lib", "/lib64", "/usr/lib", "/usr/lib64", "/etc/ld.so.cache")
    )
    return {Path(path) for path in paths if Path(path).exists()}


def _sandbox_command(backend, launcher, executable, libraries, stage, scratch, argv):
    system = _system(backend)
    readable = {executable, stage, scratch, *libraries, *system}
    if backend == "seatbelt":
        # No network, child creation, credentials, or file writes beyond scratch.
        def rule(kind, path):
            return f"({kind} {json.dumps(str(path))})"

        roots = readable | {path.resolve() for path in readable}
        read = " ".join(
            rule("subpath" if path.is_dir() else "literal", path)
            for path in sorted(roots)
        )
        listings = " ".join(
            rule("literal", path)
            for path in sorted({lib.parent.resolve() for lib in libraries})
        )
        ancestors = {parent for path in roots for parent in path.parents}
        metadata = " ".join(rule("literal", path) for path in sorted(ancestors))
        execute = rule("literal", executable)
        write = rule("subpath", scratch)
        profile = (
            f"(version 1) (deny default) (allow process-exec {execute}) "
            "(allow sysctl-read) (allow process-info* (target self)) "
            f'(allow file-read* {read} {listings} (literal "/") (literal "/dev/null") '
            '(literal "/dev/random") (literal "/dev/urandom")) '
            f"(allow file-read-metadata {metadata}) "
            f'(allow file-write* {write} (literal "/dev/null"))'
        )
        return [str(launcher), "-p", profile, *argv]
    if backend != "bubblewrap":
        raise ValueError("a supported native science sandbox is required")
    command = [
        str(launcher),
        "--unshare-all",
        "--die-with-parent",
        "--new-session",
        "--cap-drop",
        "ALL",
        "--dev",
        "/dev",
    ]
    # Bind only native system libraries, the Python runtime and its NumPy
    # package. Never mount the actual cwd, home, environment, or a project.
    roots = {path.resolve() for path in readable}
    mounts = {
        path
        for path in roots - {scratch}
        if not any(path != root and path.is_relative_to(root) for root in roots)
    }
    for path in sorted(mounts):
        command.extend(("--ro-bind", str(path), str(path)))
    # Ubuntu commonly uses merged-/usr symlinks such as /lib64. Some
    # interpreters also include a standalone libpython SONAME symlink.
    for link in sorted(path for path in readable if path.is_symlink()):
        if not any(link.is_relative_to(root) for root in mounts):
            command.extend(("--symlink", str(link.resolve()), str(link)))
    return [
        *command,
        "--bind",
        str(scratch),
        str(scratch),
        "--chdir",
        str(scratch),
        "--",
        *argv,
    ]


def _environment(scratch):
    return {
        "HOME": str(scratch),
        "TMPDIR": str(scratch),
        "PATH": os.defpath,
        "LANG": "C",
        "OPENBLAS_NUM_THREADS": "1",
        "OMP_NUM_THREADS": "1",
        "VECLIB_MAXIMUM_THREADS": "1",
        "MKL_NUM_THREADS": "1",
    }


def _bounded_response(child, deadline):
    data = bytearray()
    with selectors.DefaultSelector() as selector:
        selector.register(child.stdout, selectors.EVENT_READ)
        while True:
            remaining = deadline - monotonic()
            if remaining <= 0 or not selector.select(remaining):
                raise ValueError("science worker exceeded its time limit")
            chunk = os.read(
                child.stdout.fileno(), min(65536, _MAX_OUTPUT + 1 - len(data))
            )
            if not chunk:
                break
            data.extend(chunk)
            if len(data) > _MAX_OUTPUT:
                raise ValueError("science worker exceeded its response limit")
    try:
        status = child.wait(timeout=max(0, deadline - monotonic()))
    except subprocess.TimeoutExpired:
        raise ValueError("science worker exceeded its time limit") from None
    if status:
        raise ValueError("native science sandbox or worker unavailable")
    return bytes(data)


def _launch(command, scratch, payload):
    with TemporaryFile() as stdin:
        stdin.write(payload)
        stdin.seek(0)
        try:
            with subprocess.Popen(
                command,
                stdin=stdin,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                env=_environment(scratch),
                cwd=scratch,
                start_new_session=True,
            ) as child:
                try:
                    return _bounded_response(child, monotonic() + _TIMEOUT)
                finally:
                    if child.poll() is None:
                        try:
                            os.killpg(child.pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
        except OSError:
            raise ValueError("native science sandbox or worker unavailable") from None


def _decode(raw, size):
    try:
        result = json.loads(raw)
    except (ValueError, UnicodeError, RecursionError):
        raise ValueError("invalid response from science worker") from None
    if (
        type(result) is dict
        and set(result) == {"error"}
        and type(result["error"]) is str
    ):
        raise ValueError(
            _ERRORS.get(result["error"], "invalid response from science worker")
        )
    if (
        type(result) is not list
        or len(result) != size
        or any(
            type(value) not in (float, int) or abs(value) > 1e100 or not isfinite(value)
            for value in result
        )
    ):
        raise ValueError(
            "assign result to a finite real vector matching the input length"
        )
    return result


def evaluate(code: str, inputs: dict[str, list[int]]) -> list[int | float]:
    """Evaluate a restricted numerical program in an isolated local process."""
    payload, size = _payload(code, inputs)
    try:
        backend, launcher = _backend("sandbox")
    except ValueError:
        raise ValueError("a supported native science sandbox is required") from None
    try:
        executable, libraries, installed = _runtime()
        with TemporaryDirectory(prefix="ispopt-science-") as directory:
            root = Path(directory).resolve()
            stage, scratch = root / "stage", root / "scratch"
            stage.mkdir(mode=0o700)
            scratch.mkdir(mode=0o700)
            entry = stage / "science_worker.py"
            shutil.copyfile(_ENTRY, entry)
            argv = [str(executable), "-I", "-S", "-B", str(entry), str(installed)]
            command = _sandbox_command(
                backend, launcher, executable, libraries, stage, scratch, argv
            )
            return _decode(_launch(command, scratch, payload), size)
    except OSError:
        raise ValueError(
            "native science sandbox or interpreter libraries unavailable"
        ) from None
