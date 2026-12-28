from __future__ import annotations

import http.client
import contextlib
import io
import json
import socket
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from anylover.api_server import build_server
from anylover.config import Settings
from anylover.service import AnyLoverService


class APITest(unittest.TestCase):
    def _start_server(
        self, tempdir: str, *, api_token: str | None
    ) -> tuple[AnyLoverService, object, threading.Thread, int]:
        root = Path(tempdir)
        service = AnyLoverService(
            Settings(data_dir=root, db_path=root / "anylover.sqlite3")
        )
        service.ensure_default_companion()
        server = build_server(service, port=0, api_token=api_token)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        return service, server, thread, server.server_port

    def test_authenticated_memory_flow(self) -> None:
        with tempfile.TemporaryDirectory() as tempdir:
            service, server, thread, port = self._start_server(tempdir, api_token="test-token")
            try:
                connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                connection.request("GET", "/v1/memories")
                response = connection.getresponse()
                response.read()
                self.assertEqual(response.status, 401)

                body = json.dumps(
                    {
                        "content": "用户希望在移动端看到同一个伴侣",
                        "kind": "preference",
                        "consent_basis": "explicit",
                        "source_surface": "mobile",
                    },
                    ensure_ascii=False,
                ).encode()
                connection.request(
                    "POST",
                    "/v1/memories",
                    body=body,
                    headers={
                        "Authorization": "Bearer test-token",
                        "Content-Type": "application/json",
                        "Content-Length": str(len(body)),
                    },
                )
                response = connection.getresponse()
                payload = json.loads(response.read())
                self.assertEqual(response.status, 201)
                memory_id = payload["memory"]["id"]

                connection.request(
                    "GET",
                    "/v1/context?query=%E7%A7%BB%E5%8A%A8%E7%AB%AF",
                    headers={"Authorization": "Bearer test-token"},
                )
                response = connection.getresponse()
                context = json.loads(response.read())
                self.assertEqual(response.status, 200)
                self.assertIn("同一个伴侣", context["prompt"])
                # GET /v1/context must not bump access_count (record_access=False).
                stored = service.list_memories()
                self.assertEqual(stored[0].access_count, 0)

                connection.request(
                    "DELETE",
                    f"/v1/memories/{memory_id}",
                    headers={
                        "Authorization": "Bearer test-token",
                        "X-AnyLover-Confirm": "DELETE",
                    },
                )
                response = connection.getresponse()
                deleted = json.loads(response.read())
                self.assertEqual(response.status, 200)
                self.assertTrue(deleted["deleted"])
                connection.close()
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)

    def test_loopback_host_and_origin_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tempdir:
            _service, server, thread, port = self._start_server(tempdir, api_token=None)
            try:
                connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)

                # Non-loopback Host (DNS rebinding attempt) must return 403.
                for bad_host in [
                    "evil.example",
                    f"evil.example:{port}",
                    f"evil.example@127.0.0.1:{port}",
                    "localhost:notaport",
                    "127.0.0.1.evil.example",
                ]:
                    with self.subTest(bad_host=bad_host):
                        connection.request("GET", "/v1/memories", headers={"Host": bad_host})
                        response = connection.getresponse()
                        response.read()
                        self.assertEqual(response.status, 403)

                # Non-loopback Origin must return 403.
                for bad_origin in [
                    "https://evil.example",
                    f"http://evil.example:{port}",
                    "null",
                    "file:///tmp/index.html",
                    "http://evil.example@127.0.0.1",
                ]:
                    with self.subTest(bad_origin=bad_origin):
                        connection.request(
                            "GET",
                            "/v1/memories",
                            headers={"Origin": bad_origin},
                        )
                        response = connection.getresponse()
                        response.read()
                        self.assertEqual(response.status, 403)

                # Loopback Hosts and Origins must be allowed.
                for good_host, good_origin in [
                    (f"127.0.0.1:{port}", f"http://127.0.0.1:{port}"),
                    (f"localhost:{port}", f"http://localhost:{port}"),
                    (f"[::1]:{port}", f"http://[::1]:{port}"),
                    ("127.0.0.1", None),
                ]:
                    with self.subTest(good_host=good_host, good_origin=good_origin):
                        headers = {"Host": good_host}
                        if good_origin is not None:
                            headers["Origin"] = good_origin
                        connection.request("GET", "/v1/memories", headers=headers)
                        response = connection.getresponse()
                        response.read()
                        self.assertEqual(response.status, 200)

                connection.close()
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)

    def test_scope_filtering_and_proposal_queue(self) -> None:
        with tempfile.TemporaryDirectory() as tempdir:
            service, server, thread, port = self._start_server(tempdir, api_token="tok")
            auth = {"Authorization": "Bearer tok"}
            try:
                connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)

                # Create memories in distinct scopes.
                for content, scope in [
                    ("Prefers dark mode in IDE", "coding"),
                    ("Loves chamomile tea", "personal"),
                ]:
                    body = json.dumps(
                        {"content": content, "scope": scope, "consent_basis": "explicit"}
                    ).encode()
                    connection.request(
                        "POST",
                        "/v1/memories",
                        body=body,
                        headers={
                            **auth,
                            "Content-Type": "application/json",
                            "Content-Length": str(len(body)),
                        },
                    )
                    response = connection.getresponse()
                    created = json.loads(response.read())
                    self.assertEqual(response.status, 201)
                    self.assertEqual(created["memory"]["scope"], scope)

                connection.request("GET", "/v1/memories?scope=coding", headers=auth)
                response = connection.getresponse()
                listed = json.loads(response.read())
                self.assertEqual(response.status, 200)
                contents = [m["content"] for m in listed["memories"]]
                self.assertIn("Prefers dark mode in IDE", contents)
                self.assertNotIn("Loves chamomile tea", contents)

                connection.request("GET", "/v1/context?scope=coding&query=tea", headers=auth)
                response = connection.getresponse()
                ctx = json.loads(response.read())
                self.assertEqual(response.status, 200)
                self.assertIn("Prefers dark mode in IDE", ctx["prompt"])
                self.assertNotIn("Loves chamomile tea", ctx["prompt"])

                # Propose two memories into the confirmation queue.
                prop_ids: list[str] = []
                for content in ["Maybe likes jasmine tea", "Temporary guess"]:
                    body = json.dumps(
                        {"content": content, "kind": "preference", "scope": "personal"}
                    ).encode()
                    connection.request(
                        "POST",
                        "/v1/memories/proposals",
                        body=body,
                        headers={
                            **auth,
                            "Content-Type": "application/json",
                            "Content-Length": str(len(body)),
                        },
                    )
                    response = connection.getresponse()
                    data = json.loads(response.read())
                    self.assertEqual(response.status, 201)
                    self.assertFalse(data["deduplicated"])
                    self.assertEqual(data["memory"]["status"], "pending")
                    prop_ids.append(data["memory"]["id"])

                # List pending proposals.
                connection.request("GET", "/v1/memories/proposals", headers=auth)
                response = connection.getresponse()
                pending = json.loads(response.read())
                self.assertEqual(response.status, 200)
                self.assertEqual(len(pending["memories"]), 2)

                # Approve first proposal with empty body (Content-Length: 0).
                connection.request(
                    "POST",
                    f"/v1/memories/proposals/{prop_ids[0]}/approve",
                    headers={**auth, "Content-Length": "0"},
                )
                response = connection.getresponse()
                approved = json.loads(response.read())
                self.assertEqual(response.status, 200)
                self.assertEqual(approved["memory"]["status"], "active")
                self.assertEqual(approved["memory"]["consent_basis"], "explicit")

                # Reject second proposal with empty body (no Content-Length header).
                connection.request(
                    "POST",
                    f"/v1/memories/proposals/{prop_ids[1]}/reject",
                    headers=auth,
                )
                response = connection.getresponse()
                rejected = json.loads(response.read())
                self.assertEqual(response.status, 200)
                self.assertTrue(rejected["rejected"])
                self.assertEqual(rejected["memory_id"], prop_ids[1])

                # Pending queue is now empty; approved memory is active.
                connection.request("GET", "/v1/memories/proposals", headers=auth)
                response = connection.getresponse()
                self.assertEqual(len(json.loads(response.read())["memories"]), 0)
                active_contents = [m.content for m in service.list_memories()]
                self.assertIn("Maybe likes jasmine tea", active_contents)
                self.assertNotIn("Temporary guess", active_contents)

                # Approve with explicit JSON body on unknown id returns 400.
                body = json.dumps({"actor": "mobile-ui", "consent_basis": "explicit"}).encode()
                connection.request(
                    "POST",
                    "/v1/memories/proposals/nonexistent-id/approve",
                    body=body,
                    headers={
                        **auth,
                        "Content-Type": "application/json",
                        "Content-Length": str(len(body)),
                    },
                )
                response = connection.getresponse()
                response.read()
                self.assertEqual(response.status, 400)

                connection.close()
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)

    def test_streamable_http_mcp(self) -> None:
        with tempfile.TemporaryDirectory() as tempdir:
            service, server, thread, port = self._start_server(tempdir, api_token="mcp-tok")
            auth = {"Authorization": "Bearer mcp-tok"}
            service.remember(
                content="Never fabricate fake metrics",
                kind="boundary",
                consent_basis="explicit",
                source_surface="muse-code",
            )
            service.remember(
                content="Enjoys oolong tea at night",
                kind="preference",
                consent_basis="explicit",
                source_surface="meta-muse",
            )

            def rpc(
                conn: http.client.HTTPConnection,
                payload: dict[str, object] | bytes,
                *,
                headers: dict[str, str] | None = None,
            ) -> tuple[int, http.client.HTTPMessage, bytes]:
                raw = (
                    payload
                    if isinstance(payload, bytes)
                    else json.dumps(payload, ensure_ascii=False).encode("utf-8")
                )
                req_headers = {
                    **auth,
                    "Content-Type": "application/json",
                    "Content-Length": str(len(raw)),
                }
                if headers is not None:
                    req_headers = headers
                conn.request("POST", "/mcp", body=raw, headers=req_headers)
                resp = conn.getresponse()
                return resp.status, resp.headers, resp.read()

            try:
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)

                # GET /mcp -> 405 with Allow: POST, DELETE
                conn.request("GET", "/mcp", headers=auth)
                resp = conn.getresponse()
                resp.read()
                self.assertEqual(resp.status, 405)
                self.assertEqual(resp.headers.get("Allow"), "POST, DELETE")
                self.assertEqual(resp.headers.get("Cache-Control"), "no-store")

                # initialize
                status, headers, raw = rpc(
                    conn,
                    {
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "initialize",
                        "params": {"protocolVersion": "2025-03-26"},
                    },
                )
                self.assertEqual(status, 200)
                self.assertEqual(headers.get("Cache-Control"), "no-store")
                self.assertIn("application/json", headers.get("Content-Type", ""))
                init = json.loads(raw)
                self.assertEqual(init["result"]["serverInfo"]["name"], "anylover")
                self.assertIn("resources", init["result"]["capabilities"])

                # notifications/initialized -> 202 empty body
                status, headers, raw = rpc(
                    conn, {"jsonrpc": "2.0", "method": "notifications/initialized"}
                )
                self.assertEqual(status, 202)
                self.assertEqual(raw, b"")
                self.assertEqual(headers.get("Content-Length"), "0")
                self.assertEqual(headers.get("Cache-Control"), "no-store")

                # tools/list
                status, _, raw = rpc(conn, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
                self.assertEqual(status, 200)
                tool_names = [t["name"] for t in json.loads(raw)["result"]["tools"]]
                self.assertIn("anylover_get_context", tool_names)
                self.assertIn("anylover_propose_memory", tool_names)

                # resources/list
                status, _, raw = rpc(
                    conn, {"jsonrpc": "2.0", "id": 3, "method": "resources/list"}
                )
                self.assertEqual(status, 200)
                uris = [r["uri"] for r in json.loads(raw)["result"]["resources"]]
                self.assertIn("anylover://companion", uris)
                self.assertIn("anylover://boundaries", uris)

                # resources/read: companion
                status, _, raw = rpc(
                    conn,
                    {
                        "jsonrpc": "2.0",
                        "id": 4,
                        "method": "resources/read",
                        "params": {"uri": "anylover://companion"},
                    },
                )
                self.assertEqual(status, 200)
                comp_content = json.loads(raw)["result"]["contents"][0]
                self.assertEqual(comp_content["mimeType"], "application/json")
                self.assertIn("display_name", json.loads(comp_content["text"]))

                # resources/read: boundaries
                status, _, raw = rpc(
                    conn,
                    {
                        "jsonrpc": "2.0",
                        "id": 5,
                        "method": "resources/read",
                        "params": {"uri": "anylover://boundaries"},
                    },
                )
                self.assertEqual(status, 200)
                bound_content = json.loads(raw)["result"]["contents"][0]
                self.assertEqual(bound_content["mimeType"], "text/markdown")
                self.assertIn("Never fabricate fake metrics", bound_content["text"])

                # tools/call: anylover_propose_memory
                status, _, raw = rpc(
                    conn,
                    {
                        "jsonrpc": "2.0",
                        "id": 6,
                        "method": "tools/call",
                        "params": {
                            "name": "anylover_propose_memory",
                            "arguments": {
                                "content": "Likes quiet rain walks",
                                "kind": "preference",
                                "source_surface": "meta-muse",
                            },
                        },
                    },
                )
                self.assertEqual(status, 200)
                prop_res = json.loads(raw)["result"]
                self.assertFalse(prop_res["isError"])
                self.assertEqual(prop_res["structuredContent"]["memory"]["status"], "pending")

                # tools/call: anylover_get_context must keep access_count == 0
                status, _, raw = rpc(
                    conn,
                    {
                        "jsonrpc": "2.0",
                        "id": 7,
                        "method": "tools/call",
                        "params": {
                            "name": "anylover_get_context",
                            "arguments": {"query": "oolong"},
                        },
                    },
                )
                self.assertEqual(status, 200)
                ctx_res = json.loads(raw)["result"]
                self.assertFalse(ctx_res["isError"])
                self.assertIn("oolong tea", ctx_res["structuredContent"]["prompt"])
                self.assertNotIn("quiet rain walks", ctx_res["structuredContent"]["prompt"])
                for mem in service.list_memories():
                    self.assertEqual(mem.access_count, 0)

                # Invalid JSON -> 400 with JSON-RPC -32700
                status, _, raw = rpc(conn, b"{not json")
                self.assertEqual(status, 400)
                self.assertEqual(json.loads(raw)["error"]["code"], -32700)

                # Non-object JSON -> 400 with JSON-RPC -32600
                status, _, raw = rpc(conn, b"[1,2,3]")
                self.assertEqual(status, 400)
                self.assertEqual(json.loads(raw)["error"]["code"], -32600)

                # DELETE /mcp -> 204 No Content
                conn.request("DELETE", "/mcp", headers=auth)
                resp = conn.getresponse()
                body = resp.read()
                self.assertEqual(resp.status, 204)
                self.assertEqual(body, b"")
                self.assertEqual(resp.headers.get("Cache-Control"), "no-store")

                # Oversized POST /mcp -> 400 (uses fresh connection since server closes)
                status, _, raw = rpc(
                    conn,
                    b"{}",
                    headers={
                        **auth,
                        "Content-Type": "application/json",
                        "Content-Length": str(1_000_001),
                    },
                )
                self.assertEqual(status, 400)
                self.assertIn("invalid request size", json.loads(raw)["error"])

                conn.close()
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)

    def test_streamable_http_mcp_auth_and_loopback(self) -> None:
        # With api_token set: missing/wrong token -> 401 on GET/POST/DELETE /mcp.
        with tempfile.TemporaryDirectory() as tempdir:
            _service, server, thread, port = self._start_server(tempdir, api_token="secret")
            try:
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}).encode()
                for method, headers in [
                    ("GET", {}),
                    ("GET", {"Authorization": "Bearer wrong"}),
                    ("POST", {"Content-Length": str(len(body))}),
                    (
                        "POST",
                        {
                            "Authorization": "Bearer wrong",
                            "Content-Length": str(len(body)),
                        },
                    ),
                    ("DELETE", {}),
                ]:
                    with self.subTest(method=method, headers=headers):
                        conn.request(
                            method,
                            "/mcp",
                            body=body if method == "POST" else None,
                            headers=headers,
                        )
                        resp = conn.getresponse()
                        resp.read()
                        self.assertEqual(resp.status, 401)
                conn.close()
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)

        # Without api_token (loopback mode): non-loopback Host/Origin -> 403.
        with tempfile.TemporaryDirectory() as tempdir:
            _service, server, thread, port = self._start_server(tempdir, api_token=None)
            try:
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}).encode()
                for extra in [
                    {"Host": "evil.example"},
                    {"Origin": "https://evil.example"},
                    {"Origin": "null"},
                ]:
                    with self.subTest(extra=extra):
                        conn.request(
                            "POST",
                            "/mcp",
                            body=body,
                            headers={
                                "Content-Type": "application/json",
                                "Content-Length": str(len(body)),
                                **extra,
                            },
                        )
                        resp = conn.getresponse()
                        resp.read()
                        self.assertEqual(resp.status, 403)

                # Valid loopback request succeeds.
                conn.request(
                    "POST",
                    "/mcp",
                    body=body,
                    headers={
                        "Host": f"127.0.0.1:{port}",
                        "Origin": f"http://127.0.0.1:{port}",
                        "Content-Type": "application/json",
                        "Content-Length": str(len(body)),
                    },
                )
                resp = conn.getresponse()
                data = json.loads(resp.read())
                self.assertEqual(resp.status, 200)
                self.assertEqual(data["result"], {})
                conn.close()
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)


class APIRelay2HardeningTest(unittest.TestCase):
    TOKEN = "relay2-token"

    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        root = Path(self.tempdir.name)
        self.service = AnyLoverService(
            Settings(data_dir=root, db_path=root / "anylover.sqlite3")
        )
        self.service.ensure_default_companion()
        self.server = build_server(self.service, port=0, api_token=self.TOKEN)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_port

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.tempdir.cleanup()

    def _conn(self) -> http.client.HTTPConnection:
        return http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)

    def _post(
        self,
        conn: http.client.HTTPConnection,
        path: str,
        payload: object,
        *,
        content_length: str | None = None,
    ) -> tuple[http.client.HTTPResponse, bytes]:
        raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        conn.putrequest("POST", path)
        conn.putheader("Authorization", f"Bearer {self.TOKEN}")
        conn.putheader("Content-Type", "application/json")
        conn.putheader(
            "Content-Length", content_length if content_length is not None else str(len(raw))
        )
        # Send headers and body in one write so the server's buffered reader
        # sees both (avoids a TCP RST race when it closes on a bad length).
        conn.endheaders(message_body=raw or None)
        resp = conn.getresponse()
        return resp, resp.read()

    def test_mcp_client_jsonrpc_response_returns_202(self) -> None:
        conn = self._conn()
        try:
            resp, body = self._post(conn, "/mcp", {"jsonrpc": "2.0", "id": 5, "result": {}})
            self.assertEqual(resp.status, 202)
            self.assertEqual(body, b"")
            resp, body = self._post(
                conn,
                "/mcp",
                {"jsonrpc": "2.0", "id": 6, "error": {"code": -32000, "message": "x"}},
            )
            self.assertEqual(resp.status, 202)
            # Connection stays usable afterwards.
            resp, body = self._post(
                conn, "/mcp", {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": None}
            )
            self.assertEqual(resp.status, 200)
            result = json.loads(body)["result"]
            self.assertIn(result["protocolVersion"], {"2025-06-18", "2025-03-26", "2024-11-05"})
            resp, body = self._post(
                conn,
                "/mcp",
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "initialize",
                    "params": {"protocolVersion": "2099-01-01"},
                },
            )
            self.assertNotEqual(json.loads(body)["result"]["protocolVersion"], "2099-01-01")
            resp, body = self._post(
                conn,
                "/mcp",
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {"name": "nope", "arguments": {}},
                },
            )
            self.assertEqual(resp.status, 200)
            self.assertEqual(json.loads(body)["error"]["code"], -32602)
        finally:
            conn.close()

    def _assert_closed_after_bad_length(self, path: str, content_length: str) -> None:
        # The (unread) body bytes form a complete second HTTP request. If the
        # server kept the connection alive it would parse and answer them.
        smuggled = b"GET /health HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 0\r\n\r\n"
        request = (
            f"POST {path} HTTP/1.1\r\n"
            "Host: 127.0.0.1\r\n"
            f"Authorization: Bearer {self.TOKEN}\r\n"
            "Content-Type: application/json\r\n"
            f"Content-Length: {content_length}\r\n"
            "\r\n"
        ).encode() + smuggled
        with socket.create_connection(("127.0.0.1", self.port), timeout=5) as sock:
            sock.sendall(request)
            received = b""
            while True:
                try:
                    chunk = sock.recv(65536)
                except ConnectionResetError:
                    break
                except socket.timeout:
                    self.fail(f"server kept {path} connection open after bad Content-Length")
                if not chunk:
                    break
                received += chunk
        self.assertEqual(received.count(b"HTTP/1."), 1, received)
        head, _, body = received.partition(b"\r\n\r\n")
        self.assertTrue(head.startswith(b"HTTP/1.1 400"), head)
        self.assertIn(b"connection: close", head.lower())
        self.assertIn("invalid request size", json.loads(body)["error"])

    def test_oversized_or_invalid_content_length_closes_connection_on_all_routes(self) -> None:
        paths = [
            "/v1/memories",
            "/v1/memories/proposals",
            "/v1/sessions",
            "/v1/companion",
            "/v1/memories/proposals/some-id/approve",
            "/mcp",
        ]
        for path in paths:
            for length in ("1000001", "abc", "-5"):
                with self.subTest(path=path, length=length):
                    self._assert_closed_after_bad_length(path, length)

    def test_unexpected_exception_returns_generic_500_json(self) -> None:
        def boom(**_: object) -> None:
            raise RuntimeError("internal detail /secret/path")

        stderr = io.StringIO()
        conn = self._conn()
        try:
            with mock.patch.object(
                self.service, "remember", side_effect=boom
            ), contextlib.redirect_stderr(stderr):
                resp, body = self._post(
                    conn,
                    "/v1/memories",
                    {"content": "anything durable", "source_surface": "test"},
                )
            self.assertEqual(resp.status, 500)
            self.assertEqual(json.loads(body), {"error": "internal_error"})
            self.assertNotIn(b"secret", body)
            self.assertNotIn(b"Traceback", body)
            self.assertEqual(resp.headers.get("Connection", "").lower(), "close")
        finally:
            conn.close()

        conn = self._conn()
        try:
            with mock.patch.object(
                self.service, "list_memories", side_effect=RuntimeError("db exploded")
            ), contextlib.redirect_stderr(stderr):
                conn.request(
                    "GET", "/v1/memories", headers={"Authorization": f"Bearer {self.TOKEN}"}
                )
                resp = conn.getresponse()
                body = resp.read()
            self.assertEqual(resp.status, 500)
            self.assertEqual(json.loads(body), {"error": "internal_error"})
        finally:
            conn.close()

        conn = self._conn()
        try:
            with mock.patch.object(
                self.service, "forget", side_effect=RuntimeError("db exploded")
            ), contextlib.redirect_stderr(stderr):
                conn.request(
                    "DELETE",
                    "/v1/memories/abc",
                    headers={
                        "Authorization": f"Bearer {self.TOKEN}",
                        "X-AnyLover-Confirm": "DELETE",
                    },
                )
                resp = conn.getresponse()
                body = resp.read()
            self.assertEqual(resp.status, 500)
            self.assertEqual(json.loads(body), {"error": "internal_error"})
        finally:
            conn.close()
        # Only the exception type is logged; never its message.
        self.assertIn("RuntimeError", stderr.getvalue())
        self.assertNotIn("db exploded", stderr.getvalue())

    def test_listen_backlog_absorbs_bursts(self) -> None:
        # socketserver's default backlog of 5 reset bursts of concurrent clients.
        self.assertGreaterEqual(self.server.request_queue_size, 64)

    def test_concurrent_http_writes_never_drop_the_socket(self) -> None:
        workers = 16
        barrier = threading.Barrier(workers)
        results: list[tuple[int, dict[str, object]]] = []
        errors: list[BaseException] = []
        lock = threading.Lock()

        def worker() -> None:
            conn = self._conn()
            try:
                barrier.wait(timeout=10)
                resp, body = self._post(
                    conn,
                    "/v1/memories",
                    {
                        "content": "Concurrent HTTP oolong",
                        "kind": "preference",
                        "source_surface": "mobile",
                    },
                )
                with lock:
                    results.append((resp.status, json.loads(body)))
            except BaseException as exc:  # noqa: BLE001
                with lock:
                    errors.append(exc)
            finally:
                conn.close()

        threads = [threading.Thread(target=worker) for _ in range(workers)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
        self.assertEqual(errors, [])
        self.assertEqual([status for status, _ in results], [201] * workers)
        ids = {payload["memory"]["id"] for _, payload in results}
        self.assertEqual(len(ids), 1)
        self.assertEqual(
            sum(1 for _, payload in results if not payload["deduplicated"]), 1
        )


if __name__ == "__main__":
    unittest.main()
