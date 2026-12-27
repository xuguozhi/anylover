from __future__ import annotations

import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path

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


if __name__ == "__main__":
    unittest.main()
