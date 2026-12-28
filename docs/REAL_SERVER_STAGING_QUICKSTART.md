# Real-server staging quickstart

This runbook gets a clean Ubuntu server ready for a controlled staging test. It is
not a production approval. Use a fresh staging database and a synthetic subscriber;
do not point the first test at live subscriber data or a production NAS.

## Supported baseline

- Ubuntu Server 24.04 LTS, amd64.
- Python 3.12 or newer.
- PostgreSQL 16 or newer.
- FreeRADIUS 3.2.x with the distribution `freeradius-rest` package for the RADIUS test.
- A TLS-terminated staging API hostname and a CA chain trusted by the FreeRADIUS service account.

The repository currently has no automatic migration runner. Migrations must be
applied explicitly and in lexical filename order by a schema-migration role.
The two `0007_*.sql` files are both required.

## 1. Run the non-invasive host preflight

From the repository root:

```bash
bash scripts/server_preflight.sh
```

The script only reports host prerequisites and migration-file presence. It does
not install packages, connect to PostgreSQL, apply migrations, create accounts,
or modify services.

## 2. Install application dependencies

Use a dedicated operating-system account and a virtual environment. Do not run
the API or workers as root.

```bash
sudo apt-get update
sudo apt-get install -y git python3 python3-venv python3-pip postgresql-client
sudo bash scripts/install_api_service.sh
```

Run the installer from the checked-out release directory. It creates the
unprivileged `isp-radius` service account, installs an immutable release under
`/opt/isp-radius/releases/`, creates the virtual environment, points
`/opt/isp-radius/current` at that release, installs the systemd unit and
creates the environment file only if one does not already exist. It does not
start the service or overwrite an existing environment file. Install
development extras only on a dedicated test host if you need pytest/Ruff.

## 3. Prepare PostgreSQL

Use PostgreSQL 16 or newer. For PostgreSQL on the same Ubuntu host,
install and start the distribution server:

```bash
sudo apt-get install -y postgresql postgresql-client
sudo systemctl enable --now postgresql
```

Create separate non-superuser roles for schema migrations and runtime access.
The following commands prompt for passwords instead of putting them in shell
history:

```bash
sudo -u postgres createuser --no-superuser --no-createdb --no-createrole --pwprompt isp_radius_migrator
sudo -u postgres createdb --owner=isp_radius_migrator isp_radius
sudo -u postgres createuser --no-superuser --no-createdb --no-createrole --pwprompt isp_radius_app
```

If PostgreSQL is hosted elsewhere, create equivalent roles and a fresh database
through that provider instead. Keep the migration role's credentials out of the
API service environment. Do not expose PostgreSQL publicly; permit access only
from the application host or private network.

Before applying migrations to any non-empty database, take and verify a backup.
For the first staging test, create a new empty database. Follow
[migrations/README.md](../migrations/README.md) for schema and privilege rules.

Apply migrations with the checksum-tracked runner. It takes a PostgreSQL
advisory lock, applies each file and records its SHA-256 checksum in the same
database transaction. A failed migration rolls back and stops the run. Re-running
the command safely skips unchanged migrations and rejects checksum drift.

```bash
export MIGRATOR_DATABASE_URL='postgresql://MIGRATOR_USER@127.0.0.1:5432/isp_radius'
python3 scripts/migrate.py --check
python3 scripts/migrate.py
python3 scripts/migrate.py --check
psql "$MIGRATOR_DATABASE_URL" -v app_role=isp_radius_app \
  -v migration_role=isp_radius_migrator -v ON_ERROR_STOP=1 \
  -f scripts/grant_runtime_privileges.sql
unset MIGRATOR_DATABASE_URL
```

Use a protected `.pgpass` file or another approved secret mechanism. Do not
put a real password in shell history. The runner is intended for a new empty
staging database. Do not point it at a database previously migrated manually
without first reconciling its schema history and checksums. Never edit an
already-applied migration file; add a new numbered migration instead.

The application role must have only the runtime privileges required by the
schema. Verify the actual grants before starting the API. Do not use the
migration role as the runtime role.

## 4. Start the API in staging

Create a root-owned environment file with mode `0640`, readable only by the
API service group. At minimum, configure:

- `DATABASE_URL`: runtime application role connection string.
- `APP_ENV=staging`.
- `OPERATOR_ALLOWED_ORIGINS`: exact HTTPS operator-console origin(s).
- `SUBSCRIBER_PORTAL_ALLOWED_ORIGINS`: exact HTTPS subscriber-portal origin(s).
- `OPERATOR_MFA_ENFORCED=true`.
- `OPERATOR_COOKIE_SECURE=true`.

Also configure the required encryption/KMS and payment-provider settings only
when those features are being tested. Never copy example keys into staging.
Do not disable MFA or origin checks to make the first boot succeed.

Edit the environment file created by the installer, then start the
service only after the database and all required secrets are configured:

```bash
sudoedit /etc/isp-radius/api.env
sudo systemctl enable --now isp-radius-api
sudo systemctl status isp-radius-api
```

Keep port 8000 bound to loopback. Expose only the TLS reverse proxy publicly.
The API intentionally does not publish interactive OpenAPI documentation.
Check service logs for startup errors without enabling request-body or credential
logging. The unit trusts forwarded headers only from the local reverse proxy.

## 5. Validate database connectivity and API behavior

Confirm that the runtime role can connect and execute a harmless query:

```bash
psql -h 127.0.0.1 -U isp_radius_app -d isp_radius \
  -v ON_ERROR_STOP=1 -c 'SELECT current_database(), current_user;'
```

Use the actual database host and name if they differ. Let `psql` prompt for
the password or use a protected `.pgpass` file; do not put the password in
the command line.

Run the API smoke test from the release directory:

```bash
bash scripts/server_smoke_test.sh
```

It checks liveness, database-backed readiness and the RADIUS capability
response. It does not create subscribers or send RADIUS packets.

Confirm the reverse proxy reaches the API and returns a response. A request to
an unconfigured protected endpoint may correctly return 401, 403 or 503. Do not
treat that alone as a complete health check. Validate operator provisioning,
MFA enrollment, tenant selection and session login using the documented
provisioning workflow before testing privileged endpoints.

## 6. Add FreeRADIUS only after the API test is stable

Install the Ubuntu FreeRADIUS 3.2 packages, including `freeradius-rest`.
Follow [FreeRADIUS deployment installer](FREERADIUS_DEPLOYMENT_INSTALLER.md)
to prepare and review the REST module bundle. Keep the first NAS isolated and
use a synthetic subscriber with a disposable password.

The installer deliberately does not edit `clients.conf` or replace the active
virtual server. Merge only the reviewed PAP policy sections, add the lab NAS
with a unique secret, then run:

```bash
sudo freeradius -XC -d /etc/freeradius/3.0
```

Use the actual configuration directory if the host differs. Test PAP accept,
PAP reject, unsupported-method rejection, accounting start/interim/stop, API
outage fail-closed behavior, and TLS certificate failure. Do not test against a
production NAS until the staging evidence has been reviewed.

## 7. Current limitations

This is a staging path, not a claim of production readiness. Full HA, target
distribution validation, live NAS interoperability, load testing at the target
subscriber scale, backup/restore drills, and an end-to-end production installer
remain deployment gates. The FreeRADIUS installer still requires an operator
to merge policy into the existing virtual server. Keep the first test narrow:
API + PostgreSQL first, then one isolated FreeRADIUS/NAS integration.
