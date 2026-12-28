"""SQLite persistence. The database is local and user-owned."""

from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Iterator

from anylover.models import (
    Companion,
    ConsentBasis,
    MemoryKind,
    MemoryRecord,
    Sensitivity,
)


SCHEMA_VERSION = 3

_ACTIVE_DEDUPE_INDEX_SQL = (
    "CREATE UNIQUE INDEX IF NOT EXISTS memories_active_dedupe_idx "
    "ON memories(companion_id, user_id, kind, scope, normalized_content) "
    "WHERE status = 'active'"
)


def utcnow() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


class Database:
    def __init__(self, path: Path):
        self.path = path

    @contextmanager
    def connect(self, *, immediate: bool = False) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 10000")
        try:
            if immediate:
                # Acquire the write lock before the dedupe SELECT so that
                # read-check-insert sequences are serialized across writers.
                connection.execute("BEGIN IMMEDIATE")
            yield connection
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    def initialize(self) -> None:
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with self.connect() as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS schema_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS companions (
                    id TEXT PRIMARY KEY,
                    display_name TEXT NOT NULL,
                    persona TEXT NOT NULL,
                    communication_style TEXT NOT NULL,
                    safety_contract TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS sessions (
                    id TEXT PRIMARY KEY,
                    companion_id TEXT NOT NULL REFERENCES companions(id),
                    user_id TEXT NOT NULL,
                    surface TEXT NOT NULL,
                    external_session_id TEXT,
                    started_at TEXT NOT NULL,
                    ended_at TEXT,
                    metadata_json TEXT NOT NULL DEFAULT '{}'
                );

                CREATE TABLE IF NOT EXISTS memories (
                    id TEXT PRIMARY KEY,
                    companion_id TEXT NOT NULL REFERENCES companions(id),
                    user_id TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    content TEXT NOT NULL,
                    normalized_content TEXT NOT NULL,
                    importance REAL NOT NULL CHECK(importance >= 0 AND importance <= 1),
                    sensitivity TEXT NOT NULL,
                    consent_basis TEXT NOT NULL,
                    source_surface TEXT NOT NULL,
                    source_session_id TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    last_accessed_at TEXT,
                    access_count INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'active',
                    supersedes_id TEXT REFERENCES memories(id),
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    scope TEXT NOT NULL DEFAULT 'personal'
                );

                CREATE INDEX IF NOT EXISTS memories_scope_idx
                ON memories(companion_id, user_id, status, kind, updated_at DESC);

                CREATE TABLE IF NOT EXISTS audit_events (
                    id TEXT PRIMARY KEY,
                    action TEXT NOT NULL,
                    actor TEXT NOT NULL,
                    target_type TEXT NOT NULL,
                    target_id TEXT,
                    created_at TEXT NOT NULL,
                    detail_json TEXT NOT NULL DEFAULT '{}'
                );
                """
            )
            columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(memories)").fetchall()
            }
            if "scope" not in columns:
                connection.execute(
                    "ALTER TABLE memories ADD COLUMN scope TEXT NOT NULL DEFAULT 'personal'"
                )
            connection.execute(
                """
                CREATE INDEX IF NOT EXISTS memories_user_scope_idx
                ON memories(companion_id, user_id, status, scope)
                """
            )
            _migrate_active_dedupe_index(connection)
            connection.execute(
                "INSERT INTO schema_meta(key, value) VALUES('schema_version', ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (str(SCHEMA_VERSION),),
            )
        try:
            self.path.chmod(0o600)
        except OSError:
            pass

    def upsert_companion(
        self,
        *,
        companion_id: str,
        display_name: str,
        persona: str,
        communication_style: str,
        safety_contract: str,
    ) -> Companion:
        now = utcnow()
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO companions(
                    id, display_name, persona, communication_style,
                    safety_contract, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    display_name = excluded.display_name,
                    persona = excluded.persona,
                    communication_style = excluded.communication_style,
                    safety_contract = excluded.safety_contract,
                    updated_at = excluded.updated_at
                """,
                (
                    companion_id,
                    display_name,
                    persona,
                    communication_style,
                    safety_contract,
                    now,
                    now,
                ),
            )
            row = connection.execute(
                "SELECT * FROM companions WHERE id = ?", (companion_id,)
            ).fetchone()
            self._audit(
                connection,
                action="companion.upsert",
                actor="user",
                target_type="companion",
                target_id=companion_id,
            )
        return _companion_from_row(row)

    def get_companion(self, companion_id: str) -> Companion | None:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT * FROM companions WHERE id = ?", (companion_id,)
            ).fetchone()
        return _companion_from_row(row) if row else None

    def start_session(
        self,
        *,
        companion_id: str,
        user_id: str,
        surface: str,
        external_session_id: str | None,
        metadata: dict[str, Any] | None = None,
    ) -> str:
        session_id = str(uuid.uuid4())
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO sessions(
                    id, companion_id, user_id, surface, external_session_id,
                    started_at, metadata_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id,
                    companion_id,
                    user_id,
                    surface,
                    external_session_id,
                    utcnow(),
                    json.dumps(metadata or {}, ensure_ascii=False, sort_keys=True),
                ),
            )
            self._audit(
                connection,
                action="session.start",
                actor=surface,
                target_type="session",
                target_id=session_id,
            )
        return session_id

    def create_memory(
        self,
        *,
        companion_id: str,
        user_id: str,
        kind: MemoryKind,
        content: str,
        normalized_content: str,
        importance: float,
        sensitivity: Sensitivity,
        consent_basis: ConsentBasis,
        source_surface: str,
        source_session_id: str | None,
        supersedes_id: str | None,
        metadata: dict[str, Any] | None,
        scope: str = "personal",
        status: str = "active",
    ) -> tuple[MemoryRecord, bool]:
        if status not in {"active", "pending"}:
            raise ValueError(f"unsupported initial memory status: {status!r}")
        kwargs = dict(
            companion_id=companion_id,
            user_id=user_id,
            kind=kind,
            content=content,
            normalized_content=normalized_content,
            importance=importance,
            sensitivity=sensitivity,
            consent_basis=consent_basis,
            source_surface=source_surface,
            source_session_id=source_session_id,
            supersedes_id=supersedes_id,
            metadata=metadata,
            scope=scope,
            status=status,
        )
        try:
            return self._create_memory_once(**kwargs)
        except sqlite3.IntegrityError:
            # BEGIN IMMEDIATE serializes writers, so this only happens if another
            # process bypassed the lock (or an older writer is still running).
            # Re-run once: the dedupe SELECT now sees the winning active row.
            if status != "active":
                raise
            return self._create_memory_once(**kwargs)

    def _create_memory_once(
        self,
        *,
        companion_id: str,
        user_id: str,
        kind: MemoryKind,
        content: str,
        normalized_content: str,
        importance: float,
        sensitivity: Sensitivity,
        consent_basis: ConsentBasis,
        source_surface: str,
        source_session_id: str | None,
        supersedes_id: str | None,
        metadata: dict[str, Any] | None,
        scope: str,
        status: str,
    ) -> tuple[MemoryRecord, bool]:
        memory_id = str(uuid.uuid4())
        now = utcnow()
        with self.connect(immediate=True) as connection:
            if status == "active":
                existing = connection.execute(
                    """
                    SELECT * FROM memories
                    WHERE companion_id = ? AND user_id = ? AND kind = ? AND scope = ?
                      AND normalized_content = ? AND status = 'active'
                    """,
                    (companion_id, user_id, kind.value, scope, normalized_content),
                ).fetchone()
                if existing:
                    superseded = None
                    if supersedes_id and supersedes_id != existing["supersedes_id"]:
                        # A dedupe hit must still honour an explicit correction;
                        # retries of an already-applied supersede are a no-op.
                        _validate_supersedes(
                            connection,
                            supersedes_id=supersedes_id,
                            companion_id=companion_id,
                            user_id=user_id,
                            exclude_id=existing["id"],
                        )
                        _mark_superseded(
                            connection,
                            memory_id=supersedes_id,
                            companion_id=companion_id,
                            user_id=user_id,
                            now=now,
                        )
                        superseded = supersedes_id
                    connection.execute(
                        """
                        UPDATE memories
                        SET importance = MAX(importance, ?), updated_at = ?,
                            source_surface = ?, source_session_id = COALESCE(?, source_session_id),
                            supersedes_id = COALESCE(supersedes_id, ?)
                        WHERE id = ?
                        """,
                        (
                            importance,
                            now,
                            source_surface,
                            source_session_id,
                            superseded,
                            existing["id"],
                        ),
                    )
                    row = connection.execute(
                        "SELECT * FROM memories WHERE id = ?", (existing["id"],)
                    ).fetchone()
                    detail: dict[str, Any] = {"scope": scope}
                    if superseded:
                        detail["superseded_id"] = superseded
                    self._audit(
                        connection,
                        action="memory.deduplicate",
                        actor=source_surface,
                        target_type="memory",
                        target_id=existing["id"],
                        detail=detail,
                    )
                    return _memory_from_row(row), True
            else:
                existing = connection.execute(
                    """
                    SELECT * FROM memories
                    WHERE companion_id = ? AND user_id = ? AND kind = ? AND scope = ?
                      AND normalized_content = ? AND status IN ('active', 'pending')
                    ORDER BY CASE status WHEN 'active' THEN 0 ELSE 1 END
                    LIMIT 1
                    """,
                    (companion_id, user_id, kind.value, scope, normalized_content),
                ).fetchone()
                if existing:
                    if existing["status"] == "pending":
                        if supersedes_id and supersedes_id != existing["supersedes_id"]:
                            _validate_supersedes(
                                connection,
                                supersedes_id=supersedes_id,
                                companion_id=companion_id,
                                user_id=user_id,
                                exclude_id=existing["id"],
                            )
                        connection.execute(
                            """
                            UPDATE memories
                            SET importance = MAX(importance, ?), updated_at = ?,
                                source_surface = ?, source_session_id = COALESCE(?, source_session_id),
                                supersedes_id = COALESCE(supersedes_id, ?)
                            WHERE id = ?
                            """,
                            (
                                importance,
                                now,
                                source_surface,
                                source_session_id,
                                supersedes_id,
                                existing["id"],
                            ),
                        )
                        existing = connection.execute(
                            "SELECT * FROM memories WHERE id = ?", (existing["id"],)
                        ).fetchone()
                    self._audit(
                        connection,
                        action="memory.deduplicate",
                        actor=source_surface,
                        target_type="memory",
                        target_id=existing["id"],
                        detail={
                            "status": existing["status"],
                            "proposed": True,
                            "scope": scope,
                        },
                    )
                    return _memory_from_row(existing), True

            if supersedes_id:
                _validate_supersedes(
                    connection,
                    supersedes_id=supersedes_id,
                    companion_id=companion_id,
                    user_id=user_id,
                )
                if status == "active":
                    _mark_superseded(
                        connection,
                        memory_id=supersedes_id,
                        companion_id=companion_id,
                        user_id=user_id,
                        now=now,
                    )
            connection.execute(
                """
                INSERT INTO memories(
                    id, companion_id, user_id, kind, content, normalized_content,
                    importance, sensitivity, consent_basis, source_surface,
                    source_session_id, created_at, updated_at, status,
                    supersedes_id, metadata_json, scope
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    memory_id,
                    companion_id,
                    user_id,
                    kind.value,
                    content,
                    normalized_content,
                    importance,
                    sensitivity.value,
                    consent_basis.value,
                    source_surface,
                    source_session_id,
                    now,
                    now,
                    status,
                    supersedes_id,
                    json.dumps(metadata or {}, ensure_ascii=False, sort_keys=True),
                    scope,
                ),
            )
            row = connection.execute(
                "SELECT * FROM memories WHERE id = ?", (memory_id,)
            ).fetchone()
            self._audit(
                connection,
                action="memory.create" if status == "active" else "memory.propose",
                actor=source_surface,
                target_type="memory",
                target_id=memory_id,
                detail={
                    "kind": kind.value,
                    "consent_basis": consent_basis.value,
                    "scope": scope,
                },
            )
        return _memory_from_row(row), False

    def list_memories(
        self,
        *,
        companion_id: str,
        user_id: str,
        limit: int = 100,
        include_deleted: bool = False,
        scope: str | None = None,
    ) -> list[MemoryRecord]:
        status_clause = "" if include_deleted else "AND status = 'active'"
        params: list[Any] = [companion_id, user_id]
        scope_clause = ""
        if scope is not None:
            scope_clause = "AND scope IN (?, 'global')"
            params.append(scope)
        params.append(limit)
        with self.connect() as connection:
            rows = connection.execute(
                f"""
                SELECT * FROM memories
                WHERE companion_id = ? AND user_id = ? {status_clause} {scope_clause}
                ORDER BY updated_at DESC LIMIT ?
                """,
                params,
            ).fetchall()
        return [_memory_from_row(row) for row in rows]

    def list_memories_for_context(
        self,
        *,
        companion_id: str,
        user_id: str,
        scope: str | None = None,
    ) -> list[MemoryRecord]:
        with self.connect() as connection:
            boundary_rows = connection.execute(
                """
                SELECT * FROM memories
                WHERE companion_id = ? AND user_id = ?
                  AND status = 'active' AND kind = ?
                ORDER BY updated_at DESC
                """,
                (companion_id, user_id, MemoryKind.BOUNDARY.value),
            ).fetchall()
            if scope is None:
                other_rows = connection.execute(
                    """
                    SELECT * FROM memories
                    WHERE companion_id = ? AND user_id = ?
                      AND status = 'active' AND kind != ?
                    ORDER BY updated_at DESC
                    """,
                    (companion_id, user_id, MemoryKind.BOUNDARY.value),
                ).fetchall()
            else:
                other_rows = connection.execute(
                    """
                    SELECT * FROM memories
                    WHERE companion_id = ? AND user_id = ?
                      AND status = 'active' AND kind != ?
                      AND scope IN (?, 'global')
                    ORDER BY updated_at DESC
                    """,
                    (companion_id, user_id, MemoryKind.BOUNDARY.value, scope),
                ).fetchall()
        return [_memory_from_row(row) for row in boundary_rows] + [
            _memory_from_row(row) for row in other_rows
        ]

    def list_pending(
        self,
        *,
        companion_id: str,
        user_id: str,
        limit: int = 100,
    ) -> list[MemoryRecord]:
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM memories
                WHERE companion_id = ? AND user_id = ? AND status = 'pending'
                ORDER BY created_at DESC LIMIT ?
                """,
                (companion_id, user_id, limit),
            ).fetchall()
        return [_memory_from_row(row) for row in rows]

    def approve_memory(
        self,
        *,
        memory_id: str,
        companion_id: str,
        user_id: str,
        actor: str,
        consent_basis: ConsentBasis,
        policy_validator: Any = None,
    ) -> MemoryRecord:
        now = utcnow()
        with self.connect(immediate=True) as connection:
            row = connection.execute(
                """
                SELECT * FROM memories
                WHERE id = ? AND companion_id = ? AND user_id = ?
                """,
                (memory_id, companion_id, user_id),
            ).fetchone()
            if not row:
                raise ValueError(f"pending memory not found: {memory_id}")
            if row["status"] != "pending":
                raise ValueError(
                    f"memory is not pending: {memory_id} (status={row['status']!r})"
                )
            kind = MemoryKind(row["kind"])
            sensitivity = Sensitivity(row["sensitivity"])
            if policy_validator is not None:
                policy_validator(kind, sensitivity, consent_basis, row["content"])

            existing = connection.execute(
                """
                SELECT * FROM memories
                WHERE companion_id = ? AND user_id = ? AND kind = ? AND scope = ?
                  AND normalized_content = ? AND status = 'active'
                """,
                (
                    companion_id,
                    user_id,
                    row["kind"],
                    row["scope"],
                    row["normalized_content"],
                ),
            ).fetchone()
            supersedes_id = row["supersedes_id"]
            if supersedes_id and (existing is None or supersedes_id != existing["id"]):
                superseded_row = connection.execute(
                    """
                    SELECT id FROM memories
                    WHERE id = ? AND companion_id = ? AND user_id = ?
                      AND status = 'active'
                    """,
                    (supersedes_id, companion_id, user_id),
                ).fetchone()
                if superseded_row:
                    _mark_superseded(
                        connection,
                        memory_id=supersedes_id,
                        companion_id=companion_id,
                        user_id=user_id,
                        now=now,
                    )
            if existing:
                connection.execute(
                    """
                    UPDATE memories
                    SET status = 'superseded', updated_at = ?
                    WHERE id = ? AND companion_id = ? AND user_id = ?
                    """,
                    (now, memory_id, companion_id, user_id),
                )
                self._audit(
                    connection,
                    action="memory.approve",
                    actor=actor,
                    target_type="memory",
                    target_id=memory_id,
                    detail={"deduplicated": True, "active_id": existing["id"]},
                )
                refreshed = connection.execute(
                    "SELECT * FROM memories WHERE id = ?", (existing["id"],)
                ).fetchone()
                return _memory_from_row(refreshed)

            connection.execute(
                """
                UPDATE memories
                SET status = 'active', consent_basis = ?, updated_at = ?
                WHERE id = ? AND companion_id = ? AND user_id = ?
                  AND status = 'pending'
                """,
                (consent_basis.value, now, memory_id, companion_id, user_id),
            )
            updated = connection.execute(
                "SELECT * FROM memories WHERE id = ?", (memory_id,)
            ).fetchone()
            self._audit(
                connection,
                action="memory.approve",
                actor=actor,
                target_type="memory",
                target_id=memory_id,
                detail={
                    "kind": row["kind"],
                    "consent_basis": consent_basis.value,
                    "scope": row["scope"],
                },
            )
        return _memory_from_row(updated)

    def reject_memory(
        self,
        *,
        memory_id: str,
        companion_id: str,
        user_id: str,
        actor: str,
    ) -> bool:
        now = utcnow()
        with self.connect() as connection:
            cursor = connection.execute(
                """
                UPDATE memories
                SET status = 'deleted', content = '[rejected by user]',
                    normalized_content = ?, metadata_json = '{}', updated_at = ?
                WHERE id = ? AND companion_id = ? AND user_id = ?
                  AND status = 'pending'
                """,
                (f"rejected:{memory_id}", now, memory_id, companion_id, user_id),
            )
            changed = cursor.rowcount > 0
            if changed:
                self._audit(
                    connection,
                    action="memory.reject",
                    actor=actor,
                    target_type="memory",
                    target_id=memory_id,
                )
        return changed

    def forget_memory(
        self,
        *,
        memory_id: str,
        companion_id: str,
        user_id: str,
        actor: str,
    ) -> bool:
        now = utcnow()
        with self.connect() as connection:
            cursor = connection.execute(
                """
                UPDATE memories
                SET status = 'deleted', content = '[deleted by user]',
                    normalized_content = ?, metadata_json = '{}', updated_at = ?
                WHERE id = ? AND companion_id = ? AND user_id = ?
                  AND status != 'deleted'
                """,
                (f"deleted:{memory_id}", now, memory_id, companion_id, user_id),
            )
            changed = cursor.rowcount > 0
            if changed:
                self._audit(
                    connection,
                    action="memory.delete",
                    actor=actor,
                    target_type="memory",
                    target_id=memory_id,
                )
        return changed

    def mark_accessed(self, memory_ids: list[str]) -> None:
        if not memory_ids:
            return
        placeholders = ",".join("?" for _ in memory_ids)
        with self.connect() as connection:
            connection.execute(
                f"""
                UPDATE memories
                SET last_accessed_at = ?, access_count = access_count + 1
                WHERE id IN ({placeholders})
                """,
                (utcnow(), *memory_ids),
            )

    @staticmethod
    def _audit(
        connection: sqlite3.Connection,
        *,
        action: str,
        actor: str,
        target_type: str,
        target_id: str | None,
        detail: dict[str, Any] | None = None,
    ) -> None:
        connection.execute(
            """
            INSERT INTO audit_events(
                id, action, actor, target_type, target_id, created_at, detail_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(uuid.uuid4()),
                action,
                actor,
                target_type,
                target_id,
                utcnow(),
                json.dumps(detail or {}, ensure_ascii=False, sort_keys=True),
            ),
        )


def _companion_from_row(row: sqlite3.Row) -> Companion:
    return Companion(
        id=row["id"],
        display_name=row["display_name"],
        persona=row["persona"],
        communication_style=row["communication_style"],
        safety_contract=row["safety_contract"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _memory_from_row(row: sqlite3.Row) -> MemoryRecord:
    return MemoryRecord(
        id=row["id"],
        companion_id=row["companion_id"],
        user_id=row["user_id"],
        kind=MemoryKind(row["kind"]),
        content=row["content"],
        importance=float(row["importance"]),
        sensitivity=Sensitivity(row["sensitivity"]),
        consent_basis=ConsentBasis(row["consent_basis"]),
        source_surface=row["source_surface"],
        source_session_id=row["source_session_id"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        last_accessed_at=row["last_accessed_at"],
        access_count=int(row["access_count"]),
        status=row["status"],
        supersedes_id=row["supersedes_id"],
        metadata=json.loads(row["metadata_json"] or "{}"),
        scope=row["scope"],
    )


def _migrate_active_dedupe_index(connection: sqlite3.Connection) -> None:
    """Ensure the active dedupe index includes ``scope`` (schema v3).

    v1/v2 databases created the index without ``scope``, which made the same
    text in two scopes collapse into one record. Adding a column only relaxes
    uniqueness, so dropping and recreating the index can never fail on
    existing rows. Idempotent: a v3 index is left untouched.
    """
    row = connection.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'index' AND name = 'memories_active_dedupe_idx'"
    ).fetchone()
    if row is not None:
        columns = connection.execute(
            "PRAGMA index_info(memories_active_dedupe_idx)"
        ).fetchall()
        if "scope" in {column["name"] for column in columns}:
            return
        connection.execute("DROP INDEX memories_active_dedupe_idx")
    connection.execute(_ACTIVE_DEDUPE_INDEX_SQL)


def _validate_supersedes(
    connection: sqlite3.Connection,
    *,
    supersedes_id: str,
    companion_id: str,
    user_id: str,
    exclude_id: str | None = None,
) -> None:
    if exclude_id is not None and supersedes_id == exclude_id:
        raise ValueError("supersedes_id must not reference the memory being stored")
    superseded_row = connection.execute(
        """
        SELECT id, status FROM memories
        WHERE id = ? AND companion_id = ? AND user_id = ?
        """,
        (supersedes_id, companion_id, user_id),
    ).fetchone()
    if not superseded_row:
        raise ValueError(
            f"supersedes_id not found for this companion/user: {supersedes_id}"
        )
    if superseded_row["status"] != "active":
        raise ValueError(
            "supersedes_id must reference an active memory, "
            f"got status={superseded_row['status']!r}"
        )


def _mark_superseded(
    connection: sqlite3.Connection,
    *,
    memory_id: str,
    companion_id: str,
    user_id: str,
    now: str,
) -> None:
    connection.execute(
        "UPDATE memories SET status = 'superseded', updated_at = ? "
        "WHERE id = ? AND companion_id = ? AND user_id = ? AND status = 'active'",
        (now, memory_id, companion_id, user_id),
    )
