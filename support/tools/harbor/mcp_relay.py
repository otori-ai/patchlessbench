import http.client
import os
import sys


def relay(messages, replies):
    timeout = int(os.environ.get("MCP_CALL_TIMEOUT_S", "30"))
    for message in messages:
        connection = http.client.HTTPConnection("env", 8000, timeout=timeout)
        try:
            connection.request("POST", "/mcp", body=message, headers={
                "Content-Type": "application/json", "Accept": "application/json, text/event-stream",
            })
            response = connection.getresponse()
            if response.status not in (200, 202):
                raise RuntimeError(f"MCP endpoint returned HTTP {response.status}")
            body = response.read()
            if body:
                replies.write(body.rstrip(b"\n") + b"\n")
                replies.flush()
        finally:
            connection.close()


if __name__ == "__main__":
    relay(sys.stdin.buffer, sys.stdout.buffer)
