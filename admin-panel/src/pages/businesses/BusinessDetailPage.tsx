import { Link, useLocation, useNavigate, useParams } from "react-router-dom";
import { useEffect, useMemo, useState } from "react";
import { ApiError, apiFetch, type Claim, type Paginated } from "../../api";
import { StatusBanner } from "../adminShared";
import AddressAutocomplete from "./AddressAutocomplete";
import BusinessFormFields from "./BusinessFormFields";
import BusinessMediaSection from "./BusinessMediaSection";
import CategorySelect from "./CategorySelect";
import OwnerUserSelect from "./OwnerUserSelect";
import { geocodeBusinessAddress } from "./geocodeBusinessAddress";
import type { ParsedAddressSelection } from "./nominatimAddress";
import {
  businessFormMainSnapshot,
  businessToFormValues,
  formValuesToBusinessPatch,
  formValuesToPayload,
  validateBusinessFormRequired,
  type BusinessDetail,
  type BusinessFormValues,
} from "./types";

const DETAIL_STATUS_FIELD_OMIT = {
  category: true,
  description: true,
  about: true,
  location: true,
  contact: true,
};

type LocationPreview = {
  stored_address: string;
  matched_address: string;
  latitude: number | null;
  longitude: number | null;
  acceptable: boolean;
  warning: string;
  provider: string;
  has_existing_coordinates: boolean;
};

type AuditRow = {
  id: number;
  actor_username: string;
  action_type: string;
  summary: string;
  created_at: string;
};

function mediaDeletionWarning(imageCount: number): string {
  if (imageCount === 0) {
    return "This business has no stored logo, cover, or gallery images.";
  }
  const images =
    imageCount === 1
      ? "Its stored image will be permanently deleted from media storage."
      : `Its ${imageCount} stored images will be permanently deleted from media storage.`;
  return `${images} A file that another business still uses is kept.`;
}

function formatDate(value: string | null): string {
  if (!value) return "—";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString();
}

export default function BusinessDetailPage() {
  const { id } = useParams();
  const navigate = useNavigate();
  const location = useLocation();
  const [business, setBusiness] = useState<BusinessDetail | null>(null);
  const [form, setForm] = useState<BusinessFormValues | null>(null);
  const [claims, setClaims] = useState<Claim[]>([]);
  const [auditRows, setAuditRows] = useState<AuditRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [actionLoading, setActionLoading] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [fieldErrors, setFieldErrors] = useState<Record<string, string[]>>({});
  const [geocoding, setGeocoding] = useState(false);
  const [geocodeError, setGeocodeError] = useState("");
  const [locationPreview, setLocationPreview] = useState<LocationPreview | null>(null);
  const [previewingLocation, setPreviewingLocation] = useState(false);
  const [approvingLocation, setApprovingLocation] = useState(false);
  const [confirmLocation, setConfirmLocation] = useState(false);
  const [deleteStep, setDeleteStep] = useState<0 | 1 | 2>(0);
  const [deleteConfirmName, setDeleteConfirmName] = useState("");
  const [lastSavedSnapshot, setLastSavedSnapshot] = useState("");

  const businessId = Number(id);

  const isDirty = useMemo(() => {
    if (!form) return false;
    return businessFormMainSnapshot(form) !== lastSavedSnapshot;
  }, [form, lastSavedSnapshot]);

  useEffect(() => {
    if (!isDirty) return;
    const onBeforeUnload = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = "";
    };
    window.addEventListener("beforeunload", onBeforeUnload);
    return () => window.removeEventListener("beforeunload", onBeforeUnload);
  }, [isDirty]);

  const loadBusiness = () => {
    if (!businessId) {
      setError("Invalid business ID.");
      setLoading(false);
      return Promise.resolve();
    }
    setLoading(true);
    setError("");
    return Promise.all([
      apiFetch<BusinessDetail>(`/admin/businesses/${businessId}/`),
      apiFetch<Paginated<Claim>>(`/admin/claims/?status=all&listing=${businessId}&page_size=10`),
      apiFetch<Paginated<AuditRow>>(
        `/admin/audit-log/?object_type=listing&object_id=${businessId}&page_size=10`
      ),
    ])
      .then(([detail, claimData, auditData]) => {
        setBusiness(detail);
        const values = businessToFormValues(detail);
        setForm(values);
        setLastSavedSnapshot(businessFormMainSnapshot(values));
        setClaims(claimData.results);
        setAuditRows(auditData.results);
      })
      .catch((e) => setError(e instanceof Error ? e.message : String(e)))
      .finally(() => setLoading(false));
  };

  useEffect(() => {
    const state = location.state as { message?: string } | null;
    if (state?.message) {
      setMessage(state.message);
      window.history.replaceState({}, document.title);
    }
  }, [location.state]);

  useEffect(() => {
    loadBusiness();
  }, [businessId]);

  const showToast = (text: string, isError = false) => {
    if (isError) setError(text);
    else {
      setError("");
      setMessage(text);
    }
  };

  const updateField = (key: keyof BusinessFormValues, value: string | boolean) => {
    setForm((current) => (current ? { ...current, [key]: value } : current));
    setFieldErrors((current) => {
      if (!current[key]) return current;
      const next = { ...current };
      delete next[key];
      return next;
    });
  };

  const runQuickAction = async (label: string, fn: () => Promise<unknown>) => {
    setActionLoading(true);
    setError("");
    setMessage("");
    try {
      await fn();
      setMessage(label);
      await loadBusiness();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setActionLoading(false);
    }
  };

  const handleSaveChanges = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!form || saving) return;
    const requiredMessage = validateBusinessFormRequired(form);
    if (requiredMessage) {
      setError(requiredMessage);
      return;
    }
    setSaving(true);
    setError("");
    setMessage("");
    setFieldErrors({});
    try {
      const updated = await apiFetch<BusinessDetail>(`/admin/businesses/${businessId}/`, {
        method: "PATCH",
        body: JSON.stringify(formValuesToBusinessPatch(form)),
      });
      setBusiness(updated);
      const values = businessToFormValues(updated);
      setForm(values);
      setLastSavedSnapshot(businessFormMainSnapshot(values));
      setMessage("Business changes saved successfully.");
    } catch (e) {
      if (e instanceof ApiError) {
        setError(e.message);
        setFieldErrors(e.fieldErrors);
      } else {
        setError(e instanceof Error ? e.message : String(e));
      }
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = async () => {
    if (!business || saving || actionLoading) return;
    setSaving(true);
    setError("");
    try {
      await apiFetch(`/admin/businesses/${business.id}/`, { method: "DELETE" });
      navigate("/businesses", { replace: true, state: { message: "Business deleted." } });
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setDeleteStep(0);
    } finally {
      setSaving(false);
    }
  };

  if (loading) {
    return <div className="skeleton-panel">Loading business…</div>;
  }

  if (!business || !form) {
    return (
      <div>
        <Link to="/businesses" className="back-link">← Back to businesses</Link>
        <p className="error">{error || "Business not found."}</p>
      </div>
    );
  }

  const displayName = business.business_name || business.title;

  const handleAddressAutofill = (selection: ParsedAddressSelection) => {
    setForm((current) =>
      current
        ? {
            ...current,
            address: selection.address,
            city: selection.city,
            state: selection.state,
            latitude: selection.latitude,
            longitude: selection.longitude,
          }
        : current
    );
    setGeocodeError("");
    setMessage("Address fields updated from search. Click Save changes to persist.");
  };

  const handlePreviewLocation = async () => {
    if (!business || business.status !== "draft" || previewingLocation) return;
    setPreviewingLocation(true);
    setGeocodeError("");
    setConfirmLocation(false);
    try {
      const preview = await apiFetch<LocationPreview>(
        `/admin/businesses/${business.id}/location-preview/`,
        { method: "POST", body: JSON.stringify({}) }
      );
      setLocationPreview(preview);
    } catch (e) {
      setLocationPreview(null);
      setGeocodeError(e instanceof Error ? e.message : String(e));
    } finally {
      setPreviewingLocation(false);
    }
  };

  const handleApproveLocation = async () => {
    if (!business || !form || !locationPreview?.acceptable || locationPreview.latitude == null || locationPreview.longitude == null) {
      return;
    }
    setApprovingLocation(true);
    setError("");
    try {
      const saved = await apiFetch<{ latitude: number; longitude: number }>(
        `/admin/businesses/${business.id}/location-approval/`,
        {
          method: "POST",
          body: JSON.stringify({
            latitude: locationPreview.latitude,
            longitude: locationPreview.longitude,
            replace_existing: locationPreview.has_existing_coordinates,
          }),
        }
      );
      const wasClean = lastSavedSnapshot === businessFormMainSnapshot(form);
      const next = {
        ...form,
        latitude: String(saved.latitude),
        longitude: String(saved.longitude),
      };
      setForm(next);
      if (wasClean) setLastSavedSnapshot(businessFormMainSnapshot(next));
      setBusiness((current) =>
        current
          ? { ...current, latitude: saved.latitude, longitude: saved.longitude }
          : current
      );
      setConfirmLocation(false);
      setLocationPreview(null);
      setMessage("Approved coordinates saved. The address was not changed.");
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setConfirmLocation(false);
    } finally {
      setApprovingLocation(false);
    }
  };

  const handleGeocode = async () => {
    if (!form) return;
    const requiredMessage = validateBusinessFormRequired(form);
    if (requiredMessage) {
      setGeocodeError(requiredMessage);
      return;
    }
    setGeocoding(true);
    setGeocodeError("");
    try {
      const result = await geocodeBusinessAddress({
        address: form.address,
        city: form.city,
        state: form.state,
      });
      setForm((current) =>
        current
          ? {
              ...current,
              latitude: String(result.latitude),
              longitude: String(result.longitude),
            }
          : current
      );
      setMessage("Address geocoded. Click Save changes to persist coordinates.");
    } catch (e) {
      setGeocodeError(e instanceof Error ? e.message : String(e));
    } finally {
      setGeocoding(false);
    }
  };

  const saveOwner = async () => {
    if (!form) return;
    setSaving(true);
    setError("");
    try {
      const updated = await apiFetch<BusinessDetail>(`/admin/businesses/${businessId}/`, {
        method: "PATCH",
        body: JSON.stringify({ owner_id: formValuesToPayload(form).owner_id }),
      });
      setBusiness(updated);
      const values = businessToFormValues(updated);
      setForm(values);
      setLastSavedSnapshot(businessFormMainSnapshot(values));
      setMessage("Owner assignment saved.");
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="business-detail-layout">
      <div className="page-header">
        <div>
          <Link to="/businesses" className="back-link">← Back to businesses</Link>
          <h1>{displayName}</h1>
          <div className="badge-row">
            <span className="badge">ID {business.id}</span>
            <span className="badge">{business.status}</span>
            {business.is_featured ? <span className="badge accent">Featured</span> : null}
            {business.is_unclaimed ? <span className="badge">Unclaimed</span> : null}
            {business.verified_badge ? <span className="badge accent">Verified</span> : null}
          </div>
        </div>
        <div className="detail-nav">
          <a href="#general">General</a>
          <a href="#location">Location</a>
          <a href="#contact">Contact</a>
          <a href="#owner">Owner</a>
          <a href="#status">Status</a>
          <a href="#media">Media</a>
          <a href="#claims">Claims</a>
          <a href="#audit">Audit</a>
        </div>
      </div>

      <StatusBanner error={error} message={message} />

      <form id="business-edit-form" className="business-edit-form" onSubmit={handleSaveChanges}>
        <div className={`business-save-bar${isDirty ? " dirty" : ""}`}>
          <p className="business-save-bar-text">
            {isDirty ? "You have unsaved changes." : "No unsaved changes."}
          </p>
          <button type="submit" disabled={saving || actionLoading || !isDirty}>
            {saving ? "Saving..." : "Save changes"}
          </button>
        </div>

        <section className="panel" id="general">
          <h2>General information</h2>
          <div className="form-grid">
            <label className="form-field span-2">
              <span>Business name *</span>
              <input
                value={form.business_name}
                onChange={(e) => updateField("business_name", e.target.value)}
                required
              />
              {fieldErrors.business_name?.[0] ? (
                <small className="field-error">{fieldErrors.business_name[0]}</small>
              ) : null}
              {fieldErrors.title?.[0] ? (
                <small className="field-error">{fieldErrors.title[0]}</small>
              ) : null}
            </label>
            <label className="form-field span-2">
              <span>Description</span>
              <textarea rows={4} value={form.description} onChange={(e) => updateField("description", e.target.value)} />
            </label>
            <label className="form-field span-2">
              <span>About</span>
              <textarea rows={3} value={form.about} onChange={(e) => updateField("about", e.target.value)} />
            </label>
          </div>
        </section>

        <section className="panel" id="location">
          <h2>Location</h2>
          <div className="form-grid">
            <AddressAutocomplete onSelect={handleAddressAutofill} disabled={saving || actionLoading} />
            <label className="form-field span-2">
              <span>Street address (include ZIP) *</span>
              <input value={form.address} onChange={(e) => updateField("address", e.target.value)} />
            </label>
            <label className="form-field">
              <span>City *</span>
              <input value={form.city} onChange={(e) => updateField("city", e.target.value)} />
            </label>
            <label className="form-field">
              <span>State *</span>
              <input value={form.state} onChange={(e) => updateField("state", e.target.value)} />
            </label>
            <div className="form-field span-2 geocode-row">
              <div className="geocode-fields">
                <label className="form-field">
                  <span>Latitude</span>
                  <input value={form.latitude} onChange={(e) => updateField("latitude", e.target.value)} />
                </label>
                <label className="form-field">
                  <span>Longitude</span>
                  <input value={form.longitude} onChange={(e) => updateField("longitude", e.target.value)} />
                </label>
              </div>
              {business.status !== "draft" ? (
                <button
                  type="button"
                  className="button-link secondary geocode-button"
                  onClick={handleGeocode}
                  disabled={geocoding}
                >
                  {geocoding ? "Geocoding…" : "Geocode address"}
                </button>
              ) : null}
              {geocodeError ? <small className="field-error">{geocodeError}</small> : null}
            </div>
            {business.status === "draft" ? (
              <div className="form-field span-2">
                <button
                  type="button"
                  className="secondary"
                  onClick={handlePreviewLocation}
                  disabled={previewingLocation || approvingLocation}
                >
                  {previewingLocation ? "Checking location…" : "Preview Location"}
                </button>
                {locationPreview ? (
                  <div>
                    <p>Stored address: {locationPreview.stored_address}</p>
                    <p>Matched address from {locationPreview.provider}: {locationPreview.matched_address || "No match"}</p>
                    <p>
                      Proposed coordinates:{" "}
                      {locationPreview.latitude != null && locationPreview.longitude != null
                        ? `${locationPreview.latitude}, ${locationPreview.longitude}`
                        : "None"}
                    </p>
                    {locationPreview.warning ? <p className="error">{locationPreview.warning}</p> : null}
                    {locationPreview.acceptable ? (
                      <button type="button" onClick={() => setConfirmLocation(true)} disabled={approvingLocation}>
                        Approve Location
                      </button>
                    ) : null}
                  </div>
                ) : null}
              </div>
            ) : null}
          </div>
        </section>

        <section className="panel" id="categories">
          <h2>Categories</h2>
          <CategorySelect
            value={form.category}
            onChange={(value) => updateField("category", value)}
            error={fieldErrors.category?.[0]}
          />
        </section>

        <section className="panel" id="contact">
          <h2>Contact</h2>
          <div className="form-grid">
            <label className="form-field"><span>Phone</span><input value={form.phone} onChange={(e) => updateField("phone", e.target.value)} /></label>
            <label className="form-field"><span>Contact email</span><input value={form.contact_info} onChange={(e) => updateField("contact_info", e.target.value)} placeholder="Optional" /></label>
            <label className="form-field"><span>Website</span><input value={form.website} onChange={(e) => updateField("website", e.target.value)} /></label>
            <label className="form-field"><span>Instagram</span><input value={form.instagram} onChange={(e) => updateField("instagram", e.target.value)} /></label>
          </div>
        </section>

      <section className="panel" id="owner">
        <h2>Owner</h2>
        <dl className="meta-grid">
          <div><dt>Claim status</dt><dd>{business.is_unclaimed ? "Unclaimed" : "Assigned owner"}</dd></div>
          <div><dt>Owner user ID</dt><dd>{business.owner_id ?? "—"}</dd></div>
          {business.owner_id ? (
            <div><dt>Owner profile</dt><dd><Link to={`/users/${business.owner_id}`}>View owner</Link></dd></div>
          ) : null}
        </dl>
        <OwnerUserSelect
          value={form.owner_id || "unclaimed"}
          onChange={(ownerId) => updateField("owner_id", ownerId)}
        />
        <div className="form-actions">
          <button type="button" disabled={saving || actionLoading} onClick={saveOwner}>
            {saving ? "Saving…" : "Save owner"}
          </button>
        </div>
      </section>

        <section className="panel" id="status">
          <h2>Status &amp; visibility</h2>
          <BusinessFormFields
            values={form}
            errors={fieldErrors}
            onChange={updateField}
            hideBusinessName
            hideOwner
            omitSections={DETAIL_STATUS_FIELD_OMIT}
          />
          <section className="actions-panel inline-actions">
          <div className="row">
            {business.status !== "published" ? (
              <button type="button" disabled={actionLoading || saving} onClick={() => runQuickAction("Business published.", () => apiFetch(`/admin/businesses/${business.id}/publish/`, { method: "POST" }))}>Publish</button>
            ) : null}
            {business.status !== "hidden" ? (
              <button type="button" className="secondary" disabled={actionLoading || saving} onClick={() => runQuickAction("Business hidden.", () => apiFetch(`/admin/businesses/${business.id}/hide/`, { method: "POST" }))}>Hide</button>
            ) : null}
            <button type="button" className="secondary" disabled={actionLoading || saving} onClick={() => runQuickAction(business.is_featured ? "Business unfeatured." : "Business featured.", () => apiFetch(`/admin/businesses/${business.id}/feature/`, { method: "POST", body: JSON.stringify({ is_featured: !business.is_featured }) }))}>{business.is_featured ? "Unfeature" : "Feature"}</button>
            <button type="button" className="danger" disabled={actionLoading || saving} onClick={() => { setDeleteConfirmName(""); setDeleteStep(1); }}>Delete business</button>
          </div>
          <dl className="meta-grid compact-meta">
            <div><dt>Created</dt><dd>{formatDate(business.created_at)}</dd></div>
            <div><dt>Updated</dt><dd>{formatDate(business.updated_at)}</dd></div>
            <div><dt>Premium</dt><dd>{business.premium_status}</dd></div>
          </dl>
          </section>
        </section>

        <div className="form-actions business-save-bar-footer">
          <button type="submit" disabled={saving || actionLoading || !isDirty}>
            {saving ? "Saving..." : "Save changes"}
          </button>
        </div>
      </form>

      <BusinessMediaSection
        businessId={business.id}
        images={business.images}
        onChange={loadBusiness}
        onToast={showToast}
      />

      <section className="panel" id="claims">
        <h2>Related claims</h2>
        {claims.length === 0 ? (
          <p className="muted">No claims for this business.</p>
        ) : (
          <table>
            <thead><tr><th>ID</th><th>Requester</th><th>Status</th><th>Created</th></tr></thead>
            <tbody>
              {claims.map((claim) => (
                <tr key={claim.id}>
                  <td>{claim.id}</td>
                  <td>{claim.requester_username}</td>
                  <td>{claim.status}</td>
                  <td>{formatDate(claim.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>

      <section className="panel" id="audit">
        <h2>Audit</h2>
        {auditRows.length === 0 ? (
          <p className="muted">No audit entries for this business yet.</p>
        ) : (
          <table>
            <thead><tr><th>When</th><th>Actor</th><th>Action</th><th>Summary</th></tr></thead>
            <tbody>
              {auditRows.map((row) => (
                <tr key={row.id}>
                  <td>{formatDate(row.created_at)}</td>
                  <td>{row.actor_username}</td>
                  <td>{row.action_type}</td>
                  <td>{row.summary}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>

      {confirmLocation && locationPreview ? (
        <div className="modal-backdrop">
          <div className="modal-card" role="dialog" aria-modal="true">
            <h3>Approve location?</h3>
            <p>
              Save {locationPreview.latitude}, {locationPreview.longitude} for <strong>{displayName}</strong>.
              The address and source category stay unchanged.
            </p>
            {locationPreview.has_existing_coordinates ? (
              <p>This replaces the coordinates already stored for this draft.</p>
            ) : null}
            <div className="modal-actions">
              <button type="button" className="secondary" disabled={approvingLocation} onClick={() => setConfirmLocation(false)}>
                Cancel
              </button>
              <button type="button" disabled={approvingLocation} onClick={handleApproveLocation}>
                {approvingLocation ? "Saving…" : "Approve Location"}
              </button>
            </div>
          </div>
        </div>
      ) : null}

      {deleteStep > 0 ? (
        <div className="modal-backdrop">
          <div className="modal-card" role="dialog" aria-modal="true">
            {deleteStep === 1 ? (
              <>
                <h3>Delete business?</h3>
                <p>This permanently deletes <strong>{displayName}</strong>.</p>
                <p>{mediaDeletionWarning(business.images.length)}</p>
                <div className="modal-actions">
                  <button type="button" className="secondary" onClick={() => setDeleteStep(0)}>Cancel</button>
                  <button type="button" className="danger" onClick={() => setDeleteStep(2)}>Continue</button>
                </div>
              </>
            ) : (
              <>
                <h3>Confirm deletion</h3>
                <p>Type <strong>{displayName}</strong> to permanently delete this business and its stored images.</p>
                <p>{mediaDeletionWarning(business.images.length)}</p>
                <input value={deleteConfirmName} onChange={(e) => setDeleteConfirmName(e.target.value)} placeholder={displayName} />
                <div className="modal-actions">
                  <button type="button" className="secondary" onClick={() => setDeleteStep(1)}>Back</button>
                  <button type="button" className="danger" disabled={deleteConfirmName !== displayName || saving} onClick={handleDelete}>{saving ? "Deleting…" : "Delete permanently"}</button>
                </div>
              </>
            )}
          </div>
        </div>
      ) : null}
    </div>
  );
}
