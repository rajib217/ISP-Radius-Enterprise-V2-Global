import os
import subprocess
from pathlib import Path

import pytest


SCRIPT = Path(__file__).parents[1] / "scripts" / "validate_freeradius_3_2.sh"


def _fake_freeradius(tmp_path: Path) -> tuple[Path, Path]:
    executable = tmp_path / "freeradius"
    arguments_file = tmp_path / "arguments.txt"
    executable.write_text(
        "#!/usr/bin/env bash\n"
        'if [[ "${1:-}" == "-v" ]]; then\n'
        '  printf "%s\\n" "${FAKE_FREERADIUS_VERSION}"\n'
        "  exit 0\n"
        "fi\n"
        'printf "%s\\n" "$@" > "$FAKE_FREERADIUS_ARGUMENTS"\n'
        'exit "${FAKE_FREERADIUS_EXIT_CODE:-0}"\n',
        encoding="utf-8",
    )
    executable.chmod(0o755)
    return executable, arguments_file


def _run_validator(
    tmp_path: Path,
    *,
    version: str = "FreeRADIUS Version 3.2.12",
    exit_code: int = 0,
    config_exists: bool = True,
) -> subprocess.CompletedProcess[str]:
    executable, arguments_file = _fake_freeradius(tmp_path)
    config_dir = tmp_path / "raddb"
    if config_exists:
        config_dir.mkdir(exist_ok=True)
    environment = os.environ | {
        "FREERADIUS_BIN": str(executable),
        "FREERADIUS_CONFIG_DIR": str(config_dir),
        "FAKE_FREERADIUS_VERSION": version,
        "FAKE_FREERADIUS_ARGUMENTS": str(arguments_file),
        "FAKE_FREERADIUS_EXIT_CODE": str(exit_code),
    }
    return subprocess.run(
        ["bash", str(SCRIPT)],
        check=False,
        capture_output=True,
        text=True,
        env=environment,
    )


def test_validator_checks_active_configuration_with_freeradius_32(tmp_path):
    result = _run_validator(tmp_path)

    assert result.returncode == 0, result.stderr
    assert "FreeRADIUS Version 3.2.12" in result.stdout
    assert (tmp_path / "arguments.txt").read_text(encoding="utf-8").splitlines() == [
        "-XC",
        "-d",
        str(tmp_path / "raddb"),
    ]


@pytest.mark.parametrize(
    "version",
    [
        "FreeRADIUS Version 3.0.27",
        "FreeRADIUS Version 3.1.0",
        "FreeRADIUS Version 4.0.0",
        "radiusd: unknown version",
    ],
)
def test_validator_rejects_versions_outside_supported_32_line(tmp_path, version):
    result = _run_validator(tmp_path, version=version)

    assert result.returncode == 4
    assert "requires FreeRADIUS 3.2.x" in result.stderr


def test_validator_fails_when_configuration_directory_is_missing(tmp_path):
    result = _run_validator(tmp_path, config_exists=False)

    assert result.returncode == 2
    assert "configuration directory not found" in result.stderr


def test_validator_propagates_active_configuration_syntax_failure(tmp_path):
    result = _run_validator(tmp_path, exit_code=1)

    assert result.returncode == 1
