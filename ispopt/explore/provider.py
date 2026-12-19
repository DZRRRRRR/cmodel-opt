"""Explicit transports for JSON exploration proposals."""

import http.client
import json
import math
import os
import selectors
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping

MAX_JSON_BYTES = 2 * 1024 * 1024
DEFAULT_TIMEOUT = 180.0


class ProviderError(ValueError):
    """Provider configuration, transport or response error."""


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _json_float(value):
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("non-finite JSON number")
    return result


def _parse_json(raw):
    if isinstance(raw, str):
        try:
            raw = raw.encode("utf-8")
        except UnicodeError as exc:
            raise ProviderError("provider returned invalid Unicode") from exc
    if len(raw) > MAX_JSON_BYTES:
        raise ProviderError("provider JSON exceeds the size limit")
    try:
        return json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_unique_object,
            parse_float=_json_float,
            parse_constant=_json_float,
        )
    except (ValueError, RecursionError) as exc:
        raise ProviderError("provider returned invalid JSON") from exc


def _encode_json(value):
    try:
        raw = json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (TypeError, ValueError, RecursionError) as exc:
        raise ProviderError("request cannot be encoded as JSON") from exc
    if len(raw) > MAX_JSON_BYTES:
        raise ProviderError("provider request exceeds the size limit")
    return raw


def _proposal(raw):
    # A received proposal spends its slots even when its JSON or schema is invalid.
    # Keep malformed text intact so the experiment handles it like a manual tell.
    try:
        result = _parse_json(raw)
    except ProviderError:
        return raw
    return result if isinstance(result, dict) else raw


def _local_stdout(child, timeout):
    deadline = time.monotonic() + timeout
    raw = bytearray()
    with selectors.DefaultSelector() as selector:
        selector.register(child.stdout, selectors.EVENT_READ)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not selector.select(remaining):
                raise ProviderError("local provider timed out")
            chunk = os.read(
                child.stdout.fileno(), min(65536, MAX_JSON_BYTES + 1 - len(raw))
            )
            if not chunk:
                break
            raw.extend(chunk)
            if len(raw) > MAX_JSON_BYTES:
                raise ProviderError("provider JSON exceeds the size limit")
    try:
        status = child.wait(timeout=max(0, deadline - time.monotonic()))
    except subprocess.TimeoutExpired as exc:
        raise ProviderError("local provider timed out") from exc
    if status:
        raise ProviderError(f"local provider exited with status {status}")
    return bytes(raw)


class LocalProvider:
    def __init__(self, argv, timeout):
        self.argv = tuple(argv)
        self.process_env = None
        self.timeout = timeout

    def propose(self, request):
        raw = _encode_json(request)
        self.usage = {"requestBytes": len(raw)}
        with tempfile.TemporaryFile() as stdin:
            stdin.write(raw)
            stdin.seek(0)
            try:
                child = subprocess.Popen(
                    self.argv,
                    stdin=stdin,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    shell=False,
                    env=self.process_env,
                )
            except (OSError, ValueError) as exc:
                raise ProviderError("could not start local provider command") from exc
            try:
                response = _local_stdout(child, self.timeout)
                self.usage["responseBytes"] = len(response)
                return _proposal(response)
            except OSError as exc:
                raise ProviderError("could not read local provider response") from exc
            finally:
                if child.poll() is None:
                    child.kill()
                child.wait()
                child.stdout.close()


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class OpenAICompatibleProvider:
    def __init__(self, url, model, api_key, timeout):
        self.url = url
        self.model = model
        self.api_key = api_key
        self.timeout = timeout
        self.opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}), _NoRedirect()
        )

    def propose(self, request):
        instructions = (
            "Return one JSON object conforming to the supplied response schema."
        )
        if isinstance(request.get("plan"), dict):
            model_instructions = request["plan"].get("model_instructions")
            if isinstance(model_instructions, str):
                instructions += "\n\n" + model_instructions
        data = _encode_json(
            {
                "model": self.model,
                "messages": [
                    {"role": "system", "content": instructions},
                    {"role": "user", "content": _encode_json(request).decode("utf-8")},
                ],
                "response_format": {"type": "json_object"},
            }
        )
        self.usage = {"requestBytes": len(data)}
        req = urllib.request.Request(
            self.url,
            data=data,
            headers={
                "Content-Type": "application/json",
                "Authorization": "Bearer " + self.api_key,
            },
            method="POST",
        )
        try:
            with self.opener.open(req, timeout=self.timeout) as response:
                response_bytes = response.read(MAX_JSON_BYTES + 1)
                self.usage["responseBytes"] = len(response_bytes)
                result = _parse_json(response_bytes)
        except urllib.error.HTTPError as exc:
            with exc:
                raise ProviderError(
                    f"model endpoint returned HTTP {exc.code}"
                ) from None
        except (OSError, http.client.HTTPException):
            raise ProviderError("model endpoint request failed or timed out") from None
        try:
            content = result["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderError("model response contains no message content") from exc
        if not isinstance(content, str):
            raise ProviderError("model message content must be a JSON string")
        usage = result.get("usage")
        if isinstance(usage, dict):
            for name, field in (
                ("inputTokens", "prompt_tokens"),
                ("outputTokens", "completion_tokens"),
            ):
                value = usage.get(field)
                if type(value) is int and 0 <= value <= 2**53 - 1:
                    self.usage[name] = value
        return _proposal(content)


def _timeout(env):
    try:
        timeout = float(env.get("ISPOPT_PROVIDER_TIMEOUT", str(DEFAULT_TIMEOUT)))
    except ValueError as exc:
        raise ProviderError(
            "ISPOPT_PROVIDER_TIMEOUT must be a positive finite number"
        ) from exc
    if not math.isfinite(timeout) or not 0 < timeout <= 3600:
        raise ProviderError(
            "ISPOPT_PROVIDER_TIMEOUT must be between 0 and 3600 seconds"
        )
    return timeout


def _endpoint(url):
    try:
        parsed = urllib.parse.urlsplit(url)
        hostname = parsed.hostname
        parsed.port
    except ValueError as exc:
        raise ProviderError("invalid ISPOPT_OPENAI_URL") from exc
    local = hostname in {"127.0.0.1", "::1", "localhost"}
    if (
        not hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or any(not 33 <= ord(c) <= 126 for c in url)
        or not (parsed.scheme == "https" or local and parsed.scheme == "http")
    ):
        raise ProviderError(
            "ISPOPT_OPENAI_URL must use HTTPS or loopback HTTP without credentials"
        )


def get_provider(spec: str, *, env: Mapping[str, str] | None = None):
    """Construct an explicitly selected provider. Construction does not send data."""
    env = os.environ if env is None else env
    if spec == "local":
        argv = _parse_json(env.get("ISPOPT_PROVIDER_COMMAND", "null"))
        if (
            not isinstance(argv, list)
            or not argv
            or any(not isinstance(arg, str) or "\0" in arg for arg in argv)
            or not argv[0]
        ):
            raise ProviderError(
                "ISPOPT_PROVIDER_COMMAND must be a JSON array of command arguments"
            )
        return LocalProvider(argv, _timeout(env))
    if spec == "openai-compatible":
        url = env.get("ISPOPT_OPENAI_URL", "").strip()
        model = env.get("ISPOPT_OPENAI_MODEL", "").strip()
        api_key = env.get("ISPOPT_OPENAI_API_KEY", "").strip()
        if (
            not url
            or not model
            or not api_key
            or any(ord(c) < 33 or ord(c) > 126 for c in api_key)
        ):
            raise ProviderError(
                "set ISPOPT_OPENAI_URL, ISPOPT_OPENAI_MODEL and ISPOPT_OPENAI_API_KEY"
            )
        _endpoint(url)
        return OpenAICompatibleProvider(url, model, api_key, _timeout(env))
    raise ProviderError("unknown provider; use local or openai-compatible")
