#!/usr/bin/env bash
set -eo pipefail
umask 077

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TEMPLATE="$ROOT/deploy/freeradius/3.2/mods-available/rest_isp_radius"
POLICY="$ROOT/deploy/freeradius/3.2/sites-available/isp-radius-auth"
CLIENTS="$ROOT/deploy/freeradius/3.2/clients.conf.example"

MODE="prepare"
OUTPUT_DIR="$ISP_RADIUS_OUTPUT_DIR"
CONFIG_DIR="$FREERADIUS_CONFIG_DIR"
[[ -n "$OUTPUT_DIR" ]] || OUTPUT_DIR="/tmp/isp-radius-deployment-review"

usage() {
    cat <<'EOF'
Prepare or install the ISP RADIUS FreeRADIUS 3.2 REST integration.

Required environment:
  ISP_RADIUS_API_URL   HTTPS origin of the API, e.g. https://radius-api.example.net
  ISP_RADIUS_CA_FILE   Absolute path to the CA certificate trusted by FreeRADIUS.

Optional environment:
  ISP_RADIUS_OUTPUT_DIR   Review bundle directory (default: /tmp/isp-radius-deployment-review)
  FREERADIUS_CONFIG_DIR   FreeRADIUS config directory (auto-detected if omitted)

Modes:
  --prepare-only   Render a review bundle without changing /etc (default).
  --install        Install only the REST module and enable its symlink.
  --help           Show this help.

Examples:
  ISP_RADIUS_API_URL=https://staging-api.example.net \
  ISP_RADIUS_CA_FILE=/etc/freeradius/certs/staging-api-ca.pem \
    bash scripts/deploy_freeradius_3_2.sh --prepare-only

After review:
  ISP_RADIUS_API_URL=https://staging-api.example.net \
  ISP_RADIUS_CA_FILE=/etc/freeradius/certs/staging-api-ca.pem \
    sudo --preserve-env=ISP_RADIUS_API_URL,ISP_RADIUS_CA_FILE \
      bash scripts/deploy_freeradius_3_2.sh --install
EOF
}

fail() {
    printf 'ERROR: %s\n' "$*" >&2
    exit 1
}

while (($#)); do
    case "$1" in
        --prepare-only) MODE="prepare" ;;
        --install) MODE="install" ;;
        --help|-h) usage; exit 0 ;;
        *) fail "Unknown argument: $1 (use --help)." ;;
    esac
    shift
done

[[ -f "$TEMPLATE" ]] || fail "REST module template not found: $TEMPLATE"
[[ -f "$POLICY" ]] || fail "PAP policy fragment not found: $POLICY"
[[ -f "$CLIENTS" ]] || fail "NAS client example not found: $CLIENTS"
[[ -n "$ISP_RADIUS_API_URL" ]] || fail "Set ISP_RADIUS_API_URL to the HTTPS API origin."
[[ -n "$ISP_RADIUS_CA_FILE" ]] || fail "Set ISP_RADIUS_CA_FILE to the CA certificate file path."
[[ "$ISP_RADIUS_CA_FILE" = /* ]] || fail "ISP_RADIUS_CA_FILE must be an absolute path."
[[ -r "$ISP_RADIUS_CA_FILE" && -f "$ISP_RADIUS_CA_FILE" ]] || \
    fail "CA certificate file is missing or unreadable: $ISP_RADIUS_CA_FILE"
command -v python3 >/dev/null 2>&1 || fail "Python 3 is required."

mkdir -p -- "$OUTPUT_DIR"
[[ ! -L "$OUTPUT_DIR" && -d "$OUTPUT_DIR" ]] || fail "Review bundle directory must be a real directory, not a symlink."
OUTPUT_OWNER="$(stat -c '%u' -- "$OUTPUT_DIR")"
[[ "$OUTPUT_OWNER" == "$EUID" ]] || fail "Review bundle directory must be owned by the user running this mode."
chmod 700 "$OUTPUT_DIR"

python3 - "$TEMPLATE" "$OUTPUT_DIR/rest_isp_radius" "$ISP_RADIUS_API_URL" "$ISP_RADIUS_CA_FILE" <<'PY'
from pathlib import Path
import sys
from urllib.parse import urlsplit

template_path, output_path, api_url, ca_file = sys.argv[1:]
parsed = urlsplit(api_url)

if parsed.scheme != "https":
    raise SystemExit("ERROR: ISP_RADIUS_API_URL must use https://.")
if not parsed.hostname or parsed.username or parsed.password:
    raise SystemExit("ERROR: API URL must contain a hostname and no embedded credentials.")
if parsed.path not in ("", "/") or parsed.query or parsed.fragment:
    raise SystemExit("ERROR: API URL must be an origin only, without path, query or fragment.")
try:
    _ = parsed.port
except ValueError as exc:
    raise SystemExit(f"ERROR: Invalid API URL port: {exc}") from exc
if any(ch.isspace() or ord(ch) < 32 for ch in api_url):
    raise SystemExit("ERROR: API URL must not contain whitespace or control characters.")

api_origin = f"https://{parsed.netloc}".rstrip("/")
ca_path = str(Path(ca_file))
if '"' in api_origin or "\\" in api_origin or '"' in ca_path or "\\" in ca_path:
    raise SystemExit("ERROR: API URL and CA path must not contain quotes or backslashes.")

content = Path(template_path).read_text(encoding="utf-8")
if content.count('connect_uri = "https://127.0.0.1:8443"') != 1:
    raise SystemExit("ERROR: Unexpected REST connect_uri template placeholder.")
if content.count("ca_file = /etc/freeradius/certs/isp-radius-api-ca.pem") != 1:
    raise SystemExit("ERROR: Unexpected REST CA path template placeholder.")

content = content.replace(
    'connect_uri = "https://127.0.0.1:8443"',
    f'connect_uri = "{api_origin}"',
)
content = content.replace(
    "ca_file = /etc/freeradius/certs/isp-radius-api-ca.pem",
    f'ca_file = "{ca_path}"',
)
Path(output_path).write_text(content, encoding="utf-8")
PY

cp "$POLICY" "$OUTPUT_DIR/isp-radius-auth.fragment"
cp "$CLIENTS" "$OUTPUT_DIR/clients.conf.example"
chmod 600 "$OUTPUT_DIR/rest_isp_radius" "$OUTPUT_DIR/isp-radius-auth.fragment" "$OUTPUT_DIR/clients.conf.example"

cat > "$OUTPUT_DIR/REVIEW_BEFORE_INSTALL.md" <<EOF
# ISP RADIUS FreeRADIUS deployment review

Generated mode: $MODE

Files:
- rest_isp_radius: rendered REST module configuration.
- isp-radius-auth.fragment: PAP-only authorize/authenticate/accounting sections.
- clients.conf.example: documentation-only client examples; replace all example secrets.

API origin: $ISP_RADIUS_API_URL
CA certificate path: $ISP_RADIUS_CA_FILE

## Safety boundary

Prepare-only mode does not modify /etc/freeradius, start/restart services,
change NAS clients, alter the active virtual server, or create credentials.

Install mode installs the REST module and creates its mods-enabled symlink only.
It does NOT merge the policy fragment into sites-enabled/default. It does NOT modify clients.conf. Those steps require operator review of the existing server.

## Manual integration still required

1. Confirm the API URL is the intended staging endpoint.
2. Confirm the CA certificate is trusted by the FreeRADIUS service account.
3. Keep HTTPS certificate and hostname verification enabled.
4. Merge the three sections from isp-radius-auth.fragment into the corresponding
   authorize, authenticate and accounting sections of the existing default virtual server.
   Do not replace the complete default virtual server.
5. Add the lab NAS separately to clients.conf with a unique high-entropy secret.
   Never use the example secret.
6. Run the active configuration check using the discovered config directory:
   sudo freeradius -XC -d /etc/freeradius/3.0
7. Test only with a synthetic subscriber and isolated staging NAS.
EOF
chmod 600 "$OUTPUT_DIR/REVIEW_BEFORE_INSTALL.md"

printf 'Prepared review bundle: %s\n' "$OUTPUT_DIR"
printf 'No active FreeRADIUS configuration has been changed.\n'

if [[ "$MODE" == "prepare" ]]; then
    exit 0
fi

[[ "$EUID" -eq 0 ]] || fail "--install must be run as root (use sudo)."

. /etc/os-release
[[ "$VERSION_ID" == "24.04" && "$VERSION_CODENAME" == "noble" ]] || \
    fail "Install mode supports Ubuntu 24.04 LTS (Noble) only; detected $PRETTY_NAME."
[[ "$(dpkg --print-architecture)" == "amd64" ]] || fail "Install mode supports amd64 only."
command -v freeradius >/dev/null 2>&1 || fail "freeradius executable is not installed."
freeradius -v 2>&1 | grep -Eq 'FreeRADIUS Version 3\.2\.[0-9]+' || \
    fail "Install mode requires FreeRADIUS 3.2.x."
REST_MODULE="$(find /usr/lib -type f -name rlm_rest.so -print -quit)"
[[ -n "$REST_MODULE" ]] || fail "rlm_rest.so is missing; install the Ubuntu freeradius-rest package."

if [[ -z "$CONFIG_DIR" ]]; then
    CONFIG_FILE="$(find /etc/freeradius /etc/raddb -maxdepth 4 -type f -name radiusd.conf -print -quit 2>/dev/null || true)"
    [[ -n "$CONFIG_FILE" ]] || fail "Could not locate radiusd.conf under /etc/freeradius or /etc/raddb."
    CONFIG_DIR="$(dirname "$CONFIG_FILE")"
fi

[[ -d "$CONFIG_DIR/mods-available" && -d "$CONFIG_DIR/mods-enabled" ]] || \
    fail "Expected mods-available and mods-enabled under $CONFIG_DIR."
getent group freerad >/dev/null 2>&1 || fail "Expected Ubuntu FreeRADIUS group 'freerad' is missing."
runuser -u freerad -- test -r "$ISP_RADIUS_CA_FILE" || \
    fail "The FreeRADIUS service account cannot read $ISP_RADIUS_CA_FILE. Use root:freerad ownership and mode 0640."

TARGET_MODULE="$CONFIG_DIR/mods-available/rest_isp_radius"
ENABLED_MODULE="$CONFIG_DIR/mods-enabled/rest_isp_radius"
BACKUP_DIR="/var/backups/isp-radius-freeradius/$(date -u +%Y%m%dT%H%M%SZ)"
mkdir -p "$BACKUP_DIR"
chmod 700 "$BACKUP_DIR"

if [[ -e "$TARGET_MODULE" || -L "$TARGET_MODULE" ]]; then
    cp -a "$TARGET_MODULE" "$BACKUP_DIR/mods-available-rest_isp_radius"
fi
if [[ -e "$ENABLED_MODULE" || -L "$ENABLED_MODULE" ]]; then
    cp -a "$ENABLED_MODULE" "$BACKUP_DIR/mods-enabled-rest_isp_radius"
fi

install -o root -g freerad -m 0640 "$OUTPUT_DIR/rest_isp_radius" "$TARGET_MODULE"
if [[ -L "$ENABLED_MODULE" ]] && [[ "$(readlink "$ENABLED_MODULE")" == "../mods-available/rest_isp_radius" ]]; then
    :
else
    rm -f "$ENABLED_MODULE"
    ln -s ../mods-available/rest_isp_radius "$ENABLED_MODULE"
fi

printf 'Installed REST module: %s\n' "$TARGET_MODULE"
printf 'Enabled REST module: %s\n' "$ENABLED_MODULE"
printf 'Backup directory: %s\n' "$BACKUP_DIR"
printf 'The active virtual server and clients.conf were not modified.\n'
printf 'Next: review %s/REVIEW_BEFORE_INSTALL.md and merge the PAP policy manually.\n' "$OUTPUT_DIR"
