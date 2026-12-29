#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PREFIX="/opt/isp-radius"
SERVICE_USER="isp-radius"
SERVICE_GROUP="isp-radius"
PYTHON_BIN="${PYTHON_BIN:-python3}"

if [[ "$(id -u)" -ne 0 ]]; then
    printf 'Run with sudo: sudo bash scripts/install_api_service.sh\n' >&2
    exit 1
fi
if ! command -v git >/dev/null 2>&1; then
    printf 'ERROR: git is required.\n' >&2
    exit 1
fi
if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
    printf 'ERROR: %s is not installed.\n' "$PYTHON_BIN" >&2
    exit 1
fi
if ! command -v systemctl >/dev/null 2>&1; then
    printf 'ERROR: systemd is required for this installer.\n' >&2
    exit 1
fi
if [[ ! -f "$ROOT/pyproject.toml" || ! -f "$ROOT/src/isp_radius/api/app.py" ]]; then
    printf 'ERROR: run this script from a complete ISP RADIUS repository checkout.\n' >&2
    exit 1
fi

git_repo() {
    git -c safe.directory="$ROOT" -C "$ROOT" "$@"
}
if [[ -n "$(git_repo status --porcelain)" ]]; then
    printf 'ERROR: commit or stash repository changes before installing a release.\n' >&2
    exit 1
fi

"$PYTHON_BIN" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)' || {
    printf 'ERROR: Python 3.12 or newer is required.\n' >&2
    exit 1
}

if ! getent group "$SERVICE_GROUP" >/dev/null; then
    groupadd --system "$SERVICE_GROUP"
fi
if ! id "$SERVICE_USER" >/dev/null 2>&1; then
    useradd --system --gid "$SERVICE_GROUP" --home-dir "$PREFIX" \
        --shell /usr/sbin/nologin "$SERVICE_USER"
fi

COMMIT="$(git_repo rev-parse --short=12 HEAD)"
RELEASE="$PREFIX/releases/$COMMIT"
install -d -o root -g root -m 0755 "$PREFIX" "$PREFIX/releases"

# Recover safely from an interrupted extraction instead of treating any
# directory with this commit name as a complete release.
if [[ -e "$RELEASE" || -L "$RELEASE" ]]; then
    if [[ -L "$RELEASE" || ! -f "$RELEASE/pyproject.toml" || \
        ! -f "$RELEASE/src/isp_radius/api/app.py" || \
        ! -f "$RELEASE/deploy/systemd/isp-radius-api.service" ]]; then
        printf '%s\n' 'Removing incomplete release directory:' "$RELEASE"
        rm -rf -- "$RELEASE"
    fi
fi

if [[ ! -d "$RELEASE" ]]; then
    STAGING_RELEASE="$PREFIX/releases/.${COMMIT}.tmp.${BASHPID}"
    cleanup_staging_release() {
        if [[ -n "${STAGING_RELEASE:-}" && -d "$STAGING_RELEASE" ]]; then
            rm -rf -- "$STAGING_RELEASE"
        fi
    }
    trap cleanup_staging_release EXIT
    install -d -o root -g root -m 0755 "$STAGING_RELEASE"
    git_repo archive --format=tar HEAD | tar -xf - -C "$STAGING_RELEASE"
    if [[ ! -f "$STAGING_RELEASE/pyproject.toml" || \
        ! -f "$STAGING_RELEASE/src/isp_radius/api/app.py" || \
        ! -f "$STAGING_RELEASE/deploy/systemd/isp-radius-api.service" ]]; then
        printf '%s\n' 'ERROR: archived release is missing required application files.' >&2
        exit 1
    fi
    mv -- "$STAGING_RELEASE" "$RELEASE"
    STAGING_RELEASE=""
    trap - EXIT
fi

if [[ ! -x "$PREFIX/venv/bin/python" ]]; then
    "$PYTHON_BIN" -m venv "$PREFIX/venv"
fi
"$PREFIX/venv/bin/python" -m pip install --upgrade pip
"$PREFIX/venv/bin/python" -m pip install "$RELEASE"

ln -sfn "$RELEASE" "$PREFIX/current"
chown -h root:root "$PREFIX/current"
chown -R root:root "$PREFIX/releases" "$PREFIX/venv"

install -d -o root -g "$SERVICE_GROUP" -m 0750 /etc/isp-radius
if [[ ! -e /etc/isp-radius/api.env ]]; then
    install -o root -g "$SERVICE_GROUP" -m 0640 \
        "$RELEASE/deploy/systemd/api.env.example" /etc/isp-radius/api.env
    printf 'Created /etc/isp-radius/api.env from the example template.\n'
else
    printf 'Preserved existing /etc/isp-radius/api.env.\n'
fi

install -o root -g root -m 0644 \
    "$RELEASE/deploy/systemd/isp-radius-api.service" \
    /etc/systemd/system/isp-radius-api.service
systemctl daemon-reload

printf '\nAPI application installed from commit %s.\n' "$COMMIT"
printf 'Next: edit /etc/isp-radius/api.env and replace every example value.\n'
printf 'Then run: sudo systemctl enable --now isp-radius-api\n'
printf 'Check:    sudo systemctl status isp-radius-api\n'
printf 'Smoke:    bash %s/scripts/server_smoke_test.sh\n' "$RELEASE"
printf '\nThe service has NOT been started. Configure secrets and database access first.\n'
