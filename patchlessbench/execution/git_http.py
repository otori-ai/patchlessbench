"""Serve repositories read-only over Git's smart HTTP protocol.

Only the two upload-pack endpoints are routed, so clients can clone and fetch but cannot push or
read repository files directly. The first request starts the episode clock, as an MCP initialize does.

The server shares the sidecar with the MCP endpoint, so it bounds what a client can take: request
bodies, requests served at once, idle connections and the time one request may run.
"""

import os
import re
import signal
import subprocess
import threading
from collections.abc import Callable, Mapping
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from .served import GIT_ENV

_ROUTE = re.compile(r"^/(?P<repo>[A-Za-z0-9._-]+/[A-Za-z0-9._-]+?)(?:\.git)?/(?P<endpoint>info/refs|git-upload-pack)$")
_CHUNK = 1 << 16
MAX_BODY = 16 * 1024 * 1024  # a fetch's negotiation; thousands of "have" lines fit easily
MAX_ACTIVE = 16  # requests served at once; more wait up to QUEUE_SECONDS
QUEUE_SECONDS = 60
IDLE_SECONDS = 60  # a connection that sends nothing for this long is closed
REQUEST_SECONDS = 900  # longest a single upload-pack may run


class _TooLarge(Exception):
    pass


def _route(path: str):
    match = _ROUTE.match(path)
    if not match or ".." in match["repo"]:
        return None
    return match["repo"], match["endpoint"]


def make_handler(repositories: Mapping[str, Path], on_request: Callable[[], object]):
    active = threading.BoundedSemaphore(MAX_ACTIVE)

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        timeout = IDLE_SECONDS
        error_message_format = "%(code)d %(message)s\n"
        error_content_type = "text/plain; charset=utf-8"

        def version_string(self):
            return "git-http-backend"

        def log_message(self, *args):
            pass

        def _status(self, code):
            self.send_response(code)
            self.send_header("Content-Length", "0")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True

        def _not_found(self):
            self._status(404)

        def _target(self, method):
            url = urlsplit(self.path)
            route = _route(url.path)
            if route is None or route[0] not in repositories:
                return None
            repo, endpoint = route
            if (method, endpoint) == ("GET", "info/refs") and url.query == "service=git-upload-pack":
                return repositories[repo], endpoint, url.query
            if (method, endpoint) == ("POST", "git-upload-pack"):
                return repositories[repo], endpoint, ""
            return None

        def _body(self) -> bytes:
            if self.headers.get("Transfer-Encoding", "").lower() == "chunked":
                parts, total = [], 0
                while True:
                    size = int(self.rfile.readline(64).split(b";")[0].strip(), 16)
                    total += size
                    if size < 0 or total > MAX_BODY:
                        raise _TooLarge
                    if size == 0:
                        while self.rfile.readline(1024) not in (b"\r\n", b"\n", b""):
                            pass
                        return b"".join(parts)
                    parts.append(self.rfile.read(size))
                    self.rfile.readline(64)
            length = int(self.headers.get("Content-Length") or 0)
            if not 0 <= length <= MAX_BODY:
                raise _TooLarge
            return self.rfile.read(length)

        def _serve(self, method):
            target = self._target(method)
            if target is None:
                return self._not_found()
            repository, endpoint, query = target
            try:
                body = self._body() if method == "POST" else b""
            except (_TooLarge, ValueError):
                return self._status(413)
            if not active.acquire(timeout=QUEUE_SECONDS):
                return self._status(503)
            try:
                self._run(repository, method, endpoint, query, body)
            finally:
                active.release()

        def _run(self, repository, method, endpoint, query, body):
            on_request()
            env = {
                **GIT_ENV,
                "GIT_PROJECT_ROOT": str(repository),
                "GIT_HTTP_EXPORT_ALL": "1",
                "PATH_INFO": "/" + endpoint,
                "QUERY_STRING": query,
                "REQUEST_METHOD": method,
                "CONTENT_TYPE": self.headers.get("Content-Type", ""),
                "CONTENT_LENGTH": str(len(body)),
                "REMOTE_ADDR": self.client_address[0],
            }
            if self.headers.get("Content-Encoding"):
                env["HTTP_CONTENT_ENCODING"] = self.headers["Content-Encoding"]
            if self.headers.get("Git-Protocol"):
                env["GIT_PROTOCOL"] = self.headers["Git-Protocol"]
            process = subprocess.Popen(
                ["git", "http-backend"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                env=env,
                start_new_session=True,  # its own process group, so a stop reaches upload-pack too
            )

            def stop():
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass

            deadline = threading.Timer(REQUEST_SECONDS, stop)
            deadline.daemon = True
            deadline.start()
            try:
                process.stdin.write(body)
                process.stdin.close()
                status, headers = 200, []
                for line in iter(process.stdout.readline, b""):
                    line = line.rstrip(b"\r\n")
                    if not line:
                        break
                    name, _, value = line.decode("latin-1").partition(":")
                    if name.lower() == "status":
                        status = int(value.split()[0])
                    else:
                        headers.append((name, value.strip()))
                if not headers and process.wait() != 0:  # stopped, or failed before answering
                    return self._status(504 if process.returncode < 0 else 500)
                self.send_response(status)
                for name, value in headers:
                    self.send_header(name, value)
                self.send_header("Connection", "close")
                self.end_headers()
                while chunk := process.stdout.read(_CHUNK):
                    self.wfile.write(chunk)
            finally:
                deadline.cancel()
                process.stdout.close()
                process.wait()

        def do_GET(self):
            self._serve("GET")

        def do_POST(self):
            self._serve("POST")

        def do_HEAD(self):
            self._not_found()

        def do_PUT(self):
            self._not_found()

        def do_DELETE(self):
            self._not_found()

    return Handler


def serve(repositories: Mapping[str, Path], on_request: Callable[[], object], port: int = 80) -> ThreadingHTTPServer:
    """Create the server; the caller runs `serve_forever` (usually on a daemon thread)."""
    server = ThreadingHTTPServer(("0.0.0.0", port), make_handler(repositories, on_request))
    server.daemon_threads = True
    return server
