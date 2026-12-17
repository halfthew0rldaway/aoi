import * as React from "react";
import { ArrowDown, ArrowUp, ArrowUpDown } from "lucide-react";
import { cn } from "@/lib/utils";

export interface DataTableColumn<T> {
  key: string;
  header: string;
  align?: "left" | "right" | "center";
  numeric?: boolean;
  widthClass?: string;
  sortValue?: (row: T) => string | number;
  render: (row: T, index: number) => React.ReactNode;
}

export interface DataTableProps<T> {
  columns: readonly DataTableColumn<T>[];
  rows: readonly T[];
  rowKey: (row: T, index: number) => string;
  emptyMessage?: string;
  compact?: boolean;
  onRowClick?: (row: T) => void;
  footer?: React.ReactNode;
  className?: string;
  ariaLabel?: string;
}

/**
 * Precision Linear/Vercel-inspired operational data table.
 * - Zero vertical borders; crisp horizontal hairlines
 * - Right-aligned tabular numerals for numeric columns
 * - Optional client-side column sorting with accessible aria-sort
 */
export function DataTable<T>({
  columns,
  rows,
  rowKey,
  emptyMessage = "No records available.",
  compact = false,
  onRowClick,
  footer,
  className,
  ariaLabel,
}: DataTableProps<T>) {
  const [sortKey, setSortKey] = React.useState<string | null>(null);
  const [sortDir, setSortDir] = React.useState<"asc" | "desc">("asc");

  const sortedRows = React.useMemo(() => {
    if (!sortKey) return rows;
    const col = columns.find((c) => c.key === sortKey);
    if (!col?.sortValue) return rows;
    const copy = [...rows];
    copy.sort((a, b) => {
      const av = col.sortValue!(a);
      const bv = col.sortValue!(b);
      if (typeof av === "number" && typeof bv === "number") {
        return sortDir === "asc" ? av - bv : bv - av;
      }
      return sortDir === "asc"
        ? String(av).localeCompare(String(bv))
        : String(bv).localeCompare(String(av));
    });
    return copy;
  }, [columns, rows, sortDir, sortKey]);

  const toggleSort = (key: string) => {
    if (sortKey === key) {
      setSortDir((prev) => (prev === "asc" ? "desc" : "asc"));
    } else {
      setSortKey(key);
      setSortDir("asc");
    }
  };

  return (
    <div
      className={cn(
        "w-full overflow-hidden rounded-[var(--radius-md)] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] shadow-[var(--shadow-memphis-md)]",
        className,
      )}
    >
      <div className="w-full overflow-x-auto">
        <table
          aria-label={ariaLabel}
          className="w-full border-collapse text-left text-[13px]"
        >
          <thead>
            <tr className="border-b-2 border-[var(--memphis-ink-border)] bg-[var(--surface-2)]">
              {columns.map((col) => {
                const align = col.align ?? (col.numeric ? "right" : "left");
                const isSorted = sortKey === col.key;
                return (
                  <th
                    key={col.key}
                    scope="col"
                    aria-sort={
                      isSorted
                        ? sortDir === "asc"
                          ? "ascending"
                          : "descending"
                        : undefined
                    }
                    className={cn(
                      "font-mono text-[10.5px] font-medium uppercase tracking-[0.12em] text-[var(--text-muted)] whitespace-nowrap",
                      compact ? "px-3 py-2.5" : "px-4 py-3",
                      align === "right" && "text-right",
                      align === "center" && "text-center",
                      col.widthClass,
                    )}
                  >
                    {col.sortValue ? (
                      <button
                        type="button"
                        onClick={() => toggleSort(col.key)}
                        className={cn(
                          "inline-flex items-center gap-1 transition-colors hover:text-[var(--text-primary)]",
                          align === "right" && "flex-row-reverse",
                        )}
                      >
                        <span>{col.header}</span>
                        {isSorted ? (
                          sortDir === "asc" ? (
                            <ArrowUp className="size-3 text-[var(--accent-soft)]" />
                          ) : (
                            <ArrowDown className="size-3 text-[var(--accent-soft)]" />
                          )
                        ) : (
                          <ArrowUpDown className="size-3 opacity-45" />
                        )}
                      </button>
                    ) : (
                      col.header
                    )}
                  </th>
                );
              })}
            </tr>
          </thead>

          <tbody className="divide-y divide-[var(--border-subtle)]">
            {sortedRows.length === 0 ? (
              <tr>
                <td
                  colSpan={columns.length}
                  className="px-4 py-8 text-center text-xs text-[var(--text-muted)]"
                >
                  {emptyMessage}
                </td>
              </tr>
            ) : (
              sortedRows.map((row, idx) => (
                <tr
                  key={rowKey(row, idx)}
                  onClick={onRowClick ? () => onRowClick(row) : undefined}
                  className={cn(
                    "transition-colors duration-100 hover:bg-[var(--surface-hover)]/65",
                    onRowClick && "cursor-pointer",
                  )}
                >
                  {columns.map((col) => {
                    const align = col.align ?? (col.numeric ? "right" : "left");
                    return (
                      <td
                        key={col.key}
                        className={cn(
                          "align-middle text-[var(--text-primary)]",
                          compact ? "px-3 py-2" : "px-4 py-3",
                          col.numeric && "font-mono-tabular text-xs",
                          align === "right" && "text-right",
                          align === "center" && "text-center",
                          col.widthClass,
                        )}
                      >
                        {col.render(row, idx)}
                      </td>
                    );
                  })}
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>

      {footer && (
        <div className="flex w-full flex-wrap items-center justify-between gap-3 border-t-2 border-[var(--border-default)] bg-[var(--surface-2)]/75 px-4 py-2.5 text-xs text-[var(--text-secondary)]">
          {footer}
        </div>
      )}
    </div>
  );
}
