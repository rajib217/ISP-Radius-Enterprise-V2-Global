# Operator Data Table V1

Status: Reusable frontend foundation. No subscriber, session, device, invoice, or payment records are fabricated by this component.

## Component

`frontend/src/components/operator-data-table.tsx` exports the generic `OperatorDataTable<T>` and `OperatorColumn<T>` types.

## Capabilities

- Typed column definitions with explicit cell rendering and optional sort values.
- Case-insensitive global search. Supply `getSearchText` when the API model has a canonical searchable representation; otherwise columns with `searchable !== false` and a `sortValue` are included.
- Ascending/descending sorting with keyboard-operable buttons and semantic `aria-sort` states.
- Client-side pagination with configurable page sizes and first, previous, next and last controls.
- Responsive desktop table and mobile record cards.
- Loading, error, empty and no-search-results states.
- Optional toolbar and per-row action slots.
- Stable row identity supplied by the caller through `getRowId`.

## Example integration

```tsx
type SubscriberSummary = {
  id: string;
  username: string;
  status: "active" | "suspended";
  createdAt: string;
};

const columns: OperatorColumn<SubscriberSummary>[] = [
  { id: "username", header: "Username", cell: (row) => row.username, sortValue: (row) => row.username },
  { id: "status", header: "Status", cell: (row) => row.status, sortValue: (row) => row.status },
  { id: "created", header: "Created", cell: (row) => row.createdAt, sortValue: (row) => row.createdAt },
];

<OperatorDataTable
  rows={apiResponse.items}
  columns={columns}
  getRowId={(row) => row.id}
  getSearchText={(row) => `${row.username} ${row.status}`}
  loading={isLoading}
  error={loadError}
/>
```

## Data and API boundaries

- The caller owns data fetching, authorization, tenant scoping, filtering contracts and error recovery.
- This V1 component performs search, sort and pagination over the rows already supplied to it. It is appropriate for bounded result sets.
- Large subscriber inventories must use backend-driven pagination, filtering and sorting. A future server-mode adapter should pass query state to the API rather than loading the full tenant inventory into the browser.
- Never use this component to manufacture operational totals, subscriber identities, session state, payment state or network telemetry.
- Row actions must be permission-gated by the caller and independently authorized by the backend.
- Keep secrets, database credentials and provider credentials out of browser props.

## Accessibility

- Search and page-size controls have labels.
- Sort controls are keyboard operable and announce sort state.
- Table headers use semantic `th` and `scope` attributes.
- Pagination is a labelled navigation region; result counts use a polite live region.
- Loading and error states are announced to assistive technology.
- Focus-visible styling is inherited from the project design tokens.
