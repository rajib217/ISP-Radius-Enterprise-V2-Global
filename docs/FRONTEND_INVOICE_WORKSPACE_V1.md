# Frontend Invoice Workspace V1

Status: integrated as a read-only operator workspace.

## Routes and APIs

- Invoice detail: `/invoices/{invoiceId}`.
- Detail API: `GET /operator/invoices/{invoice_id}`.
- Printable PDF: `GET /operator/invoices/{invoice_id}/pdf`.
- Permission: `invoices:read`.
- Subscriber billing history links invoice events to the invoice workspace.

## Display behavior

- Uses the stored invoice header and ordered line snapshots, including customer identity, plan labels, quantity, unit price, discount, tax rate, tax amount, line total and invoice totals.
- Monetary values are displayed from the API's decimal strings without browser-side recalculation or rounding.
- Draft invoices are visible as drafts, but PDF export is disabled until issue.
- Issued invoices can be downloaded as printable PDFs.
- Voided invoices remain visible and exportable; the PDF clearly marks the original invoice as VOID and includes recorded void metadata.
- A missing or cross-tenant invoice is handled as unavailable. The browser never supplies a tenant ID.

## Security and financial boundaries

- The route is protected by the existing operator session gate.
- The backend enforces `invoices:read` and derives tenant scope from the authenticated operator session.
- The frontend performs read-only GET requests only. It does not issue, void, edit, allocate, refund or otherwise mutate financial records.
- PDF downloads use same-origin credentials and no-store server responses. The browser does not persist invoice data in local storage.
- The PDF is rendered from the immutable invoice snapshot. The frontend does not recalculate tax, totals, balances or payment state.
- This workspace does not claim statutory tax or jurisdiction-specific fiscal compliance.

See [Invoice API V1](INVOICE_API_V1.md) for the backend contract and document-generation behavior.

## Browser printing

- The workspace offers a browser print action for quick paper copies. The print stylesheet targets A4, removes operator navigation and export controls, expands the invoice table to the printable width and avoids splitting common document sections across pages where possible.
- The server-rendered PDF remains the canonical downloadable document. Browser printing is a convenience rendering of the read-only screen and does not change invoice data or claim statutory fiscal compliance.


## Operator invoice register

The operator register is available at `/invoices`.

- Uses `GET /operator/invoices?status=&limit=50&offset=0` with the existing authenticated same-origin operator API client.
- Supports all, draft, issued and void status filters, text search, sortable columns and bounded server pagination.
- Displays invoice number, subscriber snapshot identity, server-provided total and currency, status, issue/due dates and creation timestamp.
- Links each row to the existing `/invoices/{invoiceId}` read-only detail workspace.
- The overview navigation exposes the register.
- The UI does not create drafts, issue or void invoices, change invoice lines, allocate payments or mutate accounting records.
- Tenant scope and `invoices:read` authorization remain enforced by the backend. No tenant identifier is accepted from the browser.

## Invoice financial position

For issued invoices, the detail workspace also reads:

- `GET /operator/invoices/{invoice_id}/balance` for the authoritative invoice total, net payment allocations, credit-note total, debit-note total and outstanding amount.
- `GET /operator/invoices/{invoice_id}/credit-notes` and `GET /operator/invoices/{invoice_id}/debit-notes` for the immutable adjustment-note history.

All three endpoints are tenant-scoped by the authenticated operator principal. The frontend displays the returned decimal strings and does not calculate the outstanding balance. Requests are independent, so a failure in one read does not hide successful results from the others. Draft and void invoices do not request an outstanding balance because the backend balance contract is limited to issued invoices.

The panel is strictly read-only. It does not create adjustment notes, allocate payments, reverse allocations or otherwise post accounting entries. Payment allocation detail remains available through the payment workspace and subscriber billing history.
