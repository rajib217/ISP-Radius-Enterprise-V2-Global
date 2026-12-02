# Ubuntu Server 24.04 Clean-Host Validation Runbook

## Purpose and scope

This runbook defines the evidence required before treating Ubuntu Server 24.04 LTS (Noble) amd64 as validated on a clean target host. It separates three different claims:

1. **CI package evidence:** Ubuntu packages install and the package-matched container test passes in GitHub Actions.
2. **Clean-host evidence:** a fresh Ubuntu Server VM/host installs the packages, records versions and validates the active FreeRADIUS configuration.
3. **Staging NAS evidence:** a controlled test NAS completes the intended protected PAP/REST flow against a staging API, while unsupported methods are rejected.

Passing one layer does not imply the next. The Samba AD verifier POC remains blocked until the clean-host and staging PAP gates are complete.

## Safety requirements

- Use a fresh disposable Ubuntu Server 24.04 LTS amd64 VM or isolated staging host, not a production RADIUS server.
- Do not connect it to customer NAS devices or production subscriber networks.
- Use a dedicated staging API, synthetic subscriber and lab-only NAS client.
- Never paste RADIUS shared secrets, subscriber passwords, API tokens, private keys, database URLs or machine secrets into tickets, chat, CI logs or committed files.
- Keep credentials in a local protected secret store or root-readable configuration. Do not include them in the evidence bundle.
- Keep the host behind a private management network. Allow RADIUS only from the single lab NAS source address.
- Do not enable CHAP, MS-CHAPv2, EAP or any external verifier. The production policy remains PAP-only with Argon2id verification.

## A. Record the clean host baseline

On a newly installed host, log in using an administrative account and run:

~~~bash
sudo apt-get update
sudo apt-get install -y freeradius freeradius-config freeradius-rest freeradius-utils samba-common-bin winbind
~~~

Capture the OS and package evidence:

~~~bash
mkdir -p "$HOME/radius-validation-evidence"
chmod 700 "$HOME/radius-validation-evidence"
{
  date -Is
  . /etc/os-release
  printf 'OS=%s\nVERSION_ID=%s\nCODENAME=%s\n' "$NAME" "$VERSION_ID" "$VERSION_CODENAME"
  printf 'ARCH=%s\n' "$(dpkg --print-architecture)"
  uname -a
  apt-cache policy freeradius freeradius-config freeradius-rest freeradius-utils freeradius-common samba-common-bin winbind
  dpkg-query -W -f='${binary:Package} ${Version} ${Architecture}\n' \
    freeradius freeradius-config freeradius-rest freeradius-utils freeradius-common samba-common-bin winbind
  freeradius -v
  winbindd --version
  command -v ntlm_auth
  ntlm_auth --version 2>&1 || true
} 2>&1 | tee "$HOME/radius-validation-evidence/host-and-package-inventory.txt"
~~~

Run the repository package/configuration smoke test from a verified checkout:

~~~bash
sudo PACKAGE_INVENTORY_FILE="$HOME/radius-validation-evidence/package-smoke.txt" \
  bash scripts/test_ubuntu_24_04_radius_packages.sh
~~~

The script checks Ubuntu 24.04 Noble, amd64, FreeRADIUS 3.2.x, REST module dependencies, Samba helper presence and the installed active FreeRADIUS configuration. Record its exit status. Do not edit the distro configuration merely to make this smoke test pass; investigate and document any mismatch.

## B. Validate the application deployment configuration

Deploy only the reviewed staging configuration using the repository's deployment instructions. Confirm:

- The REST module is loaded from the installed package.
- The REST endpoint uses HTTPS with certificate and hostname verification enabled.
- The staging API certificate chain and DNS name validate from the RADIUS host.
- The API endpoint is the staging environment, not production.
- The PAP-only policy fragment is included in the intended virtual server and unsupported methods are rejected before any password lookup.
- No debug setting logs request passwords, RADIUS secrets, challenge/response values, authorization headers or API bodies.
- The RADIUS client entry contains only the lab NAS source address and a unique lab-only shared secret.
- Firewall rules allow UDP 1812/1813 only from the lab NAS and management access only from the management network.

Run the active configuration check using the installed configuration directory:

~~~bash
sudo freeradius -XC
~~~

If the host uses a non-default configuration directory, use the exact directory discovered by the package smoke script:

~~~bash
sudo freeradius -XC -d /etc/freeradius/3.0
~~~

Do not assume the example path if the smoke script discovered a different one. Record the exact command and exit status, but sanitize paths if they expose private infrastructure details.

## C. Controlled staging NAS interoperability

Use a dedicated lab NAS and one synthetic subscriber in the staging API. Record NAS model, firmware, source IP, RADIUS destination IP, transport, test timestamp and result. Do not record the shared secret or subscriber password.

Run the following test matrix:

| Test | Expected result |
|---|---|
| Synthetic subscriber, correct PAP password | Access-Accept |
| Same subscriber, incorrect PAP password | Access-Reject |
| Unknown synthetic subscriber | Access-Reject |
| NAS source not configured as a client | No authentication; request dropped/rejected according to server policy |
| CHAP request | Access-Reject |
| MS-CHAPv2 request | Access-Reject |
| EAP request | Access-Reject |
| Valid synthetic accounting Start | Accounting-Response and staging API event |
| Duplicate accounting Start with same identifier | Idempotent application behavior; no duplicate session projection |
| Staging API unavailable | Fail closed; no local-password or alternate-verifier fallback |
| Invalid/untrusted API TLS certificate in isolated negative test | Fail closed; do not disable certificate verification to make the test pass |

Perform negative protocol tests with a controlled packet generator or a test NAS profile, never against customer equipment. Capture only sanitized packet summaries and response codes. Do not retain packet captures containing passwords or RADIUS shared-secret-derived material.

## D. Service lifecycle and operational checks

- Confirm the FreeRADIUS service starts after reboot.
- Confirm the service remains healthy after a controlled staging API restart.
- Confirm failed API calls recover after the staging API returns, without accepting requests during the outage.
- Inspect systemd journal and application logs for secrets.
- Confirm time synchronization and DNS resolution.
- Confirm the host has no unexpected public listener and no route to production networks.
- Record CPU/memory baseline under a small, controlled lab request rate. This is a functional smoke check, not a capacity certification.

## E. Evidence bundle

Store the following sanitized files outside the Git repository:

- `host-and-package-inventory.txt`
- `package-smoke.txt`
- `freeradius-config-check.txt`
- `staging-nas-test-matrix.csv`
- `service-lifecycle-and-failure-recovery.txt`
- `sanitized-log-review.txt`

Before sharing or uploading, inspect every file for credentials, subscriber data, internal IPs/hostnames that should remain private, certificate private material and request attributes. Do not upload raw debug logs or packet captures.

### Result template

| Field | Value |
|---|---|
| Ubuntu release/codename | |
| Architecture | |
| FreeRADIUS package versions | |
| Samba/winbind package versions | |
| Package smoke test | PASS / FAIL |
| Active config check | PASS / FAIL |
| Staging API TLS validation | PASS / FAIL |
| PAP accept/reject | PASS / FAIL |
| CHAP/MS-CHAPv2/EAP rejection | PASS / FAIL |
| Accounting Start | PASS / FAIL |
| API outage fail-closed/recovery | PASS / FAIL |
| Reboot/service lifecycle | PASS / FAIL |
| Secret-free log review | PASS / FAIL |
| NAS model/firmware | |
| Evidence reviewed by/date | |

## Exit criteria

The clean-host gate passes only when all mandatory checks above have recorded results and failures are resolved. The staging NAS gate passes only when correct and incorrect PAP, unsupported-method rejection, accounting, TLS validation and API outage behavior have been demonstrated.

A pass validates the tested Ubuntu host and the specific NAS/firmware/API combination. It does not certify every NAS vendor, production capacity, Samba AD domain integration, MS-CHAPv2, Windows AD or production deployment.

## What happens next

After the clean-host and staging PAP gates pass, continue with the isolated two-authority Samba AD lab in [SAMBA_AD_ISOLATED_VERIFIER_LAB.md](SAMBA_AD_ISOLATED_VERIFIER_LAB.md). Do not implement an external verifier or change the production authentication policy before the mapped-principal handoff and tenant-isolation acceptance criteria pass.
