import React, { useEffect, useMemo, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import "./styles.css";

const API = import.meta.env.VITE_API_URL || "http://localhost:8000";
const ACCEPTED_FILES = ".pdf,.jpg,.jpeg,.png,.tif,.tiff,.xlsx,.xls,.csv";

const ICONS = {
  activity: "M3 12h4l3-8 4 16 3-8h4",
  alert: "M12 9v4m0 4h.01M10.3 3.9 2.8 17a2 2 0 0 0 1.7 3h15a2 2 0 0 0 1.7-3l-7.5-13.1a2 2 0 0 0-3.4 0Z",
  arrow: "M7 17 17 7M7 7h10v10",
  check: "m5 12 4 4L19 6",
  chevron: "m9 18 6-6-6-6",
  close: "m18 6-12 12M6 6l12 12",
  file: "M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8Zm0 0v6h6M8 13h8M8 17h8",
  filter: "M4 5h16M7 12h10m-7 7h4",
  plus: "M12 5v14m-7-7h14",
  refresh: "M20 7v5h-5M4 17v-5h5m-4.1-3a7 7 0 0 1 11.6-2.6L20 12M4 12l3.5 5.6A7 7 0 0 0 19.1 15",
  search: "m20 20-4.4-4.4M18 10.5a7.5 7.5 0 1 1-15 0 7.5 7.5 0 0 1 15 0Z",
  sparkle: "m12 3 1.9 5.8L20 11l-6.1 2.2L12 19l-1.9-5.8L4 11l6.1-2.2L12 3Zm7 12 .9 2.1L22 18l-2.1.9L19 21l-.9-2.1L16 18l2.1-.9L19 15Z",
  upload: "M12 16V4m0 0L7 9m5-5 5 5M4 16v3a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-3",
};

function Icon({ name, size = 18, className = "" }) {
  return (
    <svg className={className} width={size} height={size} viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <path d={ICONS[name]} stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

async function api(path, options, timeoutMs = 15000) {
  const { signal, ...requestOptions } = options || {};
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), timeoutMs);
  let response;
  try {
    response = await fetch(`${API}${path}`, {
      ...requestOptions,
      signal: signal || controller.signal,
    });
  } catch (error) {
    if (error.name === "AbortError") throw new Error("The API request timed out. Check the backend and try again.");
    throw new Error("Could not reach the API. Check that the backend is running.");
  } finally {
    clearTimeout(timeout);
  }
  if (!response.ok) {
    const body = await response.text();
    try {
      const parsed = JSON.parse(body);
      throw new Error(parsed.detail || body || `Request failed (${response.status})`);
    } catch (error) {
      if (error instanceof SyntaxError) {
        throw new Error(body || `Request failed (${response.status})`);
      }
      throw error;
    }
  }
  return response.json();
}

function statusName(document) {
  if (document.validation_status) return document.validation_status;
  if (document.status === "manual_review" || document.status === "failed") return "requires_review";
  return "pending_review";
}

function StatusBadge({ value }) {
  const label = (value || "queued").replaceAll("_", " ");
  const descriptions = {
    pending_review: "Extraction passed validation checks and is waiting for human approval.",
    requires_review: "Missing, uncertain, duplicate, or inconsistent values need verification or correction.",
    approved: "A human reviewer approved this invoice.",
  };
  return <span className={`badge badge-${value || "queued"}`} title={descriptions[value] || label}>{label}</span>;
}

function formatBytes(bytes = 0) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function formatDate(value) {
  if (!value) return "—";
  return new Intl.DateTimeFormat(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
  }).format(new Date(value));
}

function App() {
  const [documents, setDocuments] = useState([]);
  const [selected, setSelected] = useState(null);
  const [activeView, setActiveView] = useState("all");
  const [query, setQuery] = useState("");
  const [semantic, setSemantic] = useState(false);
  const [searching, setSearching] = useState(false);
  const [searchResults, setSearchResults] = useState(null);
  const [loading, setLoading] = useState(true);
  const [uploading, setUploading] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [apiOnline, setApiOnline] = useState(true);
  const [toast, setToast] = useState(null);
  const fileInput = useRef(null);
  const loadingRef = useRef(false);

  function notify(message, type = "success") {
    setToast({ message, type, id: Date.now() });
  }

  async function loadDocuments(showLoading = false) {
    if (loadingRef.current) return;
    loadingRef.current = true;
    if (showLoading) setLoading(true);
    try {
      const records = await api("/api/documents/?limit=500");
      setDocuments(records);
      setApiOnline(true);
    } catch (error) {
      setApiOnline(false);
      if (showLoading) notify(error.message || "Could not load documents", "error");
    } finally {
      if (showLoading) setLoading(false);
      loadingRef.current = false;
    }
  }

  async function openDocument(id) {
    try {
      setSelected(await api(`/api/documents/${id}`));
    } catch (error) {
      notify(error.message || "Could not open document", "error");
    }
  }

  useEffect(() => {
    loadDocuments(true);
    const timer = setInterval(() => loadDocuments(), 3000);
    return () => clearInterval(timer);
  }, []);

  useEffect(() => {
    if (!selected?._id || !["queued", "processing"].includes(selected.status)) return undefined;
    const timer = setInterval(async () => {
      try {
        setSelected(await api(`/api/documents/${selected._id}`));
      } catch {
        // The dashboard poll reports API connectivity without interrupting an open review.
      }
    }, 3000);
    return () => clearInterval(timer);
  }, [selected?._id]);

  useEffect(() => {
    if (!toast) return undefined;
    const timer = setTimeout(() => setToast(null), 4200);
    return () => clearTimeout(timer);
  }, [toast]);

  const counts = useMemo(() => ({
    total: documents.length,
    processing: documents.filter(item => ["queued", "processing"].includes(item.status)).length,
    review: documents.filter(item => statusName(item) === "requires_review").length,
    approved: documents.filter(item => statusName(item) === "approved").length,
  }), [documents]);

  const visibleDocuments = useMemo(() => {
    if (activeView === "review") return documents.filter(item => statusName(item) === "requires_review");
    if (activeView === "approved") return documents.filter(item => statusName(item) === "approved");
    if (activeView === "processing") return documents.filter(item => ["queued", "processing"].includes(item.status));
    return documents;
  }, [documents, activeView]);

  async function handleUpload(fileList) {
    const files = Array.from(fileList || []);
    if (!files.length) return;
    setUploading(true);
    const form = new FormData();
    files.forEach(file => form.append("files", file));
    try {
      const result = await api("/api/documents/upload", { method: "POST", body: form }, 120000);
      const failedCount = result.uploaded.filter(item => item.status === "failed").length;
      const duplicateCount = result.uploaded.filter(item => item.duplicate_file).length;
      const queuedCount = result.uploaded.length - failedCount - duplicateCount;
      if (failedCount) {
        notify(`${queuedCount} queued; ${failedCount} need attention${duplicateCount ? `; ${duplicateCount} duplicate${duplicateCount === 1 ? "" : "s"} skipped` : ""}.`, failedCount === files.length ? "error" : "warning");
      } else if (duplicateCount === result.uploaded.length) {
        notify("No new documents added; those files are already in your workspace.", "warning");
      } else {
        notify(`${queuedCount} document${queuedCount === 1 ? "" : "s"} queued${duplicateCount ? `; ${duplicateCount} duplicate${duplicateCount === 1 ? "" : "s"} skipped` : ""}. Processing continues in the background.`);
      }
      await loadDocuments();
    } catch (error) {
      notify(error.message || "Upload failed. Please try again.", "error");
    } finally {
      setUploading(false);
      if (fileInput.current) fileInput.current.value = "";
    }
  }

  async function submitSearch(event) {
    event.preventDefault();
    if (!query.trim()) {
      setSearchResults(null);
      return;
    }
    const params = new URLSearchParams({ q: query.trim(), semantic: String(semantic), limit: "30" });
    setSearching(true);
    try {
      const result = await api(`/api/search?${params}`, undefined, semantic ? 120000 : 15000);
      setSearchResults(result.results || []);
      if (semantic && result.mode !== "semantic") {
        notify("Semantic search is unavailable; showing keyword matches instead.", "warning");
      } else {
        notify(`${result.results?.length || 0} matching invoice${result.results?.length === 1 ? "" : "s"} found.`);
      }
    } catch (error) {
      notify(error.message || "Search failed.", "error");
    } finally {
      setSearching(false);
    }
  }

  async function reprocess(document) {
    try {
      await api(`/api/documents/${document._id}/reprocess`, { method: "POST" });
      notify(`Reprocessing started for ${document.filename}.`);
      await loadDocuments();
    } catch (error) {
      notify(error.message || "Could not reprocess document.", "error");
    }
  }

  async function saveCorrection(invoiceId, invoice) {
    try {
      const result = await api(`/api/invoices/${invoiceId}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(invoice),
      });
      if (result.semantic_index_warning) {
        notify(`Corrections saved, but semantic search needs reindexing: ${result.semantic_index_warning}`, "warning");
      } else {
        notify("Corrections saved and validation refreshed.");
      }
      await Promise.all([openDocument(selected._id), loadDocuments()]);
    } catch (error) {
      notify(error.message || "Could not save corrections.", "error");
    }
  }

  async function approveInvoice(invoiceId) {
    try {
      await api(`/api/invoices/${invoiceId}/approve`, { method: "POST" });
      notify("Invoice approved.");
      await Promise.all([openDocument(selected._id), loadDocuments()]);
    } catch (error) {
      notify(error.message || "Approval failed. Resolve the review findings first.", "error");
    }
  }

  function changeView(view) {
    setActiveView(view);
    setSearchResults(null);
  }

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <a className="brand" href="#" onClick={event => event.preventDefault()}>
          <span className="brand-mark">D</span>
          <span className="brand-copy"><strong>DocuNexus</strong><small>Document intelligence</small></span>
        </a>
        <div className="side-label">WORKSPACE</div>
        <nav className="side-nav" aria-label="Workspace navigation">
          <button className={activeView === "all" ? "selected" : ""} onClick={() => changeView("all")}><Icon name="file" /><span className="nav-label">All documents</span><span className="nav-count">{counts.total}</span></button>
          <button className={activeView === "processing" ? "selected" : ""} onClick={() => changeView("processing")}><Icon name="activity" /><span className="nav-label">In progress</span><span className="nav-count">{counts.processing}</span></button>
          <button className={activeView === "review" ? "selected" : ""} onClick={() => changeView("review")}><Icon name="alert" /><span className="nav-label">Needs review</span><span className="nav-count">{counts.review}</span></button>
          <button className={activeView === "approved" ? "selected" : ""} onClick={() => changeView("approved")}><Icon name="check" /><span className="nav-label">Approved</span><span className="nav-count">{counts.approved}</span></button>
        </nav>
        <div className="sidebar-bottom">
          <span className={`connection-dot ${apiOnline ? "online" : "offline"}`} />
          <span>{apiOnline ? "API connected" : "API unavailable"}</span>
          <button aria-label="Refresh documents" title="Refresh documents" onClick={() => loadDocuments(true)}><Icon name="refresh" size={16} /></button>
        </div>
      </aside>

      <main className="workspace">
        <header className="topbar">
          <div className="breadcrumb"><span>Workspace</span><Icon name="chevron" size={14} /><strong>Documents</strong></div>
          <div className="topbar-actions">
            <span className="updated-note"><span className={`connection-dot ${apiOnline ? "online" : "offline"}`} /> {apiOnline ? "Connected · live updates" : "Backend unavailable"}</span>
            <button className="button button-primary" onClick={() => fileInput.current?.click()} disabled={uploading}>
              <Icon name="plus" size={17} /> {uploading ? "Uploading…" : "Upload documents"}
            </button>
            <input ref={fileInput} className="visually-hidden" type="file" multiple accept={ACCEPTED_FILES} onChange={event => handleUpload(event.target.files)} />
          </div>
        </header>

        <div className="page-content">
          <section className="page-heading">
            <div>
              <p className="eyebrow">DOCUMENT OPERATIONS</p>
              <h1>Documents</h1>
              <p className="subheading">Upload, process, review and find invoice records in one place.</p>
            </div>
            <div className="heading-meta"><span className="secure-mark"><Icon name="check" size={14} /></span> Secure document workspace</div>
          </section>

          <section className="stats-grid" aria-label="Document summary">
            <StatCard label="Total documents" value={counts.total} icon="file" tone="blue" detail="In your workspace" />
            <StatCard label="Processing" value={counts.processing} icon="activity" tone="violet" detail="Background jobs" />
            <StatCard label="Needs review" value={counts.review} icon="alert" tone="amber" detail="Requires your attention" />
            <StatCard label="Approved" value={counts.approved} icon="check" tone="green" detail="Human verified" />
          </section>

          <section
            className={`upload-zone ${dragging ? "drag-active" : ""} ${uploading ? "is-uploading" : ""}`}
            onDragOver={event => { event.preventDefault(); setDragging(true); }}
            onDragLeave={event => { if (!event.currentTarget.contains(event.relatedTarget)) setDragging(false); }}
            onDrop={event => { event.preventDefault(); setDragging(false); handleUpload(event.dataTransfer.files); }}
          >
            <div className="upload-icon"><Icon name="upload" size={21} /></div>
            <div className="upload-copy">
              <strong>{uploading ? "Uploading your documents…" : dragging ? "Drop files to upload" : "Add invoices to your workspace"}</strong>
              <span>Drag and drop files here, or <button onClick={() => fileInput.current?.click()} disabled={uploading}>browse files</button></span>
            </div>
            <span className="file-support">PDF, JPG, PNG, TIFF, XLSX, XLS, CSV</span>
          </section>

          <section className="document-section">
            <div className="section-toolbar">
              <div>
                <h2>{activeView === "all" ? "Recent documents" : activeView === "review" ? "Needs review" : activeView === "approved" ? "Approved documents" : "Processing queue"}</h2>
                <p>{visibleDocuments.length} document{visibleDocuments.length === 1 ? "" : "s"}</p>
              </div>
              <form className="search-form" onSubmit={submitSearch}>
                <Icon name="search" size={17} />
                <input value={query} onChange={event => setQuery(event.target.value)} placeholder="Search items, date, supplier, customer, invoice…" aria-label="Search invoices" />
                {query && <button className="clear-search" type="button" onClick={() => { setQuery(""); setSearchResults(null); }} aria-label="Clear search"><Icon name="close" size={15} /></button>}
                <label className={`semantic-toggle ${semantic ? "enabled" : ""}`} title="Search by meaning, company industry, product category, and line-item descriptions">
                  <input type="checkbox" checked={semantic} onChange={event => setSemantic(event.target.checked)} />
                  <Icon name="sparkle" size={15} /> Semantic
                </label>
                <button className="button button-search" type="submit" disabled={!query.trim() || searching}>
                  {searching ? <><span className="spinner" /> Searching…</> : "Search"}
                </button>
              </form>
            </div>

            {searchResults && (
              <div className="search-summary">
                <span>Search results for <strong>“{query}”</strong></span>
                <button onClick={() => setSearchResults(null)}>Back to documents</button>
              </div>
            )}

            <div className="table-wrap">
              <table className="documents-table">
                <thead>
                  <tr><th>Document</th><th>Extraction</th><th>Review status</th><th>Size</th><th>Uploaded</th><th aria-label="Actions" /></tr>
                </thead>
                <tbody>
                  {searchResults
                    ? searchResults.map(result => (
                      <tr key={result._id} className="document-row" onClick={() => openDocument(result.document_id)}>
                        <td><DocumentName filename={result.source_filename || result.filename || "Invoice document"} subline={result.extracted?.invoice_number || result.extracted?.supplier_name || "Open invoice details"} /></td>
                        <td><StatusBadge value="completed" /></td>
                        <td><StatusBadge value={result.review_status || (result.validation?.requires_manual_review ? "requires_review" : "pending_review")} /></td>
                        <td>—</td><td>—</td><td><Icon name="chevron" size={16} /></td>
                      </tr>
                    ))
                    : visibleDocuments.map(document => (
                      <tr key={document._id} className="document-row" onClick={() => openDocument(document._id)}>
                        <td><DocumentName filename={document.filename} subline={`${(document.file_type || "file").toUpperCase()} · ${formatBytes(document.size_bytes)}`} /></td>
                        <td>
                          <StatusBadge value={document.status} />
                          {document.status === "processing" && <div className="mini-progress"><span /></div>}
                          {document.status === "processing" && <small className="stage-note">{document.current_stage || "Extracting and validating"}</small>}
                        </td>
                        <td><StatusBadge value={statusName(document)} /></td>
                        <td className="muted-cell">{formatBytes(document.size_bytes)}</td>
                        <td className="muted-cell">{formatDate(document.created_at)}</td>
                        <td className="row-action">
                          {document.status === "failed"
                            ? <button className="icon-button" title="Reprocess document" aria-label={`Reprocess ${document.filename}`} onClick={event => { event.stopPropagation(); reprocess(document); }}><Icon name="refresh" size={16} /></button>
                            : <Icon name="chevron" size={16} />}
                        </td>
                      </tr>
                    ))}
                </tbody>
              </table>
              {!loading && (searchResults ? searchResults.length === 0 : visibleDocuments.length === 0) && (
                <div className="empty-state">
                  <span className="empty-icon"><Icon name={activeView === "review" ? "check" : "file"} size={22} /></span>
                  <strong>{!apiOnline && !searchResults ? "Backend unavailable" : searchResults ? "No matching invoices" : activeView === "review" ? "All caught up" : "No documents here yet"}</strong>
                  <p>{!apiOnline && !searchResults ? "Connect to the backend to load documents and process uploads." : searchResults ? "Try a different invoice number, supplier, or search mode." : activeView === "review" ? "There are no documents requiring review." : "Upload a document to start extracting invoice data."}</p>
                  {searchResults && <button className="text-button" onClick={() => { setQuery(""); setSearchResults(null); }}>Clear search</button>}
                  {!apiOnline && !searchResults && <button className="text-button" onClick={() => loadDocuments(true)}>Retry connection</button>}
                </div>
              )}
              {loading && <div className="loading-state"><span className="spinner" /> Loading documents…</div>}
            </div>
          </section>
        </div>
      </main>

      {selected && (
        <DocumentDrawer
          document={selected}
          onClose={() => setSelected(null)}
          onSave={saveCorrection}
          onApprove={approveInvoice}
          onReprocess={reprocess}
          notify={notify}
        />
      )}
      {toast && <div key={toast.id} className={`toast toast-${toast.type}`} role="status" aria-live="polite"><span className="toast-icon"><Icon name={toast.type === "error" ? "alert" : "check"} size={17} /></span>{toast.message}<button aria-label="Dismiss notification" onClick={() => setToast(null)}><Icon name="close" size={16} /></button></div>}
    </div>
  );
}

function StatCard({ label, value, icon, tone, detail }) {
  return (
    <article className="stat-card">
      <span className={`stat-icon icon-${tone}`}><Icon name={icon} size={19} /></span>
      <div className="stat-text"><span>{label}</span><strong>{value}</strong><small>{detail}</small></div>
    </article>
  );
}

function DocumentName({ filename, subline }) {
  return (
    <div className="document-name">
      <span className="file-icon"><Icon name="file" size={19} /></span>
      <span className="document-name-copy"><strong title={filename}>{filename}</strong><small>{subline}</small></span>
    </div>
  );
}

function DocumentDrawer({ document, onClose, onSave, onApprove, onReprocess, notify }) {
  const validationStatus = statusName(document);
  return (
    <div className="drawer-backdrop" onMouseDown={event => { if (event.target === event.currentTarget) onClose(); }}>
      <aside className="review-drawer" role="dialog" aria-modal="true" aria-labelledby="drawer-title">
        <header className="drawer-header">
          <div className="drawer-heading">
            <span className="drawer-file-icon"><Icon name="file" size={20} /></span>
            <div><h2 id="drawer-title">{document.filename}</h2><p>{(document.file_type || "file").toUpperCase()} · {formatBytes(document.size_bytes)} · Uploaded {formatDate(document.created_at)}</p></div>
          </div>
          <button className="icon-button close-drawer" onClick={onClose} aria-label="Close document review"><Icon name="close" size={19} /></button>
        </header>
        <div className="drawer-statusbar">
          <div><span className="status-label">Extraction</span><StatusBadge value={document.status} /></div>
          <div><span className="status-label">Validation</span><StatusBadge value={validationStatus} /></div>
          {document.status === "failed" && <button className="button button-outline" onClick={() => onReprocess(document)}><Icon name="refresh" size={15} /> Reprocess</button>}
        </div>
        <div className="review-grid">
          <section className="original-panel">
            <div className="panel-title"><div><h3>Original document</h3><p>Source file for verification</p></div><a href={`${API}/api/documents/${document._id}/preview`} target="_blank" rel="noreferrer" className="icon-button" title="Open document preview"><Icon name="arrow" size={16} /></a></div>
            <iframe title={`Original ${document.filename}`} src={`${API}/api/documents/${document._id}/preview`} />
          </section>
          <section className="review-panel">
            {document.failure && <div className="failure-banner"><Icon name="alert" size={18} /><div><strong>Processing could not finish</strong><p>{document.failure}</p><small>The original is available on the left. Correct the file if needed, then reprocess it.</small></div></div>}
            {document.status === "processing" && <div className="processing-banner"><span className="spinner" /><div><strong>Processing document</strong><p>{document.current_stage || "Reading, extracting, and validating invoice data…"}</p></div></div>}
            {document.invoices?.length
              ? document.invoices.map(record => (
                <InvoiceReview
                  key={record._id}
                  record={record}
                  onSave={onSave}
                  onApprove={onApprove}
                  notify={notify}
                />
              ))
              : !document.failure && document.status !== "processing" && <div className="empty-review"><Icon name="activity" size={21} /><strong>No extracted invoice yet</strong><p>Results will appear here when processing finishes.</p></div>}
          </section>
        </div>
      </aside>
    </div>
  );
}

function InvoiceReview({ record, onSave, onApprove, notify }) {
  const [draft, setDraft] = useState(record.extracted || {});
  const [saving, setSaving] = useState(false);
  const [approving, setApproving] = useState(false);
  const [expanded, setExpanded] = useState(true);
  const validation = record.validation || { errors: [], requires_manual_review: false };
  const reviewStatus = record.review_status || (validation.requires_manual_review ? "requires_review" : "pending_review");
  const isDirty = JSON.stringify(draft) !== JSON.stringify(record.extracted || {});

  useEffect(() => setDraft(record.extracted || {}), [record.extracted]);

  function setField(field, value) {
    setDraft(current => ({
      ...current,
      [field]: value,
      uncertain_fields: (current.uncertain_fields || []).filter(item => item !== field),
    }));
  }

  async function save() {
    setSaving(true);
    try {
      await onSave(record._id, draft);
    } finally {
      setSaving(false);
    }
  }

  async function approve() {
    setApproving(true);
    try {
      await onApprove(record._id);
    } finally {
      setApproving(false);
    }
  }

  return (
    <article className="invoice-review-card">
      <button className="invoice-card-heading" onClick={() => setExpanded(value => !value)} aria-expanded={expanded}>
        <span><small>EXTRACTED INVOICE</small><strong>{draft.invoice_number || "Invoice number not found"}</strong></span>
        <span className="invoice-heading-right"><StatusBadge value={reviewStatus} /><Icon name="chevron" size={17} className={expanded ? "rotate-down" : ""} /></span>
      </button>
      {expanded && (
        <>
          {validation.errors?.length > 0 && (
            <div className="findings">
              <div className="findings-heading"><Icon name="alert" size={17} /><strong>{validation.errors.length} finding{validation.errors.length === 1 ? "" : "s"} to resolve</strong></div>
              <ul>{validation.errors.map((error, index) => <li key={`${error.code}-${error.field}-${index}`}><strong>{error.field?.replaceAll("_", " ") || error.code}:</strong> {error.message}</li>)}</ul>
            </div>
          )}
          {record.cross_document_comparisons?.map((comparison, index) => (
            <div className="comparison-note" key={`${comparison.invoice_id}-${index}`}>
              <strong>Cross-document check · {comparison.filename || "related invoice"}</strong>
              {comparison.mismatches?.length
                ? comparison.mismatches.map((mismatch, mismatchIndex) => <p key={`${mismatch.field}-${mismatchIndex}`}>{mismatch.field.replaceAll("_", " ")}: {String(mismatch.current_value ?? "missing")} <span>vs</span> {String(mismatch.compared_value ?? "missing")}</p>)
                : <p>Compared fields match.</p>}
            </div>
          ))}
          <div className="invoice-fields">
            {[
              ["invoice_number", "Invoice number", "text"],
              ["invoice_date", "Invoice date", "date"],
              ["supplier_name", "Supplier", "text"],
              ["customer_name", "Customer", "text"],
              ["currency", "Currency", "text"],
              ["subtotal", "Subtotal", "number", "0.01"],
              ["tax", "Tax amount", "number", "0"],
              ["total", "Total", "number", "0.01"],
            ].map(([field, label, type, min]) => (
              <label key={field}>{label}<input type={type} min={min} step={type === "number" ? "any" : undefined} value={draft[field] ?? ""} onChange={event => setField(field, event.target.value || null)} /></label>
            ))}
            <label>Tax rate (%)<input type="number" min="0" step="any" value={draft.tax_rate == null ? "" : Number(draft.tax_rate) * 100} onChange={event => setField("tax_rate", event.target.value === "" ? null : Number(event.target.value) / 100)} /></label>
          </div>
          <div className="line-items-heading"><h4>Line items <span>{draft.line_items?.length || 0}</span></h4><button className="text-button" onClick={() => setDraft(current => ({ ...current, line_items: [...(current.line_items || []), { description: null, quantity: null, unit_price: null, amount: null }] }))}><Icon name="plus" size={15} /> Add item</button></div>
          {draft.line_items?.length > 0 && (
            <div className="line-items-table">
              <div className="line-items-labels"><span>Description</span><span>Qty</span><span>Unit price</span><span>Amount</span><span /></div>
              {draft.line_items.map((item, index) => (
                <div className="line-item-row" key={index}>
                  {["description", "quantity", "unit_price", "amount"].map(field => (
                    <input key={field} aria-label={`Line ${index + 1} ${field.replaceAll("_", " ")}`} type={field === "description" ? "text" : "number"} min={field === "quantity" ? "0" : field === "description" ? undefined : "0.01"} step="any" value={item[field] ?? ""} onChange={event => {
                      setDraft(current => ({
                        ...current,
                        line_items: current.line_items.map((line, itemIndex) => itemIndex === index ? { ...line, [field]: event.target.value || null } : line),
                        uncertain_fields: (current.uncertain_fields || []).filter(uncertain => uncertain !== `line_items[${index + 1}].${field}`),
                      }));
                    }} />
                  ))}
                  <button className="icon-button remove-item" title="Remove line item" aria-label={`Remove line ${index + 1}`} onClick={() => setDraft(current => ({ ...current, line_items: current.line_items.filter((_, itemIndex) => itemIndex !== index) }))}><Icon name="close" size={15} /></button>
                </div>
              ))}
            </div>
          )}
          <div className="review-footer">
            {reviewStatus === "approved" && <span className="approved-note"><Icon name="check" size={16} /> Human approved</span>}
            <div className="footer-actions">
              <button className="button button-secondary" disabled={!isDirty || saving} onClick={save}>{saving ? <><span className="button-spinner" /> Saving…</> : "Save corrections"}</button>
              {reviewStatus !== "approved" && (
                <button className="button button-approve" disabled={validation.requires_manual_review || validation.errors?.length > 0 || approving} onClick={approve}>
                  {approving ? <><span className="button-spinner" /> Approving…</> : <><Icon name="check" size={16} /> Approve</>}
                </button>
              )}
            </div>
          </div>
        </>
      )}
    </article>
  );
}

createRoot(document.getElementById("root")).render(<App />);
