from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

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
