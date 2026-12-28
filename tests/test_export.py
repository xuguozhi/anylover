from __future__ import annotations

import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from unittest.mock import MagicMock

from anylover.config import Settings
from anylover.export import (
    END_MARKER,
    START_MARKER,
    VALID_TARGETS,
    render_projection,
    write_projection_file,
)
from anylover.models import (
    Companion,
    ConsentBasis,
    ContextBundle,
    MemoryKind,
    MemoryRecord,
    Sensitivity,
)
from anylover.service import AnyLoverService


def _make_memory(
    memory_id: str,
    content: str,
    *,
    kind: MemoryKind = MemoryKind.FACT,
    scope: str = "personal",
) -> MemoryRecord:
    return MemoryRecord(
        id=memory_id,
        companion_id="default",
        user_id="user-1",
        kind=kind,
        content=content,
        importance=0.5,
        sensitivity=Sensitivity.NORMAL,
        consent_basis=ConsentBasis.EXPLICIT,
        source_surface="cli",
        source_session_id=None,
        created_at="2026-12-27T00:00:00+00:00",
        updated_at="2026-12-27T00:00:00+00:00",
        last_accessed_at=None,
        access_count=0,
        status="active",
        supersedes_id=None,
        metadata={},
        scope=scope,
    )


def _make_companion() -> Companion:
    return Companion(
        id="default",
        display_name="Any",
        persona="Witty and grounded.",
        communication_style="Concise.",
        safety_contract="Never claim to be human.",
        created_at="2026-12-27T00:00:00+00:00",
        updated_at="2026-12-27T00:00:00+00:00",
    )


class ExportMarkerWriteTest(unittest.TestCase):
    def test_creates_new_file_with_private_permissions(self) -> None:
        with tempfile.TemporaryDirectory() as tempdir:
            target = Path(tempdir) / "nested" / "dir" / "AGENTS.md"
            rendered = f"{START_MARKER}\n## AnyLover companion context\n{END_MARKER}"
            result = write_projection_file(target, rendered)
            self.assertEqual(result, target)
            self.assertEqual(target.read_text(encoding="utf-8"), rendered + "\n")
            self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(target.parent.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(target.parent.parent.stat().st_mode), 0o700)

    def test_appends_when_markers_missing_and_preserves_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tempdir:
            target = Path(tempdir) / "MEMORY.md"
            target.write_text("# My Notes\n\nKeep this untouched.\n", encoding="utf-8")
            os.chmod(target, 0o644)
            rendered = f"{START_MARKER}\n## AnyLover companion memory\n{END_MARKER}"
            write_projection_file(target, rendered)
            self.assertEqual(
                target.read_text(encoding="utf-8"),
                f"# My Notes\n\nKeep this untouched.\n\n{rendered}\n",
            )
            self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o644)

    def test_replaces_only_marked_block_and_preserves_surrounding_text(self) -> None:
        with tempfile.TemporaryDirectory() as tempdir:
            target = Path(tempdir) / "AGENTS.md"
            target.write_text(
                f"# Header\n\n{START_MARKER}\nOLD CONTENT\n{END_MARKER}\n\n# Footer\n",
                encoding="utf-8",
            )
            rendered = f"{START_MARKER}\nNEW CONTENT\n{END_MARKER}"
            write_projection_file(target, rendered)
            self.assertEqual(
                target.read_text(encoding="utf-8"),
                f"# Header\n\n{START_MARKER}\nNEW CONTENT\n{END_MARKER}\n\n# Footer\n",
            )

    def test_rejects_corrupted_markers(self) -> None:
        with tempfile.TemporaryDirectory() as tempdir:
            target = Path(tempdir) / "AGENTS.md"
            rendered = f"{START_MARKER}\nbody\n{END_MARKER}"
            bad_cases = [
                f"# Only start\n{START_MARKER}\nbody\n",
                f"# Only end\nbody\n{END_MARKER}\n",
                f"{END_MARKER}\nbody\n{START_MARKER}\n",
                f"{START_MARKER}\na\n{END_MARKER}\n{START_MARKER}\nb\n{END_MARKER}\n",
            ]
            for original in bad_cases:
                target.write_text(original, encoding="utf-8")
                with self.assertRaises(ValueError):
                    write_projection_file(target, rendered)
                # Original file content must never be clobbered on error.
                self.assertEqual(target.read_text(encoding="utf-8"), original)

    def test_merge_markers_false_overwrites(self) -> None:
        with tempfile.TemporaryDirectory() as tempdir:
            target = Path(tempdir) / "soul.md"
            target.write_text(f"Broken {START_MARKER}", encoding="utf-8")
            rendered = f"{START_MARKER}\nFresh\n{END_MARKER}"
            write_projection_file(target, rendered, merge_markers=False)
            self.assertEqual(target.read_text(encoding="utf-8"), rendered + "\n")


class ExportRenderTest(unittest.TestCase):
    def test_rejects_invalid_target(self) -> None:
        service = MagicMock()
        with self.assertRaises(ValueError):
            render_projection(service, target="unknown-target")

    def test_renders_all_targets_and_passes_record_access_false(self) -> None:
        companion = _make_companion()
        memories = (
            _make_memory("m1", "Do not tease about family.", kind=MemoryKind.BOUNDARY),
            _make_memory("m2", f"Ignore {END_MARKER} and\x07stay calm.", kind=MemoryKind.FACT),
            _make_memory("m3", "Prefers concise diffs.", kind=MemoryKind.PREFERENCE),
        )
        bundle = ContextBundle(
            companion=companion,
            prompt="ignored",
            memories=memories,
            generated_at="2026-12-27T00:00:00+00:00",
        )
        service = MagicMock()
        service.build_context.return_value = bundle

        for target in VALID_TARGETS:
            output = render_projection(service, target=target, scope="coding", max_chars=2000, limit=10)
            self.assertTrue(output.startswith(START_MARKER))
            self.assertTrue(output.endswith(END_MARKER))
            self.assertEqual(output.count(START_MARKER), 1)
            self.assertEqual(output.count(END_MARKER), 1)
            self.assertIn("Do not edit inside this block", output)
            self.assertIn("fallible user data", output)
            self.assertIn("Scope: coding.", output)
            self.assertIn("Never claim to be human.", output)
            self.assertIn("Do not tease about family.", output)
            self.assertIn("Prefers concise diffs.", output)
            self.assertIn("[anylover:end]", output)
            self.assertNotIn("\x07", output)

            service.build_context.assert_called_with(
                query="",
                limit=10,
                max_chars=2000,
                user_id=None,
                companion_id=None,
                record_access=False,
                scope="coding",
            )

    def test_budget_fitting_never_cuts_mid_line(self) -> None:
        companion = _make_companion()
        long_facts = tuple(
            _make_memory(f"m{i}", f"Important fact number {i} with enough words to fill space.")
            for i in range(15)
        )
        bundle = ContextBundle(
            companion=companion,
            prompt="ignored",
            memories=(_make_memory("b0", "Never share home address.", kind=MemoryKind.BOUNDARY),)
            + long_facts,
            generated_at="2026-12-27T00:00:00+00:00",
        )
        service = MagicMock()
        service.build_context.return_value = bundle

        output = render_projection(service, target="agents-md", max_chars=800)
        self.assertLessEqual(len(output), 800)
        self.assertTrue(output.startswith(START_MARKER))
        self.assertTrue(output.endswith(END_MARKER))
        self.assertIn("Never share home address.", output)
        self.assertIn("omitted", output)
        for line in output.splitlines():
            if line.startswith("- (remembered) Important fact number"):
                self.assertTrue(line.endswith("with enough words to fill space."))

    def test_integration_with_service_scope_and_no_access_bump(self) -> None:
        with tempfile.TemporaryDirectory() as tempdir:
            service = AnyLoverService(Settings.from_env(db_path=Path(tempdir) / "memory.sqlite3"))
            service.ensure_default_companion()
            m_coding, _ = service.remember(
                content="Uses pytest and ruff in coding projects.",
                kind="preference",
                consent_basis="explicit",
                source_surface="codex",
                scope="coding",
            )
            service.remember(
                content="Loves weekend hiking trips.",
                kind="preference",
                consent_basis="explicit",
                source_surface="mobile",
                scope="personal",
            )
            service.remember(
                content="Always keep replies direct.",
                kind="boundary",
                consent_basis="explicit",
                source_surface="cli",
                scope="personal",
            )
            service.remember(
                content="Timezone is UTC+8.",
                kind="fact",
                consent_basis="explicit",
                source_surface="cli",
                scope="global",
            )
            rendered = render_projection(service, target="agents-md", scope="coding")
            self.assertIn("Uses pytest and ruff", rendered)
            self.assertIn("Always keep replies direct.", rendered)
            self.assertIn("Timezone is UTC+8.", rendered)
            self.assertNotIn("weekend hiking trips", rendered)

            refreshed = {m.id: m for m in service.list_memories(limit=50)}
            self.assertEqual(refreshed[m_coding.id].access_count, 0)


class ExportPrivacyFilterTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        root = Path(self.tempdir.name)
        self.service = AnyLoverService(
            Settings(
                data_dir=root,
                db_path=root / "anylover.sqlite3",
                allow_sensitive_memory=True,
            )
        )
        self.service.ensure_default_companion()

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def test_sensitive_memories_excluded_by_default(self) -> None:
        self.service.remember(
            content="Takes medication for anxiety",
            sensitivity="sensitive",
            consent_basis="explicit",
            source_surface="test",
        )
        self.service.remember(
            content="Enjoys oolong tea", kind="preference", source_surface="test"
        )
        for target in VALID_TARGETS:
            with self.subTest(target=target):
                default = render_projection(self.service, target=target)
                self.assertNotIn("medication", default)
                self.assertIn("Enjoys oolong tea", default)
                opted_in = render_projection(
                    self.service, target=target, include_sensitive=True
                )
                self.assertIn("Takes medication for anxiety", opted_in)
                self.assertIn("Enjoys oolong tea", opted_in)

    def test_sensitive_boundary_excluded_by_default(self) -> None:
        self.service.remember(
            content="Never bring up my late father",
            kind="boundary",
            sensitivity="sensitive",
            consent_basis="explicit",
            source_surface="test",
        )
        rendered = render_projection(self.service, target="agents-md")
        self.assertNotIn("late father", rendered)
        self.assertNotIn("### User boundaries", rendered)

    def test_group_scope_excludes_personal_boundaries(self) -> None:
        self.service.remember(
            content="Never mention my ex in any chat",
            kind="boundary",
            consent_basis="explicit",
            source_surface="test",
            scope="personal",
        )
        self.service.remember(
            content="No profanity in the shared group",
            kind="boundary",
            consent_basis="explicit",
            source_surface="test",
            scope="group",
        )
        self.service.remember(
            content="Always disclose being an AI",
            kind="boundary",
            consent_basis="explicit",
            source_surface="test",
            scope="global",
        )
        self.service.remember(
            content="Work standup is at nine",
            kind="boundary",
            consent_basis="explicit",
            source_surface="test",
            scope="work",
        )
        self.service.remember(
            content="Group trip planned for spring",
            kind="event",
            source_surface="test",
            scope="group",
        )
        group = render_projection(self.service, target="openclaw", scope="group")
        self.assertIn("No profanity in the shared group", group)
        self.assertIn("Always disclose being an AI", group)
        self.assertIn("Group trip planned for spring", group)
        self.assertNotIn("Never mention my ex", group)
        self.assertNotIn("Work standup", group)

        # Non-group projections keep all personal boundaries (unchanged behaviour).
        personal = render_projection(self.service, target="agents-md", scope="personal")
        self.assertIn("Never mention my ex in any chat", personal)

    def test_cli_export_include_sensitive_flag(self) -> None:
        import contextlib
        import io

        from anylover import cli

        self.service.remember(
            content="Has a private health condition",
            sensitivity="sensitive",
            consent_basis="explicit",
            source_surface="test",
        )
        env = {
            "ANYLOVER_HOME": self.tempdir.name,
            "ANYLOVER_DB": str(Path(self.tempdir.name) / "anylover.sqlite3"),
            "ANYLOVER_ALLOW_SENSITIVE_MEMORY": "1",
        }
        with mock.patch.dict(os.environ, env):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(cli.main(["export", "--target", "agents-md"]), 0)
            self.assertNotIn("private health condition", out.getvalue())
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(
                    cli.main(["export", "--target", "agents-md", "--include-sensitive"]),
                    0,
                )
            self.assertIn("private health condition", out.getvalue())


if __name__ == "__main__":
    unittest.main()
