"use client";

import { useMemo, useState, type ReactNode } from "react";

export type OperatorSortValue = string | number | Date | null | undefined;

export type OperatorColumn<T> = {
  id: string;
  header: string;
  cell: (row: T) => ReactNode;
  sortValue?: (row: T) => OperatorSortValue;
  searchable?: boolean;
  align?: "start" | "center" | "end";
  mobileLabel?: string;
  hideOnMobile?: boolean;
  className?: string;
};

type OperatorDataTableProps<T> = {
  rows: T[];
  columns: OperatorColumn<T>[];
  getRowId: (row: T) => string;
  getSearchText?: (row: T) => string;
  searchPlaceholder?: string;
  pageSizeOptions?: number[];
  initialPageSize?: number;
  loading?: boolean;
  error?: string | null;
  emptyTitle?: string;
  emptyDescription?: string;
  toolbarActions?: ReactNode;
  rowActions?: (row: T) => ReactNode;
};

type SortState = { columnId: string; direction: "asc" | "desc" } | null;

function compareValues(a: OperatorSortValue, b: OperatorSortValue): number {
  if (a == null && b == null) return 0;
  if (a == null) return 1;
  if (b == null) return -1;
  const left = a instanceof Date ? a.getTime() : a;
  const right = b instanceof Date ? b.getTime() : b;
  if (typeof left === "number" && typeof right === "number") return left - right;
  return String(left).localeCompare(String(right), undefined, {
    numeric: true,
    sensitivity: "base",
  });
}

function alignmentClass(align: OperatorColumn<unknown>["align"]): string {
  if (align === "end") return "text-right";
  if (align === "center") return "text-center";
  return "text-left";
}

export function OperatorDataTable<T>({
  rows,
  columns,
  getRowId,
  getSearchText,
  searchPlaceholder = "Search records",
  pageSizeOptions = [10, 25, 50, 100],
  initialPageSize = 10,
  loading = false,
  error = null,
  emptyTitle = "No records found",
  emptyDescription = "There are no records to display yet.",
  toolbarActions,
  rowActions,
}: OperatorDataTableProps<T>) {
  const [query, setQuery] = useState("");
  const [sort, setSort] = useState<SortState>(null);
  const [pageSize, setPageSize] = useState(initialPageSize);
  const [page, setPage] = useState(0);

  const filteredRows = useMemo(() => {
    const normalized = query.trim().toLocaleLowerCase();
    if (!normalized) return rows;
    return rows.filter((row) => {
      const searchable = getSearchText
        ? getSearchText(row)
        : columns
            .filter((column) => column.searchable !== false)
            .map((column) => {
              const value = column.sortValue?.(row);
              return value == null ? "" : String(value);
            })
            .join(" ");
      return searchable.toLocaleLowerCase().includes(normalized);
    });
  }, [columns, getSearchText, query, rows]);

  const sortedRows = useMemo(() => {
    if (!sort) return filteredRows;
    const column = columns.find((item) => item.id === sort.columnId);
    if (!column?.sortValue) return filteredRows;
    return [...filteredRows].sort((a, b) => {
      const result = compareValues(column.sortValue?.(a), column.sortValue?.(b));
      return sort.direction === "asc" ? result : -result;
    });
  }, [columns, filteredRows, sort]);

  const pageCount = Math.max(1, Math.ceil(sortedRows.length / pageSize));
  const currentPage = Math.min(page, pageCount - 1);
  const visibleRows = sortedRows.slice(currentPage * pageSize, (currentPage + 1) * pageSize);
  const firstResult = sortedRows.length === 0 ? 0 : currentPage * pageSize + 1;
  const lastResult = Math.min((currentPage + 1) * pageSize, sortedRows.length);

  function toggleSort(column: OperatorColumn<T>) {
    if (!column.sortValue) return;
    setSort((current) =>
      current?.columnId === column.id
        ? { columnId: column.id, direction: current.direction === "asc" ? "desc" : "asc" }
        : { columnId: column.id, direction: "asc" },
    );
    setPage(0);
  }

  return (
    <section className="w-full" aria-label="Data table">
      <div className="mb-4 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <label className="relative block w-full sm:max-w-sm">
          <span className="sr-only">Search records</span>
          <span className="pointer-events-none absolute inset-y-0 left-3 flex items-center text-base-content/40" aria-hidden="true">⌕</span>
          <input
            type="search"
            value={query}
            onChange={(event) => { setQuery(event.target.value); setPage(0); }}
            placeholder={searchPlaceholder}
            className="h-10 w-full rounded-xl border border-default-200 bg-surface pl-9 pr-3 text-sm text-foreground outline-none transition placeholder:text-base-content/40 focus:border-primary focus:ring-2 focus:ring-primary/15"
          />
        </label>
        {toolbarActions && <div className="flex flex-wrap items-center gap-2">{toolbarActions}</div>}
      </div>

      {error ? (
        <div role="alert" className="rounded-xl border border-danger/30 bg-danger/5 px-4 py-5 text-sm text-danger">
          <p className="font-semibold">Unable to load records</p>
          <p className="mt-1 text-danger/80">{error}</p>
        </div>
      ) : loading ? (
        <div role="status" aria-live="polite" className="space-y-3 py-2">
          <span className="sr-only">Loading records</span>
          {Array.from({ length: 4 }, (_, index) => (
            <div key={index} className="h-14 animate-pulse rounded-xl bg-base-200" />
          ))}
        </div>
      ) : sortedRows.length === 0 ? (
        <div className="rounded-2xl border border-dashed border-base-300 px-6 py-12 text-center">
          <div className="mx-auto mb-3 grid size-11 place-items-center rounded-xl bg-base-200 text-xl text-base-content/40" aria-hidden="true">⌕</div>
          <h3 className="text-sm font-bold text-foreground">{query ? "No matching records" : emptyTitle}</h3>
          <p className="mx-auto mt-1 max-w-sm text-xs leading-5 text-base-content/55">
            {query ? "Try a different search term or clear your search." : emptyDescription}
          </p>
          {query && <button type="button" onClick={() => setQuery("")} className="mt-3 text-xs font-semibold text-primary hover:underline">Clear search</button>}
        </div>
      ) : (
        <>
          <div className="hidden overflow-x-auto rounded-xl border border-default-200 md:block">
            <table className="w-full border-collapse text-left text-sm">
              <thead className="bg-base-200/70 text-[11px] font-bold uppercase tracking-wider text-base-content/60">
                <tr>
                  {columns.filter((column) => !column.hideOnMobile).map((column) => {
                    const activeSort = sort?.columnId === column.id ? sort : null;
                    return (
                      <th key={column.id} scope="col" aria-sort={activeSort ? (activeSort.direction === "asc" ? "ascending" : "descending") : column.sortValue ? "none" : undefined} className={`whitespace-nowrap px-4 py-3 ${alignmentClass(column.align)}`}>
                        {column.sortValue ? (
                          <button type="button" onClick={() => toggleSort(column)} className="inline-flex items-center gap-1.5 rounded font-bold hover:text-foreground focus-visible:outline-primary">
                            {column.header}<span aria-hidden="true">{activeSort ? (activeSort.direction === "asc" ? "↑" : "↓") : "↕"}</span>
                            <span className="sr-only">{activeSort ? `, sorted ${activeSort.direction}ending` : ", sort"}</span>
                          </button>
                        ) : column.header}
                      </th>
                    );
                  })}
                  {rowActions && <th scope="col" className="px-4 py-3 text-right">Actions</th>}
                </tr>
              </thead>
              <tbody className="divide-y divide-base-300">
                {visibleRows.map((row) => (
                  <tr key={getRowId(row)} className="transition-colors hover:bg-base-200/40">
                    {columns.filter((column) => !column.hideOnMobile).map((column) => (
                      <td key={column.id} className={`px-4 py-3.5 text-foreground ${alignmentClass(column.align)} ${column.className ?? ""}`}>{column.cell(row)}</td>
                    ))}
                    {rowActions && <td className="px-4 py-3.5 text-right">{rowActions(row)}</td>}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className="grid gap-3 md:hidden">
            {visibleRows.map((row) => (
              <article key={getRowId(row)} className="rounded-xl border border-default-200 bg-surface p-4 shadow-sm">
                <dl className="grid grid-cols-1 gap-3">
                  {columns.filter((column) => !column.hideOnMobile).map((column) => (
                    <div key={column.id} className="flex items-start justify-between gap-4">
                      <dt className="shrink-0 text-xs font-medium text-base-content/55">{column.mobileLabel ?? column.header}</dt>
                      <dd className={`min-w-0 text-right text-sm text-foreground ${column.className ?? ""}`}>{column.cell(row)}</dd>
                    </div>
                  ))}
                </dl>
                {rowActions && <div className="mt-3 flex justify-end border-t border-base-300 pt-3">{rowActions(row)}</div>}
              </article>
            ))}
          </div>
        </>
      )}

      {!loading && !error && sortedRows.length > 0 && (
        <div className="mt-4 flex flex-col gap-3 border-t border-base-300 pt-4 text-xs text-base-content/60 sm:flex-row sm:items-center sm:justify-between">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
            <span aria-live="polite">Showing <strong className="text-foreground">{firstResult}–{lastResult}</strong> of <strong className="text-foreground">{sortedRows.length}</strong></span>
            <label className="flex items-center gap-2">
              Rows per page
              <select value={pageSize} onChange={(event) => { setPageSize(Number(event.target.value)); setPage(0); }} className="h-8 rounded-lg border border-default-200 bg-surface px-2 text-foreground">
                {pageSizeOptions.map((size) => <option key={size} value={size}>{size}</option>)}
              </select>
            </label>
          </div>
          <nav aria-label="Table pagination" className="flex items-center gap-2">
            <button type="button" disabled={currentPage === 0} onClick={() => setPage(0)} className="rounded-lg border border-default-200 px-2.5 py-2 font-semibold text-foreground disabled:cursor-not-allowed disabled:opacity-35">First</button>
            <button type="button" disabled={currentPage === 0} onClick={() => setPage((value) => Math.max(0, value - 1))} className="rounded-lg border border-default-200 px-2.5 py-2 font-semibold text-foreground disabled:cursor-not-allowed disabled:opacity-35">Previous</button>
            <span className="min-w-16 text-center tabular-nums">Page {currentPage + 1} / {pageCount}</span>
            <button type="button" disabled={currentPage >= pageCount - 1} onClick={() => setPage((value) => Math.min(pageCount - 1, value + 1))} className="rounded-lg border border-default-200 px-2.5 py-2 font-semibold text-foreground disabled:cursor-not-allowed disabled:opacity-35">Next</button>
            <button type="button" disabled={currentPage >= pageCount - 1} onClick={() => setPage(pageCount - 1)} className="rounded-lg border border-default-200 px-2.5 py-2 font-semibold text-foreground disabled:cursor-not-allowed disabled:opacity-35">Last</button>
          </nav>
        </div>
      )}
    </section>
  );
}
