#!/usr/bin/env bash
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
failures=0
warnings=0

pass() { printf 'PASS  %s\n' "$1"; }
warn() { printf 'WARN  %s\n' "$1"; warnings=$((warnings + 1)); }
fail() { printf 'FAIL  %s\n' "$1"; failures=$((failures + 1)); }

printf 'ISP RADIUS server preflight\n'
printf 'Host: %s\n' "$(hostname 2>/dev/null || printf unknown)"
printf 'Date: %s\n\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)"

if [[ -r /etc/os-release ]]; then
    . /etc/os-release
    if [[ "${ID:-}" == ubuntu && "${VERSION_ID:-}" == 24.04 ]]; then
        pass "Ubuntu 24.04 LTS"
    else
        warn "Expected Ubuntu 24.04 LTS; detected ${PRETTY_NAME:-unknown}"
    fi
else
    warn "Cannot identify operating system"
fi

if [[ "$(uname -m)" == x86_64 ]]; then
    pass "x86_64 architecture"
else
    warn "Expected x86_64; detected $(uname -m)"
fi

if command -v python3 >/dev/null 2>&1; then
    python_version="$(python3 -c 'import sys; print(".".join(map(str, sys.version_info[:3])))')"
    if python3 -c 'import sys; raise SystemExit(sys.version_info < (3, 12))'; then
        pass "Python $python_version (3.12+)"
    else
        fail "Python 3.12+ required; detected $python_version"
    fi
else
    fail "python3 is not installed"
fi

if command -v psql >/dev/null 2>&1; then
    pass "PostgreSQL client: $(psql --version)"
else
    fail "PostgreSQL client (psql) is missing"
fi

if command -v systemctl >/dev/null 2>&1; then
    if systemctl is-active --quiet postgresql; then
        pass "PostgreSQL service is active"
    else
        warn "PostgreSQL service is not active or is hosted remotely"
    fi
else
    warn "systemd is not available; service state was not checked"
fi

if command -v freeradius >/dev/null 2>&1; then
    radius_version="$(freeradius -v 2>&1 | head -n 1)"
    pass "FreeRADIUS executable found: $radius_version"
    if find /usr/lib /usr/lib64 -type f -name rlm_rest.so -print -quit 2>/dev/null | grep -q .; then
        pass "FreeRADIUS REST module (rlm_rest.so) found"
    else
        warn "rlm_rest.so not found; install freeradius-rest before RADIUS integration"
    fi
else
    warn "FreeRADIUS is not installed yet"
fi

migration_count=0
for migration in "$ROOT"/migrations/[0-9][0-9][0-9][0-9]_*.sql; do
    [[ -f "$migration" ]] || continue
    migration_count=$((migration_count + 1))
done
if (( migration_count > 0 )); then
    pass "$migration_count numbered SQL migration files found"
else
    fail "No numbered SQL migration files found"
fi

for required_file in \
    scripts/install_api_service.sh \
    scripts/migrate.py \
    scripts/grant_runtime_privileges.sql \
    scripts/server_smoke_test.sh \
    deploy/systemd/isp-radius-api.service \
    deploy/systemd/api.env.example; do
    if [[ -f "$ROOT/$required_file" ]]; then
        pass "Deployment file present: $required_file"
    else
        fail "Required deployment file missing: $required_file"
    fi
done

if command -v df >/dev/null 2>&1; then
    available_kb="$(df -Pk "$ROOT" | awk 'NR==2 {print $4}')"
    if [[ "$available_kb" =~ ^[0-9]+$ ]] && (( available_kb >= 5242880 )); then
        pass "At least 5 GiB free on project filesystem"
    elif [[ "$available_kb" =~ ^[0-9]+$ ]]; then
        warn "Less than 5 GiB free on project filesystem"
    fi
fi

printf '\nSummary: %s failure(s), %s warning(s)\n' "$failures" "$warnings"
if (( failures > 0 )); then
    printf 'Resolve failures before installing the API. This check does not modify the host.\n'
    exit 1
fi
printf 'Preflight passed. Review warnings and complete the staging runbook before live tests.\n'
printf 'This check does not apply migrations, create users, change services or edit configuration.\n'
