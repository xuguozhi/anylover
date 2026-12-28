"""Minimal MCP stdio server exposing the companion memory runtime."""

from __future__ import annotations

import json
import sys
from typing import Any

from anylover import __version__
from anylover.config import Settings
from anylover.models import MemoryKind
from anylover.service import AnyLoverService


SERVER_INSTRUCTIONS = (
    "AnyLover is user-owned companion memory. Read context near the start of a "
    "companion interaction. Store only durable, useful information with an honest "
    "consent_basis. Never store passwords, API keys, private keys, or authentication tokens. "
    "Do not claim memory is infallible; the user's current correction wins."
)


TOOLS: list[dict[str, Any]] = [
    {
        "name": "anylover_get_context",
        "description": "Read prompt-ready companion identity and relevant user-owned memories.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Current topic or user message."},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 12},
                "max_chars": {"type": "integer", "minimum": 500, "maximum": 20000, "default": 6000},
                "scope": {"type": "string", "description": "Optional scope filter (includes global memories)."},
                "user_id": {"type": "string"},
                "companion_id": {"type": "string"},
            },
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "idempotentHint": True},
    },
    {
        "name": "anylover_remember",
        "description": "Persist one durable fact, preference, boundary, event, or tentative reflection.",
        "inputSchema": {
            "type": "object",
            "required": ["content", "kind", "consent_basis", "source_surface"],
            "properties": {
                "content": {"type": "string", "minLength": 2, "maxLength": 4000},
                "kind": {"enum": ["fact", "preference", "boundary", "event", "reflection"]},
                "importance": {"type": "number", "minimum": 0, "maximum": 1, "default": 0.5},
                "sensitivity": {"enum": ["normal", "sensitive", "secret"], "default": "normal"},
                "consent_basis": {"enum": ["explicit", "routine", "inferred"]},
                "source_surface": {"type": "string", "description": "codex, chatgpt, claude-code, workbuddy, mobile, etc."},
                "source_session_id": {"type": "string"},
                "supersedes_id": {"type": "string"},
                "scope": {"type": "string", "default": "personal", "description": "Memory scope (e.g., personal, work, coding, group, global)."},
                "user_id": {"type": "string"},
                "companion_id": {"type": "string"},
            },
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": False, "idempotentHint": True},
    },
    {
        "name": "anylover_propose_memory",
        "description": "Stage a candidate memory for explicit user confirmation instead of activating it immediately.",
        "inputSchema": {
            "type": "object",
            "required": ["content", "kind", "source_surface"],
            "properties": {
                "content": {"type": "string", "minLength": 2, "maxLength": 4000},
                "kind": {"enum": ["fact", "preference", "boundary", "event", "reflection"]},
                "importance": {"type": "number", "minimum": 0, "maximum": 1, "default": 0.5},
                "sensitivity": {"enum": ["normal", "sensitive", "secret"], "default": "normal"},
                "consent_basis": {"enum": ["explicit", "routine", "inferred"], "default": "inferred"},
                "source_surface": {"type": "string", "description": "codex, chatgpt, claude-code, workbuddy, mobile, etc."},
                "source_session_id": {"type": "string"},
                "supersedes_id": {"type": "string"},
                "scope": {"type": "string", "default": "personal", "description": "Memory scope (e.g., personal, work, coding, group, global)."},
                "user_id": {"type": "string"},
                "companion_id": {"type": "string"},
            },
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": False, "idempotentHint": True},
    },
    {
        "name": "anylover_list_pending",
        "description": "List staged candidate memories awaiting user confirmation.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "minimum": 1, "maximum": 500, "default": 100},
                "user_id": {"type": "string"},
                "companion_id": {"type": "string"},
            },
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "idempotentHint": True},
    },
    {
        "name": "anylover_list_memories",
        "description": "List stored memory records so the user can inspect or correct them.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "minimum": 1, "maximum": 500, "default": 100},
                "scope": {"type": "string", "description": "Optional scope filter (includes global memories)."},
                "user_id": {"type": "string"},
                "companion_id": {"type": "string"},
            },
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "idempotentHint": True},
    },
    {
        "name": "anylover_forget",
        "description": "Delete the content of one memory and retain only a tombstone for sync/audit.",
        "inputSchema": {
            "type": "object",
            "required": ["memory_id", "confirmation", "actor"],
            "properties": {
                "memory_id": {"type": "string"},
                "confirmation": {"type": "string", "const": "DELETE"},
                "actor": {"type": "string"},
                "user_id": {"type": "string"},
                "companion_id": {"type": "string"},
            },
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True},
    },
    {
        "name": "anylover_start_session",
        "description": "Create a cross-surface session provenance record without storing chat text.",
        "inputSchema": {
            "type": "object",
            "required": ["surface"],
            "properties": {
                "surface": {"type": "string"},
                "external_session_id": {"type": "string"},
                "user_id": {"type": "string"},
                "companion_id": {"type": "string"},
            },
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": False, "idempotentHint": False},
    },
]

RESOURCES: list[dict[str, Any]] = [
    {
        "uri": "anylover://companion",
        "name": "Companion profile",
        "description": "Active companion identity, persona, communication style, and safety contract.",
        "mimeType": "application/json",
    },
    {
        "uri": "anylover://boundaries",
        "name": "Active boundaries",
        "description": "Active user-defined relationship boundaries.",
        "mimeType": "text/markdown",
    },
    {
        "uri": "anylover://pending",
        "name": "Pending memory proposals",
        "description": "Staged candidate memories awaiting user confirmation.",
        "mimeType": "application/json",
    },
]


SUPPORTED_PROTOCOL_VERSIONS: tuple[str, ...] = ("2025-06-18", "2025-03-26", "2024-11-05")
LATEST_PROTOCOL_VERSION = SUPPORTED_PROTOCOL_VERSIONS[0]
_TOOL_NAMES = frozenset(tool["name"] for tool in TOOLS)


def negotiate_protocol_version(requested: Any) -> str:
    """Echo a supported client version, otherwise offer our latest one."""
    if isinstance(requested, str) and requested in SUPPORTED_PROTOCOL_VERSIONS:
        return requested
    return LATEST_PROTOCOL_VERSION


def dispatch(message: Any, service: AnyLoverService) -> dict[str, Any] | None:
    if not isinstance(message, dict):
        return _error(None, -32600, "Invalid Request")
    method = message.get("method")
    request_id = message.get("id")
    if method is None and ("result" in message or "error" in message):
        # A JSON-RPC response from the client (e.g. to a server request);
        # nothing to answer. Streamable HTTP maps this to 202 Accepted.
        return None
    if request_id is None:
        return None
    if not isinstance(method, str):
        return _error(request_id, -32600, "Invalid Request")
    raw_params = message.get("params")
    params: dict[str, Any] = raw_params if isinstance(raw_params, dict) else {}
    try:
        if method == "initialize":
            return _result(
                request_id,
                {
                    "protocolVersion": negotiate_protocol_version(
                        params.get("protocolVersion")
                    ),
                    "capabilities": {
                        "tools": {"listChanged": False},
                        "resources": {"listChanged": False},
                    },
                    "serverInfo": {"name": "anylover", "version": __version__},
                    "instructions": SERVER_INSTRUCTIONS,
                },
            )
        if method == "ping":
            return _result(request_id, {})
        if method == "tools/list":
            return _result(request_id, {"tools": TOOLS})
        if method == "tools/call":
            tool_name = params.get("name")
            if not isinstance(tool_name, str) or tool_name not in _TOOL_NAMES:
                return _error(request_id, -32602, f"Unknown tool: {tool_name}")
            arguments = params.get("arguments") or {}
            if not isinstance(arguments, dict):
                return _error(request_id, -32602, "Tool arguments must be an object")
            payload = _call_tool(tool_name, arguments, service)
            return _result(
                request_id,
                {
                    "content": [
                        {"type": "text", "text": json.dumps(payload, ensure_ascii=False)}
                    ],
                    "structuredContent": payload,
                    "isError": False,
                },
            )
        if method == "resources/list":
            return _result(request_id, {"resources": RESOURCES})
        if method == "resources/read":
            params = message.get("params") or {}
            uri = params.get("uri")
            content = _read_resource(uri, service)
            if content is None:
                return _error(request_id, -32002, f"Resource not found: {uri}")
            return _result(request_id, {"contents": [content]})
        return _error(request_id, -32601, f"Method not found: {method}")
    except (KeyError, TypeError, ValueError) as exc:
        return _result(
            request_id,
            {
                "content": [{"type": "text", "text": str(exc)}],
                "isError": True,
            },
        )
    except Exception as exc:
        print(f"anylover MCP internal error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return _error(request_id, -32603, "Internal error")


def _read_resource(uri: str | None, service: AnyLoverService) -> dict[str, Any] | None:
    if uri == "anylover://companion":
        companion = service.get_companion()
        return {
            "uri": uri,
            "mimeType": "application/json",
            "text": json.dumps(companion.to_dict(), ensure_ascii=False),
        }
    if uri == "anylover://boundaries":
        boundaries = [
            memory
            for memory in service.list_memories(limit=500)
            if memory.kind is MemoryKind.BOUNDARY
        ]
        if boundaries:
            body = "\n".join(f"- {memory.content}" for memory in boundaries)
        else:
            body = "(No active boundaries stored.)"
        return {
            "uri": uri,
            "mimeType": "text/markdown",
            "text": f"# Active boundaries\n\n{body}\n",
        }
    if uri == "anylover://pending":
        pending = service.list_pending(limit=100)
        return {
            "uri": uri,
            "mimeType": "application/json",
            "text": json.dumps(
                {"memories": [memory.to_dict() for memory in pending]},
                ensure_ascii=False,
            ),
        }
    return None


def _call_tool(
    name: str | None, arguments: dict[str, Any], service: AnyLoverService
) -> dict[str, Any]:
    if name == "anylover_get_context":
        return service.build_context(
            query=arguments.get("query", ""),
            limit=int(arguments.get("limit", 12)),
            max_chars=int(arguments.get("max_chars", 6000)),
            user_id=arguments.get("user_id"),
            companion_id=arguments.get("companion_id"),
            record_access=False,
            scope=arguments.get("scope"),
        ).to_dict()
    if name == "anylover_remember":
        memory, deduplicated = service.remember(
            content=arguments["content"],
            kind=arguments["kind"],
            importance=float(arguments.get("importance", 0.5)),
            sensitivity=arguments.get("sensitivity", "normal"),
            consent_basis=arguments["consent_basis"],
            source_surface=arguments["source_surface"],
            source_session_id=arguments.get("source_session_id"),
            user_id=arguments.get("user_id"),
            companion_id=arguments.get("companion_id"),
            supersedes_id=arguments.get("supersedes_id"),
            scope=arguments.get("scope", "personal"),
        )
        return {"memory": memory.to_dict(), "deduplicated": deduplicated}
    if name == "anylover_propose_memory":
        memory, deduplicated = service.propose_memory(
            content=arguments["content"],
            kind=arguments["kind"],
            importance=float(arguments.get("importance", 0.5)),
            sensitivity=arguments.get("sensitivity", "normal"),
            consent_basis=arguments.get("consent_basis", "inferred"),
            source_surface=arguments["source_surface"],
            source_session_id=arguments.get("source_session_id"),
            user_id=arguments.get("user_id"),
            companion_id=arguments.get("companion_id"),
            supersedes_id=arguments.get("supersedes_id"),
            scope=arguments.get("scope", "personal"),
        )
        return {"memory": memory.to_dict(), "deduplicated": deduplicated}
    if name == "anylover_list_pending":
        memories = service.list_pending(
            limit=int(arguments.get("limit", 100)),
            user_id=arguments.get("user_id"),
            companion_id=arguments.get("companion_id"),
        )
        return {"memories": [memory.to_dict() for memory in memories]}
    if name == "anylover_list_memories":
        memories = service.list_memories(
            limit=int(arguments.get("limit", 100)),
            user_id=arguments.get("user_id"),
            companion_id=arguments.get("companion_id"),
            scope=arguments.get("scope"),
        )
        return {"memories": [memory.to_dict() for memory in memories]}
    if name == "anylover_forget":
        deleted = service.forget(
            arguments["memory_id"],
            confirmation=arguments["confirmation"],
            actor=arguments["actor"],
            user_id=arguments.get("user_id"),
            companion_id=arguments.get("companion_id"),
        )
        return {"deleted": deleted, "memory_id": arguments["memory_id"]}
    if name == "anylover_start_session":
        return {
            "session_id": service.start_session(
                surface=arguments["surface"],
                external_session_id=arguments.get("external_session_id"),
                user_id=arguments.get("user_id"),
                companion_id=arguments.get("companion_id"),
            )
        }
    raise ValueError(f"Unknown tool: {name}")


def _result(request_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def _error(request_id: Any, code: int, message: str) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "error": {"code": code, "message": message},
    }


def main() -> int:
    service = AnyLoverService(Settings.from_env())
    service.ensure_default_companion()
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            response = _error(None, -32700, "Parse error")
        else:
            response = dispatch(message, service)
        if response is not None:
            sys.stdout.write(json.dumps(response, ensure_ascii=False, separators=(",", ":")) + "\n")
            sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
