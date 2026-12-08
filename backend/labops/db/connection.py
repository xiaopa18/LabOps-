from __future__ import annotations

import asyncio
import json
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator

import aiosqlite

SCHEMA_SQL = """
PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;
PRAGMA foreign_keys = ON;
PRAGMA busy_timeout = 5000;

CREATE TABLE IF NOT EXISTS workspaces (
    id          TEXT PRIMARY KEY,
    name        TEXT NOT NULL UNIQUE COLLATE NOCASE,
    tags_json   TEXT NOT NULL,
    is_active   INTEGER NOT NULL DEFAULT 0,
    updated_at  INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS algorithms (
    id              TEXT PRIMARY KEY,
    name            TEXT NOT NULL,
    description     TEXT NOT NULL DEFAULT '',
    lang            TEXT NOT NULL CHECK (lang IN ('C++', 'Python')),
    tags_json       TEXT NOT NULL DEFAULT '[]',
    rel_path        TEXT NOT NULL,
    build_cmd       TEXT NOT NULL DEFAULT '',
    launch_template TEXT NOT NULL,
    updated_at      INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS algorithm_versions (
    algo_id         TEXT NOT NULL REFERENCES algorithms(id) ON DELETE CASCADE,
    version_id      TEXT NOT NULL COLLATE NOCASE,
    parent_id       TEXT,
    date_label      TEXT NOT NULL DEFAULT '',
    is_auto         INTEGER NOT NULL DEFAULT 0,
    commit_summary  TEXT NOT NULL,
    commit_body     TEXT NOT NULL,
    source_folder   TEXT,
    source_revision TEXT,
    tree_revision   TEXT NOT NULL,
    diff_patch_rel  TEXT,
    created_at      INTEGER NOT NULL,
    PRIMARY KEY (algo_id, version_id)
);
CREATE INDEX IF NOT EXISTS idx_versions_parent ON algorithm_versions(algo_id, parent_id);

CREATE TABLE IF NOT EXISTS dismissed_drafts (
    draft_key       TEXT PRIMARY KEY,
    revision        TEXT NOT NULL,
    dismissed_at    INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS datasets (
    id                TEXT PRIMARY KEY,
    name              TEXT NOT NULL UNIQUE COLLATE NOCASE,
    data_type         TEXT NOT NULL,
    size_label        TEXT NOT NULL,
    description       TEXT NOT NULL,
    tree_spec         TEXT NOT NULL,
    loading_guide     TEXT NOT NULL,
    tags_json         TEXT NOT NULL DEFAULT '[]',
    server_paths_json TEXT NOT NULL DEFAULT '{}',
    updated_at        INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS servers (
    alias               TEXT PRIMARY KEY COLLATE NOCASE,
    title               TEXT NOT NULL DEFAULT '',
    host_cmd            TEXT NOT NULL DEFAULT '',
    online              INTEGER NOT NULL DEFAULT 0,
    is_mock             INTEGER NOT NULL DEFAULT 0,
    probe_interval_sec  INTEGER NOT NULL DEFAULT 30 CHECK (probe_interval_sec >= 5),
    cpu_threshold_pct   REAL NOT NULL DEFAULT 25.0,
    gpu_threshold_pct   REAL NOT NULL DEFAULT 10.0,
    topology_json       TEXT NOT NULL DEFAULT '{}',
    last_probe_at       INTEGER,
    last_error          TEXT,
    created_at          INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS device_benchmarks (
    server_alias TEXT NOT NULL REFERENCES servers(alias) ON DELETE CASCADE,
    device_kind  TEXT NOT NULL CHECK (device_kind IN ('numa', 'gpu', 'disk')),
    device_id    TEXT NOT NULL,
    metrics_json TEXT NOT NULL,
    tested_at    INTEGER NOT NULL,
    time_label   TEXT NOT NULL,
    PRIMARY KEY (server_alias, device_kind, device_id)
);

CREATE TABLE IF NOT EXISTS pair_benchmarks (
    server_alias TEXT NOT NULL REFERENCES servers(alias) ON DELETE CASCADE,
    matrix_kind  TEXT NOT NULL CHECK (matrix_kind IN ('gpu', 'numa')),
    source_id    INTEGER NOT NULL,
    target_id    INTEGER NOT NULL,
    metrics_json TEXT NOT NULL,
    tested_at    INTEGER NOT NULL,
    time_label   TEXT NOT NULL,
    PRIMARY KEY (server_alias, matrix_kind, source_id, target_id)
);

CREATE TABLE IF NOT EXISTS runs (
    seq                 INTEGER PRIMARY KEY AUTOINCREMENT,
    id                  TEXT NOT NULL UNIQUE,
    algo_id             TEXT NOT NULL REFERENCES algorithms(id),
    version_id          TEXT NOT NULL,
    dataset_id          TEXT NOT NULL REFERENCES datasets(id),
    dataset_name        TEXT NOT NULL,
    dataset_server_path TEXT NOT NULL,
    target_server       TEXT NOT NULL REFERENCES servers(alias),
    executed_server     TEXT,
    state               TEXT NOT NULL CHECK (state IN ('排队中', '运行中', '已完成', '失败', '已取消')),
    is_auto             INTEGER NOT NULL DEFAULT 0,
    timeout_min         INTEGER,
    req_gpu_count       INTEGER NOT NULL DEFAULT 0,
    req_numa_count      INTEGER NOT NULL DEFAULT 0,
    req_numa_ids_json   TEXT,
    allow_numa_ids_json TEXT,
    allow_gpu_ids_json  TEXT,
    bound_numa_ids_json TEXT NOT NULL DEFAULT '[]',
    bound_gpu_ids_json  TEXT NOT NULL DEFAULT '[]',
    binding_label       TEXT NOT NULL DEFAULT '',
    config_json         TEXT NOT NULL,
    tmux_session        TEXT,
    remote_run_dir      TEXT,
    output_path         TEXT NOT NULL,
    metrics_json        TEXT,
    artifacts_json      TEXT,
    exit_code           INTEGER,
    elapsed_sec         REAL,
    elapsed_label       TEXT NOT NULL DEFAULT '',
    date_label          TEXT NOT NULL DEFAULT '',
    error_tail          TEXT,
    build_log           TEXT,
    cancel_requested    INTEGER NOT NULL DEFAULT 0,
    stop_reason         TEXT,
    created_at          INTEGER NOT NULL,
    started_at          INTEGER,
    finished_at         INTEGER
);
CREATE INDEX IF NOT EXISTS idx_runs_queue ON runs(target_server, state, seq);

CREATE TABLE IF NOT EXISTS system_kv (
    key         TEXT PRIMARY KEY,
    value_json  TEXT NOT NULL,
    updated_at  INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS mode_config (
    singleton_id         INTEGER PRIMARY KEY CHECK (singleton_id = 1),
    active               INTEGER NOT NULL DEFAULT 0,
    max_submissions      INTEGER NOT NULL DEFAULT 3,
    submitted_count      INTEGER NOT NULL DEFAULT 0,
    timeout_min          INTEGER NOT NULL DEFAULT 30,
    allowed_servers_json TEXT NOT NULL DEFAULT '[]',
    allowed_numa_json    TEXT NOT NULL DEFAULT '[]',
    allowed_gpu_json     TEXT NOT NULL DEFAULT '[]',
    last_notice          TEXT NOT NULL DEFAULT '',
    updated_at           INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS mode_audit_logs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    event_type  TEXT NOT NULL,
    detail      TEXT NOT NULL,
    related_run TEXT,
    created_at  INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS reports (
    rel_path     TEXT PRIMARY KEY,
    name         TEXT NOT NULL,
    tags_json    TEXT NOT NULL DEFAULT '[]',
    summary      TEXT NOT NULL DEFAULT '',
    body_md      TEXT NOT NULL DEFAULT '',
    run_ids_json TEXT NOT NULL DEFAULT '[]',
    date_label   TEXT NOT NULL DEFAULT '',
    mtime_ms     INTEGER NOT NULL,
    updated_at   INTEGER NOT NULL
);
"""


class Database:
    """SQLite 单连接串行写 + WAL 异步访问封装。"""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self._conn: aiosqlite.Connection | None = None
        self._write_lock = asyncio.Lock()

    async def connect(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(str(self.db_path))
        self._conn.row_factory = aiosqlite.Row
        await self._conn.executescript(SCHEMA_SQL)
        async with self._conn.execute("PRAGMA table_info(runs)") as cur:
            existing_cols = {str(r["name"]) for r in await cur.fetchall()}
        if "cancel_requested" not in existing_cols:
            await self._conn.execute("ALTER TABLE runs ADD COLUMN cancel_requested INTEGER NOT NULL DEFAULT 0")
        if "stop_reason" not in existing_cols:
            await self._conn.execute("ALTER TABLE runs ADD COLUMN stop_reason TEXT")
        now = int(time.time() * 1000)
        await self._conn.execute(
            """
            INSERT OR IGNORE INTO mode_config
            (singleton_id, active, max_submissions, submitted_count, timeout_min,
             allowed_servers_json, allowed_numa_json, allowed_gpu_json, last_notice, updated_at)
            VALUES (1, 0, 3, 0, 30, '[]', '[]', '[]', '', ?)
            """,
            (now,),
        )
        await self._conn.commit()

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    @property
    def conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("Database connection is not initialized.")
        return self._conn

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[aiosqlite.Connection]:
        async with self._write_lock:
            try:
                yield self.conn
                await self.conn.commit()
            except Exception:
                await self.conn.rollback()
                raise

    async def fetch_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        async with self.conn.execute(sql, params) as cur:
            rows = await cur.fetchall()
            return [dict(row) for row in rows]

    async def fetch_one(self, sql: str, params: tuple[Any, ...] = ()) -> dict[str, Any] | None:
        async with self.conn.execute(sql, params) as cur:
            row = await cur.fetchone()
            return dict(row) if row is not None else None

    async def get_kv(self, key: str, default: Any = None) -> Any:
        row = await self.fetch_one("SELECT value_json FROM system_kv WHERE key = ?", (key,))
        if row is None:
            return default
        return json.loads(row["value_json"])

    async def set_kv(self, key: str, value: Any) -> None:
        now = int(time.time() * 1000)
        payload = json.dumps(value, ensure_ascii=False)
        async with self.transaction() as conn:
            await conn.execute(
                """
                INSERT INTO system_kv (key, value_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json, updated_at = excluded.updated_at
                """,
                (key, payload, now),
            )
