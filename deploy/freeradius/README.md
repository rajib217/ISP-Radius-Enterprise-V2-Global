# FreeRADIUS 3.2 deployment integration

## Supported authentication boundary

The current subscriber authentication integration supports PAP only. The application verifies the supplied password against its Argon2id hash through the protected REST API. CHAP, MS-CHAPv1/v2 and EAP are not supported and must not be enabled in a NAS profile or advertised by the operator UI.

The virtual-server policy fragment is in `3.2/sites-available/isp-radius-auth`; the REST module instance is in `3.2/mods-available/rest_isp_radius`.

## Install and activate the integration

1. Install a supported FreeRADIUS 3.2.x package and record the exact package version used by the deployment.
2. Configure the REST module instance and its trusted CA file. The REST API certificate must validate for the configured endpoint.
3. Enable the REST module using the distribution's normal module enablement mechanism.
4. Merge the virtual-server policy fragment into the intended active virtual server. The file is a policy fragment, not a complete standalone server configuration.
5. Ensure the active server configuration rejects CHAP, MS-CHAP and EAP attributes before the PAP path, and has no fallback password backend that can accept those requests.
6. Configure NAS clients with unique strong shared secrets and trusted source addresses. Do not derive tenant identity from a client-supplied attribute.
7. Back up the active configuration before changing it.

## Validate the active configuration

Run the validator after the module and virtual-server policy have been enabled and merged into the active configuration:

```bash
FREERADIUS_CONFIG_DIR=/etc/freeradius/3.0 \
  bash scripts/validate_freeradius_3_2.sh
```

For distributions using another configuration directory, set `FREERADIUS_CONFIG_DIR` accordingly. If the executable is not named `freeradius`, set `FREERADIUS_BIN` to its full path.

The validator:
- requires a FreeRADIUS 3.2.x executable;
- runs the server's own `-XC` configuration check against the selected active configuration directory;
- returns a non-zero exit status if the binary, version, configuration directory or active configuration check fails.

A successful syntax check proves only that the selected active configuration parses. It does not prove that the intended policy fragment is enabled, that REST requests reach the API, or that a NAS interoperates correctly. Verify the active virtual server and module links, then perform controlled packet-level tests with PAP and negative CHAP/MS-CHAP/EAP requests before production rollout.

## Operational safety

- Do not enable debug mode on a production server with live subscriber traffic.
- Redact shared secrets, subscriber passwords, REST authorization material and other credentials from logs and support bundles.
- Authentication must fail closed if the REST verifier is unavailable.
- Keep authentication, authorization and accounting policies separate.
- Follow the version-pinned [FreeRADIUS 3.2.12 engineering standard](../docs/FREERADIUS_3_2_REFERENCE_STANDARD.md).
