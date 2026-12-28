from __future__ import annotations

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_server_deployment_scripts_have_valid_bash_syntax() -> None:
    for relative_path in (
        "scripts/server_preflight.sh",
        "scripts/server_smoke_test.sh",
        "scripts/install_api_service.sh",
    ):
        result = subprocess.run(
            ["bash", "-n", str(ROOT / relative_path)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, (
            f"{relative_path} has invalid Bash syntax: {result.stderr}"
        )


def test_api_installer_preserves_existing_environment_and_does_not_start_service() -> None:
    installer = (ROOT / "scripts/install_api_service.sh").read_text()
    assert 'if [[ ! -e /etc/isp-radius/api.env ]]' in installer
    executable_lines = "\n".join(
        line for line in installer.splitlines()
        if not line.lstrip().startswith("printf")
    )
    assert "systemctl enable --now" not in executable_lines
    assert "systemctl start" not in executable_lines


def test_api_systemd_unit_is_loopback_only_and_unprivileged() -> None:
    unit = (ROOT / "deploy/systemd/isp-radius-api.service").read_text()
    assert "User=isp-radius" in unit
    assert "Group=isp-radius" in unit
    assert "--host 127.0.0.1" in unit
    assert "--forwarded-allow-ips=127.0.0.1" in unit
    assert "NoNewPrivileges=true" in unit
    assert "ProtectSystem=strict" in unit

def test_api_installer_recovers_incomplete_release_with_atomic_staging() -> None:
    installer = (ROOT / "scripts/install_api_service.sh").read_text()
    assert 'STAGING_RELEASE="$PREFIX/releases/.${COMMIT}.tmp.${BASHPID}"' in installer
    assert 'mv -- "$STAGING_RELEASE" "$RELEASE"' in installer
    assert 'rm -rf -- "$RELEASE"' in installer
    assert 'trap cleanup_staging_release EXIT' in installer
    assert '"$STAGING_RELEASE/src/isp_radius/api/app.py"' in installer
