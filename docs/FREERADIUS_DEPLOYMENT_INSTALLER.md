# FreeRADIUS 3.2 deployment installer

## Purpose

`scripts/deploy_freeradius_3_2.sh` prepares and optionally installs the project's
FreeRADIUS REST module configuration for Ubuntu Server 24.04 LTS (Noble) amd64.

The default mode is **prepare-only**. It renders a review bundle and does not
modify `/etc/freeradius`, start/restart services, change NAS clients or edit the
active virtual server.

## Requirements

- Ubuntu 24.04 LTS amd64 for install mode.
- FreeRADIUS 3.2.x and the distribution `freeradius-rest` package for install mode.
- Python 3.
- A staging API HTTPS origin.
- A CA certificate file readable by the FreeRADIUS service account.
- A synthetic subscriber and isolated staging NAS for later interoperability tests.

Do not put API tokens, subscriber passwords, NAS shared secrets or private keys
in environment variables passed to the script or in generated review files.

## 1. Prepare a review bundle

Place the staging CA certificate at a protected local path. On Ubuntu, the
service account normally needs read access, for example ownership `root:freerad`
and mode `0640`.

Run from the repository root. Because the installer later consumes this
bundle with elevated privileges, create it as root so the directory and files
are root-owned from the start:

~~~bash
sudo env \
  ISP_RADIUS_API_URL=https://staging-api.example.net \
  ISP_RADIUS_CA_FILE=/etc/freeradius/certs/staging-api-ca.pem \
  bash scripts/deploy_freeradius_3_2.sh --prepare-only
~~~

The default output directory is `/tmp/isp-radius-deployment-review`. Override
it with `ISP_RADIUS_OUTPUT_DIR` if needed. The installer rejects symlink output
directories and directories not owned by the user running the current mode.
It applies a private `0700` directory mode and `0600` file modes. Review the
bundle with elevated privileges because the default directory is root-only.

Review the generated files:

- `rest_isp_radius`: rendered REST module with the API origin and CA path.
- `isp-radius-auth.fragment`: PAP-only policy sections to merge into the existing virtual server.
- `clients.conf.example`: example only; never use its placeholder secrets.
- `REVIEW_BEFORE_INSTALL.md`: safety boundaries and manual integration steps.

The API URL must be an HTTPS origin only, with no embedded credentials, path,
query or fragment. Certificate and hostname verification remain enabled.

## 2. Install the REST module

Only after reviewing the generated files, run install mode with the same
root-owned review bundle and matching API/CA settings:

~~~bash
sudo env \
  ISP_RADIUS_API_URL=https://staging-api.example.net \
  ISP_RADIUS_CA_FILE=/etc/freeradius/certs/staging-api-ca.pem \
  bash scripts/deploy_freeradius_3_2.sh --install
~~~

Install mode refuses platforms other than Ubuntu 24.04 Noble amd64 and requires
FreeRADIUS 3.2.x, `rlm_rest.so`, the `freerad` group and a CA file readable by
the `freerad` service account.

It backs up any existing REST module and enabled-module entry under
`/var/backups/isp-radius-freeradius/` before replacing them. It installs the
rendered module under `mods-available` and creates the `mods-enabled` symlink.

**It does not edit `clients.conf` or the active virtual server.** This is
intentional. The PAP policy fragment contains sections that must be merged into
the corresponding sections of the existing `sites-enabled/default` server.
Do not replace the complete default server with the fragment.

## 3. Complete the operator-reviewed integration

1. Back up the existing active virtual-server configuration.
2. Merge the `authorize`, `authenticate` and `accounting` contents from
   `isp-radius-auth.fragment` into the corresponding sections of the existing
   default virtual server. Preserve unrelated existing policy.
3. Add one lab NAS client with its exact source IP and a unique high-entropy
   secret generated and stored locally. Never commit or paste the secret.
4. Confirm the staging API certificate hostname and chain validate from the
   RADIUS host.
5. Run the active configuration check using the actual configuration directory:

   ~~~bash
   sudo freeradius -XC -d /etc/freeradius/3.0
   ~~~

   Use the discovered directory if it differs. Do not install MySQL merely to
   satisfy an unrelated default SQL module reference. Resolve the configuration
   mismatch deliberately and keep PostgreSQL as the project's database.
6. Only after the syntax check passes, perform synthetic staging PAP
   accept/reject, unsupported-method rejection, accounting, API outage and
   TLS-negative tests.

Never enable production debug logging. Never log REST request bodies,
Authorization headers, subscriber passwords or RADIUS shared secrets.

## Security invariants

- Production subscriber authentication remains PAP + Argon2id.
- CHAP, MS-CHAPv2 and EAP remain rejected.
- No plaintext subscriber password or unprotected NT hash is stored.
- No production directory join or external verifier is configured.
- No production NAS/client entry is generated by this installer.
- A failed API request must fail closed; no local or alternate-verifier fallback.

## Test coverage

The installer tests exercise prepare-only rendering, HTTPS URL validation,
origin-only URL validation, absolute CA path validation and security boundaries.
They do not claim a live Ubuntu host install or NAS interoperability. Those remain
separate deployment gates.
