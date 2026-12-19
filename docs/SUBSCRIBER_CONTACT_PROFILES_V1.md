# Subscriber contact profiles v1

## Scope

Migrations 0048 and 0049 provide tenant-scoped encrypted storage and a durable email/phone challenge workflow. Migration 0050 binds SSLCommerz checkout to both verified channels and the exact contact version. A profile update alone never marks a channel verified.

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

A new or changed contact starts unverified. The challenge API and worker deliver an eight-digit one-time code, and the confirmation endpoint updates only the matching channel's verification timestamp after validating the HMAC digest, expiry, attempt count and current contact version. Database guards reject verification timestamp changes outside the dedicated verification transaction context. Updating encrypted contact data always clears both verification timestamps.

## Deployment

Apply migrations 0048, 0049 and 0050 after a verified backup. Deploy the API with the dedicated KMS key and permissions. Test encryption/decryption and key access in staging before production. Existing subscribers have no profile until an authorized operator creates one.


## Verification challenge workflow (migration 0049)

- `POST /operator/subscribers/{subscriber_id}/contact-profile/{channel}/verification-challenge`
- `POST /operator/subscribers/{subscriber_id}/contact-profile/{channel}/verify`

Challenge creation requires an existing encrypted profile. The server decrypts the selected channel only in memory, creates an eight-digit code, stores a keyed HMAC digest and KMS-encrypted delivery code, then returns only a challenge ID and expiry. The code is never returned by the API or written to audit metadata.

Codes expire after ten minutes. Each challenge allows five attempts, and no more than three challenges can be issued for a channel within one hour. A challenge is not verifiable until its delivery worker marks it delivered. Successful confirmation consumes the challenge once and updates only that channel's verification timestamp. Contact changes cancel outstanding challenges and clear both verification timestamps.

Configure `SUBSCRIBER_CONTACT_VERIFICATION_PEPPER` to a random value of at least 32 bytes. The API and worker must use the same pepper and `SUBSCRIBER_CONTACT_KMS_KEY_ID`. Keep both in a secrets manager or root-owned service environment, never in source control.

The email worker uses the existing SMTP host/from settings with TLS. Phone delivery is supported by a fixed HTTPS JSON SMS adapter configured with `SUBSCRIBER_CONTACT_SMS_URL` and `SUBSCRIBER_CONTACT_SMS_TOKEN`. It sends `{to, message, reference}` with Bearer authentication and does not follow redirects. Configure a provider that accepts this contract or implement a provider-specific sender. Without SMS configuration, phone challenges remain queued and phone contacts remain unverified.

Delivery is durable and at-least-once. A provider may receive the same challenge twice if a worker crashes after delivery but before acknowledging the queue lease. The same short-lived code remains valid until consumed, locked, expired or invalidated by a contact update.

## SSLCommerz checkout binding (migration 0050)

The SSLCommerz checkout endpoint accepts an empty JSON object only. It loads the current profile for the payment intent's subscriber and requires both email and phone verification timestamps. Contact values are decrypted server-side and sent to SSLCommerz; the operator cannot override them in the request.

The checkout session stores only the SHA-256 contact digest and the exact contact profile version. The database insert guard checks that both channels are verified. If a contact changes while checkout creation is in progress, the session becomes `unknown` and must be reconciled before another checkout is attempted. Existing created sessions are immutable.

Phone challenges remain queued until a compatible SMS provider is configured. Do not enable SSLCommerz live mode until the provider's delivery contract and official sandbox certification are complete.
