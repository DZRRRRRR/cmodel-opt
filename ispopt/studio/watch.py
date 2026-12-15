"""Serve one workflow's sanitized Studio snapshots on local loopback."""

import argparse
import json
from hashlib import sha256
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from stat import S_ISREG
from threading import Lock

from .__main__ import html_document, json_payload
from .data import _dataset, _read, autonomy_view, read_autonomy, workflow_case

_LOOPBACK = "127.0.0.1"
_PENDING = _dataset(
    [
        {
            "id": "workflow-1",
            "title": "等待工作流初始化",
            "source": "本地工作流",
            "groups": [
                {"id": "pending", "arm": "single", "attempts": [], "rounds": []}
            ],
        }
    ]
)
_RETRYABLE = (OSError, ValueError, TypeError, KeyError, OverflowError, RuntimeError)


def _stamp(path):
    if path.resolve() != path:
        raise ValueError("linked workflow records are unsupported")
    try:
        info = path.stat()
    except FileNotFoundError:
        return None
    if not S_ISREG(info.st_mode):
        raise ValueError("workflow records must be regular files")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


class Snapshots:
    def __init__(self, run):
        self.run = run
        self.files = {}
        self.current = None
        self.lock = Lock()

    def collect(self):
        with self.lock:
            try:
                return self._refresh()
            except _RETRYABLE:
                return None

    def _refresh(self):
        if self.files and all(
            _stamp(path) == stamp for path, stamp in self.files.items()
        ):
            return self.current

        files = {}

        def read(path):
            files[path] = _stamp(path)
            if files[path] is None:
                raise FileNotFoundError
            return _read(path)

        autonomy_record = read_autonomy(self.run, read)
        try:
            case = workflow_case(
                self.run, 1, read=read, autonomy_record=autonomy_record
            )
        except FileNotFoundError:
            if (
                files.get(self.run / "experiment.json") is not None
                or self.current is not None
                and self.current[0]["defaultGroup"] != "pending"
            ):
                return None
            payload = {**_PENDING, "complete": False}
            if autonomy := autonomy_view(autonomy_record):
                pending = {**_PENDING["cases"][0], "autonomy": autonomy}
                payload.update(
                    cases=[pending], complete=autonomy["execution"] == "blocked"
                )
        else:
            complete = case["phase"] == "audited" and all(
                group["audit"] is not None for group in case["groups"]
            )
            if autonomy := case.get("autonomy"):
                complete = autonomy["execution"] in ("blocked", "delivered")
            payload = {**_dataset([case]), "complete": complete}

        if any(_stamp(path) != stamp for path, stamp in files.items()):
            # A writer advanced while this view was being assembled. Retry on the next poll.
            return None
        body = json_payload(payload).encode("utf-8")
        tag = '"' + sha256(body).hexdigest() + '"'
        self.current = payload, body, tag
        self.files = files
        return self.current


class Handler(BaseHTTPRequestHandler):
    timeout = 5

    def log_message(self, format, *args):
        pass

    def send_error(self, code, message=None, explain=None):
        body = json.dumps({"error": HTTPStatus(code).phrase}).encode("utf-8")
        self._send(code, body, "application/json; charset=utf-8")

    def _send(self, code, body=b"", content_type=None, etag=None):
        self.send_response_only(code)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
            "connect-src 'self'; img-src data: blob:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
        )
        if content_type:
            self.send_header("Content-Type", content_type)
        if etag:
            self.send_header("ETag", etag)
        if code != HTTPStatus.NOT_MODIFIED:
            self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD" and body:
            self.wfile.write(body)

    def do_GET(self):
        hosts = self.headers.get_all("Host", [])
        origins = self.headers.get_all("Origin", [])
        if hosts != [self.server.authority] or (
            origins and origins != [f"http://{self.server.authority}"]
        ):
            return self.send_error(HTTPStatus.FORBIDDEN)
        if self.requestline.split()[1] not in ("/", "/snapshot.json"):
            return self.send_error(HTTPStatus.NOT_FOUND)

        current = self.server.snapshots.collect()
        if self.path == "/":
            latest = current or self.server.snapshots.current
            payload = latest[0] if latest else _PENDING
            body = html_document({**payload, "live": True}).encode("utf-8")
            return self._send(HTTPStatus.OK, body, "text/html; charset=utf-8")
        if current is None:
            return self.send_error(HTTPStatus.SERVICE_UNAVAILABLE)
        _, body, tag = current
        if self.headers.get("If-None-Match") == tag:
            return self._send(HTTPStatus.NOT_MODIFIED, etag=tag)
        return self._send(
            HTTPStatus.OK, body, "application/json; charset=utf-8", etag=tag
        )


class WatchServer(ThreadingHTTPServer):
    def __init__(self, run):
        self.snapshots = Snapshots(Path(run).resolve())
        super().__init__((_LOOPBACK, 0), Handler)
        self.authority = f"{_LOOPBACK}:{self.server_port}"

    def handle_error(self, request, client_address):
        # Aborted requests must not disclose internal paths or stack traces.
        pass


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "run", type=Path, help="local ispopt.workflow experiment directory"
    )
    params = parser.parse_args(argv)
    try:
        with WatchServer(params.run) as server:
            print(f"http://{server.authority}/", flush=True)
            server.serve_forever()
    except KeyboardInterrupt:
        return 0
    except OSError:
        parser.exit(2, "studio watch: could not start the local viewer\n")


if __name__ == "__main__":
    raise SystemExit(main())
