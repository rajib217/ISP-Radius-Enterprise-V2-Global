import os
import subprocess
from pathlib import Path

SCRIPT = Path(__file__).parents[1] / "scripts" / "deploy_freeradius_3_2.sh"
TEMPLATE = (
    Path(__file__).parents[1]
    / "deploy"
    / "freeradius"
    / "3.2"
    / "mods-available"
    / "rest_isp_radius"
)


def _run_prepare(tmp_path: Path, *, api_url: str = "https://staging.example.net"):
    ca_file = tmp_path / "ca.pem"
    ca_file.write_text("synthetic test CA placeholder\n", encoding="utf-8")
    output_dir = tmp_path / "review"
    env = os.environ | {
        "ISP_RADIUS_API_URL": api_url,
        "ISP_RADIUS_CA_FILE": str(ca_file),
        "ISP_RADIUS_OUTPUT_DIR": str(output_dir),
    }
    result = subprocess.run(
        ["bash", str(SCRIPT), "--prepare-only"],
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )
    return result, output_dir, ca_file


def test_prepare_only_renders_review_bundle_without_installing(tmp_path):
    result, output_dir, ca_file = _run_prepare(tmp_path)

    assert result.returncode == 0, result.stderr
    rendered = (output_dir / "rest_isp_radius").read_text(encoding="utf-8")
    assert 'connect_uri = "https://staging.example.net"' in rendered
    assert f'ca_file = "{ca_file}"' in rendered
    assert (output_dir / "isp-radius-auth.fragment").is_file()
    assert (output_dir / "clients.conf.example").is_file()
    assert (output_dir / "REVIEW_BEFORE_INSTALL.md").is_file()
    assert "No active FreeRADIUS configuration has been changed." in result.stdout


def test_prepare_only_rejects_non_https_api_url(tmp_path):
    result, _, _ = _run_prepare(tmp_path, api_url="http://staging.example.net")

    assert result.returncode != 0
    assert "must use https://" in result.stderr


def test_prepare_only_rejects_api_url_with_path_or_query(tmp_path):
    result, _, _ = _run_prepare(
        tmp_path,
        api_url="https://staging.example.net/api?debug=true",
    )

    assert result.returncode != 0
    assert "origin only" in result.stderr


def test_prepare_only_requires_absolute_readable_ca_path(tmp_path):
    output_dir = tmp_path / "review"
    env = os.environ | {
        "ISP_RADIUS_API_URL": "https://staging.example.net",
        "ISP_RADIUS_CA_FILE": "relative-ca.pem",
        "ISP_RADIUS_OUTPUT_DIR": str(output_dir),
    }
    result = subprocess.run(
        ["bash", str(SCRIPT), "--prepare-only"],
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )

    assert result.returncode != 0
    assert "absolute path" in result.stderr


def test_installer_defaults_to_prepare_only_and_preserves_active_policy():
    source = SCRIPT.read_text(encoding="utf-8")

    assert 'MODE="prepare"' in source
    assert '--install' in source
    assert "does NOT merge the policy fragment" in source
    assert "does NOT modify clients.conf" in source
    assert 'freeradius -v' in source
    assert 'FreeRADIUS Version 3\\.2\\.' in source


def test_rest_module_template_keeps_https_certificate_verification():
    source = TEMPLATE.read_text(encoding="utf-8")

    assert 'connect_uri = "https://127.0.0.1:8443"' in source
    assert "check_cert = yes" in source
    assert "check_cert_cn = yes" in source



def test_prepare_only_rejects_symlink_output_directory(tmp_path):
    target = tmp_path / "target"
    target.mkdir()
    output_dir = tmp_path / "review-link"
    output_dir.symlink_to(target, target_is_directory=True)
    ca_file = tmp_path / "ca.pem"
    ca_file.write_text("synthetic test CA placeholder\\n", encoding="utf-8")
    env = os.environ | {
        "ISP_RADIUS_API_URL": "https://staging.example.net",
        "ISP_RADIUS_CA_FILE": str(ca_file),
        "ISP_RADIUS_OUTPUT_DIR": str(output_dir),
    }

    result = subprocess.run(
        ["bash", str(SCRIPT), "--prepare-only"],
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )

    assert result.returncode != 0
    assert "real directory, not a symlink" in result.stderr
    assert list(target.iterdir()) == []


def test_prepare_only_creates_private_review_bundle(tmp_path):
    result, output_dir, _ = _run_prepare(tmp_path)

    assert result.returncode == 0, result.stderr
    assert output_dir.stat().st_mode & 0o777 == 0o700
    for name in (
        "rest_isp_radius",
        "isp-radius-auth.fragment",
        "clients.conf.example",
        "REVIEW_BEFORE_INSTALL.md",
    ):
        assert (output_dir / name).stat().st_mode & 0o777 == 0o600
