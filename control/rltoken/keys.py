"""Provision local gateway workspace keys. Only their digests are saved."""

import argparse
from contextlib import closing
import json
from pathlib import Path
import re
import secrets
import sqlite3
from uuid import uuid4

from rlcontrol.store import sha256_hex


WORKSPACE_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
PREFIXES = {"api": "tk_", "signin": "ws_"}


class WorkspaceKeys:
    def __init__(self, path: Path):
        self.path = path
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""
                CREATE TABLE IF NOT EXISTS workspace_keys (
                    id TEXT PRIMARY KEY,
                    digest TEXT NOT NULL UNIQUE,
                    workspace TEXT NOT NULL,
                    revoked INTEGER NOT NULL DEFAULT 0
                )
            """)
            columns = {column[1] for column in db.execute("PRAGMA table_info(workspace_keys)")}
            if "kind" not in columns:
                db.execute("ALTER TABLE workspace_keys ADD COLUMN kind TEXT NOT NULL DEFAULT 'api'")

    def connect(self):
        return sqlite3.connect(self.path, timeout=0.5)

    def issue(self, workspace: str, kind: str = "api") -> tuple[str, str]:
        if not WORKSPACE_ID.fullmatch(workspace):
            raise ValueError("workspace must match [a-z0-9][a-z0-9_-]{0,63}")
        key_id = uuid4().hex
        secret = PREFIXES[kind] + secrets.token_urlsafe(32)
        with closing(self.connect()) as db, db:
            db.execute(
                "INSERT INTO workspace_keys (id, digest, workspace, kind) VALUES (?, ?, ?, ?)",
                (key_id, sha256_hex(secret), workspace, kind),
            )
        return key_id, secret

    def revoke(self, key_id: str, workspace: str | None = None) -> bool:
        with closing(self.connect()) as db, db:
            if workspace is None:
                cursor = db.execute(
                    "UPDATE workspace_keys SET revoked = 1 WHERE id = ? AND revoked = 0", (key_id,)
                )
            else:
                cursor = db.execute("""
                    UPDATE workspace_keys SET revoked = 1
                    WHERE id = ? AND workspace = ? AND kind = 'api' AND revoked = 0
                """, (key_id, workspace))
            return cursor.rowcount == 1

    def authenticate(self, secret: str, kind: str = "api") -> str | None:
        identity = self.resolve(secret, kind)
        return identity[1] if identity else None

    def resolve(self, secret: str, kind: str):
        if not re.fullmatch(PREFIXES[kind] + r"[A-Za-z0-9_-]{43}", secret):
            return None
        with closing(self.connect()) as db:
            return db.execute(
                "SELECT id, workspace FROM workspace_keys WHERE digest = ? AND revoked = 0 AND kind = ?",
                (sha256_hex(secret), kind),
            ).fetchone()

    def signin_active(self, key_id: str, workspace: str) -> bool:
        with closing(self.connect()) as db:
            return db.execute("""
                SELECT 1 FROM workspace_keys WHERE id = ? AND workspace = ? AND kind = 'signin' AND revoked = 0
            """, (key_id, workspace)).fetchone() is not None

    def list_api_keys(self, workspace: str):
        with closing(self.connect()) as db:
            return [{"key_id": row[0], "revoked": bool(row[1])} for row in db.execute("""
                SELECT id, revoked FROM workspace_keys WHERE workspace = ? AND kind = 'api' ORDER BY rowid DESC
            """, (workspace,))]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True, type=Path, help="local SQLite key database")
    subcommands = parser.add_subparsers(dest="command", required=True)
    issue = subcommands.add_parser("issue")
    issue.add_argument("workspace")
    signin = subcommands.add_parser("issue-signin")
    signin.add_argument("workspace")
    revoke = subcommands.add_parser("revoke")
    revoke.add_argument("key_id")
    args = parser.parse_args()

    keys = WorkspaceKeys(args.db)
    if args.command in {"issue", "issue-signin"}:
        kind = "api" if args.command == "issue" else "signin"
        try:
            key_id, secret = keys.issue(args.workspace, kind)
        except ValueError as error:
            parser.error(str(error))
        field = "api_key" if kind == "api" else "signin_key"
        print(json.dumps({"workspace": args.workspace, "key_id": key_id, field: secret}))
    elif not keys.revoke(args.key_id):
        parser.error("active key not found")


if __name__ == "__main__":
    main()
