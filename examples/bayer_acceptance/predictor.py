"""Run a local CModel area predictor and compare like-for-like resource proxies.

The configuration and native tool remain in the private environment. Labels and
digests are exported; argv, paths, stdout/stderr, and native reports are omitted.

For production, copy predictor.company.example.json, then set argv, value_path,
and the tool, version, scope, unit, and constraints labels to the actual
integration. Use the native prediction unit, e.g. um2. Paths in
argv and dependency_files are relative to the configuration file. Declare local
dependencies under dependencies (label to SHA-256) and use dependency_files
to verify the corresponding binaries or files, e.g. ABC and a constraints file.
Map identity fields with report_identity_paths when the report supplies those
fields. Unmapped fields come from configuration, and declared dependency
digests without a local file or report mapping are unverified.
Production measurements reject built-in fixtures and reports with metadata.example
set to true.
"""

import copy
import errno
import hashlib
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import tempfile
from decimal import Decimal, InvalidOperation, localcontext
from pathlib import Path


class PredictorError(ValueError):
    """Invalid predictor configuration, measurement, or comparison."""


_LABEL_FIELDS = ("tool", "tool_version", "scope", "unit", "constraints_id")
_REPORT_FIELDS = (*_LABEL_FIELDS, "dependencies", "fixture")
_IDENTITY_FIELDS = (
    *_REPORT_FIELDS,
    "kind",
    "invocation_sha256",
    "report_identity_source",
    "verified_report_fields",
    "verified_dependency_files",
)
_CONFIG_FIELDS = {
    *_REPORT_FIELDS,
    "argv",
    "value_path",
    "timeout_s",
    "report_identity_paths",
    "dependency_files",
}
_SHA256 = re.compile(r"[a-f0-9]{64}")
_PLACEHOLDER = re.compile(r"\{(cmodel|report)\}")
_FIXTURE_MARKER = "_cmodel_opt_synthetic_area_fixture"


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise PredictorError("duplicate key in predictor JSON")
        result[key] = value
    return result


def _invalid_constant(_value):
    raise PredictorError("non-finite constant in predictor JSON")


def _parse(content):
    try:
        return json.loads(
            content,
            parse_float=Decimal,
            parse_constant=_invalid_constant,
            object_pairs_hook=_pairs,
        )
    except (ValueError, OverflowError, InvalidOperation, RecursionError):
        raise PredictorError("invalid predictor JSON") from None


def _label(value):
    return (
        isinstance(value, str)
        and bool(value.strip())
        and not any(c in value for c in "/\\")
        and all(c.isprintable() for c in value)
    )


def _digest(value):
    return isinstance(value, str) and _SHA256.fullmatch(value) is not None


def _hash_file(path):
    with path.open("rb") as stream:
        digest = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
        return digest.hexdigest()


def _read_report(path):
    if not path.exists() and not path.is_symlink():
        raise PredictorError("predictor did not create a JSON report")
    if not stat.S_ISREG(path.lstat().st_mode):
        raise PredictorError("predictor did not create a regular JSON report")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        metadata = os.fstat(stream.fileno())
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1:
            raise PredictorError("predictor did not create an independent JSON report")
        return stream.read()


def _json_path(path):
    return (
        isinstance(path, list)
        and bool(path)
        and all(isinstance(key, str) and bool(key) for key in path)
    )


def _lookup(data, path):
    for key in path:
        if not isinstance(data, dict) or key not in data:
            raise PredictorError("configured field missing from predictor report")
        data = data[key]
    return data


def _is_builtin_fixture(data):
    if not isinstance(data, dict):
        return False
    identity = data.get("identity")
    return _FIXTURE_MARKER in data or (
        isinstance(identity, dict)
        and identity.get("tool") == "synthetic-score-fixture"
        and identity.get("fixture") is True
    )


def _is_example_report(data):
    metadata = data.get("metadata") if isinstance(data, dict) else None
    return isinstance(metadata, dict) and metadata.get("example") is True


def _decimal(value, label, allow_zero=False):
    if type(value) not in (Decimal, float, int):
        raise PredictorError(f"{label} must be numeric")
    number = Decimal(str(value))
    if not number.is_finite() or number < 0 or (not allow_zero and number == 0):
        raise PredictorError(
            f"{label} must be finite and {'nonnegative' if allow_zero else 'positive'}"
        )
    return number


def _json_number(number):
    result = float(number)
    if result in (float("inf"), float("-inf")) or (result == 0 and number != 0):
        raise PredictorError("predictor value outside supported numeric range")
    return result


def _command_files(argv, cwd):
    executable = cwd / argv[0] if "/" in argv[0] else shutil.which(argv[0])
    if executable is None or not Path(executable).is_file():
        raise PredictorError("predictor executable not found")
    paths = [Path(executable).absolute()]
    for arg in argv[1:]:
        if not arg or arg.startswith("-") or _PLACEHOLDER.search(arg):
            continue
        path = cwd / arg
        try:
            if path.is_file():
                paths.append(path)
        except OSError as error:
            if error.errno != errno.ENAMETOOLONG:
                raise
    return paths


def _run_command(argv, cwd, timeout):
    separate_session = os.name == "posix"
    with subprocess.Popen(
        argv,
        cwd=cwd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=separate_session,
    ) as process:
        try:
            return process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            try:
                if separate_session:
                    os.killpg(process.pid, signal.SIGKILL)
                else:
                    process.kill()
            except ProcessLookupError:
                pass
            raise PredictorError("predictor command timed out") from None


class Predictor:
    """Adapt a trusted local argv command that writes a new JSON report."""

    def __init__(self, config_path: Path):
        try:
            path = config_path.resolve(strict=True)
            config = _parse(path.read_bytes())
        except OSError:
            raise PredictorError("cannot read predictor configuration") from None
        if not isinstance(config, dict):
            raise PredictorError("predictor configuration must be a JSON object")
        if config.keys() - _CONFIG_FIELDS:
            raise PredictorError("unknown predictor configuration field")
        argv = config.get("argv")
        if (
            not isinstance(argv, list)
            or not argv
            or not all(isinstance(arg, str) and "\x00" not in arg for arg in argv)
            or not argv[0]
        ):
            raise PredictorError("predictor argv must be an argument array")
        placeholders = {name for arg in argv for name in _PLACEHOLDER.findall(arg)}
        if placeholders != {"cmodel", "report"}:
            raise PredictorError("predictor argv requires {cmodel} and {report}")

        value_path = config.get("value_path")
        report_paths = config.get("report_identity_paths", {})
        if (
            not _json_path(value_path)
            or not isinstance(report_paths, dict)
            or any(
                key not in _REPORT_FIELDS or not _json_path(field_path)
                for key, field_path in report_paths.items()
            )
        ):
            raise PredictorError("invalid predictor JSON field mapping")
        labels = {key: config.get(key) for key in _LABEL_FIELDS}
        if not all(_label(value) for value in labels.values()):
            raise PredictorError("predictor identity requires non-path labels")
        fixture = config.get("fixture")
        dependencies = config.get("dependencies")
        if (
            type(fixture) is not bool
            or not isinstance(dependencies, dict)
            or any(
                not _label(name) or not _digest(digest)
                for name, digest in dependencies.items()
            )
        ):
            raise PredictorError(
                "predictor identity requires fixture and dependency digests"
            )
        dependency_files = config.get("dependency_files", {})
        if not isinstance(dependency_files, dict) or any(
            name not in dependencies or not isinstance(file, str) or not file
            for name, file in dependency_files.items()
        ):
            raise PredictorError("invalid predictor dependency file mapping")
        timeout = _json_number(_decimal(config.get("timeout_s"), "predictor timeout"))
        try:
            command_files = _command_files(argv, path.parent)
            command_digests = [_hash_file(file) for file in command_files]
        except OSError:
            raise PredictorError("cannot fingerprint predictor command") from None
        invocation = json.dumps(
            {
                "argv": argv,
                "command_digests": command_digests,
                "value_path": value_path,
                "report_identity_paths": report_paths,
                "dependency_files": dependency_files,
                "timeout_s": timeout,
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
        report_source = "configured"
        if report_paths:
            report_source = (
                "verified"
                if set(report_paths) == set(_REPORT_FIELDS)
                else "partially_verified"
            )
        self._identity = {
            **labels,
            "dependencies": dependencies,
            "fixture": fixture,
            "kind": "resource_proxy",
            "invocation_sha256": hashlib.sha256(invocation).hexdigest(),
            "report_identity_source": report_source,
            "verified_report_fields": sorted(report_paths),
            "verified_dependency_files": sorted(dependency_files),
        }
        self._cwd = path.parent
        self._argv = [str(command_files[0]), *argv[1:]]
        self._command_digests = dict(zip(command_files, command_digests, strict=True))
        self._value_path = value_path
        self._report_paths = report_paths
        self._dependency_files = dependency_files
        self._timeout = timeout

    def identity(self):
        """Return the non-sensitive expected measurement identity."""
        return copy.deepcopy(self._identity)

    def _verify_dependencies(self):
        for path, digest in self._command_digests.items():
            if not path.is_file() or _hash_file(path) != digest:
                raise PredictorError("predictor command file changed")
        for name, file in self._dependency_files.items():
            path = self._cwd / file
            if (
                not path.is_file()
                or _hash_file(path) != self._identity["dependencies"][name]
            ):
                raise PredictorError("predictor dependency digest mismatch")

    def measure(self, cmodel_path: Path):
        """Return the configured measurement and provenance from a fresh report."""
        try:
            cmodel = cmodel_path.resolve(strict=True)
            if not cmodel.is_file():
                raise PredictorError("predictor input must be a regular file")
            self._verify_dependencies()
            cmodel_hash = _hash_file(cmodel)
            with tempfile.TemporaryDirectory(prefix="cmodel-predictor-") as directory:
                report = Path(directory) / "report.json"
                values = {"cmodel": str(cmodel), "report": str(report)}
                argv = [
                    _PLACEHOLDER.sub(lambda match: values[match[1]], arg)
                    for arg in self._argv
                ]
                returncode = _run_command(argv, self._cwd, self._timeout)
                if returncode:
                    raise PredictorError(
                        f"predictor command exited with status {returncode}"
                    )
                report_content = _read_report(report)
            if _hash_file(cmodel) != cmodel_hash:
                raise PredictorError("predictor input changed during measurement")
            self._verify_dependencies()
        except PredictorError:
            raise
        except (OSError, ValueError, OverflowError):
            raise PredictorError(
                "cannot run predictor or read its input or report"
            ) from None
        data = _parse(report_content)
        if not self._identity["fixture"]:
            if _is_builtin_fixture(data):
                raise PredictorError(
                    "predictor report identity mismatch (built-in fixture)"
                )
            if _is_example_report(data):
                raise PredictorError(
                    "predictor report is explicitly marked as an example"
                )
        for field, path in self._report_paths.items():
            actual, expected = _lookup(data, path), self._identity[field]
            if type(actual) is not type(expected) or actual != expected:
                raise PredictorError(f"predictor report identity mismatch ({field})")
        number = _decimal(_lookup(data, self._value_path), "predictor value")
        return {
            **self.identity(),
            "value": _json_number(number),
            "value_decimal": str(number),
            "cmodel_sha256": cmodel_hash,
            "report_sha256": hashlib.sha256(report_content).hexdigest(),
        }


def _measurement_value(measurement):
    displayed = _decimal(measurement.get("value"), "predictor value")
    _json_number(displayed)
    exact = measurement.get("value_decimal")
    if exact is None:
        return displayed
    if not isinstance(exact, str):
        raise PredictorError("invalid exact predictor value")
    try:
        number = _decimal(Decimal(exact), "predictor value")
    except InvalidOperation:
        raise PredictorError("invalid exact predictor value") from None
    if displayed != Decimal(str(_json_number(number))):
        raise PredictorError("inconsistent exact predictor value")
    return number


def compare(baseline, candidate, target_pct=34):
    """Compare identically scoped measurements using the original report precision."""
    if (
        not isinstance(baseline, dict)
        or not isinstance(candidate, dict)
        or any(
            field not in baseline
            or field not in candidate
            or type(baseline[field]) is not type(candidate[field])
            or baseline[field] != candidate[field]
            for field in _IDENTITY_FIELDS
        )
    ):
        raise PredictorError("predictor measurement identities differ")
    if baseline["kind"] != "resource_proxy":
        raise PredictorError("predictor measurements must use the resource proxy kind")
    base = _measurement_value(baseline)
    new = _measurement_value(candidate)
    target = _decimal(target_pct, "saving target", allow_zero=True)
    if target > 100:
        raise PredictorError("saving target cannot exceed 100%")
    displayed_target = _json_number(target)
    # Compare the exact ratio by cross multiplication. Display rounding only
    # takes place after computing the gate, with no division in the gate itself.
    base_n, base_d = base.as_integer_ratio()
    new_n, new_d = new.as_integer_ratio()
    target_n, target_d = target.as_integer_ratio()
    numerator = (base_n * new_d - new_n * base_d) * 100
    denominator = base_n * new_d
    passed = numerator * target_d >= denominator * target_n
    with localcontext() as context:
        context.prec = 34
        saving_pct = _json_number(Decimal(numerator) / Decimal(denominator))
    return {
        "passed": passed,
        "saving_pct": saving_pct,
        "target_pct": displayed_target,
    }
