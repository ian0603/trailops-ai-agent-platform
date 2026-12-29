from __future__ import annotations

import json
import sys
import urllib.request
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable

PROTOCOL_VERSION = "2025-03-26"


@dataclass
class Tool:
    name: str
    description: str
    input_schema: dict[str, Any]
    handler: Callable[..., Any]
    annotations: dict[str, Any]


class MCPServer:
    """A small self-built MCP server speaking JSON-RPC over HTTP or stdio.

    Supported MCP methods: initialize, ping, tools/list, tools/call,
    resources/list, resources/read, prompts/list and prompts/get.
    """

    def __init__(self, name: str, instructions: str):
        self.name = name
        self.instructions = instructions
        self.tools: dict[str, Tool] = {}
        self.resources: dict[str, dict[str, Any]] = {}
        self.prompts: dict[str, dict[str, Any]] = {}

    def tool(
        self,
        name: str,
        description: str,
        input_schema: dict[str, Any],
        *,
        read_only: bool = True,
        destructive: bool = False,
    ):
        def decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
            self.tools[name] = Tool(
                name=name,
                description=description,
                input_schema=input_schema,
                handler=fn,
                annotations={
                    "readOnlyHint": read_only,
                    "destructiveHint": destructive,
                    "openWorldHint": False,
                },
            )
            return fn

        return decorator

    def add_resource(self, uri: str, name: str, text: str, mime_type: str = "text/plain") -> None:
        self.resources[uri] = {"uri": uri, "name": name, "mimeType": mime_type, "text": text}

    def add_prompt(self, name: str, description: str, text: str) -> None:
        self.prompts[name] = {"name": name, "description": description, "text": text}

    @staticmethod
    def _result(request_id: Any, result: Any) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": request_id, "result": result}

    @staticmethod
    def _error(request_id: Any, code: int, message: str) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}

    def handle(self, request: dict[str, Any]) -> dict[str, Any] | None:
        request_id = request.get("id")
        method = request.get("method", "")
        params = request.get("params") or {}
        if method.startswith("notifications/"):
            return None
        try:
            if method == "initialize":
                return self._result(
                    request_id,
                    {
                        "protocolVersion": PROTOCOL_VERSION,
                        "capabilities": {"tools": {}, "resources": {}, "prompts": {}},
                        "serverInfo": {"name": self.name, "version": "1.0.0"},
                        "instructions": self.instructions,
                    },
                )
            if method == "ping":
                return self._result(request_id, {})
            if method == "tools/list":
                return self._result(
                    request_id,
                    {
                        "tools": [
                            {
                                "name": tool.name,
                                "description": tool.description,
                                "inputSchema": tool.input_schema,
                                "annotations": tool.annotations,
                            }
                            for tool in self.tools.values()
                        ]
                    },
                )
            if method == "tools/call":
                name = params.get("name")
                if name not in self.tools:
                    return self._error(request_id, -32602, f"Unknown tool: {name}")
                arguments = params.get("arguments") or {}
                if not isinstance(arguments, dict):
                    return self._error(request_id, -32602, "arguments must be an object")
                value = self.tools[name].handler(**arguments)
                text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
                return self._result(
                    request_id,
                    {
                        "content": [{"type": "text", "text": text}],
                        "structuredContent": value if isinstance(value, (dict, list)) else {"value": value},
                        "isError": False,
                    },
                )
            if method == "resources/list":
                return self._result(
                    request_id,
                    {
                        "resources": [
                            {k: v for k, v in resource.items() if k != "text"}
                            for resource in self.resources.values()
                        ]
                    },
                )
            if method == "resources/read":
                uri = params.get("uri")
                if uri not in self.resources:
                    return self._error(request_id, -32602, f"Unknown resource: {uri}")
                resource = self.resources[uri]
                return self._result(
                    request_id,
                    {
                        "contents": [
                            {"uri": uri, "mimeType": resource["mimeType"], "text": resource["text"]}
                        ]
                    },
                )
            if method == "prompts/list":
                return self._result(
                    request_id,
                    {
                        "prompts": [
                            {"name": p["name"], "description": p["description"], "arguments": []}
                            for p in self.prompts.values()
                        ]
                    },
                )
            if method == "prompts/get":
                name = params.get("name")
                if name not in self.prompts:
                    return self._error(request_id, -32602, f"Unknown prompt: {name}")
                return self._result(
                    request_id,
                    {
                        "description": self.prompts[name]["description"],
                        "messages": [
                            {
                                "role": "user",
                                "content": {"type": "text", "text": self.prompts[name]["text"]},
                            }
                        ],
                    },
                )
            return self._error(request_id, -32601, f"Method not found: {method}")
        except Exception as exc:  # Tool errors are returned to the agent for recovery.
            return self._result(
                request_id,
                {
                    "content": [{"type": "text", "text": f"{type(exc).__name__}: {exc}"}],
                    "structuredContent": {"error": str(exc), "type": type(exc).__name__},
                    "isError": True,
                },
            )

    def serve_stdio(self) -> None:
        for line in sys.stdin:
            if not line.strip():
                continue
            response = self.handle(json.loads(line))
            if response is not None:
                print(json.dumps(response, ensure_ascii=False), flush=True)

    def serve_http(self, host: str, port: int) -> None:
        server = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                print(json.dumps({"server": server.name, "message": format % args}), file=sys.stderr)

            def do_GET(self) -> None:
                if self.path == "/health":
                    body = json.dumps({"status": "ok", "server": server.name}).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    self.send_error(404)

            def do_POST(self) -> None:
                if self.path != "/mcp":
                    self.send_error(404)
                    return
                length = int(self.headers.get("Content-Length", "0"))
                try:
                    request = json.loads(self.rfile.read(length).decode("utf-8"))
                    response = server.handle(request)
                except Exception as exc:
                    response = server._error(None, -32700, f"Parse error: {exc}")
                if response is None:
                    self.send_response(202)
                    self.end_headers()
                    return
                body = json.dumps(response, ensure_ascii=False).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        ThreadingHTTPServer((host, port), Handler).serve_forever()


class MCPClient:
    """MCP client for HTTP servers or an in-process server used in tests/demo."""

    def __init__(self, name: str, url: str | None = None, server: MCPServer | None = None):
        self.name = name
        self.url = url.rstrip("/") if url else None
        self.server = server
        self._id = 0
        self.initialized = False

    def request(self, method: str, params: dict[str, Any] | None = None) -> Any:
        self._id += 1
        payload = {"jsonrpc": "2.0", "id": self._id, "method": method, "params": params or {}}
        if self.server is not None:
            response = self.server.handle(payload)
        elif self.url:
            endpoint = self.url if self.url.endswith("/mcp") else self.url + "/mcp"
            req = urllib.request.Request(
                endpoint,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json", "Accept": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                response = json.loads(resp.read().decode("utf-8"))
        else:
            raise RuntimeError(f"MCP client {self.name} has neither URL nor server")
        if response is None:
            return None
        if "error" in response:
            raise RuntimeError(response["error"]["message"])
        return response["result"]

    def initialize(self) -> dict[str, Any]:
        result = self.request(
            "initialize",
            {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "trailops-orchestrator", "version": "1.0.0"},
            },
        )
        self.initialized = True
        return result

    def list_tools(self) -> list[dict[str, Any]]:
        if not self.initialized:
            self.initialize()
        return self.request("tools/list")["tools"]

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> Any:
        if not self.initialized:
            self.initialize()
        result = self.request("tools/call", {"name": name, "arguments": arguments or {}})
        if result.get("isError"):
            message = result["content"][0]["text"] if result.get("content") else "MCP tool error"
            raise RuntimeError(message)
        return result.get("structuredContent")
