// AEGIS v2 — case-based workflow with live SSE agent reasoning + citations.
const $ = (s) => document.querySelector(s);
const $$ = (s) => document.querySelectorAll(s);

const state = { case: null };

// ---------- THEME ----------
const root = document.documentElement;
root.setAttribute("data-theme", localStorage.getItem("aegis-theme") || "dark");
$("#theme-toggle").addEventListener("click", () => {
  const next = root.getAttribute("data-theme") === "dark" ? "light" : "dark";
  root.setAttribute("data-theme", next);
  localStorage.setItem("aegis-theme", next);
});

// ---------- HELPERS ----------
const FMT = (n) => {
  if (n == null || isNaN(n)) return "—";
  n = Number(n);
  if (Math.abs(n) >= 1e9) return "$" + (n / 1e9).toFixed(2) + "B";
  if (Math.abs(n) >= 1e6) return "$" + (n / 1e6).toFixed(2) + "M";
  if (Math.abs(n) >= 1e3) return "$" + (n / 1e3).toFixed(2) + "K";
  return "$" + n.toFixed(2);
};

const recClass = (rec) => {
  if (!rec) return "";
  if (rec.startsWith("APPROVE WITH")) return "conditions";
  if (rec.startsWith("APPROVE")) return "approve";
  if (rec.startsWith("DEFER")) return "defer";
  return "decline";
};

function escapeHtml(s) {
  return (s || "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
}

// ---------- STATUS PILLS ----------
async function refreshStatus() {
  try {
    const r = await fetch("/api/status").then((r) => r.json());
    setPill("parser", r.llamaparse, "LlamaParse");
    const llmLabel = r.nvidia ? `LLM · Llama 3.3 70B` : (r.llm ? "LLM (OpenAI)" : "LLM (heuristic)");
    setPill("llm", r.nvidia || r.llm, llmLabel, (r.nvidia || r.llm) ? "on" : "warn");
    setPill("workflow", r.workflow_engine, r.guardrail ? "Guardrail · 8B" : (r.workflow_engine ? "Workflow OK" : "Workflow fallback"));
    const ap = document.querySelector('.pill[data-pill="alerts"]');
    ap.textContent = `${r.alerts} alerts`;
    ap.className = "pill " + (r.alerts > 0 ? "warn" : "");
  } catch { $$(".pill").forEach((p) => (p.className = "pill off")); }
}
function setPill(name, ok, label, mode) {
  const el = document.querySelector(`.pill[data-pill="${name}"]`);
  if (!el) return;
  el.textContent = label;
  el.className = "pill " + (mode || (ok ? "on" : "off"));
}

// ---------- DEMO SCENARIOS ----------
async function loadDemoCards() {
  try {
    const scenarios = await fetch("/api/demo/scenarios").then((r) => r.json());
    $("#demo-cards").innerHTML = scenarios.map((s, i) => `
      <button class="demo-card" data-id="${s.id}">
        <div>
          <div class="dc-title">${escapeHtml(s.title)}</div>
          <div class="dc-sub">${escapeHtml(s.subtitle)} · ${s.doc_count} doc${s.doc_count > 1 ? "s" : ""}</div>
        </div>
        <span class="dc-arrow"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><path d="M5 12h14M13 6l6 6-6 6"/></svg></span>
      </button>`).join("");
    $$(".demo-card").forEach((b) => b.addEventListener("click", () => launchDemo(b)));
  } catch (e) { console.error(e); }
}
async function launchDemo(btn) {
  const id = btn.dataset.id;
  btn.classList.add("loading");
  btn.querySelector(".dc-sub").textContent = "Parsing PDFs · running LlamaExtract · loading dossier…";
  try {
    const c = await fetch(`/api/demo/${id}`, { method: "POST" }).then((r) => r.json());
    state.case = c;
    showCase();
    refreshReports();
    // Auto-run the pipeline 700ms after the case view appears
    setTimeout(() => runCase(), 800);
  } catch (e) {
    btn.classList.remove("loading");
    alert("Demo failed: " + e.message);
  }
}

// ---------- CASE LIFECYCLE ----------
async function openCase(borrower, profile) {
  const fd = new FormData();
  fd.append("borrower", borrower);
  if (profile) fd.append("profile", profile);
  const c = await fetch("/api/case", { method: "POST", body: fd }).then((r) => r.json());
  state.case = c;
  showCase();
  refreshReports();
}

async function loadCase(caseId) {
  const c = await fetch(`/api/case/${caseId}`).then((r) => r.json());
  state.case = c;
  showCase();
}

function closeCase() {
  state.case = null;
  $("#hero").classList.remove("hidden");
  $("#case-view").classList.add("hidden");
}

function showCase() {
  $("#hero").classList.add("hidden");
  $("#case-view").classList.remove("hidden");
  renderCase();
  $("#case-view").scrollIntoView({ behavior: "smooth" });
}

function renderCase() {
  const c = state.case;
  $("#case-borrower").textContent = c.borrower;
  $("#case-id-mono").textContent = c.id;
  $("#case-profile").textContent = (c.profile || "auto-detect").toUpperCase();
  renderDocTabs();

  // Verdict header
  const sup = c.supervisor;
  const vc = $("#case-verdict");
  if (sup) {
    const dash = 2 * Math.PI * 36;
    const off = dash * (1 - sup.score / 100);
    const stroke = sup.score >= 80 ? "var(--emerald)" : sup.score >= 60 ? "var(--amber)" : "var(--crimson)";
    vc.innerHTML = `
      <div class="vp-rec ${recClass(sup.recommendation)}">
        ${sup.recommendation}
        <small>credit recommendation</small>
      </div>
      <div class="gauge">
        <svg viewBox="0 0 80 80">
          <circle class="track" cx="40" cy="40" r="36"/>
          <circle class="fill" cx="40" cy="40" r="36"
                  stroke-dasharray="${dash}" stroke-dashoffset="${off}" stroke="${stroke}"/>
        </svg>
        <div class="score">${sup.score}<small>/100</small></div>
      </div>`;
  } else {
    vc.innerHTML = `<div class="vp-empty">Awaiting analysis — add documents and click Run</div>`;
  }

  renderChecklist();
  renderDocsList();
  renderActivityFromCase();
  renderNextSteps();
  renderEnrichment();
  renderDiscrepancies();
  renderMemo();
  updateRunButton();
}

function renderDiscrepancies() {
  const d = state.case.discrepancies || [];
  if (!d.length) {
    $("#discrepancies").innerHTML = `<div class="empty-disc">No discrepancies detected across documents.</div>`;
    return;
  }
  $("#discrepancies").innerHTML = d.map((x) => `
    <div class="discrep ${x.severity}">
      <span class="dsev ${x.severity}">${x.severity}</span>
      <div>
        <div>${escapeHtml(x.description)}</div>
        <span class="dcat">${(x.category || "other").replace(/_/g," ")}</span>
      </div>
    </div>`).join("");
}

function renderChecklist() {
  const c = state.case;
  const checklist = c.checklist || { items: [], completeness: 0 };
  const pct = Math.round(checklist.completeness * 100);
  $("#cbar-fill").style.width = pct + "%";
  $("#cbar-text").textContent = `${pct}% complete · ${checklist.have_count || 0}/${checklist.items.length}`;
  $("#checklist").innerHTML = checklist.items.map((i) => `
    <li class="${i.have ? "have" : "miss"}">
      <span class="ico ${i.have ? "have" : "miss"}">${i.have ? "✓" : "○"}</span>
      <div>
        <div class="label">${i.label}</div>
        <div class="why">${i.why}</div>
      </div>
    </li>
  `).join("");
}

function renderDocsList() {
  const docs = state.case.documents || [];
  $("#docs-list").innerHTML = docs.map((d) => {
    const conf = d.classification.confidence || 0;
    const confClass = conf >= 0.6 ? "high" : conf >= 0.3 ? "med" : "low";
    return `
      <div class="doc-row">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6"/></svg>
        <div>
          <div class="doc-name">${escapeHtml(d.filename)}</div>
          <div class="doc-meta">${d.classification.label} · ${d.pages} page${d.pages !== 1 ? "s" : ""} · ${d.parse_mode}</div>
        </div>
        <span class="conf ${confClass}">${Math.round(conf * 100)}%</span>
      </div>`;
  }).join("");
}

function renderNextSteps() {
  const steps = state.case.next_steps || [];
  if (!steps.length) {
    $("#next-steps").innerHTML = `<li><div class="ns-action muted">No actions queued. Add documents to begin.</div></li>`;
    return;
  }
  $("#next-steps").innerHTML = steps.map((s, i) => `
    <li class="p${s.priority}">
      <span class="ns-num">${i + 1}</span>
      <div>
        <div class="ns-action">${s.action}</div>
        <div class="ns-reason">${s.reason}</div>
      </div>
    </li>
  `).join("");
}

function renderEnrichment() {
  const e = state.case.enrichments || {};
  const cards = [];
  if (e.sec_edgar) {
    const r = e.sec_edgar;
    const status = r.status === "ok" ? "ok" : "warn";
    cards.push(`
      <div class="enr-card">
        <div class="enr-title">SEC EDGAR</div>
        <span class="enr-status ${status}">${r.status}</span>
        <div class="enr-body">${r.filings_found || 0} filings found.
          ${(r.recent || []).slice(0, 2).map((f) => `<div class="muted" style="font-size:11px">${f.form || "—"} · ${f.filed_at || "—"}</div>`).join("")}
        </div>
        <a class="enr-link" target="_blank" href="${r.source_url}">source ↗</a>
      </div>`);
  }
  if (e.ofac_sdn) {
    const r = e.ofac_sdn;
    const status = r.match ? "err" : "ok";
    cards.push(`
      <div class="enr-card">
        <div class="enr-title">OFAC SDN Screen</div>
        <span class="enr-status ${status}">${r.match ? "MATCH" : "no match"}</span>
        <div class="enr-body">Soft check against U.S. Treasury sanctions list.</div>
        <a class="enr-link" target="_blank" href="${r.source_url}">source ↗</a>
      </div>`);
  }
  if (e.treasury) {
    const r = e.treasury;
    cards.push(`
      <div class="enr-card">
        <div class="enr-title">Treasury Yields</div>
        <span class="enr-status ${r.status === "ok" ? "ok" : "warn"}">${r.status}</span>
        <div class="enr-body">
          ${r.three_month ? `<div>3M · ${(+r.three_month).toFixed(2)}%</div>` : ""}
          ${r.two_year ? `<div>2Y · ${(+r.two_year).toFixed(2)}%</div>` : ""}
          ${r.ten_year ? `<div>10Y · ${(+r.ten_year).toFixed(2)}%</div>` : ""}
        </div>
        <a class="enr-link" target="_blank" href="${r.source_url}">source ↗</a>
      </div>`);
  }
  $("#enrichment").innerHTML = cards.join("") || `<div class="muted" style="grid-column:1/-1;text-align:center;font-size:12px;padding:24px">Run analysis to fetch public data sources.</div>`;
}

function renderMemo() {
  const c = state.case;
  if (!c.supervisor) {
    $("#memo-body").innerHTML = `<div class="empty"><p>Memo will appear here once Supervisor synthesizes the verdict.</p></div>`;
    return;
  }
  const sup = c.supervisor;
  const ar = c.agent_results || {};
  const fin = ar.financial || {};
  const legal = ar.legal || {};
  const macro = ar.macro || {};

  // Build metrics row using citations
  const finRows = [];
  const cm = fin.commercial_metrics || {};
  const ratios = fin.ratios || {};
  Object.entries(cm).forEach(([k, v]) => {
    finRows.push(metricRow(prettyKey(k), FMT(v.value), v));
  });
  Object.entries(ratios).forEach(([k, v]) => {
    finRows.push(metricRow(prettyKey(k), (v.value != null ? v.value : "—"), null, v.formula));
  });
  const consumer = fin.consumer_metrics || {};
  Object.entries(consumer).forEach(([k, v]) => {
    finRows.push(metricRow(prettyKey(k), FMT(v.value), v));
  });
  const loanTerms = fin.loan_terms || {};
  Object.entries(loanTerms).forEach(([k, v]) => {
    const display = k === "apr" ? v.value + "%" : (k === "term_months" ? v.raw : FMT(v.value));
    finRows.push(metricRow(prettyKey(k), display, v));
  });

  const legalRows = (legal.risk_mentions || []).slice(0, 5).map((r) => `
    <div class="flag" style="display:flex;justify-content:space-between;gap:10px;align-items:center">
      <span>⚠ ${r.category.replace(/_/g, " ")}: "${r.match}"</span>
      <button class="cite-btn" onclick='openCite(${JSON.stringify(r.citation).replace(/'/g, "&#39;")})'>view source</button>
    </div>`).join("");

  const covRows = (legal.covenants || []).slice(0, 4).map((cv) => `
    <div class="metric"><span class="k">${cv.covenant}</span><span class="v">${cv.threshold || "—"}</span>
      <button class="cite-btn" onclick='openCite(${JSON.stringify(cv.citation).replace(/'/g, "&#39;")})'>cite</button>
    </div>`).join("");

  const concRows = (macro.concentration || []).slice(0, 3).map((cc) => `
    <div class="flag medium" style="display:flex;justify-content:space-between;gap:10px;align-items:center">
      <span>↗ ${cc.pct}% revenue concentration</span>
      <button class="cite-btn" onclick='openCite(${JSON.stringify(cc.citation).replace(/'/g, "&#39;")})'>view source</button>
    </div>`).join("");

  $("#memo-body").innerHTML = `
    <div class="agents-row">
      <div class="agent-card">
        <h4>Financial</h4>
        ${finRows.length ? finRows.join("") : '<div class="muted" style="font-size:12px">No financial figures extracted yet.</div>'}
        ${(fin.risk_flags || []).map((f) => `<div class="flag ${f.severity}">⚠ ${f.message}</div>`).join("")}
        <p class="narrative">${escapeHtml(fin.narrative || "")}</p>
      </div>
      <div class="agent-card">
        <h4>Legal &amp; Risk</h4>
        <div class="metric"><span class="k">Severity</span><span class="v" style="color:${legal.severity==='high'?'var(--crimson)':legal.severity==='medium'?'var(--amber)':'var(--emerald)'};font-family:'JetBrains Mono',monospace;font-size:11px;letter-spacing:.15em;text-transform:uppercase">${legal.severity || "—"}</span><span></span></div>
        <div class="metric"><span class="k">Covenants</span><span class="v">${(legal.covenants || []).length}</span><span></span></div>
        <div class="metric"><span class="k">Risk hits</span><span class="v">${(legal.risk_mentions || []).length}</span><span></span></div>
        ${covRows}
        ${legalRows}
        <p class="narrative">${escapeHtml(legal.narrative || "")}</p>
      </div>
      <div class="agent-card">
        <h4>Macro &amp; Industry</h4>
        <div class="metric"><span class="k">Industry</span><span class="v">${(macro.industry || "—").replace(/_/g," ")}</span><span></span></div>
        <div class="metric"><span class="k">Concentration</span><span class="v">${(macro.concentration || []).length} hits</span><span></span></div>
        ${concRows}
        <p class="narrative">${escapeHtml(macro.narrative || "")}</p>
      </div>
    </div>
    <div class="memo-block">${escapeHtml(sup.memo || "")}</div>
  `;
}

function metricRow(label, value, cite, formula) {
  const citeBtn = cite
    ? `<button class="cite-btn" onclick='openCite(${JSON.stringify(cite).replace(/'/g, "&#39;")})'>cite</button>`
    : (formula ? `<span class="mono" title="${formula}">ƒ</span>` : "<span></span>");
  return `<div class="metric"><span class="k">${label}</span><span class="v">${value}</span>${citeBtn}</div>`;
}

function prettyKey(k) {
  return k.replace(/_/g, " ").replace(/\b(\w)/g, (c) => c.toUpperCase()).replace(/Ebitda/, "EBITDA").replace(/Dscr/, "DSCR").replace(/Apr/, "APR");
}

// ---------- CITATION MODAL ----------
window.openCite = function (cite) {
  const body = `
    <div class="cite-doc">${cite.filename}</div>
    <div class="cite-snippet"><em>${escapeHtml(cite.snippet || cite.match || "")}</em></div>
    ${cite.context ? `<div class="cite-context">…${escapeHtml(cite.context)}…</div>` : ""}
  `;
  $("#cite-body").innerHTML = body;
  $("#cite-modal").classList.remove("hidden");
};
$("#cite-close").addEventListener("click", () => $("#cite-modal").classList.add("hidden"));
$(".cite-backdrop").addEventListener("click", () => $("#cite-modal").classList.add("hidden"));

// ---------- ACTIVITY FEED ----------
function pushActivity(kind, tag, message) {
  const row = document.createElement("div");
  row.className = `act-row ${kind}`;
  row.innerHTML = `<span class="led"></span><span class="tag">${tag}</span><span class="msg">${message}</span>`;
  $("#activity").prepend(row);
}
function clearActivity() { $("#activity").innerHTML = ""; }
function renderActivityFromCase() {
  if (state.case && state.case.activity && state.case.activity.length) {
    clearActivity();
    state.case.activity.slice().reverse().forEach((a) => {
      pushActivity(a.kind === "agent" ? "done" : (a.kind === "verdict" ? "done" : "info"), a.kind, a.message);
    });
  }
}

function setStatus(msg) {
  $("#agent-status-bar").innerHTML = `<span class="status-msg">${msg}</span>`;
}

// ---------- DOC VIEWER (center pane) ----------
const docState = { active: null, lineReadCount: 0, mode: "text", pdfRendered: {} };

function renderDocTabs() {
  const docs = (state.case && state.case.documents) || [];
  const tabs = $("#doc-tabs");
  if (!tabs) return;
  if (!docs.length) { tabs.innerHTML = `<span class="muted" style="font-size:11px;padding:4px 8px">no docs yet</span>`; return; }
  tabs.innerHTML = docs.map((d, i) => {
    const active = (docState.active === d.id || (i === 0 && !docState.active)) ? "active" : "";
    const conf = Math.round((d.classification.confidence || 0) * 100);
    return `<button class="doc-tab ${active}" data-tab="${d.id}" title="${escapeHtml(d.filename)}">
      <span>${escapeHtml(d.classification.label || d.filename)}</span>
      <span class="tab-conf">${conf}%</span>
    </button>`;
  }).join("");
  $$(".doc-tab").forEach((b) => b.addEventListener("click", () => setActiveDoc(b.dataset.tab)));
  if (!docState.active && docs[0]) setActiveDoc(docs[0].id);
}

function setActiveDoc(docId) {
  docState.active = docId;
  $$(".doc-tab").forEach((b) => b.classList.toggle("active", b.dataset.tab === docId));
  const doc = (state.case.documents || []).find((d) => d.id === docId);
  if (!doc) { $("#doc-viewport").innerHTML = `<div class="doc-empty">no document selected</div>`; return; }
  const isPdf = /\.pdf$/i.test(doc.filename);
  if (isPdf) { setViewerMode("pdf"); renderPdfDocument(doc); }
  else { setViewerMode("text"); renderTextDocument(doc); }
}

function setViewerMode(mode) {
  docState.mode = mode;
  $$(".viewer-mode").forEach((b) => b.classList.toggle("active", b.dataset.mode === mode));
}

function renderTextDocument(doc) {
  const vp = $("#doc-viewport");
  const lines = (doc.markdown || "(empty)").split("\n");
  vp.innerHTML = `<div class="scan-cursor" id="scan-cursor"></div>` +
    lines.map((l, i) =>
      `<span class="doc-line" data-doc="${doc.id}" data-line="${i}"><span class="line-no">${i+1}</span>${escapeHtml(l) || " "}</span>`
    ).join("");
}

async function renderPdfDocument(doc) {
  const vp = $("#doc-viewport");
  if (docState.pdfRendered[doc.id]) { vp.innerHTML = docState.pdfRendered[doc.id]; return; }
  vp.innerHTML = `<div class="pdf-loading"><div class="bc-loading-bar"></div><div style="margin-top:14px">Loading PDF…</div></div>`;

  // Wait up to 4s for PDF.js to be ready
  for (let i = 0; i < 40 && !window.pdfjsLib; i++) await new Promise(r => setTimeout(r, 100));
  if (!window.pdfjsLib) {
    vp.innerHTML = `<div class="pdf-loading">PDF.js failed to load · falling back to text view</div>`;
    setTimeout(() => { setViewerMode("text"); renderTextDocument(doc); }, 400);
    return;
  }

  try {
    const url = `/api/case/${state.case.id}/document/${doc.id}/file`;
    const loadingTask = window.pdfjsLib.getDocument({ url, disableAutoFetch: false, disableStream: false });
    const pdf = await loadingTask.promise;
    const wrap = document.createElement("div");
    wrap.className = "pdf-pages";
    vp.innerHTML = "";
    vp.appendChild(wrap);

    const dpr = Math.max(1, Math.min(2, window.devicePixelRatio || 1));
    const maxPages = Math.min(pdf.numPages, 12);

    for (let i = 1; i <= maxPages; i++) {
      const page = await pdf.getPage(i);
      const desiredScale = 1.4;
      const viewport = page.getViewport({ scale: desiredScale });
      const pageWrap = document.createElement("div");
      pageWrap.className = "pdf-page-wrap";
      pageWrap.style.width = viewport.width + "px";
      pageWrap.style.height = viewport.height + "px";
      pageWrap.dataset.docId = doc.id;
      pageWrap.dataset.pageNum = i;

      const canvas = document.createElement("canvas");
      // Set the bitmap size (dpr-scaled) and the CSS size separately
      canvas.width = Math.floor(viewport.width * dpr);
      canvas.height = Math.floor(viewport.height * dpr);
      canvas.style.width = viewport.width + "px";
      canvas.style.height = viewport.height + "px";
      pageWrap.appendChild(canvas);

      const textLayer = document.createElement("div");
      textLayer.className = "textLayer";
      textLayer.style.width = viewport.width + "px";
      textLayer.style.height = viewport.height + "px";
      pageWrap.appendChild(textLayer);
      wrap.appendChild(pageWrap);

      const label = document.createElement("div");
      label.className = "pdf-page-num";
      label.textContent = `page ${i} / ${pdf.numPages}`;
      wrap.appendChild(label);

      const ctx = canvas.getContext("2d");
      const renderViewport = page.getViewport({ scale: desiredScale * dpr });
      await page.render({ canvasContext: ctx, viewport: renderViewport }).promise;

      const tc = await page.getTextContent();
      textLayer.innerHTML = "";
      tc.items.forEach((item) => {
        const tx = window.pdfjsLib.Util.transform(viewport.transform, item.transform);
        const fontSize = Math.hypot(tx[0], tx[1]);
        const span = document.createElement("span");
        span.textContent = item.str;
        span.dataset.text = (item.str || "").toLowerCase();
        span.style.left = tx[4] + "px";
        span.style.top = (tx[5] - fontSize) + "px";
        span.style.fontSize = fontSize + "px";
        span.style.fontFamily = item.fontName || "sans-serif";
        textLayer.appendChild(span);
      });
    }

    if (pdf.numPages > maxPages) {
      const more = document.createElement("div");
      more.className = "pdf-page-num";
      more.textContent = `… ${pdf.numPages - maxPages} more pages truncated for preview`;
      wrap.appendChild(more);
    }

    // Add a scanning cursor overlay that moves with read events
    const cursor = document.createElement("div");
    cursor.id = "scan-cursor";
    cursor.className = "scan-cursor pdf-cursor";
    vp.appendChild(cursor);

    docState.pdfRendered[doc.id] = vp.innerHTML;
  } catch (e) {
    console.error("PDF render failed:", e);
    vp.innerHTML = `<div class="pdf-loading">
      <div style="color: var(--crimson)">PDF render failed: ${escapeHtml(e.message || String(e))}</div>
      <div style="font-size: 11px; margin-top: 8px">Switching to text view…</div>
    </div>`;
    setTimeout(() => { setViewerMode("text"); renderTextDocument(doc); }, 700);
  }
}

function highlightLine(docId, lineIdx, reasoning, agent) {
  if (docState.active !== docId) setActiveDoc(docId);
  const el = document.querySelector(`.doc-line[data-doc="${docId}"][data-line="${lineIdx}"]`);
  if (!el) return;
  el.classList.add("highlight");
  setTimeout(() => { el.classList.remove("highlight"); el.classList.add("read"); }, 1500);
  el.scrollIntoView({ block: "center", behavior: "smooth" });
  if (reasoning) {
    const rail = $("#reasoning-rail");
    const b = document.createElement("div");
    b.className = `reason-bubble ${agent || ""}`;
    b.innerHTML = `<div class="b-agent">${(agent||"?").toUpperCase()}</div>${escapeHtml(reasoning)}`;
    rail.appendChild(b);
    setTimeout(() => b.remove(), 6000);
    while (rail.children.length > 5) rail.removeChild(rail.firstChild);
  }
  docState.lineReadCount++;
  $("#read-counter").textContent = `${docState.lineReadCount} lines analyzed`;
}

function onScanLine(d) {
  if (docState.active !== d.doc_id) setActiveDoc(d.doc_id);

  if (docState.mode === "pdf") {
    const pages = document.querySelectorAll(`.pdf-page-wrap[data-doc-id="${d.doc_id}"]`);
    const txt = (d.line_text || "").trim().toLowerCase();
    let targetEl = null;
    if (txt && d.kind === "found") {
      for (const page of pages) {
        const spans = page.querySelectorAll(".textLayer span");
        for (const s of spans) {
          const t = s.dataset.text || "";
          if (t && t.length > 2 && (txt.includes(t) || (t.length > 5 && txt.includes(t.slice(0, 15))))) {
            s.classList.add("found-token");
            targetEl = s;
            break;
          }
        }
        if (targetEl) break;
      }
    }
    if (!targetEl && pages.length) {
      // No precise match — just move cursor down each page progressively
      const which = Math.min(pages.length - 1, Math.floor((d.line_idx || 0) / 30));
      targetEl = pages[which];
    }
    if (targetEl) {
      moveScanCursor(targetEl);
      if (d.kind === "found") {
        docState.lineReadCount++;
        $("#read-counter").textContent = `${docState.lineReadCount} key tokens found`;
        if (d.reasoning || d.line_text) {
          spawnFloatingBubble(targetEl, d.reasoning || d.line_text, d.agent || "agent");
        }
      }
    }
    return;
  }

  // TEXT MODE
  const el = document.querySelector(`.doc-line[data-doc="${d.doc_id}"][data-line="${d.line_idx}"]`);
  if (!el) return;
  if (d.kind === "found") {
    el.classList.add("found");
    docState.lineReadCount++;
    $("#read-counter").textContent = `${docState.lineReadCount} key lines found`;
    if (d.reasoning || d.line_text) {
      spawnFloatingBubble(el, d.reasoning || d.line_text, d.agent || "agent");
    }
  } else {
    el.classList.add("scan");
  }
  moveScanCursor(el);
}

function moveScanCursor(targetEl) {
  let cursor = document.getElementById("scan-cursor");
  const vp = $("#doc-viewport");
  if (!cursor) {
    cursor = document.createElement("div");
    cursor.id = "scan-cursor";
    cursor.className = "scan-cursor";
    vp.appendChild(cursor);
  }
  cursor.classList.add("visible");
  const targetRect = targetEl.getBoundingClientRect();
  const vpRect = vp.getBoundingClientRect();
  const top = targetRect.top - vpRect.top + vp.scrollTop;
  const left = targetRect.left - vpRect.left + vp.scrollLeft - 8;
  const width = Math.max(180, targetRect.width + 16);
  cursor.style.top = top + "px";
  cursor.style.left = left + "px";
  cursor.style.width = width + "px";
  cursor.style.height = targetRect.height + "px";
  // Auto-scroll to keep cursor in view
  if (top + targetRect.height > vp.scrollTop + vp.clientHeight - 80 ||
      top < vp.scrollTop + 80) {
    vp.scrollTo({ top: top - vp.clientHeight / 2, behavior: "smooth" });
  }
}

function spawnFloatingBubble(anchorEl, text, agent) {
  const vp = $("#doc-viewport");
  const anchorRect = anchorEl.getBoundingClientRect();
  const vpRect = vp.getBoundingClientRect();
  const top = anchorRect.top - vpRect.top + vp.scrollTop;
  const left = Math.min(
    anchorRect.right - vpRect.left + vp.scrollLeft + 12,
    vp.scrollWidth - 280
  );
  const b = document.createElement("div");
  b.className = `float-bubble agent-${agent}`;
  b.innerHTML = `<div class="fb-agent">${(agent || "?").toUpperCase()}</div>${escapeHtml((text || "").slice(0, 120))}`;
  b.style.top = top + "px";
  b.style.left = left + "px";
  vp.appendChild(b);
  setTimeout(() => b.classList.add("fade"), 4200);
  setTimeout(() => b.remove(), 5000);
  // Cap simultaneous bubbles
  const all = vp.querySelectorAll(".float-bubble");
  while (all.length > 4) all[0].remove();
}

// ---------- BROWSER PANE (right) ----------
const browser = { tabs: [], activeIdx: -1 };

function browserSetUrl(url, badge) {
  $("#bc-url").textContent = url || "about:blank";
  const b = $("#bc-badge");
  b.className = "bc-badge " + (badge || "");
  b.textContent = badge === "live" ? "● LIVE" : badge === "demo" ? "○ SIMULATED" : "";
}
function browserAddTab(label, source) {
  browser.tabs.push({ label, source });
  browser.activeIdx = browser.tabs.length - 1;
  renderBrowserTabs();
}
function renderBrowserTabs() {
  $("#bc-tabs").innerHTML = browser.tabs.map((t, i) =>
    `<div class="bc-tab ${i === browser.activeIdx ? 'active' : ''}" title="${escapeHtml(t.label)}">${escapeHtml(t.label)}</div>`
  ).join("");
}
function browserLoading(label, source, kind) {
  // Wipe empty placeholder
  const body = $("#bc-body");
  body.classList.remove("bc-empty");
  if (body.querySelector(".bc-empty")) body.innerHTML = "";
  browserAddTab(label.slice(0, 18), source);
  const card = document.createElement("div");
  card.className = "bc-card loading";
  card.dataset.cardKind = kind;
  card.innerHTML = `<div class="bc-loading-bar"></div>
    <div class="bc-title">${escapeHtml(label)}</div>
    <div class="bc-sub">connecting…</div>`;
  body.prepend(card);
  return card;
}
function browserResolve(card, result) {
  if (!card) return;
  const kind = result.kind || card.dataset.cardKind;
  card.classList.remove("loading");
  const bar = card.querySelector(".bc-loading-bar"); if (bar) bar.remove();
  let body = "";
  if (kind === "sec_edgar") {
    body = `<div class="bc-row"><span class="k">Filings found</span><span class="v">${result.filings_found ?? 0}</span></div>
            ${result.sic ? `<div class="bc-row"><span class="k">SIC industry</span><span class="v">${escapeHtml(result.sic)}</span></div>` : ""}
            ${result.cik ? `<div class="bc-row"><span class="k">CIK</span><span class="v">${result.cik}</span></div>` : ""}
            ${(result.rows || []).slice(0,3).map(r => `<div class="bc-row"><span class="k">${r.form || '?'} · ${r.date || '?'}</span><span class="v" style="font-size:9px">${(r.accession||'').slice(0,18)}</span></div>`).join("")}`;
  } else if (kind === "ofac") {
    body = `<div class="bc-row"><span class="k">Sanctions match</span><span class="v">${result.match ? "⚠ MATCH" : "✓ clear"}</span></div>
            <div class="bc-row"><span class="k">Name checked</span><span class="v">${escapeHtml(result.checked_name || '?')}</span></div>`;
  } else if (kind === "treasury") {
    body = `<div class="bc-row"><span class="k">10Y</span><span class="v">${result.ten_year ?? '—'}%</span></div>
            <div class="bc-row"><span class="k">2Y</span><span class="v">${result.two_year ?? '—'}%</span></div>
            <div class="bc-row"><span class="k">3M</span><span class="v">${result.three_month ?? '—'}%</span></div>
            <div class="bc-row"><span class="k">As of</span><span class="v">${result.as_of || '—'}</span></div>`;
  } else if (kind === "wikipedia") {
    body = result.found
      ? `<div class="bc-sub">${escapeHtml((result.extract || "").slice(0, 240))}…</div>`
      : `<div class="bc-sub">No Wikipedia page found.</div>`;
  } else if (kind === "homepage") {
    body = result.found
      ? `<div class="bc-row"><span class="k">Title</span><span class="v" style="max-width:200px;overflow:hidden;text-overflow:ellipsis">${escapeHtml((result.title||"").slice(0,40))}</span></div>
         <div class="bc-sub" style="margin-top:6px">${escapeHtml((result.description||"").slice(0,200))}</div>`
      : `<div class="bc-sub">Homepage not reachable.</div>`;
  } else if (kind === "linkedin") {
    body = `<div class="bc-row"><span class="k">Employees</span><span class="v">~${result.verified_employee_count}</span></div>
            <div class="bc-row"><span class="k">HQ</span><span class="v">${escapeHtml(result.headquarters||'')}</span></div>
            <div class="bc-row"><span class="k">Industry</span><span class="v">${escapeHtml(result.industry||'')}</span></div>
            <div class="bc-row"><span class="k">Founded</span><span class="v">${result.founded||''}</span></div>
            <div class="bc-sub" style="margin-top:8px;font-size:10px"><em>${escapeHtml(result.note||'')}</em></div>`;
  } else if (kind === "credit_bureau") {
    body = `<div class="bc-row"><span class="k">FICO</span><span class="v">${result.fico_score}</span></div>
            <div class="bc-row"><span class="k">Tradelines</span><span class="v">${result.tradelines}</span></div>
            <div class="bc-row"><span class="k">Utilization</span><span class="v">${result.utilization_pct}%</span></div>
            <div class="bc-row"><span class="k">Recent inquiries</span><span class="v">${result.recent_inquiries}</span></div>
            <div class="bc-row"><span class="k">24-mo delinquencies</span><span class="v">${result.delinquencies_24mo}</span></div>`;
  }
  const tag = result.source === "live"
    ? `<span class="bc-tag ok">● LIVE</span>`
    : `<span class="bc-tag demo">○ SIMULATED FOR DEMO</span>`;
  card.innerHTML = `${tag}
    <div class="bc-title" style="margin-top:8px">${escapeHtml(result.label || result.title || result.kind)}</div>
    ${body}
    ${result.url ? `<a href="${result.url}" target="_blank" style="display:block;margin-top:8px">${escapeHtml(result.url).slice(0,80)} ↗</a>` : ""}`;
  // Update chrome URL bar
  if (result.url) browserSetUrl(result.url, result.source);
}

// ---------- AGENT TILE STATE ----------
function setAgentTile(name, state) {
  const t = document.querySelector(`.agent-tile[data-agent-tile="${name}"]`);
  if (!t) return;
  t.classList.remove("active", "done");
  if (state) t.classList.add(state);
  const stateEl = t.querySelector(".state");
  if (stateEl) stateEl.textContent = state || "idle";
}

function setTicker(agent, message) {
  const t = document.querySelector(`.tick[data-tick="${agent}"]`);
  if (!t) return;
  const label = (t.textContent.split("·")[0] || "").trim();
  t.classList.remove("done");
  // Replace text inside the tick after the pulse dot
  const pulse = t.querySelector(".pulse");
  t.innerHTML = "";
  t.appendChild(pulse);
  t.appendChild(document.createTextNode(` ${label} · ${(message || "active").slice(0, 36)}`));
}
function setTickerDone(agent) {
  const t = document.querySelector(`.tick[data-tick="${agent}"]`);
  if (!t) return;
  const label = (t.textContent.split("·")[0] || "").trim();
  t.classList.add("done");
  const pulse = t.querySelector(".pulse");
  t.innerHTML = "";
  t.appendChild(pulse);
  t.appendChild(document.createTextNode(` ${label} · ✓ done`));
}
function resetTicker() {
  document.querySelectorAll(".activity-ticker .tick").forEach((t) => {
    t.classList.remove("done");
    const label = (t.textContent.split("·")[0] || "").trim();
    const pulse = t.querySelector(".pulse");
    t.innerHTML = "";
    t.appendChild(pulse);
    t.appendChild(document.createTextNode(` ${label} · idle`));
  });
}

// ---------- AGENT NARRATIVE STREAMING (live tokens) ----------
const agentStream = {};   // agent name → current narrative being streamed

function ensureMemoSkeleton() {
  // Render an empty memo body with placeholder agent cards so we can stream into them.
  if ($("#memo-body").querySelector(".agents-row")) return;
  $("#memo-body").innerHTML = `
    <div class="agents-row" id="streaming-agents">
      ${["financial", "legal", "macro"].map((a) => `
        <div class="agent-card" data-stream-agent="${a}">
          <h4>${a === "financial" ? "Financial" : a === "legal" ? "Legal &amp; Risk" : "Macro &amp; Industry"}</h4>
          <p class="narrative streaming" data-stream-target="${a}"><em class="muted" style="font-style:italic">awaiting agent output…</em></p>
        </div>`).join("")}
    </div>
    <div class="memo-block streaming" id="memo-block" data-stream-target="supervisor">
      <em class="muted" style="font-style:italic">credit memo will be synthesized here…</em>
    </div>`;
}
function streamToken(agent, full) {
  ensureMemoSkeleton();
  const target = document.querySelector(`[data-stream-target="${agent}"]`);
  if (target) {
    target.textContent = full;
    target.classList.add("streaming");
  }
  agentStream[agent] = full;
}
function endStream(agent, kept) {
  const target = document.querySelector(`[data-stream-target="${agent}"]`);
  if (target) {
    target.classList.remove("streaming");
    if (kept === false && agentStream[agent]) {
      target.innerHTML = `<span class="muted" style="font-size:11px;font-style:italic">↳ LLM output rejected by guardrail. Falling back to deterministic narrative.</span>`;
    }
  }
}

function showThinking(agent, message) {
  const bar = $("#agent-thinking-bar");
  // remove previous bubble for same agent
  const existing = bar.querySelector(`.thinking-bubble[data-agent="${agent}"]`);
  if (existing) existing.remove();
  const b = document.createElement("div");
  b.className = "thinking-bubble";
  b.dataset.agent = agent;
  b.innerHTML = message;
  bar.appendChild(b);
  // cap at 4 bubbles
  while (bar.children.length > 4) bar.removeChild(bar.firstChild);
}
function clearThinking() {
  $("#agent-thinking-bar").innerHTML = "";
}

// ---------- CONSTELLATION ANIMATION ----------
function resetConstellation() {
  $$(".agent").forEach((a) => a.classList.remove("active", "done"));
  $$(".link").forEach((l) => l.classList.remove("active", "done"));
  clearThinking();
}
function markAgent(agentName, state) {
  const el = document.querySelector(`.agent[data-agent="${agentName}"]`);
  if (!el) return;
  el.classList.remove("active", "done");
  if (state) el.classList.add(state);
  const linkMap = { financial: "path-3", macro: "path-4", legal: "path-2", supervisor: "path-1", memo: "path-5" };
  const linkId = linkMap[agentName];
  if (linkId) {
    const l = document.getElementById(linkId);
    if (l) { l.classList.remove("active", "done"); if (state) l.classList.add(state); }
  }
}

// ---------- SSE RUN ----------
async function runCase() {
  if (!state.case) return;
  clearActivity();
  resetConstellation();
  resetTicker();
  setStatus("Initializing pipeline…");
  $("#run-btn").disabled = true;
  $("#run-btn").querySelector("span").textContent = "Running…";

  const es = new EventSource(`/api/case/${state.case.id}/stream`);

  const handlers = {
    start: (d) => {
      pushActivity("start", "INIT", `Opened case <b>${d.case}</b> for <b>${d.borrower}</b>${d.title ? " · " + d.title : ""}`);
      setStatus("Pipeline started · 5 specialist agents engaged");
      ensureMemoSkeleton();
    },
    agent_start: (d) => {
      markAgent(d.agent, "active");
      setAgentTile(d.agent, "active");
      setTicker(d.agent, d.message);
      pushActivity("start", d.agent.toUpperCase(), `${d.label}: ${d.message}`);
      setStatus(`▸ ${d.label} — ${d.message}`);
      showThinking(d.agent, `<b>${d.label}</b> · ${escapeHtml(d.message)}`);
    },
    read_line: (d) => {
      highlightLine(d.doc_id, d.line_idx, d.reasoning, d.agent);
    },
    scan_line: (d) => onScanLine(d),
    browse: (d) => {
      if (d.phase === "step_start") {
        const card = browserLoading(d.label, d.source, d.kind);
        browser._currentCard = card;
        browserSetUrl("loading…", d.source);
      } else if (d.phase === "step_done") {
        browserResolve(browser._currentCard, d.result);
        browser._currentCard = null;
      }
    },
    agent_thinking: (d) => {
      showThinking(d.agent, d.message);
      pushActivity("info", d.agent.toUpperCase(), d.message);
    },
    agent_token: (d) => {
      streamToken(d.agent, d.full);
    },
    agent_verified: (d) => {
      if (d.grounded) {
        pushActivity("done", "GUARD ✓", `<b>${d.agent.toUpperCase()}</b> narrative grounded by Llama 3.1 8B verifier`);
      } else {
        const u = (d.unverified || []).slice(0, 3).join(", ");
        pushActivity("info", "GUARD ✗", `<b>${d.agent.toUpperCase()}</b> rejected: unverified [${u}]. Falling back to deterministic.`);
        endStream(d.agent, false);
      }
    },
    doc: (d) => {
      pushActivity("doc", "DOC", `Parsed <b>${d.filename}</b> → ${d.type} (${Math.round(d.confidence*100)}% confidence) · ${d.pages} page(s) via ${d.parse_mode}`);
    },
    agent_done: (d) => {
      markAgent(d.agent, "done");
      setAgentTile(d.agent, "done");
      setTickerDone(d.agent);
      endStream(d.agent, true);
      const s = d.summary || {};
      let line = `${d.agent.toUpperCase()} complete.`;
      if (d.agent === "financial") line = `Financial: commercial=<b>${s.commercial_found}</b> · consumer=<b>${s.consumer_found}</b> · loan_terms=<b>${s.loan_terms_found}</b>`;
      else if (d.agent === "legal") line = `Legal: severity=<b>${s.severity}</b> · ${s.covenants} covenants · ${s.risks} risk hits`;
      else if (d.agent === "macro") line = `Macro: industry=<b>${s.industry}</b> · ${s.concentration} concentration signals`;
      else if (d.agent === "supervisor") line = `Verdict: <b>${s.recommendation}</b> (score ${s.score}/100)`;
      pushActivity("done", d.agent.toUpperCase(), line);
    },
    enrichment: (d) => {
      pushActivity("enrich", "ENRICH", `Fetched: ${d.sources.join(", ")} (public sources)`);
    },
    discrepancies: (d) => {
      if (d.count > 0) {
        pushActivity("done", "DISCREP", `Detected <b>${d.count}</b> cross-document discrepanc${d.count===1?"y":"ies"} — ${d.items.map(i=>i.category).join(", ")}`);
      } else {
        pushActivity("info", "DISCREP", "No cross-document discrepancies found.");
      }
    },
    checklist: (d) => {
      const pct = Math.round(d.completeness * 100);
      pushActivity("info", "CHECK", `Document completeness: <b>${pct}%</b> (${d.have_count}/${d.items.length} required)`);
    },
    done: (d) => {
      es.close();
      state.case = d.case;
      renderCase();
      pushActivity("done", "DONE", `Pipeline complete. Memo ready.`);
      setStatus("Pipeline complete · review the memo below");
      $("#run-btn").disabled = false;
      $("#run-btn").querySelector("span").textContent = "Re-run diligence";
      // Bounce-in verdict
      const rec = document.querySelector(".vp-rec");
      if (rec) { rec.classList.add("bounce-in"); }
      // Toast
      showToast(d.case.supervisor.recommendation, d.case.supervisor.score);
      refreshReports();
      refreshGraph();
      setTimeout(clearThinking, 4000);
    },
  };

  function showToast(rec, score) {
    const existing = document.querySelector(".toast");
    if (existing) existing.remove();
    const t = document.createElement("div");
    t.className = "toast";
    t.innerHTML = `<div class="toast-icon">✓</div>
      <div>
        <div class="toast-title">${escapeHtml(rec)}</div>
        <div class="toast-sub">composite score · ${score}/100</div>
      </div>`;
    document.body.appendChild(t);
    setTimeout(() => t.remove(), 6000);
  }

  Object.entries(handlers).forEach(([k, fn]) => {
    es.addEventListener(k, (ev) => {
      try { fn(JSON.parse(ev.data)); } catch (e) { console.error(e); }
    });
  });

  es.onerror = () => {
    es.close();
    $("#run-btn").disabled = false;
    $("#run-btn").querySelector("span").textContent = "Run autonomous diligence";
    setStatus("Stream closed");
  };
}

function updateRunButton() {
  const n = state.case ? state.case.documents.length : 0;
  $("#run-btn").disabled = n === 0;
  $("#action-help").textContent = n === 0
    ? "Add at least one document to enable analysis."
    : `${n} document${n !== 1 ? "s" : ""} in dossier — ready to run the multi-agent pipeline.`;
}

// ---------- DOC UPLOAD ----------
async function uploadDoc(file) {
  if (!state.case) return;
  // Optimistic row
  const row = document.createElement("div");
  row.className = "doc-row parsing";
  row.innerHTML = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6"/></svg>
    <div><div class="doc-name">${escapeHtml(file.name)}</div><div class="doc-meta">Parsing via LlamaParse…</div></div>
    <span class="conf">…</span>`;
  $("#docs-list").prepend(row);
  pushActivity("doc", "UPLOAD", `Sent <b>${escapeHtml(file.name)}</b> to LlamaParse…`);

  const fd = new FormData();
  fd.append("file", file);
  try {
    const r = await fetch(`/api/case/${state.case.id}/document`, { method: "POST", body: fd });
    if (!r.ok) throw new Error(await r.text());
    const data = await r.json();
    state.case = data.case;
    pushActivity("done", "CLASSIFY", `<b>${escapeHtml(file.name)}</b> → ${data.document.classification.label} (${Math.round(data.document.classification.confidence*100)}% confidence)`);
    renderCase();
  } catch (e) {
    pushActivity("info", "ERROR", `Upload failed: ${e.message}`);
    row.remove();
  }
}

// ---------- BIND ----------
$("#case-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const fd = new FormData(e.target);
  await openCase(fd.get("borrower"), fd.get("profile"));
});
$("#close-case").addEventListener("click", closeCase);
$("#run-btn").addEventListener("click", runCase);

const drop = $("#case-drop");
const fileInput = $("#case-file");
fileInput.addEventListener("change", () => {
  for (const f of fileInput.files) uploadDoc(f);
  fileInput.value = "";
});
["dragenter", "dragover"].forEach((e) => drop.addEventListener(e, (ev) => { ev.preventDefault(); drop.classList.add("over"); }));
["dragleave"].forEach((e) => drop.addEventListener(e, () => drop.classList.remove("over")));
drop.addEventListener("drop", (ev) => {
  ev.preventDefault(); drop.classList.remove("over");
  for (const f of ev.dataTransfer.files) uploadDoc(f);
});

$("#tickbtn").addEventListener("click", async () => {
  await fetch("/api/monitor/tick", { method: "POST" });
  refreshAlerts(); refreshStatus();
});

// ---------- CHAT ----------
$("#chat-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  if (!state.case) return;
  const q = $("#chat-q").value.trim();
  if (!q) return;
  $("#chat-q").value = "";
  // append user msg
  const stream = $("#chat-stream");
  const empty = stream.querySelector(".muted");
  if (empty) empty.remove();
  const userBubble = document.createElement("div");
  userBubble.className = "chat-msg user";
  userBubble.innerHTML = `<div class="who">YOU</div>${escapeHtml(q)}`;
  stream.appendChild(userBubble);
  const ai = document.createElement("div");
  ai.className = "chat-msg assistant streaming";
  ai.innerHTML = `<div class="who">AEGIS · LLAMA 3.3 70B</div><span class="chat-content"></span>`;
  stream.appendChild(ai);
  stream.scrollTop = stream.scrollHeight;

  const es = new EventSource(`/api/case/${state.case.id}/chat?q=${encodeURIComponent(q)}`);
  es.addEventListener("chat_token", (ev) => {
    try {
      const d = JSON.parse(ev.data);
      ai.querySelector(".chat-content").textContent = d.full;
      stream.scrollTop = stream.scrollHeight;
    } catch {}
  });
  es.addEventListener("chat_done", () => {
    ai.classList.remove("streaming");
    es.close();
  });
  es.addEventListener("chat_error", (ev) => {
    try { ai.querySelector(".chat-content").textContent += "\n[error: " + JSON.parse(ev.data).error + "]"; } catch {}
    ai.classList.remove("streaming");
    es.close();
  });
});

// ---------- SPLITTERS + PANE COLLAPSE ----------
const paneState = {
  leftCollapsed: localStorage.getItem("aegis-pane-left") === "collapsed",
  rightCollapsed: localStorage.getItem("aegis-pane-right") === "collapsed",
  leftWidth: parseFloat(localStorage.getItem("aegis-pane-left-w")) || 280,
  rightWidth: parseFloat(localStorage.getItem("aegis-pane-right-w")) || 360,
};

function applyPaneLayout() {
  const cons = $("#console");
  if (!cons) return;
  const L = paneState.leftCollapsed ? 36 : paneState.leftWidth;
  const R = paneState.rightCollapsed ? 36 : paneState.rightWidth;
  cons.style.gridTemplateColumns = `${L}px 6px 1fr 6px ${R}px`;
  $("#pane-left")?.classList.toggle("collapsed", paneState.leftCollapsed);
  $("#pane-right")?.classList.toggle("collapsed", paneState.rightCollapsed);
  if ($("#pane-left")) $("#pane-left").dataset.collapsedLabel = "AGENTS";
  if ($("#pane-right")) $("#pane-right").dataset.collapsedLabel = "VERIFICATION";
}
applyPaneLayout();

function togglePane(which) {
  if (which === "left") {
    paneState.leftCollapsed = !paneState.leftCollapsed;
    localStorage.setItem("aegis-pane-left", paneState.leftCollapsed ? "collapsed" : "open");
  } else {
    paneState.rightCollapsed = !paneState.rightCollapsed;
    localStorage.setItem("aegis-pane-right", paneState.rightCollapsed ? "collapsed" : "open");
  }
  applyPaneLayout();
}
document.addEventListener("click", (e) => {
  const t = e.target.closest(".pane-toggle");
  if (t) togglePane(t.dataset.toggle);
  // Click on collapsed pane to re-expand
  if (e.target.closest("#pane-left.collapsed")) {
    paneState.leftCollapsed = false; localStorage.setItem("aegis-pane-left", "open"); applyPaneLayout();
  }
  if (e.target.closest("#pane-right.collapsed")) {
    paneState.rightCollapsed = false; localStorage.setItem("aegis-pane-right", "open"); applyPaneLayout();
  }
});

document.addEventListener("click", (e) => {
  const b = e.target.closest(".viewer-mode");
  if (!b) return;
  const mode = b.dataset.mode;
  setViewerMode(mode);
  const doc = (state.case?.documents || []).find((d) => d.id === docState.active);
  if (!doc) return;
  if (mode === "pdf") renderPdfDocument(doc); else renderTextDocument(doc);
});

function setupSplitters() {
  $$(".splitter").forEach((sp) => {
    sp.addEventListener("mousedown", (e) => {
      e.preventDefault();
      sp.classList.add("dragging");
      const which = sp.dataset.split;
      const startX = e.clientX;
      const startL = paneState.leftWidth;
      const startR = paneState.rightWidth;
      const onMove = (ev) => {
        const dx = ev.clientX - startX;
        if (which === "left" && !paneState.leftCollapsed) {
          paneState.leftWidth = Math.max(200, Math.min(500, startL + dx));
        }
        if (which === "right" && !paneState.rightCollapsed) {
          paneState.rightWidth = Math.max(240, Math.min(600, startR - dx));
        }
        applyPaneLayout();
      };
      const onUp = () => {
        sp.classList.remove("dragging");
        localStorage.setItem("aegis-pane-left-w", paneState.leftWidth);
        localStorage.setItem("aegis-pane-right-w", paneState.rightWidth);
        document.removeEventListener("mousemove", onMove);
        document.removeEventListener("mouseup", onUp);
      };
      document.addEventListener("mousemove", onMove);
      document.addEventListener("mouseup", onUp);
    });
  });
}
setupSplitters();

// ---------- BOTTOM DASHBOARD ----------
async function refreshAlerts() {
  const a = await fetch("/api/alerts").then((r) => r.json());
  const list = $("#alerts");
  if (!a.length) { list.innerHTML = `<div class="muted" style="font-size:12px;padding:18px;text-align:center">Monitoring — no events yet.</div>`; return; }
  list.innerHTML = a.slice(0, 10).map((x) => `
    <div class="alert"><div class="sev ${x.severity}">${x.severity}</div>
      <div class="msg"><b>${x.company}</b> · ${x.message}</div>
      <div class="ts">${x.timestamp.slice(11, 19)}Z</div></div>`).join("");
}
async function refreshReports() {
  const list = await fetch("/api/cases").then((r) => r.json());
  const el = $("#reports");
  if (!list.length) { el.innerHTML = `<div class="muted" style="font-size:12px;padding:14px;text-align:center">No cases yet.</div>`; return; }
  el.innerHTML = list.map((r) => `
    <div class="report-row" data-id="${r.id}">
      <div><span class="co">${escapeHtml(r.borrower)}</span><span class="jid">${r.id}</span></div>
      <div class="rec">${(r.recommendation || "OPEN").split(" ")[0]}</div>
      <div class="score">${r.score ?? "—"}</div>
    </div>`).join("");
  $$(".report-row").forEach((row) => row.onclick = () => loadCase(row.dataset.id));
}
async function refreshGraph() {
  const data = await fetch("/api/graph").then((r) => r.json());
  const svg = $("#graph-svg");
  if (!data.nodes.length) { svg.innerHTML = ""; return; }
  const W=500, H=280, CX=W/2, CY=H/2, R=100;
  const company = data.nodes.find((n) => n.label === "Company");
  const others = data.nodes.filter((n) => n !== company);
  const positions = { [company.id]: { x: CX, y: CY } };
  others.forEach((n, i) => {
    const a = (i / others.length) * Math.PI * 2 - Math.PI / 2;
    positions[n.id] = { x: CX + Math.cos(a) * R, y: CY + Math.sin(a) * R };
  });
  const edges = data.edges.map((e) => {
    const a = positions[e.src], b = positions[e.dst];
    if (!a || !b) return "";
    return `<line class="gedge" x1="${a.x}" y1="${a.y}" x2="${b.x}" y2="${b.y}"/>`;
  }).join("");
  const nodes = data.nodes.map((n) => {
    const p = positions[n.id]; if (!p) return "";
    const r = n.label === "Company" ? 10 : 5;
    const label = n.label === "Company" ? n.id : "";
    return `<g class="gnode ${n.label.toLowerCase()}" transform="translate(${p.x},${p.y})"><circle r="${r}"/><text y="${r+14}">${label}</text></g>`;
  }).join("");
  svg.innerHTML = edges + nodes;
}

refreshStatus(); refreshAlerts(); refreshReports(); refreshGraph(); loadDemoCards();
setInterval(refreshStatus, 12000);
setInterval(refreshAlerts, 10000);
