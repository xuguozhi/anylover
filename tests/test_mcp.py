from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class MCPTest(unittest.TestCase):
    def test_stdio_handshake_and_memory_flow(self) -> None:
        with tempfile.TemporaryDirectory() as tempdir:
            messages = [
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {"protocolVersion": "2025-03-26"},
                },
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/list",
                    "params": {},
                },
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {
                        "name": "anylover_remember",
                        "arguments": {
                            "content": "用户喜欢喝乌龙茶",
                            "kind": "preference",
                            "consent_basis": "explicit",
                            "source_surface": "codex",
                        },
                    },
                },
                {
                    "jsonrpc": "2.0",
                    "id": 4,
                    "method": "tools/call",
                    "params": {
                        "name": "anylover_get_context",
                        "arguments": {"query": "喝什么茶"},
                    },
                },
            ]
            request_text = "".join(
                json.dumps(message, ensure_ascii=False) + "\n" for message in messages
            )
            env = os.environ.copy()
            env["ANYLOVER_HOME"] = tempdir
            src_path = str(Path(__file__).resolve().parents[1] / "src")
            env["PYTHONPATH"] = src_path + os.pathsep + env.get("PYTHONPATH", "")
            result = subprocess.run(
                [sys.executable, "-m", "anylover.mcp_server"],
                input=request_text,
                text=True,
                capture_output=True,
                env=env,
                timeout=15,
                check=True,
            )
            responses = [json.loads(line) for line in result.stdout.splitlines()]
            self.assertEqual([item["id"] for item in responses], [1, 2, 3, 4])
            tools = responses[1]["result"]["tools"]
            self.assertIn("anylover_get_context", {tool["name"] for tool in tools})
            self.assertIn("anylover_propose_memory", {tool["name"] for tool in tools})
            self.assertIn("anylover_list_pending", {tool["name"] for tool in tools})
            self.assertEqual(
                responses[0]["result"]["capabilities"]["resources"],
                {"listChanged": False},
            )
            context_payload = responses[3]["result"]["structuredContent"]
            self.assertIn("用户喜欢喝乌龙茶", context_payload["prompt"])

    def test_scope_readonly_proposals_and_resources(self) -> None:
        with tempfile.TemporaryDirectory() as tempdir:
            messages = [
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {"protocolVersion": "2025-03-26"},
                },
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {
                        "name": "anylover_remember",
                        "arguments": {
                            "content": "No sarcasm during incident response.",
                            "kind": "boundary",
                            "consent_basis": "explicit",
                            "source_surface": "claude-code",
                            "scope": "work",
                        },
                    },
                },
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {
                        "name": "anylover_remember",
                        "arguments": {
                            "content": "Uses NeoVim for Python editing.",
                            "kind": "preference",
                            "consent_basis": "explicit",
                            "source_surface": "codex",
                            "scope": "coding",
                        },
                    },
                },
                {
                    "jsonrpc": "2.0",
                    "id": 4,
                    "method": "tools/call",
                    "params": {
                        "name": "anylover_propose_memory",
                        "arguments": {
                            "content": "Might be planning a trip to Kyoto.",
                            "kind": "event",
                            "source_surface": "mobile",
                            "scope": "personal",
                        },
                    },
                },
                {
                    "jsonrpc": "2.0",
                    "id": 5,
                    "method": "tools/call",
                    "params": {
                        "name": "anylover_get_context",
                        "arguments": {"query": "editing", "scope": "coding"},
                    },
                },
                {
                    "jsonrpc": "2.0",
                    "id": 6,
                    "method": "tools/call",
                    "params": {
                        "name": "anylover_list_memories",
                        "arguments": {"scope": "coding"},
                    },
                },
                {
                    "jsonrpc": "2.0",
                    "id": 7,
                    "method": "tools/call",
                    "params": {"name": "anylover_list_pending", "arguments": {}},
                },
                {"jsonrpc": "2.0", "id": 8, "method": "resources/list", "params": {}},
                {
                    "jsonrpc": "2.0",
                    "id": 9,
                    "method": "resources/read",
                    "params": {"uri": "anylover://companion"},
                },
                {
                    "jsonrpc": "2.0",
                    "id": 10,
                    "method": "resources/read",
                    "params": {"uri": "anylover://boundaries"},
                },
                {
                    "jsonrpc": "2.0",
                    "id": 11,
                    "method": "resources/read",
                    "params": {"uri": "anylover://pending"},
                },
                {
                    "jsonrpc": "2.0",
                    "id": 12,
                    "method": "resources/read",
                    "params": {"uri": "anylover://does-not-exist"},
                },
            ]
            request_text = "".join(
                json.dumps(message, ensure_ascii=False) + "\n" for message in messages
            )
            env = os.environ.copy()
            env["ANYLOVER_HOME"] = tempdir
            src_path = str(Path(__file__).resolve().parents[1] / "src")
            env["PYTHONPATH"] = src_path + os.pathsep + env.get("PYTHONPATH", "")
            result = subprocess.run(
                [sys.executable, "-m", "anylover.mcp_server"],
                input=request_text,
                text=True,
                capture_output=True,
                env=env,
                timeout=15,
                check=True,
            )
            by_id = {item["id"]: item for item in (json.loads(line) for line in result.stdout.splitlines())}

            proposed = by_id[4]["result"]["structuredContent"]["memory"]
            self.assertEqual(proposed["status"], "pending")
            self.assertEqual(proposed["consent_basis"], "inferred")

            context = by_id[5]["result"]["structuredContent"]
            self.assertIn("Uses NeoVim for Python editing.", context["prompt"])
            self.assertIn("No sarcasm during incident response.", context["prompt"])
            self.assertNotIn("Kyoto", context["prompt"])

            coding_memories = by_id[6]["result"]["structuredContent"]["memories"]
            self.assertEqual([m["content"] for m in coding_memories], ["Uses NeoVim for Python editing."])
            self.assertEqual(coding_memories[0]["access_count"], 0)

            pending_memories = by_id[7]["result"]["structuredContent"]["memories"]
            self.assertEqual([m["id"] for m in pending_memories], [proposed["id"]])

            uris = {r["uri"] for r in by_id[8]["result"]["resources"]}
            self.assertEqual(
                uris, {"anylover://companion", "anylover://boundaries", "anylover://pending"}
            )

            companion_res = by_id[9]["result"]["contents"][0]
            self.assertEqual(companion_res["mimeType"], "application/json")
            self.assertEqual(json.loads(companion_res["text"])["display_name"], "Any")

            boundaries_res = by_id[10]["result"]["contents"][0]
            self.assertEqual(boundaries_res["mimeType"], "text/markdown")
            self.assertIn("No sarcasm during incident response.", boundaries_res["text"])
            self.assertNotIn("NeoVim", boundaries_res["text"])
            self.assertNotIn("Kyoto", boundaries_res["text"])

            pending_res = by_id[11]["result"]["contents"][0]
            self.assertEqual(pending_res["mimeType"], "application/json")
            self.assertEqual(
                [m["id"] for m in json.loads(pending_res["text"])["memories"]],
                [proposed["id"]],
            )

            missing_res = by_id[12]
            self.assertEqual(missing_res["error"]["code"], -32002)


if __name__ == "__main__":
    unittest.main()

