"""The sidecar's MCP endpoint logic, for a copy of this folder built without the shared model library.

It answers exactly as the shared library's dispatcher does (tests/test_public_release.py compares the two): the
tool inventory, the episode's end and its deadline applied to each MCP request.
"""

import json
import time
from dataclasses import dataclass


@dataclass
class ToolResult:
    value: dict
    is_error: bool = False
    terminal: bool = False
    counted: bool = True


class MCPDispatcher:
    """Apply the tool inventory, terminal state and deadline to MCP requests."""

    def __init__(self, tools, call, emit, deadline):
        self.tools = {tool["name"]: tool for tool in tools}
        if len(self.tools) != len(tools):
            raise ValueError("Duplicate native tool names")
        self.call, self.emit, self.deadline = call, emit, deadline
        self.status, self.calls, self.listed, self.failure = None, 0, False, None

    def handle_mcp(self, request):
        identifier = request.get("id")
        if identifier is None:
            return None
        method = request.get("method")
        if method == "initialize":
            result = {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "environment", "version": "1.0.0"},
            }
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            self.listed = True
            result = {
                "tools": [
                    {
                        "name": tool["name"],
                        "description": tool["description"],
                        "inputSchema": tool["parameters"],
                    }
                    for tool in self.tools.values()
                ]
            }
        elif method == "tools/call":
            params = request.get("params", {})
            name, args = params.get("name"), params.get("arguments", {})
            if self.status or self.failure or time.monotonic() >= self.deadline:
                if not self.status:
                    self.status = "timeout"
                return {
                    "jsonrpc": "2.0",
                    "id": identifier,
                    "result": {
                        "content": [{"type": "text", "text": "Episode ended"}],
                        "isError": True,
                    },
                }
            if name not in self.tools or not isinstance(args, dict):
                self.failure = "Native harness requested an undeclared or malformed tool"
                return {
                    "jsonrpc": "2.0",
                    "id": identifier,
                    "error": {"code": -32602, "message": self.failure},
                }
            self.emit({"kind": "tool_call", "name": name, "args": args})
            value = self.call({"id": str(identifier), "name": name, "args": args})
            self.calls += int(value.counted)
            self.emit({"kind": "tool_result", "name": name, "result": value.value})
            result = {
                "content": [{"type": "text", "text": json.dumps(value.value)}],
                "isError": value.is_error,
            }
            if value.terminal:
                self.status = "terminal"
        else:
            return {
                "jsonrpc": "2.0",
                "id": identifier,
                "error": {"code": -32601, "message": "Method not found"},
            }
        return {"jsonrpc": "2.0", "id": identifier, "result": result}
