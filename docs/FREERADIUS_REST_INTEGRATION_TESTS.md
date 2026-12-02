# FreeRADIUS REST integration test

## Purpose

The repository includes a repeatable integration test that runs the actual production REST module and PAP-only policy fragment against two runtimes: a digest-pinned upstream FreeRADIUS container and an Ubuntu 24.04 image built from the exact FreeRADIUS package versions installed by the native Ubuntu CI job. It checks that each configuration parses and that RADIUS packets exercise the expected HTTP REST requests and response mapping.

## Pinned test runtime

The CI test currently pins the image freeradius/freeradius-server:3.2.11 at sha256:41846934e7c38c17ac43be6a9e66413849a63d76d6457c1683822063f8392219. This is the latest published 3.2 release at the time this test was added. The project's engineering reference remains the version-pinned 3.2.12 documentation set. These are deliberately recorded separately: documentation version is not a claim that a 3.2.12 server release or image has been tested.

Update the test image only as a deliberate dependency change. Record the exact image tag and digest in CI output when the runtime is updated.

## Runtime matrix\n\n- Upstream reference runtime: the pinned FreeRADIUS 3.2.11 image and digest described above.\n- Initial deployment package runtime: Ubuntu 24.04 Noble packages (`freeradius`, `freeradius-config`, `freeradius-rest`, and `freeradius-utils`). CI captures the installed package versions on the native `ubuntu-24.04` runner, builds a clean Ubuntu 24.04 test image with those exact versions, and runs the same policy integration harness against `/etc/freeradius/3.0`. This validates the project's actual REST/PAP policy against the target package build, not just the package's default configuration.\n\n## What the integration test covers

- Uses the actual deploy/freeradius/3.2/mods-available/rest_isp_radius module configuration. For the isolated test only, it changes HTTPS to loopback HTTP and disables the TLS block. Production configuration remains HTTPS with certificate and hostname verification.
- Wraps the actual deploy/freeradius/3.2/sites-available/isp-radius-auth policy fragment in a dedicated test virtual server.
- Runs FreeRADIUS' own -XC configuration check against the generated active configuration.
- Sends a PAP Access-Request with a correct password and verifies Access-Accept.
- Sends a PAP Access-Request with an incorrect password and verifies Access-Reject.
- Sends CHAP, MS-CHAPv2 and EAP requests and verifies that the PAP-only policy rejects them.
- Sends an accounting Start packet and verifies Accounting-Response.
- Uses a local deterministic mock HTTP API. It checks the exact username, password, NAS source IP and accounting fields expected by the application's REST endpoints.
- Logs only the HTTP request line and status, never request bodies, so the test password is not written to the mock API log.

## Run locally

Requirements: Docker and Python 3.

From the repository root:

~~~bash
bash scripts/test_freeradius_rest_integration.sh
~~~

The test uses loopback ports TCP 18080, UDP 18120 and UDP 18130. Ensure these ports are free before running it.

## What this test does not prove

- It does not test the production API against PostgreSQL. Existing application and PostgreSQL integration tests cover those API/repository paths separately.
- It does not test a physical MikroTik, Juniper or other vendor NAS.
- It does not validate the production TLS certificate chain or reverse-proxy deployment.
- It does not establish support for CHAP, MS-CHAPv2 or EAP. Those methods are explicitly expected to be rejected.
- It does not prove a domain join or MS-CHAPv2 verifier operation. Samba/winbind packages are inventoried separately; no domain is joined in CI.\n- The Ubuntu image reproduces the exact FreeRADIUS package versions installed during that CI run, but it is still an isolated container test. A clean physical/VM target-host installation and staging NAS test remain required before production rollout.

## Release gate

A passing CI run proves that the pinned FreeRADIUS runtime parses the generated configuration and that the PAP-only REST request/response flow works against the deterministic mock service. Production rollout still requires a staging NAS test over the intended protected transport and target distribution.
