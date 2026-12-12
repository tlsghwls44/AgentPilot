"""Local registry. Every CLI operation owns one short transaction."""

import os
import sqlite3
import stat
from contextlib import closing, contextmanager
from pathlib import Path

from agentpilot.paths import data_root
from agentpilot.profiles import restricted

SCHEMA_VERSION = 7
APP_ID = 0x41504C54
COMPANY_APP_ID = 0x4150434F


def _application_id() -> int:
    return COMPANY_APP_ID if restricted() else APP_ID


def local_path(path: Path) -> Path:
    path = path.absolute()
    if os.name == "nt":
        from ctypes import windll

        if path.drive.startswith("\\\\") or windll.kernel32.GetDriveTypeW(path.anchor) != 3:
            raise ValueError("Use a local fixed drive")
    for part in [*reversed(path.parents), path]:
        try:
            info = part.lstat()
        except FileNotFoundError:
            continue
        if getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError("Reparse points are not allowed")
        if stat.S_ISLNK(info.st_mode):
            raise ValueError("Symbolic links are not allowed")
    return path.resolve()


def has_git_marker(directory: Path) -> bool:
    # Inspect the directory entry only, never follow a .git link to another volume.
    try:
        (directory / ".git").lstat()
    except FileNotFoundError:
        return False
    return True


def database_path() -> Path:
    db = local_path(data_root() / "data" / "agentpilot.db")
    for parent in db.parents:
        if has_git_marker(parent):
            raise ValueError("Storage must be outside Git repositories")
    for suffix in ("", "-journal", "-wal", "-shm"):
        file = local_path(db.with_name(db.name + suffix))
        if file.exists() and (not file.is_file() or file.stat().st_nlink > 1):
            raise ValueError("Unsafe database file")
    return db


def migrate(conn: sqlite3.Connection) -> None:
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    owner = conn.execute("PRAGMA application_id").fetchone()[0]
    if version > SCHEMA_VERSION:
        raise ValueError("Database requires a newer AgentPilot")
    if version == 0:
        if owner or conn.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone():
            raise ValueError("Unrecognized database")
        conn.execute("""
            CREATE TABLE projects (
                id TEXT PRIMARY KEY NOT NULL,
                path TEXT NOT NULL,
                path_key TEXT UNIQUE NOT NULL,
                name TEXT NOT NULL,
                priority INTEGER NOT NULL CHECK(priority BETWEEN 0 AND 100),
                git_marker INTEGER NOT NULL CHECK(git_marker IN (0,1)),
                active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)),
                settings TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.execute(f"PRAGMA application_id = {_application_id()}")
        conn.execute("PRAGMA user_version = 1")
        version = 1
    elif owner != _application_id():
        raise ValueError("Unrecognized database")
    if version == 1:
        migrate_workflow(conn)
        conn.execute("PRAGMA user_version = 2")
        version = 2
    if version == 2:
        conn.execute("""CREATE TABLE providers (
            id TEXT PRIMARY KEY CHECK(id IN ('claude','codex','agy')))""")
        conn.execute("""CREATE TABLE agents (
            id TEXT PRIMARY KEY NOT NULL, provider TEXT NOT NULL REFERENCES providers(id),
            alias TEXT UNIQUE, roles TEXT NOT NULL)""")
        conn.execute("PRAGMA user_version = 3")
        version = 3
    if version == 3:
        conn.execute("""CREATE TABLE role_assignments (
            id TEXT PRIMARY KEY NOT NULL,
            task_id TEXT NOT NULL REFERENCES tasks(id),
            revision INTEGER NOT NULL,
            role TEXT NOT NULL CHECK(role IN ('pm','coder','reviewer')),
            agent_id TEXT NOT NULL REFERENCES agents(id),
            assigned_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            released_at TEXT)""")
        conn.execute("""CREATE UNIQUE INDEX active_agent ON role_assignments(agent_id)
                        WHERE released_at IS NULL""")
        conn.execute("""CREATE UNIQUE INDEX active_task_role ON role_assignments(task_id,role)
                        WHERE released_at IS NULL""")
        conn.execute("PRAGMA user_version = 4")
        version = 4
    if version == 4:
        conn.execute("CREATE UNIQUE INDEX task_project_key ON tasks(project_id, id)")
        conn.execute("""CREATE TABLE checkpoints (
            seq INTEGER PRIMARY KEY,
            id TEXT NOT NULL UNIQUE,
            project_id TEXT NOT NULL,
            task_id TEXT NOT NULL,
            revision INTEGER NOT NULL,
            goal TEXT NOT NULL,
            scope TEXT NOT NULL,
            state TEXT NOT NULL,
            approval_id TEXT REFERENCES approvals(id),
            approval_action TEXT,
            approval_status TEXT NOT NULL,
            completed TEXT NOT NULL,
            next_step TEXT NOT NULL,
            saved_utc TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(project_id,task_id) REFERENCES tasks(project_id,id))""")
        conn.execute("CREATE INDEX checkpoint_history ON checkpoints(project_id,task_id,seq)")
        conn.execute("PRAGMA user_version = 5")
        version = 5
    if version == 5:
        conn.execute("""CREATE TABLE handoffs (
            seq INTEGER PRIMARY KEY,
            id TEXT UNIQUE NOT NULL,
            checkpoint_id TEXT NOT NULL REFERENCES checkpoints(id),
            role TEXT NOT NULL CHECK(role IN ('pm','coder','reviewer')),
            notes TEXT NOT NULL,
            created_revision INTEGER NOT NULL,
            created_approval TEXT NOT NULL,
            created_utc TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
        conn.execute("CREATE INDEX handoff_source ON handoffs(checkpoint_id,seq)")
        conn.execute("PRAGMA user_version = 6")
        version = 6
    if version == 6:
        conn.execute("""CREATE TABLE git_baselines (
            checkpoint_id TEXT PRIMARY KEY NOT NULL REFERENCES checkpoints(id),
            snapshot TEXT NOT NULL)""")
        conn.execute("PRAGMA user_version = 7")


def migrate_workflow(conn: sqlite3.Connection) -> None:
    # Keep DDL and the version marker inside the caller's transaction.
    conn.execute("""CREATE TABLE tasks (
        id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id),
        title TEXT NOT NULL, scope TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 1,
        state TEXT NOT NULL DEFAULT 'draft', artifact TEXT, coder TEXT,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
    conn.execute("CREATE INDEX tasks_project ON tasks(project_id, state)")
    conn.execute("""CREATE TABLE approvals (
        id TEXT PRIMARY KEY, task_id TEXT NOT NULL REFERENCES tasks(id),
        revision INTEGER NOT NULL, action TEXT NOT NULL, target TEXT NOT NULL,
        fingerprint TEXT NOT NULL, snapshot TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN
            ('pending','approved','rejected','invalidated','consumed')),
        reason TEXT, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, decided_at TEXT)""")
    conn.execute("""CREATE UNIQUE INDEX one_open_request ON approvals(task_id)
                    WHERE status IN ('pending','approved')""")
    conn.execute("""CREATE TABLE decisions (
        id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id),
        summary TEXT NOT NULL, rationale TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
    conn.execute("""CREATE TABLE audit_events (
        seq INTEGER PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id),
        task_id TEXT REFERENCES tasks(id), event TEXT NOT NULL, actor TEXT NOT NULL,
        details TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
    conn.execute("CREATE INDEX audit_project ON audit_events(project_id, seq)")
    conn.execute("""CREATE TABLE contributors (
        task_id TEXT REFERENCES tasks(id), identity TEXT NOT NULL,
        PRIMARY KEY(task_id, identity))""")


@contextmanager
def read_registry(db: Path):
    """Read a consistent current schema without initializing or upgrading a registry."""
    if db != database_path():
        raise ValueError("Registry outside selected profile")
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only=ON")
        conn.execute("BEGIN")
        if (
            conn.execute("PRAGMA application_id").fetchone()[0] != _application_id()
            or conn.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION
        ):
            raise ValueError("Expected an existing AgentPilot registry at the current schema")
        yield conn


@contextmanager
def registry(db: Path):
    if db != database_path():
        raise ValueError("Registry outside selected profile")
    db.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("BEGIN IMMEDIATE")
        migrate(conn)
        yield conn
