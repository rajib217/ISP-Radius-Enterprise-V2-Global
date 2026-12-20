# SSLCommerz Sandbox Certification and Reconciliation Runbook

**Status:** preparation checklist only. This document is not evidence of provider certification. Certification requires an authorized SSLCommerz sandbox merchant account and observed provider responses.

## Safety gates

- Use SSLCommerz sandbox credentials only.
- Keep `SSLCOMMERZ_LIVE_ENABLED=false` throughout sandbox testing.
- Never place store passwords, API tokens, customer contact details, raw IPN bodies or unredacted provider responses in Git, issue comments or CI artifacts.
- Use the platform-owned HTTPS callback URL configured by `SSLCOMMERZ_PUBLIC_BASE_URL`.
- Confirm sandbox credentials can redirect only to `sandbox.sslcommerz.com` and live credentials only to `securepay.sslcommerz.com`, using standard HTTPS port 443.
- Verify that the callback is reachable from SSLCommerz sandbox infrastructure before running provider scenarios.
- Use test subscribers with both email and phone contact channels verified through the contact challenge workflow.
- Record all timestamps in UTC and retain only redacted evidence.

## Required sandbox scenarios

| ID | Scenario | Expected result |
|---|---|---|
| SC-01 | Create hosted checkout for a pending intent with both subscriber contact channels verified | Checkout session is created from server-owned amount/order/currency and verified profile contacts. |
| SC-02 | Attempt checkout with missing or unverified email/phone | API rejects the request before any provider checkout call. |
| SC-03 | Supply email/phone in checkout request body | API rejects the override; no caller-supplied contact is used. |
| SC-04 | Receive a valid risk-level-0 IPN and successful Order Validation API response | Exact tenant/account/order/amount/currency/transaction facts are matched and one payment is posted. |
| SC-05 | Replay the same valid IPN | Existing payment is returned as duplicate; no second payment or ledger posting. |
| SC-06 | Receive a valid risk-level-1 IPN | Durable risk review is created; payment intent and ledger remain unchanged. |
| SC-07 | Request review, clear it with a different operator, then release | Only the approved immutable evidence is passed to the verified-payment processor; one payment is posted. |
| SC-08 | Replay risk-level-1 IPN and repeat release after successful release | Existing released payment is returned as duplicate; no second ledger posting. |
| SC-09 | Invalid, expired, mismatched or malformed validation evidence | No payment is posted; response is rejected and evidence is retained only as allowed by the lifecycle. |
| SC-10 | Duplicate validation ID with different validated payload | Conflict is rejected; original evidence is unchanged. |
| SC-11 | Browser success/fail/cancel return without a valid server-side IPN | Intent and ledger are not changed. |
| SC-12 | Timeout or ambiguous provider checkout response | Checkout session becomes `unknown`; do not blindly create another provider session. Reconcile with SSLCommerz first. |
| SC-13 | Subscriber contact changes while checkout is being created | The in-progress session becomes `unknown`; no checkout URL is returned. |
| SC-14 | Disable merchant account or rotate credentials during operations | New checkout/IPN processing fails closed against inactive or mismatched account/credential binding. |
| SC-15 | Sandbox credentials receive a live checkout redirect, or live credentials receive a sandbox redirect | Client rejects the provider response; no cross-environment redirect is returned. |
| SC-16 | Send an IPN larger than 32 KiB, including a chunked body without a trustworthy Content-Length | API stops reading at the configured bound and returns HTTP 413 before provider validation. |
| SC-17 | Provider returns a checkout URL on a non-standard port or an unapproved hostname | Client rejects the URL; no redirect is exposed to the subscriber. |

## Evidence record

Create one record per scenario with:

- Scenario ID and pass/fail result
- UTC start/end time
- Repository commit SHA and deployed build identifier
- Sandbox merchant account identifier, redacted
- Payment intent ID and provider order reference
- Provider validation ID and bank transaction ID, redacted where required
- API response status and outcome
- Risk-review ID and decision actors for risk-level-1
- Payment ID, payment number and posted journal entry ID, if confirmed
- Duplicate/replay result
- Redacted provider portal evidence or screenshot reference
- Operator and reviewer signoff

Do not store full names, email addresses, phone numbers, store passwords, bearer tokens, raw IPN payloads or full validation responses in the evidence record.

## Reconciliation procedure

1. Locate the tenant-scoped payment intent and durable checkout session using the internal intent ID and provider order reference.
2. If checkout status is `unknown`, do not create a replacement intent or provider session. Search the SSLCommerz merchant portal by the exact `tran_id` and creation window; confirm whether a session or transaction exists before taking any further action.
3. If the provider confirms no session was created, record the portal evidence and follow the approved internal procedure for creating a fresh payment intent. Never reset or mutate the immutable `unknown` checkout row.
4. If a transaction exists, obtain its provider validation ID and run the normal dedicated IPN/Order Validation API path. Do not manually construct a verified event or update the payment ledger.
5. Compare the provider order reference, validation ID, bank transaction ID, amount, currency, store/account, environment and transaction timestamp with the immutable intent and stored validation evidence.
6. For risk-level-1 transactions, confirm the review status and two-person decision trail. A cleared review is not a payment; the controlled release action must complete successfully.
7. Confirm exactly one payment, one matching payment-intent confirmation and one balanced posted journal entry. Check duplicate provider events do not create another payment.
8. Record the reconciliation result and retain redacted evidence. Escalate mismatches; never edit immutable payment evidence to force a match.

## Production enablement checklist

Production activation is a separate, explicit approval:

- [ ] SSLCommerz has accepted the sandbox certification evidence and activated the live merchant account.
- [ ] Production callback URL is HTTPS, reachable and protected by the expected network/security controls.
- [ ] Live merchant credentials are stored in the tenant-bound KMS-backed credential store and credential rotation is tested.
- [ ] Production contact verification delivery is operational for both email and SMS.
- [ ] Duplicate IPN, risk-level-1 review, reconciliation, DLQ/alerting and incident runbooks are operational.
- [ ] Finance has reconciled sandbox and production ledger behavior.
- [ ] Security and operations sign off on the deployment and rollback plan.
- [ ] An authorized owner explicitly approves setting `SSLCOMMERZ_LIVE_ENABLED=true`.

Until every gate is complete, live processing must remain disabled.
