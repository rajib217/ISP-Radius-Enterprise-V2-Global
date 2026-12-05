# Accounting Configuration API v1

Status: implementation in progress on `feature/accounting-configuration-v1`.

## Purpose

Provide an authenticated operator workflow for configuring tenant chart-of-accounts records and the posting profiles required by invoice and payment posting. No manual SQL is required for these setup tasks.

The tenant is always derived from the authenticated operator session. A client cannot supply or override `tenant_id`.

## Chart of accounts

- `GET /operator/accounting/accounts?limit=100&offset=0&currency=BDT&account_type=asset&is_active=true`
- `POST /operator/accounting/accounts`
- `PATCH /operator/accounting/accounts/{account_id}`

Create body:

```json
{
  "code": "1100-AR",
  "name": "Accounts Receivable",
  "account_type": "asset",
  "currency": "BDT"
}
```

Supported account types: `asset`, `liability`, `equity`, `revenue`, `expense`.

Account codes are normalized to uppercase and limited to 2-32 characters from letters, digits, dot, underscore and hyphen. Account names are trimmed and limited to 2-160 characters. Currency is exactly three uppercase letters.

Update body accepts only `name` and/or `is_active`. Account code, type, currency, control-account flag and identity are immutable through this API. Accounts cannot be deleted. An account referenced by an invoice or payment posting profile cannot be deactivated.

## Posting profiles

- `GET /operator/accounting/posting-profiles`
- `PUT /operator/accounting/posting-profiles/invoices/{currency}`
- `PUT /operator/accounting/posting-profiles/payments/{currency}/{channel}`

Invoice profile body:

```json
{
  "receivable_account_id": "UUID",
  "service_revenue_account_id": "UUID",
  "tax_payable_account_id": null
}
```

Required types:
- Receivable: active asset account.
- Service revenue: active revenue account.
- Optional tax payable: active liability account.
- All accounts must belong to the authenticated tenant and match the profile currency. Account IDs must be distinct.

Payment profile body:

```json
{
  "settlement_account_id": "UUID",
  "customer_credit_account_id": "UUID"
}
```

Required types:
- Settlement: active asset account.
- Customer credit: active liability account.
- Both accounts must belong to the authenticated tenant, match the profile currency and be distinct.

Supported payment channels: `cash`, `bank_transfer`, `mobile_financial_service`, `gateway`.

PUT is an idempotent replacement of the selected tenant/currency (and payment channel) profile. Existing posted journals are not modified when a profile changes; profiles affect subsequent financial postings only.

## Authorization and audit

- Reads require `billing:read`.
- Creates, updates and profile changes require `billing:write`, origin validation and CSRF.
- Every successful mutation writes an operator audit event in the same database transaction.
- Unique-code conflicts and database integrity failures return conflict responses.
- Cross-tenant account references fail closed.
- Posting profile account rows are locked in deterministic order during validation. Account deactivation takes the same row lock and is rejected while a profile references the account.

## Deliberate exclusions

- Arbitrary account deletion, account type/currency/code changes and account merges.
- Editing historical journal lines or changing a posted journal's account.
- Tax-rate/policy setup, fiscal periods, bank-provider credentials and gateway configuration.
- Multi-operator approval workflow for chart changes.
- Bulk chart-of-accounts import and vendor-specific accounting templates.
