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


if __name__ == "__main__":
    unittest.main()
