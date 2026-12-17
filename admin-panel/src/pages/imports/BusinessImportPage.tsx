import { useCallback, useEffect, useState } from "react";
import { apiFetch, apiUpload, type Paginated } from "../../api";
import { DataTable, StatusBanner } from "../adminShared";
import LocationPreviewSection from "./LocationPreviewSection";

type ImportIssue = {
  row_number: number;
  reason: string;
};

type CreatedRow = {
  row_number: number;
  business_name: string;
  category?: string;
  source_category?: string;
  source_id?: string;
  listing_id?: number;
};

type RollbackSkip = {
  listing_id: number | null;
  source_id: string;
  reason: string;
};

type RollbackEligible = {
  listing_id: number;
  source_id: string;
  normalized_name: string;
  category: string;
  listing_created_at: string | null;
  batch_imported_at: string | null;
  verification: string;
};

type ImportRollback = {
  allowed: boolean;
  eligible_count: number;
  eligible: RollbackEligible[];
  protected_count: number;
  skipped: RollbackSkip[];
  confirmation_phrase: string;
  deleted_count: number;
  skipped_count: number;
  last_deleted_count: number;
  rolled_back_at: string | null;
  rolled_back_by_username: string;
};

type ImportSummary = {
  id: number;
  filename: string;
  mode: string;
  created_at: string;
  created_by_username: string;
  read_count: number;
  would_create: number;
  duplicate_count: number;
  invalid_count: number;
  skipped_count: number;
  not_map_ready_count: number;
  listings_created: number;
  last_created_count: number;
  failed_count: number;
  can_import: boolean;
};

type ImportReport = ImportSummary & {
  applied_at: string | null;
  not_map_ready_rows: number[];
  invalid_rows: ImportIssue[];
  duplicate_rows: ImportIssue[];
  failed_rows: ImportIssue[];
  created_rows: CreatedRow[];
  rolled_back_at: string | null;
  rollback_deleted_count: number;
  rollback_skipped_count: number;
  last_rollback_deleted_count: number;
  rollback: ImportRollback;
};

const COUNTS: { key: keyof ImportSummary; label: string }[] = [
  { key: "read_count", label: "Rows read" },
  { key: "would_create", label: "Would create" },
  { key: "duplicate_count", label: "Duplicates" },
  { key: "invalid_count", label: "Skipped invalid" },
  { key: "failed_count", label: "Failed" },
  { key: "last_created_count", label: "Created this import" },
  { key: "listings_created", label: "Drafts created" },
  { key: "not_map_ready_count", label: "Not map ready" },
];

export default function BusinessImportPage() {
  const [file, setFile] = useState<File | null>(null);
  const [fileKey, setFileKey] = useState(0);
  const [batches, setBatches] = useState<ImportSummary[]>([]);
  const [report, setReport] = useState<ImportReport | null>(null);
  const [loading, setLoading] = useState(true);
  const [running, setRunning] = useState(false);
  const [importing, setImporting] = useState(false);
  const [confirmImport, setConfirmImport] = useState(false);
  const [confirmRollback, setConfirmRollback] = useState(false);
  const [rollbackPhrase, setRollbackPhrase] = useState("");
  const [rollingBack, setRollingBack] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");

  const loadBatches = useCallback(() => {
    return apiFetch<Paginated<ImportSummary>>("/admin/business-imports/?page_size=25")
      .then((data) => setBatches(data.results))
      .catch((e) => setError(e instanceof Error ? e.message : String(e)));
  }, []);

  useEffect(() => {
    loadBatches().finally(() => setLoading(false));
  }, [loadBatches]);

  const openBatch = (id: number) => {
    setError("");
    setMessage("");
    apiFetch<ImportReport>(`/admin/business-imports/${id}/`)
      .then(setReport)
      .catch((e) => setError(e instanceof Error ? e.message : String(e)));
  };

  const runDryRun = () => {
    if (!file) return;
    setRunning(true);
    setError("");
    setMessage("");
    const body = new FormData();
    body.append("file", file);
    apiUpload<ImportReport>("/admin/business-imports/", body)
      .then((data) => {
        setReport(data);
        setMessage(
          `Dry run saved as batch ${data.id}. ${data.would_create} would be created, ${data.duplicate_count} duplicates, ${data.invalid_count} invalid. No businesses were created.`
        );
        setFile(null);
        setFileKey((current) => current + 1);
        return loadBatches();
      })
      .catch((e) => setError(e instanceof Error ? e.message : String(e)))
      .finally(() => setRunning(false));
  };

  const importDrafts = () => {
    if (!report || !report.can_import) return;
    setImporting(true);
    setError("");
    setMessage("");
    apiFetch<ImportReport>(`/admin/business-imports/${report.id}/apply/`, {
      method: "POST",
    })
      .then((data) => {
        setReport(data);
        setConfirmImport(false);
        setMessage(
          `Created ${data.last_created_count} drafts. Skipped ${data.invalid_count} invalid. Duplicates ${data.duplicate_count}. Failed ${data.failed_count}. None were published.`
        );
        return loadBatches();
      })
      .catch((e) => setError(e instanceof Error ? e.message : String(e)))
      .finally(() => setImporting(false));
  };

  const rollbackDrafts = () => {
    if (!report?.rollback) return;
    if (rollbackPhrase !== report.rollback.confirmation_phrase) return;
    setRollingBack(true);
    setError("");
    setMessage("");
    apiFetch<ImportReport>(`/admin/business-imports/${report.id}/rollback/`, {
      method: "POST",
      body: JSON.stringify({ confirmation: rollbackPhrase }),
    })
      .then((data) => {
        setReport(data);
        setConfirmRollback(false);
        setRollbackPhrase("");
        const deleted = data.rollback?.last_deleted_count ?? data.last_rollback_deleted_count;
        setMessage(`${deleted} imported drafts deleted`);
        return loadBatches();
      })
      .catch((e) => setError(e instanceof Error ? e.message : String(e)))
      .finally(() => setRollingBack(false));
  };

  const canRollback = Boolean(
    report?.applied_at &&
      report.rollback?.allowed &&
      report.rollback.eligible_count > 0
  );

  return (
    <div>
      <div className="page-header">
        <div>
          <h1>CSV Import</h1>
          <p className="muted">
            Upload a reviewed business CSV for a dry run. After you review the
            report, Import as Draft creates only the rows that are still valid.
            Imported businesses stay drafts and are not published. Images are
            not imported.
          </p>
        </div>
      </div>

      <StatusBanner error={error} message={message} />

      <section className="panel">
        <h2>Upload</h2>
        <div className="bulk-actions">
          <label className="form-field">
            <span>CSV file</span>
            <input
              key={fileKey}
              type="file"
              accept=".csv,text/csv"
              onChange={(event) => setFile(event.target.files?.[0] ?? null)}
            />
          </label>
          <button type="button" disabled={!file || running} onClick={runDryRun}>
            {running ? "Checking…" : "Run dry-run"}
          </button>
        </div>
      </section>

      {report ? (
        <section className="panel import-report">
          <h2>
            Batch {report.id}: {report.filename}
          </h2>
          <p className="muted">
            {report.applied_at
              ? "Draft import has been run for this file."
              : "Dry run only. No businesses have been created yet."}
          </p>
          {report.rolled_back_at ? (
            <p>
              Rolled back {new Date(report.rolled_back_at).toLocaleString()}
              {report.rollback.rolled_back_by_username
                ? ` by ${report.rollback.rolled_back_by_username}`
                : ""}
              . Deleted {report.rollback.deleted_count}. Skipped {report.rollback.skipped_count}.
            </p>
          ) : null}
          <div className="bulk-actions">
            <button
              type="button"
              disabled={!report.can_import || importing}
              onClick={() => setConfirmImport(true)}
            >
              Import as Draft
            </button>
            {canRollback ? (
              <button
                type="button"
                className="secondary"
                disabled={rollingBack}
                onClick={() => {
                  setRollbackPhrase("");
                  setConfirmRollback(true);
                }}
              >
                Delete imported drafts
              </button>
            ) : null}
          </div>
          {report.rolled_back_at && report.rollback.skipped.length > 0 ? (
            <div>
              <h3>Skipped on rollback</h3>
              <div className="report-table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Listing</th>
                      <th>Source ID</th>
                      <th>Reason</th>
                    </tr>
                  </thead>
                  <tbody>
                    {report.rollback.skipped.map((row) => (
                      <tr key={`skip-${row.listing_id}-${row.source_id}-${row.reason}`}>
                        <td>{row.listing_id ?? "—"}</td>
                        <td>{row.source_id || "—"}</td>
                        <td>{row.reason}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          ) : null}
          <div className="kpi-grid">
            {COUNTS.map((item) => (
              <div key={item.key} className="kpi-card">
                <div className="kpi-label">{item.label}</div>
                <div className="kpi-value">{report[item.key]}</div>
              </div>
            ))}
          </div>
          <CreatedTable rows={report.created_rows} />
          <IssueTable title="Invalid rows" rows={report.invalid_rows} />
          <IssueTable title="Duplicate rows" rows={report.duplicate_rows} />
          <IssueTable title="Failed rows" rows={report.failed_rows} />
          <h3>Not map ready</h3>
          <p>
            {report.not_map_ready_rows.length
              ? report.not_map_ready_rows.join(", ")
              : "None"}
          </p>
        </section>
      ) : null}

      {report?.applied_at ? <LocationPreviewSection batchId={report.id} /> : null}

      {report ? (
        <ImageZipSection batchId={report.id} />
      ) : null}

      <section className="panel">
        <h2>Saved reports</h2>
        {loading ? (
          <p className="muted">Loading reports…</p>
        ) : (
          <DataTable
            rows={batches}
            columns={[
              { key: "id", label: "Batch" },
              { key: "filename", label: "File" },
              {
                key: "created_at",
                label: "Created",
                render: (row) => new Date(row.created_at).toLocaleString(),
              },
              { key: "read_count", label: "Read" },
              { key: "would_create", label: "Would create" },
              { key: "duplicate_count", label: "Duplicates" },
              { key: "invalid_count", label: "Invalid" },
            ]}
            actions={(row) => (
              <button type="button" onClick={() => openBatch(row.id)}>
                View
              </button>
            )}
          />
        )}
      </section>
      {confirmImport && report ? (
        <div className="modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="import-confirm-title">
          <div className="modal-card">
            <h2 id="import-confirm-title">Import as draft</h2>
            <p>
              Create {report.would_create}{" "}
              {report.would_create === 1 ? "business" : "businesses"} from batch{" "}
              {report.id} as drafts?
            </p>
            <p className="muted">
              They will not be published. Rows that are invalid or duplicates
              are skipped. Running this again will not create a second copy.
            </p>
            <div className="modal-actions">
              <button
                type="button"
                className="secondary"
                disabled={importing}
                onClick={() => setConfirmImport(false)}
              >
                Cancel
              </button>
              <button type="button" disabled={importing} onClick={importDrafts}>
                {importing ? "Importing…" : "Import as Draft"}
              </button>
            </div>
          </div>
        </div>
      ) : null}
      {confirmRollback && report?.rollback ? (
        <div className="modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="rollback-confirm-title">
          <div className="modal-card">
            <h2 id="rollback-confirm-title">Delete imported drafts</h2>
            <p>
              Batch {report.id}: {report.filename}
            </p>
            <p>
              Eligible drafts: {report.rollback.eligible_count}. Protected businesses:{" "}
              {report.rollback.protected_count}.
            </p>
            {report.rollback.eligible?.some(
              (row) => row.verification === "Legacy batch ownership verified."
            ) ? (
              <div>
                <p>Legacy batch ownership verified.</p>
                <ul>
                  {report.rollback.eligible
                    .filter((row) => row.verification === "Legacy batch ownership verified.")
                    .map((row) => (
                      <li key={`legacy-${row.listing_id}`}>
                        Listing {row.listing_id}
                        {row.source_id ? ` (${row.source_id})` : ""}: {row.verification}
                      </li>
                    ))}
                </ul>
              </div>
            ) : null}
            <p className="muted">This cannot be undone. Only drafts created by this batch are deleted.</p>
            {report.rollback.skipped.length > 0 ? (
              <ul>
                {report.rollback.skipped.map((row) => (
                  <li key={`modal-skip-${row.listing_id}-${row.source_id}-${row.reason}`}>
                    Listing {row.listing_id ?? "unknown"}
                    {row.source_id ? ` (${row.source_id})` : ""}: {row.reason}
                  </li>
                ))}
              </ul>
            ) : null}
            <label className="form-field">
              <span>Type {report.rollback.confirmation_phrase} to confirm</span>
              <input
                value={rollbackPhrase}
                onChange={(event) => setRollbackPhrase(event.target.value)}
                autoComplete="off"
              />
            </label>
            <div className="modal-actions">
              <button
                type="button"
                className="secondary"
                disabled={rollingBack}
                onClick={() => setConfirmRollback(false)}
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={rollingBack || rollbackPhrase !== report.rollback.confirmation_phrase}
                onClick={rollbackDrafts}
              >
                {rollingBack ? "Deleting…" : "Delete imported drafts"}
              </button>
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
}

function CreatedTable({ rows }: { rows: CreatedRow[] }) {
  return (
    <div>
      <h3>Created rows</h3>
      {rows.length === 0 ? (
        <p className="muted">None</p>
      ) : (
        <div className="report-table-wrap">
          <table>
            <thead>
              <tr>
                <th>Row</th>
                <th>Business</th>
                <th>Category</th>
                <th>Source category</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={`created-${row.row_number}`}>
                  <td>{row.row_number}</td>
                  <td>{row.business_name}</td>
                  <td>{row.category || "—"}</td>
                  <td>{row.source_category || "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

type ImageFileRow = {
  path: string;
  source_id: string;
  listing_id: number | null;
  business_name: string;
  role: string;
  action: string;
  reason: string;
  match_method: string;
};

type ImageCandidate = {
  listing_id: number;
  business_name: string;
  city: string;
};

type ImagePreview = {
  id: number;
  replace_existing: boolean;
  create_count: number;
  replace_count: number;
  duplicate_count: number;
  preserved_count: number;
  error_count: number;
  missing_count: number;
  created_image_count: number;
  can_import: boolean;
  candidates: ImageCandidate[];
  files: ImageFileRow[];
  errors: { path: string; reason: string }[];
  missing: { source_id: string; business_name: string; reason: string }[];
};

type ImageDecision = {
  path: string;
  listing_id: number;
  role: string;
};

function ImageZipSection({ batchId }: { batchId: number }) {
  const [file, setFile] = useState<File | null>(null);
  const [fileKey, setFileKey] = useState(0);
  const [replaceExisting, setReplaceExisting] = useState(false);
  const [preview, setPreview] = useState<ImagePreview | null>(null);
  const [running, setRunning] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [applying, setApplying] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [decisions, setDecisions] = useState<Record<string, ImageDecision>>({});

  const previewZip = () => {
    if (!file) return;
    setRunning(true);
    setError("");
    setMessage("");
    const body = new FormData();
    body.append("file", file);
    body.append("replace_existing", replaceExisting ? "true" : "false");
    apiUpload<ImagePreview>(`/admin/business-imports/${batchId}/images/`, body)
      .then((data) => {
        setPreview(data);
        setDecisions({});
        setFile(null);
        setFileKey((current) => current + 1);
        setMessage("Image preview saved. No images were imported.");
      })
      .catch((reason) => setError(reason instanceof Error ? reason.message : String(reason)))
      .finally(() => setRunning(false));
  };

  const approvedDecisions = Object.values(decisions).filter((decision) => decision.listing_id);
  const importImages = () => {
    if (!preview || (!preview.can_import && approvedDecisions.length === 0)) return;
    setApplying(true);
    setError("");
    apiFetch<ImagePreview>(
      `/admin/business-imports/${batchId}/images/${preview.id}/apply/`,
      { method: "POST", body: JSON.stringify({ decisions: approvedDecisions }) }
    )
      .then((data) => {
        setPreview(data);
        setConfirming(false);
        const imported =
          data.created_image_count === 1 ? "1 image" : `${data.created_image_count} images`;
        setMessage(
          `Imported ${imported}. Duplicates ${data.duplicate_count}. Preserved ${data.preserved_count}. Failed ${data.error_count}.`
        );
      })
      .catch((reason) => setError(reason instanceof Error ? reason.message : String(reason)))
      .finally(() => setApplying(false));
  };

  return (
    <section className="panel import-report">
      <h2>Image ZIP</h2>
      <p className="muted">
        Upload a ZIP of images Korook has the right to use. Source ID folders
        still work. A flat ZIP can match a source ID, listing ID, or the one
        business in this batch with that name. Logo and cover are read from the
        filename; other files are gallery images. Ambiguous files stay
        unassigned until you choose a business. This does not download images.
        Existing images stay in place unless you explicitly replace logo and cover.
      </p>
      <StatusBanner error={error} message={message} />
      <div className="bulk-actions">
        <label className="form-field">
          <span>ZIP file</span>
          <input
            key={fileKey}
            type="file"
            accept=".zip,application/zip"
            onChange={(event) => {
              setFile(event.target.files?.[0] ?? null);
              setPreview(null);
            }}
          />
        </label>
        <label className="form-field">
          <span>Replacement</span>
          <input
            type="checkbox"
            checked={replaceExisting}
            onChange={(event) => {
              setReplaceExisting(event.target.checked);
              setPreview(null);
            }}
          />
          Replace existing logo and cover
        </label>
        <button type="button" disabled={!file || running} onClick={previewZip}>
          {running ? "Checking…" : "Preview images"}
        </button>
      </div>
      {preview ? (
        <div>
          <div className="kpi-grid">
            <div className="kpi-card"><div className="kpi-label">Would add</div><div className="kpi-value">{preview.create_count}</div></div>
            <div className="kpi-card"><div className="kpi-label">Would replace</div><div className="kpi-value">{preview.replace_count}</div></div>
            <div className="kpi-card"><div className="kpi-label">Duplicates</div><div className="kpi-value">{preview.duplicate_count}</div></div>
            <div className="kpi-card"><div className="kpi-label">Preserved</div><div className="kpi-value">{preview.preserved_count}</div></div>
            <div className="kpi-card"><div className="kpi-label">Errors</div><div className="kpi-value">{preview.error_count}</div></div>
            <div className="kpi-card"><div className="kpi-label">Missing</div><div className="kpi-value">{preview.missing_count}</div></div>
          </div>
          <button
            type="button"
            disabled={(!preview.can_import && approvedDecisions.length === 0) || applying}
            onClick={() => setConfirming(true)}
          >
            Import images
          </button>
          <ImageMatchTable
            rows={preview.files}
            candidates={preview.candidates}
            decisions={decisions}
            onDecision={(path, decision) => {
              setDecisions((current) => {
                const next = { ...current };
                if (!decision) delete next[path];
                else next[path] = decision;
                return next;
              });
            }}
          />
          <PathTable title="Errors" rows={preview.errors} />
          <PathTable title="Missing files" rows={preview.missing.map((row) => ({ path: row.source_id, reason: row.reason }))} />
        </div>
      ) : null}
      {confirming && preview ? (
        <div className="modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="image-confirm-title">
          <div className="modal-card">
            <h2 id="image-confirm-title">Import images</h2>
            <p>
              {preview.create_count > 0 && preview.replace_count > 0
                ? `Add ${preview.create_count} ${preview.create_count === 1 ? "image" : "images"} and replace ${preview.replace_count} existing logo or cover ${preview.replace_count === 1 ? "file" : "files"}?`
                : preview.replace_count > 0
                  ? `Replace ${preview.replace_count} existing logo or cover ${preview.replace_count === 1 ? "file" : "files"}?`
                  : `Add ${preview.create_count} ${preview.create_count === 1 ? "image" : "images"}?`}
            </p>
            <p className="muted">
              {preview.replace_existing
                ? "You approved replacement. Previous logo and cover images are kept as gallery images."
                : "Existing logo and cover images will be kept. Duplicate files will be skipped."}
              {approvedDecisions.length > 0
                ? ` ${approvedDecisions.length} unassigned ${approvedDecisions.length === 1 ? "file is" : "files are"} included by your selection.`
                : " Unassigned files stay unassigned."}
            </p>
            <div className="modal-actions">
              <button type="button" className="secondary" disabled={applying} onClick={() => setConfirming(false)}>
                Cancel
              </button>
              <button type="button" disabled={applying} onClick={importImages}>
                {applying ? "Importing…" : "Import images"}
              </button>
            </div>
          </div>
        </div>
      ) : null}
    </section>
  );
}

function ImageMatchTable({
  rows,
  candidates,
  decisions,
  onDecision,
}: {
  rows: ImageFileRow[];
  candidates: ImageCandidate[];
  decisions: Record<string, ImageDecision>;
  onDecision: (path: string, decision: ImageDecision | null) => void;
}) {
  return (
    <div>
      <h3>Image matches</h3>
      {rows.length === 0 ? (
        <p className="muted">None</p>
      ) : (
        <div className="report-table-wrap">
          <table>
            <thead>
              <tr>
                <th>File</th>
                <th>Business</th>
                <th>Role</th>
                <th>Match</th>
                <th>Result</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={`${row.path}-${row.action}`}>
                  <td>{row.path}</td>
                  <td>
                    {row.action === "needs_review" ? (
                      <select
                        aria-label={`Business for ${row.path}`}
                        value={decisions[row.path]?.listing_id || ""}
                        onChange={(event) => {
                          const listingId = Number(event.target.value);
                          if (!listingId) {
                            onDecision(row.path, null);
                            return;
                          }
                          onDecision(row.path, {
                            path: row.path,
                            listing_id: listingId,
                            role: decisions[row.path]?.role || row.role || "gallery",
                          });
                        }}
                      >
                        <option value="">Unassigned</option>
                        {candidates.map((candidate) => (
                          <option key={candidate.listing_id} value={candidate.listing_id}>
                            {candidate.business_name} · {candidate.city}
                          </option>
                        ))}
                      </select>
                    ) : (
                      row.business_name || "—"
                    )}
                  </td>
                  <td>
                    {row.action === "needs_review" ? (
                      <select
                        aria-label={`Role for ${row.path}`}
                        value={decisions[row.path]?.role || row.role || "gallery"}
                        onChange={(event) => {
                          const current = decisions[row.path];
                          onDecision(row.path, {
                            path: row.path,
                            listing_id: current?.listing_id || 0,
                            role: event.target.value,
                          });
                        }}
                      >
                        <option value="logo">logo</option>
                        <option value="cover">cover</option>
                        <option value="gallery">gallery</option>
                      </select>
                    ) : (
                      row.role
                    )}
                  </td>
                  <td>{row.match_method || "—"}</td>
                  <td>{row.reason ? `${row.action}: ${row.reason}` : row.action}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

function PathTable({ title, rows }: { title: string; rows: { path: string; reason: string }[] }) {
  return (
    <div>
      <h3>{title}</h3>
      {rows.length === 0 ? (
        <p className="muted">None</p>
      ) : (
        <div className="report-table-wrap">
          <table>
            <thead>
              <tr>
                <th>Path</th>
                <th>Detail</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={`${title}-${row.path}-${row.reason}`}>
                  <td>{row.path}</td>
                  <td>{row.reason}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

function IssueTable({ title, rows }: { title: string; rows: ImportIssue[] }) {
  return (
    <div>
      <h3>{title}</h3>
      {rows.length === 0 ? (
        <p className="muted">None</p>
      ) : (
        <div className="report-table-wrap">
          <table>
            <thead>
              <tr>
                <th>Row</th>
                <th>Reason</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={`${title}-${row.row_number}-${row.reason}`}>
                  <td>{row.row_number}</td>
                  <td>{row.reason}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
