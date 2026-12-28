#!/usr/bin/env python3
"""Apply numbered PostgreSQL migrations with atomic checksum tracking."""

from __future__ import annotations

import argparse
import hashlib
import os
import sys
from pathlib import Path

import psycopg

ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS_DIR = ROOT / "migrations"
LOCK_KEY = "isp-radius-schema-migrations-v1"


def _is_sql_comment_or_blank(line: str) -> bool:
    stripped = line.strip()
    return not stripped or stripped.startswith("--")


def unwrap_migration(path: Path) -> str:
    """Remove the migration's outer transaction so its ledger write is atomic."""
    lines = path.read_text(encoding="utf-8").splitlines()
    first = next(
        (index for index, line in enumerate(lines) if not _is_sql_comment_or_blank(line)),
        None,
    )
    last = next(
        (
            index
            for index in range(len(lines) - 1, -1, -1)
            if not _is_sql_comment_or_blank(lines[index])
        ),
        None,
    )
    if first is None or last is None:
        raise ValueError(f"{path.name}: migration is empty")
    if lines[first].strip().upper() != "BEGIN;":
        raise ValueError(f"{path.name}: expected an outer BEGIN; statement")
    if lines[last].strip().upper() != "COMMIT;":
        raise ValueError(f"{path.name}: expected an outer COMMIT; statement")
    if first >= last:
        raise ValueError(f"{path.name}: invalid transaction wrapper")
    return "\n".join(lines[:first] + lines[first + 1 : last] + lines[last + 1 :])


def migration_files() -> list[Path]:
    files = sorted(MIGRATIONS_DIR.glob("[0-9][0-9][0-9][0-9]_*.sql"))
    if not files:
        raise RuntimeError(f"No numbered migrations found in {MIGRATIONS_DIR}")
    names = [path.name for path in files]
    if len(names) != len(set(names)):
        raise RuntimeError("Duplicate migration filenames detected")
    return files


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Apply pending ISP RADIUS SQL migrations in filename order."
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="report pending migrations and checksum drift without applying SQL",
    )
    args = parser.parse_args()

    dsn = os.environ.get("MIGRATOR_DATABASE_URL")
    if not dsn:
        print("ERROR: set MIGRATOR_DATABASE_URL to the schema-migration role DSN.", file=sys.stderr)
        return 2

    files = migration_files()
    prepared: list[tuple[Path, str, str]] = []
    try:
        for path in files:
            sql = unwrap_migration(path)
            checksum = hashlib.sha256(path.read_bytes()).hexdigest()
            prepared.append((path, sql, checksum))
    except (OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    try:
        with psycopg.connect(dsn) as connection:
            connection.execute(
                "SELECT pg_advisory_lock(hashtext(%s))",
                (LOCK_KEY,),
            )
            connection.commit()

            ledger_exists = connection.execute(
                "SELECT to_regclass('public.isp_radius_schema_migrations') IS NOT NULL"
            ).fetchone()[0]
            connection.commit()
            if args.check and not ledger_exists:
                print("Applied: 0")
                print(f"Pending: {len(prepared)}")
                for path, _, _ in prepared:
                    print(f"PENDING {path.name}")
                return 0

            with connection.transaction():
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS isp_radius_schema_migrations (
                        filename TEXT PRIMARY KEY,
                        sha256 CHAR(64) NOT NULL
                            CHECK (sha256 ~ '^[0-9a-f]{64}
            known_names = {path.name for path, _, _ in prepared}
            unknown = sorted(set(applied) - known_names)
            if unknown:
                print(
                    "ERROR: database contains migration records absent from this release: "
                    + ", ".join(unknown),
                    file=sys.stderr,
                )
                return 1

            pending: list[tuple[Path, str, str]] = []
            for path, sql, checksum in prepared:
                existing = applied.get(path.name)
                if existing is None:
                    pending.append((path, sql, checksum))
                elif existing != checksum:
                    print(
                        f"ERROR: checksum drift detected for already-applied {path.name}",
                        file=sys.stderr,
                    )
                    return 1

            if args.check:
                print(f"Applied: {len(applied)}")
                print(f"Pending: {len(pending)}")
                for path, _, _ in pending:
                    print(f"PENDING {path.name}")
                return 0

            for path, sql, checksum in pending:
                print(f"Applying {path.name} ...", flush=True)
                try:
                    with connection.transaction():
                        connection.execute(sql)
                        connection.execute(
                            """
                            INSERT INTO isp_radius_schema_migrations (filename, sha256)
                            VALUES (%s, %s)
                            """,
                            (path.name, checksum),
                        )
                except Exception:
                    print(
                        f"ERROR: {path.name} failed; its transaction was rolled back. "
                        "No later migrations were attempted.",
                        file=sys.stderr,
                    )
                    raise
                print(f"APPLIED {path.name}", flush=True)

            print(
                f"Migration check complete: {len(applied) + len(pending)} applied, "
                "0 pending."
            )
            return 0
    except psycopg.Error as exc:
        print(f"ERROR: PostgreSQL migration failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
),
                        applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
                    )
                    """
                )

            applied_rows = connection.execute(
                "SELECT filename, sha256 FROM isp_radius_schema_migrations"
            ).fetchall()
            connection.commit()
            applied = {filename: checksum.strip() for filename, checksum in applied_rows}

            known_names = {path.name for path, _, _ in prepared}
            unknown = sorted(set(applied) - known_names)
            if unknown:
                print(
                    "ERROR: database contains migration records absent from this release: "
                    + ", ".join(unknown),
                    file=sys.stderr,
                )
                return 1

            pending: list[tuple[Path, str, str]] = []
            for path, sql, checksum in prepared:
                existing = applied.get(path.name)
                if existing is None:
                    pending.append((path, sql, checksum))
                elif existing != checksum:
                    print(
                        f"ERROR: checksum drift detected for already-applied {path.name}",
                        file=sys.stderr,
                    )
                    return 1

            if args.check:
                print(f"Applied: {len(applied)}")
                print(f"Pending: {len(pending)}")
                for path, _, _ in pending:
                    print(f"PENDING {path.name}")
                return 0

            for path, sql, checksum in pending:
                print(f"Applying {path.name} ...", flush=True)
                try:
                    with connection.transaction():
                        connection.execute(sql)
                        connection.execute(
                            """
                            INSERT INTO isp_radius_schema_migrations (filename, sha256)
                            VALUES (%s, %s)
                            """,
                            (path.name, checksum),
                        )
                except Exception:
                    print(
                        f"ERROR: {path.name} failed; its transaction was rolled back. "
                        "No later migrations were attempted.",
                        file=sys.stderr,
                    )
                    raise
                print(f"APPLIED {path.name}", flush=True)

            print(
                f"Migration check complete: {len(applied) + len(pending)} applied, "
                "0 pending."
            )
            return 0
    except psycopg.Error as exc:
        print(f"ERROR: PostgreSQL migration failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
