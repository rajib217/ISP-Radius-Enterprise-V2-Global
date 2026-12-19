# Subscriber contact profiles v1

## Scope

Migration 0048 and the operator API provide tenant-scoped encrypted storage for subscriber email and phone. This milestone deliberately does not mark either channel verified. A profile update is not proof that the subscriber controls the supplied address or number.

## API

- `PUT /operator/subscribers/{subscriber_id}/contact-profile`
- `GET /operator/subscribers/{subscriber_id}/contact-profile`

The write body contains exactly `email` and `phone`. Email is normalized to lowercase. Phone formatting spaces, parentheses and hyphens are removed. Both values are encrypted before persistence. Unknown fields, duplicate JSON keys and malformed values are rejected.

The write response contains masked values, contact version and `verification_required: true`. The read response contains masked values, verification booleans/timestamps and update time. Neither response includes plaintext contact data.

The API requires the normal operator session, CSRF and origin validation, plus the dedicated `subscribers:contacts:read` or `subscribers:contacts:write` permission. Owner, admin, billing and support roles receive these permissions by default. Every query is scoped by the authenticated tenant.

## Encryption and key management

AES-256-GCM encrypts a canonical JSON object containing email and phone. Each version uses a fresh data key and nonce. AWS KMS wraps the data key. The KMS encryption context is:

- `application=isp-radius-enterprise`
- `purpose=subscriber-contact-profiles`
- `schema=v1`

Authenticated additional data binds ciphertext to tenant ID, subscriber ID and contact version. Configure `SUBSCRIBER_CONTACT_KMS_KEY_ID` and least-privilege KMS permissions. The API requires KMS GenerateDataKey and Decrypt. Install the `aws-kms` optional dependency.

Do not log request bodies, decrypted profile objects, KMS plaintext keys or raw email/phone values. Audit events include only the subscriber identifier, contact version and changed field names.

## Verification boundary

A new or changed contact starts unverified. Database guards reject direct verification timestamp changes unless the dedicated verification transaction context is present. Updating encrypted contact data always clears both verification timestamps. The verification challenge and delivery workflow is a separate required milestone; this API does not provide that workflow and checkout must not infer verification from profile existence.

## Deployment

Apply migration 0048 after a verified backup. Deploy the API with the dedicated KMS key and permissions. Test encryption/decryption and key access in staging before production. Existing subscribers have no profile until an authorized operator creates one.
