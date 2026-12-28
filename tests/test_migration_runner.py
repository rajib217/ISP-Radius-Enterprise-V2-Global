from __future__ import annotations

import importlib.util
import os
import shutil
import sys
import uuid
from pathlib import Path

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import make_conninfo

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "isp_radius_migrate", ROOT / "scripts/migrate.py"
)
assert SPEC is not None and SPEC.loader is not None
MIGRATOR = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MIGRATOR)


def test_migration_runner_unwraps_outer_transaction_atomically(tmp_path: Path) -> None:
    migration = tmp_path / "0001_example.sql"
    migration.write_text(
        "-- Example migration\nBEGIN;\nCREATE TABLE example (id INTEGER);\nCOMMIT;\n",
        encoding="utf-8",
    )

    assert MIGRATOR.unwrap_migration(migration) == (
        "-- Example migration\nCREATE TABLE example (id INTEGER);"
    )


def test_migration_runner_rejects_unwrapped_sql(tmp_path: Path) -> None:
    migration = tmp_path / "0002_invalid.sql"
    migration.write_text("CREATE TABLE invalid (id INTEGER);\n", encoding="utf-8")

    with pytest.raises(ValueError, match="outer BEGIN"):
        MIGRATOR.unwrap_migration(migration)


def test_migration_runner_discovers_both_0007_migrations() -> None:
    names = {path.name for path in MIGRATOR.migration_files()}
    assert "0007_dynamic_authorization_outbox.sql" in names
    assert "0007_radius_command_outbox.sql" in names
    assert "0057_subscriber_portal_login_delivery_v1.sql" in names


def test_runtime_privilege_script_does_not_grant_schema_ownership_or_admin_rights() -> None:
    grants = (ROOT / "scripts/grant_runtime_privileges.sql").read_text()
    assert 'GRANT USAGE ON SCHEMA public TO :"app_role"' in grants
    assert "GRANT SELECT, INSERT, UPDATE, DELETE" in grants
    assert "ALTER DEFAULT PRIVILEGES FOR ROLE :" in grants
    assert "REVOKE ALL ON TABLE isp_radius_schema_migrations" in grants
    executable_lines = "\n".join(
        line for line in grants.splitlines() if not line.lstrip().startswith("--")
    ).upper()
    assert "GRANT SUPERUSER" not in executable_lines
    assert "GRANT BYPASSRLS" not in executable_lines
    assert "GRANT ALL" not in executable_lines


def test_migration_runner_clean_postgres_lifecycle_and_failure_atomicity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    admin_dsn = os.environ.get("DATABASE_URL")
    if not admin_dsn:
        pytest.skip("DATABASE_URL is required for the PostgreSQL migration integration test")

    database_name = f"isp_radius_migrate_{uuid.uuid4().hex[:12]}"
    try:
        with psycopg.connect(admin_dsn, autocommit=True) as admin:
            admin.execute(
                sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database_name))
            )
    except psycopg.Error as exc:
        pytest.skip(f"DATABASE_URL cannot create an isolated test database: {exc}")

    target_dsn = make_conninfo(admin_dsn, dbname=database_name)
    isolated_migrations = tmp_path / "migrations"
    shutil.copytree(ROOT / "migrations", isolated_migrations)
    monkeypatch.setattr(MIGRATOR, "MIGRATIONS_DIR", isolated_migrations)
    monkeypatch.setenv("MIGRATOR_DATABASE_URL", target_dsn)

    def run_runner(*arguments: str) -> tuple[int, str, str]:
        monkeypatch.setattr(sys, "argv", ["migrate.py", *arguments])
        result = MIGRATOR.main()
        captured = capsys.readouterr()
        return result, captured.out, captured.err

    try:
        # A read-only check on a pristine database must not create the ledger.
        result, output, error = run_runner("--check")
        assert result == 0
        assert "Applied: 0" in output
        assert "Pending:" in output
        with psycopg.connect(target_dsn) as connection:
            assert connection.execute(
                "SELECT to_regclass('public.isp_radius_schema_migrations')"
            ).fetchone()[0] is None

        # Apply the complete release, then prove repeat runs are idempotent.
        result, output, error = run_runner()
        assert result == 0, output
        expected_count = len(list(isolated_migrations.glob("[0-9][0-9][0-9][0-9]_*.sql")))
        with psycopg.connect(target_dsn) as connection:
            assert connection.execute(
                "SELECT count(*) FROM isp_radius_schema_migrations"
            ).fetchone()[0] == expected_count

        result, output, error = run_runner()
        assert result == 0, output
        assert "0 pending" in output
        result, output, error = run_runner("--check")
        assert result == 0, output
        assert f"Applied: {expected_count}" in output
        assert "Pending: 0" in output

        # A failing migration must roll back both its DDL and ledger write.
        failed_migration = isolated_migrations / "9999_failure_probe.sql"
        failed_migration.write_text(
            "BEGIN;\n"
            "CREATE TABLE migration_rollback_probe (id INTEGER);\n"
            "SELECT 1 / 0;\n"
            "COMMIT;\n",
            encoding="utf-8",
        )
        result, output, error = run_runner()
        assert result == 1
        assert "9999_failure_probe.sql failed" in error
        with psycopg.connect(target_dsn) as connection:
            assert connection.execute(
                "SELECT to_regclass('public.migration_rollback_probe')"
            ).fetchone()[0] is None
            assert connection.execute(
                "SELECT count(*) FROM isp_radius_schema_migrations "
                "WHERE filename = '9999_failure_probe.sql'"
            ).fetchone()[0] == 0

        # Applied migration files are immutable once their checksum is recorded.
        failed_migration.unlink()
        first_migration = sorted(
            isolated_migrations.glob("[0-9][0-9][0-9][0-9]_*.sql")
        )[0]
        first_migration.write_text(
            first_migration.read_text(encoding="utf-8") + "-- altered after apply\n",
            encoding="utf-8",
        )
        result, output, error = run_runner("--check")
        assert result == 1
        assert "checksum drift detected" in error
    finally:
        with psycopg.connect(admin_dsn, autocommit=True) as admin:
            admin.execute(
                sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(
                    sql.Identifier(database_name)
                )
            )
