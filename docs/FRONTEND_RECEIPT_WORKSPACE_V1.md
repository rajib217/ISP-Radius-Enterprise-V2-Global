# Frontend Receipt Workspace V1

Status: integrated as a read-only operator workspace over the existing immutable receipt APIs.

## Routes and APIs

- Receipt detail: `/receipts/{sourceType}/{sourceId}`, where source type is `payment` or `refund`.
- Payment receipt snapshot: `GET /operator/payments/{payment_id}/receipt`.
- Refund receipt snapshot: `GET /operator/refunds/{refund_id}/receipt`.
- Printable PDF: `GET /operator/receipts/{receipt_id}/pdf`.
- Permission: `billing:read`.
- Subscriber billing history links an existing receipt number to its source-specific receipt workspace.

## Display behavior

- Displays the receipt number, type, stored amount/currency, subscriber and payer snapshots, payment/refund metadata, source event time, issue time and linked journal reference.
- PDF export downloads the existing server-rendered A4 receipt from the immutable receipt ID returned by the source-specific read endpoint.
- Payment and refund receipts share the same display contract while retaining their distinct source types.
- Receipt rows are not created by opening or reprinting the workspace. It only reads existing receipts.
- If no receipt has been issued for a payment or refund, the billing history shows no receipt link. This workspace does not silently issue one.

## Security and financial boundaries

- The route is protected by the existing operator session gate.
- The backend enforces `billing:read` and derives tenant scope from the authenticated operator session.
- PDF download uses same-origin credentials and no-store responses.
- No browser-side receipt creation, payment/refund mutation, accounting posting, tax calculation or fiscal compliance claim.
- The document explicitly describes itself as an immutable receipt-record reproduction, not a tax invoice or jurisdiction-specific fiscal receipt.

See [Receipt API V1](RECEIPT_API_V1.md) for the backend receipt contract and PDF behavior.

## Browser printing

- The workspace offers a browser print action for quick paper copies. The shared print stylesheet targets A4, removes operator navigation and export controls, and applies print-friendly spacing and contrast.
- The server-rendered PDF remains the canonical downloadable receipt reproduction. Browser printing does not issue or alter a receipt, payment, refund or journal record.
