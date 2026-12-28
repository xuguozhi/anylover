"""Small authenticated JSON API for mobile clients and remote gateways."""

from __future__ import annotations

import hmac
import json
import sys
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlparse

from anylover.mcp_server import dispatch as mcp_dispatch
from anylover.service import AnyLoverService


MAX_REQUEST_BYTES = 1_000_000
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_PROPOSALS_PREFIX = "/v1/memories/proposals/"


class AnyLoverHTTPServer(ThreadingHTTPServer):
    service: AnyLoverService
    api_token: str | None
    # socketserver defaults to a backlog of 5, which resets bursts of
    # concurrent clients before a handler thread can accept them.
    request_queue_size = 128


def build_server(
    service: AnyLoverService,
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    api_token: str | None = None,
) -> AnyLoverHTTPServer:
    loopback = host in LOOPBACK_HOSTS
    if not loopback and not api_token:
        raise ValueError("ANYLOVER_API_TOKEN is required when binding beyond loopback")
    server = AnyLoverHTTPServer((host, port), AnyLoverRequestHandler)
    server.service = service
    server.api_token = api_token
    return server


class AnyLoverRequestHandler(BaseHTTPRequestHandler):
    server: AnyLoverHTTPServer
    protocol_version = "HTTP/1.1"

    def do_GET(self) -> None:  # noqa: N802
        self._run_safely(self._handle_get)

    def do_POST(self) -> None:  # noqa: N802
        self._run_safely(self._handle_post)

    def do_DELETE(self) -> None:  # noqa: N802
        self._run_safely(self._handle_delete)

    def _run_safely(self, handler: Any) -> None:
        """Run a route handler; never drop the socket without a response.

        Unexpected errors become a generic JSON 500 (no stack trace or
        exception text is sent to the client) and the connection is closed,
        because any unread request body would otherwise be parsed as the next
        request on a keep-alive connection.
        """
        self._response_started = False
        try:
            handler()
        except Exception as exc:  # noqa: BLE001 - last-resort safety net
            print(
                f"anylover API internal error: {type(exc).__name__}",
                file=sys.stderr,
            )
            self.close_connection = True
            if self._response_started:
                return
            try:
                self._json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {"error": "internal_error"},
                )
            except Exception:  # noqa: BLE001 - client may already be gone
                pass

    def _handle_get(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/health":
            self._json(HTTPStatus.OK, {"status": "ok"})
            return
        if not self._authorized():
            return
        if parsed.path == "/mcp":
            self._json(
                HTTPStatus.METHOD_NOT_ALLOWED,
                {"error": "method_not_allowed"},
                extra_headers={"Allow": "POST, DELETE"},
            )
            return
        query = parse_qs(parsed.query)
        try:
            if parsed.path == "/v1/companion":
                companion = self.server.service.get_companion(
                    _first(query, "companion_id")
                )
                self._json(HTTPStatus.OK, companion.to_dict())
                return
            if parsed.path == "/v1/context":
                context = self.server.service.build_context(
                    query=_first(query, "query") or "",
                    limit=_int_query(query, "limit", 12),
                    max_chars=_int_query(query, "max_chars", 6000),
                    user_id=_first(query, "user_id"),
                    companion_id=_first(query, "companion_id"),
                    record_access=False,
                    scope=_first(query, "scope"),
                )
                self._json(HTTPStatus.OK, context.to_dict())
                return
            if parsed.path == "/v1/memories":
                memories = self.server.service.list_memories(
                    limit=_int_query(query, "limit", 100),
                    user_id=_first(query, "user_id"),
                    companion_id=_first(query, "companion_id"),
                    scope=_first(query, "scope"),
                )
                self._json(
                    HTTPStatus.OK,
                    {"memories": [memory.to_dict() for memory in memories]},
                )
                return
            if parsed.path == "/v1/memories/proposals":
                memories = self.server.service.list_pending(
                    limit=_int_query(query, "limit", 100),
                    user_id=_first(query, "user_id"),
                    companion_id=_first(query, "companion_id"),
                )
                self._json(
                    HTTPStatus.OK,
                    {"memories": [memory.to_dict() for memory in memories]},
                )
                return
            self._json(HTTPStatus.NOT_FOUND, {"error": "not_found"})
        except (KeyError, TypeError, ValueError) as exc:
            self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})

    def _handle_post(self) -> None:
        if not self._authorized():
            return
        parsed = urlparse(self.path)
        try:
            if parsed.path == "/mcp":
                try:
                    payload = self._read_json()
                except ValueError as exc:
                    if str(exc) == "invalid JSON":
                        self._json(
                            HTTPStatus.BAD_REQUEST,
                            {
                                "jsonrpc": "2.0",
                                "id": None,
                                "error": {"code": -32700, "message": "Parse error"},
                            },
                        )
                        return
                    if str(exc) == "JSON body must be an object":
                        self._json(
                            HTTPStatus.BAD_REQUEST,
                            {
                                "jsonrpc": "2.0",
                                "id": None,
                                "error": {"code": -32600, "message": "Invalid Request"},
                            },
                        )
                        return
                    raise
                response = mcp_dispatch(payload, self.server.service)
                if response is None:
                    self._empty(HTTPStatus.ACCEPTED, send_content_length=True)
                    return
                self._json(HTTPStatus.OK, response)
                return
            if parsed.path == "/v1/memories":
                payload = self._read_json()
                memory, deduplicated = self.server.service.remember(
                    content=payload["content"],
                    kind=payload.get("kind", "fact"),
                    importance=float(payload.get("importance", 0.5)),
                    sensitivity=payload.get("sensitivity", "normal"),
                    consent_basis=payload.get("consent_basis", "explicit"),
                    source_surface=payload.get("source_surface", "mobile"),
                    source_session_id=payload.get("source_session_id"),
                    user_id=payload.get("user_id"),
                    companion_id=payload.get("companion_id"),
                    supersedes_id=payload.get("supersedes_id"),
                    metadata=payload.get("metadata"),
                    scope=payload.get("scope", "personal"),
                )
                self._json(
                    HTTPStatus.CREATED,
                    {"memory": memory.to_dict(), "deduplicated": deduplicated},
                )
                return
            if parsed.path == "/v1/memories/proposals":
                payload = self._read_json()
                memory, deduplicated = self.server.service.propose_memory(
                    content=payload["content"],
                    kind=payload.get("kind", "fact"),
                    importance=float(payload.get("importance", 0.5)),
                    sensitivity=payload.get("sensitivity", "normal"),
                    consent_basis=payload.get("consent_basis", "inferred"),
                    source_surface=payload.get("source_surface", "mobile"),
                    source_session_id=payload.get("source_session_id"),
                    user_id=payload.get("user_id"),
                    companion_id=payload.get("companion_id"),
                    scope=payload.get("scope", "personal"),
                    supersedes_id=payload.get("supersedes_id"),
                    metadata=payload.get("metadata"),
                )
                self._json(
                    HTTPStatus.CREATED,
                    {"memory": memory.to_dict(), "deduplicated": deduplicated},
                )
                return
            if parsed.path.startswith(_PROPOSALS_PREFIX):
                rest = parsed.path[len(_PROPOSALS_PREFIX) :]
                if rest.endswith("/approve"):
                    memory_id = rest[: -len("/approve")]
                    if memory_id and "/" not in memory_id:
                        payload = self._read_json(allow_empty=True)
                        memory = self.server.service.approve_memory(
                            memory_id,
                            actor=payload.get("actor", "user"),
                            consent_basis=payload.get("consent_basis", "explicit"),
                            user_id=payload.get("user_id"),
                            companion_id=payload.get("companion_id"),
                        )
                        self._json(HTTPStatus.OK, {"memory": memory.to_dict()})
                        return
                elif rest.endswith("/reject"):
                    memory_id = rest[: -len("/reject")]
                    if memory_id and "/" not in memory_id:
                        payload = self._read_json(allow_empty=True)
                        rejected = self.server.service.reject_memory(
                            memory_id,
                            actor=payload.get("actor", "user"),
                            user_id=payload.get("user_id"),
                            companion_id=payload.get("companion_id"),
                        )
                        self._json(
                            HTTPStatus.OK,
                            {"rejected": rejected, "memory_id": memory_id},
                        )
                        return
                self._json(HTTPStatus.NOT_FOUND, {"error": "not_found"})
                return
            if parsed.path == "/v1/sessions":
                payload = self._read_json()
                session_id = self.server.service.start_session(
                    surface=payload.get("surface", "mobile"),
                    external_session_id=payload.get("external_session_id"),
                    user_id=payload.get("user_id"),
                    companion_id=payload.get("companion_id"),
                    metadata=payload.get("metadata"),
                )
                self._json(HTTPStatus.CREATED, {"session_id": session_id})
                return
            if parsed.path == "/v1/companion":
                payload = self._read_json()
                companion = self.server.service.configure_companion(
                    companion_id=payload.get("companion_id"),
                    display_name=payload["display_name"],
                    persona=payload.get("persona") or self.server.service.get_companion().persona,
                    communication_style=payload.get("communication_style")
                    or self.server.service.get_companion().communication_style,
                    safety_contract=payload.get("safety_contract")
                    or self.server.service.get_companion().safety_contract,
                )
                self._json(HTTPStatus.OK, companion.to_dict())
                return
            self._json(HTTPStatus.NOT_FOUND, {"error": "not_found"})
        except (KeyError, TypeError, ValueError) as exc:
            self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})

    def _handle_delete(self) -> None:
        if not self._authorized():
            return
        parsed = urlparse(self.path)
        if parsed.path == "/mcp":
            self._empty(HTTPStatus.NO_CONTENT, send_content_length=False)
            return
        prefix = "/v1/memories/"
        if not parsed.path.startswith(prefix):
            self._json(HTTPStatus.NOT_FOUND, {"error": "not_found"})
            return
        memory_id = parsed.path[len(prefix) :]
        query = parse_qs(parsed.query)
        try:
            deleted = self.server.service.forget(
                memory_id,
                confirmation=self.headers.get("X-AnyLover-Confirm", ""),
                actor="http-api",
                user_id=_first(query, "user_id"),
                companion_id=_first(query, "companion_id"),
            )
            self._json(HTTPStatus.OK, {"deleted": deleted, "memory_id": memory_id})
        except (KeyError, TypeError, ValueError) as exc:
            self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})

    def log_message(self, format: str, *args: Any) -> None:
        # Intentionally avoid logging paths, query strings, or authorization data.
        return

    def _authorized(self) -> bool:
        expected = self.server.api_token
        if expected is None:
            return self._validate_loopback_headers()
        supplied = self.headers.get("Authorization", "")
        valid = supplied.startswith("Bearer ") and hmac.compare_digest(
            supplied[7:], expected
        )
        if not valid:
            self.close_connection = True
            self._json(
                HTTPStatus.UNAUTHORIZED,
                {"error": "unauthorized"},
                extra_headers={"WWW-Authenticate": "Bearer"},
            )
        return valid

    def _validate_loopback_headers(self) -> bool:
        hosts = self.headers.get_all("Host")
        if not hosts or len(hosts) != 1 or not _is_loopback_host(hosts[0]):
            self.close_connection = True
            self._json(HTTPStatus.FORBIDDEN, {"error": "forbidden_host"})
            return False
        origins = self.headers.get_all("Origin")
        if origins:
            if len(origins) != 1 or not _is_loopback_origin(origins[0]):
                self.close_connection = True
                self._json(HTTPStatus.FORBIDDEN, {"error": "forbidden_origin"})
                return False
        return True

    def _read_json(self, *, allow_empty: bool = False) -> dict[str, Any]:
        raw_length = self.headers.get("Content-Length")
        if raw_length is None:
            if allow_empty:
                return {}
            # No length means we cannot know where the body ends.
            self.close_connection = True
            raise ValueError("invalid request size")
        try:
            content_length = int(raw_length.strip())
        except ValueError:
            content_length = -1
        if content_length == 0 and allow_empty:
            return {}
        if content_length <= 0 or content_length > MAX_REQUEST_BYTES:
            # The body is left unread; closing prevents its bytes from being
            # parsed as the next request on a keep-alive connection.
            self.close_connection = True
            raise ValueError("invalid request size")
        try:
            payload = json.loads(self.rfile.read(content_length))
        except json.JSONDecodeError as exc:
            raise ValueError("invalid JSON") from exc
        if not isinstance(payload, dict):
            raise ValueError("JSON body must be an object")
        return payload

    def _json(
        self,
        status: HTTPStatus,
        payload: dict[str, Any],
        *,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode(
            "utf-8"
        )
        self._response_started = True
        self.send_response(status.value)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if self.close_connection:
            self.send_header("Connection", "close")
        for key, value in (extra_headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def _empty(self, status: HTTPStatus, *, send_content_length: bool) -> None:
        self._response_started = True
        self.send_response(status.value)
        if send_content_length:
            self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()


def _is_loopback_host(host_header: str) -> bool:
    raw = host_header.strip()
    if not raw:
        return False
    if raw == "::1":
        return True
    parsed = urlparse(f"//{raw}")
    if (
        parsed.username is not None
        or parsed.password is not None
        or parsed.path
        or parsed.params
        or parsed.query
        or parsed.fragment
    ):
        return False
    try:
        _ = parsed.port
    except ValueError:
        return False
    hostname = parsed.hostname
    return hostname is not None and hostname.lower() in LOOPBACK_HOSTS


def _is_loopback_origin(origin_header: str) -> bool:
    raw = origin_header.strip()
    if not raw or raw.lower() == "null":
        return False
    parsed = urlparse(raw)
    if (
        parsed.scheme not in {"http", "https"}
        or parsed.username is not None
        or parsed.password is not None
    ):
        return False
    try:
        _ = parsed.port
    except ValueError:
        return False
    hostname = parsed.hostname
    return hostname is not None and hostname.lower() in LOOPBACK_HOSTS


def _first(query: dict[str, list[str]], key: str) -> str | None:
    values = query.get(key)
    return values[0] if values else None


def _int_query(query: dict[str, list[str]], key: str, default: int) -> int:
    value = _first(query, key)
    return int(value) if value is not None else default

