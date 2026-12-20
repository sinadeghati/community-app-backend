import { useEffect, useRef, useState } from "react";
import { ApiError, apiFetch } from "../../api";
import { StatusBanner } from "../adminShared";

const MAX_LOCATIONS = 10;

type LocationCandidate = {
  id: number;
  business_name: string;
  address: string;
  city: string;
  state: string;
  status: string;
  has_coordinates: boolean;
  zip_checked: boolean;
  zip_status: string;
  eligible: boolean;
};

type LocationResult = {
  listing_id: number;
  business_name: string;
  outcome: string;
  stored_address: string;
  matched_address: string;
  latitude: number | null;
  longitude: number | null;
  warning: string;
  detail: string;
  zip_checked: boolean;
  zip_status: string;
  provider: string;
};

type LocationBatch = {
  completed: number;
  total: number;
  cancelled: boolean;
  results: LocationResult[];
};

const OUTCOME_LABEL: Record<string, string> = {
  validated: "Validated match",
  missing_zip: "ZIP not checked",
  rejected: "Rejected match",
  provider_error: "Provider error",
  skipped: "Already has coordinates",
  cancelled: "Cancelled",
  approved: "Approved",
  stale: "Preview changed",
  acknowledgment_required: "Acknowledgment required",
};

function badgeClass(outcome: string): string {
  if (outcome === "validated" || outcome === "approved") return "badge success";
  if (outcome === "missing_zip" || outcome === "stale" || outcome === "acknowledgment_required") {
    return "badge warning";
  }
  if (outcome === "rejected" || outcome === "provider_error") return "badge danger";
  return "badge";
}

function operationId(): string {
  if (typeof crypto !== "undefined" && "randomUUID" in crypto) {
    return crypto.randomUUID();
  }
  return `op-${Date.now()}-${Math.random().toString(16).slice(2, 10)}`;
}

function coordinates(item: LocationResult): string {
  if (item.latitude == null || item.longitude == null) return "None";
  return `${item.latitude}, ${item.longitude}`;
}

function reason(item: LocationResult): string {
  return item.detail || item.warning || "None";
}

function canApprove(item: LocationResult): boolean {
  return (
    (item.outcome === "validated" || item.outcome === "missing_zip") &&
    item.latitude != null &&
    item.longitude != null
  );
}

function cancelledResult(candidate: LocationCandidate): LocationResult {
  return {
    listing_id: candidate.id,
    business_name: candidate.business_name,
    outcome: "cancelled",
    stored_address: [candidate.address, candidate.city, candidate.state].filter(Boolean).join(", "),
    matched_address: "",
    latitude: null,
    longitude: null,
    warning: "",
    detail: "Cancelled before this address was checked.",
    zip_checked: candidate.zip_checked,
    zip_status: candidate.zip_status,
    provider: "",
  };
}

export default function LocationPreviewSection({ batchId }: { batchId: number }) {
  const [candidates, setCandidates] = useState<LocationCandidate[]>([]);
  const [selected, setSelected] = useState<number[]>([]);
  const [results, setResults] = useState<LocationResult[]>([]);
  const [chosen, setChosen] = useState<number[]>([]);
  const [acknowledgeZip, setAcknowledgeZip] = useState(false);
  const [running, setRunning] = useState(false);
  const [progress, setProgress] = useState("");
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const cancelRef = useRef(false);
  const operationRef = useRef("");

  const loadCandidates = () =>
    apiFetch<{ listings: LocationCandidate[] }>(
      `/admin/business-imports/${batchId}/location-candidates/`
    ).then((data) => setCandidates(data.listings));

  useEffect(() => {
    let active = true;
    setSelected([]);
    setResults([]);
    setChosen([]);
    setAcknowledgeZip(false);
    setError("");
    setMessage("");
    apiFetch<{ listings: LocationCandidate[] }>(
      `/admin/business-imports/${batchId}/location-candidates/`
    )
      .then((data) => {
        if (active) setCandidates(data.listings);
      })
      .catch((reasonError) => {
        if (active) setError(reasonError instanceof Error ? reasonError.message : String(reasonError));
      });
    return () => {
      active = false;
    };
  }, [batchId]);

  const finish = (operation: string) =>
    apiFetch(`/admin/business-imports/${batchId}/location-previews/finish/`, {
      method: "POST",
      body: JSON.stringify({ operation_id: operation }),
    }).catch(() => undefined);

  const toggleSelected = (candidate: LocationCandidate) => {
    if (!candidate.eligible || running) return;
    if (selected.includes(candidate.id)) {
      setSelected(selected.filter((id) => id !== candidate.id));
      return;
    }
    if (selected.length >= MAX_LOCATIONS) {
      setError("Select at most 10 listings.");
      return;
    }
    setError("");
    setSelected([...selected, candidate.id]);
  };

  const preview = async () => {
    const chosenCandidates = candidates.filter(
      (candidate) => selected.includes(candidate.id) && candidate.eligible
    );
    if (chosenCandidates.length === 0 || chosenCandidates.length > MAX_LOCATIONS) return;
    const operation = operationId();
    operationRef.current = operation;
    cancelRef.current = false;
    setRunning(true);
    setError("");
    setMessage("");
    setResults([]);
    setChosen([]);
    setAcknowledgeZip(false);
    const collected: LocationResult[] = [];
    let claimed = false;
    let stopped = false;
    try {
      for (let index = 0; index < chosenCandidates.length; index += 1) {
        const candidate = chosenCandidates[index];
        if (cancelRef.current) {
          collected.push(cancelledResult(candidate));
          setResults([...collected]);
          continue;
        }
        setProgress(`Checking ${index + 1} of ${chosenCandidates.length}: ${candidate.business_name}`);
        try {
          const data = await apiFetch<LocationBatch>(
            `/admin/business-imports/${batchId}/location-previews/`,
            {
              method: "POST",
              body: JSON.stringify({
                listing_ids: [candidate.id],
                operation_id: operation,
              }),
            }
          );
          claimed = true;
          const item = data.results[0];
          if (item) {
            collected.push(item);
            if (item.outcome === "validated") {
              setChosen((current) =>
                current.includes(item.listing_id) ? current : [...current, item.listing_id]
              );
            }
          }
          setResults([...collected]);
        } catch (requestError) {
          const status = requestError instanceof ApiError ? requestError.status : 0;
          const detail = requestError instanceof Error ? requestError.message : String(requestError);
          if (status === 409) {
            setError(detail);
            stopped = true;
            break;
          }
          collected.push({
            ...cancelledResult(candidate),
            outcome: "provider_error",
            detail,
          });
          setResults([...collected]);
        }
      }
    } finally {
      if (claimed) await finish(operation);
      setRunning(false);
      setProgress("");
      if (!stopped) {
        const cancelled = collected.filter((item) => item.outcome === "cancelled").length;
        const providerErrors = collected.filter((item) => item.outcome === "provider_error").length;
        if (cancelRef.current || cancelled > 0) {
          setMessage(
            `Location check stopped. ${collected.length - cancelled} finished and ${cancelled} were not checked. Nothing was saved or published.`
          );
        } else if (providerErrors > 0) {
          setMessage(
            `Location check finished with ${providerErrors} provider ${providerErrors === 1 ? "error" : "errors"}. Failed addresses were not retried. Nothing was saved or published.`
          );
        } else if (collected.length > 0) {
          setMessage("Location check finished. Nothing was saved or published.");
        }
      }
    }
  };

  const cancel = () => {
    cancelRef.current = true;
    const operation = operationRef.current;
    if (!operation) return;
    void apiFetch(`/admin/business-imports/${batchId}/location-previews/cancel/`, {
      method: "POST",
      body: JSON.stringify({ operation_id: operation }),
    }).catch(() => undefined);
  };

  const toggleChosen = (listingId: number) => {
    setChosen((current) =>
      current.includes(listingId) ? current.filter((id) => id !== listingId) : [...current, listingId]
    );
  };

  const approve = async () => {
    const selectedResults = results.filter((item) => chosen.includes(item.listing_id) && canApprove(item));
    const needsAck = selectedResults.some((item) => item.outcome === "missing_zip");
    if (selectedResults.length === 0 || selectedResults.length > MAX_LOCATIONS) return;
    if (needsAck && !acknowledgeZip) return;
    const operation = operationId();
    operationRef.current = operation;
    cancelRef.current = false;
    setRunning(true);
    setError("");
    setMessage("");
    let claimed = false;
    let stopped = false;
    let approved = 0;
    let failed = 0;
    try {
      for (let index = 0; index < selectedResults.length; index += 1) {
        const item = selectedResults[index];
        if (cancelRef.current) {
          const remaining = selectedResults.slice(index);
          failed += remaining.length;
          const remainingIds = new Set(remaining.map((row) => row.listing_id));
          setResults((current) =>
            current.map((row) =>
              remainingIds.has(row.listing_id)
                ? {
                    ...row,
                    outcome: "cancelled",
                    detail: "Cancelled before this address was checked.",
                  }
                : row
            )
          );
          break;
        }
        setProgress(`Approving ${index + 1} of ${selectedResults.length}: ${item.business_name}`);
        try {
          const data = await apiFetch<LocationBatch>(
            `/admin/business-imports/${batchId}/location-approvals/`,
            {
              method: "POST",
              body: JSON.stringify({
                operation_id: operation,
                approvals: [
                  {
                    listing_id: item.listing_id,
                    latitude: item.latitude,
                    longitude: item.longitude,
                    stored_address: item.stored_address,
                    acknowledge_unchecked_zip: item.outcome === "missing_zip",
                  },
                ],
              }),
            }
          );
          claimed = true;
          const saved = data.results[0];
          if (!saved) {
            failed += 1;
            continue;
          }
          setResults((current) => current.map((row) => (row.listing_id === saved.listing_id ? saved : row)));
          setChosen((current) => current.filter((id) => id !== saved.listing_id));
          setSelected((current) => current.filter((id) => id !== saved.listing_id));
          if (saved.outcome === "approved") approved += 1;
          else failed += 1;
        } catch (requestError) {
          failed += 1;
          const status = requestError instanceof ApiError ? requestError.status : 0;
          const detail = requestError instanceof Error ? requestError.message : String(requestError);
          if (status === 409) {
            setError(detail);
            stopped = true;
            break;
          }
          setResults((current) =>
            current.map((row) =>
              row.listing_id === item.listing_id ? { ...row, outcome: "provider_error", detail } : row
            )
          );
        }
      }
    } finally {
      if (claimed) await finish(operation);
      setRunning(false);
      setProgress("");
      await loadCandidates().catch(() => undefined);
      if (!stopped) {
        setMessage(
          `Approved ${approved}. ${failed} could not be approved. Saved coordinates stay on drafts, retrieved ZIP codes are added to the original address, and businesses stay unpublished.`
        );
      }
    }
  };

  const groups = [
    ["validated", "Validated matches"],
    ["missing_zip", "ZIP not checked"],
    ["rejected", "Rejected matches"],
    ["provider_error", "Provider errors"],
  ] as const;
  const grouped = new Set<string>(groups.map(([outcome]) => outcome));
  const other = results.filter((item) => !grouped.has(item.outcome));
  const chosenResults = results.filter((item) => chosen.includes(item.listing_id) && canApprove(item));
  const needsAck = chosenResults.some((item) => item.outcome === "missing_zip");

  return (
    <section className="panel">
      <h2>Preview locations</h2>
      <p className="muted">
        Check up to 10 imported drafts at a time. Each address is sent once through the shared
        location limit. Suite, unit, floor, and studio details are left out of the search and
        kept on the business. Approving a match saves coordinates on the draft and can add a
        missing ZIP from the verified match. Businesses stay unpublished, and drafts that
        already have coordinates are left unchanged. Location matches are from OpenStreetMap
        via Nominatim.
      </p>
      <StatusBanner error={error} message={message} />
      {progress ? <p>{progress}</p> : null}
      {candidates.length === 0 ? (
        <p className="muted">This import has no listings to check.</p>
      ) : (
        <div className="report-table-wrap">
          <table>
            <thead>
              <tr>
                <th>Select</th>
                <th>Business</th>
                <th>Address</th>
                <th>ZIP</th>
                <th>Status</th>
              </tr>
            </thead>
            <tbody>
              {candidates.map((candidate) => (
                <tr key={candidate.id}>
                  <td>
                    <input
                      type="checkbox"
                      checked={selected.includes(candidate.id)}
                      disabled={!candidate.eligible || running}
                      onChange={() => toggleSelected(candidate)}
                      aria-label={`Select ${candidate.business_name}`}
                    />
                  </td>
                  <td>{candidate.business_name}</td>
                  <td>{[candidate.address, candidate.city, candidate.state].filter(Boolean).join(", ")}</td>
                  <td>{candidate.zip_status}</td>
                  <td>{candidate.has_coordinates ? "Coordinates saved" : candidate.status}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <div className="bulk-actions">
        <button type="button" disabled={running || selected.length === 0} onClick={preview}>
          {running ? "Working…" : "Preview locations"}
        </button>
        {running ? (
          <button type="button" className="secondary" onClick={cancel}>
            Cancel
          </button>
        ) : null}
      </div>
      {results.length > 0 ? (
        <div>
          {groups.map(([outcome, title]) => {
            const rows = results.filter((item) => item.outcome === outcome);
            if (rows.length === 0) return null;
            return (
              <div key={outcome}>
                <h3>{title}</h3>
                <ResultTable
                  rows={rows}
                  selectable={outcome === "validated" || outcome === "missing_zip"}
                  chosen={chosen}
                  disabled={running}
                  onToggle={toggleChosen}
                />
              </div>
            );
          })}
          {other.length > 0 ? (
            <div>
              <h3>Other results</h3>
              <ResultTable rows={other} selectable={false} chosen={chosen} disabled={running} onToggle={toggleChosen} />
            </div>
          ) : null}
          {needsAck ? (
            <label className="form-field">
              <span>
                <input
                  type="checkbox"
                  checked={acknowledgeZip}
                  disabled={running}
                  onChange={(event) => setAcknowledgeZip(event.target.checked)}
                />{" "}
                I understand the selected matches did not have a ZIP code on the stored address, so
                the ZIP was not checked.
              </span>
            </label>
          ) : null}
          <div className="bulk-actions">
            <button
              type="button"
              disabled={running || chosenResults.length === 0 || (needsAck && !acknowledgeZip)}
              onClick={approve}
            >
              {running ? "Working…" : "Approve selected"}
            </button>
          </div>
        </div>
      ) : null}
    </section>
  );
}

function ResultTable({
  rows,
  selectable,
  chosen,
  disabled,
  onToggle,
}: {
  rows: LocationResult[];
  selectable: boolean;
  chosen: number[];
  disabled: boolean;
  onToggle: (listingId: number) => void;
}) {
  return (
    <div className="report-table-wrap">
      <table>
        <thead>
          <tr>
            {selectable ? <th>Approve</th> : null}
            <th>Business</th>
            <th>Result</th>
            <th>Original address</th>
            <th>Matched address</th>
            <th>Coordinates</th>
            <th>ZIP</th>
            <th>Reason</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((item) => (
            <tr key={item.listing_id}>
              {selectable ? (
                <td>
                  <input
                    type="checkbox"
                    checked={chosen.includes(item.listing_id)}
                    disabled={disabled || !canApprove(item)}
                    onChange={() => onToggle(item.listing_id)}
                    aria-label={`Approve ${item.business_name}`}
                  />
                </td>
              ) : null}
              <td>{item.business_name}</td>
              <td>
                <span className={badgeClass(item.outcome)}>{OUTCOME_LABEL[item.outcome] || item.outcome}</span>
              </td>
              <td>{item.stored_address || "None"}</td>
              <td>{item.matched_address || "None"}</td>
              <td>{coordinates(item)}</td>
              <td>{item.zip_status}</td>
              <td>{reason(item)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
