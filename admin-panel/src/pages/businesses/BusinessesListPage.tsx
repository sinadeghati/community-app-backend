import { Link, useLocation, useNavigate } from "react-router-dom";
import { useCallback, useEffect, useRef, useState } from "react";
import { apiFetch, type Paginated } from "../../api";
import { DataTable, StatusBanner } from "../adminShared";
import {
  buildBusinessListEndpoint,
  STATUS_OPTIONS,
  type BusinessListRow,
} from "./types";

const BULK_ACTIONS = [
  { value: "publish", label: "Publish", statusLabel: "Published" },
  { value: "draft", label: "Move to Draft", statusLabel: "Draft" },
  { value: "hide", label: "Hide", statusLabel: "Hidden" },
] as const;

type BulkAction = (typeof BULK_ACTIONS)[number]["value"];

type BulkStatusResult = {
  target_status: string;
  updated: number;
  skipped: number;
  failed: { id: number; reason: string }[];
};

export default function BusinessesListPage() {
  const navigate = useNavigate();
  const location = useLocation();
  const [search, setSearch] = useState("");
  const [city, setCity] = useState("");
  const [status, setStatus] = useState("");
  const [page, setPage] = useState(1);
  const [rows, setRows] = useState<BusinessListRow[]>([]);
  const [count, setCount] = useState(0);
  const [hasNext, setHasNext] = useState(false);
  const [hasPrev, setHasPrev] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [selectedIds, setSelectedIds] = useState<Set<number>>(new Set());
  const [allMatching, setAllMatching] = useState(false);
  const [bulkAction, setBulkAction] = useState<BulkAction | "">("");
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [applying, setApplying] = useState(false);
  const selectAllRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    const state = location.state as { message?: string } | null;
    if (state?.message) {
      setMessage(state.message);
      window.history.replaceState({}, document.title);
    }
  }, [location.state]);

  const load = useCallback(() => {
    setLoading(true);
    setError("");
    return apiFetch<Paginated<BusinessListRow>>(
      buildBusinessListEndpoint({ page, search, city, status })
    )
      .then((data) => {
        setRows(data.results);
        setCount(data.count);
        setHasNext(Boolean(data.next));
        setHasPrev(Boolean(data.previous));
      })
      .catch((e) => setError(e instanceof Error ? e.message : String(e)))
      .finally(() => setLoading(false));
  }, [page, search, city, status]);

  useEffect(() => {
    load();
  }, [load]);

  useEffect(() => {
    setSelectedIds(new Set());
    setAllMatching(false);
  }, [search, city, status]);

  const pageIds = rows.map((row) => row.id);
  const selectedOnPage = pageIds.filter((id) => selectedIds.has(id)).length;
  const pageFullySelected =
    pageIds.length > 0 && (allMatching || selectedOnPage === pageIds.length);
  const selectedCount = allMatching ? count : selectedIds.size;
  const chosenAction = BULK_ACTIONS.find((option) => option.value === bulkAction);

  useEffect(() => {
    if (selectAllRef.current) {
      selectAllRef.current.indeterminate =
        !allMatching && selectedOnPage > 0 && selectedOnPage < pageIds.length;
    }
  }, [allMatching, pageIds.length, selectedOnPage]);

  const applyFilters = () => {
    setPage(1);
    load();
  };

  const togglePage = (checked: boolean) => {
    if (!checked && allMatching) {
      setAllMatching(false);
      setSelectedIds(new Set());
      return;
    }
    setAllMatching(false);
    setSelectedIds((current) => {
      const next = new Set(current);
      pageIds.forEach((id) => {
        if (checked) next.add(id);
        else next.delete(id);
      });
      return next;
    });
  };

  const toggleRow = (id: number, checked: boolean) => {
    setSelectedIds((current) => {
      const next = allMatching ? new Set(pageIds) : new Set(current);
      if (checked) next.add(id);
      else next.delete(id);
      return next;
    });
    setAllMatching(false);
  };

  const applyBulk = async () => {
    if (!chosenAction || selectedCount === 0) return;
    setApplying(true);
    setError("");
    setMessage("");
    const body = allMatching
      ? {
          action: chosenAction.value,
          selection: "filters",
          filters: {
            search: search.trim(),
            city: city.trim(),
            status,
          },
        }
      : {
          action: chosenAction.value,
          selection: "ids",
          ids: Array.from(selectedIds),
        };
    try {
      const result = await apiFetch<BulkStatusResult>("/admin/businesses/bulk-status/", {
        method: "POST",
        body: JSON.stringify(body),
      });
      const failedIds = result.failed.map((item) => item.id);
      const failureText = failedIds.length ? ` Failed IDs: ${failedIds.join(", ")}.` : "";
      setMessage(
        `Updated ${result.updated}. Skipped ${result.skipped} already ${result.target_status}. Failed ${result.failed.length}.${failureText}`
      );
      setConfirmOpen(false);
      setSelectedIds(new Set());
      setAllMatching(false);
      setBulkAction("");
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setApplying(false);
    }
  };

  return (
    <div>
      <div className="page-header">
        <div>
          <h1>Businesses</h1>
          <p className="muted">{count} total</p>
        </div>
        <Link className="button-link" to="/businesses/new">
          Create business
        </Link>
      </div>

      <StatusBanner error={error} message={message} />

      <section className="panel filters-panel">
        <div className="filters-grid">
          <label className="form-field">
            <span>Search title or name</span>
            <input
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search businesses"
              onKeyDown={(e) => {
                if (e.key === "Enter") applyFilters();
              }}
            />
          </label>
          <label className="form-field">
            <span>City</span>
            <input
              value={city}
              onChange={(e) => setCity(e.target.value)}
              placeholder="Filter by city"
              onKeyDown={(e) => {
                if (e.key === "Enter") applyFilters();
              }}
            />
          </label>
          <label className="form-field">
            <span>Status</span>
            <select value={status} onChange={(e) => setStatus(e.target.value)}>
              {STATUS_OPTIONS.map((option) => (
                <option key={option.value || "all"} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
          </label>
          <div className="filter-actions">
            <button type="button" onClick={applyFilters}>
              Apply filters
            </button>
            <button
              type="button"
              className="secondary"
              onClick={() => {
                setSearch("");
                setCity("");
                setStatus("");
                setPage(1);
              }}
            >
              Clear
            </button>
          </div>
        </div>
      </section>

      <div className="panel">
        <div className="bulk-actions">
          <span>
            {selectedCount} selected
          </span>
          <label className="form-field bulk-action-field">
            <span className="sr-only">Bulk action</span>
            <select
              aria-label="Bulk action"
              value={bulkAction}
              onChange={(e) => setBulkAction(e.target.value as BulkAction | "")}
            >
              <option value="">Bulk actions</option>
              {BULK_ACTIONS.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
          </label>
          <button
            type="button"
            disabled={selectedCount === 0 || !chosenAction || loading || applying}
            onClick={() => setConfirmOpen(true)}
          >
            Apply
          </button>
        </div>
        {pageFullySelected && count > rows.length ? (
          <p className="selection-banner">
            {allMatching ? (
              <>
                All {count} businesses matching these filters are selected.{" "}
                <button
                  type="button"
                  className="link-button"
                  onClick={() => {
                    setAllMatching(false);
                    setSelectedIds(new Set(pageIds));
                  }}
                >
                  Select only this page
                </button>
              </>
            ) : (
              <>
                All {rows.length} businesses on this page are selected.{" "}
                <button
                  type="button"
                  className="link-button"
                  onClick={() => setAllMatching(true)}
                >
                  Select all {count} matching filters
                </button>
              </>
            )}
          </p>
        ) : null}
        {loading ? (
          <p className="muted">Loading businesses…</p>
        ) : rows.length === 0 ? (
          <p className="muted">No businesses match your filters.</p>
        ) : (
          <DataTable
            rows={rows}
            leading={{
              header: (
                <input
                  ref={selectAllRef}
                  type="checkbox"
                  aria-label="Select all businesses on this page"
                  checked={pageFullySelected}
                  onChange={(e) => togglePage(e.target.checked)}
                />
              ),
              cell: (row) => (
                <input
                  type="checkbox"
                  aria-label={`Select ${row.title}`}
                  checked={allMatching || selectedIds.has(row.id)}
                  onChange={(e) => toggleRow(row.id, e.target.checked)}
                />
              ),
            }}
            columns={[
              { key: "id", label: "ID" },
              {
                key: "title",
                label: "Business",
                render: (row) => (
                  <div className="business-cell">
                    {row.thumbnail_url ? (
                      <img src={row.thumbnail_url} alt="" className="thumb" />
                    ) : (
                      <div className="thumb thumb-empty" />
                    )}
                    <div>
                      <div>{row.title}</div>
                      {row.business_name && row.business_name !== row.title ? (
                        <small className="muted">{row.business_name}</small>
                      ) : null}
                    </div>
                  </div>
                ),
              },
              { key: "city", label: "City" },
              { key: "status", label: "Status" },
              {
                key: "is_featured",
                label: "Featured",
                render: (row) => (row.is_featured ? "Yes" : "No"),
              },
            ]}
            actions={(row) => (
              <button
                type="button"
                onClick={() => navigate(`/businesses/${row.id}`)}
              >
                View
              </button>
            )}
          />
        )}

        <div className="pagination-row">
          <button
            type="button"
            className="secondary"
            disabled={!hasPrev || loading}
            onClick={() => setPage((current) => Math.max(1, current - 1))}
          >
            Previous
          </button>
          <span className="muted">Page {page}</span>
          <button
            type="button"
            className="secondary"
            disabled={!hasNext || loading}
            onClick={() => setPage((current) => current + 1)}
          >
            Next
          </button>
        </div>
      </div>
      {confirmOpen && chosenAction ? (
        <div className="modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="bulk-confirm-title">
          <div className="modal-card">
            <h2 id="bulk-confirm-title">Confirm bulk action</h2>
            <p>
              Set {selectedCount} {selectedCount === 1 ? "business" : "businesses"} to {chosenAction.statusLabel}?
            </p>
            <p className="muted">
              {chosenAction.value === "publish"
                ? "Published businesses remain visible in public discovery."
                : "Draft and hidden businesses are not shown in public discovery."}
            </p>
            <div className="modal-actions">
              <button
                type="button"
                className="secondary"
                disabled={applying}
                onClick={() => setConfirmOpen(false)}
              >
                Cancel
              </button>
              <button type="button" disabled={applying} onClick={applyBulk}>
                {applying ? "Applying…" : "Confirm"}
              </button>
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
}
