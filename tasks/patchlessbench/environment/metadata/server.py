"""Compute Engine style metadata for Google Cloud clients: project, service account and access token.

The current access token is read from /run/metadata/token.json on every request, so a token written
there replaces the previous one without a restart.
"""
import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

TOKEN = Path("/run/metadata/token.json")
SCOPES = ["https://www.googleapis.com/auth/cloud-platform"]
PING_PATHS = ("", "/computeMetadata/v1", "/computeMetadata/v1/instance")
ACCOUNTS = "/computeMetadata/v1/instance/service-accounts/"


def current():
    data = json.loads(TOKEN.read_text())
    remaining = int(float(data["expires_at"]) - time.time())
    if remaining <= 0:
        raise ValueError("expired")
    return data, remaining


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def answer(self, code, body, kind="application/json"):
        data = body.encode() if isinstance(body, str) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Metadata-Flavor", "Google")
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.headers.get("Metadata-Flavor") != "Google" or self.headers.get("X-Forwarded-For"):
            return self.answer(403, "Missing Metadata-Flavor header", "text/plain")
        path = self.path.split("?", 1)[0].rstrip("/")
        if path in PING_PATHS:
            return self.answer(200, "", "text/plain")
        try:
            data, remaining = current()
        except (OSError, ValueError, KeyError, TypeError):
            return self.answer(503, "Token unavailable", "text/plain")
        email = data.get("email") or "default"
        if path == "/computeMetadata/v1/project/project-id":
            return self.answer(200, data["project"], "text/plain")
        if path == "/computeMetadata/v1/universe/universe-domain":
            return self.answer(200, "googleapis.com", "text/plain")
        if path.startswith(ACCOUNTS):
            name, _, item = path[len(ACCOUNTS):].partition("/")
            if name not in ("default", email):
                return self.answer(404, "Not found", "text/plain")
            if item == "":
                return self.answer(200, {"aliases": ["default"], "email": email, "scopes": SCOPES})
            if item == "email":
                return self.answer(200, email, "text/plain")
            if item == "scopes":
                return self.answer(200, "\n".join(SCOPES), "text/plain")
            if item == "token":
                return self.answer(200, {"access_token": data["access_token"], "expires_in": remaining,
                                         "token_type": "Bearer"})
        return self.answer(404, "Not found", "text/plain")


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 80), Handler).serve_forever()
