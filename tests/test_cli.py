from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class PortableCLITest(unittest.TestCase):
    def test_cross_surface_memory_flow_without_mcp(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            env = {
                **os.environ,
                "ANYLOVER_HOME": directory,
                "ANYLOVER_DB": str(Path(directory) / "memory.sqlite3"),
                "PYTHONPATH": str(ROOT / "src"),
                "ANYLOVER_USER_ID": "portable-test",
                "ANYLOVER_COMPANION_ID": "default",
            }

            def cli(*args: str) -> dict:
                result = subprocess.run(
                    [sys.executable, "-m", "anylover", *args],
                    env=env,
                    cwd=directory,
                    capture_output=True,
                    text=True,
                    check=True,
                )
                return json.loads(result.stdout)

            # The portable Skill must work outside the source checkout and
            # retain the actual agent surface through a shared CLI database.
            cli("init", "--name", "Portable Any", "--persona", "Keep this persona")
            session = cli("session", "--surface", "cursor", "--external-id", "test-1")
            saved = cli(
                "remember", "--kind", "preference", "--consent", "explicit",
                "--surface", "cursor", "--session-id", session["session_id"],
                "--", "I prefer short explanations; keep $HOME and `quotes` literal.",
            )["memory"]
            context = cli("context", "--query", "short explanations", "--json")
            self.assertEqual(context["companion"]["display_name"], "Portable Any")
            self.assertEqual(context["memories"][0]["source_surface"], "cursor")
            self.assertEqual(context["memories"][0]["content"], saved["content"])

            replacement = cli(
                "remember", "--kind", "preference", "--consent", "explicit",
                "--surface", "windsurf", "--supersedes", saved["id"],
                "--", "I now prefer detailed explanations.",
            )["memory"]
            self.assertEqual(cli("list", "--json")["memories"][0]["id"], replacement["id"])
            cli("forget", replacement["id"], "--confirm", "DELETE")
            self.assertEqual(cli("list", "--json")["memories"], [])
            self.assertEqual(cli("companion")["persona"], "Keep this persona")

    def test_scope_queue_and_export_commands(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            env = {
                **os.environ,
                "ANYLOVER_HOME": directory,
                "ANYLOVER_DB": str(Path(directory) / "memory.sqlite3"),
                "PYTHONPATH": str(ROOT / "src"),
                "ANYLOVER_USER_ID": "cli-test",
                "ANYLOVER_COMPANION_ID": "default",
            }

            def cli_raw(*args: str) -> str:
                result = subprocess.run(
                    [sys.executable, "-m", "anylover", *args],
                    env=env,
                    cwd=directory,
                    capture_output=True,
                    text=True,
                    check=True,
                )
                return result.stdout

            def cli_json(*args: str) -> dict:
                return json.loads(cli_raw(*args))

            cli_json("init", "--name", "Scoped Any")
            cli_json(
                "remember", "--kind", "preference", "--scope", "coding",
                "--", "Uses black formatting.",
            )
            cli_json(
                "remember", "--kind", "preference", "--scope", "personal",
                "--", "Drinks jasmine tea.",
            )
            cli_json(
                "remember", "--kind", "boundary", "--scope", "personal",
                "--", "Do not invent deadlines.",
            )

            coding_list = cli_json("list", "--scope", "coding", "--json")["memories"]
            self.assertEqual(
                {m["content"] for m in coding_list},
                {"Uses black formatting."},
            )
            coding_ctx = cli_json("context", "--scope", "coding", "--json")["prompt"]
            self.assertIn("Uses black formatting.", coding_ctx)
            self.assertIn("Do not invent deadlines.", coding_ctx)
            self.assertNotIn("jasmine tea", coding_ctx)

            # Staging queue: propose -> pending -> approve / reject
            p1 = cli_json(
                "propose", "--kind", "fact", "--scope", "coding",
                "--surface", "claude-code", "--", "Repo uses Python 3.12.",
            )["memory"]
            p2 = cli_json(
                "propose", "--kind", "fact", "--scope", "personal",
                "--surface", "mobile", "--", "Maybe wants a dog.",
            )["memory"]
            self.assertEqual(p1["status"], "pending")
            self.assertEqual(p1["consent_basis"], "inferred")

            pending_list = cli_json("pending", "--json")["memories"]
            self.assertEqual({m["id"] for m in pending_list}, {p1["id"], p2["id"]})
            pending_tsv = cli_raw("pending")
            self.assertIn(p1["id"], pending_tsv)
            self.assertIn("inferred", pending_tsv)

            approved = cli_json("approve", p1["id"], "--consent-basis", "explicit", "--actor", "tester")["memory"]
            self.assertEqual(approved["status"], "active")
            rejected = cli_json("reject", p2["id"], "--actor", "tester")
            self.assertTrue(rejected["rejected"])
            self.assertEqual(cli_json("pending", "--json")["memories"], [])

            # Export to stdout
            stdout_md = cli_raw("export", "--target", "agents-md", "--scope", "coding", "--max-chars", "2500", "--limit", "10")
            self.assertIn("<!-- anylover:start -->", stdout_md)
            self.assertIn("<!-- anylover:end -->", stdout_md)
            self.assertIn("Repo uses Python 3.12.", stdout_md)
            self.assertNotIn("jasmine tea", stdout_md)

            # Export to file preserves surrounding content
            out_path = Path(directory) / "AGENTS.md"
            out_path.write_text("# User Rules\n\nAlways write tests.\n", encoding="utf-8")
            cli_raw("export", "--target", "agents-md", "--scope", "coding", "--output", str(out_path))
            merged = out_path.read_text(encoding="utf-8")
            self.assertTrue(merged.startswith("# User Rules\n\nAlways write tests.\n\n<!-- anylover:start -->"))
            self.assertIn("Uses black formatting.", merged)
            self.assertNotIn("jasmine tea", merged)


if __name__ == "__main__":
    unittest.main()
