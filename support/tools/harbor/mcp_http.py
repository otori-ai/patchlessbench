"""Serve one stdio MCP server over streamable HTTP (plain JSON responses). Standard library only.

Environment-agnostic: POST /mcp carries one JSON-RPC message (or a batch); each message is written
to the child's stdin and, when it has a non-null id, answered with the child's stdout line that
carries that id.
"""

import json
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def serve(command, port=8000, path="/mcp"):
    child = subprocess.Popen(
        command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1
    )
    serve_process(child, port=port, path=path)


def serve_process(child, port=8000, path="/mcp"):
    """Serve an already-started stdio server after its environment is ready."""
    lock = threading.Lock()  # One message at a time.
    arrived = threading.Condition()
    state = {"awaited": None, "answer": None, "exited": False}

    def read():
        # Read every line the server writes, so an answer nobody waits for (some servers answer a
        # null id or a non-object message) is dropped here rather than left to fill the pipe.
        try:
            for line in child.stdout:
                try:
                    answer = json.loads(line)
                except (ValueError, RecursionError):
                    answer = RuntimeError("MCP server wrote an invalid answer")
                with arrived:
                    awaited = state["awaited"]
                    if awaited is None:
                        continue
                    if isinstance(answer, RuntimeError) or (
                        isinstance(answer, dict) and answer.get("id") == awaited
                    ):
                        state["answer"] = answer
                        arrived.notify_all()
        finally:
            # Output that cannot be decoded ends the stream too; a waiting message must not wait on.
            with arrived:
                state["exited"] = True
                arrived.notify_all()

    threading.Thread(target=read, daemon=True).start()

    def relay(message):
        awaited = message.get("id") if isinstance(message, dict) else None
        with lock:
            with arrived:
                # Once the output has ended nothing drains it, so a message sent now could fill the
                # pipe and block this write with the lock held.
                if state["exited"]:
                    raise RuntimeError("MCP server output ended")
                state["awaited"], state["answer"] = awaited, None
            child.stdin.write(json.dumps(message) + "\n")
            child.stdin.flush()
            # Only a message with a non-null id is waited on. Some servers never answer a null id,
            # and waiting for that answer would hold the lock, and every later message, forever.
            if awaited is None:
                return None
            with arrived:
                arrived.wait_for(lambda: state["answer"] is not None or state["exited"])
                answer, state["awaited"] = state["answer"], None
        if answer is None:
            raise RuntimeError("MCP server output ended")
        if isinstance(answer, RuntimeError):
            raise answer
        return answer

    def reject_constant(name):
        # NaN is not JSON, and as an id it never equals itself: its answer would never be matched.
        raise ValueError("invalid JSON constant " + name)

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def reply(self, status, body=None):
            data = b"" if body is None else json.dumps(body).encode()
            self.send_response(status)
            if body is not None:
                self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path == "/healthz":
                return self.reply(
                    200 if child.poll() is None else 503, {"ok": child.poll() is None}
                )
            # No server-initiated stream: the spec allows 405 here.
            self.reply(405 if self.path == path else 404)

        def do_DELETE(self):
            self.reply(200 if self.path == path else 404)

        def do_POST(self):
            if self.path != path:
                return self.reply(404)
            try:
                length = int(self.headers.get("Content-Length", 0))
                if not 0 < length <= 2_000_000:
                    return self.reply(413)
                message = json.loads(self.rfile.read(length), parse_constant=reject_constant)
                if isinstance(message, list):
                    answers = [a for a in map(relay, message) if a is not None]
                    return self.reply(200, answers) if answers else self.reply(202)
                answer = relay(message)
                return self.reply(202) if answer is None else self.reply(200, answer)
            except ValueError:
                self.reply(
                    400,
                    {
                        "jsonrpc": "2.0",
                        "id": None,
                        "error": {"code": -32700, "message": "invalid JSON"},
                    },
                )
            except Exception as error:
                self.reply(
                    500,
                    {
                        "jsonrpc": "2.0",
                        "id": None,
                        "error": {"code": -32603, "message": str(error)},
                    },
                )

    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()
